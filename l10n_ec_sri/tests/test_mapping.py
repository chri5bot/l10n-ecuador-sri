from decimal import Decimal as D

from odoo.exceptions import UserError
from odoo.tests import tagged

from sri_ec.catalogs import BuyerIdType, DocumentType, Environment, RimpeLegend
from sri_ec.xsd.validate import validate

from .common import SriFlowCommon


@tagged("post_install", "-at_install")
class TestMapping(SriFlowCommon):
    """Odoo records -> core dataclasses -> XML that the official XSD accepts."""

    def _doc(self, move):
        return move._l10n_ec_sri_build_document()

    def _xml(self, move, version="1.1.0"):
        document = self._doc(move)
        xml = move._l10n_ec_sri_build_xml(document, Environment.PRUEBAS.value)
        validate(xml, document.doc_type, version)
        return xml

    def test_invoice_issuer_buyer_and_legends(self):
        move = self.make_invoice(post=True)
        doc = self._doc(move)
        self.assertEqual(doc.doc_type, DocumentType.FACTURA)
        issuer = doc.issuer
        self.assertEqual(issuer.ruc, "1799000012001")
        self.assertEqual(issuer.legal_name, self.company.name)
        self.assertTrue(issuer.obligado_contabilidad)
        self.assertEqual(issuer.contribuyente_especial, "5368")
        self.assertEqual(issuer.agente_retencion, "1")
        self.assertEqual(issuer.rimpe, RimpeLegend.EMPRENDEDOR)
        self.assertEqual(issuer.provider_ruc, "1790012345001")
        self.assertIn("Calle Falsa", issuer.main_address)
        self.assertEqual(doc.buyer.id_type, BuyerIdType.RUC)
        self.assertEqual(doc.buyer.identification, "1700000019001")
        self.assertEqual(doc.buyer.email, "compras@example.com")

    def test_series_comes_from_the_posted_number(self):
        move = self.make_invoice(post=True)
        doc = self._doc(move)
        self.assertEqual((doc.establishment, doc.emission_point), ("001", "001"))
        self.assertEqual(int(doc.sequential), int(move.name.split("-")[-1]))
        self.assertEqual(doc.issue_date, move.invoice_date)

    def test_lines_taxes_and_totals_match_odoo(self):
        move = self.make_invoice(
            [
                (100.0, 2.0, self.tax_iva15, 10.0),
                (50.0, 1.0, self.tax_iva0, 0.0),
            ],
            post=True,
        )
        doc = self._doc(move)
        self.assertEqual(len(doc.lines), 2)
        first = doc.lines[0]
        self.assertEqual(first.main_code, "LAP-14")
        self.assertEqual((first.quantity, first.unit_price), (D("2"), D("100")))
        self.assertEqual(first.discount, D("20.00"))  # 10% of 200
        self.assertEqual(first.net, D("180.00"))
        tax = first.taxes[0]
        self.assertEqual((tax.code, tax.percentage_code), ("2", "4"))
        self.assertEqual((tax.taxable_base, tax.amount), (D("180.00"), D("27.00")))
        self.assertEqual(doc.lines[1].taxes[0].percentage_code, "0")
        self.assertEqual(doc.grand_total, D(str(move.amount_total)))
        self.assertEqual(
            {(t.percentage_code, t.amount) for t in doc.tax_totals},
            {("4", D("27.00")), ("0", D("0.00"))},
        )

    def test_xml_is_valid_for_the_xsd(self):
        xml = self._xml(self.make_invoice(post=True))
        self.assertIn(b"<ruc>1799000012001</ruc>", xml)
        self.assertIn(b'nombre="RUC Proveedor"', xml)

    def test_no_objeto_and_exento_codes_via_override(self):
        no_objeto = self.tax_exempt.copy({"name": "No objeto"})
        no_objeto.l10n_ec_sri_percentage_code = "6"
        move = self.make_invoice(
            [(10.0, 1.0, self.tax_exempt, 0.0), (10.0, 1.0, no_objeto, 0.0)],
            post=True,
        )
        codes = [line.taxes[0].percentage_code for line in self._doc(move).lines]
        self.assertEqual(codes, ["7", "6"])
        self._xml(move)

    def test_unmapped_tax_is_a_clear_error(self):
        group = self.env["account.tax.group"].create({"name": "Odd group"})
        other = self.tax_iva15.copy({"name": "Odd", "tax_group_id": group.id})
        with self.assertRaises(UserError) as ctx:
            self.make_invoice([(10.0, 1.0, other, 0.0)])
        self.assertIn("Odd", str(ctx.exception))

    def test_line_without_tax_is_a_clear_error(self):
        with self.assertRaises(UserError):
            self.make_invoice([(10.0, 1.0, self.env["account.tax"], 0.0)])

    def test_ice_tax_needs_its_sri_code(self):
        ice_group = self.env["account.tax.group"].create(
            {"name": "ICE", "l10n_ec_type": "ice"}
        )
        ice = self.tax_iva15.copy({"name": "ICE 10%", "amount": 10.0})
        ice.tax_group_id = ice_group
        with self.assertRaises(UserError):
            self.make_invoice([(100.0, 1.0, ice | self.tax_iva15, 0.0)])
        ice.l10n_ec_sri_percentage_code = "3011"  # the IVA override never feeds ICE
        with self.assertRaisesRegex(UserError, "ICE"):
            self.make_invoice([(100.0, 1.0, ice | self.tax_iva15, 0.0)])
        ice.l10n_ec_sri_ice_code = "3011"
        move = self.make_invoice([(100.0, 1.0, ice | self.tax_iva15, 0.0)])
        codes = {(t.code, t.percentage_code) for t in self._doc(move).lines[0].taxes}
        self.assertEqual(codes, {("3", "3011"), ("2", "4")})

    def test_invalid_percentage_override_is_a_clear_error(self):
        wrong = self.tax_iva0.copy({"name": "Wrong code"})
        wrong.l10n_ec_sri_percentage_code = "99"
        with self.assertRaisesRegex(UserError, "99"):
            self.make_invoice([(10.0, 1.0, wrong, 0.0)])

    def test_no_override_uses_the_tax_group(self):
        for tax, code in ((self.tax_iva15, "4"), (self.tax_iva0, "0")):
            self.assertFalse(tax.l10n_ec_sri_percentage_code)
            move = self.make_invoice([(10.0, 1.0, tax, 0.0)])
            self.assertEqual(self._doc(move).lines[0].taxes[0].percentage_code, code)

    def test_consumidor_final(self):
        cf = self.env.ref("l10n_ec.ec_final_consumer")
        move = self.make_invoice([(10.0, 1.0, self.tax_iva0, 0.0)], partner=cf)
        doc = self._doc(move)
        self.assertEqual(doc.buyer.id_type, BuyerIdType.CONSUMIDOR_FINAL)
        self.assertEqual(doc.buyer.identification, "9999999999999")

    def test_consumidor_final_over_the_limit_has_our_own_message(self):
        cf = self.env.ref("l10n_ec.ec_final_consumer")
        move = self.make_invoice(
            [(100.0, 1.0, self.tax_iva0, 0.0)], partner=cf, post=False
        )
        with self.assertRaises(UserError) as ctx:
            move.action_post()
        message = str(ctx.exception)
        self.assertIn("USD 50", message)
        self.assertIn("Identify the customer", message)
        self.assertNotIn("not valid for the SRI", message)

    def test_foreign_buyer_uses_exterior_type(self):
        foreign = self.buyer.copy(
            {
                "name": "ACME INC",
                "vat": "US-123",
                "country_id": self.env.ref("base.us").id,
                "l10n_latam_identification_type_id": self.env.ref(
                    "l10n_latam_base.it_fid"
                ).id,
            }
        )
        doc = self._doc(self.make_invoice(partner=foreign))
        self.assertEqual(doc.buyer.id_type, BuyerIdType.EXTERIOR)

    def test_cedula_buyer(self):
        person = self.buyer.copy(
            {
                "name": "JUAN PEREZ",
                "vat": "1700000035",
                "l10n_latam_identification_type_id": self.env.ref("l10n_ec.ec_dni").id,
            }
        )
        doc = self._doc(self.make_invoice(partner=person))
        self.assertEqual(doc.buyer.id_type, BuyerIdType.CEDULA)

    def test_payment_method_and_term(self):
        move = self.make_invoice(
            invoice_payment_term_id=self.env.ref(
                "account.account_payment_term_30days"
            ).id
        )
        move.invoice_date = move.invoice_date
        payment = self._doc(move).payments[0]
        self.assertEqual(payment.method, "20")
        self.assertEqual(payment.total, D(str(move.amount_total)))
        self.assertEqual((payment.term, payment.time_unit), (30, "dias"))

    def test_payment_defaults_to_cash_when_unset(self):
        move = self.make_invoice(l10n_ec_sri_payment_id=False)
        self.assertEqual(self._doc(move).payments[0].method, "01")

    def test_additional_fields(self):
        self.company.l10n_ec_sri_gran_contribuyente = "NAC-DNCRASC20-00000001"
        names = {f.name: f.value for f in self._doc(self.make_invoice()).additional}
        self.assertEqual(names["Email"], "compras@example.com")
        self.assertEqual(names["Gran Contribuyente"], "NAC-DNCRASC20-00000001")
        self.assertIn("Teléfono", names)

    def test_credit_note_references_the_invoice(self):
        invoice = self.make_invoice(post=True)
        credit = self.make_invoice(
            move_type="out_refund",
            reversed_entry_id=invoice.id,
            ref="Devolución parcial",
        )
        doc = self._doc(credit)
        self.assertEqual(doc.doc_type, DocumentType.NOTA_CREDITO)
        self.assertEqual(doc.modified_doc_type, DocumentType.FACTURA)
        self.assertEqual(doc.modified_doc_number, "001-001-" + invoice.name[-9:])
        self.assertEqual(doc.modified_doc_date, invoice.invoice_date)
        self.assertEqual(doc.reason, "Devolución parcial")
        self.assertEqual(doc.buyer.identification, "1700000019001")
        self._xml(credit)

    def test_credit_note_without_origin_is_an_error(self):
        with self.assertRaises(UserError):
            self.make_invoice(move_type="out_refund")

    def test_debit_note_references_the_invoice(self):
        invoice = self.make_invoice(post=True)
        debit = self.make_invoice(
            [(30.0, 1.0, self.tax_iva15, 0.0)], debit_origin_id=invoice.id
        )
        doc = self._doc(debit)
        self.assertEqual(doc.doc_type, DocumentType.NOTA_DEBITO)
        self.assertEqual(doc.total_without_taxes, D("30.00"))
        self.assertEqual(doc.grand_total, D("34.50"))
        self.assertEqual(doc.motives[0].reason, "Laptop 14")
        self.assertEqual(doc.payments[0].total, D("34.50"))
        self._xml(debit, "1.0.0")

    def test_plain_vendor_bill_has_no_sri_document(self):
        bill = self.make_invoice(
            move_type="in_invoice",
            journal_id=self.company_data["default_journal_purchase"].id,
            post=False,
        )
        self.assertFalse(bill._l10n_ec_sri_document_code())
