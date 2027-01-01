"""Update from the GitHub releases with one click (Linux: KanOS-Linux, Windows: KanOS-Windows).

The latest release is read from the GitHub API. Before anything is run, the package must carry a valid Ed25519
signature made with the project's release key (the private key never goes to GitHub, so a taken-over GitHub account
cannot ship a working update), and it must be newer than the running version. The installer then runs in
quick-update mode outside the KanOS service (Linux: a transient systemd unit, Windows: a one-off SYSTEM task), so it
survives the restart of KanOS.
"""
import json
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.request
import zipfile
from xml.sax.saxutils import escape as xml_escape

from fastapi import APIRouter

import core

router = APIRouter()

# The second one is the address of the repository before the project was renamed
REPOS = ("Lapi17/KanOS-Windows", "Lapi17/LapiOS-Windows") if core.IS_WINDOWS else ("Lapi17/KanOS-Linux", "Lapi17/LapiOS-Linux")
API_LATEST = "https://api.github.com/repos/%s/releases/latest"
# Public half of the release signing key (Ed25519, raw 32 bytes)
RELEASE_PUBLIC_KEY = "52a614b43ebb128caeb994fb721d162e269fc78e36167a5baff91d17fc17cb15"
ALLOWED_HOSTS = ("github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com")
MAX_SIZE = 50 * 1024 * 1024
UPDATE_DIR = os.path.join(core.DATA_DIR, "update")
LOG = os.path.join(UPDATE_DIR, "last.log")
TASK = "KanOS-Update"


def asset_name(version):
    return ("KanOS-Windows-%s.zip" if core.IS_WINDOWS else "kanos-installer-%s.sh") % version
VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")

_cache = {"t": 0.0, "data": None}
_lock = threading.Lock()


def _supported():
    if not (core.IS_WINDOWS or (core.IS_LINUX and core.which("systemd-run"))):
        core.fail("Updating from GitHub needs Windows or Linux with systemd.", 501)


def _ver(v):
    m = VERSION_RE.match(str(v or "").strip())
    return tuple(int(x) for x in m.groups()) if m else None


def _get(url, limit, accept="application/octet-stream"):
    host = urllib.request.urlparse(url).hostname or ""
    if not url.startswith("https://") or not (host == "api.github.com" or host in ALLOWED_HOSTS):
        core.fail("Unexpected download address: %s" % host)
    req = urllib.request.Request(url, headers={"User-Agent": "KanOS-Windows-updater", "Accept": accept})
    with urllib.request.urlopen(req, timeout=60) as r:
        final = urllib.request.urlparse(r.geturl()).hostname or ""
        if final != "api.github.com" and final not in ALLOWED_HOSTS:
            core.fail("The download was redirected to an unexpected address: %s" % final)
        data = r.read(limit + 1)
    if len(data) > limit:
        core.fail("The download is too large.")
    return data


def latest(fresh=False):
    with _lock:
        if not fresh and _cache["data"] and time.time() - _cache["t"] < 600:
            return _cache["data"]
    try:
        for repo in REPOS:
            try:
                rel = json.loads(_get(API_LATEST % repo, 2 * 1024 * 1024, "application/vnd.github+json"))
                break
            except urllib.error.HTTPError as e:
                if e.code != 404 or repo == REPOS[-1]:
                    raise
    except urllib.error.HTTPError as e:
        if e.code == 404:
            core.fail("No release has been published on GitHub yet.", 404)
        core.fail("GitHub cannot be reached: %s" % e, 502)
    except Exception as e:
        core.fail("GitHub cannot be reached: %s" % e, 502)
    version = str(rel.get("tag_name") or "").lstrip("v")
    assets = {a.get("name"): a.get("browser_download_url") for a in rel.get("assets") or []}
    name = asset_name(version)
    data = {"version": version, "title": rel.get("name") or "", "notes": (rel.get("body") or "")[:8000],
            "published": rel.get("published_at") or "", "page": rel.get("html_url") or "",
            "zip": assets.get(name), "sig": assets.get(name + ".sig")}
    with _lock:
        _cache.update(t=time.time(), data=data)
    return data


def verify(data, sig):
    """Ed25519 signature of the release package with the project's key."""
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        core.fail("The signature cannot be checked (missing package: cryptography) - reinstall KanOS.")
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(RELEASE_PUBLIC_KEY)).verify(sig, data)
    except (InvalidSignature, ValueError):
        core.fail("The update package is not signed with the KanOS release key - it was not installed.")


def _extract(data, version):
    """The package into UPDATE_DIR/pkg (only SYSTEM and Administrators can write there), every path checked."""
    import io
    top = "KanOS-Windows-%s/" % version
    dest = os.path.join(UPDATE_DIR, "pkg")
    shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(dest)
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for info in zf.infolist():
            name = info.filename
            if not name.startswith(top) or ".." in name.split("/") or "\\" in name or ":" in name:
                core.fail("Unexpected file in the update package: %s" % name[:200])
            rel = name[len(top):]
            if not rel:
                continue
            target = os.path.join(dest, *rel.split("/"))
            if name.endswith("/"):
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
    if not os.path.isfile(os.path.join(dest, "install.ps1")):
        core.fail("The update package has no installer.")
    return dest


@router.get("/api/system/github-update")
def status(fresh: int = 0):
    _supported()
    info = dict(latest(bool(fresh)))
    cur, new = _ver(core.VERSION), _ver(info["version"])
    newer = bool(cur and new and new > cur)
    info.update(current=core.VERSION, newer=newer, available=bool(newer and info["zip"] and info["sig"]))
    try:
        with open(LOG, encoding="utf-8", errors="replace") as f:
            info["log"] = core.strip_ansi(f.read()[-20000:])
    except OSError:
        info["log"] = ""
    info["last"] = core.config.state("github_update")
    return info


@router.post("/api/system/github-update/run")
def run():
    _supported()
    info = latest(True)
    cur, new = _ver(core.VERSION), _ver(info["version"])
    if not (cur and new and new > cur):
        core.fail("No newer version (current: %s, GitHub: %s)." % (core.VERSION, info["version"] or "?"), 409)
    if not info["zip"] or not info["sig"]:
        core.fail("The release has no signed package for this system.")
    data = _get(info["zip"], MAX_SIZE)
    sig = _get(info["sig"], 1024)
    verify(data, sig)
    os.makedirs(UPDATE_DIR, mode=0o700, exist_ok=True)
    if core.IS_LINUX:
        return _run_linux(data, info["version"])
    return _run_windows(_extract(data, info["version"]), info["version"])


def _task_xml(runner):
    """The one-off SYSTEM task. As XML, because the command line of schtasks wants a start date in the format of the
    Windows language (a Hungarian Windows refuses 01/01/2000); it also lets the update run on battery power."""
    args = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%s"' % runner
    return """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>KanOS update</Description></RegistrationInfo>
  <Triggers />
  <Principals><Principal id="Author"><UserId>S-1-5-18</UserId><RunLevel>HighestAvailable</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <ExecutionTimeLimit>PT2H</ExecutionTimeLimit>
  </Settings>
  <Actions Context="Author"><Exec><Command>powershell.exe</Command><Arguments>%s</Arguments></Exec></Actions>
</Task>
""" % xml_escape(args)


def _run_windows(pkg, version):
    runner = os.path.join(UPDATE_DIR, "run-update.ps1")
    with open(runner, "w", encoding="utf-8-sig") as f:  # with BOM: PowerShell 5.1 reads it as UTF-8
        f.write("$env:SKIP_SELFTEST = '1'\n& '%s' *> '%s'\n" % (os.path.join(pkg, "install.ps1").replace("'", "''"),
                                                             LOG.replace("'", "''")))
    xml = os.path.join(UPDATE_DIR, "update-task.xml")
    with open(xml, "w", encoding="utf-16") as f:
        f.write(_task_xml(runner))
    code, out, err = core.run(["schtasks", "/Create", "/F", "/TN", TASK, "/XML", xml], timeout=30)
    if code != 0:
        core.fail("The update task could not be created: %s" % (err or out).strip()[:300])
    core.config.set_state("github_update", {"from": core.VERSION, "to": version, "started": time.time()})
    core.events.add("info", "KanOS update started", "%s -> %s" % (core.VERSION, version), "system")
    code, out, err = core.run(["schtasks", "/Run", "/TN", TASK], timeout=30)
    if code != 0:
        core.fail("The update could not be started: %s" % (err or out).strip()[:300])
    return {"ok": True, "version": version}


def _run_linux(data, version):
    """The signed installer is written next to the data (root-only folder) and run as a transient systemd unit."""
    path = os.path.join(UPDATE_DIR, "github-installer.sh")
    tmp = path + ".part"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o700)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, path)
    core.config.set_state("github_update", {"from": core.VERSION, "to": version, "started": time.time()})
    core.events.add("info", "KanOS update started", "%s -> %s" % (core.VERSION, version), "system")
    unit = "kanos-update-%d" % int(time.time())
    code, out, err = core.run(["systemd-run", "--unit", unit, "--collect", "--description", "KanOS update",
                               "--setenv=INSTALL_DOCKER=0", "--setenv=SKIP_SELFTEST=1",
                               "/bin/bash", "-c", "bash %s > %s 2>&1" % (path, LOG)], timeout=30)
    if code != 0:
        core.fail("The update cannot be started: %s" % (err or out).strip()[:300])
    return {"ok": True, "version": version}
