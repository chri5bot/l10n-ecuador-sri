from decimal import Decimal

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import COMPANY_RUC, SriFlowCommon


@tagged("post_install", "-at_install")
class TestMoveMapping(SriFlowCommon):
    def core(self, move):
        return move._l10n_ec_sri_core_document()

    def test_draft_warns_when_the_company_has_no_provider_ruc(self):
        alert = "l10n_ec_sri_provider_ruc"
        move = self.make_invoice(post=False)
        self.assertNotIn(alert, move._get_alerts())
        self.company.l10n_ec_sri_provider_ruc = False
        self.assertEqual(move._get_alerts()[alert]["level"], "warning")
        self.journal.l10n_ec_sri_enabled = False
        self.assertNotIn(alert, move._get_alerts())
        self.journal.l10n_ec_sri_enabled = True
        move.action_post()  # a warning, never a block
        self.assertTrue(move.l10n_ec_sri_document_id)
        self.assertNotIn(alert, move._get_alerts())

    def test_invoice_issuer_buyer_and_lines(self):
        move = self.make_invoice(
            lines=[
                {"price_unit": 100.0, "quantity": 2, "tax_ids": self.tax_15},
                {"price_unit": 10.0, "quantity": 1, "tax_ids": self.tax_0},
            ]
        )
        doc = self.core(move)
        self.assertEqual(doc.doc_type.value, "01")
        self.assertEqual(doc.issuer.ruc, COMPANY_RUC)
        self.assertEqual(doc.issuer.provider_ruc, "1790012345001")
        self.assertTrue(doc.issuer.obligado_contabilidad)
        self.assertEqual(doc.buyer.id_type.value, "04")
        self.assertEqual(doc.buyer.identification, "1700000019001")
        self.assertEqual(doc.establishment, "001")
        self.assertEqual(doc.emission_point, "001")
        self.assertEqual(int(doc.sequential), int(move.l10n_latam_document_number[-9:]))
        self.assertEqual(len(doc.lines), 2)
        first, second = doc.lines
        self.assertEqual(first.main_code, "LAP-14")
        self.assertEqual(first.net, Decimal("200.00"))
        self.assertEqual(first.taxes[0].percentage_code, "4")
        self.assertEqual(first.taxes[0].amount, Decimal("30.00"))
        self.assertEqual(second.taxes[0].percentage_code, "0")
        self.assertEqual(doc.grand_total, Decimal(str(move.amount_total)))
        self.assertEqual(doc.payments[0].method, "01")
        self.assertEqual(doc.payments[0].total, doc.grand_total)

    def test_gran_contribuyente_legend_travels_in_the_xml(self):
        self.company.l10n_ec_sri_gran_contribuyente = "GC-123"
        doc = self.core(self.make_invoice())
        extra = {f.name: f.value for f in doc.additional}
        self.assertEqual(extra["Gran Contribuyente"], "GC-123")
        self.company.l10n_ec_sri_gran_contribuyente = False
        extra = {f.name for f in self.core(self.make_invoice()).additional}
        self.assertNotIn("Gran Contribuyente", extra)

    def test_additional_fields_carry_the_buyer_contact(self):
        doc = self.core(self.make_invoice())
        extra = {f.name: f.value for f in doc.additional}
        self.assertEqual(extra["Email"], "cliente@example.com")
        self.assertEqual(extra["Telefono"], "020000000")
        self.assertIn("Calle Falsa", extra["Direccion"])

    def test_discount_is_converted_to_an_amount(self):
        move = self.make_invoice(
            lines=[
                {
                    "price_unit": 100.0,
                    "quantity": 2,
                    "discount": 10.0,
                    "tax_ids": self.tax_15,
                }
            ]
        )
        line = self.core(move).lines[0]
        self.assertEqual(line.discount, Decimal("20.00"))
        self.assertEqual(line.net, Decimal("180.00"))

    def test_special_iva_codes(self):
        move = self.make_invoice(
            lines=[
                {"price_unit": 10.0, "tax_ids": self.tax_5},
                {"price_unit": 10.0, "tax_ids": self.tax_not_charged},
                {"price_unit": 10.0, "tax_ids": self.tax_exempt},
            ]
        )
        codes = [line.taxes[0].percentage_code for line in self.core(move).lines]
        self.assertEqual(codes, ["5", "6", "7"])

    def test_cedula_and_consumidor_final(self):
        doc = self.core(self.make_invoice(partner=self.person))
        self.assertEqual(doc.buyer.id_type.value, "05")
        final = self.env.ref("l10n_ec.ec_final_consumer", raise_if_not_found=False)
        if final:
            doc = self.core(
                self.make_invoice(
                    partner=final,
                    lines=[{"price_unit": 10.0, "quantity": 1, "tax_ids": self.tax_15}],
                )
            )
            self.assertEqual(doc.buyer.id_type.value, "07")
            self.assertEqual(doc.buyer.identification, "9999999999999")

    def test_consumidor_final_over_the_limit_has_our_own_message(self):
        final = self.env.ref("l10n_ec.ec_final_consumer")
        move = self.make_invoice(
            partner=final,
            post=False,
            lines=[{"price_unit": 100.0, "quantity": 1, "tax_ids": self.tax_0}],
        )
        with self.assertRaises(UserError) as ctx:
            move.action_post()
        message = str(ctx.exception)
        self.assertIn("USD 50", message)
        self.assertIn("Identify the customer", message)
        self.assertNotIn("cannot be sent to the SRI", message)

    def test_payment_term_in_days(self):
        move = self.make_invoice(invoice_date_due="2026-11-11")
        payment = self.core(move).payments[0]
        self.assertEqual((payment.term, payment.time_unit), (30, "dias"))

    def test_sri_payment_method_is_used(self):
        card = self.env["l10n_ec.sri.payment"].search([("code", "=", "19")], limit=1)
        move = self.make_invoice(l10n_ec_sri_payment_id=card.id)
        self.assertEqual(self.core(move).payments[0].method, "19")

    def test_credit_note_references_the_invoice(self):
        invoice = self.make_invoice()
        credit = self.make_credit_note(invoice, post=True)
        doc = self.core(credit)
        self.assertEqual(doc.doc_type.value, "04")
        self.assertEqual(doc.modified_doc_number, invoice.l10n_latam_document_number)
        self.assertEqual(doc.modified_doc_type.value, "01")
        self.assertEqual(str(doc.modified_doc_date), "2026-10-12")
        self.assertIn("Devolucion de mercaderia", doc.reason)
        self.assertEqual(doc.grand_total, Decimal(str(credit.amount_total)))

    def test_debit_note(self):
        invoice = self.make_invoice()
        debit = self.make_debit_note(invoice, post=True)
        doc = self.core(debit)
        self.assertEqual(doc.doc_type.value, "05")
        self.assertEqual(doc.modified_doc_number, invoice.l10n_latam_document_number)
        self.assertEqual(doc.motives[0].reason, "Interes por mora")
        self.assertEqual(doc.motives[0].amount, Decimal("10.00"))
        self.assertEqual(doc.taxes[0].amount, Decimal("1.50"))
        self.assertEqual(doc.grand_total, Decimal("11.50"))

    def test_applicability(self):
        move = self.make_invoice()
        self.assertTrue(move._l10n_ec_sri_applies())
        self.journal.l10n_ec_sri_enabled = False
        self.assertFalse(move._l10n_ec_sri_applies())

    def test_buyer_without_identification_is_a_clear_error(self):
        partner = self.env["res.partner"].create({"name": "Sin Cedula"})
        with self.assertRaisesRegex(UserError, "identification"):
            self.make_invoice(partner=partner)

    def test_ice_tax_needs_its_sri_code(self):
        ice = self.env["account.tax"].search(
            [
                ("company_id", "=", self.company.id),
                ("type_tax_use", "=", "sale"),
                ("tax_group_id.l10n_ec_type", "=", "ice"),
            ],
            limit=1,
        )
        self.assertTrue(ice)
        with self.assertRaisesRegex(UserError, "ICE code"):
            self.make_invoice(
                lines=[
                    {"price_unit": 10.0, "quantity": 1, "tax_ids": self.tax_15 | ice}
                ]
            )
        ice.l10n_ec_sri_ice_code = "3011"
        move = self.make_invoice(
            lines=[{"price_unit": 10.0, "quantity": 1, "tax_ids": self.tax_15 | ice}]
        )
        codes = {(t.code, t.percentage_code) for t in self.core(move).lines[0].taxes}
        self.assertIn(("3", "3011"), codes)
        self.assertIn(("2", "4"), codes)

    def test_percentage_override_on_a_zero_tax(self):
        self.tax_0.l10n_ec_sri_percentage_code = "7"  # exento
        move = self.make_invoice(
            lines=[{"price_unit": 10.0, "quantity": 1, "tax_ids": self.tax_0}]
        )
        taxes = self.core(move).lines[0].taxes
        self.assertEqual([(t.code, t.percentage_code) for t in taxes], [("2", "7")])
        self.assertEqual(taxes[0].rate, Decimal("0"))

    def test_invalid_percentage_override_is_a_clear_error(self):
        self.tax_0.l10n_ec_sri_percentage_code = "99"
        with self.assertRaisesRegex(UserError, "99"):
            self.make_invoice(
                lines=[{"price_unit": 10.0, "quantity": 1, "tax_ids": self.tax_0}]
            )

    def test_no_override_uses_the_tax_group(self):
        for tax, code in ((self.tax_15, "4"), (self.tax_not_charged, "6")):
            self.assertFalse(tax.l10n_ec_sri_percentage_code)
            move = self.make_invoice(
                lines=[{"price_unit": 10.0, "quantity": 1, "tax_ids": tax}]
            )
            self.assertEqual(self.core(move).lines[0].taxes[0].percentage_code, code)

    def test_tax_form_exposes_both_override_fields(self):
        view = self.env["account.tax"].get_view(
            self.env.ref("account.view_tax_form").id, "form"
        )
        self.assertIn("l10n_ec_sri_percentage_code", view["arch"])
        self.assertIn("l10n_ec_sri_ice_code", view["arch"])
