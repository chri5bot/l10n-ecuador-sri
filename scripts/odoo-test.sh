#!/usr/bin/env bash
# Run one addon's tests in Docker on a fresh database.
# Usage: scripts/odoo-test.sh <module>
# COVERAGE=1 prints coverage; COVERAGE_MIN=80 fails below that percentage.
# TEST_EXTRA_MODULES="a,b" installs more modules (l10n_ec_sri_stock defaults to sale_stock).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE=(docker compose -f "$ROOT/docker/compose.yml")

module="${1:-}"
[[ -n "$module" ]] || { echo "usage: $0 <module>" >&2; exit 2; }

db="sri_test"
extra="${TEST_EXTRA_MODULES-}"
if [[ -z "${TEST_EXTRA_MODULES+x}" && "$module" == l10n_ec_sri_stock ]]; then
  extra=sale_stock
fi

# Rebuild so the image carries the current core (cached when unchanged).
"${COMPOSE[@]}" build odoo
"${COMPOSE[@]}" up -d --wait db
"${COMPOSE[@]}" exec -T db psql -U odoo -d postgres \
  -c "DROP DATABASE IF EXISTS $db WITH (FORCE)" >/dev/null

runner=(odoo)
if [[ "${COVERAGE:-0}" == 1 ]]; then
  runner=(coverage run --branch --source="/mnt/extra-addons/$module" /usr/bin/odoo)
fi

# The exit code is Odoo's (non-zero on failures) or the coverage gate's.
"${COMPOSE[@]}" run --rm -T -e COVERAGE="${COVERAGE:-0}" -e COVERAGE_MIN="${COVERAGE_MIN:-}" \
  -e COVERAGE_FILE=/tmp/.coverage odoo bash -c '
  "$@" --db_host "$HOST" --db_user "$USER" --db_password "$PASSWORD"; status=$?
  if [ "${COVERAGE:-0}" = 1 ]; then
    coverage report --skip-empty --omit="*/tests/*" -m ${COVERAGE_MIN:+--fail-under=$COVERAGE_MIN} \
      || [ "$status" -ne 0 ] || status=1
  fi
  exit $status' _ "${runner[@]}" --addons-path=/mnt/extra-addons,/opt/oca/payroll,/usr/lib/python3/dist-packages/odoo/addons -d "$db" -i "l10n_ec,$module${extra:+,$extra}" \
  --test-enable --test-tags "${TEST_TAGS:-/$module}" --stop-after-init
