from unittest import mock

import psycopg2.errors
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from sri_ec.catalogs import DEFAULT_SUPPORT_CODE, support_code_choices

from ..tools import builder
from .common import WithholdCommon


@tagged("post_install", "-at_install")
class TestWithholdingIntegrity(WithholdCommon):
    """Guards around the withholding entry, its rows, the bill and the journal."""

    def _issue(self, bill=None, **kw):
        bill = bill or self.make_bill()
        action = self.withhold(
            bill,
            income=kw.pop("income", self.wh_income),
            vat=kw.pop("vat", self.wh_vat30),
            **kw,
        )
        return bill, self.env["account.move"].browse(action["res_id"])

    def _reject_and_reset(self, move):
        doc = move.l10n_ec_sri_document_id
        self.fake.set_scenario(doc.access_key, "returned_35")
        self.process(doc)
        self.assertEqual(doc.state, "rejected")
        move.button_draft()
        self.assertEqual(move.state, "draft")

    def _pay(self, bill, amount=None):
        values = {"amount": amount} if amount else {}
        self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=bill.ids
        ).create(values)._create_payments()

    # -- 1. rows are not mutable over RPC ---------------------------------------

    def test_biller_cannot_write_or_create_rows(self):
        _bill, move = self._issue()
        line = move.l10n_ec_withhold_line_ids[0]
        as_biller = line.with_user(self.accountant)
        with self.assertRaises(AccessError):
            as_biller.write({"base": 1.0})
        with self.assertRaises(AccessError):
            self.env["l10n_ec.sri.withhold.line"].with_user(self.accountant).create(
                {
                    "move_id": move.id,
                    "tax_id": line.tax_id.id,
                    "kind": "1",
                    "code": "303",
                    "base": 1.0,
                    "rate": 10.0,
                }
            )
        self.assertEqual(line.base, 200.0)

    def test_rows_of_an_issued_withholding_are_frozen_even_for_managers(self):
        _bill, move = self._issue()
        line = move.l10n_ec_withhold_line_ids[0]
        as_manager = line.with_user(self.manager)
        with self.assertRaisesRegex(UserError, "draft"):
            as_manager.write({"code": "999"})
        with self.assertRaisesRegex(UserError, "draft"):
            line.sudo().write({"base": 5.0})
        with self.assertRaisesRegex(UserError, "draft"):
            as_manager.unlink()
        with self.assertRaisesRegex(UserError, "draft"):
            self.env["l10n_ec.sri.withhold.line"].sudo().create(
                {
                    "move_id": move.id,
                    "tax_id": line.tax_id.id,
                    "kind": "1",
                    "code": "303",
                    "base": 1.0,
                    "rate": 10.0,
                }
            )
        self.assertEqual((line.code, line.base), ("303", 200.0))

    def test_rows_cannot_be_moved_to_a_posted_withholding(self):
        _b1, first = self._issue()
        _b2, second = self._issue()
        draft_row = first.l10n_ec_withhold_line_ids[0]
        with self.assertRaisesRegex(UserError, "draft"):
            draft_row.sudo().write({"move_id": second.id})

    def test_post_checks_code_rate_and_amount_of_each_row(self):
        _bill, move = self._issue()
        self._reject_and_reset(move)
        row = move.l10n_ec_withhold_line_ids.filtered(lambda r: r.kind == "1")
        row.write({"code": "999"})  # same totals, wrong SRI code
        with self.assertRaisesRegex(UserError, "SRI code"):
            move.action_post()
        row.write({"code": "303", "rate": 11.0})
        with self.assertRaises(UserError):
            move.action_post()
        row.write({"rate": 10.0})
        move.action_post()
        self.assertEqual(move.state, "posted")

    def test_a_three_decimal_percentage_posts_with_the_rounded_rate(self):
        tax = self.wh_income.copy(
            {
                "name": "Renta 1.125 (test)",
                "amount": -1.125,
                "l10n_ec_code_ats": "320",  # not in the SRI rate table
            }
        )
        bill = self.make_bill()
        action = self.withhold(bill, income=tax)
        move = self.env["account.move"].browse(action["res_id"])
        self.assertEqual(move.state, "posted")
        row = move.l10n_ec_withhold_line_ids
        self.assertAlmostEqual(row.rate, 1.13)
        # 200.00 x 1.13 / 100: the wizard, the row and the entry agree
        self.assertAlmostEqual(row.amount, 2.26)
        self.assertAlmostEqual(sum(move.line_ids.mapped("credit")), 2.26)

    def test_post_names_the_wrong_value_of_a_row(self):
        _bill, move = self._issue()
        self._reject_and_reset(move)
        row = move.l10n_ec_withhold_line_ids.filtered(lambda r: r.kind == "1")
        row.write({"rate": 11.0})
        with self.assertRaisesRegex(UserError, r"\(percentage\)"):
            move.action_post()
        row.write({"rate": 10.0, "base": 0.0})
        with self.assertRaisesRegex(UserError, r"\(base\)"):
            move.action_post()

    def test_post_refuses_a_row_whose_amount_was_edited(self):
        _bill, move = self._issue()
        self._reject_and_reset(move)
        row = move.l10n_ec_withhold_line_ids.filtered(lambda r: r.kind == "1")
        row.write({"amount": row.amount + 1.0})
        with self.assertRaisesRegex(UserError, r"\(amount\)"):
            move.action_post()

    def test_post_refuses_a_row_whose_kind_does_not_match_its_tax(self):
        _bill, move = self._issue()
        self._reject_and_reset(move)
        row = move.l10n_ec_withhold_line_ids.filtered(lambda r: r.kind == "1")
        row.write({"kind": "2"})
        with self.assertRaisesRegex(UserError, "SRI code"):
            move.action_post()

    # -- 2. the bill cannot be reset while it has a withholding ------------------

    def test_bill_with_a_withholding_cannot_be_reset_or_cancelled(self):
        bill, move = self._issue()
        with self.assertRaisesRegex(UserError, "Cancel the withholding"):
            bill.button_draft()
        with self.assertRaisesRegex(UserError, "Cancel the withholding"):
            bill.button_cancel()
        self.assertEqual(bill.state, "posted")
        self._reject_and_reset(move)
        with self.assertRaisesRegex(UserError, "Cancel the withholding"):
            bill.button_draft()  # a draft withholding still counts
        move.button_cancel()
        bill.button_draft()
        self.assertEqual(bill.state, "draft")

    # -- 3. paid and foreign currency bills --------------------------------------

    def test_fully_paid_bill_is_refused(self):
        bill = self.make_bill()
        self._pay(bill)
        self.assertEqual(bill.amount_residual, 0.0)
        with self.assertRaisesRegex(UserError, "open payable"):
            self.env["l10n_ec.sri.withhold.wizard"].create({"move_id": bill.id})

    def test_residual_smaller_than_the_withheld_total_is_refused(self):
        bill = self.make_bill()
        self._pay(bill, amount=220.0)
        self.assertEqual(bill.amount_residual, 10.0)
        with self.assertRaisesRegex(UserError, "open payable"):
            self.withhold(bill, income=self.wh_income, vat=self.wh_vat30)
        self.assertFalse(bill.l10n_ec_withhold_ids)
        action = self.withhold(bill, vat=self.wh_vat30)  # 9.00 fits the 10.00
        self.assertEqual(bill.amount_residual, 1.0)
        self.assertTrue(action["res_id"])

    def test_foreign_currency_bill_is_refused(self):
        foreign = self.env.ref("base.EUR")
        foreign.active = True
        self.env["res.currency.rate"].create(
            {
                "name": "2026-01-01",
                "company_rate": 0.9,
                "currency_id": foreign.id,
                "company_id": self.company.id,
            }
        )
        self.assertNotEqual(foreign, self.company.currency_id)
        bill = self.make_bill(currency_id=foreign.id)
        with self.assertRaisesRegex(UserError, "currency"):
            self.env["l10n_ec.sri.withhold.wizard"].create({"move_id": bill.id})

    # -- 4. two wizards on the same bill ------------------------------------------

    def test_stale_wizard_cannot_withhold_a_bill_twice(self):
        bill = self.make_bill()
        wizards = self.env["l10n_ec.sri.withhold.wizard"].create(
            [{"move_id": bill.id}, {"move_id": bill.id}]
        )
        for wizard in wizards:
            wizard.line_ids.income_tax_id = self.wh_income
        wizards[0].action_confirm()
        with self.assertRaisesRegex(UserError, "already"):
            wizards[1].action_confirm()
        self.assertEqual(bill.l10n_ec_withhold_count, 1)

    def test_confirm_locks_the_bill_row_before_checking(self):
        bill = self.make_bill()
        wizard = self.withhold(bill, income=self.wh_income, post_wizard=False)
        statements = []
        real_execute = self.env.cr.execute

        def spy(query, params=None, *args, **kwargs):
            statements.append((query, params))
            return real_execute(query, params, *args, **kwargs)

        with mock.patch.object(self.env.cr, "execute", spy):
            wizard.action_confirm()
        locks = [q for q, _p in statements if "FOR UPDATE NOWAIT" in str(q)]
        self.assertEqual(len(locks), 1)
        self.assertIn("account_move", locks[0])

    def test_a_busy_bill_is_a_clear_error(self):
        bill = self.make_bill()
        wizard = self.withhold(bill, income=self.wh_income, post_wizard=False)
        real_execute = self.env.cr.execute

        def busy(query, params=None, *args, **kwargs):
            if "FOR UPDATE NOWAIT" in str(query):
                raise psycopg2.errors.LockNotAvailable()
            return real_execute(query, params, *args, **kwargs)

        with (
            mock.patch.object(self.env.cr, "execute", busy),
            self.assertRaisesRegex(UserError, "another user"),
        ):
            wizard.action_confirm()
        # the lock failed inside a savepoint: the transaction is still usable
        self.env.cr.execute("SELECT 1")
        self.assertEqual(bill.display_name, bill.name)

    def test_a_really_busy_bill_aborts_the_statement_but_not_the_transaction(self):
        """PostgreSQL itself raises 55P03, which aborts the transaction until the
        savepoint rolls back: the cursor must be usable right after the error."""
        bill = self.make_bill()
        wizard = self.withhold(bill, income=self.wh_income, post_wizard=False)
        real_execute = self.env.cr.execute

        def really_busy(query, params=None, *args, **kwargs):
            if "FOR UPDATE NOWAIT" in str(query):
                query, params = (
                    "DO $$ BEGIN RAISE EXCEPTION 'busy' USING ERRCODE = '55P03'; END $$",
                    None,
                )
            return real_execute(query, params, *args, **kwargs)

        with (
            mock.patch.object(self.env.cr, "execute", really_busy),
            self.assertRaisesRegex(UserError, "another user"),
        ):
            wizard.action_confirm()
        # not InFailedSqlTransaction: the savepoint rolled the failed statement back
        self.env.cr.execute("SELECT 1")
        self.assertEqual(self.env.cr.fetchone(), (1,))
        self.assertEqual(self.env["account.move"].browse(bill.id).state, "posted")
        # and the same wizard succeeds once the bill is free
        self.assertEqual(
            self.env["account.move"].browse(wizard.action_confirm()["res_id"]).state,
            "posted",
        )

    def test_the_lock_runs_in_a_savepoint_without_logging_the_expected_error(self):
        bill = self.make_bill()
        wizard = self.withhold(bill, income=self.wh_income, post_wizard=False)
        seen = []
        real_execute = self.env.cr.execute

        def spy(query, params=None, *args, **kwargs):
            seen.append((str(query), kwargs))
            return real_execute(query, params, *args, **kwargs)

        with mock.patch.object(self.env.cr, "execute", spy):
            wizard.action_confirm()
        queries = [q for q, _kw in seen]
        lock = next(i for i, q in enumerate(queries) if "FOR UPDATE NOWAIT" in q)
        self.assertEqual(seen[lock][1].get("log_exceptions"), False)
        self.assertTrue(any("SAVEPOINT" in q for q in queries[:lock]), queries[:lock])

    # -- 5. the withholding journal is dedicated ----------------------------------

    def _plain_entry(self, journal, post=True):
        entry = self.env["account.move"].create(
            {
                "move_type": "entry",
                "journal_id": journal.id,
                "date": "2026-10-01",
                "line_ids": [
                    (
                        0,
                        0,
                        {
                            "account_id": self.company_data[
                                "default_account_payable"
                            ].id,
                            "debit": 10.0,
                        },
                    ),
                    (
                        0,
                        0,
                        {
                            "account_id": self.company_data[
                                "default_account_expense"
                            ].id,
                            "credit": 10.0,
                        },
                    ),
                ],
            }
        )
        if post:
            entry.action_post()
        return entry

    def _general_journal(self, code, **kw):
        return self.env["account.journal"].create(
            dict(
                {
                    "name": "Varios " + code,
                    "code": code,
                    "type": "general",
                    "company_id": self.company.id,
                },
                **kw,
            )
        )

    def test_sri_cannot_be_enabled_on_a_journal_with_other_posted_entries(self):
        journal = self._general_journal("VAR")
        self._plain_entry(journal)
        with self.assertRaisesRegex(ValidationError, "dedicated"):
            journal.write(
                {
                    "l10n_ec_entity": "001",
                    "l10n_ec_emission": "009",
                    "l10n_ec_emission_address_id": self.company.partner_id.id,
                    "l10n_ec_sri_enabled": True,
                }
            )

    def test_sri_can_be_enabled_on_a_journal_with_only_drafts(self):
        journal = self._general_journal("VR2")
        self._plain_entry(journal, post=False)
        journal.write(
            {
                "l10n_ec_entity": "001",
                "l10n_ec_emission": "008",
                "l10n_ec_emission_address_id": self.company.partner_id.id,
                "l10n_ec_sri_enabled": True,
            }
        )
        self.assertTrue(journal.l10n_ec_sri_enabled)

    def _enable_sri(self, journal, emission):
        journal.write(
            {
                "l10n_ec_entity": "001",
                "l10n_ec_emission": emission,
                "l10n_ec_emission_address_id": self.company.partner_id.id,
                "l10n_ec_sri_enabled": True,
            }
        )

    def test_sri_cannot_be_enabled_on_the_default_miscellaneous_journal(self):
        first = self._general_journal("AAA", sequence=-100)
        default = self.env["account.journal"].search(
            [("company_id", "=", self.company.id), ("type", "=", "general")], limit=1
        )
        self.assertEqual(default, first)
        with self.assertRaisesRegex(ValidationError, "Retenciones"):
            self._enable_sri(first, "011")

    def test_sri_cannot_be_enabled_on_the_exchange_difference_journal(self):
        journal = self._general_journal("EXC")
        self.company.currency_exchange_journal_id = journal
        with self.assertRaisesRegex(ValidationError, "automatic entries"):
            self._enable_sri(journal, "012")

    def test_sri_cannot_be_enabled_on_the_cash_basis_journal(self):
        journal = self._general_journal("CBA")
        self.company.tax_cash_basis_journal_id = journal
        with self.assertRaisesRegex(ValidationError, "automatic entries"):
            self._enable_sri(journal, "013")

    def test_sri_cannot_be_enabled_on_the_opening_entry_journal(self):
        journal = self._general_journal("OPE")
        self.company.account_opening_move_id = self._plain_entry(journal, post=False)
        with self.assertRaisesRegex(ValidationError, "automatic entries"):
            self._enable_sri(journal, "014")

    def test_the_company_cannot_point_automatic_journals_at_a_withholding_journal(
        self,
    ):
        for field in ("currency_exchange_journal_id", "tax_cash_basis_journal_id"):
            with (
                self.assertRaisesRegex(ValidationError, "automatic entries"),
                self.env.cr.savepoint(),
            ):
                self.company.write({field: self.withhold_journal.id})

    def test_the_company_can_point_automatic_journals_at_a_dedicated_journal(self):
        journal = self._general_journal("EX3")
        self.company.write(
            {
                "currency_exchange_journal_id": journal.id,
                "tax_cash_basis_journal_id": journal.id,
            }
        )
        self.assertEqual(self.company.currency_exchange_journal_id, journal)

    def test_a_withholding_journal_cannot_become_the_default_by_sequence(self):
        with (
            self.assertRaisesRegex(ValidationError, "default miscellaneous"),
            self.env.cr.savepoint(),
        ):
            self.withhold_journal.write({"sequence": -1000})

    def test_archiving_the_other_journals_cannot_promote_a_withholding_journal(self):
        others = self.env["account.journal"].search(
            [
                ("company_id", "=", self.company.id),
                ("type", "=", "general"),
                ("id", "!=", self.withhold_journal.id),
            ]
        )
        self.assertTrue(others)
        with (
            self.assertRaisesRegex(ValidationError, "default miscellaneous"),
            self.env.cr.savepoint(),
        ):
            others.write({"active": False})

    def test_renumbering_the_other_journals_cannot_promote_a_withholding_journal(
        self,
    ):
        self.withhold_journal.sequence = 5000  # sorts after every other journal
        others = self.env["account.journal"].search(
            [
                ("company_id", "=", self.company.id),
                ("type", "=", "general"),
                ("id", "!=", self.withhold_journal.id),
            ]
        )
        with (
            self.assertRaisesRegex(ValidationError, "default miscellaneous"),
            self.env.cr.savepoint(),
        ):
            others.write({"sequence": 6000})  # now the withholding journal is first

    def test_unrelated_journal_changes_are_not_blocked(self):
        journal = self._general_journal("ZZ9", sequence=900)
        journal.write({"sequence": 901, "name": "Otro"})
        self.assertEqual(journal.sequence, 901)

    def test_sri_can_be_enabled_on_a_dedicated_journal_of_such_a_company(self):
        self.company.currency_exchange_journal_id = self._general_journal("EX2")
        journal = self._general_journal("ZZZ", sequence=500)
        self._enable_sri(journal, "015")
        self.assertTrue(journal.l10n_ec_sri_enabled)

    def test_withholding_journal_refuses_other_entries(self):
        entry = self._plain_entry(self.withhold_journal, post=False)
        with self.assertRaisesRegex(UserError, "dedicated"):
            entry.action_post()
        self.assertEqual(entry.state, "draft")
        # an entry of another journal still posts
        self._plain_entry(self._general_journal("OTR3"))

    def test_withholding_journal_still_posts_withholdings(self):
        _bill, move = self._issue()
        self.assertEqual(move.state, "posted")
        self._reject_and_reset(move)
        move.action_post()
        self.assertEqual(move.state, "posted")

    def test_journal_eligibility_helper(self):
        journal = self.env["account.journal"]
        self.assertTrue(
            self.withhold_journal._l10n_ec_is_withhold_journal(self.company)
        )
        self.assertFalse(self._general_journal("OTR4")._l10n_ec_is_withhold_journal())
        self.assertFalse(self.journal._l10n_ec_is_withhold_journal())
        found = journal.search(journal._l10n_ec_withhold_journal_domain(self.company))
        self.assertEqual(found, self.withhold_journal)

    # -- 7. lines are paired by invoice line id ------------------------------------

    def test_default_lines_pair_each_bill_line_with_its_own_amounts(self):
        bill = self.env["account.move"].create(
            {
                "move_type": "in_invoice",
                "partner_id": self.supplier.id,
                "invoice_date": "2026-10-01",
                "l10n_latam_document_type_id": self.env.ref("l10n_ec.ec_dt_01").id,
                "l10n_latam_document_number": "002-001-000000777",
                "l10n_ec_sri_payment_id": self.env.ref("l10n_ec.P20").id,
                "invoice_line_ids": [
                    (0, 0, {"display_type": "line_section", "name": "Section"}),
                    (
                        0,
                        0,
                        {
                            "product_id": self.product.id,
                            "name": "First",
                            "price_unit": 100.0,
                            "quantity": 1.0,
                            "tax_ids": [(6, 0, self.tax_buy_15.ids)],
                        },
                    ),
                    (0, 0, {"display_type": "line_note", "name": "A note"}),
                    (
                        0,
                        0,
                        {
                            "product_id": self.product.id,
                            "name": "Second",
                            "price_unit": 40.0,
                            "quantity": 1.0,
                            "tax_ids": [(6, 0, self.tax_buy_0.ids)],
                        },
                    ),
                ],
            }
        )
        bill.action_post()
        by_id = builder.build_lines_by_id(bill)
        product_lines = bill.invoice_line_ids.filtered(
            lambda ln: ln.display_type == "product"
        )
        self.assertEqual(list(by_id), product_lines.ids)
        wizard = self.env["l10n_ec.sri.withhold.wizard"].create({"move_id": bill.id})
        self.assertEqual(
            [(ln.name, ln.base, ln.vat_amount) for ln in wizard.line_ids],
            [("First", 100.0, 15.0), ("Second", 40.0, 0.0)],
        )

    # -- 8. taxes on different accounts ---------------------------------------------

    def test_taxes_on_different_accounts_get_separate_credit_lines(self):
        other_account = self.env["account.account"].create(
            {
                "name": "Retenciones renta por pagar B",
                "code": "2109991",
                "account_type": "liability_current",
            }
        )
        twin = self.wh_income.copy({"name": self.wh_income.name + " (B)"})
        twin.invoice_repartition_line_ids.filtered(
            lambda r: r.repartition_type == "tax"
        ).account_id = other_account
        self.assertEqual(twin.l10n_ec_code_ats, self.wh_income.l10n_ec_code_ats)
        bill = self.make_bill(
            [
                {"price_unit": 100.0, "quantity": 1.0},
                {"price_unit": 50.0, "quantity": 1.0},
            ]
        )
        wizard = self.withhold(bill, post_wizard=False)
        wizard.line_ids[0].income_tax_id = self.wh_income
        wizard.line_ids[1].income_tax_id = twin
        move = self.env["account.move"].browse(wizard.action_confirm()["res_id"])
        credits = move.line_ids.filtered(lambda ln: ln.credit)
        self.assertEqual(
            sorted((ln.account_id.id, ln.credit) for ln in credits),
            sorted(
                [
                    (
                        self.wh_income.invoice_repartition_line_ids.filtered(
                            lambda r: r.repartition_type == "tax"
                        ).account_id.id,
                        10.0,
                    ),
                    (other_account.id, 5.0),
                ]
            ),
        )
        self.assertEqual(len(move.l10n_ec_withhold_line_ids), 2)
        self.assertEqual(sum(move.l10n_ec_withhold_line_ids.mapped("amount")), 15.0)

    # -- 6, 10, 11. helper, catalog, small checks ------------------------------------

    def test_row_amount_uses_the_core_rule(self):
        row = self.env["l10n_ec.sri.withhold.line"].new({"base": 10.20, "rate": 2.5})
        self.assertEqual(row.amount, 0.26)  # 0.255 rounds half up

    def test_support_codes_come_from_the_core_catalog(self):
        field = self.env["account.move"]._fields["l10n_ec_sri_support_code"]
        self.assertEqual(field.selection, support_code_choices())
        self.assertEqual(field.selection[0][0], "00")
        self.assertEqual(
            self.env["account.move"].default_get(["l10n_ec_sri_support_code"]),
            {"l10n_ec_sri_support_code": DEFAULT_SUPPORT_CODE},
        )
        wizard_field = self.env["l10n_ec.sri.withhold.wizard"]._fields["support_code"]
        self.assertEqual(wizard_field.selection, support_code_choices())

    def test_support_codes_are_translated(self):
        self.env["res.lang"]._activate_lang("es_EC")
        self.env["ir.module.module"]._load_module_terms(
            ["l10n_ec_sri"], ["es_EC"], overwrite=True
        )
        fields = (
            self.env["account.move"]
            .with_context(lang="es_EC")
            .fields_get(["l10n_ec_sri_support_code"], attributes=["selection"])
        )
        labels = dict(fields["l10n_ec_sri_support_code"]["selection"])
        self.assertEqual(labels["00"], "00 - No aplica")
        self.assertTrue(labels["13"].startswith("13 - Valores reconocidos"))

    def test_support_authorization_is_validated(self):
        bill = self.make_bill()
        for bad in ("123", "1" * 11, "12345678901234567890a", "1" * 36):
            wizard = self.withhold(
                bill, income=self.wh_income, post_wizard=False, support_auth=bad
            )
            with self.assertRaisesRegex(UserError, "10, 37 or 49 digits"):
                wizard.action_confirm()
        for good in ("1" * 10, "2" * 37, "3" * 49):
            self.withhold(
                self.make_bill(),
                income=self.wh_income,
                support_auth=good,
            )

    def test_journal_help_is_a_full_sentence(self):
        help_text = self.env["account.journal"]._fields["l10n_ec_sri_enabled"].help
        self.assertNotIn("from vendor bills are.", help_text)
        self.assertIn("signed and sent", help_text)
        self.assertIn("dedicated miscellaneous journal", help_text)
