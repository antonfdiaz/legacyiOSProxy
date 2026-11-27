"""Optional traffic capture for reverse-engineering apps.

Enable with CAPTURE_HOSTS=google.com,gstatic.com python main.py
(comma separated domains, subdomains included; "*" = everything).
Writes capture.log in the repo root (git-ignored).
"""
import os
import time
from pathlib import Path
from urllib.parse import urlparse

CAPTURE_FILE = Path(__file__).resolve().parents[2] / "capture.log"
BODY_LIMIT = 1500
_TEXTUAL = ("text/", "json", "xml", "javascript", "x-www-form-urlencoded")


def _hosts():
    raw = os.environ.get("CAPTURE_HOSTS", "")
    return [h.strip().lower() for h in raw.split(",") if h.strip()]


def _matches(host):
    hosts = _hosts()
    return bool(hosts) and any(
        h == "*" or host == h or host.endswith("." + h) for h in hosts
    )


def _body(content, content_type):
    if not content:
        return "(empty)"
    if any(t in content_type for t in _TEXTUAL):
        return content[:BODY_LIMIT].decode("utf-8", "replace")
    return f"(binary {len(content)}b) hex={content[:200].hex()}"


def capture_note(text):
    if not _hosts():
        return
    with CAPTURE_FILE.open("a", encoding="utf-8") as f:
        f.write(f"===== {time.strftime('%H:%M:%S')} NOTE {text}\n\n")


def capture_flow(flow):
    req, resp = flow.request, flow.response
    host = (urlparse(req.url).hostname or "").lower()
    if not _matches(host):
        return
    rtype = resp.headers.get("Content-Type", "").lower()
    qtype = req.headers.get("Content-Type", "").lower()
    with CAPTURE_FILE.open("a", encoding="utf-8") as f:
        f.write(f"===== {time.strftime('%H:%M:%S')} {req.method} {req.url}\n")
        for k, v in req.headers.items():
            if k.lower() in {"cookie", "authorization"}:
                v = "<redacted>"
            f.write(f"> {k}: {v}\n")
        if req.method != "GET":
            f.write(f"> BODY: {_body(req.raw_content or b'', qtype)}\n")
        f.write(f"< {resp.status_code} {resp.reason}\n")
        for k, v in resp.headers.items():
            if k.lower() == "set-cookie":
                v = "<redacted>"
            f.write(f"< {k}: {v}\n")
        f.write(f"< BODY: {_body(resp.content or b'', rtype)}\n\n")
