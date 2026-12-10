#!/bin/bash
set -euo pipefail
umask 077
stage="$1"
test "$(id -u)" = 0
test "$(hostname)" = vorlen
[[ "$stage" =~ ^/tmp/channeldesk-facebook-setup\.[A-Za-z0-9]+$ ]]
test -d "$stage" && test ! -L "$stage"
test "$(git hash-object "$stage/facebook_setup_worker.py")" = 631751f388e441f7325aee7478226b46635cf152
test "$(git hash-object "$stage/channeldesk-facebook-setup.service")" = 6fc6f4d49db56384f92d6b3f10fa5d4a8be75b73
test "$(systemctl is-active channeldesk-browser.service)" = active
test "$(systemctl is-active channeldesk-browser-relay.service)" = active
test "$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)" -ge 563200
for p in /opt/channeldesk-facebook-setup /etc/channeldesk-facebook-setup /var/lib/channeldesk-facebook-setup /etc/systemd/system/channeldesk-facebook-setup.service; do test ! -e "$p" && test ! -L "$p"; done
! getent passwd channeldesk-facebook-setup >/dev/null
! getent group channeldesk-facebook-setup >/dev/null
/opt/vorlen-session-venv/bin/python -c 'import cryptography,playwright;assert cryptography.__version__=="46.0.3"'
rollback() {
 rc=$?
 if [ "$rc" -ne 0 ]; then
  set +e
  systemctl disable --now channeldesk-facebook-setup.service >/dev/null 2>&1
  rm -f /etc/systemd/system/channeldesk-facebook-setup.service
  rm -rf -- /opt/channeldesk-facebook-setup /etc/channeldesk-facebook-setup /var/lib/channeldesk-facebook-setup
  getent passwd channeldesk-facebook-setup >/dev/null && userdel channeldesk-facebook-setup
  getent group channeldesk-facebook-setup >/dev/null && groupdel channeldesk-facebook-setup
  systemctl daemon-reload
  echo 'Private Facebook setup installation failed; only newly created service was removed.'
 fi
}
trap rollback EXIT
useradd --system --no-create-home --home-dir /var/lib/channeldesk-facebook-setup --shell /usr/sbin/nologin --user-group channeldesk-facebook-setup
install -d -o root -g root -m 0755 /opt/channeldesk-facebook-setup
install -d -o root -g root -m 0700 /etc/channeldesk-facebook-setup
install -d -o channeldesk-facebook-setup -g channeldesk-facebook-setup -m 0700 /var/lib/channeldesk-facebook-setup
install -o root -g root -m 0644 "$stage/facebook_setup_worker.py" /opt/channeldesk-facebook-setup/
install -o root -g root -m 0644 "$stage/channeldesk-facebook-setup.service" /etc/systemd/system/
/opt/vorlen-session-venv/bin/python - <<'PY'
import os,secrets
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives import serialization
root=Path('/etc/channeldesk-facebook-setup')
key=rsa.generate_private_key(public_exponent=65537,key_size=3072)
files={'token':secrets.token_urlsafe(32).encode('ascii'),'private.pem':key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()),'vault.key':secrets.token_bytes(32)}
for name,data in files.items():
 fd=os.open(root/name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
 with os.fdopen(fd,'wb') as f:f.write(data)
PY
for p in /etc/channeldesk-facebook-setup/{token,private.pem,vault.key}; do
 test "$(stat -c '%U:%G:%a' "$p")" = root:root:600
 ! runuser -u channeldesk-browser -- test -r "$p"
 ! runuser -u channeldesk-browser-relay -- test -r "$p"
 ! runuser -u channeldesk-facebook-setup -- test -r "$p"
done
! runuser -u channeldesk-facebook-setup -- test -r /var/lib/channeldesk-browser
systemctl daemon-reload
# Test the exact isolated UID and sandbox with a blank synthetic page; no Facebook login.
systemd-run --quiet --wait --pipe --collect --uid=channeldesk-facebook-setup --property=NoNewPrivileges=yes --property=MemoryMax=450M --property=ProtectSystem=strict --property=StateDirectory=channeldesk-facebook-setup --property=StateDirectoryMode=0700 --property=ProtectHome=true --property=PrivateTmp=true --property=RuntimeMaxSec=45s --property=IPAddressDeny="10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16 100.64.0.0/10 fc00::/7 fe80::/10 127.0.0.0/8 ::1/128" --property=IPAddressAllow=127.0.0.53/32 --setenv=HOME=/var/lib/channeldesk-facebook-setup --setenv=PLAYWRIGHT_BROWSERS_PATH=/opt/vorlen-session-browsers /opt/vorlen-session-venv/bin/python - <<'PY'
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
 b=p.chromium.launch(channel='chromium',headless=True,chromium_sandbox=True,args=['--disable-dev-shm-usage'],timeout=20000)
 try:
  page=b.new_page(viewport={'width':960,'height':700})
  page.set_content('<h1>Synthetic browser setup test</h1>')
  assert page.locator('h1').inner_text()=='Synthetic browser setup test'
  img=page.screenshot(type='jpeg')
  assert img[:2]==b'\xff\xd8' and img[-2:]==b'\xff\xd9'
 finally:b.close()
print('PRIVATE_BROWSER_SANDBOX_PASS')
PY
! systemctl is-active --quiet channeldesk-facebook-setup.service
# Only a public key and one-way verifier are emitted; no private key, bearer or vault key.
/opt/vorlen-session-venv/bin/python - <<'PY'
import base64,hashlib
from pathlib import Path
from cryptography.hazmat.primitives import serialization
root=Path('/etc/channeldesk-facebook-setup')
key=serialization.load_pem_private_key((root/'private.pem').read_bytes(),password=None)
pub=key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
print('FACEBOOK_SETUP_PUBLIC_KEY='+base64.b64encode(pub).decode('ascii'))
print('FACEBOOK_SETUP_RELAY_SHA256='+hashlib.sha256((root/'token').read_bytes()).hexdigest())
PY
trap - EXIT
echo FACEBOOK_SETUP_INSTALLED_STANDBY
