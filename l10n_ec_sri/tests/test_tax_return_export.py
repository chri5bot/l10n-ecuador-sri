"""PDF and XLSX exports of a tax return."""

import io

import xlrd
from pdfminer.high_level import extract_text

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import TaxFormCommon


@tagged("post_install", "-at_install")
class TestTaxReturnExport(TaxFormCommon):
    def computed(self, form="104"):
        ret = (
            self.env["l10n_ec.sri.tax.return"]
            .with_user(self.manager)
            .create(
                {
                    "form": form,
                    "company_id": self.company.id,
                    "year": 2026,
                    "month": "10",
                }
            )
        )
        ret.action_compute()
        return ret

    def pdf_text(self, ret):
        report = self.env["ir.actions.report"].with_context(
            force_report_rendering=True, l10n_ec_sri_real_pdf=True
        )
        pdf, _kind = report._render_qweb_pdf("l10n_ec_sri.report_tax_return", ret.ids)
        self.assertTrue(pdf.startswith(b"%PDF"))
        return extract_text(io.BytesIO(pdf))

    def html(self, ret):
        html, _kind = self.env["ir.actions.report"]._render_qweb_html(
            "l10n_ec_sri.report_tax_return", ret.ids
        )
        return html.decode()

    def workbook(self, ret):
        action = ret.action_export_xlsx()
        self.assertEqual(action["type"], "ir.actions.act_url")
        attachment = self.env["ir.attachment"].search(
            [("res_model", "=", ret._name), ("res_id", "=", ret.id)]
        )
        self.assertEqual(len(attachment), 1)
        self.assertIn(str(attachment.id), action["url"])
        self.assertTrue(attachment.name.endswith(".xlsx"))
        return xlrd.open_workbook(file_contents=attachment.raw)

    def test_the_pdf_renders_with_the_casilleros_and_the_unverified_marker(self):
        self.sale()
        ret = self.computed()
        text = self.pdf_text(ret)
        for expected in ("104", "2026-10", "411", "200.00", "421", "30.00", "409"):
            self.assertIn(expected, text)
        self.assertIn("por verificar", self.html(ret).lower())

    def test_the_html_lists_only_casilleros_with_a_value_and_the_manual_ones_typed(
        self,
    ):
        self.sale()
        ret = self.computed()
        ret.line_ids.filtered(lambda line: line.code == "601").write({"value": 12.0})
        html = self.html(ret)
        self.assertIn("Ventas locales netas", html)
        self.assertNotIn("Importaciones brutas de bienes", html)
        self.assertIn("12.00", html)

    def test_the_pdf_of_a_103_has_the_retention_code_table(self):
        bill = self.bill()
        self.withhold(bill, income=self.wh_income, date="2026-10-20")
        ret = self.computed("103")
        text = self.pdf_text(ret)
        for expected in ("103", "303", "200.00", "20.00"):
            self.assertIn(expected, text)

    @staticmethod
    def rows(sheet):
        """The rows of a sheet keyed by their first column (text cells only)."""
        found = {}
        for index in range(sheet.nrows):
            row = sheet.row_values(index)
            if row[0] != "":
                found[str(row[0])] = row
        return found

    def test_the_xlsx_has_the_casilleros_values_and_the_marker(self):
        self.sale()
        ret = self.computed()
        sheet = self.workbook(ret).sheet_by_index(0)
        rows = self.rows(sheet)
        self.assertEqual(rows["411"][2], 200.0)
        self.assertEqual(rows["421"][2], 30.0)
        self.assertIn("Ventas locales netas", rows["411"][1])
        self.assertTrue(rows["602"][3])  # the unverified marker column
        self.assertFalse(rows["411"][3])
        self.assertEqual(sheet.cell_value(0, 0).split()[0], "104")

    def test_the_xlsx_of_a_103_has_the_code_sheet_and_the_cross_check_sheet(self):
        bill = self.bill()
        self.withhold(bill, income=self.wh_income, date="2026-10-20")
        ret = self.computed("103")
        book = self.workbook(ret)
        self.assertEqual(book.nsheets, 3)
        codes = self.rows(book.sheet_by_index(1))
        self.assertEqual(codes["303"][2], 200.0)
        self.assertEqual(codes["303"][3], 20.0)

    def test_the_xlsx_marks_typed_in_values_and_lists_the_discrepancies(self):
        self.sale()  # not authorized: the ATS leaves it out
        ret = self.computed()
        ret.line_ids.filtered(lambda line: line.code == "601").write({"value": 12.0})
        book = self.workbook(ret)
        rows = self.rows(book.sheet_by_index(0))
        self.assertEqual(rows["601"][2], 12.0)
        self.assertEqual(rows["601"][4], "Typed in")
        check = book.sheet_by_index(1)
        self.assertIn("Differences", check.cell_value(0, 0))
        self.assertGreater(check.nrows, 4)

    def test_exporting_again_replaces_the_previous_workbook(self):
        ret = self.computed()
        self.workbook(ret)
        self.workbook(ret)  # the helper asserts there is exactly one attachment

    def test_a_form_that_was_not_calculated_cannot_be_exported(self):
        ret = (
            self.env["l10n_ec.sri.tax.return"]
            .with_user(self.manager)
            .create(
                {
                    "form": "104",
                    "company_id": self.company.id,
                    "year": 2026,
                    "month": "10",
                }
            )
        )
        with self.assertRaises(UserError):
            ret.action_export_xlsx()
        with self.assertRaises(UserError):
            ret.action_print_pdf()

    def test_only_accounting_managers_export(self):
        ret = self.computed()
        with self.assertRaises(AccessError):
            ret.with_user(self.accountant).action_export_xlsx()
        with self.assertRaises(AccessError):
            ret.with_user(self.accountant).action_print_pdf()

    def test_the_print_action_points_at_the_report(self):
        ret = self.computed()
        action = ret.action_print_pdf()
        self.assertEqual(action["report_name"], "l10n_ec_sri.report_tax_return")
        self.assertEqual(action["context"]["active_ids"], ret.ids)
