"""Sign in, two-factor authentication, user management, event log."""
import os
import socket
import time
import urllib.parse

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse

import core

router = APIRouter()


def _set_session(resp, request, username, remember, elevated=False):
    days = 30 if remember else 1
    sid = core.new_session(username, days, _ip(request), request.headers.get("user-agent", ""))
    if elevated:  # fresh password login = confirmed state for the next minutes
        core.elevate(sid)
    resp.set_cookie(core.SESSION_COOKIE, core.make_token(username, days, sid),
                    max_age=days * 86400 if remember else None, httponly=True, samesite="strict", path="/",
                    secure=request.url.scheme == "https")
    return resp


def _ip(request):
    return request.client.host if request.client else "?"


def _notify(title, message):
    """Backup event + notification to the configured channel (ntfy, Discord …), if enabled."""
    try:
        import admin
        admin.notify(title, message, "warn", "security", flag="security")
    except Exception:
        core.events.add("warn", title, message, "security")


def _new_place(u, ip):
    """True if the user hasn't logged in from this address before (the first login doesn't count)."""
    known = u.setdefault("known_ips", [])
    fresh = bool(known) and ip not in known
    if ip not in known:
        known.append(ip)
        del known[:-20]
    return fresh


@router.get("/api/auth/status")
def auth_status(request: Request):
    s = core.config.settings
    return {"setup": core.is_setup_done(), "user": core.check_token(request.cookies.get(core.SESSION_COOKIE)),
            "accent": s["accent"], "wallpaper": s["wallpaper"], "language": s.get("language", "en"), "hostname": socket.gethostname(), "platform": core.PLATFORM,
            "brand_name": s.get("brand_name") or "", "brand_logo": s.get("brand_logo") or "",
            "version": core.VERSION, "product": core.PRODUCT}


@router.post("/api/auth/setup")
def auth_setup(request: Request, data: dict = Body(...)):
    with core.config.lock:
        if core.is_setup_done():
            core.fail("The initial setup has already been completed.", 409)
        username = str(data.get("username", "")).strip()
        core.validate_new_user(username, data.get("password"))
        core.create_user(username, data["password"], "admin")
        with core.config.lock:
            _new_place(core.users()[username], _ip(request))
    core.events.add("ok", "Administrator account created", "%s (%s)" % (username, _ip(request)), "security")
    return _set_session(JSONResponse({"ok": True}), request, username, True, elevated=True)


def _failed(ip, title, username):
    core.login_failed(ip)
    core.events.add("warn", title, "User: %s, email: %s" % (username[:40], ip), "security")
    if core.login_fail_count(ip) == 5:  # we'll get back to you, don't flood the channel
        _notify("Continuous failed login",
                "5 failed attempts from %s address (last attempt: %s)." % (ip, username[:40]))
    time.sleep(0.7)


def _check_totp(u, username, code, ip):
    counter = core.totp_check(u["totp"], code, u.get("totp_last", 0))
    if counter is None:
        _failed(ip, "Invalid 2FA code", username)
        core.fail("Invalid or expired authentication code.", 401)
    with core.config.lock:
        u["totp_last"] = counter
        core.config.save()


@router.post("/api/auth/login")
def auth_login(request: Request, data: dict = Body(...)):
    ip = _ip(request)
    if not core.login_allowed(ip):
        core.fail("Too many failed attempts. Try again in 5 minutes.", 429)
    username = str(data.get("username", "")).strip()
    u = core.verify_credentials(username, str(data.get("password", "")))
    if not u:
        _failed(ip, "Failed login", username)
        core.fail("Invalid username or password.", 401)
    if u.get("totp"):
        code = data.get("code")
        if not code:
            return {"need_totp": True}
        _check_totp(u, username, code, ip)
    core.login_succeeded(ip)
    with core.config.lock:
        fresh = _new_place(u, ip)
        core.config.save()
    if fresh:
        _notify("Login from a new location", "%s bejelentkezett innen: %s" % (username, ip))
    else:
        core.events.add("info", "Login", "%s (%s)" % (username, ip), "security")
    return _set_session(JSONResponse({"ok": True}), request, username, bool(data.get("remember", True)), elevated=True)


@router.post("/api/auth/logout")
def auth_logout(request: Request):
    core.end_session(core.current_user(request).get("sid"))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(core.SESSION_COOKIE, path="/")
    return resp


@router.get("/api/auth/me")
def auth_me(request: Request):
    return core.current_user(request)


@router.post("/api/auth/elevate")
def auth_elevate(request: Request, data: dict = Body(...)):
    """Critical operation confirmation with password (and 2FA code, if enabled)."""
    ip = _ip(request)
    if not core.login_allowed(ip):
        core.fail("Too many failed attempts. Try again in 5 minutes.", 429)
    me = core.current_user(request)
    u = core.verify_credentials(me["username"], str(data.get("password", "")))
    if not u:
        _failed(ip, "Invalid password confirmation", me["username"])
        core.fail("Invalid password.", 403)
    if u.get("totp"):
        if not data.get("code"):
            core.fail("Enter the authentication app code as well.", 403)
        _check_totp(u, me["username"], data.get("code"), ip)
    core.login_succeeded(ip)
    until = core.elevate(me["sid"])
    return {"ok": True, "until": until}


@router.post("/api/auth/unelevate")
def auth_unelevate(request: Request):
    """Immediate shutdown after confirmation (e.g., if someone else sits in front of the machine)."""
    s = core.sessions().get(core.current_user(request).get("sid") or "")
    if s:
        s["elev"] = 0
    return {"ok": True}


@router.get("/api/auth/sessions")
def sessions_list(request: Request):
    me = core.current_user(request)
    out = []
    for sid, s in core.sessions().items():
        if s.get("u") == me["username"] and s.get("exp", 0) > time.time():
            out.append({"id": sid, "current": sid == me.get("sid"), "created": s.get("created"), "seen": s.get("seen"),
                        "ip": s.get("ip"), "ua": s.get("ua"), "expires": s.get("exp")})
    out.sort(key=lambda x: (not x["current"], -(x["seen"] or 0)))
    return {"sessions": out}


@router.post("/api/auth/sessions/revoke")
def sessions_revoke(request: Request, data: dict = Body(...)):
    me = core.current_user(request)
    if data.get("others"):
        core.end_user_sessions(me["username"], keep=me.get("sid"))
        core.events.add("info", "Disallow access from all other devices", me["username"], "security")
        return {"ok": True}
    sid = str(data.get("id", ""))
    s = core.sessions().get(sid)
    if not s or s.get("u") != me["username"]:
        core.fail("No such session.", 404)
    core.end_session(sid)
    return {"ok": True}


@router.post("/api/auth/password")
def auth_password(request: Request, data: dict = Body(...)):
    me = core.current_user(request)["username"]
    if not core.verify_credentials(me, str(data.get("current", ""))):
        core.fail("The current password is incorrect.", 403)
    new_name = str(data.get("username") or me).strip()
    password = data.get("new") or str(data.get("current"))
    core.validate_new_user(new_name, password, check_exists=new_name != me)
    if new_name != me:
        core.rename_user(me, new_name)
    core.set_password(new_name, password)
    core.events.add("info", "Password modified", new_name, "security")
    return _set_session(JSONResponse({"ok": True, "username": new_name}), request, new_name, True, elevated=True)


@router.post("/api/auth/totp/setup")
def totp_setup(request: Request):
    me = core.current_user(request)["username"]
    secret = core.totp_new_secret()
    with core.config.lock:
        core.users()[me]["totp_pending"] = secret
        core.config.save()
    issuer = "LapiOS (%s)" % socket.gethostname()
    uri = "otpauth://totp/%s:%s?secret=%s&issuer=%s&digits=6&period=30" % (
        urllib.parse.quote(issuer), urllib.parse.quote(me), secret, urllib.parse.quote(issuer))
    return {"secret": secret, "uri": uri}


@router.post("/api/auth/totp/enable")
def totp_enable(request: Request, data: dict = Body(...)):
    me = core.current_user(request)["username"]
    u = core.users()[me]
    secret = u.get("totp_pending")
    if not secret:
        core.fail("First, start the setup.")
    counter = core.totp_check(secret, data.get("code"))
    if counter is None:
        core.fail("Invalid code. Check your phone watch and try again.")
    with core.config.lock:
        u["totp"] = secret
        u["totp_last"] = counter
        u.pop("totp_pending", None)
        core.config.save()
    core.events.add("ok", "Two-factor authentication enabled", me, "security")
    return {"ok": True}


@router.post("/api/auth/totp/disable")
def totp_disable(request: Request, data: dict = Body(...)):
    me = core.current_user(request)["username"]
    if not core.verify_credentials(me, str(data.get("password", ""))):
        core.fail("Invalid password.", 403)
    with core.config.lock:
        core.users()[me].pop("totp", None)
        core.users()[me].pop("totp_last", None)
        core.config.save()
    core.events.add("warn", "Two-factor authentication is disabled", me, "security")
    return {"ok": True}


# ----------------------------------------------------------------- user management (administrator)

def _admins():
    return [n for n, u in core.users().items() if u.get("role") == "admin"]


@router.get("/api/users")
def users_list(request: Request):
    core.require_admin(request)
    return {"users": [core.public_user(n, u) for n, u in sorted(core.users().items())]}


@router.post("/api/users")
def users_create(request: Request, data: dict = Body(...)):
    core.require_admin(request)
    username = str(data.get("username", "")).strip()
    role = data.get("role", "user")
    if role not in ("admin", "user"):
        core.fail("Unknown role.")
    core.validate_new_user(username, data.get("password"))
    roots = core.clean_roots(data.get("roots"))
    if role == "user" and not roots:
        core.fail("Normal user must specify at least one accessible folder.")
    core.create_user(username, data["password"], role, roots)
    core.events.add("info", "New user", "%s (%s)" % (username, role), "security")
    return {"ok": True}


@router.put("/api/users/{name}")
def users_update(name: str, request: Request, data: dict = Body(...)):
    core.require_admin(request)
    u = core.users().get(name)
    if not u:
        core.fail("User not found.", 404)
    role = data.get("role", u.get("role"))
    if role not in ("admin", "user"):
        core.fail("Unknown role.")
    if u.get("role") == "admin" and role != "admin" and len(_admins()) <= 1:
        core.fail("At least one administrator must remain.")
    roots = core.clean_roots(data["roots"]) if "roots" in data else u.get("roots", [])
    if role == "user" and not roots:
        core.fail("Normal user must specify at least one accessible folder.")
    with core.config.lock:
        changed_role = u.get("role") != role
        u["role"] = role
        u["roots"] = roots
        if changed_role:
            u["ver"] = int(u.get("ver", 0)) + 1
            core.end_user_sessions(name)
        if data.get("reset_totp"):
            u.pop("totp", None)
            u.pop("totp_last", None)
        core.config.save()
    if data.get("password"):
        if len(data["password"]) < 8:
            core.fail("The password must be at least 8 characters long.")
        core.set_password(name, data["password"])
    return {"ok": True}


@router.delete("/api/users/{name}")
def users_delete(name: str, request: Request):
    core.require_admin(request)
    if name == core.current_user(request).get("username"):
        core.fail("You cannot delete this yourself.")
    u = core.users().get(name)
    if not u:
        core.fail("User not found.", 404)
    if u.get("role") == "admin" and len(_admins()) <= 1:
        core.fail("At least one administrator must remain.")
    with core.config.lock:
        core.users().pop(name, None)
        core.end_user_sessions(name)
        core.config.save()
    core.events.add("info", "User deleted", name, "security")
    return {"ok": True}


# ----------------------------------------------------------------- event log

@router.get("/api/events")
def events_list(request: Request, limit: int = 100):
    core.require_admin(request)
    return {"events": core.events.list(max(1, min(limit, 300)))}


@router.post("/api/events/clear")
def events_clear(request: Request):
    core.require_admin(request)
    core.events.clear()
    return {"ok": True}
