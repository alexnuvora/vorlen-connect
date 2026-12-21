"""Standalone, fail-closed execution of the reviewed exact-size acquisition."""
import fcntl
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from email.utils import parseaddr
from urllib import request, parse
import oci

a = importlib.import_module("oracle-a1-acquire")
ROOT = Path("/var/lib/oracle-a1-server")
ARMED = Path(os.environ.get("CREDENTIALS_DIRECTORY", "/etc/oracle-a1-server")) / "armed"
KEY = "oracle-channeldesk-a1-london-20261220"
FROM = "hello@vorlen.co.uk"
TO = "alex.nuvora@gmail.com"
SUBJECT = "Oracle Always Free A1 acquired: channeldesk-a1"
WORKFLOW = "https://github.com/alexnuvora/vorlen-connect/actions/workflows/oracle-a1-server-stage.yml"

def stamp():
    return datetime.now(timezone.utc).isoformat()

def atomic(path, obj):
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as out:
            json.dump(obj, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, path)
        dfd = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)

def credential(name):
    value = (Path(os.environ["CREDENTIALS_DIRECTORY"]) / name).read_text().strip()
    if not value:
        raise a.Blocked("Missing required credential")
    return value

def config():
    os.environ["VORLEN_OCI_CONFIG"] = credential("oci-config")
    os.environ["VORLEN_OCI_API_PRIVATE_KEY"] = credential("oci-key")
    return a.config()

def resend(path, payload=None):
    headers = {"Authorization": "Bearer " + credential("resend-key"), "User-Agent": "vorlen-a1/1"}
    data = None
    if payload is not None:
        headers.update({"Content-Type": "application/json", "Idempotency-Key": KEY})
        data = json.dumps(payload).encode()
    req = request.Request("https://api.resend.com" + path, headers=headers, data=data)
    with request.urlopen(req, timeout=20) as r:
        result = json.load(r)
    if not isinstance(result, dict):
        raise a.Blocked("Unexpected notification API response")
    return result

def previous_email():
    # Fail closed if pagination or the history permission is unavailable.
    cursor = None
    seen = set()
    for _ in range(200):
        q = {"limit": 100}
        if cursor:
            q["after"] = cursor
        result = resend("/emails?" + parse.urlencode(q))
        rows = result["data"]
        if not isinstance(rows, list) or type(result["has_more"]) is not bool:
            raise a.Blocked("Invalid email history")
        for row in rows:
            created = datetime.fromisoformat(row["created_at"].replace("Z", "+00:00"))
            if created.tzinfo is None:
                raise a.Blocked("Email history has no timezone")
            if created < datetime(2026, 12, 20, tzinfo=timezone.utc):
                continue
            subject = row["subject"].lower()
            recipients = row["to"]
            if not isinstance(recipients, list):
                raise a.Blocked("Invalid email recipients")
            if (parseaddr(row["from"])[1].lower() == FROM and
                TO in [x.lower() for x in recipients] and
                ("channeldesk-a1" in subject or ("oracle" in subject and
                  ("a1" in subject or "ampere" in subject or "acqui" in subject)))):
                if row["subject"] == SUBJECT and row.get("id"):
                    return row["id"]
                raise a.Blocked("Possible prior success email; reconcile before sending")
        if not result["has_more"]:
            return None
        cursor = rows[-1]["id"] if rows else None
        if not cursor or cursor in seen:
            raise a.Blocked("Incomplete email history")
        seen.add(cursor)
    raise a.Blocked("Email history exceeds reconciliation limit")

def verify(cfg, receipt):
    a.free_plan(cfg)
    core = a.client(oci.core.ComputeClient, cfg)
    instance = oci.wait_until(core, core.get_instance(receipt), "lifecycle_state", "RUNNING",
                              max_interval_seconds=15, max_wait_seconds=600).data
    a.check_shape(instance)
    domain = instance.availability_domain.split(":")[-1]
    if (not a.match_request(instance) or instance.display_name != a.NAME or
        domain not in ("UK-LONDON-1-AD-1", "UK-LONDON-1-AD-3") or instance.lifecycle_state != "RUNNING"):
        raise a.Blocked("Acquired instance does not match the approved request")
    return domain

def send_success(domain, verified_at):
    result = resend("/emails", {"from": FROM, "to": [TO], "subject": SUBJECT,
        "text": f"VERIFIED RUNNING channeldesk-a1.\n{a.SHAPE}, 2 OCPUs, 12 GB RAM, 50 GB boot volume.\n"
                f"London availability domain: {domain}.\nFREE_TIER preflight confirmed.\n"
                f"Verification UTC: {verified_at}.\nDeployment workflow: {WORKFLOW}\n"
                "Further launch attempts have been disabled."})
    if not result.get("id"):
        raise a.Uncertain("Notification acceptance not confirmed")
    return result["id"]

def preflight():
    cfg = config()
    a.free_plan(cfg)
    identity = a.client(oci.identity.IdentityClient, cfg)
    core = a.client(oci.core.ComputeClient, cfg)
    instances, storage, ads = a.inventory(cfg, identity)
    if any(a.match_request(i) or i.display_name == a.NAME or
           (i.shape == a.SHAPE and i.lifecycle_state != "TERMINATED") for _, i in instances):
        raise a.Blocked("Existing A1 or acquisition target requires reconciliation")
    if storage + a.BOOT > 200:
        raise a.Blocked("Insufficient Always Free storage")
    if not any(d.endswith("-" + suffix) for d in ads for suffix in a.DOMAINS):
        raise a.Blocked("Approved domains unavailable")
    compartment, subnet, _, _ = a.provisioning_inputs(cfg, core, instances)
    limits = a.client(oci.limits.LimitsClient, cfg)
    eligible = []
    for suffix in a.DOMAINS:
        domain = next((d for d in ads if d.endswith("-" + suffix)), None)
        if not domain or subnet.availability_domain not in (None, domain):
            continue
        quotas = [limits.get_resource_availability("compute", n, compartment, availability_domain=domain).data.available
                  for n in ("standard-a1-core-count", "standard-a1-memory-count")]
        if all(q is not None and q >= need for q, need in zip(quotas, (a.CPU, a.RAM))):
            eligible.append(suffix)
    if not eligible:
        raise a.Blocked("No approved domain has verified quota")
    if previous_email():
        raise a.Blocked("Previous success email requires reconciliation")
    print("SERVER_READ_ONLY_PREFLIGHT_OK", flush=True)

def run(root=ROOT, armed=ARMED):
    if not armed.is_file():
        print("STANDBY: handover not armed", flush=True)
        return
    state_path = root / "state.json"
    with open(root / "lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        # Missing/corrupt state is never an invitation to launch.
        state = json.loads(state_path.read_text())
        phase = state.get("phase")
        if phase in {"notified", "blocked", "submitting", "notifying"}:
            atomic(root / "halt", {"phase": phase, "at": stamp()})
            print("HALTED: " + phase + "; no launch", flush=True)
            return
        if phase not in {"ready", "retry", "accepted", "verified"}:
            raise a.Blocked("Unrecognized durable state")
        if phase == "retry" and time.time() < state["retry_at"]:
            return
        try:
            if phase in {"ready", "retry"}:
                cfg = config()
                run_id = uuid.uuid4().hex
                # Commit the uncertain state before any call capable of launching.
                atomic(state_path, {"phase": "submitting", "attempt": run_id, "at": stamp()})
                os.environ["GITHUB_RUN_ID"] = run_id
                try:
                    result, value = a.acquire(cfg)
                except oci.exceptions.ServiceError as exc:
                    if exc.status != 429:
                        raise
                    result, value = "rate_limited", a.retry_delay(exc)
                if result in {"no_capacity", "rate_limited"}:
                    delay = 300 if result == "no_capacity" else max(900, int(value))
                    atomic(state_path, {"phase": "retry", "retry_at": time.time() + delay,
                                        "at": stamp(), "result": result})
                    print("SAFE_RETRY " + result, flush=True)
                    return
                if result != "accepted" or not value:
                    raise a.Uncertain("Unknown launch result")
                state = {"phase": "accepted", "receipt": value, "at": stamp()}
                atomic(state_path, state)
                phase = "accepted"
            if phase == "accepted":
                domain = verify(config(), state["receipt"])
                state = {**state, "phase": "verified", "domain": domain, "verified_at": stamp()}
                atomic(state_path, state)
                phase = "verified"
                print(f"VERIFIED RUNNING {a.NAME}: {a.SHAPE}, 2 OCPUs, 12 GB, {domain}", flush=True)
            if phase == "verified":
                # Launch is permanently disabled by the durable verified state.
                prior = previous_email()
                if prior:
                    atomic(state_path, {**state, "phase": "notified", "email_id": prior})
                    atomic(root / "halt", {"phase": "notified", "at": stamp()})
                    print("SUCCESS_EMAIL_PREVIOUSLY_ACCEPTED", flush=True)
                    return
                atomic(state_path, {**state, "phase": "notifying"})
                email_id = send_success(state["domain"], state["verified_at"])
                atomic(state_path, {**state, "phase": "notified", "email_id": email_id})
                atomic(root / "halt", {"phase": "notified", "at": stamp()})
                print("SUCCESS_EMAIL_ACCEPTED", flush=True)
        except Exception as exc:
            # No automatic retry of any ambiguous launch or email.
            latest = json.loads(state_path.read_text())
            atomic(state_path, {**latest, "phase": "blocked", "previous_phase": latest.get("phase"),
                                "error_type": type(exc).__name__, "at": stamp()})
            atomic(root / "halt", {"phase": "blocked", "at": stamp()})
            print("BLOCKED: reconciliation required; no further launch", flush=True)
            raise

if __name__ == "__main__":
    os.umask(0o077)
    try:
        if sys.argv[1:] == ["preflight"]:
            preflight()
        elif not sys.argv[1:]:
            run()
        else:
            raise a.Blocked("Unsupported mode")
    except Exception as exc:
        # Never serialize provider response bodies, receipts or credentials.
        print("STOPPED", type(exc).__name__, getattr(exc, "status", ""), flush=True)
        sys.exit(1)
