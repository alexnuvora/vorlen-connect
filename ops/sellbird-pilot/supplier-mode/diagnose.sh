#!/bin/bash
set -euo pipefail
D="$1"
ROOT=/var/lib/vorlen-sellbird-pilot
PY="$ROOT/venv/bin/python"
PKG=$("$PY" -c 'import importlib.util,pathlib; print(pathlib.Path(importlib.util.find_spec("vorlen_dot_bridge").origin).parent.resolve())')
cmp -s "$D/mailbridge.py" "$PKG/mailbridge.py"
cmp -s "$D/mail-worker.py" /usr/local/libexec/vorlen-sellbird-mail-worker.py
echo LIVE_SOURCE_MATCH=1
for u in oracle-a1-server.timer vorlen-sellbird-digital.service vorlen-sellbird-recruitment.service vorlen-sellbird-relay.timer vorlen-sellbird-mail.timer vorlen-sellbird-private-tunnel.service; do systemctl is-active --quiet "$u"; done
echo ALL_SERVICES_ACTIVE=1
runuser -u vorlen-sellbird-pilot -- "$PY" - "$ROOT" <<'PY'
import pathlib,sqlite3,sys,json,time
root=pathlib.Path(sys.argv[1])
from vorlen_dot_bridge.mailbridge import SUPPLIER_APPLICATION_DIGESTS,BASES
assert len(SUPPLIER_APPLICATION_DIGESTS)==1 and 'supplier_application' in BASES
health=json.loads((root/'shared-mailbox/health.json').read_text())
assert health['ready'] and int(time.time())-health['checked_at']<180
for name in ('recruitment','digital'):
    p=root/name/'data/sellbird.db'
    with sqlite3.connect(p.resolve().as_uri()+'?mode=ro',uri=True) as con:
        assert con.execute("SELECT count(*) FROM vorlen_mail_review WHERE basis='supplier_application'").fetchone()[0]==0
print('MAILBOX_READY=1')
print('SUPPLIER_MODE_VERIFIED=1')
print('NO_SUPPLIER_SEND_OR_QUEUE=1')
PY
echo DIAGNOSTIC_DONE=1
