"""Private, single-job browser worker. No TCP listener or credential collection."""
import argparse
import base64
import json
import os
import socket
import socketserver
from pathlib import Path
from urllib.parse import urlsplit

HOSTS = frozenset({"channel-desk-61xl.vercel.app"})
VIEWPORTS = {"mobile": {"width": 390, "height": 844}, "desktop": {"width": 1440, "height": 900}}
MAX_REQUEST = 8192
MAX_RESPONSE = 8 * 1024 * 1024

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
    if not isinstance(request, dict) or request.keys() - {"action", "url", "viewport"}:
        raise ValueError("Invalid request")
    action = request.get("action")
    if action == "health" and set(request) == {"action"}:
        return action, None, None
    if action == "inspect" and allowed_url(request.get("url")) and request.get("viewport") in VIEWPORTS:
        return action, request["url"], VIEWPORTS[request["viewport"]]
    raise ValueError("Unsupported action, viewport or URL")

def inspect(url, viewport, state):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        # No remote debugging port, no arbitrary scripts or shared Vorlen profile.
        context = p.chromium.launch_persistent_context(
            str(state / "profile"), channel="chromium", headless=True,
            chromium_sandbox=True, viewport=viewport, service_workers="block",
            accept_downloads=False, args=["--disable-dev-shm-usage"], timeout=30000,
        )
        try:
            # First release is intentionally scoped to ChannelDesk, including subresources.
            def route(r):
                if allowed_url(r.request.url) and r.request.method in ("GET", "HEAD"):
                    r.continue_()
                else:
                    r.abort()
            context.route("**/*", route)
            if hasattr(context, "route_web_socket"):
                context.route_web_socket("**/*", lambda ws: ws.close())
            else:
                raise RuntimeError("WebSocket isolation unavailable")
            page = context.pages[0] if context.pages else context.new_page()
            page.set_default_timeout(12000)
            response = page.goto(url, wait_until="domcontentloaded", timeout=25000)
            if not allowed_url(page.url):
                raise RuntimeError("Unexpected navigation")
            metrics = page.evaluate("() => ({width: innerWidth, height: innerHeight, scrollWidth: document.documentElement.scrollWidth})")
            screenshot = page.screenshot(type="jpeg", quality=65, timeout=12000)
            return {"ok": True, "httpStatus": response.status if response else None,
                    "path": urlsplit(page.url).path, "title": page.title()[:200],
                    "viewport": metrics, "horizontalOverflow": metrics["scrollWidth"] > metrics["width"],
                    "screenshotJpegBase64": base64.b64encode(screenshot).decode("ascii")}
        finally:
            context.close()

def dispatch(request, state):
    action, url, viewport = validate(request)
    if action == "health":
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            return {"ok": True, "chromiumExecutablePresent": Path(p.chromium.executable_path).is_file(),
                    "viewports": VIEWPORTS, "authenticationBootstrap": "not-configured"}
    return inspect(url, viewport, state)

class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(5)
        try:
            raw = self.rfile.readline(MAX_REQUEST + 1)
            if not raw.endswith(b"\n") or len(raw) > MAX_REQUEST:
                raise ValueError("Invalid request length")
            result = dispatch(json.loads(raw), self.server.state)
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
    if path.exists():
        raise RuntimeError("Socket already exists; inspect service state before restarting")
    with socketserver.UnixStreamServer(str(path), Handler) as server:
        server.state = state
        os.chmod(path, 0o600)
        try:
            server.serve_forever()
        finally:
            path.unlink(missing_ok=True)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--socket", type=Path, default=Path("/run/channeldesk-browser/worker.sock"))
    parser.add_argument("--state", type=Path, default=Path("/var/lib/channeldesk-browser"))
    args = parser.parse_args()
    serve(args.socket, args.state)

if __name__ == "__main__":
    main()
