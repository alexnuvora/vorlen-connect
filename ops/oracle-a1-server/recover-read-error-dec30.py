"""Recover only the known pre-launch read failure after a fresh read-only preflight.
No launch calls, paid upgrades, or unrelated service changes."""
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

stage = Path(sys.argv[1])
app = Path("/opt/oracle-a1-server")
root = Path("/var/lib/oracle-a1-server")
etc = Path("/etc/oracle-a1-server")
state_file = root / "state.json"
halt = root / "halt"
timer = "oracle-a1-server.timer"
service = "oracle-a1-server.service"
server = app / "oracle-a1-server.py"

def run(*args, **kw):
    return subprocess.run(args, check=True, timeout=60, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, **kw)
def atomic_bytes(path, data, mode, uid, gid):
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        os.fchmod(fd, mode)
        os.fchown(fd, uid, gid)
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
        dfd = os.open(path.parent, os.O_DIRECTORY)
        try: os.fsync(dfd)
        finally: os.close(dfd)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)
def snapshot(path):
    st = path.stat()
    return path.read_bytes(), st.st_mode & 0o777, st.st_uid, st.st_gid
def main():
    if os.getuid() != 0: raise RuntimeError("Root required")
    if not (etc / "armed").is_file() or not halt.is_file():
        raise RuntimeError("Expected halted armed monitor")
    # Byte-match both reviewed files: submit wraps any transport exception
    # as Uncertain, so a raw SDK RequestException is pre-launch only.
    for name in ("oracle-a1-server.py","oracle-a1-acquire.py","oracle-cost-audit.py"):
        if (app/name).read_bytes() != (stage/("original-" + name)).read_bytes():
            raise RuntimeError("Installed source differs")
    for name in (service,timer):
        if Path("/etc/systemd/system",name).read_bytes() != (stage/name).read_bytes():
            raise RuntimeError("Installed unit differs")
    print("INSTALLED_SOURCE_MATCH=1",flush=True)
    if run("systemctl","show",service,"-p","ActiveState","--value").stdout.strip() not in ("failed","inactive"):
        raise RuntimeError("Service not idle")
    run("systemctl","is-enabled",timer)
    run("systemctl","is-active",timer)
    with open(root/"lock","a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        old=json.loads(state_file.read_text())
        if old.get("phase")!="blocked" or old.get("previous_phase")!="submitting" or old.get("error_type")!="RequestException" or old.get("receipt") or not re.fullmatch(r"[a-f0-9]{32}",old.get("attempt","")):
            raise RuntimeError("State differs from reconciled failure")
        if time.time()-datetime.fromisoformat(old["at"]).timestamp() < 300:
            raise RuntimeError("State too recent")
        print("HALTED_PRELAUNCH_STATE_MATCH=1",flush=True)
        # Recheck real subscription, inventory, storage, input shape/AD quotas,
        # and previous success notification. Existing reviewed preflight only.
        result=subprocess.run([str(app/"venv/bin/python"),str(server),"preflight"],
            env={**os.environ,"CREDENTIALS_DIRECTORY":str(etc)}, capture_output=True,text=True,timeout=240)
        if result.returncode or "SERVER_READ_ONLY_PREFLIGHT_OK" not in result.stdout.splitlines():
            print("FRESH_PREFLIGHT_OK=0",flush=True)
            raise RuntimeError("Fresh preflight not verified")
        print("FRESH_PREFLIGHT_OK=1",flush=True)
        old_server,old_state,old_halt=snapshot(server),snapshot(state_file),snapshot(halt)
        backup_root=Path("/var/backups/oracle-a1-server")
        backup_root.mkdir(mode=0o700,parents=True,exist_ok=True)
        backup=Path(tempfile.mkdtemp(prefix="recovery-",dir=backup_root))
        for name, item in (("server.py",old_server),("state.json",old_state),("halt",old_halt)):
            f=backup/name
            f.write_bytes(item[0]); f.chmod(0o600)
        print("ORIGINAL_BACKUP_SAVED=1",flush=True)
        try:
            run("systemctl","stop",timer)
            atomic_bytes(server,(stage/"patched-server.py").read_bytes(),*old_server[1:])
            ready={"phase":"ready","at":datetime.now(timezone.utc).isoformat(),
                   "reconciled_prelaunch_error":"RequestException"}
            atomic_bytes(state_file,json.dumps(ready).encode(),*old_state[1:])
            halt.unlink()
            # A restart starts a new normal five-minute interval, not a manual launch.
            subprocess.run(["systemctl","reset-failed",service],check=False,
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30)
            run("systemctl","start",timer)
            run("systemctl","is-enabled",timer)
            run("systemctl","is-active",timer)
            if halt.exists() or json.loads(state_file.read_text()).get("phase")!="ready":
                raise RuntimeError("Unexpected state after resume")
            if server.read_bytes() != (stage/"patched-server.py").read_bytes():
                raise RuntimeError("Patched source not verified")
            print("WATCHER_RESUMED=1",flush=True)
            print("TIMER_ENABLED_ACTIVE=1",flush=True)
            print("NO_MANUAL_LAUNCH=1",flush=True)
        except Exception:
            # Stop first and restore every original byte with original ownership.
            subprocess.run(["systemctl","stop",timer],check=False,timeout=30)
            atomic_bytes(halt,*old_halt)
            atomic_bytes(state_file,*old_state)
            atomic_bytes(server,*old_server)
            subprocess.run(["systemctl","start",timer],check=False,timeout=30)
            print("RECOVERY_ROLLED_BACK=1",flush=True)
            raise
if __name__=="__main__":
    try: main()
    except Exception as exc:
        print("RECOVERY_STOPPED="+type(exc).__name__,flush=True)
        sys.exit(1)
