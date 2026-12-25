"""LapiOS - web-based management interface for home servers (Linux and Windows)."""
import mimetypes
import os
import re
import sys
from contextlib import asynccontextmanager
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _windows_service_setup():
    """Windows: the scheduled task cannot pass environment variables - the installer writes them into
    lapios-service.json; pythonw.exe has no console, so the output goes to a log file in the data folder."""
    if os.name != "nt":
        return
    import json
    conf = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lapios-service.json")
    try:
        with open(conf, encoding="utf-8") as f:
            for k, v in json.load(f).items():
                if k in ("LAPIOS_PORT", "LAPIOS_DATA", "LAPIOS_HOST"):
                    os.environ.setdefault(k, str(v))
    except (OSError, ValueError):
        pass
    if sys.stdout is None or sys.stderr is None:
        data = os.environ.get("LAPIOS_DATA") or os.path.join(os.environ.get("ProgramData") or r"C:\ProgramData", "LapiOS")
        os.makedirs(data, exist_ok=True)
        log = os.path.join(data, "lapios.log")
        try:
            if os.path.getsize(log) > 5 * 1024 * 1024:
                os.replace(log, log + ".1")
        except OSError:
            pass
        sys.stdout = sys.stderr = open(log, "a", encoding="utf-8", errors="replace", buffering=1)


_windows_service_setup()

from fastapi import FastAPI  # noqa: E402
from fastapi.exceptions import HTTPException  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from starlette.middleware.gzip import GZipMiddleware  # noqa: E402

import accounts  # noqa: E402
import admin  # noqa: E402
import backup  # noqa: E402
import cloud  # noqa: E402
import core  # noqa: E402
import csettings  # noqa: E402
import dock  # noqa: E402
import files  # noqa: E402
import firewall  # noqa: E402
import storage  # noqa: E402
import pool  # noqa: E402
import sysinfo  # noqa: E402
import terminal  # noqa: E402
import vpn  # noqa: E402
import wol  # noqa: E402
import ghupdate  # noqa: E402

mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("image/svg+xml", ".svg")


@asynccontextmanager
async def lifespan(_app):
    sysinfo.collector.start()
    sysinfo.pinger.start()
    dock.stats_worker.start()
    if not core.SELFTEST:
        admin.alert_worker.start()
        backup.scheduler.start()
        core.events.add("info", "LapiOS started", "Version: %s" % core.VERSION, "system")
    yield
    sysinfo.collector.save_history()
    sysinfo.pinger.save_history()


app = FastAPI(title="LapiOS", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

PUBLIC = {("GET", "/api/auth/status"), ("POST", "/api/auth/login"), ("POST", "/api/auth/setup"),
          ("GET", "/api/settings/wallpaper"), ("GET", "/api/settings/logo")}

# Endpoints accessible by normal (non-administrator) users: (method, route, prefix-e)
USER_RULES = [
    ("GET", "/api/system/info", False), ("GET", "/api/system/live", False), ("GET", "/api/system/history", False),
    ("GET", "/api/system/ping", False), ("GET", "/api/apps/tiles", False), ("GET", "/api/icons/", True), ("*", "/api/files/", True), ("*", "/api/trash", True),
    ("*", "/api/shares", True), ("GET", "/api/jobs", True), ("GET", "/api/settings", False),
    ("*", "/api/auth/", True),
]
USER_DENY = {"/api/files/chmod"}
# Critical (system-level) operations: only after a password confirmation with a new password (428 → the interface prompts for the password)
ELEVATED = [(m, re.compile(p)) for m, p in (
    ("POST PUT DELETE", r"^/api/users(/[^/]+)?$"),
    ("PUT", r"^/api/system/lapios-update/upload$"), ("POST", r"^/api/system/lapios-update/run$"),
    ("POST", r"^/api/system/github-update/run$"),
    ("PUT", r"^/api/system/cron$"),
    ("POST", r"^/api/firewall/(disable|rules/delete)$"),
    ("POST", r"^/api/storage/format$"),
    ("POST", r"^/api/storage/(persist|pools|pools/[^/]+/remove)$"),
    ("POST", r"^/api/backups/restore$"),
    ("POST", r"^/api/stacks$"), ("PUT", r"^/api/stacks/[^/]+/compose$"),
    ("POST", r"^/api/docker/containers/[^/]+/settings$"),
    ("POST", r"^/api/vpn/[^/]+/(enable|disable)$"),
    ("WS", r"^/api/terminal/"),
)]
# Linux-only features (disks and mounts, Samba, drive pools, cloud mounts, UFW, systemd services, package
# updates, crontab, hostname / time zone, chmod/chown, self-update from the web UI): on Windows they answer 501
WINDOWS_UNSUPPORTED = ("/api/storage/", "/api/cloud", "/api/firewall", "/api/services", "/api/system/cron",
                       "/api/system/updates", "/api/system/lapios-update", "/api/system/hostname", "/api/system/timezone",
                       "/api/system/time", "/api/files/chmod", "/api/logs")
NO_GZIP = ("/api/files/raw", "/api/files/zip", "/api/net/speedtest", "/api/settings/wallpaper", "/s/",
           "/api/backups/download", "/api/terminal")
SECURITY_HEADERS = [(b"x-frame-options", b"SAMEORIGIN"), (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"same-origin"),
                    (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=(), usb=()")]
# The interface can only run its own scripts (inline script and event handler); only from the CDN it is possible to
# Fixed version backup components with integrity check can be retrieved.
CDN = "https://cdn.jsdelivr.net/npm/"
CSP = ("default-src 'self'; script-src 'self' {cdn}xterm@5.3.0/lib/xterm.js {cdn}xterm-addon-fit@0.8.0/lib/xterm-addon-fit.js "
       "{cdn}qrcode-generator@1.4.4/qrcode.js; style-src 'self' 'unsafe-inline' {cdn}xterm@5.3.0/css/xterm.css; "
       "img-src 'self' data: blob: https://cdn.jsdelivr.net; media-src 'self' blob:; connect-src 'self' ws://{host} wss://{host}; "
       "frame-src 'self'; frame-ancestors 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; "
       "worker-src 'self' blob:; manifest-src 'self'").format(cdn=CDN, host="{host}")
SHARE_CSP = b"default-src 'none'; style-src 'unsafe-inline'; img-src data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
HOST_SAFE = re.compile(r"^[A-Za-z0-9.\-:\[\]]{1,255}$")


def needs_elevation(method, path):
    for methods, rx in ELEVATED:
        if method in methods.split() and rx.match(path):
            return True
    return False


def _headers(scope):
    return {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}


def _token(headers):
    for part in headers.get("cookie", "").split(";"):
        key, _, val = part.strip().partition("=")
        if key == core.SESSION_COOKIE:
            return val
    return None


def user_allowed(method, path):
    if path in USER_DENY:
        return False
    for m, p, prefix in USER_RULES:
        if m not in ("*", method) and not (m == "GET" and method == "HEAD"):
            continue
        if (prefix and path.startswith(p)) or path == p:
            return True
    return False


class Guard:
    """Authentication, authorization, CSRF protection, compression, and security headers for every request."""

    def __init__(self, inner):
        self.inner = inner
        self.gzip = GZipMiddleware(inner, minimum_size=1400)

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.inner(scope, receive, send)
        path = scope["path"]
        method = scope.get("method", "GET")
        headers = _headers(scope)

        if path.startswith("/api/"):
            if scope["type"] == "http" and method not in ("GET", "HEAD", "OPTIONS") \
                    and headers.get(core.CSRF_HEADER) != "1":
                return await self._deny(scope, receive, send, 403, "Missing security header.")
            if scope["type"] == "websocket":
                origin = headers.get("origin")
                if origin and urlparse(origin).netloc != headers.get("host"):
                    return await self._deny(scope, receive, send, 403, "Forbidden origin.")
            if (method, path) not in PUBLIC:
                user = core.check_token(_token(headers))
                if not user:
                    return await self._deny(scope, receive, send, 401, "Login required.")
                if user["role"] != "admin" and not user_allowed(method, path):
                    return await self._deny(scope, receive, send, 403, "Requires administrator privileges.")
                kind = "WS" if scope["type"] == "websocket" else method
                if needs_elevation(kind, path) and not user.get("elevated"):
                    return await self._deny(scope, receive, send, 428, "Confirm your password for this operation.")
                state = scope.get("state")
                if not isinstance(state, dict):
                    state = {}
                    scope["state"] = state
                state["user"] = user
                if core.IS_WINDOWS and path.startswith(WINDOWS_UNSUPPORTED):  # after authentication: no hints to strangers
                    return await self._deny(scope, receive, send, 501, "Not available in LapiOS for Windows.")

        if scope["type"] == "websocket":
            return await self.inner(scope, receive, send)

        is_api = path.startswith("/api/")
        is_share = path.startswith("/s/")
        host = headers.get("host", "")
        csp = CSP.replace("{host}", host if HOST_SAFE.match(host) else "localhost").encode()

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                hdrs = list(message.get("headers") or [])
                present = {k.lower() for k, _ in hdrs}
                for k, v in SECURITY_HEADERS:
                    if k not in present:
                        hdrs.append((k, v))
                if b"content-security-policy" not in present:
                    if is_share:
                        hdrs.append((b"content-security-policy", SHARE_CSP))
                    elif not is_api:
                        hdrs.append((b"content-security-policy", csp))
                if is_api:  # (e.g., a page running on the same machine) should not embed the answers
                    hdrs.append((b"cross-origin-resource-policy", b"same-origin"))
                if not is_api and b"cache-control" not in present:
                    hdrs.append((b"cache-control", b"no-cache"))
                message = dict(message, headers=hdrs)
            await send(message)

        target = self.inner if path.startswith(NO_GZIP) else self.gzip
        return await target(scope, receive, send_wrapper)

    @staticmethod
    async def _deny(scope, receive, send, code, msg):
        if scope["type"] == "websocket":
            # We will immediately close the code, so the browser can see the cause (e.g., 4401, 4428)
            await receive()
            await send({"type": "websocket.accept"})
            await send({"type": "websocket.close", "code": 4000 + code})
            return
        await JSONResponse({"detail": msg}, status_code=code)(scope, receive, send)


@app.exception_handler(PermissionError)
async def permission_handler(_request, exc):
    return JSONResponse({"detail": "Access denied: %s" % (exc.filename or exc)}, status_code=403)


@app.exception_handler(FileNotFoundError)
async def notfound_handler(_request, exc):
    return JSONResponse({"detail": "Not found: %s" % (exc.filename or exc)}, status_code=404)


@app.exception_handler(OSError)
async def oserror_handler(_request, exc):
    return JSONResponse({"detail": "System error: %s" % (exc.strerror or exc)}, status_code=400)


@app.exception_handler(Exception)
async def generic_handler(_request, exc):
    if isinstance(exc, HTTPException):
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
    return JSONResponse({"detail": "Internal error: %s" % exc}, status_code=500)


for module in (accounts, sysinfo, wol, ghupdate, files, dock, csettings, vpn, terminal, admin, storage, pool, firewall, backup, cloud):
    app.include_router(module.router)

app.mount("/", StaticFiles(directory=core.WEB_DIR, html=True), name="web")
asgi = Guard(app)


def main():
    import uvicorn
    host = os.environ.get("LAPIOS_HOST", "0.0.0.0")
    port = int(os.environ.get("LAPIOS_PORT", "80"))
    print("LapiOS %s starting: http://%s:%d" % (core.VERSION, sysinfo.primary_ip(), port), flush=True)
    uvicorn.run(asgi, host=host, port=port, log_level="warning", access_log=False, ws_ping_interval=20,
                ws_ping_timeout=30, timeout_keep_alive=30)


if __name__ == "__main__":
    main()
