"""Exercise two server profiles in a no-network, bounded test directory."""
import json, os, pathlib, shutil, socket, subprocess, sys, tempfile, time, urllib.error, urllib.request, uuid
import yaml
from sellbird.dashboard_auth import TokenStore

ROOT=pathlib.Path(sys.argv[1])
BIN=ROOT/'venv/bin/sellbird'
os.umask(0o077)

def setup_home(home,brand):
    home.mkdir(mode=0o700)
    data=home/'data'; data.mkdir(mode=0o700)
    cfg=yaml.safe_load((ROOT/'source/sellbird.yaml').read_text())
    cfg['persona'].update(name='Vorlen Team',company=brand,role='Business Development',email='pilot@vorlen.example',linkedin='',tone='UK English; factual, clear and consultative')
    cfg['product'].update(name=brand,description='UK business services. Research and drafts for human review only.',pricing='Discuss scope; no invented rates.',key_benefits=['Practical business support'],objection_responses={'not interested':'Respect opt-outs.'})
    cfg['icp'].update(geography=['United Kingdom'])
    cfg['channels']['email'].update(enabled=False,provider='smtp',max_daily_sends=0,require_approval=True,follow_ups=False,send_to_risky=False)
    cfg['channels']['linkedin']['enabled']=False
    cfg['texting']={'enabled':False}
    cfg['usage']['quiet_hours']['timezone']='Europe/London'
    cfg['compliance'].update(do_not_contact=['vorlen.co.uk','ntmassociatesltd.co.uk'])
    (home/'sellbird.yaml').write_text(yaml.safe_dump(cfg,sort_keys=False))
    TokenStore(data/'agent-token').get()
    TokenStore(data/'dashboard-token').get()

def request(port,path,token=None,body=None):
    headers={} if token is None else {'Authorization':'Bearer '+token}
    if body is not None: headers['Content-Type']='application/json'
    req=urllib.request.Request('http://127.0.0.1:'+str(port)+path,headers=headers,data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req,timeout=8) as response:
            return response.status,json.loads(response.read())
    except urllib.error.HTTPError as exc:
        print("HTTP", path, exc.code, exc.read().decode()[:300],flush=True);return exc.code,{}

def rss(pid):
    for line in open('/proc/'+str(pid)+'/status'):
        if line.startswith('VmRSS:'):return int(line.split()[1])
    raise RuntimeError('RSS unavailable')

def main():
    processes=[]
    with tempfile.TemporaryDirectory(dir=ROOT,prefix='test-') as directory:
        try:
            for label,brand,port in [('recruitment','Vorlen Recruitment',15555),('digital','Vorlen Digital',15556)]:
                home=pathlib.Path(directory)/label;setup_home(home,brand)
                with (home/'private.log').open('wb') as log:
                    env={'HOME':str(home),'SELLBIRD_HOME':str(home),'PATH':str(BIN.parent)+':/usr/bin:/bin','PYTHONUNBUFFERED':'1'}
                    p=subprocess.Popen([str(BIN),'dashboard','--host','127.0.0.1','--port',str(port)],cwd=home,env=env,stdout=log,stderr=log)
                processes.append(p)
                for _ in range(160):
                    if p.poll() is not None:raise RuntimeError('DASHBOARD_EXITED')
                    try:
                        if request(port,'/api/instance')[0]==200:break
                    except OSError:time.sleep(.1)
                else:raise RuntimeError('DASHBOARD_TIMEOUT')
                agent=(home/'data/agent-token').read_text().strip()
                admin=(home/'data/dashboard-token').read_text().strip()
                assert request(port,'/api/agent/access',admin,{'access':'on'})[0]==200
                assert request(port,'/api/vorlen-dot/health')[0]==401
                code,health=request(port,'/api/vorlen-dot/health',agent)
                assert code==200 and health['mode']=='draft_only' and not health['sending'] and not health['model_api_calls']
                assert request(port,'/api/settings',agent)[0]==403
                for path in ('/api/today','/api/stats','/api/outbox','/api/sending-mode','/api/companies'):
                    assert request(port,path,agent)[0]==200,path
                code,settings=request(port,'/api/settings',admin)
                assert code==200 and not settings.get('gmail_authorized') and not settings.get('smtp_password_set') and not settings.get('instantly_api_key_set')
                data={'name':'Synthetic Test Co','domain':'synthetic-test.example','industry':'Test','location':'Test','evidence_url':'https://synthetic-test.example/careers','finding':'Synthetic test fixture only; no real company.'}
                code,company=request(port,'/api/vorlen-dot/research',agent,data)
                assert code==200 and company['created']
                draft={'request_id':str(uuid.uuid4()),'company_id':company['company_id'],'evidence_url':data['evidence_url'],'finding':data['finding'],'subject':'Synthetic test draft','body':'This is an isolated review test, not a real message.','reason':'Validate the review-only queue.'}
                code,result=request(port,'/api/vorlen-dot/drafts',agent,draft)
                assert code==200 and result['created'] and result['draft']['status']=='review_only'
                code,result=request(port,'/api/vorlen-dot/drafts',agent,draft)
                assert code==200 and not result['created']
                code,result=request(port,'/api/vorlen-dot/drafts',agent)
                assert code==200 and len(result['drafts'])==1 and result['workspace']==brand
                print(label.upper()+'_RSS_MIB='+str(round(rss(p.pid)/1024)),flush=True)
            time.sleep(1)
            print('DUAL_RSS_MIB='+str(round(sum(rss(p.pid) for p in processes)/1024)),flush=True)
            print('DASHBOARD_BRIDGE_TESTS_PASSED=1',flush=True)
        finally:
            for p in processes:
                if p.poll() is None:p.terminate()
            for p in processes:
                try:p.wait(timeout=5)
                except subprocess.TimeoutExpired:p.kill();p.wait()
    # Fresh real profiles contain no synthetic records, credentials or telemetry.
    for name,brand in [('recruitment','Vorlen Recruitment'),('digital','Vorlen Digital')]:
        setup_home(ROOT/name,brand)
    print('FRESH_PROFILES_READY=2',flush=True)

if __name__=='__main__':
    try:main()
    except Exception as exc:
        print('SMOKE_FAILED='+type(exc).__name__,flush=True); import traceback; traceback.print_exc()
        sys.exit(1)
