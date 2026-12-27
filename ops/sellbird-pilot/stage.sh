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
if ! systemctl is-active --quiet oracle-a1-server.timer; then echo STAGE_STOPPED=MONITOR_NOT_ACTIVE; exit 1; fi
if [ "$(mem_available)" -lt 450 ]; then echo STAGE_STOPPED=INSUFFICIENT_MEMORY; exit 1; fi
for service in channeldesk-browser.service channeldesk-browser-relay.service channeldesk-facebook-setup.service; do
  if systemctl is-active --quiet "$service"; then echo STAGE_STOPPED=CHANNELDESK_ACTIVE; exit 1; fi
done
if [ -e "$ROOT" ] || id "$ACCOUNT" >/dev/null 2>&1; then echo STAGE_STOPPED=ISOLATED_PATH_EXISTS; exit 1; fi
useradd --system --user-group --home-dir "$ROOT" --shell /usr/sbin/nologin "$ACCOUNT"
install -d -m0700 -o "$ACCOUNT" -g "$ACCOUNT" "$ROOT" "$ROOT/source" "$ROOT/bridge"
install -m0600 -o "$ACCOUNT" -g "$ACCOUNT" "$D/source.tar" "$ROOT/source.tar"
install -m0600 -o "$ACCOUNT" -g "$ACCOUNT" "$D/bridge.tar" "$ROOT/bridge.tar"
install -m0600 -o "$ACCOUNT" -g "$ACCOUNT" "$D/smoke.py" "$ROOT/smoke.py"
# Nothing from the upstream archive is extracted as root.
runuser -u "$ACCOUNT" -- tar -xf "$ROOT/source.tar" -C "$ROOT/source"
runuser -u "$ACCOUNT" -- tar -xf "$ROOT/bridge.tar" -C "$ROOT/bridge"
# Install only pinned upstream source and reviewed extension. Dependency
# installation is separately constrained; do not install browser binaries.
if ! systemd-run --quiet --wait --pipe --collect --unit=vorlen-sellbird-pilot-install --uid="$ACCOUNT" --gid="$ACCOUNT" -p MemoryMax=256M -p MemorySwapMax=0 -p CPUQuota=60% -p TasksMax=32 -p RuntimeMaxSec=420 --working-directory="$ROOT" /usr/bin/env -i HOME="$ROOT" PATH=/usr/local/bin:/usr/bin:/bin /bin/bash -c 'umask 077; python3 -m venv venv && venv/bin/python -m pip --isolated --disable-pip-version-check install --no-cache-dir --only-binary=:all: ./source ./bridge' >"$ROOT/install-private.log" 2>&1; then echo STAGE_STOPPED=DEPENDENCY_INSTALL_FAILED; exit 1; fi
echo FULL_PACKAGE_INSTALLED=1
if [ "$(mem_available)" -lt 350 ]; then echo STAGE_STOPPED=INSUFFICIENT_MEMORY_AFTER_INSTALL; exit 1; fi
# Limit the complete two-dashboard test + driver to 256MiB. No external IPs.
if ! systemd-run --quiet --wait --pipe --collect --unit=vorlen-sellbird-pilot-smoke --uid="$ACCOUNT" --gid="$ACCOUNT" -p MemoryMax=256M -p MemorySwapMax=0 -p CPUQuota=60% -p TasksMax=32 -p RuntimeMaxSec=90 -p IPAddressDeny=any -p IPAddressAllow=localhost --working-directory="$ROOT" /usr/bin/env -i HOME="$ROOT" PATH=/usr/local/bin:/usr/bin:/bin "$ROOT/venv/bin/python" "$ROOT/smoke.py" "$ROOT" >"$ROOT/smoke-private.log" 2>&1; then
  grep -E '^(SMOKE_FAILED=[A-Za-z]+|[A-Z_]+=([0-9]+))$' "$ROOT/smoke-private.log" || true
  echo STAGE_STOPPED=SMOKE_TEST_FAILED; exit 1
fi
grep -E '^[A-Z_]+=[0-9]+$' "$ROOT/smoke-private.log"
if ! systemctl is-active --quiet oracle-a1-server.timer; then echo STAGE_STOPPED=MONITOR_NOT_ACTIVE; exit 1; fi
echo "AFTER_AVAILABLE_MIB=$(mem_available)"
echo "AFTER_SWAP_USED_MIB=$(swap_used)"
echo CAPACITY_TIMER_ACTIVE=1
echo SELLBIRD_STAGED_IDLE=1
