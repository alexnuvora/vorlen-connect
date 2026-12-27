#!/bin/bash
set -euo pipefail
umask 077
D="$1"
ROOT=/var/lib/vorlen-sellbird-pilot
PY="$ROOT/venv/bin/python"
WORKER=/usr/local/libexec/vorlen-sellbird-mail-worker.py
memory() { awk '/^MemAvailable:/ {printf "%d", $2/1024}' /proc/meminfo; }
echo "BEFORE_AVAILABLE_MIB=$(memory)"
test "$(memory)" -ge 280
for u in oracle-a1-server.timer vorlen-sellbird-digital.service vorlen-sellbird-recruitment.service vorlen-sellbird-relay.timer vorlen-sellbird-mail.timer vorlen-sellbird-private-tunnel.service; do systemctl is-active --quiet "$u"; done
PKG=$("$PY" -c 'import importlib.util,pathlib; print(pathlib.Path(importlib.util.find_spec("vorlen_dot_bridge").origin).parent.resolve())')
case "$PKG" in "$ROOT"/venv/*/site-packages/vorlen_dot_bridge) ;; *) echo SUPPLIER_STOPPED=UNEXPECTED_PACKAGE_PATH; exit 1;; esac
test -f "$PKG/mailbridge.py"
test -f "$WORKER"
# Refuse unexpected live source versions instead of overwriting them.
test "$(sha256sum "$PKG/mailbridge.py" | cut -d' ' -f1)" = "a928bac9d89e18acdad38737374e3f159913cadc057326e0b25c08f5c11e8a7f"
test "$(sha256sum "$WORKER" | cut -d' ' -f1)" = "6e1ceb987d912d2ff0ba377e44fddee866c239f77749cf64791bbaed836589e9"
"$PY" -m py_compile "$D/mailbridge.py" "$D/mail-worker.py" "$D/mail-smoke.py"
PREV="$ROOT/supplier-mode-backup-20261227"
# Only retry after the previous copy and verified original live files exist.
test -f "$PREV/mailbridge.py" && cmp -s "$PREV/mailbridge.py" "$PKG/mailbridge.py"
test -f "$PREV/mail-worker.py" && cmp -s "$PREV/mail-worker.py" "$WORKER"
PREV2="$ROOT/supplier-mode-backup-20261227-retry1"
cmp -s "$PREV2/mailbridge.py" "$PKG/mailbridge.py"
cmp -s "$PREV2/mail-worker.py" "$WORKER"
PREV3="$ROOT/supplier-mode-backup-20261227-retry2"
cmp -s "$PREV3/mailbridge.py" "$PKG/mailbridge.py"
cmp -s "$PREV3/mail-worker.py" "$WORKER"
BACKUP="$ROOT/supplier-mode-backup-20261227-retry3"
test ! -e "$BACKUP"
install -d -m0700 "$BACKUP"
cp -p "$PKG/mailbridge.py" "$BACKUP/mailbridge.py"
cp -p "$WORKER" "$BACKUP/mail-worker.py"
rollback() {
  trap - ERR
  systemctl stop vorlen-sellbird-mail.timer vorlen-sellbird-relay.timer || true
  install -m0644 "$BACKUP/mailbridge.py" "$PKG/mailbridge.py"
  install -m0755 "$BACKUP/mail-worker.py" "$WORKER"
  systemctl restart vorlen-sellbird-recruitment.service vorlen-sellbird-digital.service || true
  systemctl start vorlen-sellbird-mail.timer vorlen-sellbird-relay.timer || true
  echo "SUPPLIER_FAILED_STAGE=$STAGE"
  echo SUPPLIER_STOPPED=ROLLED_BACK
}
STAGE=STOP_TIMERS
trap rollback ERR
systemctl stop vorlen-sellbird-mail.timer vorlen-sellbird-relay.timer
for i in {1..40}; do
  if ! systemctl is-active --quiet vorlen-sellbird-mail.service && ! systemctl is-active --quiet vorlen-sellbird-relay.service; then break; fi
  sleep 2
done
if systemctl is-active --quiet vorlen-sellbird-mail.service || systemctl is-active --quiet vorlen-sellbird-relay.service; then rollback; exit 1; fi
STAGE=QUEUE_CHECK
runuser -u vorlen-sellbird-pilot -- "$PY" - "$ROOT" <<'PY'
import pathlib,sqlite3,sys
root=pathlib.Path(sys.argv[1])
for name in ('recruitment','digital'):
    with sqlite3.connect(root/name/'data/sellbird.db') as con:
        assert con.execute("SELECT COUNT(*) FROM outbox WHERE status IN ('approved','sending')").fetchone()[0]==0
PY
STAGE=INSTALL
install -m0644 "$D/mailbridge.py" "$PKG/mailbridge.py"
install -m0755 "$D/mail-worker.py" "$WORKER"
STAGE=DASHBOARD_RESTART
systemctl restart vorlen-sellbird-recruitment.service vorlen-sellbird-digital.service
STAGE=MAIL_HANDSHAKE
systemctl start vorlen-sellbird-mail.service
STAGE=SMOKE
"$PY" "$D/mail-smoke.py"
STAGE=POLICY_CHECK
"$PY" - "$ROOT" <<'PY'
import pathlib,sqlite3,sys
root=pathlib.Path(sys.argv[1])
from vorlen_dot_bridge.mailbridge import SUPPLIER_APPLICATION_DIGESTS,BASES
assert len(SUPPLIER_APPLICATION_DIGESTS)==1 and BASES=={'internal_test','requested_reply','opted_in','supplier_application'}
for name in ('recruitment','digital'):
    with sqlite3.connect(root/name/'data/sellbird.db') as con:
        assert con.execute("SELECT COUNT(*) FROM vorlen_mail_review WHERE basis='supplier_application'").fetchone()[0]==0
print('SUPPLIER_MODE_NARROW_POLICY=1')
PY
STAGE=MEMORY
 test "$(memory)" -ge 230
systemctl is-active --quiet oracle-a1-server.timer
systemctl is-active --quiet vorlen-sellbird-private-tunnel.service
STAGE=RESUME_TIMERS
systemctl start vorlen-sellbird-mail.timer vorlen-sellbird-relay.timer
systemctl is-active --quiet vorlen-sellbird-mail.timer
systemctl is-active --quiet vorlen-sellbird-relay.timer
echo "AFTER_AVAILABLE_MIB=$(memory)"
echo "MAIL_TIMER_ACTIVE=1"
echo "CAPACITY_TIMER_ACTIVE=1"
echo "SELLBIRD_RELAY_ACTIVE=1"
echo "SUPPLIER_MODE_LIVE=1"
