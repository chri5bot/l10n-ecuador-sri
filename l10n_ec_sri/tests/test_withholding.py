import io
from unittest import mock

from lxml import etree
from pdfminer.high_level import extract_text

from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged

from sri_ec.access_key import parse_access_key
from sri_ec.signing import verify_xml
from sri_ec.xsd.validate import validate

from .common import WithholdCommon

REPORT = "l10n_ec_sri.action_report_ride"


@tagged("post_install", "-at_install")
class TestWithholding(WithholdCommon):
    def _document(self, move):
        return move.l10n_ec_sri_document_id

    def _xml(self, move):
        return etree.fromstring(self._document(move)._get_signed_xml())

    def _rows(self, move):
        root = self._xml(move)
        return [
            [
                r.findtext(tag)
                for tag in (
                    "codigo",
                    "codigoRetencion",
                    "baseImponible",
                    "porcentajeRetener",
                    "valorRetenido",
                )
            ]
            for r in root.iterfind(".//retencion")
        ]

    def _withhold(self, bill=None, **kw):
        bill = bill or self.make_bill()
        action = self.withhold(
            bill,
            income=kw.pop("income", self.wh_income),
            vat=kw.pop("vat", self.wh_vat30),
            **kw,
        )
        return bill, self.env["account.move"].browse(action["res_id"])

    # -- the happy path ---------------------------------------------------------

    def test_wizard_issues_a_signed_retencion(self):
        bill, move = self._withhold()
        doc = self._document(move)
        self.assertEqual(move.state, "posted")
        self.assertEqual(move.move_type, "entry")
        self.assertEqual(move.name, "Ret 001-003-000000001")
        self.assertEqual(move.partner_id, self.supplier)
        self.assertEqual(move.l10n_ec_withhold_origin_id, bill)
        self.assertEqual(doc.state, "signed")
        self.assertEqual(doc.doc_type, "07")
        parsed = parse_access_key(doc.access_key)
        self.assertEqual(parsed.doc_type.value, "07")
        self.assertEqual(parsed.sequential, "000000001")
        self.assertEqual(parsed.emission_point, "003")
        self.assertTrue(verify_xml(doc._get_signed_xml()))
        validate(doc._get_signed_xml(), "07", "2.0.0")
        self.assertFalse(self.fake.received)

    def test_xml_carries_the_supporting_document_and_the_rows(self):
        bill, move = self._withhold()
        root = self._xml(move)
        self.assertEqual(root.tag, "comprobanteRetencion")
        self.assertEqual(
            root.findtext("infoCompRetencion/identificacionSujetoRetenido"),
            "1760999920001",
        )
        self.assertEqual(
            root.findtext("infoCompRetencion/tipoIdentificacionSujetoRetenido"), "04"
        )
        self.assertEqual(root.findtext("infoCompRetencion/parteRel"), "NO")
        self.assertEqual(
            root.findtext("infoCompRetencion/periodoFiscal"),
            move.date.strftime("%m/%Y"),
        )
        doc = root.find("docsSustento/docSustento")
        self.assertEqual(doc.findtext("codSustento"), "01")
        self.assertEqual(doc.findtext("codDocSustento"), "01")
        self.assertEqual(
            doc.findtext("numDocSustento"),
            bill.l10n_latam_document_number.replace("-", ""),
        )
        self.assertEqual(doc.findtext("totalSinImpuestos"), "200.00")
        self.assertEqual(doc.findtext("importeTotal"), "230.00")
        self.assertEqual(doc.findtext("pagos/pago/formaPago"), "20")
        # renta 10% over 200.00 and IVA 30% over the 30.00 of IVA
        self.assertEqual(
            self._rows(move),
            [
                ["1", "303", "200.00", "10.00", "20.00"],
                ["2", "1", "30.00", "30.00", "9.00"],
            ],
        )
        fields = {
            f.get("nombre"): f.text
            for f in root.iterfind("infoAdicional/campoAdicional")
        }
        self.assertEqual(fields["Email"], "proveedor@example.com")
        self.assertEqual(fields["RUC Proveedor"], "1790012345001")

    def test_entry_is_reconciled_against_the_bill_payable(self):
        bill, move = self._withhold()
        self.assertEqual(bill.amount_total, 230.0)
        self.assertEqual(bill.amount_residual, 201.0)
        self.assertEqual(bill.payment_state, "partial")
        payable = move.line_ids.filtered(lambda line: line.debit)
        self.assertEqual(len(payable), 1)
        self.assertEqual(payable.debit, 29.0)
        self.assertEqual(payable.account_id.account_type, "liability_payable")
        self.assertEqual(payable.partner_id, self.supplier)
        self.assertTrue(payable.reconciled)
        credits = move.line_ids.filtered(lambda line: line.credit)
        self.assertEqual(sorted(credits.mapped("credit")), [9.0, 20.0])
        self.assertTrue(all(credits.mapped("tax_tag_ids")))
        self.assertEqual(sum(move.line_ids.mapped("balance")), 0.0)

    def test_total_vat_withholding_settles_the_vat_part(self):
        bill, move = self._withhold(vat=self.wh_vat100, income=None)
        self.assertEqual(self._rows(move), [["2", "3", "30.00", "100.00", "30.00"]])
        self.assertEqual(bill.amount_residual, 200.0)

    def test_rows_with_the_same_tax_are_added_up(self):
        bill = self.make_bill(
            [(100.0, 1.0, self.tax_buy_iva15), (50.0, 2.0, self.tax_buy_iva15)]
        )
        _bill, move = self._withhold(bill)
        self.assertEqual(
            self._rows(move),
            [
                ["1", "303", "200.00", "10.00", "20.00"],
                ["2", "1", "30.00", "30.00", "9.00"],
            ],
        )

    def test_each_line_can_use_its_own_taxes(self):
        bill = self.make_bill(
            [(100.0, 1.0, self.tax_buy_iva15), (50.0, 1.0, self.tax_buy_iva0)]
        )
        wizard = self.withhold(bill, post_wizard=False)
        first, second = wizard.line_ids
        first.income_tax_id = self.wh_income
        second.income_tax_id = self.wh_income_2
        second.vat_tax_id = self.wh_vat30  # zero IVA: nothing to withhold
        move = self.env["account.move"].browse(wizard.action_confirm()["res_id"])
        self.assertEqual(
            self._rows(move),
            [
                ["1", "303", "100.00", "10.00", "10.00"],
                ["1", "307", "50.00", "3.00", "1.50"],
            ],
        )

    def test_authorized_full_flow_with_ride_and_email(self):
        _bill, move = self._withhold()
        self.run_cron()
        doc = self._document(move)
        self.assertEqual(doc.state, "authorized")
        self.assertEqual(doc.ride_state, "done")
        key = doc.access_key
        names = sorted(
            self.env["ir.attachment"]
            .search([("res_model", "=", "account.move"), ("res_id", "=", move.id)])
            .mapped("name")
        )
        self.assertEqual(names, [key + ".pdf", key + ".xml"])
        mail = self.env["mail.mail"].search(
            [("model", "=", "account.move"), ("res_id", "=", move.id)]
        )
        self.assertEqual(len(mail), 1)
        self.assertIn("proveedor@example.com", mail.email_to)
        self.assertEqual(
            sorted(mail.attachment_ids.mapped("name")), [key + ".pdf", key + ".xml"]
        )

    # -- rejection, resend ------------------------------------------------------

    def test_devuelta_is_visible_and_retry_keeps_the_number_and_key(self):
        self.set_scenario("returned_35")
        _bill, move = self._withhold()
        doc = self._document(move)
        key, name = doc.access_key, move.name
        self.run_cron()
        self.assertEqual(doc.state, "rejected")
        self.assertTrue(move.l10n_ec_sri_needs_review)
        self.assertTrue(move.l10n_ec_sri_message_ids)
        self.assertEqual(move.l10n_ec_sri_message_ids[0].identifier, "35")
        self.fake.reset()
        doc.action_retry()
        self.run_cron()
        self.assertEqual(doc.state, "authorized")
        self.assertEqual((doc.access_key, move.name), (key, name))

    def test_reset_to_draft_and_repost_keeps_number_key_and_reconciliation(self):
        self.set_scenario("returned_35")
        bill, move = self._withhold()
        doc = self._document(move)
        key, name = doc.access_key, move.name
        self.run_cron()
        self.fake.reset()
        move.button_draft()
        self.assertEqual(bill.amount_residual, 230.0)
        move.action_post()
        self.assertEqual((move.name, doc.access_key), (name, key))
        self.assertEqual(bill.amount_residual, 201.0)
        self.assertEqual(doc.state, "signed")
        self.run_cron()
        self.assertEqual(doc.state, "authorized")

    def test_authorized_retencion_cannot_be_reset_or_cancelled(self):
        _bill, move = self._withhold()
        self.run_cron()
        with self.assertRaises(UserError):
            move.button_draft()
        with self.assertRaises(UserError):
            move.button_cancel()

    def test_sequence_is_per_emission_point_and_never_repeats(self):
        _b1, first = self._withhold()
        _b2, second = self._withhold()
        self.assertEqual(
            [first.name, second.name],
            ["Ret 001-003-000000001", "Ret 001-003-000000002"],
        )
        self.run_cron()
        self.assertNotEqual(
            self._document(first).access_key, self._document(second).access_key
        )

    # -- RIDE -------------------------------------------------------------------

    def test_ride_prints_the_withholding_table(self):
        _bill, move = self._withhold()
        self.run_cron()
        html = (
            self.env["ir.actions.report"]
            ._render_qweb_html(REPORT, move.ids)[0]
            .decode()
        )
        doc = self._document(move)
        for text in (
            "COMPROBANTE DE RETENCIÓN",
            "Ret 001-003-000000001".replace("Ret ", ""),
            doc.access_key,
            doc.authorization_number,
            "Prueba Núñez Cinco",
            "1760999920001",
            "FACTURA",
            bill_number(_bill),
            "RENTA",
            "IVA",
            "303",
            "200.00",
            "10.00",
            "20.00",
            "30.00",
            "9.00",
            "TOTAL RETENIDO",
            "29.00",
            "RUC Proveedor",
            "data:image/png;base64,",
        ):
            self.assertIn(text, html)
        self.assertNotIn("SUBTOTAL", html)

    def test_ride_failure_keeps_the_authorization_and_regenerates(self):
        _bill, move = self._withhold()
        doc = self._document(move)
        failing = mock.patch.object(
            type(self.env["ir.actions.report"]),
            "_render_qweb_pdf",
            side_effect=RuntimeError("wkhtmltopdf exploded"),
        )
        with failing:
            doc.action_send()
            doc.action_check()
        self.assertEqual(doc.state, "authorized")
        self.assertEqual(doc.ride_state, "pending")
        self.assertIn("RIDE could not be generated", move.message_ids[0].body)
        doc.action_regenerate_ride()
        self.assertEqual(doc.ride_state, "done")
        self.assertEqual(
            self.env["mail.mail"].search_count(
                [("model", "=", "account.move"), ("res_id", "=", move.id)]
            ),
            1,
        )

    def test_real_pdf_has_the_withholding_data_and_accents(self):
        _bill, move = self._withhold()
        self.run_cron()
        report = self.env["ir.actions.report"].with_context(
            force_report_rendering=True, l10n_ec_sri_real_pdf=True
        )
        pdf, _kind = report._render_qweb_pdf(REPORT, move.ids)
        self.assertTrue(pdf.startswith(b"%PDF"))
        text = extract_text(io.BytesIO(pdf))
        self.assertIn("COMPROBANTE DE RETENCIÓN", text)
        self.assertIn("Núñez Cinco", text)
        self.assertIn("TOTAL RETENIDO", text)
        self.assertNotIn("Ã", text)

    # -- validations ------------------------------------------------------------

    def test_wizard_needs_a_posted_vendor_bill(self):
        draft = self.make_bill(post=False)
        with self.assertRaises(UserError):
            self.env["l10n_ec.sri.withhold.wizard"].create({"move_id": draft.id})
        invoice = self.make_invoice()
        with self.assertRaises(UserError):
            self.env["l10n_ec.sri.withhold.wizard"].create({"move_id": invoice.id})

    def test_bill_action_opens_the_wizard(self):
        bill = self.make_bill()
        action = bill.action_l10n_ec_withhold()
        self.assertEqual(action["res_model"], "l10n_ec.sri.withhold.wizard")
        self.assertEqual(action["context"]["default_move_id"], bill.id)

    def test_nothing_selected_is_refused(self):
        bill = self.make_bill()
        wizard = self.withhold(bill, post_wizard=False)
        with self.assertRaisesRegex(UserError, "Select"):
            wizard.action_confirm()

    def test_a_bill_is_withheld_once_until_the_retencion_is_cancelled(self):
        bill, move = self._withhold()
        self.assertEqual(bill.l10n_ec_withhold_count, 1)
        with self.assertRaisesRegex(UserError, "already"):
            self.withhold(bill, income=self.wh_income)
        self.set_scenario("returned_35")
        self.run_cron()
        self.assertEqual(self._document(move).state, "rejected")
        move.button_draft()
        move.button_cancel()
        self.assertEqual(bill.l10n_ec_withhold_count, 0)
        again = self.withhold(bill, income=self.wh_income)
        new = self.env["account.move"].browse(again["res_id"])
        self.assertEqual(new.name, "Ret 001-003-000000002")

    def test_bill_with_withholding_taxes_is_refused(self):
        bill = self.make_bill([(100.0, 1.0, self.tax_buy_iva15 | self.wh_income)])
        with self.assertRaisesRegex(UserError, "withholding taxes"):
            self.env["l10n_ec.sri.withhold.wizard"].create({"move_id": bill.id})

    def test_supplier_without_identification_is_refused(self):
        bill = self.make_bill()
        self.supplier.vat = False
        self.supplier.l10n_latam_identification_type_id = self.env.ref(
            "l10n_latam_base.it_vat"
        )
        wizard = self.withhold(bill, income=self.wh_income, post_wizard=False)
        with self.assertRaisesRegex(UserError, "identification"):
            wizard.action_confirm()

    def test_journal_must_be_an_sri_withholding_journal(self):
        bill = self.make_bill()
        other = self.env["account.journal"].create(
            {
                "name": "Otros",
                "code": "OTR",
                "type": "general",
                "company_id": self.company.id,
            }
        )
        with self.assertRaises(UserError):
            self.withhold(bill, income=self.wh_income, journal_id=other.id)

    def test_retention_code_rules(self):
        from ..models import mapping

        self.assertEqual(mapping.retention_code(self.wh_income), ("1", "303"))
        self.assertEqual(mapping.retention_code(self.wh_vat30), ("2", "1"))
        with self.assertRaisesRegex(UserError, "not a purchase withholding"):
            mapping.retention_code(self.tax_buy_iva15)
        self.wh_vat30.amount = -25.0
        with self.assertRaisesRegex(UserError, "percentage"):
            mapping.retention_code(self.wh_vat30)

    def test_tax_without_an_account_is_refused(self):
        bill = self.make_bill()
        tax = self.wh_income
        repartition = tax.invoice_repartition_line_ids.filtered(
            lambda r: r.repartition_type == "tax"
        )
        repartition.account_id = False
        with self.assertRaisesRegex(UserError, "no account"):
            self.withhold(bill, income=tax)

    def test_company_must_be_ecuadorian(self):
        bill = self.make_bill()
        self.company.account_fiscal_country_id = self.env.ref("base.us")
        with self.assertRaisesRegex(UserError, "Ecuadorian"):
            self.env["l10n_ec.sri.withhold.wizard"].create({"move_id": bill.id})

    def test_withholding_journal_requires_emission_series(self):
        self.assertTrue(self.withhold_journal.l10n_ec_require_emission)
        other = self.env["account.journal"].create(
            {
                "name": "Otros",
                "code": "OT2",
                "type": "general",
                "company_id": self.company.id,
            }
        )
        self.assertFalse(other.l10n_ec_require_emission)

    def test_journal_needs_its_series(self):
        from odoo.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            self.withhold_journal.l10n_ec_emission = False

    def test_certificate_is_required_before_posting(self):
        bill = self.make_bill()
        self.certificate.unlink()
        with self.assertRaisesRegex(UserError, "certificate"):
            self.withhold(bill, income=self.wh_income)
        self.assertFalse(bill.l10n_ec_withhold_ids)

    def test_core_validation_errors_are_shown_to_the_user(self):
        bill = self.make_bill()
        self.cr.execute(
            "UPDATE account_move SET name = %s WHERE id = %s", ("Fact 12-3", bill.id)
        )
        bill.invalidate_recordset()
        with self.assertRaisesRegex(UserError, "number"):
            self.withhold(bill, income=self.wh_income)

    def test_income_tax_without_ats_code_is_refused(self):
        bill = self.make_bill()
        self.wh_income.l10n_ec_code_ats = False
        with self.assertRaisesRegex(UserError, "ATS"):
            self.withhold(bill, income=self.wh_income)

    # -- fields and views -------------------------------------------------------

    def test_support_code_authorization_and_related_party(self):
        self.supplier.l10n_ec_sri_related_party = True
        bill = self.make_bill()
        auth = "1" * 49
        _b, move = self._withhold(bill, support_code="02", support_auth=auth)
        root = self._xml(move)
        self.assertEqual(root.findtext("infoCompRetencion/parteRel"), "SI")
        self.assertEqual(root.findtext(".//codSustento"), "02")
        self.assertEqual(root.findtext(".//numAutDocSustento"), auth)

    def test_bill_form_shows_the_withholding_button_and_count(self):
        bill, move = self._withhold()
        view = self.env["account.move"].get_view(
            self.env.ref("account.view_move_form").id
        )["arch"]
        self.assertIn("action_l10n_ec_withhold", view)
        self.assertEqual(bill.l10n_ec_withhold_ids, move)
        action = bill.action_l10n_ec_view_withholds()
        self.assertEqual(action["res_id"], move.id)

    def test_partner_form_has_the_related_party_flag(self):
        arch = self.env["res.partner"].get_view(
            self.env.ref("base.view_partner_form").id
        )["arch"]
        self.assertIn("l10n_ec_sri_related_party", arch)

    def test_wizard_form_defaults(self):
        bill = self.make_bill()
        with Form(
            self.env["l10n_ec.sri.withhold.wizard"].with_context(
                default_move_id=bill.id
            )
        ) as form:
            self.assertEqual(form.journal_id, self.withhold_journal)
            self.assertEqual(form.support_code, "01")
            self.assertEqual(len(form.line_ids), 1)
            with form.line_ids.edit(0) as line:
                line.income_tax_id = self.wh_income
        move = self.env["account.move"].search(
            [("l10n_ec_withhold_origin_id", "=", bill.id)]
        )
        self.assertFalse(move)  # the Form only built the wizard
        wizard = self.env["l10n_ec.sri.withhold.wizard"].search(
            [("move_id", "=", bill.id)], order="id desc", limit=1
        )
        self.assertEqual(wizard.line_ids.income_tax_id, self.wh_income)

    def test_accountant_can_issue_a_withholding(self):
        bill = self.make_bill()
        wizard = (
            self.env["l10n_ec.sri.withhold.wizard"]
            .with_user(self.sri_biller)
            .create({"move_id": bill.id})
        )
        wizard.line_ids.income_tax_id = self.wh_income
        action = wizard.action_confirm()
        move = self.env["account.move"].browse(action["res_id"])
        self.assertEqual(move.state, "posted")
        lines = move.l10n_ec_withhold_line_ids.with_user(self.sri_biller)
        self.assertEqual(lines.mapped("code"), ["303"])
        with self.assertRaises(AccessError):
            lines.unlink()


def bill_number(bill):
    return bill.l10n_latam_document_number
