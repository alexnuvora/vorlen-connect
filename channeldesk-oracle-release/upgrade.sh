#!/bin/bash
set -euo pipefail
umask 077
stage="$1"
test "$(id -u)" = 0
test "$(hostname)" = vorlen
[[ "$stage" =~ ^/tmp/channeldesk-browser\.[A-Za-z0-9]+$ ]]
test -d "$stage" && test ! -L "$stage"
test "$(stat -c '%U:%G:%a' /opt/channeldesk-browser)" = root:root:755
test ! -L /opt/channeldesk-browser
test "$(getent passwd channeldesk-browser | cut -d: -f6-7)" = /var/lib/channeldesk-browser:/usr/sbin/nologin
test "$(systemctl is-active channeldesk-browser.service)" = active
test "$(systemctl is-enabled channeldesk-browser.service)" = enabled
! systemctl is-active --quiet channeldesk-browser-relay.service
test "$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)" -ge 609280
for file in /opt/channeldesk-browser/{worker.py,client.py} /etc/systemd/system/channeldesk-browser.service; do
  test ! -L "$file"
  test "$(stat -c '%U:%G:%a' "$file")" = root:root:644
done
test "$(git hash-object /opt/channeldesk-browser/worker.py)" = b18076d0a56c42424ebb2ed2f82006aaee1f8c35
test "$(git hash-object /opt/channeldesk-browser/client.py)" = bf2fbaa35e05c6fc6119bd41bac28b6bbcfaeb87
test "$(git hash-object /etc/systemd/system/channeldesk-browser.service)" = c16aa3ea6a78e6c0e279b4dc5305328a2972ab81
test "$(git hash-object "$stage/worker.py")" = 3472303f6644b68bb73ebc1fe7a43601c28af04b
test "$(git hash-object "$stage/relay.py")" = c9678082c86d0f847d6b20e805ad141dd3f18126
test "$(git hash-object "$stage/channeldesk-browser.service")" = 6ef292bec5f76a563252ef4682d5f9131c30d320
test "$(git hash-object "$stage/channeldesk-browser-relay.service")" = 0083fd861d06e93a9779a3ccf7c59a0cee7f25e7
for file in /opt/channeldesk-browser/relay.py /etc/systemd/system/channeldesk-browser-relay.service /etc/channeldesk-browser; do
  test ! -e "$file" && test ! -L "$file"
done
! getent passwd channeldesk-browser-relay >/dev/null
! getent group channeldesk-browser-relay >/dev/null
backup="$(mktemp -d /var/backups/channeldesk-browser.XXXXXXXX)"
cp -p /opt/channeldesk-browser/worker.py /etc/systemd/system/channeldesk-browser.service "$backup/"
rollback() {
  rc=$?
  if [ "$rc" -ne 0 ]; then
    set +e
    systemctl disable --now channeldesk-browser-relay.service >/dev/null 2>&1
    systemctl stop channeldesk-browser.service
    install -o root -g root -m 0644 "$backup/worker.py" /opt/channeldesk-browser/worker.py
    install -o root -g root -m 0644 "$backup/channeldesk-browser.service" /etc/systemd/system/channeldesk-browser.service
    rm -f /opt/channeldesk-browser/relay.py /etc/systemd/system/channeldesk-browser-relay.service /etc/channeldesk-browser/relay-token
    rmdir /etc/channeldesk-browser
    if getent passwd channeldesk-browser-relay >/dev/null; then userdel channeldesk-browser-relay; fi
    if getent group channeldesk-browser-relay >/dev/null; then groupdel channeldesk-browser-relay; fi
    systemctl daemon-reload
    systemctl start channeldesk-browser.service
    systemctl is-active channeldesk-browser.service
    echo 'ChannelDesk upgrade failed; attempted restoration of old worker. Inspect before retry.'
  fi
}
trap rollback EXIT
systemctl stop channeldesk-browser.service
test "$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)" -ge 609280
useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin --user-group channeldesk-browser-relay
install -d -o root -g root -m 0700 /etc/channeldesk-browser
python3 - <<'PY'
import os,secrets
token=secrets.token_urlsafe(32)
assert len(token)==43
fd=os.open('/etc/channeldesk-browser/relay-token',os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
with os.fdopen(fd,'w',encoding='ascii') as f: f.write(token)
PY
test "$(stat -c '%U:%G:%a' /etc/channeldesk-browser/relay-token)" = root:root:600
install -o root -g root -m 0644 "$stage/worker.py" "$stage/relay.py" /opt/channeldesk-browser/
install -o root -g root -m 0644 "$stage/channeldesk-browser.service" "$stage/channeldesk-browser-relay.service" /etc/systemd/system/
systemctl daemon-reload
systemctl start channeldesk-browser.service
for i in $(seq 1 12); do test -S /run/channeldesk-browser/public.sock && break; sleep 1; done
test "$(stat -c '%U:%G:%a' /run/channeldesk-browser/public.sock)" = channeldesk-browser:channeldesk-browser:660
test "$(stat -c '%U:%G:%a' /run/channeldesk-browser/worker.sock)" = channeldesk-browser:channeldesk-browser:600
test "$(stat -c '%U:%G:%a' /var/lib/channeldesk-browser)" = channeldesk-browser:channeldesk-browser:700
! runuser -u channeldesk-browser -- test -r /etc/channeldesk-browser/relay-token
! runuser -u channeldesk-browser-relay -- test -r /etc/channeldesk-browser/relay-token
! runuser -u channeldesk-browser-relay -- test -r /var/lib/channeldesk-browser
# Use the same account/group as the relay, without actually starting its polling service.
systemd-run --quiet --wait --pipe --collect --uid=channeldesk-browser-relay --property=SupplementaryGroups=channeldesk-browser /usr/bin/python3 - <<'PY'
import socket,json,base64
def request(path,payload):
    with socket.socket(socket.AF_UNIX) as c:
        c.settimeout(90);c.connect(path)
        c.sendall(json.dumps(payload).encode()+b'\n')
        with c.makefile('rb') as r:return json.loads(r.readline(1300001))
try:
    request('/run/channeldesk-browser/worker.sock',{'action':'health'})
except PermissionError:
    print('PRIVATE_SOCKET_DENIED')
else:raise RuntimeError('Private socket unexpectedly accessible')
assert request('/run/channeldesk-browser/public.sock',{'action':'health'})=={'ok':False,'error':'invalid_request'}
for mode,width,height in [('desktop',1440,900),('mobile',390,844)]:
    r=request('/run/channeldesk-browser/public.sock',{'action':'public_inspect','url':'https://channel-desk-61xl.vercel.app/login','viewport':mode,'scrollY':0})
    assert r.get('ok') and r.get('httpStatus')==200 and r.get('path')=='/login',r.get('error','unexpected response')
    assert r['viewport']['width']==width and r['viewport']['height']==height and not r['horizontalOverflow']
    img=base64.b64decode(r.pop('screenshotJpegBase64'),validate=True)
    assert img[:2]==b'\xff\xd8' and img[-2:]==b'\xff\xd9'
    print(json.dumps(r))
PY
systemctl is-active channeldesk-browser.service
! systemctl is-active --quiet channeldesk-browser-relay.service
# Only the verifier is output; the bearer token never leaves this host.
python3 - <<'PY'
import hashlib,pathlib
token=pathlib.Path('/etc/channeldesk-browser/relay-token').read_bytes()
assert len(token)==43
print('RELAY_VERIFIER_SHA256='+hashlib.sha256(token).hexdigest())
PY
trap - EXIT
echo CHANNELDESK_RELAY_INSTALLED_STANDBY
