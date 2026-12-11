"""Backfill default dependents multipliers on parameter records created before N4."""

from odoo import SUPERUSER_ID, api
from odoo.addons.l10n_ec_payroll.tools.dependent_multipliers import (
    backfill_dependent_multipliers,
)


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    backfill_dependent_multipliers(env)
