"""Fetch only the encrypted tunnel envelope using the existing server signing key."""
import base64,json,pathlib,subprocess,tempfile,time,urllib.request,uuid
ROOT=pathlib.Path('/var/lib/vorlen-sellbird-pilot')
path='/bootstrap'
ts=str(int(time.time()));nonce=uuid.uuid4().hex;body=b'{}'
msg=('POST\n'+path+'\n'+ts+'\n'+nonce+'\n').encode()+body
with tempfile.NamedTemporaryFile() as f:
    f.write(msg);f.flush()
    r=subprocess.run(['/usr/bin/openssl','pkeyutl','-sign','-rawin','-inkey',str(ROOT/'relay-signing.pem'),'-in',f.name],capture_output=True,check=True,timeout=8)
sig=base64.b64encode(r.stdout).decode()
headers={'Content-Type':'application/json','User-Agent':'Vorlen-Sellbird-Private-Setup/0.5 (+https://vorlen.co.uk)','X-SB-TS':ts,'X-SB-Nonce':nonce,'X-SB-Signature':sig}
req=urllib.request.Request('https://sellbird-tunnel-bootstrap.vorlen-tools.workers.dev'+path,method='POST',headers=headers,data=body)
with urllib.request.urlopen(req,timeout=15) as response:
    payload=json.loads(response.read(4096))
envelope=base64.b64decode(payload['envelope'],validate=True)
if len(envelope)!=512:raise ValueError('Invalid encrypted envelope')
import sys
sys.stdout.buffer.write(envelope)
