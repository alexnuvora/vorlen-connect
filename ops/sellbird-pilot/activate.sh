#!/bin/bash
set -eu
umask 077
D="$1"
ROOT=/var/lib/vorlen-sellbird-pilot
ACCOUNT=vorlen-sellbird-pilot
GATEWAY=vorlen-sellbird-gateway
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
test ! -e /etc/vorlen-sellbird-gateway
test ! -e /usr/local/libexec/vorlen-sellbird-gateway.py
if id "$GATEWAY" >/dev/null 2>&1; then echo LIVE_STOPPED=GATEWAY_EXISTS; exit 1; fi
# Owner-authenticated, dedicated password-locked account with fixed SSH command.
useradd --system --user-group --home-dir /var/lib/vorlen-sellbird-gateway --shell /bin/sh "$GATEWAY"
install -d -m0755 -o root -g root /var/lib/vorlen-sellbird-gateway /var/lib/vorlen-sellbird-gateway/.ssh
install -d -m0750 -o root -g "$GATEWAY" /etc/vorlen-sellbird-gateway
install -d -m0755 /usr/local/libexec
install -m0755 -o root -g root "$D/gateway.py" /usr/local/libexec/vorlen-sellbird-gateway.py
# Input contains only the generated public SSH key, never a private key.
key=$(cat "$D/dot-key.pub")
if ! [[ "$key" =~ ^ssh-ed25519\ [A-Za-z0-9+/=]+\ vorlen-sellbird-restricted-dot$ ]]; then echo LIVE_STOPPED=INVALID_PUBLIC_KEY; exit 1; fi
printf 'restrict,command="/usr/bin/timeout 20s /usr/bin/python3 /usr/local/libexec/vorlen-sellbird-gateway.py" %s\n' "$key" > /var/lib/vorlen-sellbird-gateway/.ssh/authorized_keys
chmod 0644 /var/lib/vorlen-sellbird-gateway/.ssh/authorized_keys
for profile in recruitment digital; do
  install -m0640 -o root -g "$GATEWAY" "$ROOT/$profile/data/agent-token" "/etc/vorlen-sellbird-gateway/$profile.token"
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
systemctl daemon-reload
rollback() { systemctl disable --now vorlen-sellbird-recruitment.service vorlen-sellbird-digital.service >/dev/null 2>&1 || true; }
trap 'rollback' ERR
systemctl start vorlen-sellbird-recruitment.service vorlen-sellbird-digital.service
if ! python3 "$D/activate.py"; then rollback; echo LIVE_STOPPED=HEALTH_CHECK_FAILED; exit 1; fi
if [ "$(memory)" -lt 250 ] || ! systemctl is-active --quiet oracle-a1-server.timer; then rollback; echo LIVE_STOPPED=HEADROOM_OR_MONITOR; exit 1; fi
systemctl enable vorlen-sellbird-recruitment.service vorlen-sellbird-digital.service >/dev/null 2>&1
for service in recruitment digital; do
 peak=$(systemctl show "vorlen-sellbird-$service.service" -p MemoryPeak --value)
 if [[ "$peak" =~ ^[0-9]+$ ]]; then echo "${service^^}_PEAK_MIB=$((peak/1024/1024))"; fi
done
echo "AFTER_AVAILABLE_MIB=$(memory)"
echo CAPACITY_TIMER_ACTIVE=1
echo SELLBIRD_LIVE_LOOPBACK=1
