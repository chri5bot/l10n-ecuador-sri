import importlib.util
from pathlib import Path

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import WithholdCommon

MIGRATIONS = Path(__file__).parent.parent / "migrations"


def _load_migration(version="16.0.1.3.0"):
    path = MIGRATIONS / version / "post-migrate.py"
    spec = importlib.util.spec_from_file_location("sri_rates_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged("post_install", "-at_install")
class TestWithholdingRates(WithholdCommon):
    """Income withholding rates must match the SRI table (message 52 otherwise)."""

    def _copy_tax(self, ats, amount, name=None):
        return self.wh_income.copy(
            {
                "name": name or "Renta %s test" % ats,
                "l10n_ec_code_ats": ats,
                "amount": amount,
            }
        )

    # -- pre-send check -----------------------------------------------------------

    def test_the_wizard_refuses_a_rate_the_sri_would_reject(self):
        stale = self._copy_tax("312", -1.75)
        with self.assertRaisesRegex(
            UserError, r"code 312 uses 1\.75%, but the SRI expects 2\.00%"
        ):
            self.withhold(self.make_bill(), income=stale)

    def test_the_wizard_accepts_the_table_rate_and_unlisted_codes(self):
        for ats, amount in (("312", -2.0), ("320", -2.5)):
            move = self.env["account.move"].browse(
                self.withhold(self.make_bill(), income=self._copy_tax(ats, amount))[
                    "res_id"
                ]
            )
            self.assertEqual(move.state, "posted", ats)

    # -- data fix -----------------------------------------------------------------

    def test_unused_stale_taxes_take_the_sri_rate(self):
        stale = self._copy_tax("312", -1.75)
        updated, in_use = self.env["account.tax"]._l10n_ec_sri_update_withholding_rates(
            self.company
        )
        self.assertIn(stale, updated)
        self.assertNotIn(stale, in_use)
        self.assertEqual(stale.amount, -2.0)

    def test_the_name_follows_the_updated_rate(self):
        stale = self._copy_tax(
            "312", -1.75, name="312 1.75% Transferencia de Bienes Muebles"
        )
        self.env["account.tax"]._l10n_ec_sri_update_withholding_rates(self.company)
        self.assertEqual(stale.amount, -2.0)
        self.assertEqual(stale.name, "312 2% Transferencia de Bienes Muebles")

    def test_names_without_the_old_rate_are_left_alone(self):
        stale = self._copy_tax("312", -1.75, name="Renta 312 propia")
        self.env["account.tax"]._l10n_ec_sri_update_withholding_rates(self.company)
        self.assertEqual(stale.amount, -2.0)
        self.assertEqual(stale.name, "Renta 312 propia")

    def test_a_name_left_behind_by_an_earlier_update_is_fixed_too(self):
        tax = self._copy_tax("312", -2.0, name="312 1.75% Transferencia")
        updated, _in_use = self.env[
            "account.tax"
        ]._l10n_ec_sri_update_withholding_rates(self.company)
        self.assertNotIn(tax, updated, "its rate was already right")
        self.assertEqual(tax.name, "312 2% Transferencia")

    def test_a_used_tax_keeps_its_name_and_rate(self):
        tax = self._copy_tax("309", -3.0, name="309 1.75% Publicidad")
        self.withhold(self.make_bill(), income=tax)
        self.env.cr.execute(
            "UPDATE account_tax SET amount = -1.75 WHERE id = %s", [tax.id]
        )
        tax.invalidate_recordset()
        self.env["account.tax"]._l10n_ec_sri_update_withholding_rates(self.company)
        self.assertEqual(tax.amount, -1.75)
        self.assertEqual(tax.name, "309 1.75% Publicidad")

    def test_taxes_that_already_match_are_left_alone(self):
        right = self._copy_tax("309", -3.0)
        updated, _in_use = self.env[
            "account.tax"
        ]._l10n_ec_sri_update_withholding_rates(self.company)
        self.assertNotIn(right, updated)
        self.assertEqual(right.amount, -3.0)

    def test_taxes_used_on_posted_entries_are_listed_not_changed(self):
        tax = self._copy_tax("309", -3.0)
        self.withhold(self.make_bill(), income=tax)  # now used on a posted entry
        self.env.cr.execute(
            "UPDATE account_tax SET amount = -1.75 WHERE id = %s", [tax.id]
        )
        tax.invalidate_recordset()
        updated, in_use = self.env["account.tax"]._l10n_ec_sri_update_withholding_rates(
            self.company
        )
        self.assertIn(tax, in_use)
        self.assertNotIn(tax, updated)
        self.assertEqual(tax.amount, -1.75)

    def test_the_manager_button_reports_what_it_did(self):
        unused = self._copy_tax("312", -1.75)
        action = (
            self.env["account.tax"]
            .with_user(self.sri_manager)
            .with_context(allowed_company_ids=[self.company.id])
            .action_l10n_ec_sri_update_withholding_rates()
        )
        self.assertEqual(action["params"]["type"], "success")
        self.assertEqual(unused.amount, -2.0)
        again = (
            self.env["account.tax"]
            .with_user(self.sri_manager)
            .with_context(allowed_company_ids=[self.company.id])
            .action_l10n_ec_sri_update_withholding_rates()
        )
        self.assertIn("already match", again["params"]["message"])

    def test_the_manager_button_warns_about_used_taxes(self):
        tax = self._copy_tax("309", -3.0, name="Renta usada")
        self.withhold(self.make_bill(), income=tax)
        self.env.cr.execute(
            "UPDATE account_tax SET amount = -1.75 WHERE id = %s", [tax.id]
        )
        tax.invalidate_recordset()
        params = (
            self.env["account.tax"]
            .with_user(self.sri_manager)
            .with_context(allowed_company_ids=[self.company.id])
            .action_l10n_ec_sri_update_withholding_rates()["params"]
        )
        self.assertEqual(params["type"], "warning")
        self.assertTrue(params["sticky"])
        self.assertIn("Renta usada", params["message"])
        self.assertIn("Archive", params["message"])
        self.assertEqual(tax.amount, -1.75)

    def test_only_sri_managers_can_run_the_button(self):
        with self.assertRaises(AccessError):
            self.env["account.tax"].with_user(
                self.sri_biller
            ).action_l10n_ec_sri_update_withholding_rates()

    def test_the_1_4_upgrade_fixes_names_left_by_1_3(self):
        tax = self._copy_tax("312", -2.0, name="312 1.75% Transferencia")
        migration = _load_migration("16.0.1.4.0")
        migration.migrate(self.env.cr, False)  # fresh install: nothing to migrate
        self.assertEqual(tax.name, "312 1.75% Transferencia")
        migration.migrate(self.env.cr, "16.0.1.3.0")
        self.assertEqual(tax.name, "312 2% Transferencia")
        self.assertEqual(tax.amount, -2.0)

    def test_the_upgrade_aligns_unused_taxes_and_skips_fresh_installs(self):
        stale = self._copy_tax("312", -1.75)
        migration = _load_migration()
        migration.migrate(self.env.cr, False)  # fresh install: nothing to migrate
        self.assertEqual(stale.amount, -1.75)
        migration.migrate(self.env.cr, "16.0.1.2.0")
        stale.invalidate_recordset()
        self.assertEqual(stale.amount, -2.0)
