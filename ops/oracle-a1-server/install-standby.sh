#!/bin/bash
# Stage only. No timer enable, start, acquisition, IAM or network changes.
set -euo pipefail
umask 077
stage="$1"
[[ "$(id -u)" = 0 && -d "$stage" ]]
app=/opt/oracle-a1-server
etc=/etc/oracle-a1-server
state=/var/lib/oracle-a1-server
if [[ -e "$etc/armed" || -e "$state/state.json" ]] ||
   systemctl is-active --quiet oracle-a1-server.service ||
   systemctl is-active --quiet oracle-a1-server.timer ||
   systemctl is-enabled --quiet oracle-a1-server.timer; then
    echo STAGING_BLOCKED_EXISTING_STATE
    exit 1
fi
if ! getent passwd oracle-a1-server >/dev/null; then
    useradd --system --user-group --home-dir /nonexistent --shell /usr/sbin/nologin oracle-a1-server
fi
[[ "$(id -u oracle-a1-server)" != 0 ]]
install -d -m 0755 "$app"
install -d -m 0700 "$etc"
install -d -m 0700 -o oracle-a1-server -g oracle-a1-server "$state"
for f in oracle-a1-server.py oracle-a1-acquire.py oracle-cost-audit.py; do
    install -o root -g root -m 0644 "$stage/$f" "$app/$f"
done
for f in oci-config oci-key resend-key; do
    test -s "$stage/$f"
    install -o root -g root -m 0600 "$stage/$f" "$etc/$f"
done
nice -n 15 python3 -m venv "$app/venv"
nice -n 15 "$app/venv/bin/python" -m pip install --disable-pip-version-check --quiet 'oci==2.194.0'
install -m 0644 "$stage/oracle-a1-server.service" /etc/systemd/system/
install -m 0644 "$stage/oracle-a1-server.timer" /etc/systemd/system/
systemd-analyze verify /etc/systemd/system/oracle-a1-server.service /etc/systemd/system/oracle-a1-server.timer
systemctl daemon-reload
CREDENTIALS_DIRECTORY="$etc" nice -n 15 "$app/venv/bin/python" "$app/oracle-a1-server.py" preflight
test ! -e "$etc/armed"
test ! -e "$state/state.json"
! systemctl is-active --quiet oracle-a1-server.timer
! systemctl is-enabled --quiet oracle-a1-server.timer
echo SERVER_STAGED_STANDBY
