"""Read-only A1 capacity monitor. Run under a bounded systemd oneshot.
No launch, resize, reservation or network operations."""
import json, os, time, urllib.request, pathlib
import oci

STATE=pathlib.Path(os.environ.get("MONITOR_STATE","/var/lib/oracle-capacity-monitor/state.json"))
CONFIGS=((1,6),(1,4),(1,3),(1,5),(1,7),(1,8),(1,10),(1,12),(2,12))
def save(state):
    tmp=STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    tmp.replace(STATE)
def main():
    state=json.loads(STATE.read_text()) if STATE.exists() else {}
    if time.time()<state.get("retry_after",0): return
    try:
        signer=oci.auth.signers.InstancePrincipalsSecurityTokenSigner()
        cfg={"region":"uk-london-1"}
        t=signer.tenancy_id
        opts=dict(signer=signer,timeout=(5,10),retry_strategy=oci.retry.NoneRetryStrategy())
        identity=oci.identity.IdentityClient(cfg,**opts)
        core=oci.core.ComputeClient(cfg,**opts)
        block=oci.core.BlockstorageClient(cfg,**opts)
        limits=oci.limits.LimitsClient(cfg,**opts)
        pages=oci.pagination.list_call_get_all_results
        if not any(x.is_home_region and x.region_name=="uk-london-1" for x in identity.list_region_subscriptions(t).data):
            raise RuntimeError("Home region not verified")
        domains=[x.name for x in identity.list_availability_domains(t).data]
        compartments=[t]+[x.id for x in pages(identity.list_compartments,t,compartment_id_in_subtree=True,access_level="ANY").data if x.lifecycle_state=="ACTIVE"]
        cpu=ram=storage=0
        for c in compartments:
            for i in pages(core.list_instances,c).data:
                if i.lifecycle_state!="TERMINATED" and i.shape=="VM.Standard.A1.Flex":
                    cpu+=i.shape_config.ocpus
                    ram+=i.shape_config.memory_in_gbs
            volumes=pages(block.list_volumes,compartment_id=c).data
            for d in domains:
                volumes+=pages(block.list_boot_volumes,compartment_id=c,availability_domain=d).data
            storage+=sum(v.size_in_gbs for v in volumes if v.lifecycle_state!="TERMINATED")
        found=[]
        m=oci.core.models
        for d in domains:
            q=[limits.get_resource_availability("compute",n,t,availability_domain=d).data.available for n in ("standard-a1-core-count","standard-a1-memory-count")]
            for c,r in CONFIGS:
                if c>min(2-cpu,q[0]) or r>min(12-ram,q[1]) or storage+50>200: continue
                report=core.create_compute_capacity_report(m.CreateComputeCapacityReportDetails(compartment_id=t,availability_domain=d,shape_availabilities=[m.CreateCapacityReportShapeAvailabilityDetails(instance_shape="VM.Standard.A1.Flex",instance_shape_config=m.CapacityReportInstanceShapeConfig(ocpus=c,memory_in_gbs=r))])).data
                if any(a.availability_status=="AVAILABLE" and (a.available_count or 0)>0 for a in report.shape_availabilities):
                    found.append({"domain":d,"ocpus":c,"ram_gb":r})
        # Billing status cannot be inferred from quota; alerts are conditional.
        previous=state.get("notified",[])
        fresh=[x for x in found if x not in previous]
        if fresh:
            day=time.strftime("%Y-%m-%d",time.gmtime())
            if state.get("email_day")==day: return
            payload={"from":os.environ["ALERT_FROM"],"to":[os.environ["ALERT_TO"]],"subject":"Oracle A1 capacity detected — eligibility pending","text":json.dumps({"new_capacity":fresh,"shape":"VM.Standard.A1.Flex","visible_usage":{"ocpus":cpu,"ram_gb":ram,"storage_gb":storage},"account_billing_status":"unverified; do not provision","capacity_not_guaranteed":True},indent=2)}
            req=urllib.request.Request("https://api.resend.com/emails",data=json.dumps(payload).encode(),headers={"Authorization":"Bearer "+os.environ["RESEND_API_KEY"],"Content-Type":"application/json"},method="POST")
            with urllib.request.urlopen(req,timeout=10) as response: response.read()
            state["email_day"]=day
            state["notified"]=previous+fresh
        state.update({"retry_after":0,"failures":0,"last_success":time.time(),"last_capacity":found})
        save(state)
    except Exception as e:
        failures=state.get("failures",0)+1
        state.update({"failures":failures,"retry_after":time.time()+min(3600,300*2**min(failures-1,4))})
        save(state)
        print("Monitor blocked:",type(e).__name__,getattr(e,"status",None),getattr(e,"code",None),flush=True)
        raise SystemExit(1)
if __name__=="__main__": main()
