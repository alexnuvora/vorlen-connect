import json
import tempfile
import unittest
import os
from pathlib import Path
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from facebook_setup_worker import allowed_url,validate_action,encrypt,decrypt,Vault,aad,decode
SID="11111111-1111-4111-8111-111111111111"
OWNER="22222222-2222-4222-8222-222222222222"
WS="33333333-3333-4333-8333-333333333333"
class FacebookSetupTests(unittest.TestCase):
    def test_navigation_and_controls(self):
        self.assertTrue(allowed_url("https://www.facebook.com/login/",True))
        self.assertTrue(allowed_url("https://static.xx.fbcdn.net/x"))
        for url in ("https://facebook.com.evil.test/login","http://facebook.com/login","https://evil.test","https://facebook.com@evil.test/","https://www.facebook.com:444/login","https://fbcdn.net/x","https://l.facebook.com/l.php"):
            self.assertFalse(allowed_url(url,True))
        self.assertEqual(validate_action({"op":"text","text":"synthetic test"},"step")["op"],"text")
        for command in ({"op":"navigate","url":"https://evil.test"},{"op":"click","x":960,"y":0},{"op":"text","text":"x\n"},{"op":"key","key":"Control+L"},{"op":"save"}):
            with self.assertRaises(ValueError):validate_action(command,"step")
        self.assertEqual(validate_action({"op":"save"},"save"),{"op":"save"})
    def test_envelopes_bound_to_session_sequence_and_direction(self):
        key=os.urandom(32);command={"op":"text","text":"synthetic test"}
        encrypted=encrypt(key,SID,1,"command",json.dumps(command).encode())
        self.assertEqual(decrypt(key,SID,1,encrypted),command)
        for sid,seq in ((OWNER,1),(SID,2)):
            with self.assertRaises(Exception):decrypt(key,sid,seq,encrypted)
        with self.assertRaises(Exception):decrypt(key,SID,1,encrypt(key,SID,1,"frame",b"test"))
    def test_host_vault_encrypts_and_revokes(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);key=os.urandom(32);vault=Vault(root,key)
            vault.save(SID,OWNER,WS,{"cookies":[{"name":"synthetic","value":"test-value"}]})
            p=vault.path(SID);raw=p.read_bytes()
            self.assertNotIn(b"test-value",raw);self.assertEqual(p.stat().st_mode&0o777,0o600)
            data=json.loads(AESGCM(key).decrypt(raw[:12],raw[12:],("facebook-setup:"+SID).encode()))
            self.assertEqual(data["owner"],OWNER)
            vault.prune([SID]);self.assertTrue(p.exists())
            vault.prune([]);self.assertFalse(p.exists())
            vault.save(SID,OWNER,WS,{"cookies":[]})
            os.utime(p,(1,1));vault.prune();self.assertFalse(p.exists())

if __name__=="__main__":unittest.main()
