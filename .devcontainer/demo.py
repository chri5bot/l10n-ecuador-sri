"""Seed the demo database. Run by setup.sh inside ``odoo shell``.

Every value is invented. The signing certificate is generated here and is only good for
the SRI simulator.
"""

import base64
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, "core/tests")
import certs

env = globals()["env"]
ec = env.ref("base.ec")
ruc_type = env.ref("l10n_ec.ec_ruc")
company = env.ref("base.main_company")
company.partner_id.l10n_latam_identification_type_id = ruc_type
company.write(
    {
        "name": "Empresa de Pruebas S.A.",
        "vat": certs.RUC,
        "street": "Calle Falsa 123",
        "city": "Quito",
        "l10n_ec_sri_environment": "pruebas",
        "tax_calculation_rounding_method": "round_per_line",
    }
)
# Odoo 19.0 and 16.0 name the simulator switch differently.
for switch in ("l10n_ec_sri_use_fake", "l10n_ec_sri_dev_mode"):
    if switch in company._fields:
        company[switch] = True

now = datetime.now(timezone.utc)
key, cert = certs.Pki.create().leaf(
    not_before=now - timedelta(days=1), not_after=now + timedelta(days=730)
)
env["l10n_ec.sri.certificate"].create(
    {
        "name": "Certificado de prueba",
        "company_id": company.id,
        "p12_file": base64.b64encode(certs.p12(key, cert)),
        "p12_filename": "prueba.p12",
        "password": certs.PASSWORD,
    }
)
env["account.journal"].search(
    [("type", "=", "sale"), ("company_id", "=", company.id)], limit=1
).write(
    {"l10n_ec_entity": "001", "l10n_ec_emission": "001", "l10n_ec_sri_enabled": True}
)
env["res.partner"].create(
    {
        "name": "Cliente Pruebas S.A.",
        "vat": "1700000019001",
        "l10n_latam_identification_type_id": ruc_type.id,
        "country_id": ec.id,
        "street": "Calle Inventada",
        "city": "Quito",
        "email": "cliente@example.com",
    }
)
env["product.product"].create({"name": "Laptop 14", "list_price": 450.0})
env.cr.commit()
