"""The screen of a tax return: default casilleros, sections, banner, year, labels."""

from lxml import etree
from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import WithholdCommon

RETURN = "l10n_ec.sri.tax.return"
LINE = "l10n_ec.sri.tax.return.line"


@tagged("post_install", "-at_install")
class TestTaxReturnScreen(WithholdCommon):
    # -- helpers ---------------------------------------------------------------------

    def computed(self, form="104", **values):
        values = dict(
            {"form": form, "company_id": self.company.id, "year": 2026, "month": "10"},
            **values,
        )
        ret = self.env[RETURN].with_user(self.manager).create(values)
        ret.action_compute()
        return ret

    @staticmethod
    def line(ret, code):
        found = ret.line_ids.filtered(lambda line: line.code == code)
        assert len(found) == 1, code
        return found

    def sale(self):
        return self.make_invoice(invoice_date="2026-10-12")

    def shown_codes(self, ret):
        return ret.shown_line_ids.filtered(lambda line: not line.display_type).mapped(
            "code"
        )

    # -- 1. only the casilleros with a value ------------------------------------------

    def test_the_default_list_holds_only_the_casilleros_with_a_value(self):
        self.sale()
        ret = self.computed()
        shown = ret.shown_line_ids.filtered(lambda line: not line.display_type)
        self.assertTrue({"401", "411", "421"} <= set(shown.mapped("code")))
        for line in shown:
            self.assertTrue(line.value or line.typed_in, line.code)
        # informational counters and zero totals stay out
        self.assertNotIn("111", shown.mapped("code"))
        self.assertNotIn("510", shown.mapped("code"))
        self.assertLess(len(shown), 30)
        self.assertGreater(len(ret.line_ids), 100)

    def test_the_default_list_keeps_the_order_of_the_form(self):
        self.sale()
        ret = self.computed()
        sequences = ret.shown_line_ids.mapped("sequence")
        self.assertEqual(sequences, sorted(sequences))
        self.assertEqual(ret.shown_line_ids[:1].display_type, "line_section")

    def test_a_typed_in_value_stays_in_the_default_list(self):
        self.sale()
        ret = self.computed()
        self.assertNotIn("111", self.shown_codes(ret))
        self.line(ret, "111").write({"value": 7.0})
        self.assertIn("111", self.shown_codes(ret))
        # typed over with a zero it is still the taxpayer's number
        self.line(ret, "113").write({"value": 0.0, "typed_in": True})
        self.assertIn("113", self.shown_codes(ret))
        self.line(ret, "111").write({"typed_in": False})
        self.assertNotIn("111", self.shown_codes(ret))

    def test_a_new_compute_refreshes_the_default_list(self):
        ret = self.computed()
        self.assertNotIn("401", self.shown_codes(ret))
        self.sale()
        ret.action_compute()
        self.assertIn("401", self.shown_codes(ret))

    def test_the_toggle_shows_every_casillero_and_goes_back(self):
        self.sale()
        ret = self.computed()
        self.assertFalse(ret.show_all_lines)
        ret.with_user(self.manager).action_show_all_lines()
        self.assertTrue(ret.show_all_lines)
        everything = ret.all_line_ids.filtered(lambda line: not line.display_type)
        self.assertEqual(everything, ret.line_ids)
        self.assertEqual(len(everything), 152)
        ret.with_user(self.manager).action_show_filled_lines()
        self.assertFalse(ret.show_all_lines)

    def test_the_toggle_survives_a_new_compute(self):
        ret = self.computed()
        ret.with_user(self.manager).action_show_all_lines()
        ret.action_compute()
        self.assertTrue(ret.show_all_lines)

    def test_the_casillero_lists_have_no_pager(self):
        model = self.env[LINE].with_user(self.manager)
        arch = etree.fromstring(model.get_view(view_type="list")["arch"].encode())
        self.assertGreaterEqual(int(arch.get("limit", "40")), 300)

    def test_the_form_has_both_lists_and_the_toggle_buttons(self):
        model = self.env[RETURN].with_user(self.manager)
        arch = etree.fromstring(model.get_view(view_type="form")["arch"].encode())
        for name in ("shown_line_ids", "all_line_ids"):
            self.assertTrue(arch.xpath("//field[@name='%s']" % name), name)
        for name in ("action_show_all_lines", "action_show_filled_lines"):
            self.assertTrue(arch.xpath("//button[@name='%s']" % name), name)

    # -- 2. sections -----------------------------------------------------------------

    def test_a_header_row_opens_each_section_of_the_form(self):
        self.sale()
        ret = self.computed()
        rows = ret.all_line_ids.sorted("sequence")
        headers = rows.filtered("display_type")
        self.assertEqual(
            headers.mapped("section"),
            ["data", "sales", "purchases", "settlement", "imports", "payment"],
        )
        self.assertFalse(any(headers.mapped("code")))
        self.assertEqual(set(headers.mapped("display_type")), {"line_section"})
        previous = None
        for row in rows:
            if row.display_type:
                previous = row.section
            else:
                self.assertEqual(row.section, previous, row.code)
        titles = dict(
            self.env[LINE]._fields["section"]._description_selection(self.env)
        )
        for header in headers:
            self.assertEqual(header.display_label, titles[header.section])

    def test_the_103_has_its_own_sections(self):
        ret = self.computed("103")
        headers = ret.all_line_ids.sorted("sequence").filtered("display_type")
        self.assertEqual(headers.mapped("section"), ["residents", "abroad", "total"])

    def test_the_section_titles_are_the_ones_of_the_form(self):
        titles = dict(
            self.env[LINE]._fields["section"]._description_selection(self.env)
        )
        self.assertEqual(
            [titles[key] for key in ("sales", "purchases", "settlement", "payment")],
            ["Sales", "Purchases", "Tax settlement", "Payment"],
        )
        self.assertEqual(titles["imports"], "Imports and VAT withholdings")

    def test_the_default_list_shows_only_the_sections_with_a_value(self):
        self.sale()
        ret = self.computed()
        headers = ret.shown_line_ids.filtered("display_type")
        with_value = ret.shown_line_ids.filtered(lambda line: not line.display_type)
        self.assertEqual(
            sorted(headers.mapped("section")), sorted(set(with_value.mapped("section")))
        )
        self.assertIn("sales", headers.mapped("section"))
        self.assertNotIn("imports", headers.mapped("section"))
        self.assertEqual(
            len(ret.all_line_ids.filtered("display_type")), 6
        )  # all of them in the full list

    def test_the_header_rows_are_not_casilleros(self):
        self.sale()
        ret = self.computed()
        self.assertFalse(ret.line_ids.filtered("display_type"))
        header = ret.all_line_ids.filtered("display_type")[:1]
        with self.assertRaises(UserError):
            header.with_user(self.manager).write({"value": 1.0})
        for block in ret._report_sections():
            self.assertFalse([row for row in block["rows"] if row.display_type])

    # -- 3. columns --------------------------------------------------------------------

    def test_the_technical_columns_are_hidden_by_default(self):
        model = self.env[LINE].with_user(self.manager)
        arch = etree.fromstring(model.get_view(view_type="list")["arch"].encode())
        hidden = {
            node.get("name")
            for node in arch.xpath("//field[@optional='hide']")
            if node.get("optional") == "hide"
        }
        self.assertTrue(
            {"kind", "typed_in", "unverified", "move_line_count", "section"} <= hidden
        )
        visible = {
            node.get("name")
            for node in arch.xpath("//field")
            if node.get("optional") != "hide" and not node.get("column_invisible")
        }
        self.assertTrue({"code", "display_label", "value_text"} <= visible)

    # -- 6. the banner -----------------------------------------------------------------

    def test_the_banner_lists_only_unverified_casilleros_with_a_value(self):
        self.sale()
        ret = self.computed()
        # 602 is inferred but zero here: nothing to check, nothing to warn about
        self.assertTrue(self.line(ret, "602").unverified)
        self.assertFalse(self.line(ret, "602").value)
        self.assertFalse(ret.unverified_codes)
        self.assertFalse(self.computed(month="08").unverified_codes)

    def test_the_banner_names_the_unverified_totals_that_carry_a_value(self):
        bill = self.make_bill(invoice_date="2026-10-05")
        self.withhold(bill, income=self.wh_income, vat=None, date="2026-10-20")
        ret = self.computed("103")
        self.assertTrue(self.line(ret, "349").unverified)
        listed = ret.unverified_codes.split(", ")
        self.assertIn("349", listed)
        self.assertEqual(
            sorted(listed),
            sorted(
                ret.line_ids.filtered(lambda row: row.unverified and row.value).mapped(
                    "code"
                )
            ),
        )
        self.assertFalse(self.computed("103", month="08").unverified_codes)

    # -- 5. year -----------------------------------------------------------------------

    def test_the_year_is_plain_text_of_four_digits(self):
        ret = self.computed()
        self.assertEqual(self._fields_type(RETURN, "year"), "char")
        self.assertEqual(ret.year, "2026")
        self.assertEqual(ret.name, "104 2026-10")
        wizard = self.env[RETURN + ".wizard"].with_user(self.manager).create({})
        self.assertEqual(self._fields_type(RETURN + ".wizard", "year"), "char")
        self.assertRegex(wizard.year, r"^\d{4}$")

    def _fields_type(self, model, name):
        return self.env[model].fields_get([name])[name]["type"]

    def test_the_year_must_be_four_digits(self):
        for bad in ("99", "20x6", "20261", "1999", ""):
            with self.assertRaises(ValidationError, msg=bad):
                self.computed(year=bad)

    def test_the_returns_are_ordered_by_year_then_month(self):
        self.computed(year=2025, month="12")
        self.computed(year=2026, month="01")
        found = self.env[RETURN].search(
            [("company_id", "=", self.company.id), ("form", "=", "104")]
        )
        self.assertEqual(found.mapped("name"), ["104 2026-01", "104 2025-12"])

    def test_the_wizard_year_reaches_the_return(self):
        wizard = (
            self.env[RETURN + ".wizard"]
            .with_user(self.manager)
            .create({"form": "104", "year": "2026", "month": "10"})
        )
        action = wizard.action_compute()
        self.assertEqual(self.env[RETURN].browse(action["res_id"]).year, "2026")
