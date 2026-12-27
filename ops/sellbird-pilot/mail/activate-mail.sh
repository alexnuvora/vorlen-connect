#!/bin/bash
set -euo pipefail
umask 077
D="$1"
ROOT=/var/lib/vorlen-sellbird-pilot
ACC=vorlen-sellbird-pilot
PY="$ROOT/venv/bin/python"
memory() { awk '/^MemAvailable:/ {printf "%d", $2/1024}' /proc/meminfo; }
echo "BEFORE_AVAILABLE_MIB=$(memory)"
test "$(memory)" -ge 300
test -f "$ROOT/shared-mailbox/credentials.json"
test "$(stat -c '%a:%U' "$ROOT/shared-mailbox/credentials.json")" = "600:$ACC"
test ! -e "$ROOT/shared-mailbox/owner-test-recipient"
test -f /var/lib/vorlen-sellbird-access/tunnel-envelope.pem
owner_tmp=$(mktemp)
trap 'rm -f "$owner_tmp"' EXIT
base64 -d "$D/owner-envelope.b64" | openssl pkeyutl -decrypt -inkey /var/lib/vorlen-sellbird-access/tunnel-envelope.pem -pkeyopt rsa_padding_mode:oaep -pkeyopt rsa_oaep_md:sha256 -out "$owner_tmp"
"$PY" - "$owner_tmp" <<'PYC'
import pathlib,re,sys
v=pathlib.Path(sys.argv[1]).read_text().strip()
assert re.fullmatch(r'[A-Za-z0-9.!#$%&*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+',v)
PYC
for u in oracle-a1-server.timer vorlen-sellbird-digital.service vorlen-sellbird-recruitment.service vorlen-sellbird-relay.timer vorlen-sellbird-private-tunnel.service; do systemctl is-active --quiet "$u"; done
for f in /etc/systemd/system/vorlen-sellbird-mail.service /etc/systemd/system/vorlen-sellbird-mail.timer /usr/local/libexec/vorlen-sellbird-mail-worker.py "$ROOT/mail-activation-backup"; do test ! -e "$f"; done
PKG=$("$PY" -c 'import importlib.util,pathlib; print(pathlib.Path(importlib.util.find_spec("vorlen_dot_bridge").origin).parent.resolve())')
case "$PKG" in "$ROOT"/venv/*/site-packages/vorlen_dot_bridge) ;; *) echo MAIL_STOPPED=UNEXPECTED_PACKAGE_PATH; exit 1;; esac
test -f "$PKG/__init__.py"
test ! -e "$PKG/mailbridge.py"
"$PY" - "$ROOT" <<'PY'
import pathlib,sqlite3,sys
root=pathlib.Path(sys.argv[1])
for name in ('recruitment','digital'):
    with sqlite3.connect(root/name/'data/sellbird.db') as conn:
        assert conn.execute("SELECT COUNT(*) FROM outbox WHERE status IN ('pending_review','approved','sending')").fetchone()[0]==0
PY
BACKUP="$ROOT/mail-activation-backup"
install -d -m0700 "$BACKUP"
for w in recruitment digital; do cp "$ROOT/$w/sellbird.yaml" "$BACKUP/$w.yaml"; done
cp "$PKG/__init__.py" "$BACKUP/bridge-init.py"
cp /usr/local/libexec/vorlen-sellbird-relay.py "$BACKUP/relay.py"
rollback() {
  trap - ERR
  systemctl disable --now vorlen-sellbird-mail.timer >/dev/null 2>&1 || true
  systemctl stop vorlen-sellbird-mail.service >/dev/null 2>&1 || true
  for w in recruitment digital; do
    install -m0600 -o "$ACC" -g "$ACC" "$BACKUP/$w.yaml" "$ROOT/$w/sellbird.yaml"
  done
  install -m0644 "$BACKUP/bridge-init.py" "$PKG/__init__.py"
  rm -f "$PKG/mailbridge.py" "$ROOT/shared-mailbox/owner-test-recipient"
  install -m0755 "$BACKUP/relay.py" /usr/local/libexec/vorlen-sellbird-relay.py
  systemctl restart vorlen-sellbird-recruitment.service vorlen-sellbird-digital.service || true
  systemctl start vorlen-sellbird-relay.timer || true
  echo MAIL_STOPPED=ACTIVATION_ROLLED_BACK
}
trap rollback ERR
install -m0600 -o "$ACC" -g "$ACC" "$owner_tmp" "$ROOT/shared-mailbox/owner-test-recipient"
systemctl stop vorlen-sellbird-relay.timer
for i in {1..30}; do if ! systemctl is-active --quiet vorlen-sellbird-relay.service; then break; fi; sleep 2; done
if systemctl is-active --quiet vorlen-sellbird-relay.service; then rollback; exit 1; fi
install -m0644 "$D/bridge-init-live.py" "$PKG/__init__.py"
install -m0644 "$D/mailbridge.py" "$PKG/mailbridge.py"
install -m0755 "$D/mail-worker.py" /usr/local/libexec/vorlen-sellbird-mail-worker.py
install -m0755 "$D/relay-mail.py" /usr/local/libexec/vorlen-sellbird-relay.py
"$PY" - "$ROOT" <<'PY'
import pathlib,sys,yaml,pwd,os,stat
root=pathlib.Path(sys.argv[1]);uid=pwd.getpwnam('vorlen-sellbird-pilot')
for name in ('recruitment','digital'):
    path=root/name/'sellbird.yaml'
    cfg=yaml.safe_load(path.read_text())
    assert not cfg['channels']['email']['enabled'] and cfg['channels']['email']['require_approval']
    cfg['persona']['email']='hello@vorlen.co.uk'
    cfg['channels']['email'].update(enabled=True,provider='smtp',max_daily_sends=5,require_approval=True,send_to_risky=False,follow_ups=False)
    cfg['compliance']['postal_address']='Piccadilly Business Centre, Unit C Aldow Enterprise Park, Blackett Street, Manchester, M12 6AE'
    tmp=path.with_suffix('.mail.tmp');tmp.write_text(yaml.safe_dump(cfg,sort_keys=False,allow_unicode=True));os.chown(tmp,uid.pw_uid,uid.pw_gid);tmp.chmod(0o600);tmp.replace(path)
PY
cat > /etc/systemd/system/vorlen-sellbird-mail.service <<UNIT
[Unit]
Description=Shared approval-only Vorlen Sellbird mailbox worker
After=network-online.target vorlen-sellbird-recruitment.service vorlen-sellbird-digital.service
[Service]
Type=oneshot
User=$ACC
Group=$ACC
WorkingDirectory=$ROOT
Environment=HOME=$ROOT
Environment=PATH=$ROOT/venv/bin:/usr/bin:/bin
ExecStart=$PY /usr/local/libexec/vorlen-sellbird-mail-worker.py
UMask=0077
StandardOutput=null
StandardError=null
MemoryMax=128M
MemorySwapMax=0
CPUQuota=30%
TasksMax=16
TimeoutStartSec=75
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths=$ROOT
ProtectHome=true
PrivateTmp=true
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
UNIT
cat > /etc/systemd/system/vorlen-sellbird-mail.timer <<'UNIT'
[Unit]
Description=Check approved native Sellbird email outbox
[Timer]
OnBootSec=90s
OnUnitInactiveSec=60s
AccuracySec=5s
Unit=vorlen-sellbird-mail.service
[Install]
WantedBy=timers.target
UNIT
chmod 644 /etc/systemd/system/vorlen-sellbird-mail.{service,timer}
systemctl daemon-reload
systemctl restart vorlen-sellbird-recruitment.service vorlen-sellbird-digital.service
systemctl start vorlen-sellbird-mail.service
"$PY" "$D/mail-smoke.py"
test "$(memory)" -ge 230
systemctl is-active --quiet oracle-a1-server.timer
systemctl is-active --quiet vorlen-sellbird-private-tunnel.service
systemctl start vorlen-sellbird-relay.timer
systemctl enable --now vorlen-sellbird-mail.timer >/dev/null 2>&1
systemctl is-active --quiet vorlen-sellbird-mail.timer
systemctl is-active --quiet vorlen-sellbird-relay.timer
echo "AFTER_AVAILABLE_MIB=$(memory)"
echo "MAIL_TIMER_ACTIVE=1"
echo "CAPACITY_TIMER_ACTIVE=1"
echo "SELLBIRD_RELAY_ACTIVE=1"
echo "NATIVE_MAIL_APPROVAL_ACTIVE=1"
