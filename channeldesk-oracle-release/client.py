"""Invoke the private worker as its dedicated Linux user via authorised SSH."""
import argparse
import base64
import json
import socket
import sys
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("action", choices=["health", "inspect"])
parser.add_argument("--url", default="https://channel-desk-61xl.vercel.app/groups")
parser.add_argument("--viewport", choices=["desktop", "mobile"], default="desktop")
parser.add_argument("--screenshot", type=Path)
args = parser.parse_args()
request = {"action": args.action}
if args.action == "inspect":
    request.update(url=args.url, viewport=args.viewport)
with socket.socket(socket.AF_UNIX) as connection:
    connection.settimeout(95)
    connection.connect("/run/channeldesk-browser/worker.sock")
    connection.sendall(json.dumps(request).encode() + b"\n")
    with connection.makefile("rb") as reader:
        raw = reader.readline(8 * 1024 * 1024 + 1)
        if len(raw) > 8 * 1024 * 1024 or not raw.endswith(b"\n"):
            raise RuntimeError("Invalid response")
        result = json.loads(raw)
image = result.pop("screenshotJpegBase64", None)
if image and args.screenshot:
    with args.screenshot.open("xb") as file:
        file.write(base64.b64decode(image, validate=True))
print(json.dumps(result))
sys.exit(0 if result.get("ok") else 1)
