import io
from datetime import timedelta
from unittest.mock import patch

from lxml import etree
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, tagged
from pdfminer.high_level import extract_text
from sri_ec.access_key import parse_access_key
from sri_ec.signing import verify_xml
from sri_ec.xsd.validate import validate

from .common import WithholdCommon

REPORT_MODEL = "odoo.addons.base.models.ir_actions_report.IrActionsReport"
QUERY_BUDGET_WITHHOLD = 80  # measured: 64 queries to issue and post a withholding


@tagged("post_install", "-at_install")
class TestWithholding(WithholdCommon):
    def _document(self, move):
        return move.l10n_ec_sri_document_id

    def _xml(self, move):
        return etree.fromstring(self._document(move)._get_signed_xml())

    def _rows(self, move):
        tags = (
            "codigo",
            "codigoRetencion",
            "baseImponible",
            "porcentajeRetener",
            "valorRetenido",
        )
        return [
            [r.findtext(tag) for tag in tags]
            for r in self._xml(move).iterfind(".//retencion")
        ]

    def _withhold(self, bill=None, **values):
        bill = bill or self.make_bill()
        action = self.withhold(
            bill,
            income=values.pop("income", self.wh_income),
            vat=values.pop("vat", self.wh_vat30),
            **values,
        )
        return bill, self.env["account.move"].browse(action["res_id"])

    def _reject(self, move):
        doc = self._document(move)
        self.fake.set_scenario(doc.access_key, "returned_35")
        self.process(doc)
        self.assertEqual(doc.state, "rejected")
        return doc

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
        signed = doc._get_signed_xml()
        self.assertTrue(verify_xml(signed))
        validate(signed, "07", "2.0.0")
        self.assertEqual(self.fake.received, {})

    def test_xml_carries_the_supporting_document_and_the_rows(self):
        bill, move = self._withhold()
        root = self._xml(move)
        self.assertEqual(root.tag, "comprobanteRetencion")
        info = root.find("infoCompRetencion")
        self.assertEqual(info.findtext("identificacionSujetoRetenido"), "1760999920001")
        self.assertEqual(info.findtext("tipoIdentificacionSujetoRetenido"), "04")
        self.assertEqual(info.findtext("parteRel"), "NO")
        self.assertEqual(info.findtext("periodoFiscal"), move.date.strftime("%m/%Y"))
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
        self.assertEqual(
            self._rows(move),
            [
                ["1", "303", "200.00", "10.00", "20.00"],
                ["2", "1", "30.00", "30.00", "9.00"],
            ],
        )
        extra = {
            f.get("nombre"): f.text
            for f in root.iterfind("infoAdicional/campoAdicional")
        }
        self.assertEqual(extra["Email"], "proveedor@example.com")
        self.assertEqual(extra["RUC Proveedor"], "1790012345001")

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
            [
                {"price_unit": 100.0, "quantity": 1},
                {"price_unit": 50.0, "quantity": 2},
            ]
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
            [
                {"price_unit": 100.0, "quantity": 1},
                {"price_unit": 50.0, "quantity": 1, "tax_ids": self.tax_buy_0},
            ]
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
        doc = self.process(self._document(move))
        self.assertEqual(doc.state, "authorized")
        self.assertEqual(doc.ride_state, "done")
        self.assertIn(b"comprobanteRetencion", self.fake.received[doc.access_key])
        attachments = self.env["ir.attachment"].search(
            [("res_model", "=", "account.move"), ("res_id", "=", move.id)]
        )
        self.assertEqual(
            sorted(
                a.name[-4:] for a in attachments if a.name.endswith((".xml", ".pdf"))
            ),
            [".pdf", ".xml"],
        )
        mail = self.env["mail.mail"].search(
            [("model", "=", "account.move"), ("res_id", "=", move.id)]
        )
        self.assertEqual(len(mail), 1)
        self.assertIn("proveedor@example.com", mail.email_to + mail.recipient_ids.email)
        self.assertEqual(len(mail.attachment_ids), 2)
        self.assertIn("Ret 001-003-000000001", mail.subject)

    # -- rejection, resend ------------------------------------------------------

    def test_devuelta_is_visible_and_retry_keeps_the_number_and_key(self):
        _bill, move = self._withhold()
        doc = self._document(move)
        key, name = doc.access_key, move.name
        self._reject(move)
        self.assertEqual(move.l10n_ec_sri_state, "rejected")
        self.assertEqual(move.l10n_ec_sri_message_ids.mapped("identifier"), ["35"])
        self.assertIn("35", move.l10n_ec_sri_error_help)
        self.fake.set_scenario(key, "authorized")
        move.action_l10n_ec_sri_retry()
        self.assertEqual(doc.state, "authorized")
        self.assertEqual((doc.access_key, move.name), (key, name))

    def test_reset_to_draft_and_repost_keeps_number_key_and_reconciliation(self):
        bill, move = self._withhold()
        doc = self._document(move)
        key, name = doc.access_key, move.name
        self._reject(move)
        move.button_draft()
        self.assertEqual(bill.amount_residual, 230.0)
        self.fake.reset()
        move.action_post()
        self.assertEqual((move.name, doc.access_key), (name, key))
        self.assertEqual(bill.amount_residual, 201.0)
        self.assertEqual(doc.state, "signed")
        self.process(doc)
        self.assertEqual(doc.state, "authorized")

    def test_authorized_retencion_cannot_be_reset_or_cancelled(self):
        _bill, move = self._withhold()
        self.process(self._document(move))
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
        self.assertNotEqual(
            self._document(first).access_key, self._document(second).access_key
        )

    # -- RIDE -------------------------------------------------------------------

    def _html(self, move):
        report = self.env["ir.actions.report"]._get_report_from_name(
            "l10n_ec_sri.report_ride"
        )
        html, _kind = report._render_qweb_html(report.report_name, move.ids)
        return html.decode()

    def test_ride_prints_the_withholding_table(self):
        bill, move = self._withhold()
        doc = self.process(self._document(move))
        html = self._html(move)
        for text in (
            "COMPROBANTE DE RETENCIÓN",
            "001-003-000000001",
            doc.access_key,
            doc.authorization_number,
            "Prueba Núñez Cinco",
            "1760999920001",
            "FACTURA",
            bill.l10n_latam_document_number,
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

    def test_real_pdf_has_the_withholding_data_and_accents(self):
        _bill, move = self._withhold()
        self.process(self._document(move))
        # wkhtmltopdf fetches assets from report.url: point it to a closed port.
        self.env["ir.config_parameter"].sudo().set_param(
            "report.url", "http://127.0.0.1:1"
        )
        report = self.env["ir.actions.report"].with_context(force_report_rendering=True)
        pdf, _kind = report._render_qweb_pdf("l10n_ec_sri.report_ride", move.ids)
        self.assertTrue(pdf.startswith(b"%PDF"))
        text = extract_text(io.BytesIO(pdf))
        self.assertIn("COMPROBANTE DE RETENCIÓN", text)
        self.assertIn("Núñez Cinco", text)
        self.assertIn("TOTAL RETENIDO", text)
        self.assertNotIn("Ã", text)

    def test_ride_failure_keeps_the_authorization_and_regenerates(self):
        _bill, move = self._withhold()
        doc = self._document(move)
        with patch(
            REPORT_MODEL + "._render_qweb_pdf",
            side_effect=RuntimeError("wkhtmltopdf exploded"),
        ):
            self.process(doc)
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
        wizard = self.withhold(self.make_bill(), post_wizard=False)
        with self.assertRaisesRegex(UserError, "Select"):
            wizard.action_confirm()

    def test_a_bill_is_withheld_once_until_the_retencion_is_cancelled(self):
        bill, move = self._withhold()
        self.assertEqual(bill.l10n_ec_withhold_count, 1)
        with self.assertRaisesRegex(UserError, "already"):
            self.withhold(bill, income=self.wh_income)
        self._reject(move)
        move.button_draft()
        move.button_cancel()
        self.assertEqual(bill.l10n_ec_withhold_count, 0)
        again = self.withhold(bill, income=self.wh_income)
        new = self.env["account.move"].browse(again["res_id"])
        self.assertEqual(new.name, "Ret 001-003-000000002")

    def test_bill_with_withholding_taxes_is_refused(self):
        bill = self.make_bill(
            [
                {
                    "price_unit": 100.0,
                    "quantity": 1,
                    "tax_ids": self.tax_buy_15 | self.wh_income,
                }
            ]
        )
        with self.assertRaisesRegex(UserError, "withholding taxes"):
            self.env["l10n_ec.sri.withhold.wizard"].create({"move_id": bill.id})

    def test_supplier_without_identification_is_refused(self):
        bill = self.make_bill()
        self.supplier.vat = False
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
        from ..tools import builder

        self.assertEqual(builder.retention_code(self.wh_income), ("1", "303"))
        self.assertEqual(builder.retention_code(self.wh_vat30), ("2", "1"))
        zero_vat = self._wh_tax("withhold_vat_purchase", amount=0)
        self.assertEqual(builder.retention_code(zero_vat), ("2", "7"))
        with self.assertRaisesRegex(UserError, "not a purchase withholding"):
            builder.retention_code(self.tax_buy_15)
        self.wh_vat30.amount = -25.0
        with self.assertRaisesRegex(UserError, "percentage"):
            builder.retention_code(self.wh_vat30)

    def test_tax_without_an_account_is_refused(self):
        bill = self.make_bill()
        tax = self.wh_income
        tax.invoice_repartition_line_ids.filtered(
            lambda r: r.repartition_type == "tax"
        ).account_id = False
        tax.tax_group_id.tax_payable_account_id = False
        with self.assertRaisesRegex(UserError, "no account"):
            self.withhold(bill, income=tax)

    def test_company_must_be_ecuadorian(self):
        bill = self.make_bill()
        self.company.country_id = self.env.ref("base.us")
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
        with self.assertRaises(ValidationError):
            self.withhold_journal.l10n_ec_emission = False

    def test_certificate_is_required_before_posting(self):
        bill = self.make_bill()
        self.certificate.is_active = False
        self.addCleanup(self.certificate.write, {"is_active": True})
        with self.assertRaisesRegex(UserError, "certificate"):
            self.withhold(bill, income=self.wh_income)
        self.assertFalse(bill.l10n_ec_withhold_ids)

    def test_core_validation_errors_are_shown_to_the_user(self):
        bill = self.make_bill()
        yesterday = bill.invoice_date - timedelta(days=1)
        with self.assertRaisesRegex(UserError, "cannot be after"):
            self.withhold(bill, income=self.wh_income, date=yesterday)

    def test_income_tax_without_ats_code_is_refused(self):
        bill = self.make_bill()
        self.wh_income.l10n_ec_code_ats = False
        with self.assertRaisesRegex(UserError, "ATS"):
            self.withhold(bill, income=self.wh_income)

    # -- fields and views -------------------------------------------------------

    def test_support_code_authorization_and_related_party(self):
        self.supplier.l10n_ec_sri_related_party = True
        auth = "1" * 49
        _bill, move = self._withhold(support_code="02", support_auth=auth)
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
        wizard = self.env["l10n_ec.sri.withhold.wizard"].search(
            [("move_id", "=", bill.id)], order="id desc", limit=1
        )
        self.assertEqual(wizard.line_ids.income_tax_id, self.wh_income)
        self.assertFalse(bill.l10n_ec_withhold_ids)  # the Form only built the wizard

    def test_accountant_can_issue_a_withholding(self):
        bill = self.make_bill()
        wizard = (
            self.env["l10n_ec.sri.withhold.wizard"]
            .with_user(self.accountant)
            .create({"move_id": bill.id})
        )
        wizard.line_ids.income_tax_id = self.wh_income
        move = self.env["account.move"].browse(wizard.action_confirm()["res_id"])
        self.assertEqual(move.state, "posted")
        lines = move.l10n_ec_withhold_line_ids.with_user(self.accountant)
        self.assertEqual(lines.mapped("code"), ["303"])
        with self.assertRaises(AccessError):
            lines.unlink()

    def test_spanish_translations_are_loaded(self):
        self.env["res.lang"]._activate_lang("es_EC")
        self.env["ir.module.module"]._load_module_terms(
            ["l10n_ec_sri"], ["es_EC"], overwrite=True
        )
        wizard = self.env["l10n_ec.sri.withhold.wizard"].with_context(lang="es_EC")
        self.assertEqual(
            wizard.fields_get(["support_code"])["support_code"]["string"],
            "Tipo de sustento",
        )
        action = self.make_bill().with_context(lang="es_EC").action_l10n_ec_withhold()
        self.assertEqual(action["name"], "Retención")

    # -- performance ------------------------------------------------------------

    def test_withholding_post_query_budget(self):
        self.withhold(self.make_bill(), income=self.wh_income, vat=self.wh_vat30)
        wizard = self.withhold(
            self.make_bill(),
            income=self.wh_income,
            vat=self.wh_vat30,
            post_wizard=False,
        )
        with self.assertQueryCount(QUERY_BUDGET_WITHHOLD):
            action = wizard.action_confirm()
            self.env.flush_all()
        move = self.env["account.move"].browse(action["res_id"])
        self.assertEqual(move.l10n_ec_sri_state, "signed")
