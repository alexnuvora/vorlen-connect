#!/bin/bash
set -euo pipefail
ROOT=/var/lib/vorlen-sellbird-pilot
PY="$ROOT/venv/bin/python"
ACC=vorlen-sellbird-pilot
PKG=$("$PY" -c 'import importlib.util,pathlib; print(pathlib.Path(importlib.util.find_spec("vorlen_dot_bridge").origin).parent.resolve())')
if cmp -s "$ROOT/supplier-mode-backup-20261227/mailbridge.py" "$PKG/mailbridge.py" && cmp -s "$ROOT/supplier-mode-backup-20261227/mail-worker.py" /usr/local/libexec/vorlen-sellbird-mail-worker.py; then echo ROLLBACK_SOURCE_VERIFIED=1; else echo ROLLBACK_SOURCE_VERIFIED=0; fi
for u in oracle-a1-server.timer vorlen-sellbird-digital.service vorlen-sellbird-recruitment.service vorlen-sellbird-relay.timer vorlen-sellbird-mail.timer vorlen-sellbird-private-tunnel.service; do
 if systemctl is-active --quiet "$u"; then printf '%s_ACTIVE=1\n' "$(echo "$u" | tr '[:lower:].-' '[:upper:]__')"; else printf '%s_ACTIVE=0\n' "$(echo "$u" | tr '[:lower:].-' '[:upper:]__')"; fi
done
for name in recruitment digital; do
 db="$ROOT/$name/data/sellbird.db"
 for ext in '' '-wal' '-shm'; do
  if test -e "$db$ext"; then
   kind=DB; test "$ext" = '-wal' && kind=WAL || true; test "$ext" = '-shm' && kind=SHM || true
   if test "$(stat -c '%U' "$db$ext")" = "$ACC"; then printf '%s_%s_OWNER_OK=1\n' "${name^^}" "$kind"; else printf '%s_%s_OWNER_OK=0\n' "${name^^}" "$kind"; fi
  fi
 done
done
"$PY" - <<'PY'
import json,pathlib,urllib.request,urllib.error
root=pathlib.Path('/var/lib/vorlen-sellbird-pilot')
def request(port,path,token,body=None):
    h={'Authorization':'Bearer '+token}
    if body is not None:h['Content-Type']='application/json'
    r=urllib.request.Request(f'http://127.0.0.1:{port}/api/vorlen-dot'+path,headers=h,data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(r,timeout=7) as p:return p.status,json.loads(p.read())
    except urllib.error.HTTPError as e:return e.code,{}
for name,port in [('recruitment',15555),('digital',15556)]:
    token=(root/name/'data/agent-token').read_text().strip()
    code,health=request(port,'/mail-health',token);print(name.upper()+'_MAIL_HEALTH_HTTP='+str(code));print(name.upper()+'_MAIL_HEALTH_READY='+str(int(health.get('ready') is True)))
    code,_=request(port,'/mail-approve',token,{'item_id':'0'*12,'digest':'0'*64});print(name.upper()+'_INVALID_APPROVAL_HTTP='+str(code))
    code,h=request(port,'/health',token);print(name.upper()+'_AGENT_HEALTH_HTTP='+str(code));print(name.upper()+'_AGENT_APPROVAL_MODE='+str(int(h.get('mode')=='approval_only')))
print('DIAGNOSTIC_DONE=1')
PY
