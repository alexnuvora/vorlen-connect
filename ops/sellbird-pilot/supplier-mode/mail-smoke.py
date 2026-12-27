import json,pathlib,time,urllib.request,urllib.error,uuid
ROOT=pathlib.Path('/var/lib/vorlen-sellbird-pilot')
def request(port,path,token=None,body=None):
    h={} if token is None else {'Authorization':'Bearer '+token}
    if body is not None:h['Content-Type']='application/json'
    r=urllib.request.Request(f'http://127.0.0.1:{port}/api/vorlen-dot'+path,headers=h,data=None if body is None else json.dumps(body).encode())
    # All calls are read-only or known-invalid synthetic requests, never a real queue/approval.
    for attempt in range(3):
        try:
            with urllib.request.urlopen(r,timeout=22) as p:return p.status,json.loads(p.read())
        except urllib.error.HTTPError as e:return e.code,{}
        except (TimeoutError, OSError):
            if attempt==2: raise
            time.sleep(2)
for name,port in [('recruitment',15555),('digital',15556)]:
    for _ in range(100):
        try:
            if request(port,'/mail-health')[0]==401:break
        except OSError:pass
        time.sleep(.1)
    else:raise RuntimeError('unavailable')
    print(name.upper()+'_AUTH_ROUTE_READY=1',flush=True)
    token=(ROOT/name/'data/agent-token').read_text().strip()
    status,health=request(port,'/mail-health',token)
    print(name.upper()+'_HEALTH_HTTP='+str(status),flush=True)
    print(name.upper()+'_HEALTH_READY='+str(int(health.get('ready') is True)),flush=True)
    print(name.upper()+'_SUPPLIER_FLAG_MATCH='+str(int(health.get('supplier_applications')==(name=='recruitment'))),flush=True)
    assert status==200 and health['ready'] and health['approval_required'] and not health['autopilot'] and health['shared_daily_cap']==5 and not health['followups'] and health['supplier_applications']==(name=='recruitment')
    assert request(port,'/mail-queue',token,{'request_id':str(uuid.uuid4()),'recipient':'outside@example.invalid','subject':'Sellbird connection test','body':'This is an internal test of Vorlen’s Sellbird email connection. No client action is required.','basis':'internal_test','evidence_ref':'Synthetic invalid smoke test'})[0]==422
    print(name.upper()+'_INTERNAL_TEST_REFUSAL=1',flush=True)
    assert request(port,'/mail-queue',token,{'request_id':str(uuid.uuid4()),'recipient':'outside@example.invalid','subject':'Supplier Application','body':'Synthetic invalid supplier application test.','basis':'supplier_application','evidence_ref':'https://example.invalid/suppliers'})[0]==422
    print(name.upper()+'_SUPPLIER_REFUSAL=1',flush=True)
    code,_=request(port,'/mail-approve',token,{'item_id':'0'*12,'digest':'0'*64})
    print(name.upper()+'_INVALID_APPROVAL_HTTP='+str(code),flush=True)
    assert code==409
    status,h=request(port,'/health',token)
    print(name.upper()+'_AGENT_HEALTH_HTTP='+str(status),flush=True)
    print(name.upper()+'_AGENT_APPROVAL_MODE='+str(int(h.get('mode')=='approval_only')),flush=True)
    assert status==200 and h['ready'] and h['mode']=='approval_only' and not h['model_api_calls']
    print(name.upper()+'_NATIVE_APPROVAL_MAIL_READY=1')
print('UNVERIFIED_SUPPLIER_REFUSED=1')
print('NO_EMAIL_SENT_IN_SMOKE=1')
