#!/usr/bin/env bash
# (Re)start the SRI simulator and Odoo in the background. Log: /tmp/odoo.log
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
for name in fake-sri odoo; do
  if [ -f "/tmp/$name.pid" ]; then
    kill "$(cat "/tmp/$name.pid")" 2>/dev/null || true
  fi
done
sleep 2
oca_wait_for_postgres
setsid nohup python -m sri_ec.fake_sri --port 8090 > /tmp/fake-sri.log 2>&1 < /dev/null &
echo $! > /tmp/fake-sri.pid
setsid nohup odoo -d demo --proxy-mode > /tmp/odoo.log 2>&1 < /dev/null &
echo $! > /tmp/odoo.pid

# Codespaces kills whatever has not detached yet when this script ends, so wait
# until Odoo answers.
echo "Waiting for Odoo. Log: /tmp/odoo.log"
for _ in $(seq 120); do
  if curl -fsS -o /dev/null -m 5 http://127.0.0.1:8069/web/login 2> /dev/null; then
    echo "Odoo is ready on port 8069 (user admin, password admin)."
    exit 0
  fi
  sleep 1
done
echo "Odoo did not answer on port 8069:" >&2
tail -n 40 /tmp/odoo.log >&2
exit 1
