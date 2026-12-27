#!/bin/bash
set -eu
umask 077
D="$1"
ROOT=/var/lib/vorlen-sellbird-pilot
ACCOUNT=vorlen-sellbird-pilot
memory() { awk '/^MemAvailable:/ {printf "%d", $2/1024}' /proc/meminfo; }
echo "BEFORE_AVAILABLE_MIB=$(memory)"
if [ "$(memory)" -lt 400 ]; then echo LIVE_STOPPED=LOW_MEMORY; exit 1; fi
if ! systemctl is-active --quiet oracle-a1-server.timer; then echo LIVE_STOPPED=MONITOR_INACTIVE; exit 1; fi
for svc in channeldesk-browser.service channeldesk-browser-relay.service channeldesk-facebook-setup.service; do
 if systemctl is-active --quiet "$svc"; then echo LIVE_STOPPED=CHANNELDESK_ACTIVE; exit 1; fi
done
test -x "$ROOT/venv/bin/sellbird"
for profile in recruitment digital; do
 test -s "$ROOT/$profile/sellbird.yaml"
 test -s "$ROOT/$profile/data/agent-token"
 test ! -e "/etc/systemd/system/vorlen-sellbird-$profile.service"
done
test -s "$ROOT/relay-signing.pem"
# Actual remote unauthorized request must be rejected before services start.
if ! python3 - <<'PY'
import urllib.request, urllib.error
url='https://sellbird-relay.vorlen-tools.workers.dev/poll'
try:
    urllib.request.urlopen(urllib.request.Request(url, data=b'{}', method='POST', headers={'Content-Type':'application/json','User-Agent':'Vorlen-Sellbird-Relay/0.5 (+https://vorlen.co.uk)'}),timeout=12)
except urllib.error.HTTPError as e:
    if e.code!=401: raise SystemExit(1)
    print('UNAUTHORIZED_RELAY_REJECTED=1')
except Exception:
    raise SystemExit(1)
else:
    raise SystemExit(1)
PY
then echo LIVE_STOPPED=RELAY_AUTH_CHECK; exit 1; fi
# Verify server's own signed connection on the empty relay before activation.
if ! runuser -u "$ACCOUNT" -- /usr/bin/env -i HOME="$ROOT" PATH=/usr/bin:/bin /usr/bin/python3 - < "$D/relay.py"; then
  echo LIVE_STOPPED=SIGNED_RELAY_PREFLIGHT; exit 1
fi
echo SIGNED_RELAY_PREFLIGHT_OK=1
test ! -e /usr/local/libexec/vorlen-sellbird-relay.py
test ! -e /etc/systemd/system/vorlen-sellbird-relay.service
test ! -e /etc/systemd/system/vorlen-sellbird-relay.timer
install -d -m0755 /usr/local/libexec
install -m0755 -o root -g root "$D/relay.py" /usr/local/libexec/vorlen-sellbird-relay.py
for profile in recruitment digital; do
  port=15555
  [ "$profile" = recruitment ] || port=15556
  cat > "/etc/systemd/system/vorlen-sellbird-$profile.service" <<UNIT
[Unit]
Description=Vorlen Sellbird $profile review-only dashboard
After=network.target
[Service]
Type=simple
User=$ACCOUNT
Group=$ACCOUNT
WorkingDirectory=$ROOT/$profile
Environment=HOME=$ROOT/$profile
Environment=SELLBIRD_HOME=$ROOT/$profile
Environment=PATH=$ROOT/venv/bin:/usr/bin:/bin
ExecStart=$ROOT/venv/bin/sellbird dashboard --host 127.0.0.1 --port $port
UMask=0077
StandardOutput=null
StandardError=null
MemoryMax=160M
MemorySwapMax=0
CPUQuota=40%
TasksMax=32
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths=$ROOT/$profile
ProtectHome=true
PrivateTmp=true
IPAddressDeny=any
IPAddressAllow=localhost
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
Restart=no
[Install]
WantedBy=multi-user.target
UNIT
  chmod 0644 "/etc/systemd/system/vorlen-sellbird-$profile.service"
done
cat > /etc/systemd/system/vorlen-sellbird-relay.service <<UNIT
[Unit]
Description=Vorlen Sellbird private signed relay
After=network-online.target vorlen-sellbird-recruitment.service vorlen-sellbird-digital.service
[Service]
Type=oneshot
User=$ACCOUNT
Group=$ACCOUNT
WorkingDirectory=$ROOT
Environment=HOME=$ROOT
ExecStart=/usr/bin/python3 /usr/local/libexec/vorlen-sellbird-relay.py
UMask=0077
MemoryMax=64M
MemorySwapMax=0
CPUQuota=20%
TasksMax=12
RuntimeMaxSec=55
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
UNIT
cat > /etc/systemd/system/vorlen-sellbird-relay.timer <<'UNIT'
[Unit]
Description=Poll private Sellbird review relay
[Timer]
OnBootSec=30s
OnUnitInactiveSec=30s
AccuracySec=2s
Unit=vorlen-sellbird-relay.service
[Install]
WantedBy=timers.target
UNIT
chmod 0644 /etc/systemd/system/vorlen-sellbird-relay.service /etc/systemd/system/vorlen-sellbird-relay.timer
systemctl daemon-reload
rollback() { systemctl disable --now vorlen-sellbird-relay.timer vorlen-sellbird-recruitment.service vorlen-sellbird-digital.service >/dev/null 2>&1 || true; systemctl stop vorlen-sellbird-relay.service >/dev/null 2>&1 || true; }

trap 'rollback' ERR
systemctl start vorlen-sellbird-recruitment.service vorlen-sellbird-digital.service
if ! python3 "$D/activate.py"; then rollback; echo LIVE_STOPPED=HEALTH_CHECK_FAILED; exit 1; fi
if [ "$(memory)" -lt 250 ] || ! systemctl is-active --quiet oracle-a1-server.timer; then rollback; echo LIVE_STOPPED=HEADROOM_OR_MONITOR; exit 1; fi
systemctl start vorlen-sellbird-relay.service
if [ "$(memory)" -lt 250 ] || ! systemctl is-active --quiet oracle-a1-server.timer; then rollback; echo LIVE_STOPPED=HEADROOM_OR_MONITOR; exit 1; fi
systemctl enable vorlen-sellbird-recruitment.service vorlen-sellbird-digital.service >/dev/null 2>&1
systemctl enable --now vorlen-sellbird-relay.timer >/dev/null 2>&1
if ! systemctl is-active --quiet vorlen-sellbird-relay.timer; then rollback; echo LIVE_STOPPED=RELAY_TIMER; exit 1; fi
echo RELAY_TIMER_ACTIVE=1
for service in recruitment digital; do
 peak=$(systemctl show "vorlen-sellbird-$service.service" -p MemoryPeak --value)
 if [[ "$peak" =~ ^[0-9]+$ ]]; then echo "${service^^}_PEAK_MIB=$((peak/1024/1024))"; fi
done
echo "AFTER_AVAILABLE_MIB=$(memory)"
echo CAPACITY_TIMER_ACTIVE=1
echo SELLBIRD_LIVE_LOOPBACK=1
