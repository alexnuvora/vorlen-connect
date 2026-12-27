#!/bin/bash
set -u
umask 077
D="$1"
ROOT=/var/lib/vorlen-sellbird-pilot
PY="$ROOT/venv/bin/python"
for u in oracle-a1-server.timer vorlen-sellbird-digital.service vorlen-sellbird-recruitment.service vorlen-sellbird-relay.timer vorlen-sellbird-private-tunnel.service vorlen-sellbird-mail.timer; do
 n=$(echo "$u" | tr '[:lower:].-' '[:upper:]__')
 if systemctl is-active --quiet "$u"; then echo "${n}_ACTIVE=1"; else echo "${n}_ACTIVE=0"; fi
done
test ! -e "$ROOT/profile-config-backup" && echo BACKUP_ABSENT=1 || echo BACKUP_ABSENT=0
PKG=$("$PY" -c 'import importlib.util,pathlib; print(pathlib.Path(importlib.util.find_spec("vorlen_dot_bridge").origin).parent.resolve())' 2>/dev/null)
NATIVE=$("$PY" -c 'import importlib.util,pathlib; print(pathlib.Path(importlib.util.find_spec("sellbird").origin).parent.resolve())' 2>/dev/null)
case "$PKG" in "$ROOT"/venv/*/site-packages/vorlen_dot_bridge) echo BRIDGE_PATH_OK=1;; *) echo BRIDGE_PATH_OK=0;; esac
case "$NATIVE" in "$ROOT"/venv/*/site-packages/sellbird) echo NATIVE_PATH_OK=1;; *) echo NATIVE_PATH_OK=0;; esac
if "$PY" -c 'from cryptography.hazmat.primitives.ciphers.aead import AESGCM' >/dev/null 2>&1; then echo AESGCM_AVAILABLE=1; else echo AESGCM_AVAILABLE=0; fi
T=$(mktemp -d "$ROOT/profile-diagnostic.XXXXXXXX")
trap 'rm -rf -- "$T"' EXIT
if "$PY" "$D/decrypt_profiles.py" "$D/profiles-envelope.json" /var/lib/vorlen-sellbird-access/tunnel-envelope.pem "$T/profiles.json" >"$T/decrypt-out" 2>"$T/decrypt-error"; then
 echo ENVELOPE_DECRYPT_OK=1
else
 echo ENVELOPE_DECRYPT_OK=0
 if grep -q 'ModuleNotFoundError' "$T/decrypt-error"; then echo DECRYPT_MODULE_MISSING=1; fi
 if grep -q 'InvalidTag' "$T/decrypt-error"; then echo DECRYPT_INVALID_TAG=1; fi
 if grep -q 'ValueError' "$T/decrypt-error"; then echo DECRYPT_VALUE_ERROR=1; fi
 exit 0
fi
chmod 700 "$T"; chown -R vorlen-sellbird-pilot:vorlen-sellbird-pilot "$T"
install -m0644 -o vorlen-sellbird-pilot -g vorlen-sellbird-pilot "$D/apply_profiles.py" "$T/apply_profiles.py"
if runuser -u vorlen-sellbird-pilot -- "$PY" "$T/apply_profiles.py" "$ROOT" "$T/profiles.json" validate >"$T/out" 2>"$T/error"; then echo SCHEMA_VALID=1; else 
 echo SCHEMA_VALID=0
 for t in ModuleNotFoundError ImportError PermissionError AssertionError ConfigError ValidationError FileNotFoundError; do if grep -q "$t" "$T/error"; then printf 'VALIDATE_%s=1\n' "$(echo "$t" | tr '[:lower:]' '[:upper:]')"; fi; done
fi
echo DIAGNOSTIC_COMPLETE=1
