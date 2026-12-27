#!/bin/bash
set -eu
umask 077
D="$1"
BASE=/var/lib/vorlen-sellbird-access
ROOT=/var/lib/vorlen-sellbird-pilot
TUSER=vorlen-sellbird-tunnel
ALIAS=10.231.241.51
BIN=/opt/vorlen-sellbird-tunnel/cloudflared
CONFIG=/etc/vorlen-sellbird-tunnel
memory() { awk '/^MemAvailable:/ {printf "%d", $2/1024}' /proc/meminfo; }
echo "BEFORE_AVAILABLE_MIB=$(memory)"
test "$(memory)" -ge 350
systemctl is-active --quiet oracle-a1-server.timer
systemctl is-active --quiet vorlen-sellbird-recruitment.service
systemctl is-active --quiet vorlen-sellbird-digital.service
systemctl is-active --quiet vorlen-sellbird-relay.timer
test -f "$BASE/tunnel-envelope.pem"
test ! -L "$BASE/tunnel-envelope.pem"
test ! -e /opt/vorlen-sellbird-tunnel
test ! -e "$CONFIG"
test ! -e /usr/local/libexec/vorlen-sellbird-private-proxy.py
if id "$TUSER" >/dev/null 2>&1; then echo ACCESS_STOPPED=ACCOUNT_EXISTS; exit 1; fi
for x in private-ip private-proxy private-tunnel; do
 test ! -e "/etc/systemd/system/vorlen-sellbird-$x.service"
done
# Repeat the route collision and loopback-port verification immediately before writes.
python3 - <<'PY'
import ipaddress,json,subprocess,socket
target=ipaddress.ip_address('10.231.241.51')
for r in json.loads(subprocess.check_output(['/usr/sbin/ip','-j','route','show','table','all'])):
 d=r.get('dst','default')
 if d=='default':continue
 try:
  if target in ipaddress.ip_network(d,strict=False):raise SystemExit('Private IP conflict')
 except ValueError:pass
with socket.socket() as s:
 if s.connect_ex(('127.0.0.1',20249))==0:raise SystemExit('Private tunnel metrics port occupied')
PY
echo '758796d8fdea3c095a6899865e50a7a80b99d12d63a6e0e881ac14dcb1da51c2  '"$D/cloudflared" | sha256sum -c - >/dev/null
# Signed bootstrap returns ciphertext only. Decrypt root-local and never log token.
TMP=$(mktemp -d "$BASE/bootstrap.XXXXXXXX")
trap 'rm -rf -- "$TMP"' EXIT
if ! runuser -u vorlen-sellbird-pilot -- /usr/bin/env -i HOME="$ROOT" PATH=/usr/bin:/bin /usr/bin/python3 - < "$D/tunnel-bootstrap.py" >"$TMP/envelope" 2>"$TMP/bootstrap-error"; then echo ACCESS_STOPPED=BOOTSTRAP_FAILED; exit 1; fi
test "$(wc -c < "$TMP/envelope")" = 512
openssl pkeyutl -decrypt -inkey "$BASE/tunnel-envelope.pem" -pkeyopt rsa_padding_mode:oaep -pkeyopt rsa_oaep_md:sha256 -in "$TMP/envelope" -out "$TMP/token"
python3 - "$TMP/token" <<'PY'
import json,base64,pathlib,sys
token=pathlib.Path(sys.argv[1]).read_text().strip()
assert len(token)>30 and len(token)<600
v=json.loads(base64.urlsafe_b64decode(token+'='*(-len(token)%4)))
assert v.get('t')=='312d1eed-256d-4cff-a17c-2006dfdd0b0a' and v.get('a')=='31d4e6d8069e8ed43d23fee9387486e6' and v.get('s')
PY
echo TUNNEL_TOKEN_DECRYPTED_LOCALLY=1
useradd --system --user-group --no-create-home --shell /usr/sbin/nologin "$TUSER"
install -d -m0755 -o root -g root /opt/vorlen-sellbird-tunnel
install -m0755 -o root -g root "$D/cloudflared" "$BIN"
install -d -m0750 -o root -g "$TUSER" "$CONFIG"
install -m0600 -o "$TUSER" -g "$TUSER" "$TMP/token" "$CONFIG/token"
install -d -m0755 /usr/local/libexec
install -m0755 -o root -g root "$D/private-dashboard-proxy.py" /usr/local/libexec/vorlen-sellbird-private-proxy.py
cat > /etc/systemd/system/vorlen-sellbird-private-ip.service <<'UNIT'
[Unit]
Description=Dedicated loopback-only private Sellbird address
After=network.target
Before=vorlen-sellbird-private-proxy.service vorlen-sellbird-private-tunnel.service
[Service]
Type=oneshot
ExecStart=/usr/sbin/ip address add 10.231.241.51/32 dev lo scope host
ExecStop=/usr/sbin/ip address del 10.231.241.51/32 dev lo
RemainAfterExit=yes
[Install]
WantedBy=multi-user.target
UNIT
cat > /etc/systemd/system/vorlen-sellbird-private-proxy.service <<UNIT
[Unit]
Description=Private native Sellbird dashboard viewing bridge
Requires=vorlen-sellbird-private-ip.service
After=vorlen-sellbird-private-ip.service vorlen-sellbird-recruitment.service vorlen-sellbird-digital.service
PartOf=vorlen-sellbird-private-ip.service
[Service]
Type=simple
User=vorlen-sellbird-pilot
Group=vorlen-sellbird-pilot
ExecStart=/usr/bin/python3 /usr/local/libexec/vorlen-sellbird-private-proxy.py
UMask=0077
MemoryMax=64M
MemorySwapMax=0
CPUQuota=30%
TasksMax=40
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
IPAddressDeny=any
IPAddressAllow=localhost 10.231.241.51/32
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
Restart=no
[Install]
WantedBy=multi-user.target
UNIT
cat > /etc/systemd/system/vorlen-sellbird-private-tunnel.service <<UNIT
[Unit]
Description=Cloudflare private Sellbird dashboard tunnel
Requires=vorlen-sellbird-private-ip.service vorlen-sellbird-private-proxy.service
After=network-online.target vorlen-sellbird-private-proxy.service
StartLimitIntervalSec=600
StartLimitBurst=3
[Service]
Type=simple
User=$TUSER
Group=$TUSER
ExecStart=$BIN tunnel --no-autoupdate --metrics 127.0.0.1:20249 run --token-file $CONFIG/token
Environment=GOMEMLIMIT=96MiB
Environment=GOGC=75
UMask=0077
MemoryMax=160M
MemorySwapMax=0
CPUQuota=40%
TasksMax=40
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
PrivateTmp=true
CapabilityBoundingSet=
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
Restart=on-failure
RestartSec=10
StandardOutput=null
StandardError=null
[Install]
WantedBy=multi-user.target
UNIT
chmod 0644 /etc/systemd/system/vorlen-sellbird-private-{ip,proxy,tunnel}.service
systemctl daemon-reload
rollback() {
 systemctl disable --now vorlen-sellbird-private-tunnel.service vorlen-sellbird-private-proxy.service vorlen-sellbird-private-ip.service >/dev/null 2>&1 || true
}
trap 'rollback; echo ACCESS_STOPPED=NEW_SERVICE_FAILED' ERR
systemctl start vorlen-sellbird-private-ip.service
systemctl start vorlen-sellbird-private-proxy.service
sleep 2
if ! python3 "$D/private-dashboard-smoke.py"; then rollback; echo ACCESS_STOPPED=PRIVATE_VIEW_SMOKE_FAILED; exit 1; fi
systemctl start vorlen-sellbird-private-tunnel.service
sleep 15
systemctl is-active --quiet vorlen-sellbird-private-tunnel.service
systemctl is-active --quiet vorlen-sellbird-private-proxy.service
if [ "$(memory)" -lt 230 ] || ! systemctl is-active --quiet oracle-a1-server.timer || ! systemctl is-active --quiet vorlen-sellbird-relay.timer; then rollback; echo ACCESS_STOPPED=HEADROOM_OR_EXISTING_SERVICE; exit 1; fi
systemctl enable vorlen-sellbird-private-ip.service vorlen-sellbird-private-proxy.service vorlen-sellbird-private-tunnel.service >/dev/null 2>&1
echo "AFTER_AVAILABLE_MIB=$(memory)"
echo CAPACITY_TIMER_ACTIVE=1
echo SELLBIRD_RELAY_ACTIVE=1
echo PRIVATE_TUNNEL_ACTIVE=1
echo PRIVATE_DASHBOARD_ACTIVE=1
