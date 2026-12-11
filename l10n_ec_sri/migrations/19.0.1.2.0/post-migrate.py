"""Align the income withholding rates with the SRI table (see ``sri_ec.catalogs``).

Only taxes never used on a posted entry are changed; the used ones are logged and left
for the accountant to archive and duplicate (README, "Withholding rates").
"""

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env["account.tax"]._l10n_ec_sri_update_withholding_rates()
