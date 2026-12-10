"""Move stored data to the 16.0.1.1.0 layout.

* Certificates: re-encrypt with the shared secrets format (``lib.legacy_secrets``).
* Taxes: ICE codes used to live in ``l10n_ec_sri_percentage_code``; they now have their
  own field ``l10n_ec_sri_ice_code`` (same name on Odoo 19).
"""

from odoo import SUPERUSER_ID, api

from odoo.addons.l10n_ec_sri.lib import legacy_secrets


def move_ice_codes(cr):
    cr.execute(
        """
        UPDATE account_tax t
           SET l10n_ec_sri_ice_code = t.l10n_ec_sri_percentage_code,
               l10n_ec_sri_percentage_code = NULL
          FROM account_tax_group g
         WHERE t.tax_group_id = g.id
           AND g.l10n_ec_type = 'ice'
           AND t.l10n_ec_sri_ice_code IS NULL
           AND t.l10n_ec_sri_percentage_code IS NOT NULL
           AND length(t.l10n_ec_sri_percentage_code) <= 4
        """
    )
    return cr.rowcount


def migrate(cr, version):
    if not version:
        return
    move_ice_codes(cr)
    env = api.Environment(cr, SUPERUSER_ID, {})
    legacy_secrets.migrate_certificates(env)
