"""S6: the received-vouchers inbox (model, uniqueness, access, menu, settings)."""

from odoo.exceptions import AccessError
from odoo.tests import Form, tagged
from odoo.tools import mute_logger
from psycopg2 import IntegrityError

from .common import ReceivedCommon, make_key


@tagged("post_install", "-at_install")
class TestInbox(ReceivedCommon):
    def row(self, key=None, company=None):
        return self.Received.create(
            {
                "access_key": key or make_key(1),
                "company_id": (company or self.company).id,
            }
        )

    def test_a_new_row_waits_for_the_sri(self):
        self.assertEqual(self.row().state, "pending")

    def test_state_selection_has_the_five_states(self):
        states = [s for s, __ in self.Received._fields["state"].selection]
        self.assertEqual(
            states, ["pending", "imported", "duplicate", "rejected", "error"]
        )

    def test_access_key_is_unique_per_company(self):
        self.row()
        with (
            self.assertRaises(IntegrityError),
            mute_logger("odoo.sql_db"),
            self.env.cr.savepoint(),
        ):
            self.row()

    def test_the_same_key_may_be_received_by_two_companies(self):
        other = self.env["res.company"].create({"name": "Other SA"})
        self.row()
        self.assertTrue(self.row(company=other))

    def test_invoicing_users_create_and_read_but_do_not_delete(self):
        row = self.Received.with_user(self.accountant).create(
            {"access_key": make_key(2), "company_id": self.company.id}
        )
        self.assertEqual(row.access_key, make_key(2))
        with self.assertRaises(AccessError):
            row.unlink()

    def test_managers_delete(self):
        row = self.row().with_user(self.manager)
        row.unlink()
        self.assertFalse(row.exists())

    def test_plain_employees_have_no_access(self):
        employee = self.env["res.users"].create(
            {
                "name": "Employee",
                "login": "plain_employee",
                "group_ids": [(6, 0, [self.env.ref("base.group_user").id])],
            }
        )
        row = self.row()
        with self.assertRaises(AccessError):
            row.with_user(employee).read(["access_key"])

    def test_rows_of_other_companies_are_hidden(self):
        other = self.env["res.company"].create({"name": "Other SA"})
        self.row(company=other)
        visible = self.Received.with_user(self.accountant).search([])
        self.assertNotIn(other, visible.company_id)

    def test_the_menu_sits_under_vendors(self):
        menu = self.env.ref("l10n_ec_sri_purchase.menu_l10n_ec_sri_received")
        self.assertEqual(menu.parent_id, self.env.ref("account.menu_finance_payables"))
        self.assertTrue(
            self.env.ref("l10n_ec_sri_purchase.menu_l10n_ec_sri_received_import")
        )

    def test_company_settings_defaults(self):
        company = self.company
        self.assertTrue(company.l10n_ec_sri_purchase_online_check)
        self.assertFalse(company.l10n_ec_sri_purchase_expense_account_id)
        self.assertTrue(company.l10n_ec_sri_purchase_support_code)

    def test_settings_screen_writes_the_company(self):
        account = self.env["account.account"].search(
            [
                ("company_ids", "in", self.company.id),
                ("account_type", "=", "expense"),
            ],
            limit=1,
        )
        with Form(self.env["res.config.settings"]) as form:
            form.l10n_ec_sri_purchase_online_check = False
            form.l10n_ec_sri_purchase_expense_account_id = account
        self.env["res.config.settings"].create(
            {
                "l10n_ec_sri_purchase_online_check": False,
                "l10n_ec_sri_purchase_expense_account_id": account.id,
            }
        ).execute()
        self.assertFalse(self.company.l10n_ec_sri_purchase_online_check)
        self.assertEqual(self.company.l10n_ec_sri_purchase_expense_account_id, account)
