"""Human-controlled Facebook login window. No automated login or publishing."""
import base64
import json
import os
import re
import time
import uuid
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ENDPOINT="https://channel-desk-61xl.vercel.app/api/facebook-setup/host"
ROOT=Path("/var/lib/channeldesk-facebook-setup")
WIDTH,HEIGHT=960,700
ACTIVE_SECONDS=900
IDLE_SECONDS=180
IDLE_POLL_SECONDS=10
ACTIVE_POLL_SECONDS=2
SAVED_SECONDS=86400
MAX_WIRE=1300000
KEYS={"Tab","Shift+Tab","Enter","Backspace","Escape","ArrowDown","ArrowUp"}
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None

def canon_id(v):
    if not isinstance(v,str) or str(uuid.UUID(v))!=v:
        raise ValueError("invalid session")
    return v

def aad(sid,seq,direction):
    return f"{sid}:{seq}:{direction}".encode("ascii")

def decode(value,max_bytes):
    if not isinstance(value,str) or len(value)>max_bytes*2:
        raise ValueError("invalid envelope")
    raw=base64.b64decode(value,validate=True)
    if len(raw)>max_bytes:
        raise ValueError("oversize envelope")
    return raw

def encrypt(key,sid,seq,direction,clear):
    nonce=os.urandom(12)
    return base64.b64encode(nonce+AESGCM(key).encrypt(nonce,clear,aad(sid,seq,direction))).decode("ascii")

def decrypt(key,sid,seq,packed):
    raw=decode(packed,12000)
    if len(raw)<28:
        raise ValueError("invalid envelope")
    return json.loads(AESGCM(key).decrypt(raw[:12],raw[12:],aad(sid,seq,"command")))

def allowed_url(url,navigation=False):
    try:
        p=urlsplit(url)
        h=p.hostname or ""
        if p.scheme!="https" or p.username or p.password or p.port not in (None,443):
            return False
        if navigation:
            return h in {"facebook.com","www.facebook.com","m.facebook.com","web.facebook.com","mbasic.facebook.com","accountscenter.facebook.com","auth.facebook.com"}
        if h=="facebook.com" or h.endswith(".facebook.com"):
            return True
        return not navigation and (h=="fbcdn.net" or h.endswith(".fbcdn.net") or h=="fbsbx.com" or h.endswith(".fbsbx.com"))
    except ValueError:
        return False

def validate_action(action,kind):
    if not isinstance(action,dict):
        raise ValueError("invalid action")
    op=action.get("op")
    if kind=="save":
        if action=={"op":"save"}:return action
        raise ValueError("invalid save")
    if kind!="step":
        raise ValueError("invalid action kind")
    if op=="click" and set(action)=={"op","x","y"} and type(action["x"]) is int and type(action["y"]) is int and 0<=action["x"]<WIDTH and 0<=action["y"]<HEIGHT:return action
    if op=="text" and set(action)=={"op","text"} and isinstance(action["text"],str) and 0<len(action["text"])<=1000 and not any(ord(c)<32 for c in action["text"]):return action
    if op=="key" and set(action)=={"op","key"} and isinstance(action["key"],str) and action["key"] in KEYS:return action
    if op=="scroll" and set(action)=={"op","dy"} and type(action["dy"]) is int and -800<=action["dy"]<=800:return action
    if action=={"op":"refresh"}:return action
    raise ValueError("invalid action")

def request(token,payload):
    r=urllib.request.Request(ENDPOINT,data=json.dumps(payload,separators=(",",":")).encode(),headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"},method="POST")
    with urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect()).open(r,timeout=15) as response:
        raw=response.read(MAX_WIRE+1)
        if len(raw)>MAX_WIRE:raise ValueError("oversize response")
        return json.loads(raw)

class Vault:
    def __init__(self,root,key):
        self.root=root
        self.key=key
        if len(key)!=32:raise ValueError("invalid vault key")
    def path(self,sid):
        return self.root/(canon_id(sid)+".session")
    def save(self,sid,owner,workspace,storage):
        # The only persisted provider session data is AES-GCM ciphertext on the Oracle host.
        clear=json.dumps({"owner":canon_id(owner),"workspace":canon_id(workspace),"expires":time.time()+SAVED_SECONDS,"storage":storage},separators=(",",":")).encode()
        if len(clear)>2000000:raise ValueError("session too large")
        nonce=os.urandom(12)
        packed=nonce+AESGCM(self.key).encrypt(nonce,clear,("facebook-setup:"+sid).encode())
        path=self.path(sid);temp=path.with_suffix(".tmp")
        fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        try:
            with os.fdopen(fd,"wb") as f:f.write(packed)
            os.replace(temp,path)
        finally:temp.unlink(missing_ok=True)
    def remove(self,sid):
        self.path(sid).unlink(missing_ok=True)
    def prune(self,retained=None):
        # Also enforce the local TTL when the relay endpoint is unavailable.
        if retained is not None:retained={canon_id(x) for x in retained}
        for path in self.root.glob("*.session"):
            try:
                sid=canon_id(path.stem)
                if retained is not None and sid not in retained:
                    path.unlink();continue
                # mtime is set at save; the encrypted record contains a second expiry.
                if time.time()-path.stat().st_mtime>=SAVED_SECONDS:
                    path.unlink()
            except (ValueError,OSError):continue

class Setup:
    def __init__(self,private_key,vault):
        self.private_key=private_key;self.vault=vault
        self.sid=None;self.key=None;self.p=None;self.browser=None;self.context=None;self.page=None;self.seq=-1
        self.started=0;self.last=0;self.owner=None;self.workspace=None
    def close(self):
        for obj in (self.context,self.browser):
            if obj:
                try:obj.close()
                except Exception:pass
        if self.p:
            try:self.p.stop()
            except Exception:pass
        self.sid=self.key=self.p=self.browser=self.context=self.page=self.owner=self.workspace=None
        self.seq=-1
    def expired(self):
        return self.sid and (time.monotonic()-self.started>=ACTIVE_SECONDS or time.monotonic()-self.last>=IDLE_SECONDS)
    def start(self,job):
        self.close()
        self.sid=canon_id(job["id"]);self.owner=canon_id(job["owner"]);self.workspace=canon_id(job["workspace"])
        if job["seq"]!=0:raise ValueError("invalid start")
        self.key=self.private_key.decrypt(decode(job["wrappedKey"],384),padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()),algorithm=hashes.SHA256(),label=None))
        if len(self.key)!=32:raise ValueError("invalid setup key")
        self.started=self.last=time.monotonic();self.seq=0
        # This VM is small; refuse to launch rather than disturb other services.
        available=int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines() if line.startswith("MemAvailable:")))
        if available<563200:raise RuntimeError("insufficient memory")
        from playwright.sync_api import sync_playwright
        self.p=sync_playwright().start()
        self.browser=self.p.chromium.launch(channel="chromium",headless=True,chromium_sandbox=True,args=["--disable-dev-shm-usage","--disable-quic","--force-webrtc-ip-handling-policy=disable_non_proxied_udp"],timeout=20000)
        self.context=self.browser.new_context(viewport={"width":WIDTH,"height":HEIGHT},locale="en-GB",accept_downloads=False,service_workers="block")
        # Only the account holder operates this browser. Keep it inside Facebook.
        self.context.route("**/*",lambda r:r.continue_() if allowed_url(r.request.url,r.request.is_navigation_request()) else r.abort())
        self.context.route_web_socket("**/*",lambda ws:ws.close())
        self.page=self.context.new_page()
        self.context.on("page",lambda page:page.close() if page!=self.page else None)
        self.page.set_default_timeout(10000)
        self.page.goto("https://www.facebook.com/login/",wait_until="domcontentloaded",timeout=20000)
        return self.frame()
    def frame(self):
        if not allowed_url(self.page.url,True):
            raise RuntimeError("Unexpected navigation")
        raw=self.page.screenshot(type="jpeg",quality=58,timeout=10000,animations="disabled")
        if len(raw)>600000:raise ValueError("oversize screenshot")
        # Never send query strings or URL fragments; show the verified provider origin.
        clear=json.dumps({"origin":"https://"+urlsplit(self.page.url).hostname,"jpeg":base64.b64encode(raw).decode("ascii")},separators=(",",":")).encode()
        return encrypt(self.key,self.sid,self.seq,"frame",clear)
    def run(self,job):
        if job["kind"]=="start":return "ready",self.start(job)
        if self.sid!=canon_id(job["id"]) or self.owner!=job["owner"] or self.workspace!=job["workspace"] or self.expired() or job["seq"]!=self.seq+1:
            raise ValueError("stale setup")
        self.seq=job["seq"];self.last=time.monotonic()
        a=validate_action(decrypt(self.key,self.sid,self.seq,job["command"]),job["kind"])
        if not allowed_url(self.page.url,True):raise RuntimeError("Unexpected navigation")
        op=a["op"]
        if op=="click":self.page.mouse.click(a["x"],a["y"])
        elif op=="text":self.page.keyboard.insert_text(a["text"])
        elif op=="key":self.page.keyboard.press(a["key"])
        elif op=="scroll":self.page.mouse.wheel(0,a["dy"])
        elif op=="save":
            # User visually confirms the identity. Require authenticated cookies and
            # absence of login/checkpoint screens, but do not claim verified identity.
            p=urlsplit(self.page.url)
            names={c["name"] for c in self.context.cookies("https://www.facebook.com")}
            blocked=any(x in p.path.lower() for x in ("/login","/checkpoint","/recover","/two_factor","/captcha","/consent"))
            if blocked or not {"c_user","xs"}.issubset(names):
                return "ready",self.frame()
            self.vault.save(self.sid,self.owner,self.workspace,self.context.storage_state())
            return "saved",None
        # refresh means obtain a new image, not reload or submit a form.
        return "ready",self.frame()

def main():
    os.umask(0o077)
    creds=Path(os.environ["CREDENTIALS_DIRECTORY"])
    token=(creds/"setup-token").read_text(encoding="ascii").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}",token):raise RuntimeError("invalid setup token")
    private=serialization.load_pem_private_key((creds/"setup-private-key").read_bytes(),password=None)
    if private.key_size!=3072:raise RuntimeError("invalid setup key")
    vault=Vault(ROOT,(creds/"setup-vault-key").read_bytes())
    browser=Setup(private,vault)
    while True:
        try:
            if browser.expired():browser.close()
            state=request(token,{"action":"claim"})
            if browser.sid and browser.sid!=state["activeId"]:browser.close()
            vault.prune(state["retained"])
            job=state["job"]
            if job:
                result="failed";frame=None
                try:result,frame=browser.run(job)
                except Exception as exc:
                    # Log only bounded categories, never provider URLs, page text, keys or input.
                    category="insufficient_memory" if isinstance(exc,RuntimeError) and str(exc)=="insufficient memory" else "browser_start_failed" if job["kind"]=="start" else "browser_action_failed"
                    print("Facebook setup failure: "+category,flush=True)
                    browser.close()
                # Never replay an input if acknowledgement is lost.
                try:
                    response=request(token,{"action":"finish","id":job["id"],"lease":job["lease"],"seq":job["seq"],"state":result,"frame":frame})
                    if not response.get("accepted"):raise RuntimeError("finish rejected")
                except Exception:
                    # A lost acknowledgement may mean the DB already accepted the save.
                    # Reconcile on the next successful claim; never retry the input.
                    browser.close()
                    raise
                if result!="ready":browser.close()
            time.sleep(ACTIVE_POLL_SECONDS if state["activeId"] or job else IDLE_POLL_SECONDS)
        except Exception:
            browser.close();vault.prune()
            print("Facebook setup transport unavailable; retrying without replaying commands",flush=True)
            time.sleep(15)

if __name__=="__main__":main()
