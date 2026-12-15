#!/usr/bin/env bash
# Install the addons and create the "demo" database. Runs once, when the container is created.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
git config --global --add safe.directory "$PWD"

# sri_ec is editable: changes in core/ only need an Odoo restart.
pip install --upgrade pyopenssl "urllib3<2" -e ./core -r test-requirements.txt
if [ -d l10n_ec_payroll ]; then
  pip install "odoo-addon-payroll==${ODOO_VERSION}.*"
fi
grep -q "^addons_path" "$ODOO_RC" \
  || echo "addons_path=$ADDONS_PATH,$PWD" >> "$ODOO_RC"

# A random key for this container only (docs/secrets.md).
if [ ! -s "$SRI_EC_MASTER_KEY_FILE" ]; then
  (umask 077 && echo "1:$(openssl rand -hex 32)" > "$SRI_EC_MASTER_KEY_FILE")
fi

oca_wait_for_postgres
if psql -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname = 'demo'" | grep -q 1; then
  exit 0
fi
# The country goes first, so that the Ecuadorian chart of accounts is the one installed.
odoo -d demo -i base --without-demo=all --stop-after-init
odoo shell -d demo --no-http <<'PY'
env.ref("base.main_company").country_id = env.ref("base.ec")
env.cr.commit()
PY
odoo -d demo -i "$(manifestoo -d . list --separator=,)" --without-demo=all --stop-after-init
odoo shell -d demo --no-http < .devcontainer/demo.py
