"""Stage over authenticated SSH. OCI Run Command establishes the host key.
No launch calls, no activation, no logging secrets or account identifiers."""
import importlib
import io
import ipaddress
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import time
import oci

a = importlib.import_module("oracle-a1-acquire")
BASE = Path(__file__).resolve().parents[1]

def trusted_host(cfg):
    core = a.client(oci.core.ComputeClient, cfg)
    instance = core.get_instance(a.audit.INSTANCE).data
    if (instance.display_name != "vorlen" or instance.lifecycle_state != "RUNNING"
        or instance.shape != "VM.Standard.E2.1.Micro"):
        raise a.Blocked("Unexpected management host")
    attachments = a.pages(core.list_vnic_attachments, instance.compartment_id, instance_id=instance.id)
    net = a.client(oci.core.VirtualNetworkClient, cfg)
    vnics = [net.get_vnic(x.vnic_id).data for x in attachments if x.lifecycle_state == "ATTACHED"]
    primary = [x for x in vnics if x.is_primary]
    if len(primary) != 1 or not primary[0].public_ip:
        raise a.Blocked("No unique existing SSH endpoint")
    host = str(ipaddress.IPv4Address(primary[0].public_ip))
    m = oci.compute_instance_agent.models
    agent = a.client(oci.compute_instance_agent.ComputeInstanceAgentClient, cfg)
    cmd = agent.create_instance_agent_command(m.CreateInstanceAgentCommandDetails(
        compartment_id=instance.compartment_id, display_name="Read public SSH host key for A1 stage",
        execution_time_out_in_seconds=60, target=m.InstanceAgentCommandTarget(instance_id=instance.id),
        content=m.InstanceAgentCommandContent(
            source=m.InstanceAgentCommandSourceViaTextDetails(source_type="TEXT", text="cat /etc/ssh/ssh_host_ed25519_key.pub"),
            output=m.InstanceAgentCommandOutputViaTextDetails(output_type="TEXT")))).data
    end = time.monotonic() + 420
    while time.monotonic() < end:
        try:
            result = agent.get_instance_agent_command_execution(cmd.id, instance.id, retry_strategy=a.NO_RETRY).data
        except oci.exceptions.ServiceError as exc:
            if exc.status not in (404, 429, 500, 502, 503, 504):
                raise
            time.sleep(15)
            continue
        if result.lifecycle_state in ("SUCCEEDED", "FAILED", "TIMED_OUT", "CANCELED"):
            if result.lifecycle_state != "SUCCEEDED" or getattr(result.content, "exit_code", None) != 0:
                raise a.Blocked("Host key attestation failed")
            lines = (getattr(result.content, "text", "") or "").splitlines()
            keys = [re.match(r"^(ssh-ed25519 [A-Za-z0-9+/=]+)(?:\s.*)?$", x.strip()) for x in lines]
            keys = [x.group(1) for x in keys if x]
            if len(keys) != 1:
                raise a.Blocked("SSH host key is not uniquely attested")
            return host, keys[0]
        if result.delivery_state == "EXPIRED":
            raise a.Blocked("Host key attestation expired")
        time.sleep(10)
    raise a.Blocked("Host key attestation timed out")

def main():
    os.umask(0o077)
    credentials = {"oci-config": os.environ["VORLEN_OCI_CONFIG"],
                   "oci-key": os.environ["VORLEN_OCI_API_PRIVATE_KEY"],
                   "resend-key": os.environ.pop("ORACLE_MONITOR_RESEND_KEY")}
    ssh_key = os.environ.pop("VORLEN_WORKER_SSH_PRIVATE_KEY")
    if not all(x.strip() for x in [*credentials.values(), ssh_key]):
        raise a.Blocked("Missing deployment credential")
    cfg = a.config()
    a.free_plan(cfg)
    host, key = trusted_host(cfg)
    print("SSH_HOST_ATTESTED", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        identity = root / "ssh-key"
        identity.write_text(ssh_key.replace("\r", "").strip() + "\n")
        known = root / "known_hosts"
        known.write_text(host + " " + key + "\n")
        archive = root / "stage.tar"
        with tarfile.open(archive, "w") as tar:
            for f in ("oracle-a1-server.py", "oracle-a1-acquire.py", "oracle-cost-audit.py"):
                tar.add(BASE / "scripts" / f, arcname=f, recursive=False)
            for f in ("install-standby.sh", "oracle-a1-server.service", "oracle-a1-server.timer"):
                tar.add(BASE / "ops/oracle-a1-server" / f, arcname=f, recursive=False)
            for name, value in credentials.items():
                b = value.encode()
                entry = tarfile.TarInfo(name)
                entry.mode = 0o600
                entry.size = len(b)
                tar.addfile(entry, io.BytesIO(b))
        remote = ('set -eu; umask 077; D=$(mktemp -d /tmp/oracle-a1-stage.XXXXXXXX); '
                  'trap \'rm -rf -- "$D"\' EXIT; tar -xf - -C "$D"; '
                  'sudo -n /bin/bash "$D/install-standby.sh" "$D"')
        args = ["ssh", "-i", str(identity), "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
                "-o", "StrictHostKeyChecking=yes", "-o", "UserKnownHostsFile=" + str(known),
                "-o", "GlobalKnownHostsFile=/dev/null", "-o", "ConnectTimeout=20",
                "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=2",
                "ubuntu@" + host, remote]
        with archive.open("rb") as source:
            result = subprocess.run(args, stdin=source, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, timeout=720)
        lines = result.stdout.decode(errors="replace").splitlines()
        for line in lines:
            if line in {"SERVER_READ_ONLY_PREFLIGHT_OK", "SERVER_STAGED_STANDBY",
                        "STAGING_BLOCKED_EXISTING_STATE"} or re.fullmatch(r"STOPPED [A-Za-z0-9_]+ [0-9]*", line):
                print(line, flush=True)
        if result.returncode != 0 or "SERVER_STAGED_STANDBY" not in lines:
            raise a.Blocked("Remote staging not verified")

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("STAGE_STOPPED", type(exc).__name__, getattr(exc, "status", ""), flush=True)
        sys.exit(1)
