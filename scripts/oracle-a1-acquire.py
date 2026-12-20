"""Acquire one explicitly approved free A1. An uncertain submission requires reconciliation."""
import configparser
import hashlib
import importlib
import os
from pathlib import Path
import re
import sys
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import oci

audit = importlib.import_module("oracle-cost-audit")
REGION, TENANCY, pages = audit.REGION, audit.TENANCY, audit.all_items
SHAPE = "VM.Standard.A1.Flex"
CPU, RAM, BOOT = 2, 12, 50
NAME = "channeldesk-a1"
TAG = "channeldesk-london-2-12-dec2026"
DOMAINS = ("AD-1", "AD-3")
M = oci.core.models
NO_RETRY = oci.retry.NoneRetryStrategy()


class Blocked(Exception):
    pass


class Uncertain(Exception):
    pass


def config():
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string(os.environ.pop("VORLEN_OCI_CONFIG"))
    cfg = {k: parser["DEFAULT"][k] for k in ("user", "tenancy", "fingerprint", "region")}
    if (cfg["tenancy"], cfg["region"]) != (TENANCY, REGION):
        raise Blocked("Unexpected tenancy or region")
    cfg["key_content"] = os.environ.pop("VORLEN_OCI_API_PRIVATE_KEY")
    return cfg


def client(cls, cfg):
    return cls(cfg, timeout=(8, 25), retry_strategy=NO_RETRY)


def free_plan(cfg):
    service = client(oci.osp_gateway.SubscriptionServiceClient, cfg)
    result = pages(service.list_subscriptions, REGION, TENANCY)
    rows = result if isinstance(result, list) else result.items
    if not rows or not all(s.plan_type == "FREE_TIER" and s.is_intent_to_pay is False
                           and s.time_plan_upgrade is None and s.upgrade_state in (None, "PROMO")
                           for s in rows):
        raise Blocked("Current subscription does not confirm an unupgraded Free Tier account")
    print("Verified FREE_TIER subscription, no payment intent or upgrade.", flush=True)


def inventory(cfg, identity):
    regions = pages(identity.list_region_subscriptions, TENANCY)
    if [r.region_name for r in regions if r.is_home_region] != [REGION]:
        raise Blocked("London is not the verified home region")
    compartments = [TENANCY] + [c.id for c in pages(identity.list_compartments, TENANCY,
        compartment_id_in_subtree=True, access_level="ANY") if c.lifecycle_state == "ACTIVE"]
    instances, storage, london_ads = [], 0, []
    for region in regions:
        regional = dict(cfg, region=region.region_name)
        core = client(oci.core.ComputeClient, regional)
        block = client(oci.core.BlockstorageClient, regional)
        ads = [d.name for d in pages(client(oci.identity.IdentityClient, regional).list_availability_domains, TENANCY)]
        if region.region_name == REGION:
            london_ads = ads
        for compartment in compartments:
            instances.extend((region.region_name, v) for v in pages(core.list_instances, compartment))
            volumes = list(pages(block.list_volumes, compartment_id=compartment))
            for domain in ads:
                volumes.extend(pages(block.list_boot_volumes, availability_domain=domain, compartment_id=compartment))
            storage += sum(v.size_in_gbs for v in volumes if v.lifecycle_state != "TERMINATED")
    return instances, storage, london_ads


def match_request(instance):
    return (instance.freeform_tags or {}).get("AcquisitionRequest") == TAG


def check_shape(instance):
    s = instance.shape_config
    if instance.shape != SHAPE or not s or (s.ocpus, s.memory_in_gbs) != (CPU, RAM):
        raise Blocked("Existing request has an unexpected shape")


def provisioning_inputs(cfg, core, instances):
    source = [i for region, i in instances if region == REGION and i.display_name == "vorlen"
              and i.lifecycle_state == "RUNNING"]
    if len(source) != 1:
        raise Blocked("Could not identify the existing Vorlen management VM")
    source = core.get_instance(source[0].id).data
    key = (source.metadata or {}).get("ssh_authorized_keys", "").strip()
    if not key or "PRIVATE KEY" in key:
        raise Blocked("Vorlen SSH public key could not be verified")
    attachments = pages(core.list_vnic_attachments, source.compartment_id, instance_id=source.id)
    net = client(oci.core.VirtualNetworkClient, cfg)
    vnics = [net.get_vnic(a.vnic_id).data for a in attachments if a.lifecycle_state == "ATTACHED"]
    primary = [v for v in vnics if v.is_primary]
    if len(primary) != 1:
        raise Blocked("Could not identify the management subnet")
    subnet = net.get_subnet(primary[0].subnet_id).data
    images = pages(core.list_images, source.compartment_id, operating_system="Canonical Ubuntu",
                   shape=SHAPE, sort_by="TIMECREATED", sort_order="DESC")
    platform = [i for i in images if i.compartment_id is None and i.lifecycle_state == "AVAILABLE"
                and re.fullmatch(r"Canonical-Ubuntu-24\.04(?:-Minimal)?-aarch64-[0-9.\-]+", i.display_name, re.I)]
    if not platform:
        raise Blocked("No compatible Canonical Ubuntu 24.04 ARM platform image")
    return source.compartment_id, subnet, key, platform[0].id


def retry_delay(exc):
    raw = str((exc.headers or {}).get("retry-after", "")).strip()
    if raw.isdecimal():
        return max(900, int(raw))
    if raw:
        try:
            return max(900, int((parsedate_to_datetime(raw) - datetime.now(timezone.utc)).total_seconds()) + 1)
        except (TypeError, ValueError):
            pass
    return 900


def submit(core, details, domain, run_id):
    # Reuse the token for the same attempt in this AD. Only definitive placement failures allow another AD.
    token = hashlib.sha256(f"{TAG}/{run_id}/{domain}".encode()).hexdigest()
    print(f"Submitting LaunchInstance {domain.split(':')[-1]} {SHAPE} {CPU} OCPUs {RAM} GB", flush=True)
    try:
        instance = core.launch_instance(details, opc_retry_token=token, retry_strategy=NO_RETRY).data
        if not instance or not instance.id:
            raise Uncertain("Launch returned without an instance identifier")
        return "accepted", instance.id
    except oci.exceptions.ServiceError as exc:
        if exc.status == 429:
            return "rate_limited", retry_delay(exc)
        if exc.code == "OutOfHostCapacity" or (exc.status in (409, 500, 503)
                and "out of host capacity" in (exc.message or "").lower()):
            return "no_capacity", None
        if 400 <= exc.status < 500 and exc.status not in (408, 409):
            raise Blocked(f"Launch rejected by Oracle: {exc.status} {exc.code}") from None
        raise Uncertain(f"Ambiguous Oracle launch response: {exc.status} {exc.code}") from None
    except Uncertain:
        raise
    except Exception as exc:
        raise Uncertain(f"Ambiguous launch outcome: {type(exc).__name__}") from None


def acquire(cfg):
    identity = client(oci.identity.IdentityClient, cfg)
    core = client(oci.core.ComputeClient, cfg)
    free_plan(cfg)
    instances, storage, ads = inventory(cfg, identity)
    targets = [(r, i) for r, i in instances if match_request(i) or i.display_name == NAME]
    if targets:
        if len(targets) != 1 or targets[0][0] != REGION or not match_request(targets[0][1]):
            raise Blocked("Found a conflicting or duplicate target")
        instance = targets[0][1]
        check_shape(instance)
        if instance.lifecycle_state not in ("RUNNING", "PROVISIONING", "STARTING"):
            raise Blocked("Previous acquisition already exists in state " + instance.lifecycle_state)
        return "accepted", instance.id
    active_a1 = [i for _, i in instances if i.shape == SHAPE and i.lifecycle_state != "TERMINATED"]
    print(f"Free Tier footprint: {len(active_a1)} existing A1, {storage} GB boot/block; proposed {storage + BOOT} GB.", flush=True)
    if active_a1 or storage + BOOT > 200:
        raise Blocked("Insufficient remaining Always Free compute or storage")
    compartment, subnet, key, image = provisioning_inputs(cfg, core, instances)
    limits = client(oci.limits.LimitsClient, cfg)
    attempted = 0
    for suffix in DOMAINS:
        domain = next((d for d in ads if d.endswith("-" + suffix)), None)
        if not domain or subnet.availability_domain not in (None, domain):
            continue
        for name, needed in (("standard-a1-core-count", CPU), ("standard-a1-memory-count", RAM)):
            quota = limits.get_resource_availability("compute", name, compartment, availability_domain=domain).data
            if quota.available is None or quota.available < needed:
                break
        else:
            details = M.LaunchInstanceDetails(availability_domain=domain, compartment_id=compartment,
                display_name=NAME, shape=SHAPE, shape_config=M.LaunchInstanceShapeConfigDetails(ocpus=CPU, memory_in_gbs=RAM),
                source_details=M.InstanceSourceViaImageDetails(source_type="image", image_id=image,
                    boot_volume_size_in_gbs=BOOT, boot_volume_vpus_per_gb=10),
                create_vnic_details=M.CreateVnicDetails(subnet_id=subnet.id, assign_public_ip=False),
                metadata={"ssh_authorized_keys": key}, freeform_tags={"AcquisitionRequest": TAG})
            attempted += 1
            state, value = submit(core, details, domain, os.environ["GITHUB_RUN_ID"])
            print(f"{suffix} launch result: {state}", flush=True)
            if state != "no_capacity":
                return state, value
    if not attempted:
        raise Blocked("No authorised London domain has the required quota and subnet placement")
    return "no_capacity", None


def main():
    cfg = config()
    receipt = Path(os.environ["RUNNER_TEMP"]) / "a1-launch-receipt"
    if len(sys.argv) == 2 and sys.argv[1] == "verify":
        core = client(oci.core.ComputeClient, cfg)
        result = oci.wait_until(core, core.get_instance(receipt.read_text()), "lifecycle_state", "RUNNING",
                                max_interval_seconds=15, max_wait_seconds=600).data
        check_shape(result)
        if not match_request(result):
            raise Blocked("Acquired instance tag mismatch")
        print(f"VERIFIED RUNNING {NAME}: {SHAPE}, {CPU} OCPUs, {RAM} GB, {result.availability_domain.split(':')[-1]}")
        return
    try:
        state, value = acquire(cfg)
    except oci.exceptions.ServiceError as exc:
        if exc.status != 429:
            raise
        state, value = "rate_limited", retry_delay(exc)
    if state == "accepted":
        receipt.write_text(value)
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        print(f"state={state}", file=out)
        if state == "rate_limited":
            print(f"delay={value}", file=out)


if __name__ == "__main__":
    try:
        main()
    except (Blocked, Uncertain) as exc:
        sys.exit(str(exc))
    except Exception as exc:
        sys.exit(f"Oracle operation stopped: {type(exc).__name__} {getattr(exc, 'status', '')} {getattr(exc, 'code', '')}")
