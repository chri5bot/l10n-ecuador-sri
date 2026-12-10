"""The ``l10n_ec.sri.tax.return`` model: compute, manual casilleros, drill-down."""

from decimal import Decimal

from lxml import etree
from psycopg2 import IntegrityError

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, tagged
from odoo.tools import mute_logger

from .common import TaxFormCommon

D = Decimal


@tagged("post_install", "-at_install")
class TestTaxReturn(TaxFormCommon):
    # -- helpers ---------------------------------------------------------------------

    def new_return(self, form="104", user=None, **values):
        values = dict(
            {"form": form, "company_id": self.company.id, "year": 2026, "month": "10"},
            **values,
        )
        return (
            self.env["l10n_ec.sri.tax.return"]
            .with_user(user or self.manager)
            .create(values)
        )

    def computed(self, form="104", **kwargs):
        ret = self.new_return(form, **kwargs)
        ret.action_compute()
        return ret

    @staticmethod
    def line(ret, code):
        found = ret.line_ids.filtered(lambda line: line.code == code)
        assert len(found) == 1, code
        return found

    # -- compute ---------------------------------------------------------------------

    def test_compute_fills_the_casilleros_of_the_period(self):
        self.sale()
        ret = self.computed()
        self.assertEqual(ret.state, "computed")
        self.assertTrue(ret.computed_on)
        self.assertEqual(ret.name, "104 2026-10")
        for code, value in (("401", 200.0), ("411", 200.0), ("421", 30.0)):
            self.assertAlmostEqual(self.line(ret, code).value, value, places=2)
        line = self.line(ret, "411")
        self.assertEqual(line.concept, "460")  # Table 1 of the XML/JSON guide
        self.assertIn("Ventas locales netas", line.label)
        self.assertEqual(line.kind, "net")

    def test_rows_are_grouped_in_sections_in_the_order_of_the_form(self):
        ret = self.computed()
        sections = []
        for line in ret.line_ids.sorted("sequence"):
            if not sections or sections[-1] != line.section:
                sections.append(line.section)
        self.assertEqual(len(sections), len(set(sections)))
        self.assertGreaterEqual(len(sections), 4)
        sales = self.line(ret, "411").section
        purchases = self.line(ret, "510").section
        self.assertNotEqual(sales, purchases)
        self.assertLess(self.line(ret, "411").sequence, self.line(ret, "510").sequence)

    def test_values_with_an_inferred_formula_are_marked_as_unverified(self):
        self.sale()
        ret = self.computed()
        self.assertTrue(self.line(ret, "602").unverified)  # suggested, not stated
        self.assertFalse(self.line(ret, "429").unverified)  # the instructivo shows it
        self.assertFalse(self.line(ret, "409").unverified)  # printed on the form
        self.assertFalse(self.line(ret, "411").unverified)
        # typing over the suggestion makes it the taxpayer's number
        self.line(ret, "602").write({"value": 5.0})
        self.assertFalse(self.line(ret, "602").unverified)
        self.assertNotIn("602", ret.unverified_codes or "")

    def test_compute_again_replaces_the_values_and_keeps_one_record(self):
        self.sale()
        ret = self.computed()
        self.sale(invoice_date="2026-10-20")
        ret.action_compute()
        self.assertAlmostEqual(self.line(ret, "411").value, 400.0, places=2)
        again = self.env["l10n_ec.sri.tax.return"].search(
            [("company_id", "=", self.company.id), ("form", "=", "104")]
        )
        self.assertEqual(again, ret)

    def test_there_is_one_return_per_company_form_and_period(self):
        self.new_return()
        with self.assertRaises(IntegrityError):
            with mute_logger("odoo.sql_db"), self.cr.savepoint():
                self.new_return()

    def test_the_period_must_be_valid(self):
        with self.assertRaises(ValidationError):
            self.new_return(year=99)

    def test_the_warnings_of_the_collector_are_kept(self):
        tax = self.tax_iva15.copy({"name": "IVA sin etiquetas"})
        (tax.invoice_repartition_line_ids | tax.refund_repartition_line_ids).write(
            {"tag_ids": [(5, 0, 0)]}
        )
        self.sale(lines=[(100.0, 1.0, tax, 0.0)])
        ret = self.computed()
        self.assertIn("IVA sin etiquetas", ret.warnings)

    # -- manual casilleros -------------------------------------------------------------

    def test_a_manual_casillero_is_editable_and_recomputes_the_totals(self):
        self.sale()
        ret = self.computed()
        self.assertAlmostEqual(self.line(ret, "485").value, 0.0, places=2)
        manual = self.line(ret, "484")
        self.assertEqual(manual.kind, "manual")
        self.assertFalse(manual.typed_in)
        self.assertAlmostEqual(manual.value, 30.0, places=2)  # defaults to 482
        manual.write({"value": 10.0})
        self.assertTrue(manual.typed_in)
        self.assertAlmostEqual(self.line(ret, "485").value, 20.0, places=2)
        self.assertAlmostEqual(self.line(ret, "499").value, 10.0, places=2)

    def test_typed_values_survive_a_new_compute_and_can_be_reset(self):
        self.sale()
        ret = self.computed()
        suggested = self.line(ret, "601").value
        manual = self.line(ret, "601")
        manual.write({"value": 55.5})
        ret.action_compute()
        self.assertAlmostEqual(self.line(ret, "601").value, 55.5, places=2)
        self.assertTrue(self.line(ret, "601").typed_in)
        self.line(ret, "601").write({"typed_in": False})
        self.assertAlmostEqual(self.line(ret, "601").value, suggested, places=2)

    def test_a_computed_casillero_cannot_be_edited(self):
        self.sale()
        ret = self.computed()
        for code in ("411", "429", "563"):
            with self.assertRaises(UserError):
                self.line(ret, code).write({"value": 1.0})

    # -- drill-down --------------------------------------------------------------------

    def test_drill_down_opens_the_move_lines_that_fed_the_casillero(self):
        invoice = self.sale()
        ret = self.computed()
        line = self.line(ret, "411")
        self.assertEqual(line.move_line_ids, invoice.invoice_line_ids)
        self.assertEqual(line.move_line_count, 1)
        action = line.action_drill_down()
        self.assertEqual(action["res_model"], "account.move.line")
        found = self.env["account.move.line"].search(action["domain"])
        self.assertEqual(found, invoice.invoice_line_ids)
        tax = self.line(ret, "421").action_drill_down()
        self.assertEqual(
            self.env["account.move.line"].search(tax["domain"]),
            invoice.line_ids.filtered("tax_line_id"),
        )

    def test_a_casillero_without_lines_has_nothing_to_drill_into(self):
        ret = self.computed()
        self.assertEqual(self.line(ret, "411").move_line_count, 0)
        with self.assertRaises(UserError):
            self.line(ret, "411").action_drill_down()

    # -- the 103 -----------------------------------------------------------------------

    def test_the_103_lists_base_and_withheld_by_retention_code(self):
        _bill, entry = self.issue(income=self.wh_income)
        ret = self.computed("103")
        self.assertEqual(ret.name, "103 2026-10")
        self.assertAlmostEqual(self.line(ret, "303").value, 200.0, places=2)
        self.assertAlmostEqual(self.line(ret, "353").value, 20.0, places=2)
        self.assertAlmostEqual(self.line(ret, "499").value, 20.0, places=2)
        self.assertTrue(self.line(ret, "349").unverified)
        self.assertFalse(self.line(ret, "499").unverified)
        row = ret.code_ids
        self.assertEqual(row.code, "303")
        self.assertEqual(row.casillero, "303")
        self.assertAlmostEqual(row.base, 200.0, places=2)
        self.assertAlmostEqual(row.withheld, 20.0, places=2)
        self.assertEqual(row.move_line_ids.move_id, entry)
        self.assertEqual(row.action_drill_down()["res_model"], "account.move.line")

    def test_the_103_payment_chain_is_manual(self):
        ret = self.computed("103")
        for code in ("890", "999"):
            self.assertEqual(self.line(ret, code).kind, "manual")

    def test_the_104_has_no_per_code_table(self):
        self.sale()
        self.assertFalse(self.computed().code_ids)

    # -- the wizard ----------------------------------------------------------------------

    def test_the_wizard_computes_and_opens_the_return(self):
        self.sale()
        wizard = (
            self.env["l10n_ec.sri.tax.return.wizard"]
            .with_user(self.manager)
            .create({"form": "104", "year": 2026, "month": "10"})
        )
        action = wizard.action_compute()
        ret = self.env["l10n_ec.sri.tax.return"].browse(action["res_id"])
        self.assertEqual(ret.state, "computed")
        self.assertAlmostEqual(self.line(ret, "411").value, 200.0, places=2)
        again = wizard.action_compute()
        self.assertEqual(again["res_id"], ret.id)

    def test_the_wizard_defaults_to_the_previous_month(self):
        wizard = (
            self.env["l10n_ec.sri.tax.return.wizard"].with_user(self.manager).new({})
        )
        today = self.env["l10n_ec.sri.tax.return.wizard"]._default_period()
        self.assertEqual((wizard.year, wizard.month), (today[0], today[1]))
        self.assertEqual(wizard.form, "104")

    def test_views_load(self):
        model = self.env["l10n_ec.sri.tax.return"].with_user(self.manager)
        for view_type in ("tree", "form", "search"):
            self.assertTrue(model.get_view(view_type=view_type)["arch"], view_type)
        ret = self.computed()
        with Form(ret.with_user(self.manager)) as form:
            self.assertEqual(form.form, "104")
        lines = self.env["l10n_ec.sri.tax.return.line"].with_user(self.manager)
        for view_type in ("tree", "form", "search"):
            self.assertTrue(lines.get_view(view_type=view_type)["arch"], view_type)
        wizard = self.env["l10n_ec.sri.tax.return.wizard"].with_user(self.manager)
        self.assertTrue(wizard.get_view(view_type="form")["arch"])

    def test_every_button_of_the_views_calls_a_method_of_the_model(self):
        for xml_id in (
            "view_sri_tax_return_form",
            "view_sri_tax_return_line_tree",
            "view_sri_tax_return_wizard_form",
        ):
            view = self.env.ref("l10n_ec_sri." + xml_id)
            model = self.env[view.model]
            arch = etree.fromstring(view.arch.encode())
            # Buttons of the view itself; the ones of an inline list belong to its model.
            buttons = arch.xpath(
                "//header/button | //footer/button | /tree/button | /form/button"
            )
            for button in buttons:
                if button.get("type") == "object":
                    self.assertTrue(
                        hasattr(model, button.get("name")), (xml_id, button.get("name"))
                    )

    def test_the_menus_sit_under_accounting_reporting(self):
        reporting = self.env.ref("account.menu_finance_reports")
        manager = self.env.ref("account.group_account_manager")
        for xml_id, action in (
            ("menu_sri_tax_returns", "action_sri_tax_return"),
            ("menu_sri_tax_return_wizard", "action_sri_tax_return_wizard"),
        ):
            menu = self.env.ref("l10n_ec_sri." + xml_id)
            self.assertEqual(menu.parent_id, reporting)
            self.assertEqual(menu.groups_id, manager)
            self.assertEqual(menu.action, self.env.ref("l10n_ec_sri." + action))

    def test_the_list_action_opens_tree_and_form(self):
        action = self.env.ref("l10n_ec_sri.action_sri_tax_return")
        self.assertEqual(action.view_mode, "tree,form")

    # -- access ----------------------------------------------------------------------------

    def test_only_accounting_managers_use_the_returns(self):
        ret = self.computed()
        with self.assertRaises(AccessError):
            self.env["l10n_ec.sri.tax.return"].with_user(self.accountant).search([])
        with self.assertRaises(AccessError):
            ret.with_user(self.accountant).action_compute()
        with self.assertRaises(AccessError):
            self.env["l10n_ec.sri.tax.return.line"].with_user(self.accountant).search(
                []
            )
        with self.assertRaises(AccessError):
            self.env["l10n_ec.sri.tax.return.wizard"].with_user(self.accountant).create(
                {"form": "104", "year": 2026, "month": "10"}
            )

    def test_returns_are_company_scoped(self):
        other = self.company_data_2["company"]
        ret = self.computed()
        manager2 = self.env["res.users"].create(
            {
                "name": "Manager 2",
                "login": "tax_manager_2",
                "company_id": other.id,
                "company_ids": [(6, 0, other.ids)],
                "groups_id": [
                    (
                        6,
                        0,
                        [
                            self.env.ref("account.group_account_manager").id,
                        ],
                    )
                ],
            }
        )
        seen = self.env["l10n_ec.sri.tax.return"].with_user(manager2).search([])
        self.assertNotIn(ret, seen)
        with self.assertRaises(AccessError):
            ret.with_user(manager2).action_compute()
        wizard = (
            self.env["l10n_ec.sri.tax.return.wizard"]
            .with_user(manager2)
            .create(
                {
                    "form": "104",
                    "year": 2026,
                    "month": "10",
                    "company_id": self.company.id,
                }
            )
        )
        with self.assertRaises(AccessError):
            wizard.action_compute()
