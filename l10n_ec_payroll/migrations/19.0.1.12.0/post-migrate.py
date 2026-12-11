"""Replace payroll accounts that still hold the old chart suggestions."""

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env["hr.salary.rule"].l10n_ec_migrate_suggested_accounts(env)
