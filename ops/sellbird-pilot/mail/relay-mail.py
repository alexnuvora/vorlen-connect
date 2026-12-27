"""Server-signed, one-shot draft-only relay. No public admin or generic execution."""
import base64,json,os,pathlib,ssl,subprocess,sys,tempfile,time,urllib.error,urllib.request,uuid
ROOT=pathlib.Path('/var/lib/vorlen-sellbird-pilot')
URL='https://sellbird-relay.vorlen-tools.workers.dev'
PROFILES={'recruitment':15555,'digital':15556}
OPS={'health':('GET','/health'),'add_company':('POST','/research'),'save_draft':('POST','/drafts'),'list_drafts':('GET','/drafts?limit=25'),'mail_health':('GET','/mail-health'),'mail_queue':('POST','/mail-queue'),'mail_approve':('POST','/mail-approve'),'mail_status':('POST','/mail-status')}
class RejectRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise ValueError('redirect refused')
OPENER=urllib.request.build_opener(urllib.request.ProxyHandler({}),RejectRedirect)
def fetch_json(url,method,headers,body=None,limit=270000):
    req=urllib.request.Request(url,method=method,headers=headers,data=body)
    with OPENER.open(req,timeout=12) as r:
        raw=r.read(limit+1)
        if len(raw)>limit:raise ValueError('response too large')
        return json.loads(raw)

def signed_request(path,data):
    body=json.dumps(data,separators=(',',':'),ensure_ascii=False).encode()
    ts=str(int(time.time()));nonce=uuid.uuid4().hex
    message=('POST\n'+path+'\n'+ts+'\n'+nonce+'\n').encode()+body
    with tempfile.NamedTemporaryFile() as f:
        f.write(message);f.flush()
        result=subprocess.run(['/usr/bin/openssl','pkeyutl','-sign','-rawin','-inkey',str(ROOT/'relay-signing.pem'),'-in',f.name],capture_output=True,check=True,timeout=8)
    sig=base64.b64encode(result.stdout).decode()
    return fetch_json(URL+path,'POST',{'Content-Type':'application/json','User-Agent':'Vorlen-Sellbird-Relay/0.5 (+https://vorlen.co.uk)','X-SB-TS':ts,'X-SB-Nonce':nonce,'X-SB-Signature':sig},body)

def local_operation(job):
    workspace=job.get('workspace');operation=job.get('operation')
    if workspace not in PROFILES or operation not in OPS:raise ValueError('invalid operation')
    if type(job.get('expires_at'))!=int or job['expires_at']<int(time.time()):raise ValueError('expired')
    method,path=OPS[operation]
    payload=json.loads(job.get('payload','{}'))
    if not isinstance(payload,dict):raise ValueError('invalid payload')
    token=(ROOT/workspace/'data/agent-token').read_text().strip()
    headers={'Authorization':'Bearer '+token}
    body=None
    if method=='POST':
        body=json.dumps(payload).encode()
        if len(body)>32768:raise ValueError('invalid payload')
        headers['Content-Type']='application/json'
    elif payload:raise ValueError('unexpected payload')
    result=fetch_json('http://127.0.0.1:'+str(PROFILES[workspace])+'/api/vorlen-dot'+path,method,headers,body,limit=250000)
    return {'ok':True,'result':result}

def main():
    job=signed_request('/poll',{}).get('job')
    if job is None:print('RELAY_IDLE=1');return
    ident=str(uuid.UUID(job.get('id')))
    try:
        result=local_operation(job);state='completed'
    except urllib.error.HTTPError as exc:
        result={'ok':False,'status':exc.code,'error':'Sellbird refused the operation.'};state='failed'
    except Exception:
        result={'ok':False,'error':'Operation unavailable or result unknown; do not automatically retry.'};state='failed'
    # Complete once; an uncertain result never causes execution of the same job again.
    data=signed_request('/complete',{'id':ident,'state':state,'result':result})
    if data.get('updated') is not True:raise RuntimeError('Completion was not acknowledged')
    print('RELAY_JOB_RECORDED=1')
if __name__=='__main__':
    try:main()
    except Exception as exc:
        print('RELAY_FAILURE='+type(exc).__name__)
        sys.exit(1)

