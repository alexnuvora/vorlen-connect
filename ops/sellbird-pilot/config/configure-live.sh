#!/bin/bash
set -euo pipefail
umask 077
D="$1"
ROOT=/var/lib/vorlen-sellbird-pilot
ACC=vorlen-sellbird-pilot
PY="$ROOT/venv/bin/python"
memory() { awk '/^MemAvailable:/ {printf "%d", $2/1024}' /proc/meminfo; }
echo "BEFORE_AVAILABLE_MIB=$(memory)"
test "$(memory)" -ge 280
for u in oracle-a1-server.timer vorlen-sellbird-digital.service vorlen-sellbird-recruitment.service vorlen-sellbird-relay.timer vorlen-sellbird-private-tunnel.service vorlen-sellbird-mail.timer; do systemctl is-active --quiet "$u"; done
PKG=$("$PY" -c 'import importlib.util,pathlib; print(pathlib.Path(importlib.util.find_spec("vorlen_dot_bridge").origin).parent.resolve())')
NATIVE=$("$PY" -c 'import importlib.util,pathlib; print(pathlib.Path(importlib.util.find_spec("sellbird").origin).parent.resolve())')
case "$PKG" in "$ROOT"/venv/*/site-packages/vorlen_dot_bridge) ;; *) echo CONFIG_STOPPED=UNEXPECTED_PACKAGE_PATH; exit 1;; esac
case "$NATIVE" in "$ROOT"/venv/*/site-packages/sellbird) ;; *) echo CONFIG_STOPPED=UNEXPECTED_NATIVE_PATH; exit 1;; esac
BACKUP="$ROOT/profile-config-backup"
test ! -e "$BACKUP"
STAGE=$(mktemp -d "$ROOT/profile-stage.XXXXXXXX")
trap 'rm -rf -- "$STAGE"' EXIT
"$PY" "$D/decrypt_profiles.py" "$D/profiles-envelope.json" /var/lib/vorlen-sellbird-access/tunnel-envelope.pem "$STAGE/profiles.json"
chmod 700 "$STAGE";chown -R "$ACC:$ACC" "$STAGE"
for f in apply_profiles.py snapshot_config.py; do install -m0644 -o "$ACC" -g "$ACC" "$D/$f" "$STAGE/$f"; done
as_user() { runuser -u "$ACC" -- /usr/bin/env -i HOME="$ROOT" SELLBIRD_HOME="$ROOT/recruitment" PATH="$ROOT/venv/bin:/usr/bin:/bin" "$PY" "$@"; }
if ! as_user "$STAGE/apply_profiles.py" "$ROOT" "$STAGE/profiles.json" validate >"$STAGE/validate.stdout" 2>"$STAGE/validate.stderr"; then
 echo CONFIG_STOPPED=SCHEMA_VALIDATION_FAILED
 for code in PermissionError AssertionError ConfigError ValidationError ModuleNotFoundError ImportError AttributeError TypeError RuntimeError KeyError OSError FileNotFoundError NotADirectoryError SystemExit; do
   if grep -q "$code" "$STAGE/validate.stderr"; then printf 'VALIDATE_%s=1\n' "$(echo "$code" | tr '[:lower:]' '[:upper:]')"; fi
 done
 if grep -qi 'permission denied' "$STAGE/validate.stderr"; then echo VALIDATE_EXEC_PERMISSION_DENIED=1; fi
 if grep -qi 'no such file' "$STAGE/validate.stderr"; then echo VALIDATE_EXEC_FILE_MISSING=1; fi
 if grep -qi 'cannot create' "$STAGE/validate.stderr"; then echo VALIDATE_CREATE_FAILED=1; fi
 if grep -qi 'failed to execute' "$STAGE/validate.stderr"; then echo VALIDATE_RUNUSER_FAILED=1; fi
 if grep -qi 'traceback' "$STAGE/validate.stderr"; then echo VALIDATE_TRACEBACK=1; fi
 if grep -qi 'no home directory' "$STAGE/validate.stderr"; then echo VALIDATE_HOME_FAILED=1; fi
 exit 1
fi
echo CONFIG_SCHEMA_VALID=1
install -d -m0700 -o "$ACC" -g "$ACC" "$BACKUP"
for w in recruitment digital; do
  cp "$ROOT/$w/sellbird.yaml" "$BACKUP/$w.yaml"
  for f in product_knowledge.md vorlen_email_rules.md; do
    if [ -f "$ROOT/$w/skills/$f" ]; then cp "$ROOT/$w/skills/$f" "$BACKUP/$w-$f"; fi
  done
done
cp "$PKG/__init__.py" "$BACKUP/bridge-init.py"
for f in dashboard.py inbox_routes.py signals.py; do cp "$NATIVE/$f" "$BACKUP/$f"; done
chown -R "$ACC:$ACC" "$BACKUP"
# Do not interrupt claimed relay jobs. Pause new pulls briefly and let any current run finish.
systemctl stop vorlen-sellbird-relay.timer
for i in {1..30}; do if ! systemctl is-active --quiet vorlen-sellbird-relay.service; then break; fi; sleep 2; done
if systemctl is-active --quiet vorlen-sellbird-relay.service; then systemctl start vorlen-sellbird-relay.timer; echo CONFIG_STOPPED=RELAY_BUSY; exit 1; fi
as_user "$STAGE/snapshot_config.py" "$ROOT" "$BACKUP" snapshot
rollback() {
  trap - ERR
  for w in recruitment digital; do
    install -m0600 -o "$ACC" -g "$ACC" "$BACKUP/$w.yaml" "$ROOT/$w/sellbird.yaml"
    for f in product_knowledge.md vorlen_email_rules.md; do
      if [ -f "$BACKUP/$w-$f" ]; then install -m0600 -o "$ACC" -g "$ACC" "$BACKUP/$w-$f" "$ROOT/$w/skills/$f"; else rm -f "$ROOT/$w/skills/$f"; fi
    done
  done
  install -m0644 "$BACKUP/bridge-init.py" "$PKG/__init__.py"
  for f in dashboard.py inbox_routes.py signals.py; do install -m0644 "$BACKUP/$f" "$NATIVE/$f"; done
  as_user "$STAGE/snapshot_config.py" "$ROOT" "$BACKUP" restore || true
  systemctl restart vorlen-sellbird-recruitment.service vorlen-sellbird-digital.service || true
  systemctl start vorlen-sellbird-relay.timer || true
  echo CONFIG_STOPPED=ROLLED_BACK
}
trap rollback ERR
# Prepare native UI changes before applying targeting. These are strictly presentation, not permissions.
"$PY" "$D/patch_native.py" "$NATIVE"
install -m0644 "$D/bridge-init-config.py" "$PKG/__init__.py"
as_user "$STAGE/apply_profiles.py" "$ROOT" "$STAGE/profiles.json" apply
systemctl restart vorlen-sellbird-recruitment.service vorlen-sellbird-digital.service
"$PY" "$D/config-smoke.py"
test "$(memory)" -ge 230
for u in oracle-a1-server.timer vorlen-sellbird-digital.service vorlen-sellbird-recruitment.service vorlen-sellbird-private-tunnel.service vorlen-sellbird-mail.timer; do systemctl is-active --quiet "$u"; done
systemctl start vorlen-sellbird-relay.timer
systemctl is-active --quiet vorlen-sellbird-relay.timer
echo "AFTER_AVAILABLE_MIB=$(memory)"
echo "CAPACITY_TIMER_ACTIVE=1"
echo "SELLBIRD_RELAY_ACTIVE=1"
echo "LIVE_CONFIGURED=1"
