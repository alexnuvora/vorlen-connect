#!/bin/bash
set -eu
umask 077
ROOT=/var/lib/vorlen-sellbird-pilot
ACCOUNT=vorlen-sellbird-pilot
D=$1
mem_available() { awk '/^MemAvailable:/ {printf "%d", $2/1024}' /proc/meminfo; }
swap_used() { awk '/^SwapTotal:/ {t=$2} /^SwapFree:/ {f=$2} END {printf "%d", (t-f)/1024}' /proc/meminfo; }
echo "BEFORE_AVAILABLE_MIB=$(mem_available)"
echo "BEFORE_SWAP_USED_MIB=$(swap_used)"
test "$(stat -c %U "$ROOT")" = "$ACCOUNT"
test -f "$ROOT/source/pyproject.toml"
test -f "$ROOT/bridge/pyproject.toml"
test -f "$ROOT/smoke.py"
test -f "$ROOT/relay-signing.pem"
test ! -e "$ROOT/recruitment"
test ! -e "$ROOT/digital"
test ! -e "$ROOT/venv/bin/sellbird"
test ! -e "$ROOT/venv-incomplete"
test ! -e "$ROOT/wheelhouse"
if ! systemctl is-active --quiet oracle-a1-server.timer; then echo STAGE_STOPPED=MONITOR_NOT_ACTIVE; exit 1; fi
if [ "$(mem_available)" -lt 450 ]; then echo STAGE_STOPPED=INSUFFICIENT_MEMORY; exit 1; fi
for service in channeldesk-browser.service channeldesk-browser-relay.service channeldesk-facebook-setup.service; do
 if systemctl is-active --quiet "$service"; then echo STAGE_STOPPED=CHANNELDESK_ACTIVE; exit 1; fi
done
# preserve partial environment, don't alter previous install logs
mv "$ROOT/venv" "$ROOT/venv-incomplete"
install -d -m0700 -o "$ACCOUNT" -g "$ACCOUNT" "$ROOT/wheelhouse"
install -m0600 -o "$ACCOUNT" -g "$ACCOUNT" "$D/wheelhouse.tar" "$ROOT/wheelhouse.tar"
runuser -u "$ACCOUNT" -- tar -xf "$ROOT/wheelhouse.tar" -C "$ROOT/wheelhouse"
runuser -u "$ACCOUNT" -- /bin/bash -c 'set -eu; cd /var/lib/vorlen-sellbird-pilot/wheelhouse; sha256sum -c SHA256SUMS >/dev/null'
# Offline wheel installation avoids remote dependency resolution and ensurepip.
# The runner built wheels against the attested host Python 3.14 ABI.
if ! systemd-run --quiet --wait --pipe --collect --unit=vorlen-sellbird-pilot-wheel-install --uid="$ACCOUNT" --gid="$ACCOUNT" -p MemoryMax=300M -p MemorySwapMax=0 -p CPUQuota=60% -p TasksMax=32 -p RuntimeMaxSec=420 -p IPAddressDeny=any -p IPAddressAllow=localhost --working-directory="$ROOT" /usr/bin/env -i HOME="$ROOT" PATH=/usr/local/bin:/usr/bin:/bin /bin/bash -c 'set -eu; umask 077; python3 -c "import sys; assert sys.version_info[:2] == (3, 14)"; python3 -m venv --without-pip venv; set -- wheelhouse/pip-*.whl; test "$#" = 1; test -f "$1"; PYTHONPATH="$PWD/$1" venv/bin/python -m pip --isolated --disable-pip-version-check install --no-index --find-links="$PWD/wheelhouse" --only-binary=:all: pip sellbird==0.5.0 vorlen-dot-sellbird-bridge==0.1.0; venv/bin/python -m pip check; test -x venv/bin/sellbird' >"$ROOT/wheel-install-private.log" 2>&1; then
 python3 - "$ROOT/wheel-install-private.log" <<'PY'
import re,sys,pathlib
s=pathlib.Path(sys.argv[1]).read_text(errors='replace')
for tag,pattern in {'PIP_BOOTSTRAP':r'No module named pip','VENV_ERROR':r'Error: Command.* returned non-zero|No module named venv','PACKAGE_UNAVAILABLE':r'No matching distribution found|Could not find a version','MEMORY':r'Killed|OOM|memory limit','UNIT_ERROR':r'Failed to start|Failed to resolve|Failed to set up|Invalid argument','PERMISSION':r'Permission denied|Operation not permitted','ABI':r'not a supported wheel|wrong ELF|GLIBC_','DISK':r'No space left','UNKNOWN':r'error|failed'}.items(): print('DIAG_'+tag+'='+str(int(bool(re.search(pattern,s,re.I)))))
# Only fixed diagnostic categories; no raw log or URLs.
PY
 echo STAGE_STOPPED=OFFLINE_WHEEL_INSTALL_FAILED; exit 1
fi
echo FULL_PACKAGE_INSTALLED=1
if [ "$(mem_available)" -lt 350 ]; then echo STAGE_STOPPED=INSUFFICIENT_MEMORY_AFTER_INSTALL; exit 1; fi
if ! systemd-run --quiet --wait --pipe --collect --unit=vorlen-sellbird-pilot-smoke-repair --uid="$ACCOUNT" --gid="$ACCOUNT" -p MemoryMax=256M -p MemorySwapMax=0 -p CPUQuota=60% -p TasksMax=32 -p RuntimeMaxSec=90 -p IPAddressDeny=any -p IPAddressAllow=localhost --working-directory="$ROOT" /usr/bin/env -i HOME="$ROOT" PATH=/usr/local/bin:/usr/bin:/bin "$ROOT/venv/bin/python" "$ROOT/smoke.py" "$ROOT" >"$ROOT/smoke-private.log" 2>&1; then
 grep -E '^(SMOKE_FAILED=[A-Za-z]+|[A-Z_]+=([0-9]+))$' "$ROOT/smoke-private.log" || true
 echo STAGE_STOPPED=SMOKE_TEST_FAILED; exit 1
fi
grep -E '^[A-Z_]+=[0-9]+$' "$ROOT/smoke-private.log"
if ! systemctl is-active --quiet oracle-a1-server.timer; then echo STAGE_STOPPED=MONITOR_NOT_ACTIVE; exit 1; fi
echo "AFTER_AVAILABLE_MIB=$(mem_available)"
echo "AFTER_SWAP_USED_MIB=$(swap_used)"
echo CAPACITY_TIMER_ACTIVE=1
echo SELLBIRD_STAGED_IDLE=1
