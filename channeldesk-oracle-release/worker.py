"""Private, single-job browser worker. No TCP listener or credential collection."""
import argparse
import base64
import json
import os
import socket
import socketserver
import selectors
import signal
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit, urljoin

HOSTS = frozenset({"channel-desk-61xl.vercel.app"})
VIEWPORTS = {"mobile": {"width": 390, "height": 844}, "desktop": {"width": 1440, "height": 900}}
PUBLIC_PATHS = {"/", "/login", "/groups", "/planner", "/connections"}
MAX_REQUEST = 8192
MAX_RESPONSE = 8 * 1024 * 1024
PUBLIC_JOB_SECONDS = 65
PUBLIC_RESPONSE_LIMIT = 1300000

def remaining_ms(deadline, cap):
    remaining = int((deadline - time.monotonic()) * 1000)
    if remaining <= 0:
        raise TimeoutError('Public browser deadline exceeded')
    return min(remaining, cap)


def allowed_url(value):
    if not isinstance(value, str) or len(value) > 2048 or any(ord(c) < 33 for c in value) or "\\" in value:
        return False
    try:
        url = urlsplit(value)
        return (url.scheme == "https" and url.hostname in HOSTS and
                url.username is None and url.password is None and url.port in (None, 443))
    except ValueError:
        return False

def validate(request):
    if not isinstance(request, dict) or request.keys() - {"action", "url", "viewport", "scrollY"}:
        raise ValueError("Invalid request")
    action = request.get("action")
    if action == "health" and set(request) == {"action"}:
        return action, None, None
    if action == "public_inspect" and set(request) == {"action", "url", "viewport", "scrollY"} and allowed_url(request.get("url")) and request.get("viewport") in VIEWPORTS:
        parsed = urlsplit(request["url"])
        if parsed.path in PUBLIC_PATHS and not parsed.query and not parsed.fragment and type(request["scrollY"]) is int and 0 <= request["scrollY"] <= 4000:
            return action, request["url"], VIEWPORTS[request["viewport"]]
    if action == "inspect" and set(request) == {"action", "url", "viewport"} and allowed_url(request.get("url")) and request.get("viewport") in VIEWPORTS:
        return action, request["url"], VIEWPORTS[request["viewport"]]
    raise ValueError("Unsupported action, viewport or URL")

def public_destination(url):
    if not allowed_url(url):
        return False
    parsed = urlsplit(url)
    return parsed.path in PUBLIC_PATHS and not parsed.query and not parsed.fragment

def public_resource(url, navigation):
    if not allowed_url(url):
        return False
    if navigation:
        return public_destination(url)
    parsed = urlsplit(url)
    # Public inspections need page bundles and images, not application APIs.
    if parsed.path.startswith("/_next/static/"):
        return True
    if parsed.path == "/favicon.ico":
        return True
    return parsed.path in {"/oauth.css", "/logo.svg", "/logo.png", "/robots.txt"}

def redirect_destination(source, location):
    if not isinstance(location, str) or not location or any(ord(c)<32 for c in location) or "\\" in location:
        return None
    target = urljoin(source, location)
    return target if public_destination(target) else None

def inspect(url, viewport, state, public=False, scroll_y=0):
    deadline = time.monotonic() + PUBLIC_JOB_SECONDS if public else None
    def budget(cap):
        return remaining_ms(deadline, cap) if public else cap
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        # No remote debugging port, no arbitrary scripts or shared Vorlen profile.
        browser = None
        if public:
            # Remote inspections must never inherit the local persistent profile.
            browser = p.chromium.launch(channel="chromium", headless=True,
                chromium_sandbox=True, args=["--disable-dev-shm-usage", "--disable-quic", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"], timeout=budget(20000))
            try:
                context = browser.new_context(viewport=viewport, service_workers="block", accept_downloads=False)
            except Exception:
                browser.close()
                raise
        else:
            context = p.chromium.launch_persistent_context(
                str(state / "profile"), channel="chromium", headless=True,
                chromium_sandbox=True, viewport=viewport, service_workers="block",
                accept_downloads=False, args=["--disable-dev-shm-usage"], timeout=30000,
            )
        try:
            # First release is intentionally scoped to ChannelDesk, including subresources.
            page = context.pages[0] if context.pages else context.new_page()
            page.set_default_timeout(budget(12000))
            redirect = []
            def route(r):
                request = r.request
                if not allowed_url(request.url) or request.method not in ("GET", "HEAD"):
                    r.abort()
                    return
                if not public:
                    r.continue_()
                    return
                if not public_resource(request.url, request.is_navigation_request()):
                    r.abort()
                    return
                # Playwright only routes the initial URL in a redirect chain.
                # Fetch with zero redirects and never give Chromium a redirect response.
                # Top-level approved redirects are followed explicitly below.
                try:
                    response = r.fetch(max_redirects=0, max_retries=0, timeout=budget(12000))
                    try:
                        if 300 <= response.status < 400 and response.status != 304:
                            if request.is_navigation_request() and request.frame == page.main_frame:
                                target = redirect_destination(request.url, response.headers.get("location"))
                                if target:
                                    redirect.append(target)
                            r.abort()
                        else:
                            r.fulfill(response=response)
                    finally:
                        response.dispose()
                except Exception:
                    r.abort()
            context.route("**/*", route)
            if hasattr(context, "route_web_socket"):
                context.route_web_socket("**/*", lambda ws: ws.close())
            else:
                raise RuntimeError("WebSocket isolation unavailable")
            for _ in range(4):
                redirect.clear()
                try:
                    response = page.goto(url, wait_until="domcontentloaded", timeout=budget(25000))
                    break
                except Exception:
                    if not public or len(redirect) != 1:
                        raise
                    url = redirect[0]
            else:
                raise RuntimeError("Too many redirects")
            if not allowed_url(page.url) or public and not public_destination(page.url):
                raise RuntimeError("Unexpected navigation")
            if scroll_y:
                page.evaluate("(y) => window.scrollTo(0, y)", scroll_y)
            metrics = page.evaluate("() => ({width: innerWidth, height: innerHeight, scrollWidth: document.documentElement.scrollWidth})")
            screenshot = page.screenshot(type="jpeg", quality=65, timeout=budget(12000))
            return {"ok": True, "httpStatus": response.status if response else None,
                    "path": urlsplit(page.url).path, "title": page.title()[:200],
                    "viewport": metrics, "horizontalOverflow": metrics["scrollWidth"] > metrics["width"],
                    "screenshotJpegBase64": base64.b64encode(screenshot).decode("ascii")}
        finally:
            try:
                context.close()
            finally:
                if browser:
                    browser.close()

def dispatch(request, state):
    action, url, viewport = validate(request)
    if action == "health":
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            return {"ok": True, "chromiumExecutablePresent": Path(p.chromium.executable_path).is_file(),
                    "viewports": VIEWPORTS, "authenticationBootstrap": "not-configured"}
    if action == "public_inspect":
        return bounded_public_job(request)
    return inspect(url, viewport, state)

def bounded_public_job(request):
    # Dedicated process/session so a stalled Playwright command or close cannot
    # keep the public socket occupied beyond the relay's processing budget.
    proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--public-job"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        raw, _ = proc.communicate(json.dumps(request).encode(), timeout=PUBLIC_JOB_SECONDS)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.communicate(timeout=5)
        return {"ok":False,"error":"browser_operation_failed"}
    if proc.returncode or len(raw)>PUBLIC_RESPONSE_LIMIT:
        return {"ok":False,"error":"response_too_large" if len(raw)>PUBLIC_RESPONSE_LIMIT else "browser_operation_failed"}
    result = json.loads(raw)
    if not isinstance(result, dict):
        return {"ok":False,"error":"browser_operation_failed"}
    return result

def public_child():
    try:
        raw = sys.stdin.buffer.read(MAX_REQUEST + 1)
        if len(raw)>MAX_REQUEST:
            raise ValueError("Invalid request")
        request = json.loads(raw)
        action, url, viewport = validate(request)
        if action != "public_inspect":
            raise ValueError("Public inspection only")
        result = inspect(url, viewport, None, public=True, scroll_y=request["scrollY"])
    except Exception:
        result = {"ok":False,"error":"browser_operation_failed"}
    encoded = json.dumps(result).encode()
    if len(encoded)>PUBLIC_RESPONSE_LIMIT:
        encoded = b'{"ok":false,"error":"response_too_large"}'
    sys.stdout.buffer.write(encoded)


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(5)
        try:
            raw = self.rfile.readline(MAX_REQUEST + 1)
            if not raw.endswith(b"\n") or len(raw) > MAX_REQUEST:
                raise ValueError("Invalid request length")
            request = json.loads(raw)
            if self.server.public_only and (not isinstance(request, dict) or request.get("action") != "public_inspect"):
                raise ValueError("Remote socket accepts public inspection only")
            result = dispatch(request, self.server.state)
        except ValueError:
            result = {"ok": False, "error": "invalid_request"}
        except Exception:
            # Never return provider URLs, credentials, environment values or raw tracebacks.
            result = {"ok": False, "error": "browser_operation_failed"}
        encoded = json.dumps(result).encode() + b"\n"
        if len(encoded) > MAX_RESPONSE:
            encoded = b'{"ok":false,"error":"response_too_large"}\n'
        try:
            self.wfile.write(encoded)
        except OSError:
            pass

def serve(path, state):
    os.umask(0o077)
    remote_path = path.with_name("public.sock")
    if path.exists() or remote_path.exists():
        raise RuntimeError("Socket already exists; inspect service state before restarting")
    with socketserver.UnixStreamServer(str(path), Handler) as local, socketserver.UnixStreamServer(str(remote_path), Handler) as remote:
        local.state = remote.state = state
        local.public_only = False
        remote.public_only = True
        os.chmod(path, 0o600)
        os.chmod(remote_path, 0o660)
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(local, selectors.EVENT_READ)
                selector.register(remote, selectors.EVENT_READ)
                while True:
                    for key, _ in selector.select():
                        key.fileobj.handle_request()
        finally:
            path.unlink(missing_ok=True)
            remote_path.unlink(missing_ok=True)

def main():
    if sys.argv[1:] == ['--public-job']:
        public_child()
        return
    parser = argparse.ArgumentParser()
    parser.add_argument("--socket", type=Path, default=Path("/run/channeldesk-browser/worker.sock"))
    parser.add_argument("--state", type=Path, default=Path("/var/lib/channeldesk-browser"))
    args = parser.parse_args()
    serve(args.socket, args.state)

if __name__ == "__main__":
    main()
