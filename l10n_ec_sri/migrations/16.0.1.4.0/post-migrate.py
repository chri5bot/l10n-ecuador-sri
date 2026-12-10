"""Make the income withholding tax names quote their current rate.

16.0.1.3.0 updated the rates but left names such as "312 1.75% ..." behind. The update
now renames them too, so running it again fixes the databases that already went
through 16.0.1.3.0. Only labels change: used taxes keep their rate.
"""

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    env["account.tax"]._l10n_ec_sri_update_withholding_rates()
