"""System Administration: services, logs, updates, cron, energy, settings, notifications."""
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import threading
import time
import urllib.request

import psutil
from fastapi import APIRouter, Body, Request
from fastapi.responses import FileResponse

import core
import sysinfo

router = APIRouter(route_class=core._path_route_class())

UNIT_RE = re.compile(r"^[A-Za-z0-9@._:\\-]+\.service$")
SELF_UNIT = os.environ.get("KANOS_UNIT", "kanos.service")


# background jobs

@router.get("/api/jobs")
def jobs_list(request: Request):
    return {"jobs": core.jobs.list(core.current_user(request))}


@router.get("/api/jobs/{job_id}")
def job_detail(job_id: str, request: Request, since: int = 0):
    job = core.jobs.get(job_id)
    user = core.current_user(request)
    if not job or (user.get("role") != "admin" and job.owner != user.get("username")):
        core.fail("The job was not found.", 404)
    return job.detail(since)


# ----------------------------------------------------------------- services

@router.get("/api/services")
def services():
    if not core.which("systemctl"):
        core.fail("The systemd service is not available on this system.", 501)
    code, out, err = core.run(["systemctl", "list-units", "--type=service", "--all", "--no-pager", "--plain",
                               "--no-legend"], timeout=20)
    units = {}
    for line in out.splitlines():
        line = line.strip().lstrip("●*× ").strip()
        parts = line.split(None, 4)
        if len(parts) < 4 or not parts[0].endswith(".service"):
            continue
        units[parts[0]] = {"name": parts[0], "load": parts[1], "active": parts[2], "sub": parts[3],
                           "description": parts[4] if len(parts) > 4 else "", "enabled": ""}
    code, out, err = core.run(["systemctl", "list-unit-files", "--type=service", "--no-pager", "--no-legend"],
                              timeout=20)
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 2 or not parts[0].endswith(".service") or "@." in parts[0]:
            continue
        name, state = parts[0], parts[1]
        if name in units:
            units[name]["enabled"] = state
        elif state in ("enabled", "disabled"):
            units[name] = {"name": name, "load": "loaded", "active": "inactive", "sub": "dead",
                           "description": "", "enabled": state}
    return {"services": sorted(units.values(), key=lambda u: u["name"])}


@router.post("/api/services/{name}/action")
def service_action(name: str, data: dict = Body(...)):
    if not UNIT_RE.match(name):
        core.fail("Invalid service name.")
    action = data.get("action")
    if action not in ("start", "stop", "restart", "reload", "enable", "disable"):
        core.fail("Unknown operation.")
    if name == SELF_UNIT and action in ("stop", "disable"):
        core.fail("KanOS cannot be shut down from here.")
    if name == SELF_UNIT and action == "restart":
        threading.Thread(target=lambda: (time.sleep(1), core.run(["systemctl", "restart", name])),
                         daemon=True).start()
        return {"ok": True}
    cmd = ["systemctl", action, name]
    if action in ("enable", "disable"):
        cmd.insert(2, "--now")
    code, out, err = core.run(cmd, timeout=90)
    if code != 0:
        core.fail((err or out).strip() or "The operation failed.")
    return {"ok": True}


@router.get("/api/services/{name}/logs")
def service_logs(name: str, lines: int = 300):
    if not UNIT_RE.match(name):
        core.fail("Invalid service name.")
    code, out, err = core.run(["journalctl", "-u", name, "-n", str(max(10, min(lines, 5000))), "--no-pager",
                               "-o", "short-iso"], timeout=30)
    code2, status, _ = core.run(["systemctl", "status", name, "--no-pager", "-n", "0"], timeout=15)
    return {"logs": out or err, "status": status}


# ----------------------------------------------------------------- logs

PRIORITIES = {"emerg": 0, "alert": 1, "crit": 2, "err": 3, "warning": 4, "notice": 5, "info": 6, "debug": 7}


@router.get("/api/logs")
def system_logs(lines: int = 500, priority: str = "", source: str = "journal", unit: str = "", grep: str = "",
                boot: int = 0):
    lines = max(10, min(lines, 10000))
    if source == "kernel":
        cmd = ["journalctl", "-k", "--no-pager", "-o", "short-iso", "-n", str(lines)]
        if not core.which("journalctl"):
            cmd = ["dmesg", "-T"]
    else:
        cmd = ["journalctl", "--no-pager", "-o", "short-iso", "-n", str(lines)]
        if unit:
            if not UNIT_RE.match(unit if unit.endswith(".service") else unit + ".service"):
                core.fail("Invalid volume.")
            cmd += ["-u", unit]
    if priority in PRIORITIES and cmd[0] == "journalctl":
        cmd += ["-p", priority]
    if boot and cmd[0] == "journalctl":
        cmd += ["-b"]
    code, out, err = core.run(cmd, timeout=40)
    text = out or err
    if cmd[0] == "dmesg":
        text = "\n".join(text.splitlines()[-lines:])
    if grep:
        g = grep.casefold()
        text = "\n".join(l for l in text.splitlines() if g in l.casefold())
    return {"logs": text}


# updates

def package_manager():
    for name in ("apt-get", "dnf", "yum", "pacman", "zypper"):
        if core.which(name):
            return name
    return None


_updates = {"checked": None, "packages": [], "manager": None}


def _parse_updates(manager, out):
    pkgs = []
    for line in out.splitlines():
        line = line.strip()
        if manager == "apt-get":
            if "/" not in line or "[" not in line:
                continue
            name = line.split("/", 1)[0]
            parts = line.split()
            new = parts[1] if len(parts) > 1 else ""
            m = re.search(r"from: ([^\]]+)\]", line)
            pkgs.append({"name": name, "new": new, "old": m.group(1) if m else ""})
        elif manager in ("dnf", "yum"):
            parts = line.split()
            if len(parts) == 3 and "." in parts[0] and not line.startswith(("Last metadata", "Obsoleting")):
                pkgs.append({"name": parts[0].rsplit(".", 1)[0], "new": parts[1], "old": ""})
        elif manager == "pacman":
            parts = line.split()
            if len(parts) >= 4 and parts[2] == "->":
                pkgs.append({"name": parts[0], "old": parts[1], "new": parts[3]})
        elif manager == "zypper":
            parts = [p.strip() for p in line.split("|")]
            if len(parts) >= 6 and parts[0] == "v":
                pkgs.append({"name": parts[2], "old": parts[3], "new": parts[4]})
    return pkgs


@router.get("/api/system/updates")
def updates_status():
    out = dict(_updates)
    out["manager"] = package_manager()
    out["reboot_required"] = os.path.exists("/var/run/reboot-required")
    return out


def check_updates(job=None):
    """Checking for available package updates (to the job log or silently)."""
    mgr = package_manager()
    if not mgr:
        raise RuntimeError("Unsupported package manager not found.")
    if mgr == "apt-get":
        if job:
            core.stream_command(job, ["apt-get", "update"])
        else:
            core.run(["apt-get", "update", "-qq"], timeout=600)
        code, out, err = core.run(["apt", "list", "--upgradable"], timeout=120)
    elif mgr in ("dnf", "yum"):
        code, out, err = core.run([mgr, "-q", "check-update"], timeout=600)
    elif mgr == "pacman":
        if core.which("checkupdates"):
            code, out, err = core.run(["checkupdates"], timeout=600)
        else:
            code, out, err = core.run(["pacman", "-Qu"], timeout=120)
    else:
        code, out, err = core.run(["zypper", "-q", "list-updates"], timeout=600)
    pkgs = _parse_updates(mgr, out)
    _updates.update(checked=time.time(), packages=pkgs, manager=mgr)
    core.config.set_state("updates", dict(_updates))
    if job:
        job.log("%d updatable packages." % len(pkgs))
    return pkgs


_updates.update(core.config.state("updates") or {})


@router.post("/api/system/updates/check")
def updates_check():
    if not package_manager():
        core.fail("Unsupported package manager not found.")

    def work(job):
        return {"count": len(check_updates(job))}

    job = core.jobs.start("Searching for updates", work, kind="system")
    return {"job": job.id}


@router.post("/api/system/updates/upgrade")
def updates_upgrade():
    return {"job": start_upgrade().id}


def start_upgrade(title="System Update", auto_reboot=False):
    """Package update as background job; auto_reboot: if the update requests a reboot, restart after 1 minute."""
    mgr = package_manager()
    cmds = {
        "apt-get": ["apt-get", "-y", "-o", "Dpkg::Options::=--force-confdef", "-o",
                    "Dpkg::Options::=--force-confold", "upgrade"],
        "dnf": ["dnf", "-y", "upgrade"],
        "yum": ["yum", "-y", "update"],
        "pacman": ["pacman", "-Syu", "--noconfirm"],
        "zypper": ["zypper", "--non-interactive", "update"],
    }
    if mgr not in cmds:
        core.fail("Unsupported package manager not found.")

    def after(job):
        _updates.update(checked=time.time(), packages=[])
        core.config.set_state("updates", dict(_updates))
        if os.path.exists("/var/run/reboot-required"):
            if auto_reboot:
                job.log("Restart required – the machine will restart in 1 minute.")
                core.events.add("warn", "Automatic restart", "After the system update, the machine will restart.", "system")
                core.run(["shutdown", "-r", "+1", "KanOS: automatic restart after update"], timeout=15)
            else:
                job.log("Restart is required for updates to take effect.")
                notify("Restart required", "To apply the system update, restart the device.", "warn",
                       "system", flag="updates")
    return core.jobs.command(title, cmds[mgr], kind="system", after=after)


# ----------------------------------------------------------------- cron

@router.get("/api/system/cron")
def cron_get():
    if not core.which("crontab"):
        core.fail("The crontab is not installed.", 501)
    code, out, err = core.run(["crontab", "-l"], timeout=10)
    if code != 0 and "no crontab" not in (err or "").lower():
        core.fail((err or out).strip())
    return {"content": out if code == 0 else ""}


@router.put("/api/system/cron")
def cron_put(data: dict = Body(...)):
    content = str(data.get("content") or "")
    if content and not content.endswith("\n"):
        content += "\n"
    code, out, err = core.run(["crontab", "-"], input=content, timeout=10)
    if code != 0:
        core.fail("Invalid crontab:" + (err or out).strip())
    return {"ok": True}


# ----------------------------------------------------------------- energy, machine name, timezone

@router.post("/api/system/power")
def power(data: dict = Body(...)):
    action = data.get("action")
    if action not in ("reboot", "poweroff"):
        core.fail("Unknown operation.")
    cmd = (["shutdown", "/r" if action == "reboot" else "/s", "/t", "5", "/c", "KanOS"] if core.IS_WINDOWS
           else ["systemctl", action])
    threading.Thread(target=lambda: (time.sleep(1.5), core.run(cmd, timeout=30)), daemon=True).start()
    return {"ok": True}


HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


@router.post("/api/system/hostname")
def set_hostname(data: dict = Body(...)):
    name = str(data.get("hostname", "")).strip()
    if not HOST_RE.match(name):
        core.fail("Invalid hostname (letters, numbers, hyphens; max. 63 characters).")
    code, out, err = core.run(["hostnamectl", "set-hostname", name], timeout=20)
    if code != 0:
        core.fail((err or out).strip())
    sysinfo._static = None
    return {"ok": True}


@router.get("/api/system/time")
def time_info():
    code, out, _ = core.run(["timedatectl", "show"], timeout=10)
    props = dict(l.split("=", 1) for l in out.splitlines() if "=" in l)
    code, zones, _ = core.run(["timedatectl", "list-timezones"], timeout=10)
    return {"timezone": props.get("Timezone") or core.local_timezone(), "ntp": props.get("NTP") == "yes",
            "synced": props.get("NTPSynchronized") == "yes", "zones": zones.split(), "now": time.time()}


@router.post("/api/system/timezone")
def set_timezone(data: dict = Body(...)):
    tz = str(data.get("timezone", ""))
    if not re.match(r"^[A-Za-z0-9_+\-/]+$", tz):
        core.fail("Invalid timezone.")
    code, out, err = core.run(["timedatectl", "set-timezone", tz], timeout=20)
    if code != 0:
        core.fail((err or out).strip())
    if "ntp" in data:
        core.run(["timedatectl", "set-ntp", "true" if data["ntp"] else "false"], timeout=20)
    return {"ok": True}


# ----------------------------------------------------------------- settings

WALLPAPER = os.path.join(core.DATA_DIR, "wallpaper")
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


@router.get("/api/settings")
def settings_get(request: Request):
    user = core.current_user(request)
    s = core.config.settings
    if user.get("role") != "admin":  # Alert tokens and internal settings are only accessible to the administrator
        s = {k: v for k, v in s.items() if k in ("accent", "wallpaper", "quick_links", "tile_order", "show_hidden", "dashboard", "language",
                                                 "brand_name", "brand_logo")}
        s["file_bookmarks"] = user.get("roots") or []
    return {"settings": s, "username": user.get("username"), "user": user}


LINK_SCHEME_RE = re.compile(r"^([a-z][a-z0-9+.-]{0,19})://", re.I)


def _clean_links(links):
    """Dashboard shortcuts: name, address with a network scheme (no javascript:/data:/file:), optional icon."""
    if not isinstance(links, list) or len(links) > 200:
        core.fail("Invalid list.")
    out = []
    for item in links:
        if not isinstance(item, dict):
            core.fail("Invalid list.")
        name = str(item.get("name", "")).strip()
        url = str(item.get("url", "")).strip()
        ic = str(item.get("icon", "") or "").strip()
        m = LINK_SCHEME_RE.match(url)
        if not 0 < len(name) <= 60 or not m or len(url) > 2000 or len(ic) > 500 \
                or m.group(1).lower() in ("javascript", "data", "vbscript", "file") or any(ord(c) < 32 for c in url + name):
            core.fail("Invalid shortcut: %s" % (name[:60] or url[:60]))
        if any(ord(c) < 32 for c in ic):
            core.fail("Invalid icon: %s" % name[:60])
        out.append({"name": name, "url": url, "icon": ic})
    return out


@router.put("/api/settings")
def settings_put(data: dict = Body(...)):
    patch = {}
    if "language" in data:
        if data["language"] not in ("en", "hu"):
            core.fail("Unsupported language.")
        patch["language"] = data["language"]
    if "accent" in data:
        if not HEX_RE.match(str(data["accent"])):
            core.fail("Invalid color.")
        patch["accent"] = data["accent"]
    if "wallpaper" in data:
        patch["wallpaper"] = str(data["wallpaper"])[:40]
    if "brand_name" in data:
        name = str(data["brand_name"] or "").strip()
        if len(name) > 30 or any(ord(c) < 32 for c in name):
            core.fail("The name can be at most 30 characters.")
        patch["brand_name"] = name
    if "data_root" in data:
        p = str(data["data_root"]).strip()
        if core.IS_WINDOWS:
            p = p.replace("\\", "/")  # D:\Data -> D:/Data (compose host paths use forward slashes)
            import files
            if not re.match(r"^[A-Za-z]:/", p + "/") or "//" in p or any(
                    not files.win_component_ok(c) for c in p[3:].split("/") if c):
                core.fail("The data folder must be an absolute path (e.g. D:/KanOS-Data).")
            patch["data_root"] = (p.rstrip("/") if len(p.rstrip("/")) > 2 else p[:2] + "/")
        else:
            if not p.startswith("/") or any(c in p for c in "\"\\\n"):
                core.fail("The data app absolute path should be.")
            patch["data_root"] = p.rstrip("/") or "/"
    if "show_hidden" in data:
        patch["show_hidden"] = bool(data["show_hidden"])
    if "ping_target" in data:
        t = str(data["ping_target"] or "").strip()
        if not sysinfo.HOST_RE.match(t):
            core.fail("Invalid ping target (IP address or hostname, e.g., 8.8.8.8).")
        patch["ping_target"] = t
    if "tile_order" in data:  # Order of Overview tiles (rearranged by dragging)
        order = data["tile_order"]
        if not isinstance(order, list) or len(order) > 500 or not all(isinstance(x, str) and 0 < len(x) <= 300 for x in order):
            core.fail("Invalid tile order.")
        patch["tile_order"] = list(dict.fromkeys(order))
    if "quick_links" in data:
        patch["quick_links"] = _clean_links(data["quick_links"])
        _prune_icons(patch["quick_links"])
    if "file_bookmarks" in data:
        marks = data["file_bookmarks"]
        if not isinstance(marks, list) or len(marks) > 200 or not all(
                isinstance(p, str) and 0 < len(p) <= 1000 and "\n" not in p
                and (p.startswith("/") or (core.IS_WINDOWS and re.match(r"^[A-Za-z]:[/\\]", p))) for p in marks):
            core.fail("Invalid list.")
        patch["file_bookmarks"] = list(dict.fromkeys(marks))
    if "alerts" in data and isinstance(data["alerts"], dict):
        a = data["alerts"]
        clean = {}
        for k in ("enabled", "boot", "updates", "backups", "internet", "security"):
            if k in a:
                clean[k] = bool(a[k])
        if "type" in a:
            if a["type"] not in ("ntfy", "discord", "telegram", "webhook"):
                core.fail("Unknown notification type.")
            clean["type"] = a["type"]
        for k in ("url", "telegram_token", "telegram_chat"):
            if k in a:
                clean[k] = str(a[k] or "").strip()[:500]
        if clean.get("url") and not clean["url"].startswith(("http://", "https://")):
            core.fail("The webhook URL must start with http:// or https://.")
        for k in ("cpu", "ram", "disk", "temp"):
            if k in a:
                try:
                    clean[k] = max(1, min(int(a[k]), 150))
                except (TypeError, ValueError):
                    core.fail("Invalid threshold value.")
        patch["alerts"] = clean
    if isinstance(data.get("dashboard"), dict):
        patch["dashboard"] = {k: bool(v) for k, v in data["dashboard"].items() if k in core.DEFAULT_SETTINGS["dashboard"]}
    if isinstance(data.get("automation"), dict):
        a = data["automation"]
        clean = {k: bool(a[k]) for k in ("update_check", "system_updates", "system_reboot", "app_updates", "repo_updates", "docker_prune",
                                         "firewall_sync") if k in a}
        if "trash_days" in a:
            try:
                clean["trash_days"] = max(0, min(int(a["trash_days"]), 3650))
            except (TypeError, ValueError):
                core.fail("Invalid number of days.")
        patch["automation"] = clean
    return {"settings": core.config.update_settings(patch)}


@router.put("/api/settings/wallpaper")
async def wallpaper_upload(request: Request):
    ctype = request.headers.get("content-type", "")
    if not ctype.startswith("image/"):
        core.fail("Only image files can be uploaded.")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > 20 * 1024 * 1024:
            core.fail("The image is too large (max. 20 MB).", 413)
    with open(WALLPAPER, "wb") as f:
        f.write(data)
    with open(WALLPAPER + ".type", "w") as f:
        f.write(ctype.split(";")[0])
    core.config.update_settings({"wallpaper": "custom:%d" % int(time.time())})
    return {"ok": True}


LOGO = os.path.join(core.DATA_DIR, "logo")
# Own logo: raster images only, recognised by their first bytes (an SVG could carry scripts)
LOGO_TYPES = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF87a", "image/gif"),
              (b"GIF89a", "image/gif"))


def _logo_type(data):
    for magic, mime in LOGO_TYPES:
        if data.startswith(magic):
            return mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


@router.put("/api/settings/logo")
async def logo_upload(request: Request):
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > 1024 * 1024:
            core.fail("The logo is too large (max. 1 MB).", 413)
    mime = _logo_type(bytes(data[:16]))
    if not mime:
        core.fail("The logo must be a PNG, JPEG, WebP or GIF image.")
    tmp = LOGO + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, LOGO)
    with open(LOGO + ".type", "w") as f:
        f.write(mime)
    core.config.update_settings({"brand_logo": "custom:%d" % int(time.time())})
    return {"ok": True, "settings": core.config.settings}


@router.delete("/api/settings/logo")
def logo_reset():
    for f in (LOGO, LOGO + ".type"):
        try:
            os.remove(f)
        except OSError:
            pass
    core.config.update_settings({"brand_logo": ""})
    return {"ok": True, "settings": core.config.settings}


@router.get("/api/settings/logo")
def logo_get():
    if not os.path.exists(LOGO):
        core.fail("No own logo.", 404)
    try:
        with open(LOGO + ".type") as f:
            mime = f.read().strip()
    except OSError:
        mime = ""
    if mime not in {m for _b, m in LOGO_TYPES} | {"image/webp"}:
        mime = "application/octet-stream"
    return FileResponse(LOGO, media_type=mime, headers={"Cache-Control": "public, max-age=86400",
                                                         "Content-Security-Policy": "default-src 'none'; sandbox"})


ICONS_DIR = os.path.join(core.DATA_DIR, "icons")
ICON_ID_RE = re.compile(r"^[a-f0-9]{16}$")


def _prune_icons(links):
    """Uploaded shortcut icons no longer used by any shortcut are deleted (fresh uploads are kept for an hour,
    the dialog may still be open)."""
    used = {str(link.get("icon", ""))[7:] for link in links if str(link.get("icon", "")).startswith("upload:")}
    try:
        names = os.listdir(ICONS_DIR)
    except OSError:
        return
    for n in names:
        base = n.split(".")[0]
        p = os.path.join(ICONS_DIR, n)
        try:
            if base not in used and time.time() - os.path.getmtime(p) > 3600:
                os.remove(p)
        except OSError:
            pass


@router.put("/api/settings/icon")
async def icon_upload(request: Request):
    """Own icon for a shortcut: raster image checked by its content (no SVG), max. 1 MB."""
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > 1024 * 1024:
            core.fail("The icon is too large (max. 1 MB).", 413)
    mime = _logo_type(bytes(data[:16]))
    if not mime:
        core.fail("The icon must be a PNG, JPEG, WebP or GIF image.")
    os.makedirs(ICONS_DIR, exist_ok=True)
    iid = secrets.token_hex(8)
    with open(os.path.join(ICONS_DIR, iid), "wb") as f:
        f.write(data)
    with open(os.path.join(ICONS_DIR, iid + ".type"), "w") as f:
        f.write(mime)
    return {"icon": "upload:" + iid}


@router.get("/api/icons/{iid}")
def icon_get(iid: str):
    if not ICON_ID_RE.match(iid):
        core.fail("Not found.", 404)
    path = os.path.join(ICONS_DIR, iid)
    if not os.path.isfile(path):
        core.fail("Not found.", 404)
    try:
        with open(path + ".type") as f:
            mime = f.read().strip()
    except OSError:
        mime = ""
    if mime not in {m for _b, m in LOGO_TYPES} | {"image/webp"}:
        mime = "application/octet-stream"
    return FileResponse(path, media_type=mime, headers={"Cache-Control": "private, max-age=604800, immutable",
                                                         "Content-Security-Policy": "default-src 'none'; sandbox"})


@router.get("/api/settings/wallpaper")
def wallpaper_get():
    if not os.path.exists(WALLPAPER):
        core.fail("No custom background image.", 404)
    try:
        with open(WALLPAPER + ".type") as f:
            mime = f.read().strip()
    except OSError:
        mime = "image/jpeg"
    if not mime.startswith("image/") or "svg" in mime:
        mime = "application/octet-stream"
    return FileResponse(WALLPAPER, media_type=mime, headers={"Cache-Control": "private, max-age=86400"})


# notifications

def send_notification(title, message, cfg=None):
    a = cfg or core.config.settings["alerts"]
    host = socket.gethostname()
    text = "[%s] %s\n%s" % (host, title, message)
    typ = a.get("type")
    headers = {"User-Agent": "KanOS/%s" % core.VERSION}
    if typ == "telegram":
        if not a.get("telegram_token") or not a.get("telegram_chat"):
            raise ValueError("Missing Telegram bot token or chat ID.")
        url = "https://api.telegram.org/bot%s/sendMessage" % a["telegram_token"]
        body = json.dumps({"chat_id": a["telegram_chat"], "text": text}).encode()
        headers["Content-Type"] = "application/json"
    else:
        url = a.get("url") or ""
        if not url.startswith(("http://", "https://")):
            raise ValueError("Missing or invalid URL.")
        if typ == "ntfy":
            body = text.encode("utf-8")
            headers["Content-Type"] = "text/plain; charset=utf-8"
        elif typ == "discord":
            body = json.dumps({"content": text[:1900]}).encode()
            headers["Content-Type"] = "application/json"
        else:
            body = json.dumps({"host": host, "title": title, "message": message, "time": int(time.time())}).encode()
            headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=12) as r:
        r.read(1000)


@router.post("/api/settings/alerts/test")
def alerts_test(data: dict = Body(default={})):
    cfg = dict(core.config.settings["alerts"])
    cfg.update({k: v for k, v in (data or {}).items() if k in cfg})
    try:
        send_notification("Test notification", "KanOS notifications are working. ✅", cfg)
    except Exception as e:
        core.fail("Send failed: %s" % e, 502)
    return {"ok": True}


def notify(title, message, level="warn", kind="alert", flag=None):
    """Event logging and, if enabled, sending external notifications (on a background thread)."""
    core.events.add(level, title, message, kind)
    a = core.config.settings["alerts"]
    if not a.get("enabled") or (flag and not a.get(flag, True)) or core.SELFTEST:
        return

    def send():
        try:
            send_notification(title, message)
        except Exception as e:
            core.events.add("err", "Failed to send notification", str(e), "alert")
    threading.Thread(target=send, daemon=True).start()


class AlertWorker(threading.Thread):
    COOLDOWN = 6 * 3600

    def __init__(self):
        super().__init__(daemon=True, name="alerts")
        self.sent = {}
        self.net_down_since = None

    def _internet_check(self):
        """5 minutes of complete package loss = outage; during recovery, we also indicate the duration of the
        outage."""
        with sysinfo.pinger.lock:
            pts = list(sysinfo.pinger.points)[-60:]
        if len(pts) < 60:
            return
        target = sysinfo.pinger.target
        if all(p["ms"] is None for p in pts):
            if self.net_down_since is None:
                self.net_down_since = pts[0]["t"]
                notify("Megszakadt az internetkapcsolat", "The %s has not responded to a ping in 5 minutes." % target,
                       "err", "network", flag="internet")
        elif self.net_down_since is not None and pts[-1]["ms"] is not None:
            mins = (time.time() - self.net_down_since) / 60.0
            self.net_down_since = None
            notify("Internet connection restored", "The outage lasted approximately %.0f minutes." % mins, "ok", "network",
                   flag="internet")

    def _notify(self, key, title, message):
        if time.time() - self.sent.get(key, 0) < self.COOLDOWN:
            return
        self.sent[key] = time.time()
        notify(title, message, "warn", "alert")

    def _boot_check(self):
        a = core.config.settings["alerts"]
        marker = os.path.join(core.DATA_DIR, "last_boot")
        boot = str(int(psutil.boot_time()))
        try:
            with open(marker) as f:
                last = f.read().strip()
        except OSError:
            last = ""
        if last != boot:
            with open(marker, "w") as f:
                f.write(boot)
            if last:
                if a.get("boot"):
                    notify("Szerver elindult", "The server has restarted and is available.", "info", "system")
                else:
                    core.events.add("info", "Szerver elindult", "", "system")

    def run(self):
        time.sleep(20)
        try:
            self._boot_check()
        except Exception as e:
            print("Boot check error:", e)
        while True:
            try:
                self.check()
            except Exception as e:
                print("Alert verification error:", e)
            time.sleep(60)

    def check(self):
        a = core.config.settings["alerts"]
        self._internet_check()
        with sysinfo.collector.lock:
            recent = [p for p in sysinfo.collector.short if p["t"] > time.time() - 300]
        if len(recent) >= 30:
            cpu = sum(p["cpu"] for p in recent) / len(recent)
            mem = sum(p["mem"] for p in recent) / len(recent)
            temps = [p["temp"] for p in recent if p.get("temp") is not None]
            if cpu >= a["cpu"]:
                self._notify("cpu", "High CPU load", "Last 5 minutes average: %.0f%" % cpu)
            if mem >= a["ram"]:
                self._notify("ram", "Low free memory", "Memory usage: %.0f%%" % mem)
            if temps and max(temps) >= a["temp"]:
                self._notify("temp", "High CPU temperature", "Temperature: %.0f °C" % max(temps))
        for d in sysinfo.disks_summary():
            if d["percent"] >= a["disk"]:
                self._notify("disk:" + d["mountpoint"], "Disk full",
                             "%s (%s): %.0f%% foglalt" % (d["mountpoint"], d["device"], d["percent"]))


alert_worker = AlertWorker()


# ----------------------------------------------------------------- KanOS update from the interface

UPDATE_DIR = os.path.join(core.DATA_DIR, "update")
UPDATE_LOG = os.path.join(UPDATE_DIR, "last.log")
INSTALLER_NAME = "kanos-installer.sh"
INSTALLER_NAMES = (INSTALLER_NAME, "lapios-installer.sh")  # releases also carry the former name


def _trusted_user(pw):
    """root or any administrator (sudo/wheel/admin group) user."""
    import grp
    if pw.pw_uid == 0:
        return True
    for name in ("sudo", "wheel", "admin"):
        try:
            g = grp.getgrnam(name)
        except KeyError:
            continue
        if pw.pw_name in g.gr_mem or pw.pw_gid == g.gr_gid:
            return True
    return False


def _trusted_owner(st):
    """The installer will run as root: we accept only files owned by a trusted user and that cannot be written to
    by others (group writing is only accepted if all members of the group are trusted – e.g., in Ubuntu, the
    user's own group, which is copied to the file with 664 permissions using scp)."""
    if not core.IS_LINUX:
        return "?"
    if st.st_mode & 0o002:
        return None
    try:
        import grp
        import pwd
        owner = pwd.getpwuid(st.st_uid)
        if not _trusted_user(owner):
            return None
        if st.st_mode & 0o020:
            members = set(grp.getgrgid(st.st_gid).gr_mem)
            members |= {p.pw_name for p in pwd.getpwall() if p.pw_gid == st.st_gid}
            if not all(_trusted_user(pwd.getpwnam(m)) for m in members):
                return None
        return owner.pw_name
    except (ImportError, KeyError):
        return None


def _installer_info(path):
    """Valid KanOS installer (version, size, time, owner, SHA-256), otherwise None."""
    try:
        st = os.stat(path)
        if not 10000 < st.st_size < 50 * 1024 * 1024:
            return None
        owner = _trusted_owner(st)
        if not owner:
            return None
        with open(path, "rb") as f:
            data = f.read()
        head = data[:600]
        if not head.startswith(b"#!/usr/bin/env bash") or b"\n__KANOS_PAYLOAD_BELOW__\n" not in data:
            return None
        m = re.search(rb"# KanOS ([0-9][0-9A-Za-z.\-]*)", head)
        return {"path": path, "version": m.group(1).decode() if m else "?", "size": st.st_size, "mtime": st.st_mtime,
                "owner": owner, "sha256": hashlib.sha256(data).hexdigest()}
    except OSError:
        return None


def _candidates():
    import glob
    paths = [os.path.join(UPDATE_DIR, INSTALLER_NAME)]
    for n in INSTALLER_NAMES:
        paths += ["/root/" + n] + sorted(glob.glob("/home/*/" + n))
    out = []
    for p in paths:
        info = _installer_info(p)
        if info:
            out.append(info)
    return sorted(out, key=lambda i: -i["mtime"])


@router.get("/api/system/kanos-update")
def kanos_update_status():
    log = ""
    try:
        with open(UPDATE_LOG, encoding="utf-8", errors="replace") as f:
            log = core.strip_ansi(f.read()[-20000:])
    except OSError:
        pass
    return {"current": core.VERSION, "candidates": _candidates(), "log": log, "port": current_port(),
            "last": core.config.state("kanos_update"), "supported": bool(core.which("systemd-run"))}


def current_port():
    try:
        return int(os.environ.get("KANOS_PORT", "80"))
    except ValueError:
        return 80


def _port_arg(data):
    """Optional port change with (re)installation – the installer will rewrite the service and open it on the
    firewall."""
    if data.get("port") in (None, ""):
        return []
    try:
        port = int(data["port"])
    except (TypeError, ValueError):
        port = 0
    if not 1 <= port <= 65535:
        core.fail("Invalid port (1–65535).")
    if port != current_port():
        import sysinfo
        if port in sysinfo.listening_ports():
            core.fail("The %d port is already in use on this machine – choose another one, or stop the process using it." % port, 409)
    return ["--setenv=KANOS_PORT=%d" % port]


@router.put("/api/system/kanos-update/upload")
async def kanos_update_upload(request: Request):
    os.makedirs(UPDATE_DIR, mode=0o700, exist_ok=True)
    tmp = os.path.join(UPDATE_DIR, INSTALLER_NAME + ".part")
    size = 0
    with open(tmp, "wb") as f:
        async for chunk in request.stream():
            size += len(chunk)
            if size > 50 * 1024 * 1024:
                f.close()
                os.remove(tmp)
                core.fail("The file is too large.", 413)
            f.write(chunk)
    if not _installer_info(tmp):
        os.remove(tmp)
        core.fail("This is not KanOS installer (kanos-installer.sh).")
    final = os.path.join(UPDATE_DIR, INSTALLER_NAME)
    os.replace(tmp, final)
    os.chmod(final, 0o600)
    return _installer_info(final)


@router.post("/api/system/kanos-update/run")
def kanos_update_run(data: dict = Body(...)):
    if not core.IS_LINUX or not core.which("systemd-run"):
        core.fail("Updating requires systemd.")
    path = str(data.get("path") or "")
    if path not in {c["path"] for c in _candidates()}:
        core.fail("The installer cannot be found or is invalid.", 404)
    port_env = _port_arg(data)  # before everything else: nothing starts on an invalid port
    os.makedirs(UPDATE_DIR, mode=0o700, exist_ok=True)
    # running a self (root-owned) copy, while no one can replace the file
    run_copy = os.path.join(UPDATE_DIR, "run-installer.sh")
    shutil.copyfile(path, run_copy)
    os.chmod(run_copy, 0o700)
    info = _installer_info(run_copy)
    if not info:
        core.fail("Installer verification failed.")
    core.config.set_state("kanos_update", {"from": core.VERSION, "to": info["version"], "started": time.time()})
    core.events.add("info", "KanOS update started", "%s → %s" % (core.VERSION, info["version"]), "system")
    # runs in a separate systemd unit, so KanOS restarts do not interrupt it
    unit = "kanos-update-%d" % int(time.time())
    code, out, err = core.run(["systemd-run", "--unit", unit, "--collect", "--description", "KanOS update",
                               "--setenv=INSTALL_DOCKER=0"] + port_env + ["/bin/bash", "-c",
                               "bash %s > %s 2>&1" % (run_copy, UPDATE_LOG)], timeout=30)
    if code != 0:
        core.fail("The update cannot be initiated: %s" % (err or out).strip())
    return {"ok": True, "version": info["version"], "unit": unit}


# ----------------------------------------------------------------- status check (diagnostics)

def _sshd_config():
    if not core.which("sshd"):
        return {}
    code, out, _ = core.run(["sshd", "-T"], timeout=10)
    if code != 0:
        return {}
    return {k.lower(): v.strip().lower() for k, _, v in (l.partition(" ") for l in out.splitlines()) if k}


def security_checks():
    """Security checks: (name, status, details, fix)."""
    out = []
    if not core.IS_LINUX:
        return out
    import firewall
    if core.which("ufw"):
        active = firewall.ufw_active()
        out.append(("Firewall (UFW)", "ok" if active else "warn", "bekapcsolva" if active else "kikapcsolva",
                    "" if active else "Network → Firewall → Enable"))
    else:
        out.append(("Firewall (UFW)", "warn", "not installed", "Network → Firewall → Installation"))
    ssh = _sshd_config()
    if ssh:
        root = ssh.get("permitrootlogin", "")
        pw = ssh.get("passwordauthentication", "") == "yes"
        if root == "yes":
            out.append(("SSH root login", "err" if pw else "warn",
                        "Enter with the root password on SSH" if pw else "the root can log in via SSH (with a key)",
                        "/etc/ssh/sshd_config: PermitRootLogin no, then sudo systemctl restart ssh"))
        else:
            out.append(("SSH root login", "ok", "tiltva" if root == "no" else "only with key (%s)" % root))
        out.append(("SSH password login", "warn" if pw else "ok",
                    "enabled – key-based login is more secure" if pw else "disabled (only key)",
                    "SSH key setup after: PasswordAuthentication no" if pw else ""))
    if os.path.exists("/etc/debian_version"):
        auto = False
        try:
            for f in ("/etc/apt/apt.conf.d/20auto-upgrades", "/etc/apt/apt.conf.d/10periodic"):
                if os.path.exists(f) and re.search(r'Unattended-Upgrade\s+"1"', open(f).read()):
                    auto = True
        except OSError:
            pass
        out.append(("Automatic security updates", "ok" if auto else "warn",
                    "bekapcsolva (unattended-upgrades)" if auto else "kikapcsolva",
                    "" if auto else "sudo apt install unattended-upgrades && sudo dpkg-reconfigure -plow unattended-upgrades"))
    if 2375 in sysinfo.listening_ports():
        out.append(("Remote Docker access", "err", "The Docker API is open without encryption (port 2375) – "
                    "Anyone can be root on this machine via this.", "Remove the -H tcp://… setting from the Docker service"))
    try:
        import dock
        cl = dock.client(required=False)
        if cl:
            priv = sorted(c.name for c in cl.containers.list() if (c.attrs.get("HostConfig") or {}).get("Privileged"))
            out.append(("Privileged containers", "ok" if not priv else "warn",
                        "none" if not priv else ", ".join(priv[:8]) + " – these have full access to the machine",
                        "" if not priv else "Only a trusted application should run in privileged mode"))
    except Exception:
        pass
    host = os.environ.get("KANOS_HOST", "0.0.0.0")
    out.append(("KanOS contact information", "ok", "Network is in use (%s) – do not forward any ports to it from the router; remote "
                "use VPN for access (Tailscale/WireGuard)" % host))
    return out


def _windows_checks(add, st):
    """What most often keeps the applications from working or from being reached on a Windows computer."""
    import windocker
    if st.get("os_type") == "windows":
        add("Docker containers", "err", "Docker Desktop runs Windows containers, the app store needs Linux containers",
            "Docker Desktop tray icon → Switch to Linux containers")
    if windocker.firewall_blocks_docker():
        add("Windows Firewall", "err", "a rule blocks Docker – the applications cannot be reached from other devices",
            "Windows Defender Firewall → Allowed apps → com.docker.backend.exe")
    code, out, _e = core.run([windocker._powershell(), "-NoProfile", "-NonInteractive", "-Command",
                              "Get-NetConnectionProfile | ForEach-Object { [int]$_.NetworkCategory }"], timeout=30)
    if code == 0 and out.strip():
        public = set(out.split()) == {"0"}
        add("Network profile", "warn" if public else "ok",
            "public – other devices cannot open KanOS and the applications" if public else "private or domain network",
            "Windows Settings → Network → your connection → Private network" if public else "")


@router.get("/api/system/diagnostics")
def diagnostics():
    import platform
    import shutil as _sh
    import dock
    checks = []

    def add(name, status, detail="", fix=""):
        checks.append({"name": name, "status": status, "detail": detail, "fix": fix})

    add("KanOS version", "ok", "%s (Python %s)" % (core.VERSION, platform.python_version()))
    if core.IS_LINUX or core.IS_WINDOWS:
        add("Root privileges" if core.IS_LINUX else "Administrator rights", "ok" if core.is_root() else "err",
            ("the service runs as root" if core.IS_LINUX else "KanOS runs as SYSTEM") if core.is_root() else "missing – many functions will not work",
            "" if core.is_root() else ("reinstall KanOS (it runs as SYSTEM)" if core.IS_WINDOWS else "sudo systemctl restart kanos"))
    if core.IS_LINUX:
        add("systemd", "ok" if core.which("systemctl") else "warn", "available" if core.which("systemctl") else "not found")
    st = dock.docker_status()
    if not st["installed"]:
        add("Docker", "warn", "not installed – required for the app store", "Docker page → Docker installation")
        if st.get("error"):
            add("Docker", "err", st["error"])
    elif not st["running"]:
        add("Docker", "err", "installed but not running", "Docker page → Start Docker" if core.IS_WINDOWS else "sudo systemctl start docker")
    else:
        add("Docker", "ok", "%s · %s/%s containers running" % (st.get("version"), st.get("running_containers", 0),
                                                         st.get("containers", 0)))
        add("Docker Compose", "ok" if st["compose"] else "err", "available" if st["compose"] else "missing",
            "" if st["compose"] else ("Update Docker Desktop" if core.IS_WINDOWS else "apt install docker-compose-plugin"))
    if core.IS_WINDOWS:
        _windows_checks(add, st)
    try:
        u = _sh.disk_usage("/" if core.IS_LINUX else core.DATA_DIR)
        pct = u.used / float(u.total) * 100
        add("System disk", "ok" if pct < 85 else "warn" if pct < 95 else "err",
            "%.0f%% used, %.1f GB free" % (pct, u.free / 1e9), "" if pct < 85 else "Docker cleanup, trash emptying")
    except OSError:
        pass
    vm = psutil.virtual_memory()
    add("Memory", "ok" if vm.percent < 90 else "warn", "%.0f%% used, %.1f GB free" % (vm.percent, vm.available / 1e9))
    root = core.config.settings.get("data_root") or "/DATA"
    add("Data folder", "ok" if os.path.isdir(root) else "warn", root + (" exists" if os.path.isdir(root) else " does not exist"),
        "" if os.path.isdir(root) else "On first app installation, it automatically creates")
    vendor = os.path.join(core.WEB_DIR, "vendor", "xterm.js")
    add("Terminal component", "ok" if os.path.exists(vendor) else "warn",
        "installed locally" if os.path.exists(vendor) else "Loading from CDN (requires internet connection)", "")
    if core.IS_LINUX:
        add("SMART devices", "ok" if core.which("smartctl") else "warn",
        "smartmontools installed" if core.which("smartctl") else "the disk status is not visible", "apt install smartmontools")
    if core.IS_LINUX and core.which("systemctl"):
        code, out, _ = core.run(["systemctl", "--failed", "--no-legend", "--plain", "--type=service"], timeout=15)
        failed = [l.split()[0] for l in out.splitlines() if l.strip()]
        add("Invalid services", "ok" if not failed else "warn",
            "none" if not failed else ", ".join(failed[:6]), "" if not failed else "Services page → Invalid filter")
        code, out, _ = core.run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"], timeout=10)
        if code == 0:
            add("Time sync", "ok" if out.strip() == "yes" else "warn",
                "synchronized" if out.strip() == "yes" else "not synchronized", "System → Time → Enable NTP")
    add("Restart", "warn" if os.path.exists("/var/run/reboot-required") else "ok",
        "updates required" if os.path.exists("/var/run/reboot-required") else "not required")
    if _updates.get("checked"):
        n = len(_updates.get("packages") or [])
        add("System Updates", "ok" if n == 0 else "warn", "up-to-date" if n == 0 else "%d packages can be updated" % n,
            "" if n == 0 else "System → All Installation")
    no_2fa = sorted(n for n, u in core.users().items() if u.get("role") == "admin" and not u.get("totp"))
    add("Two-Factor Authentication", "ok" if not no_2fa else "warn",
        "enabled in all administrator accounts" if not no_2fa else "not enabled: " + ", ".join(no_2fa),
        "" if not no_2fa else "Settings → Account & Security → Two-Step Verification")
    for c in security_checks():
        add(*c)
    if not core.config.data.get("backups"):
        add("backup", "warn", "backup not configured", "Backups page → New backup")
    else:
        bad = [b["name"] for b in core.config.data["backups"] if b.get("last_status") == "error"]
        add("backup", "ok" if not bad else "err", "OK" if not bad else "failed: " + ", ".join(bad))
    return {"checks": checks}
