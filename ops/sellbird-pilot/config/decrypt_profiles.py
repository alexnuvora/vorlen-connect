import json, pathlib,base64,sys,os
from cryptography.hazmat.primitives import serialization,hashes
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
enc=json.loads(pathlib.Path(sys.argv[1]).read_text())
private=serialization.load_pem_private_key(pathlib.Path(sys.argv[2]).read_bytes(),password=None)
key=private.decrypt(base64.b64decode(enc['wrapped']),padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()),algorithm=hashes.SHA256(),label=None))
data=AESGCM(key).decrypt(base64.b64decode(enc['nonce']),base64.b64decode(enc['ciphertext']),b'vorlen-sellbird-config-v1')
if len(data)>100000:raise ValueError('oversized')
p=pathlib.Path(sys.argv[3]);p.write_bytes(data);p.chmod(0o600)
