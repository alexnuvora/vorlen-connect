"""Verify live profiles, enable explicitly authorized draft-only agent access."""
import json,pathlib,time,urllib.request,urllib.error
ROOT=pathlib.Path('/var/lib/vorlen-sellbird-pilot')
def request(port,path,token=None,body=None):
    headers={} if token is None else {'Authorization':'Bearer '+token}
    if body is not None:headers['Content-Type']='application/json'
    request=urllib.request.Request(f'http://127.0.0.1:{port}'+path,headers=headers,data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(request,timeout=6) as r:return r.status,json.loads(r.read())
    except urllib.error.HTTPError as e:return e.code,{}
for label,port in [('recruitment',15555),('digital',15556)]:
    for attempt in range(100):
        try:
            if request(port,'/api/instance')[0]==200:break
        except OSError:time.sleep(.1)
    else:raise RuntimeError('Service not ready')
    admin=(ROOT/label/'data/dashboard-token').read_text().strip()
    agent=(ROOT/label/'data/agent-token').read_text().strip()
    assert request(port,'/api/vorlen-dot/health')[0]==401
    assert request(port,'/api/agent/access',admin,{'access':'on'})[0]==200
    status,data=request(port,'/api/vorlen-dot/health',agent)
    assert status==200 and data.get('ready') and data.get('mode')=='draft_only' and not data.get('sending') and not data.get('model_api_calls')
    assert request(port,'/api/settings',agent)[0]==403
    status,data=request(port,'/api/vorlen-dot/drafts',agent)
    assert status==200 and data['drafts']==[]
    print(label.upper()+'_LIVE=1',flush=True)
