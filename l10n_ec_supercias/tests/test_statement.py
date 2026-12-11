"""The Supercias statements of an Ecuadorian company, through the public actions."""

import base64

from odoo import Command
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger
from psycopg2 import IntegrityError
from sri_ec.supercias.plan import Statement, plan

PRIOR, YEAR = "2024", "2025"


@tagged("post_install", "-at_install")
class TestSuperciasStatement(AccountTestInvoicingCommon):
    @classmethod
    @AccountTestInvoicingCommon.setup_country("ec")
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.manager = cls._make_user(
            "supercias_manager", "account.group_account_manager"
        )
        cls.biller = cls._make_user("supercias_biller", "account.group_account_invoice")
        acc = cls._account
        cls.bank = acc("11010202")
        cls.receivable = acc("1102050101")
        cls.equipment = acc("120108")
        cls.depreciation = acc("12011207")
        cls.capital = acc("3101")
        cls.sales = acc("410101")
        cls.cost = acc("510101")
        cls.salaries = acc("52020101")
        cls.depreciation_expense = acc("5202210107")
        # The prior year: capital in, a sale nobody closed into equity.
        cls._post("%s-06-30" % PRIOR, [(cls.bank, 3000), (cls.capital, -3000)])
        cls._post("%s-09-30" % PRIOR, [(cls.receivable, 500), (cls.sales, -500)])
        # The year: a sale, its cost, salaries, equipment and its depreciation.
        cls._post("%s-03-31" % YEAR, [(cls.receivable, 2000), (cls.sales, -2000)])
        cls._post("%s-04-30" % YEAR, [(cls.cost, 400), (cls.bank, -400)])
        cls._post("%s-05-31" % YEAR, [(cls.salaries, 300), (cls.bank, -300)])
        cls._post("%s-06-30" % YEAR, [(cls.equipment, 1200), (cls.bank, -1200)])
        cls._post(
            "%s-12-31" % YEAR,
            [(cls.depreciation_expense, 100), (cls.depreciation, -100)],
        )
        # A draft entry and an entry of the next year never count.
        cls._post("%s-07-31" % YEAR, [(cls.bank, 999), (cls.sales, -999)], post=False)
        cls._post("2026-01-15", [(cls.bank, 777), (cls.sales, -777)])

    @classmethod
    def _make_user(cls, login, group):
        return cls.env["res.users"].create(
            {
                "name": login,
                "login": login,
                "email": "%s@example.com" % login,
                "company_id": cls.company.id,
                "company_ids": [Command.set(cls.company.ids)],
                "group_ids": [
                    Command.set(
                        [cls.env.ref("base.group_user").id, cls.env.ref(group).id]
                    )
                ],
            }
        )

    @classmethod
    def _account(cls, code):
        account = (
            cls.env["account.account"]
            .with_company(cls.company)
            .search(
                [("code", "=", code), ("company_ids", "in", cls.company.id)], limit=1
            )
        )
        assert account, "the l10n_ec chart has no account %s" % code
        return account

    @classmethod
    def _post(cls, date, amounts, post=True):
        move = cls.env["account.move"].create(
            {
                "move_type": "entry",
                "date": date,
                "journal_id": cls.company_data["default_journal_misc"].id,
                "line_ids": [
                    Command.create(
                        {
                            "account_id": account.id,
                            "debit": max(amount, 0),
                            "credit": max(-amount, 0),
                            "name": "supercias test",
                        }
                    )
                    for account, amount in amounts
                ],
            }
        )
        if post:
            move.action_post()
        return move

    def _statement(self, year=YEAR):
        return (
            self.env["l10n_ec.supercias.statement"]
            .with_user(self.manager)
            .create({"company_id": self.company.id, "year": year})
        )

    def _computed(self):
        statement = self._statement()
        statement.action_compute()
        return statement

    def _values(self, statement, report):
        lines = statement.line_ids.filtered(lambda line: line.report == report)
        return {line.code: line.value for line in lines}

    def _download(self, statement, report):
        method = getattr(statement, "action_download_%s" % report)
        action = method()
        attachment = self.env["ir.attachment"].search(
            [
                ("res_model", "=", "l10n_ec.supercias.statement"),
                ("res_id", "=", statement.id),
                ("name", "=", "Supercias-%s-%s.txt" % (report.upper(), statement.year)),
            ]
        )
        self.assertEqual(len(attachment), 1)
        self.assertEqual(action["type"], "ir.actions.act_url")
        self.assertIn("/web/content/%s" % attachment.id, action["url"])
        self.assertEqual(attachment.mimetype, "text/plain")
        return base64.b64decode(attachment.datas).decode("utf-8")

    # --- S2: ESF ------------------------------------------------------------------

    def test_esf_reads_posted_balances_up_to_the_end_of_the_year(self):
        statement = self._computed()
        esf = self._values(statement, "esf")
        self.assertEqual(statement.state, "computed")
        self.assertEqual(esf["1010103"], 1100.0)  # bank: 3000 - 400 - 300 - 1200
        self.assertEqual(esf["10102050201"], 2500.0)  # receivables of both years
        self.assertEqual(esf["1020108"], 1200.0)
        self.assertEqual(esf["1020112"], -100.0)  # contra account, like its (-) row
        self.assertEqual(esf["1"], 4700.0)
        self.assertEqual(esf["30101"], 3000.0)
        self.assertEqual(esf["30701"], 1200.0)  # 2000 - 400 - 300 - 100
        self.assertEqual(esf["30601"], 500.0)  # the prior year sale
        self.assertEqual(esf["3"], 4700.0)
        self.assertEqual(statement.cuadre_difference, 0.0)
        self.assertFalse(statement.warning_ids.filtered(lambda w: w.kind == "cuadre"))

    def _allocate(self, date, amount):
        """Move the result of a year to the accumulated results."""
        return self._post(
            date, [(self._account("3701"), amount), (self._account("3601"), -amount)]
        )

    def _assert_results(self, accumulated, current):
        statement = self._computed()
        esf = self._values(statement, "esf")
        self.assertEqual(esf["30601"], accumulated)
        self.assertEqual(esf["30602"], 0.0)
        self.assertEqual(esf["30701"], current)
        self.assertEqual(esf["30702"], 0.0)
        self.assertEqual(statement.cuadre_difference, 0.0)

    def test_a_result_allocated_in_its_own_year_stays_accumulated(self):
        self._allocate("%s-12-31" % PRIOR, 500)
        self._assert_results(accumulated=500.0, current=1200.0)

    def test_a_result_allocated_the_year_after_stays_accumulated(self):
        self._allocate("%s-03-31" % YEAR, 500)
        self._assert_results(accumulated=500.0, current=1200.0)

    def test_a_reversed_allocation_of_an_earlier_year_stays_accumulated(self):
        allocation = self._allocate("%s-12-31" % PRIOR, 500)
        allocation._reverse_moves([{"date": "%s-05-31" % YEAR}], cancel=True)
        self._assert_results(accumulated=500.0, current=1200.0)

    def test_offsetting_allocations_in_the_year_settle_prior_first(self):
        self._post("%s-10-31" % PRIOR, [(self.salaries, 1000), (self.bank, -1000)])
        self._allocate("%s-03-31" % YEAR, -500)
        self._allocate("%s-06-30" % YEAR, 1200)
        self._assert_results(accumulated=700.0, current=0.0)

    def test_an_allocation_posted_and_reversed_in_the_year_changes_nothing(self):
        allocation = self._allocate("%s-03-31" % YEAR, 500)
        allocation._reverse_moves([{"date": "%s-05-31" % YEAR}], cancel=True)
        self._assert_results(accumulated=500.0, current=1200.0)

    def test_allocating_one_mixed_earlier_year_keeps_the_other_accumulated(self):
        self._post("2023-06-30", [(self.salaries, 300), (self.bank, -300)])
        self._allocate("%s-03-31" % YEAR, 500)
        self._assert_results(accumulated=200.0, current=1200.0)

    def test_closed_prior_loss_and_closed_current_profit_stay_apart(self):
        result_account = self._account("3701")
        self._post("%s-10-31" % PRIOR, [(self.salaries, 1000), (self.bank, -1000)])
        self._post(
            "%s-12-31" % PRIOR,
            [(self.sales, 500), (self.salaries, -1000), (result_account, 500)],
        )
        self._post(
            "%s-12-31" % YEAR,
            [
                (self.sales, 2000),
                (self.cost, -400),
                (self.salaries, -300),
                (self.depreciation_expense, -100),
                (result_account, -1200),
            ],
        )
        statement = self._computed()
        esf = self._values(statement, "esf")
        self.assertEqual(esf["30601"], 0.0)
        self.assertEqual(esf["30602"], -500.0)
        self.assertEqual(esf["30701"], 1200.0)
        self.assertEqual(esf["30702"], 0.0)
        self.assertEqual(statement.cuadre_difference, 0.0)

    def test_a_reinstated_allocation_and_a_current_loss_allocation_settle_both(self):
        self._post("%s-08-31" % YEAR, [(self.salaries, 1700), (self.bank, -1700)])
        allocation = self._allocate("%s-03-31" % YEAR, 500)
        reversal = allocation._reverse_moves([{"date": "%s-05-31" % YEAR}], cancel=True)
        reversal._reverse_moves([{"date": "%s-06-30" % YEAR}], cancel=True)
        self._allocate("%s-12-31" % YEAR, -500)
        self._assert_results(accumulated=0.0, current=0.0)

    def test_an_allocation_with_an_expense_line_is_not_a_closing(self):
        self._post(
            "%s-03-31" % YEAR,
            [
                (self._account("3701"), 500),
                (self._account("3601"), -500),
                (self.salaries, 20),
                (self.bank, -20),
            ],
        )
        self._assert_results(accumulated=500.0, current=1180.0)

    def test_the_inventory_variation_is_a_cost_of_the_year(self):
        variation, stock = self._account("110310"), self._account("110306")
        self._post("%s-12-31" % YEAR, [(variation, 600), (stock, -600)])
        statement = self._computed()
        eri = self._values(statement, "eri")
        self.assertEqual(eri["5010101"], 1000.0)  # with the 400 of the base cost
        self.assertEqual(eri["501"], 1000.0)
        self.assertEqual(eri["801"], 600.0)
        self.assertEqual(self._values(statement, "esf")["30701"], 600.0)
        self.assertNotIn("unknown_code", statement.warning_ids.mapped("kind"))

    def test_comprehensive_income_booked_in_equity_is_a_warning(self):
        surplus = self._account("3502")
        self._post("%s-12-31" % PRIOR, [(self.equipment, 40), (surplus, -40)])
        statement = self._computed()
        self.assertNotIn("oci", statement.warning_ids.mapped("kind"))
        self._post("%s-12-31" % YEAR, [(self.equipment, 1000), (surplus, -1000)])
        statement.action_compute()
        self.assertEqual(self._values(statement, "esf")["30502"], 1040.0)
        eri = self._values(statement, "eri")
        self.assertEqual(eri["800"], 0.0)
        self.assertEqual(eri["801"], 1200.0)
        warning = statement.warning_ids.filtered(lambda w: w.kind == "oci")
        self.assertEqual(warning.account_id, surplus)
        self.assertEqual(warning.report, "eri")

    def test_lines_follow_the_plan_with_hierarchy_and_drill_down(self):
        statement = self._computed()
        esf = statement.line_ids.filtered(lambda line: line.report == "esf")
        self.assertEqual(
            esf.sorted("sequence").mapped("code"),
            [row.code for row in plan(Statement.ESF)],
        )
        by_code = {line.code: line for line in esf}
        self.assertEqual(by_code["1"].level, 0)
        self.assertTrue(by_code["1"].is_total)
        self.assertGreater(by_code["1010103"].level, by_code["101"].level)
        self.assertFalse(by_code["1010103"].is_total)
        self.assertTrue(by_code["1010103"].indented_name.startswith("\u2003\u2003"))
        self.assertEqual(by_code["1010103"].account_count, 1)
        self.assertEqual(by_code["1"].indented_name, by_code["1"].name)
        self.assertEqual(by_code["1010103"].account_ids, self.bank)
        action = by_code["1010103"].action_drill_down()
        lines = self.env["account.move.line"].search(action["domain"])
        self.assertEqual(lines.account_id, self.bank)
        self.assertEqual(sum(lines.mapped("balance")), 1100.0)

    # --- S3: ERI ------------------------------------------------------------------

    def test_eri_reads_the_movements_of_the_year(self):
        statement = self._computed()
        eri = self._values(statement, "eri")
        self.assertEqual(eri["401"], 2000.0)
        self.assertEqual(eri["501"], 400.0)
        self.assertEqual(eri["502"], 400.0)
        self.assertEqual(eri["402"], 1600.0)
        line_402 = statement.line_ids.filtered(
            lambda line: line.report == "eri" and line.code == "402"
        )
        self.assertTrue(line_402.inferred)
        self.assertIn("402", statement.unverified_codes)
        sales = statement.line_ids.filtered(
            lambda line: line.report == "eri" and line.code == "40101"
        )
        action = sales.action_drill_down()
        lines = self.env["account.move.line"].search(action["domain"])
        self.assertEqual(sum(lines.mapped("balance")), -2000.0)  # 2025 only

    def _close_year(self, target_code="3701"):
        return self._post(
            "%s-12-31" % YEAR,
            [
                (self.sales, 2000),
                (self.cost, -400),
                (self.salaries, -300),
                (self.depreciation_expense, -100),
                (self._account(target_code), -1200),
            ],
        )

    def test_eri_excludes_year_end_closing_entry(self):
        closing = self._close_year()
        statement = self._computed()
        eri = self._values(statement, "eri")
        self.assertEqual(eri["401"], 2000.0)
        self.assertEqual(eri["501"], 400.0)
        self.assertEqual(eri["707"], 1200.0)
        self.assertEqual(eri["801"], 1200.0)
        esf = self._values(statement, "esf")
        self.assertEqual(esf["30701"], 1200.0)
        self.assertEqual(statement.cuadre_difference, 0.0)
        warning = statement.warning_ids.filtered(lambda w: w.kind == "closing")
        self.assertEqual(len(warning), 1)
        self.assertEqual(warning.report, "eri")
        self.assertIn(closing.name, warning.message)
        sales = statement.line_ids.filtered(
            lambda line: line.report == "eri" and line.code == "40101"
        )
        lines = self.env["account.move.line"].search(
            sales.action_drill_down()["domain"]
        )
        self.assertEqual(sum(lines.mapped("balance")), -2000.0)

    def test_eri_excludes_closing_into_accumulated_results(self):
        self._close_year("3601")
        eri = self._values(self._computed(), "eri")
        self.assertEqual(eri["401"], 2000.0)
        self.assertEqual(eri["501"], 400.0)
        self.assertEqual(eri["707"], 1200.0)
        self.assertEqual(eri["801"], 1200.0)

    def test_mixed_closing_entry_stays_in_eri_with_warning(self):
        mixed = self._post(
            "%s-12-31" % YEAR,
            [
                (self.sales, 2000),
                (self.cost, -400),
                (self.salaries, -300),
                (self.depreciation_expense, -100),
                (self._account("210702"), -300),
                (self._account("3701"), -900),
            ],
        )
        statement = self._computed()
        eri = self._values(statement, "eri")
        self.assertEqual(eri["401"], 0.0)
        self.assertEqual(eri["501"], 0.0)
        self.assertEqual(eri["707"], 0.0)
        warning = statement.warning_ids.filtered(lambda w: w.kind == "closing")
        self.assertEqual(len(warning), 1)
        self.assertIn(mixed.name, warning.message)
        self.assertIn("includes it", warning.message)

    def test_mixed_closing_that_distributes_the_whole_result_is_warned(self):
        mixed = self._post(
            "%s-12-31" % YEAR,
            [
                (self.sales, 2000),
                (self.cost, -400),
                (self.salaries, -300),
                (self.depreciation_expense, -100),
                (self._account("3701"), -1200),
                (self._account("3701"), 1200),
                (self._account("210702"), -1200),
            ],
        )
        warning = self._computed().warning_ids.filtered(lambda w: w.kind == "closing")
        self.assertEqual(len(warning), 1)
        self.assertIn(mixed.name, warning.message)
        self.assertIn("includes it", warning.message)

    def test_reclassification_with_an_empty_results_line_stays_in_the_eri(self):
        self._post(
            "%s-09-30" % YEAR,
            [(self.salaries, 100), (self.cost, -100), (self._account("3701"), 0)],
        )
        statement = self._computed()
        eri = self._values(statement, "eri")
        self.assertEqual(eri["501"], 300.0)
        self.assertEqual(eri["502"], 500.0)
        self.assertFalse(statement.warning_ids.filtered(lambda w: w.kind == "closing"))

    def test_expense_paid_by_owner_stays_in_eri_without_closing_warning(self):
        self._post("%s-09-30" % YEAR, [(self.salaries, 50), (self.capital, -50)])
        statement = self._computed()
        eri = self._values(statement, "eri")
        self.assertEqual(eri["502"], 450.0)
        self.assertEqual(eri["707"], 1150.0)
        self.assertFalse(statement.warning_ids.filtered(lambda w: w.kind == "closing"))

    def test_reversed_closing_entry_keeps_the_eri_unchanged(self):
        closing = self._close_year()
        closing._reverse_moves([{"date": "%s-12-31" % YEAR}], cancel=True)
        eri = self._values(self._computed(), "eri")
        self.assertEqual(eri["401"], 2000.0)
        self.assertEqual(eri["501"], 400.0)
        self.assertEqual(eri["707"], 1200.0)
        self.assertEqual(eri["801"], 1200.0)

    # --- S5: account mapping ------------------------------------------------------

    def test_accounts_default_to_the_crosswalk_code(self):
        bank = self.bank.with_company(self.company)
        self.assertFalse(bank.l10n_ec_supercias_code)
        self.assertEqual(bank.l10n_ec_supercias_code_default, "1010103")
        self.assertEqual(bank._l10n_ec_supercias_effective_code(), "1010103")

    def test_a_typed_code_moves_the_balance_to_that_row(self):
        self.bank.l10n_ec_supercias_code = "1010101"
        self.assertEqual(
            self.bank.with_company(self.company)._l10n_ec_supercias_effective_code(),
            "1010101",
        )
        esf = self._values(self._computed(), "esf")
        self.assertEqual(esf["1010101"], 1100.0)
        self.assertEqual(esf["1010103"], 0.0)

    def test_an_invalid_typed_code_is_refused(self):
        with self.assertRaisesRegex(ValidationError, "99999"):
            self.bank.l10n_ec_supercias_code = "99999"

    def test_an_account_without_code_is_a_warning_and_left_out(self):
        orphan = self.env["account.account"].create(
            {"code": "990001", "name": "Orphan", "account_type": "asset_current"}
        )
        self._post("%s-08-31" % YEAR, [(orphan, 50), (self.capital, -50)])
        statement = self._computed()
        warning = statement.warning_ids.filtered(lambda w: w.kind == "unmapped")
        self.assertEqual(warning.account_id, orphan)
        self.assertIn("990001", warning.message)
        # S6: the cuadre is off by the orphan and the download still works.
        self.assertEqual(statement.cuadre_difference, -50.0)
        self.assertTrue(statement.warning_ids.filtered(lambda w: w.kind == "cuadre"))
        self.assertTrue(self._download(statement, "esf"))

    # --- S1 / S6: the TXT download -------------------------------------------------

    def test_the_download_has_one_line_per_plan_row(self):
        statement = self._statement()
        content = self._download(statement, "esf")  # computes a draft first
        self.assertEqual(statement.state, "computed")
        lines = content.splitlines()
        self.assertEqual(
            [line.split(" ")[0] for line in lines],
            [row.code for row in plan(Statement.ESF)],
        )
        self.assertIn("1010103 1100.00", lines)
        self.assertIn("1020112 -100.00", lines)
        self.assertIn("30701 1200.00", lines)
        eri = self._download(statement, "eri").splitlines()
        self.assertEqual(len(eri), len(plan(Statement.ERI)))
        self.assertIn("402 1600.00", eri)
        self.assertIn("40102 0.00", eri)
        # A second download replaces the attachment instead of adding one.
        self._download(statement, "esf")

    def test_another_year_drops_the_computed_rows(self):
        statement = self._computed()
        self.assertEqual(statement.warning_count, len(statement.warning_ids))
        statement.action_download_esf()
        statement.year = PRIOR
        # The file of the old year must not stay on the statement of the new one.
        self.assertFalse(
            self.env["ir.attachment"].search(
                [("res_model", "=", statement._name), ("res_id", "=", statement.id)]
            )
        )
        self.assertEqual(statement.state, "draft")
        self.assertFalse(statement.line_ids)
        self.assertFalse(statement.warning_ids)
        self.assertFalse(statement.computed_on)
        statement.action_compute()
        esf = self._values(statement, "esf")
        self.assertEqual(esf["30701"], 500.0)  # the 2024 result is now the current one
        self.assertEqual(esf["30601"], 0.0)

    def test_recompute_replaces_the_lines(self):
        statement = self._computed()
        count = len(statement.line_ids)
        self.assertEqual(count, len(plan(Statement.ESF)) + len(plan(Statement.ERI)))
        warnings = len(statement.warning_ids)
        statement.action_compute()
        self.assertEqual(len(statement.line_ids), count)
        self.assertEqual(len(statement.warning_ids), warnings)

    # --- S7: access ---------------------------------------------------------------

    def test_one_statement_per_company_and_year(self):
        self._statement()
        duplicate = self.assertRaises(IntegrityError)
        with duplicate, mute_logger("odoo.sql_db"), self.cr.savepoint():
            self._statement()

    def test_the_year_has_four_digits(self):
        with self.assertRaisesRegex(ValidationError, "four digits"):
            self._statement(year="25")

    def test_only_accounting_managers_read_statements(self):
        statement = self._computed()
        with self.assertRaises(AccessError):
            statement.with_user(self.biller).read(["year"])
        with self.assertRaises(AccessError):
            self.env["l10n_ec.supercias.statement"].with_user(self.biller).create(
                {"company_id": self.company.id, "year": "2023"}
            )
