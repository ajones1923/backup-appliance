"""Request guard for the portal (see SECURITY.md).

- Host allowlist: blocks DNS rebinding.
- Optional shared token: cookie (set via /?token=...) or Authorization: Bearer.
- Cross-site request protection: state-changing requests need X-Backup-Portal: 1, which a
  page on another site cannot add without a CORS preflight this server never allows.
"""
import hmac
import os
import socket
import subprocess

from fastapi.responses import JSONResponse

PORTAL_TOKEN = os.environ.get("BACKUP_PORTAL_TOKEN", "")

def _allowed_hosts() -> set[str]:
    """Host names this portal answers to. Blocks DNS rebinding: a web page on another
    site cannot reach the portal under a name it controls. Extra names (a Tailscale or
    DNS name) are ADDED with a comma list in BACKUP_PORTAL_ALLOWED_HOSTS; "*" disables the check."""
    extra = {h.strip().lower() for h in os.environ.get("BACKUP_PORTAL_ALLOWED_HOSTS", "").split(",") if h.strip()}
    if "*" in extra:
        return {"*"}
    hosts = {"localhost", "127.0.0.1", "::1", "testserver"} | extra
    hn = socket.gethostname().lower()
    hosts |= {hn, f"{hn}.local"}
    try:
        out = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=5).stdout
        hosts |= {ip.lower() for ip in out.split()}
    except Exception:
        pass
    return hosts

_ALLOWED_HOSTS = _allowed_hosts()
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

def _request_token(request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.cookies.get("bp_token", "")

async def guard(request, call_next):
    host = request.headers.get("host", "").lower()
    host = host[1:].split("]")[0] if host.startswith("[") else host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    if "*" not in _ALLOWED_HOSTS and host not in _ALLOWED_HOSTS:
        return JSONResponse(status_code=403, content={
            "detail": f"Host '{host}' is not allowed. Add it to BACKUP_PORTAL_ALLOWED_HOSTS."})
    path = request.url.path
    if PORTAL_TOKEN and path.startswith("/api/"):
        if not hmac.compare_digest(_request_token(request), PORTAL_TOKEN):
            return JSONResponse(status_code=401, content={
                "detail": "Not signed in: open the portal once as /?token=<your token>"})
    # CSRF: a page on another site can make a browser send a simple POST here, but it
    # cannot add a custom header without a CORS preflight, which this portal never allows.
    if request.method not in _SAFE_METHODS and request.headers.get("x-backup-portal") != "1":
        return JSONResponse(status_code=403, content={
            "detail": "Missing X-Backup-Portal: 1 header (cross-site request protection)"})
    return await call_next(request)
