import urllib.request,urllib.error,pathlib,json,time
ROOT=pathlib.Path('/var/lib/vorlen-sellbird-pilot')
def req(port,path,token=None,body=None):
    h={} if not token else {'Authorization':'Bearer '+token}
    if body is not None:h['Content-Type']='application/json'
    r=urllib.request.Request(f'http://127.0.0.1:{port}'+path,headers=h,data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(r,timeout=10) as p:return p.status,json.loads(p.read())
    except urllib.error.HTTPError as e:return e.code,{}
for name,port,expected in [('recruitment',15555,17),('digital',15556,30)]:
    for _ in range(100):
        try:
            if req(port,'/api/setup-status')[0]==401:break
        except OSError:pass
        time.sleep(.1)
    else:raise RuntimeError('server unavailable')
    user=(ROOT/name/'data/dashboard-token').read_text().strip()
    token=(ROOT/name/'data/agent-token').read_text().strip()
    status,sig=req(port,'/api/signals',user)
    assert status==200 and sig['summary']['confirmed']==expected and sig['summary']['proposed']==0
    assert all(s['status']=='rejected' for g in sig['groups'] for s in g['signals'] if s['code'] in ('SERP_RANK','MAPS_RANK','IN_LOCAL_PACK','EMAIL_STATUS'))
    status,setup=req(port,'/api/setup-status',user)
    print(name.upper()+'_SETUP_PERCENT='+str(setup.get('percent',0)),flush=True)
    assert status==200 and setup['percent']==100, 'setup'
    checks={x['id']:x for x in setup['checks']}
    assert checks['email_provider']['done'] and checks['product_trained']['done'] and checks['signals']['done'] and checks['vorlen_dot']['done']
    assert not checks['verifier']['required'] and not checks['warmup_service']['required']
    status,settings=req(port,'/api/settings',user)
    assert status==200 and settings['smtp_password_set'] and settings['imap_password_set']
    assert settings['smtp_username']=='hello@vorlen.co.uk' and 'smtp_password' not in settings
    status,inboxes=req(port,'/api/inboxes',user)
    assert status==200 and any(x['main'] and x['address']=='hello@vorlen.co.uk' and x['state']=='sending' for x in inboxes['inboxes'])
    status,today=req(port,'/api/today',user)
    assert status==200 and today['stats']['signals_confirmed']==expected and any(x['key']=='vorlen-dot' for x in today['items'])
    status,m=req(port,'/api/vorlen-dot/mail-health',token)
    assert status==200 and m['ready'] and m['approval_required'] and not m['autopilot'] and m['shared_daily_cap']==5
    # Existing test receipt stays in place; no inbox or test send in this workflow.
    if name=='recruitment':
        status,t=req(port,'/api/vorlen-dot/mail-status',token,{'item_id':'6060e29c63d9'})
        assert status==200 and t['status']=='sent' and t['message_id']
    print(name.upper()+'_SIGNALS_READBACK='+str(expected),flush=True)
    print(name.upper()+'_NATIVE_INBOX_READY=1',flush=True)
    print(name.upper()+'_PRODUCT_TRAINING_READY=1',flush=True)
print('MAIL_SAFEGUARDS_PRESERVED=1')
