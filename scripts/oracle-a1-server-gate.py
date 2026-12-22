"""Disable old GitHub launcher and prove its last launch was settled. No dispatch."""
import json
import os
import subprocess
import time
from datetime import datetime, timezone

WORKFLOW = "oracle-a1-acquire.yml"
ROOT = "repos/alexnuvora/vorlen-connect/actions"

def api(path, method="GET"):
    result = subprocess.run(["gh", "api", "--method", method, ROOT + "/" + path],
                            check=True, capture_output=True, text=True, timeout=45)
    return json.loads(result.stdout) if result.stdout.strip() else None

def disabled():
    return api("workflows/" + WORKFLOW)["state"] == "disabled_manually"

def snapshot():
    r = api("workflows/" + WORKFLOW + "/runs?branch=main&per_page=100")
    runs = r["workflow_runs"]
    if r["total_count"] != len(runs):
        raise RuntimeError("Incomplete legacy workflow history")
    return runs

def settled(runs):
    for run in sorted(runs, key=lambda x: x["run_number"], reverse=True):
        if run["status"] != "completed":
            raise RuntimeError("Legacy workflow still active")
        r = api("runs/" + str(run["id"]) + "/jobs?filter=all&per_page=100")
        jobs = r["jobs"]
        if r["total_count"] != len(jobs):
            raise RuntimeError("Incomplete legacy job history")
        if not jobs:
            raise RuntimeError("Missing legacy job records")
        acquire = [j for j in jobs if j["name"] == "acquire"]
        for job in acquire:
            if job["status"] != "completed":
                raise RuntimeError("Legacy acquisition job still active")
            steps = job.get("steps") or []
            if not steps and job["conclusion"] != "skipped":
                raise RuntimeError("Legacy job outcome unknown")
            submit = [s for s in steps if s["name"] == "Submit or reconcile exact-size request"]
            if not submit:
                if job["conclusion"] == "skipped":
                    continue
                raise RuntimeError("Missing legacy submission step")
            if len(submit) != 1:
                raise RuntimeError("Ambiguous legacy submission steps")
            s = submit[0]
            if s.get("conclusion") == "skipped":
                continue
            safe = [x for x in steps if x["name"] == "Safe to attempt again"]
            verify = [x for x in steps if x["name"] == "Verify the acquired instance"]
            stop = [x for x in steps if x["name"] == "Stop further launch runs"]
            if (run["run_attempt"] != 1 or len(acquire) != 1 or
                s.get("conclusion") != "success" or not s.get("started_at") or
                len(safe) != 1 or safe[0]["conclusion"] != "success" or
                len(verify) != 1 or verify[0]["conclusion"] != "skipped" or
                len(stop) != 1 or stop[0]["conclusion"] != "skipped"):
                raise RuntimeError("Previous live launch must be reconciled")
            t = datetime.fromisoformat(safe[0]["completed_at"].replace("Z", "+00:00"))
            if t.tzinfo is None:
                raise RuntimeError("Invalid previous completion timestamp")
            return t
    raise RuntimeError("No verified settled live submission found")

def main():
    if not disabled():
        api("workflows/" + WORKFLOW + "/disable", "PUT")
    if not disabled():
        raise RuntimeError("Legacy workflow not disabled")
    print("LEGACY_GITHUB_LAUNCHER_DISABLED", flush=True)
    deadline = time.monotonic() + 2100
    previous = None
    while time.monotonic() < deadline:
        if not disabled():
            raise RuntimeError("Legacy workflow re-enabled")
        runs = snapshot()
        if any(r["status"] != "completed" for r in runs):
            previous = None
            time.sleep(15)
            continue
        fingerprint = tuple(sorted((r["id"], r["run_attempt"], r["updated_at"]) for r in runs))
        if previous != fingerprint:
            previous = fingerprint
            time.sleep(15)
            continue
        t = settled(runs)
        elapsed = (datetime.now(timezone.utc) - t).total_seconds()
        if elapsed < 300:
            time.sleep(min(30, max(1, 300 - elapsed)))
            continue
        if not disabled() or tuple(sorted((r["id"], r["run_attempt"], r["updated_at"]) for r in snapshot())) != fingerprint:
            previous = None
            continue
        print("LEGACY_SUBMISSION_SETTLED_UTC", t.isoformat(), flush=True)
        print("LEGACY_HANDOVER_GATE_OK", flush=True)
        return
    raise RuntimeError("Legacy workflow did not settle within deadline")

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("HANDOVER_BLOCKED", type(exc).__name__, flush=True)
        if isinstance(exc, RuntimeError):
            print(str(exc), flush=True)
        raise SystemExit(1)
