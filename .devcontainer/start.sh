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
echo "Odoo is starting on port 8069 (user admin, password admin). Log: /tmp/odoo.log"
