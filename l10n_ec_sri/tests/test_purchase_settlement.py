import io
import json
from decimal import Decimal

from lxml import etree
from pdfminer.high_level import extract_text

from odoo.exceptions import UserError, ValidationError
from odoo.tests import Form, tagged

from sri_ec.access_key import parse_access_key

from .common import SettlementCommon

REPORT = "l10n_ec_sri.action_report_ride"


@tagged("post_install", "-at_install")
class TestPurchaseSettlement(SettlementCommon):
    def _document(self, move):
        return move.l10n_ec_sri_document_id

    def _xml(self, move):
        return etree.fromstring(self._document(move)._get_signed_xml())

    def _html(self, move):
        return (
            self.env["ir.actions.report"]
            ._render_qweb_html(REPORT, move.ids)[0]
            .decode()
        )

    # -- issuing ---------------------------------------------------------------------

    def test_a_vendor_bill_of_type_03_issues_a_signed_liquidacion(self):
        bill = self.make_settlement()
        doc = self._document(bill)
        self.assertEqual(doc.state, "signed")
        self.assertEqual(doc.doc_type, "03")
        self.assertEqual(bill.name, "LiqCo 001-004-000000001")
        self.assertEqual(bill.l10n_latam_document_number, "001-004-000000001")
        parsed = parse_access_key(doc.access_key)
        self.assertEqual(parsed.doc_type.value, "03")
        root = self._xml(bill)
        self.assertEqual(etree.QName(root).localname, "liquidacionCompra")
        self.assertEqual(root.findtext(".//tipoIdentificacionProveedor"), "05")
        self.assertEqual(root.findtext(".//identificacionProveedor"), "1700000019")
        self.assertEqual(
            root.findtext(".//razonSocialProveedor"), "Persona de Prueba Tres"
        )
        self.assertEqual(root.findtext(".//importeTotal"), "184.00")
        self.assertEqual(root.findtext(".//infoTributaria/codDoc"), "03")
        self.assertIn(b"<ds:Signature", doc._get_signed_xml())
        self.assertFalse(self.fake.received)

    def test_core_document_maps_supplier_lines_and_payment(self):
        bill = self.make_settlement(
            lines=[
                (80.0, 2.0, self.tax_buy_iva15),
                (10.0, 1.0, self.tax_buy_iva0),
            ]
        )
        core = bill._l10n_ec_sri_build_document()
        self.assertEqual(core.doc_type.value, "03")
        self.assertEqual(core.supplier.identification, "1700000019")
        self.assertEqual(core.supplier.id_type.value, "05")
        self.assertIn("Ambato", core.supplier.address)
        self.assertEqual(core.establishment, "001")
        self.assertEqual(core.emission_point, "004")
        self.assertEqual(int(core.sequential), 1)
        self.assertEqual(
            [line.net for line in core.lines], [Decimal("160.00"), Decimal("10.00")]
        )
        self.assertEqual(core.lines[0].taxes[0].percentage_code, "4")
        self.assertEqual(core.grand_total, Decimal(str(bill.amount_total)))
        self.assertEqual(core.payments[0].method, "20")
        self.assertEqual(core.payments[0].total, core.grand_total)

    def test_the_series_is_the_purchase_journal_and_never_skips(self):
        first = self.make_settlement()
        second = self.make_settlement()
        self.assertEqual(second.l10n_latam_document_number, "001-004-000000002")
        self.assertEqual(self._document(second).access_key[30:39], "000000002")
        regular = self.make_bill()
        self.assertEqual(regular.l10n_latam_document_number[:8], "002-001-")
        self.assertFalse(self._document(regular), "an ordinary vendor bill is not sent")
        third = self.make_settlement()
        self.assertEqual(third.l10n_latam_document_number, "001-004-000000003")
        self.assertEqual(first.l10n_latam_document_number, "001-004-000000001")

    def test_type_03_is_offered_on_an_sri_purchase_journal_only(self):
        bill = self.make_settlement(post=False)
        self.assertIn(self.doc_03, bill.l10n_latam_available_document_type_ids)
        self.assertEqual(bill.l10n_latam_document_type_id, self.doc_03)
        self.assertFalse(bill.l10n_latam_manual_document_number)
        self.assertTrue(bill.l10n_ec_sri_auto_number)
        ruc_bill = self.make_settlement(post=False, partner=self.supplier)
        available = ruc_bill.l10n_latam_available_document_type_ids
        self.assertIn(self.doc_03, available)
        self.assertIn(self.doc_01, available, "the supplier may still invoice")
        other = self.purchase_journal.copy({"name": "Compras", "code": "CMP"})
        self.assertFalse(other.l10n_ec_sri_enabled)
        plain = self.env["account.move"].new(
            {
                "move_type": "in_invoice",
                "journal_id": other.id,
                "partner_id": self.person.id,
            }
        )
        self.assertNotIn(self.doc_03, plain.l10n_latam_available_document_type_ids)
        self.assertTrue(plain.l10n_latam_manual_document_number)
        self.assertFalse(plain.l10n_ec_sri_auto_number)

    def test_the_bill_form_numbers_a_settlement_by_itself(self):
        form = Form(
            self.env["account.move"].with_context(default_move_type="in_invoice")
        )
        form.journal_id = self.purchase_journal
        form.partner_id = self.person
        form.invoice_date = "2026-10-12"
        self.assertEqual(form.l10n_latam_document_type_id, self.doc_03)
        self.assertFalse(form.l10n_latam_manual_document_number)
        with form.invoice_line_ids.new() as line:
            line.product_id = self.product
            line.price_unit = 50.0
            line.tax_ids.clear()
            line.tax_ids.add(self.tax_buy_iva15)
        bill = form.save()
        bill.action_post()
        self.assertEqual(bill.name, "LiqCo 001-004-000000001")
        self.assertEqual(bill.l10n_ec_sri_state, "signed")

    def test_the_journal_flag_is_offered_on_purchase_journals(self):
        arch = etree.fromstring(
            self.env["account.journal"]
            .get_view(self.env.ref("l10n_ec.view_account_journal_form").id)["arch"]
            .encode()
        )
        node = arch.xpath("//field[@name='l10n_ec_sri_enabled']")[0]
        for journal_type, hidden in (
            ("sale", False),
            ("purchase", False),
            ("general", False),
            ("bank", True),
        ):
            domain = json.loads(node.get("modifiers"))["invisible"]
            self.assertEqual(
                self._hidden(domain, {"type": journal_type}), hidden, journal_type
            )

    @staticmethod
    def _hidden(domain, values):
        field, operator, expected = domain[0]
        actual = values[field]
        return actual not in expected if operator == "not in" else actual != expected

    def test_a_journal_that_sends_to_the_sri_needs_its_series(self):
        journal = self.env["account.journal"].create(
            {
                "name": "Compras SRI",
                "code": "CSR",
                "type": "purchase",
                "company_id": self.company.id,
            }
        )
        with self.assertRaisesRegex(ValidationError, "emission"):
            journal.l10n_ec_sri_enabled = True
        journal.write(
            {
                "l10n_ec_entity": "002",
                "l10n_ec_emission": "009",
                "l10n_ec_sri_enabled": True,
            }
        )
        self.assertTrue(journal.l10n_ec_require_emission)

    def test_a_journal_without_the_flag_never_creates_documents(self):
        self.purchase_journal.l10n_ec_sri_enabled = False
        bill = self.make_settlement(l10n_latam_document_number="001-004-000000001")
        self.assertEqual(bill.state, "posted")
        self.assertFalse(self._document(bill))

    # -- refusals --------------------------------------------------------------------

    def test_consumidor_final_cannot_be_the_supplier(self):
        final = self.env["res.partner"].create(
            {
                "name": "Consumidor Final",
                "vat": "9999999999999",
                "l10n_latam_identification_type_id": self.env.ref("l10n_ec.ec_ruc").id,
                "country_id": self.env.ref("base.ec").id,
            }
        )
        bill = self.make_settlement(post=False, partner=final)
        with self.assertRaisesRegex(UserError, "consumidor final"):
            bill.action_post()

    def test_a_supplier_without_identification_is_refused_as_supplier(self):
        self.person.vat = False
        bill = self.make_settlement(post=False)
        with self.assertRaisesRegex(UserError, "Supplier"):
            bill.action_post()

    def test_only_iva_taxes_are_accepted(self):
        ice = self.env["account.tax"].create(
            {
                "name": "ICE test",
                "amount_type": "percent",
                "amount": 10,
                "type_tax_use": "purchase",
                "company_id": self.company.id,
                "l10n_ec_sri_ice_code": "3011",
                "tax_group_id": self.env["account.tax.group"]
                .create({"name": "ICE", "l10n_ec_type": "ice"})
                .id,
            }
        )
        bill = self.make_settlement(post=False, lines=[(10.0, 1.0, ice)])
        with self.assertRaisesRegex(UserError, "only takes IVA"):
            bill.action_post()

    def test_a_withholding_tax_on_a_line_is_not_an_iva_tax(self):
        bill = self.make_settlement(
            post=False,
            lines=[(10.0, 1.0, self.tax_buy_iva15 | self.wh_vat30)],
        )
        with self.assertRaisesRegex(UserError, "IVA"):
            bill.action_post()

    def test_a_line_without_tax_is_refused(self):
        bill = self.make_settlement(
            post=False, lines=[(10.0, 1.0, self.env["account.tax"])]
        )
        with self.assertRaisesRegex(UserError, "has no tax"):
            bill.action_post()

    def test_posting_requires_an_active_certificate(self):
        self.certificate.active = False
        bill = self.make_settlement(post=False)
        with self.assertRaisesRegex(UserError, "certificate"):
            bill.action_post()

    # -- the SRI flow ----------------------------------------------------------------

    def test_full_flow_authorization_emails_the_supplier(self):
        bill = self.make_settlement()
        doc = self._document(bill)
        self.run_cron()
        self.assertEqual(doc.state, "authorized")
        self.assertEqual(bill.l10n_ec_sri_state, "authorized")
        self.assertIn(doc.access_key, self.fake.received)
        self.assertEqual(doc.ride_state, "done")
        key = doc.access_key
        names = sorted(
            self.env["ir.attachment"]
            .search([("res_model", "=", "account.move"), ("res_id", "=", bill.id)])
            .mapped("name")
        )
        self.assertEqual(names, [key + ".pdf", key + ".xml"])
        mail = self.env["mail.mail"].search(
            [("model", "=", "account.move"), ("res_id", "=", bill.id)]
        )
        self.assertEqual(len(mail), 1)
        self.assertIn("maria@example.com", mail.email_to)
        self.assertEqual(len(mail.attachment_ids), 2)

    def test_returned_35_then_fix_and_retry_keeps_key_and_sequential(self):
        self.set_scenario("returned_35")
        bill = self.make_settlement()
        doc = self._document(bill)
        key, number = doc.access_key, bill.l10n_latam_document_number
        self.run_cron()
        self.assertEqual(doc.state, "rejected")
        self.assertEqual(bill.l10n_ec_sri_message_ids[0].identifier, "35")
        self.assertTrue(bill.l10n_ec_sri_needs_review)
        self.fake.reset()
        doc.action_retry()
        self.run_cron()
        self.assertEqual((doc.access_key, doc.state), (key, "authorized"))
        self.assertEqual(bill.l10n_latam_document_number, number)

    def test_a_rejected_liquidacion_reposted_after_a_fix_keeps_the_number(self):
        self.set_scenario("returned_35")
        bill = self.make_settlement()
        doc = self._document(bill)
        key, number = doc.access_key, bill.l10n_latam_document_number
        self.run_cron()
        self.assertEqual(doc.state, "rejected")
        bill.button_draft()
        bill.invoice_line_ids[0].price_unit = 90.0
        bill.action_post()
        self.assertEqual(bill.name, "LiqCo " + number)
        self.assertEqual(doc.access_key, key)
        self.assertEqual(doc.state, "signed")
        self.fake.reset()
        self.run_cron()
        self.assertEqual(doc.state, "authorized")

    def test_43_queries_instead_of_resending(self):
        self.set_scenario("returned_43")
        bill = self.make_settlement()
        doc = self._document(bill)
        self.run_cron()
        self.assertEqual(doc.state, "authorized")

    def test_70_waits_and_a_later_run_authorizes(self):
        self.set_scenario("processing_70", queries=2)
        bill = self.make_settlement()
        doc = self._document(bill)
        self.run_cron(rounds=1)
        self.assertNotEqual(doc.state, "authorized")
        self.run_cron()
        self.assertEqual(doc.state, "authorized")
        self.assertEqual(doc.access_key, bill.l10n_ec_sri_access_key)

    def test_not_authorized_39_is_visible_and_retryable(self):
        self.set_scenario("not_authorized_39")
        bill = self.make_settlement()
        doc = self._document(bill)
        self.run_cron()
        self.assertEqual(doc.state, "not_authorized")
        self.assertEqual(bill.l10n_ec_sri_message_ids[0].identifier, "39")

    def test_an_authorized_liquidacion_cannot_be_reset_or_cancelled(self):
        bill = self.make_settlement()
        self.run_cron()
        with self.assertRaisesRegex(UserError, "cannot be reset or cancelled"):
            bill.button_draft()
        with self.assertRaisesRegex(UserError, "cannot be reset or cancelled"):
            bill.button_cancel()

    # -- RIDE ------------------------------------------------------------------------

    def test_ride_html_prints_the_supplier_block(self):
        bill = self.make_settlement()
        self.run_cron()
        doc = self._document(bill)
        html = self._html(bill)
        for expected in (
            "LIQUIDACIÓN DE COMPRA",
            "Proveedor",
            "Persona de Prueba Tres",
            "1700000019",
            doc.access_key,
            "SUBTOTAL 15%",
        ):
            self.assertIn(expected, html)
        self.assertNotIn("Comprador", html)

    def test_ride_pdf_text(self):
        bill = self.make_settlement()
        self.run_cron()
        doc = self._document(bill)
        report = self.env["ir.actions.report"].with_context(
            force_report_rendering=True, l10n_ec_sri_real_pdf=True
        )
        pdf, _kind = report._render_qweb_pdf(REPORT, bill.ids)
        self.assertTrue(pdf.startswith(b"%PDF"))
        text = " ".join(extract_text(io.BytesIO(pdf)).split())
        for expected in (
            "LIQUIDACIÓN DE COMPRA DE BIENES Y PRESTACIÓN DE SERVICIOS",
            "001-004-000000001",
            "Persona de Prueba Tres",
            "1700000019",
            "Dirección Matriz",
            doc.access_key,
            "VALOR TOTAL",
            "184.00",
        ):
            self.assertIn(expected, text)
        self.assertNotIn("Ã", text)

    # -- interaction with the withholding --------------------------------------------

    def test_a_liquidacion_supports_a_withholding(self):
        bill = self.make_settlement()
        settlement = self._document(bill)
        self.run_cron()
        self.assertEqual(settlement.state, "authorized")
        action = self.withhold(bill, income=self.wh_income, vat=self.wh_vat30)
        move = self.env["account.move"].browse(action["res_id"])
        doc = self._document(move)
        self.assertEqual(doc.doc_type, "07")
        support = self._xml(move).find(".//docSustento")
        self.assertEqual(support.findtext("codDocSustento"), "03")
        self.assertEqual(support.findtext("numDocSustento"), "001004000000001")
        self.assertEqual(
            support.findtext("numAutDocSustento"), settlement.authorization_number
        )
        self.run_cron()
        self.assertEqual(doc.state, "authorized")
        self.assertEqual(bill.l10n_ec_withhold_count, 1)
        self.assertEqual(move.state, "posted")

    def test_the_withholding_waits_for_the_liquidacion_authorization(self):
        bill = self.make_settlement()
        with self.assertRaisesRegex(UserError, "authorized"):
            self.env["l10n_ec.sri.withhold.wizard"].create({"move_id": bill.id})

    def test_the_wizard_prefills_the_authorization_of_the_liquidacion(self):
        bill = self.make_settlement()
        self.run_cron()
        settlement = self._document(bill)
        wizard = self.env["l10n_ec.sri.withhold.wizard"].create({"move_id": bill.id})
        self.assertEqual(wizard.support_auth, settlement.authorization_number)
        other = self.make_bill()
        wizard = self.env["l10n_ec.sri.withhold.wizard"].create({"move_id": other.id})
        self.assertFalse(wizard.support_auth)
