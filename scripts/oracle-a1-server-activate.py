"""Arm the verified standby installation once, then observe its first live result."""
import hashlib
import importlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

stage = importlib.import_module("oracle-a1-server-stage")
gate = importlib.import_module("oracle-a1-server-gate")
a = stage.a
BASE = Path(__file__).resolve().parents[1]

def remote_script():
    files = {}
    for name in ("oracle-a1-server.py", "oracle-a1-acquire.py", "oracle-cost-audit.py"):
        files["/opt/oracle-a1-server/" + name] = BASE / "scripts" / name
    for name in ("oracle-a1-server.service", "oracle-a1-server.timer"):
        files["/etc/systemd/system/" + name] = BASE / "ops/oracle-a1-server" / name
    hashes = "\n".join(hashlib.sha256(p.read_bytes()).hexdigest() + "  " + k for k, p in files.items())
    return """set -euo pipefail
umask 077
app=/opt/oracle-a1-server
etc=/etc/oracle-a1-server
state=/var/lib/oracle-a1-server
test "$(id -u)" = 0
sha256sum --check --status <<'HASHES'
""" + hashes + """
HASHES
test -x "$app/venv/bin/python"
test -d "$state"
test ! -e "$etc/armed"
test ! -e "$state/state.json"
test ! -e "$state/halt"
test "$(systemctl is-active oracle-a1-server.service)" = inactive
test "$(systemctl is-active oracle-a1-server.timer)" = inactive
test "$(systemctl is-enabled oracle-a1-server.timer)" = disabled
test -z "$(systemctl show oracle-a1-server.service -p DropInPaths --value)"
test -z "$(systemctl show oracle-a1-server.timer -p DropInPaths --value)"
if pgrep -f '(^|[ /])oracle-a1-(acquire|server)\\.py([[:space:]]|$)' >/dev/null; then
    echo SERVER_OTHER_LAUNCHER_FOUND
    exit 1
else
    test "$?" = 1
fi
if grep -R -E -l 'oracle-a1-(acquire|server)\\.py' /etc/cron.d /etc/crontab /var/spool/cron/crontabs /etc/systemd/system --exclude=oracle-a1-server.service --exclude=oracle-a1-server.timer >/dev/null 2>&1; then
    echo SERVER_OTHER_LAUNCHER_FOUND
    exit 1
fi
test "$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)" -ge 225280
test "$(df -Pk "$state" | awk 'END {print $4}')" -ge 153600
for f in oci-config oci-key resend-key; do
    test -s "$etc/$f"
    test "$(stat -c '%u:%a' "$etc/$f")" = 0:600
done
CREDENTIALS_DIRECTORY="$etc" nice -n 15 "$app/venv/bin/python" "$app/oracle-a1-server.py" preflight
# Seed once, never overwrite an existing receipt or ambiguous state.
"$app/venv/bin/python" - <<'PY'
import json, os, pwd
from datetime import datetime, timezone
from pathlib import Path
state = Path("/var/lib/oracle-a1-server/state.json")
user = pwd.getpwnam("oracle-a1-server")
with state.open("x") as f:
    os.fchown(f.fileno(), user.pw_uid, user.pw_gid)
    os.fchmod(f.fileno(), 0o600)
    json.dump({"phase":"ready","at":datetime.now(timezone.utc).isoformat()}, f)
    f.flush()
    os.fsync(f.fileno())
d = os.open(state.parent, os.O_DIRECTORY)
os.fsync(d)
os.close(d)
PY
( set -o noclobber; printf '%s\\n' 'legacy GitHub launcher disabled and settled' > "$etc/armed" )
chmod 0600 "$etc/armed"
sync -f "$etc/armed"
since="$(date -u '+%Y-%m-%d %H:%M:%S UTC')"
systemctl enable --now oracle-a1-server.timer
systemctl is-enabled --quiet oracle-a1-server.timer
systemctl is-active --quiet oracle-a1-server.timer
echo SERVER_TIMER_ARMED_ACTIVE
echo SERVER_TIMER_REBOOT_PERSISTENT
# The first systemd timer wake is the only launcher. This is observation only.
end=$((SECONDS + 1200))
while (( SECONDS < end )); do
    phase=$("$app/venv/bin/python" -c 'import json; print(json.load(open("/var/lib/oracle-a1-server/state.json"))["phase"])')
    case "$phase" in
        retry|notified|blocked)
            journalctl -u oracle-a1-server.service --since "$since" -o cat --no-pager |
                grep -E '^(Verified FREE_TIER subscription, no payment intent or upgrade\\.|Free Tier footprint: [0-9]+ existing A1, [0-9]+ GB boot/block; proposed [0-9]+ GB\\.|Submitting LaunchInstance UK-LONDON-1-AD-[13] VM\\.Standard\\.A1\\.Flex 2 OCPUs 12 GB|AD-[13] launch result: (no_capacity|rate_limited|accepted)|SAFE_RETRY (no_capacity|rate_limited)|VERIFIED RUNNING channeldesk-a1: VM\\.Standard\\.A1\\.Flex, 2 OCPUs, 12 GB, UK-LONDON-1-AD-[13]|SUCCESS_EMAIL_(ACCEPTED|PREVIOUSLY_ACCEPTED)|BLOCKED: reconciliation required; no further launch)$' || true
            echo "SERVER_LIVE_STATE $phase"
            if [[ "$phase" == retry ]]; then
                systemctl is-active --quiet oracle-a1-server.timer
                exit 0
            fi
            if [[ "$phase" == notified ]]; then
                test -e "$state/halt"
                exit 0
            fi
            exit 1
            ;;
        ready|submitting|accepted|verified|notifying) ;;
        *) echo SERVER_UNRECOGNIZED_STATE; exit 1 ;;
    esac
    sleep 10
done
echo SERVER_LIVE_VERIFICATION_PENDING
exit 1
"""

def main():
    os.umask(0o077)
    if not gate.disabled():
        raise a.Blocked("Legacy workflow not disabled")
    ssh_key = os.environ.pop("VORLEN_WORKER_SSH_PRIVATE_KEY")
    cfg = a.config()
    a.free_plan(cfg)
    host, key = stage.trusted_host(cfg)
    print("SSH_HOST_ATTESTED", flush=True)
    # Re-check after host attestation, immediately before any activation command.
    if not gate.disabled():
        raise a.Blocked("Legacy workflow re-enabled")
    runs = gate.snapshot()
    if any(r["status"] != "completed" for r in runs):
        raise a.Blocked("Legacy workflow has active runs")
    from datetime import datetime, timezone
    settled_at = gate.settled(runs)
    if (datetime.now(timezone.utc) - settled_at).total_seconds() < 300:
        raise a.Blocked("Legacy cooldown incomplete")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        identity = root / "ssh-key"
        identity.write_text(ssh_key.replace("\r", "").strip() + "\n")
        known = root / "known_hosts"
        known.write_text(host + " " + key + "\n")
        args = ["ssh", "-i", str(identity), "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
                "-o", "StrictHostKeyChecking=yes", "-o", "UserKnownHostsFile=" + str(known),
                "-o", "GlobalKnownHostsFile=/dev/null", "-o", "ConnectTimeout=20",
                "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=2",
                "ubuntu@" + host, "sudo -n /bin/bash -s"]
        # Pass only audited script; never print SSH stderr or private receipts.
        result = subprocess.run(args, input=remote_script().encode(), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=1500)
        lines = result.stdout.decode(errors="replace").splitlines()
        permitted = re.compile(r"^(?:SERVER_[A-Z_]+(?: (?:retry|notified|blocked))?|STOPPED [A-Za-z0-9_]+ [0-9]*|Verified FREE_TIER subscription, no payment intent or upgrade\.|Free Tier footprint: [0-9]+ existing A1, [0-9]+ GB boot/block; proposed [0-9]+ GB\.|Submitting LaunchInstance UK-LONDON-1-AD-[13] VM\.Standard\.A1\.Flex 2 OCPUs 12 GB|AD-[13] launch result: (?:no_capacity|rate_limited|accepted)|SAFE_RETRY (?:no_capacity|rate_limited)|VERIFIED RUNNING channeldesk-a1: VM\.Standard\.A1\.Flex, 2 OCPUs, 12 GB, UK-LONDON-1-AD-[13]|SUCCESS_EMAIL_(?:ACCEPTED|PREVIOUSLY_ACCEPTED)|BLOCKED: reconciliation required; no further launch)$")
        for line in lines:
            if permitted.fullmatch(line):
                print(line, flush=True)
        if result.returncode or "SERVER_TIMER_ARMED_ACTIVE" not in lines:
            raise a.Uncertain("Activation or observation incomplete; reconcile read-only")
        if not any(x in lines for x in ("SERVER_LIVE_STATE retry", "SERVER_LIVE_STATE notified")):
            raise a.Uncertain("First live outcome not verified")

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("ACTIVATION_STOPPED", type(exc).__name__, flush=True)
        sys.exit(1)
