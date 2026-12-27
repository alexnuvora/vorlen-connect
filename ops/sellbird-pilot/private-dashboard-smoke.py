"""Verify private viewing proxy and native one-time pane login; never log codes."""
import json,pathlib,re,urllib.request,urllib.error,urllib.parse
ALIAS='10.231.241.51'
ROOT=pathlib.Path('/var/lib/vorlen-sellbird-pilot')
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect)
def request(url,method='GET',body=None,headers=None):
    try:
        with opener.open(urllib.request.Request(url,method=method,data=body,headers=headers or {}),timeout=10) as r:return r.status,r.headers,r.read(1024*1024)
    except urllib.error.HTTPError as e:return e.code,e.headers,e.read(4096)
for label,port in [('recruitment',15555),('digital',15556)]:
    origin=f'http://{ALIAS}:{port}'
    assert request(origin+'/api/stats')[0]==401
    assert request(origin+'/api/stats',headers={'Origin':'http://example.invalid'})[0]==403
    status,headers,_=request(origin+'/connect')
    assert status==303
    loc=headers.get('Location','')
    assert loc.startswith('/#code=')
    code=loc.split('=',1)[1]
    assert re.fullmatch(r'[A-Za-z0-9_-]{43,128}',code)
    status,_,body=request(origin+'/api/pane/redeem','POST',json.dumps({'code':code}).encode(),{'Content-Type':'application/json','Origin':origin,'Sec-Fetch-Site':'same-origin'})
    assert status==200
    pane=json.loads(body)['token']
    bearer={'Authorization':'Bearer '+pane}
    assert request(origin+'/api/stats',headers=bearer)[0]==200
    assert request(origin+'/api/settings','POST',b'{}',{'Authorization':'Bearer '+pane,'Content-Type':'application/json','Origin':origin})[0]==405
    # Invalidate the synthetic smoke-test pane; owner receives a new code on connect.
    admin=(ROOT/label/'data/dashboard-token').read_text().strip()
    status,_,_=request(f'http://127.0.0.1:{port}/api/pane/sign-out','POST',b'{}',{'Content-Type':'application/json','Authorization':'Bearer '+admin})
    assert status==200
    assert request(origin+'/api/stats',headers=bearer)[0]==401
    print(label.upper()+'_PRIVATE_VIEW_TEST=1',flush=True)
