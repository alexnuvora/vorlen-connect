"""Private, read-only native Sellbird browser bridge.

Only accessible from the dedicated WARP route's on-host cloudflared connector.
The native dashboard's bearer and pane-code checks remain intact. This proxy
validates the *external* Host/origin/fetch metadata before substituting the
strict local origin on the trusted loopback hop. It never exposes agent or
owner tokens, never permits generic proxying, and never forwards send or admin
mutations. The owner can enter a native short-lived pane session via /connect.
"""
import http.client, http.server, ipaddress, json, pathlib, re, socket, threading, urllib.parse
ALIAS="10.231.241.51"
ROOT=pathlib.Path("/var/lib/vorlen-sellbird-pilot")
PORTS={15555:"recruitment",15556:"digital"}
READ_METHODS={"GET","HEAD"}
SAFE_POSTS={"/api/pane/redeem","/api/navigate/ack"}
MAX_BODY=65536
MAX_RESPONSE=16*1024*1024
PASS_HEADERS={"accept","accept-language","content-type","authorization","sec-fetch-site","sec-fetch-mode","sec-fetch-dest","range","if-none-match","if-modified-since","user-agent"}
RESPONSE_HEADERS={"content-type","content-length","content-encoding","content-range","accept-ranges","etag","last-modified","cache-control","referrer-policy","x-content-type-options","x-frame-options","cross-origin-opener-policy","cross-origin-resource-policy","content-security-policy"}

class LimitedServer(http.server.ThreadingHTTPServer):
    daemon_threads=True
    allow_reuse_address=True
    request_queue_size=16
    def __init__(self,*a,**k):
        self.slots=threading.BoundedSemaphore(12)
        super().__init__(*a,**k)
    def process_request(self,request,client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request);return
        try:super().process_request(request,client_address)
        except Exception:self.slots.release();raise
    def process_request_thread(self,request,client_address):
        try:super().process_request_thread(request,client_address)
        finally:self.slots.release()

class Bridge(http.server.BaseHTTPRequestHandler):
    protocol_version="HTTP/1.0"
    server_version="VorlenPrivateDashboard"
    sys_version=""
    def log_message(self,*args):
        pass # Never log path, fragments, credentials or browsing data.
    def setup(self):
        super().setup()
        self.connection.settimeout(40)
    def refuse(self,code,message):
        body=json.dumps({"error":message}).encode()
        self.send_response(code)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Connection","close")
        self.end_headers()
        if self.command!="HEAD":self.wfile.write(body)
        self.close_connection=True
    def valid(self):
        port=self.server.server_port
        host=f"{ALIAS}:{port}"
        source=ipaddress.ip_address(self.client_address[0])
        if not (source.is_loopback or str(source)==ALIAS):
            self.refuse(403,"Private connector only");return False
        if self.headers.get_all("Host",[])!=[host]:
            self.refuse(400,"Invalid private dashboard host");return False
        if any(len(self.headers.get_all(k,[]))>1 for k in ("Origin","Sec-Fetch-Site","Authorization","Content-Length","Transfer-Encoding")):
            self.refuse(400,"Duplicate headers");return False
        if not self.path.startswith("/") or self.path.startswith("//") or "\\" in self.path or len(self.path)>4096:
            self.refuse(400,"Invalid path");return False
        path=urllib.parse.urlsplit(self.path)
        if path.scheme or path.netloc or path.fragment or any(ord(c)<32 for c in self.path):
            self.refuse(400,"Invalid path");return False
        origin=self.headers.get("Origin")
        if origin and origin!=f"http://{host}":
            self.refuse(403,"Cross-origin request refused");return False
        site=self.headers.get("Sec-Fetch-Site","")
        navigation=(self.command in READ_METHODS and path.path in ("/","/connect") and self.headers.get("Sec-Fetch-Mode")=="navigate" and self.headers.get("Sec-Fetch-Dest")=="document")
        if site and site not in ("same-origin","none") and not navigation:
            self.refuse(403,"Cross-site request refused");return False
        if self.headers.get("Transfer-Encoding"):
            self.refuse(400,"Chunked request not supported");return False
        if path.path not in ("/","/connect") and not path.path.startswith(("/static/","/api/")):
            self.refuse(404,"Not found");return False
        if self.command not in READ_METHODS and not (self.command=="POST" and path.path in SAFE_POSTS and not path.query):
            self.refuse(405,"Private dashboard is view-only; sending and settings changes stay disabled");return False
        if self.command=="POST" and self.headers.get("Content-Type","").split(";",1)[0].strip().lower()!="application/json":
            self.refuse(415,"Expected JSON");return False
        return True
    def connect_pane(self):
        port=self.server.server_port
        token=(ROOT/PORTS[port]/"data/agent-token").read_text().strip()
        conn=http.client.HTTPConnection("127.0.0.1",port,timeout=10)
        try:
            conn.request("POST","/api/pane/code",body=b"{}",headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"})
            r=conn.getresponse()
            if r.status!=200:
                self.refuse(503,"Unable to open native dashboard");return
            d=json.loads(r.read(4096));code=d.get("code","")
            if not re.fullmatch(r"[A-Za-z0-9_-]{43,128}",code):
                self.refuse(503,"Unable to open native dashboard");return
            self.send_response(303)
            self.send_header("Location","/#code="+code)
            self.send_header("Cache-Control","no-store")
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("Content-Length","0")
            self.send_header("Connection","close")
            self.end_headers()
            self.close_connection=True
        finally:conn.close()
    def forward(self):
        if not self.valid():return
        path=urllib.parse.urlsplit(self.path)
        if path.path=="/connect":
            if self.command!="GET" or path.query:
                self.refuse(405,"Open the private dashboard using GET");return
            try:self.connect_pane()
            except (OSError,ValueError):self.refuse(503,"Dashboard unavailable")
            return
        try:
            length=int(self.headers.get("Content-Length","0"))
            if length<0 or length>MAX_BODY:raise ValueError()
            if self.command in READ_METHODS and length:raise ValueError()
        except ValueError:
            self.refuse(400,"Invalid request length");return
        body=self.rfile.read(length) if length else None
        if length and len(body)!=length:
            self.refuse(400,"Incomplete request");return
        port=self.server.server_port
        headers={k:v for k,v in self.headers.items() if k.lower() in PASS_HEADERS}
        # The external origin has already been verified exactly above.
        headers["Host"]=f"127.0.0.1:{port}"
        if self.headers.get("Origin"):headers["Origin"]=f"http://127.0.0.1:{port}"
        headers["Connection"]="close"
        conn=http.client.HTTPConnection("127.0.0.1",port,timeout=35)
        started=False
        try:
            conn.request(self.command,self.path,body=body,headers=headers)
            r=conn.getresponse()
            length=r.getheader("Content-Length")
            if length is not None and int(length)>MAX_RESPONSE:
                self.refuse(413,"Response too large");return
            self.send_response(r.status)
            for k,v in r.getheaders():
                if k.lower() in RESPONSE_HEADERS and "\r" not in v and "\n" not in v:
                    self.send_header(k,v)
            self.send_header("Connection","close")
            self.end_headers();started=True
            if self.command!="HEAD":
                total=0
                while True:
                    chunk=r.read(65536)
                    if not chunk:break
                    total+=len(chunk)
                    if total>MAX_RESPONSE:break
                    self.wfile.write(chunk)
        except (OSError,ValueError,http.client.HTTPException):
            if not started:
                try:self.refuse(502,"Native dashboard unavailable")
                except OSError:pass
        finally:conn.close();self.close_connection=True
    do_GET=do_HEAD=do_POST=do_PUT=do_PATCH=do_DELETE=do_OPTIONS=do_CONNECT=forward

if __name__=="__main__":
    servers=[LimitedServer((ALIAS,p),Bridge) for p in PORTS]
    threads=[threading.Thread(target=s.serve_forever,daemon=True) for s in servers]
    for t in threads:t.start()
    for t in threads:t.join()
