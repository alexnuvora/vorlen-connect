"""Forced-command transport: only draft-only bridge routes, no shell or arbitrary URLs."""
import json, pathlib, sys, urllib.error, urllib.request
ROOT=pathlib.Path('/etc/vorlen-sellbird-gateway')
PROFILES={'recruitment':15555,'digital':15556}
OPS={'health':('GET','/health'),'add_company':('POST','/research'),'save_draft':('POST','/drafts'),'list_drafts':('GET','/drafts?limit=25')}
class RejectRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):raise ValueError('redirect refused')
def respond(value):
    print(json.dumps(value,ensure_ascii=False,separators=(',',':')))
def main():
    import os
    if os.environ.get('SSH_ORIGINAL_COMMAND','') not in ('','sellbird'):raise ValueError('Only the Sellbird gateway command is supported.')
    raw=sys.stdin.buffer.read(32769)
    if len(raw)>32768:raise ValueError('Request too large.')
    req=json.loads(raw)
    if not isinstance(req,dict) or set(req)-{'workspace','operation','payload'}:raise ValueError('Unknown request fields.')
    workspace=req.get('workspace');operation=req.get('operation')
    if workspace not in PROFILES or operation not in OPS:raise ValueError('Unknown workspace or operation.')
    method,path=OPS[operation]
    token=(ROOT/(workspace+'.token')).read_text().strip()
    headers={'Authorization':'Bearer '+token}
    body=None
    if method=='POST':
        payload=req.get('payload')
        if not isinstance(payload,dict):raise ValueError('Object payload required.')
        body=json.dumps(payload).encode();headers['Content-Type']='application/json'
    elif 'payload' in req:raise ValueError('Read operation cannot contain payload.')
    url='http://127.0.0.1:'+str(PROFILES[workspace])+'/api/vorlen-dot'+path
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),RejectRedirect)
    try:
        with opener.open(urllib.request.Request(url,method=method,headers=headers,data=body),timeout=10) as r:
            data=r.read(262145)
            if len(data)>262144:raise ValueError('Response too large.')
            respond({'ok':True,'status':r.status,'result':json.loads(data)})
    except urllib.error.HTTPError as e:
        respond({'ok':False,'status':e.code,'error':'Sellbird refused operation.'})
    except (OSError,ValueError) as e:
        respond({'ok':False,'error':'Sellbird temporarily unavailable or response rejected.'})
if __name__=='__main__':
    try: main()
    except (ValueError,TypeError,KeyError):respond({'ok':False,'error':'Invalid request.'})
    except Exception:respond({'ok':False,'error':'Gateway unavailable.'})
