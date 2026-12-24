"""Mounting cloud storage (Google Drive, OneDrive, Dropbox, WebDAV, SFTP, S3 …) with rclone. Remote storage is
located in the LapiOS own rclone configuration (DATA_DIR/rclone.conf), each one with its own systemd service
(lapios-cloud-<name>) connected to the /mnt/cloud/<name> directory. For OAuth-based providers, the `rclone
authorize` command running on the server performs the login: the browser would end up at 127.0.0.1:53682, which
the user copies, and we forward it."""
import base64
import configparser
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from fastapi import APIRouter, Body

import core

router = APIRouter()

CONF = os.path.join(core.DATA_DIR, "rclone.conf")
MOUNT_ROOT = os.environ.get("LAPIOS_CLOUD_ROOT") or "/mnt/cloud"
CACHE_DIR = "/var/cache/lapios-rclone"
UNIT_PREFIX = "lapios-cloud-"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$|^\[?[0-9a-fA-F:]+\]?$")
AUTH_PORT = 53682

# fields: (key, label, type, default_value, required); the "pass" type is stored with rclone obscure
PROVIDERS = {
    "drive": {"label": "Google Drive", "icon": "google-drive", "oauth": True, "extra": {"scope": "drive"}},
    "onedrive": {"label": "Microsoft OneDrive", "icon": "microsoft-onedrive", "oauth": True},
    "dropbox": {"label": "Dropbox", "icon": "dropbox", "oauth": True},
    "pcloud": {"label": "pCloud", "icon": "pcloud", "oauth": True},
    "box": {"label": "Box", "icon": "box", "oauth": True},
    "mega": {"label": "MEGA", "icon": "mega-nz", "fields": [
        ("user", "Email address", "text", "", True), ("pass", "Password", "pass", "", True)]},
    "webdav": {"label": "WebDAV / Nextcloud / ownCloud", "icon": "nextcloud", "fields": [
        ("url", "Title (e.g. https://felho.example.com/remote.php/dav/files/NAME)", "url", "", True),
        ("vendor", "Server type", "select:nextcloud=Nextcloud,owncloud=ownCloud,sharepoint=SharePoint,other=Other WebDAV", "nextcloud", True),
        ("user", "Username", "text", "", False), ("pass", "Password / application password", "pass", "", False)]},
    "sftp": {"label": "SFTP (SSH)", "icon": "ssh", "fields": [
        ("host", "Server", "host", "", True), ("port", "Port", "port", "22", True),
        ("user", "Username", "text", "", True), ("pass", "Password", "pass", "", True)]},
    "ftp": {"label": "FTP / FTPS", "icon": "ftp", "fields": [
        ("host", "Server", "host", "", True), ("port", "Port", "port", "21", True),
        ("user", "Username", "text", "", True), ("pass", "Password", "pass", "", True),
        ("explicit_tls", "Encryption (FTPS – explicit TLS)", "bool", "false", False)]},
    "s3": {"label": "S3 kompatibilis (Amazon, Backblaze, Wasabi, Cloudflare R2, MinIO)", "icon": "amazon-s3", "fields": [
        ("provider", "Provider", "select:AWS=Amazon S3,Cloudflare=Cloudflare R2,Wasabi=Wasabi,Minio=MinIO,Other=Other (e.g. Backblaze B2)", "AWS", True),
        ("access_key_id", "Access Key ID", "text", "", True),
        ("secret_access_key", "Titkos kulcs (Secret Access Key)", "secret", "", True),
        ("region", "Region (e.g., eu-central-1, R2: auto)", "text", "", False),
        ("endpoint", "Endpoint (can be left empty on Amazon)", "url", "", False)]},
}


def rclone():
    return core.which("rclone")


def _load():
    cp = configparser.RawConfigParser()
    cp.optionxform = str
    try:
        cp.read(CONF, encoding="utf-8")
    except configparser.Error:
        pass
    return cp


def _save(cp):
    os.makedirs(os.path.dirname(CONF), exist_ok=True)
    tmp = CONF + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        cp.write(f)
    os.replace(tmp, CONF)


def _unit(name):
    return UNIT_PREFIX + name + ".service"


def _unit_path(name):
    return os.path.join("/etc/systemd/system", _unit(name))


def mountpoint(name):
    return os.path.join(MOUNT_ROOT, name)


def _clean(v):
    v = str(v if v is not None else "").strip()
    if any(c in v for c in "\r\n"):
        core.fail("Fields cannot contain line breaks.")
    return v


def _obscure(value):
    code, out, err = core.run([rclone(), "obscure", "-"], timeout=15, input=value + "\n")
    if code != 0 or not out.strip():
        core.fail("Password encryption failed: %s" % (err or out).strip())
    return out.strip()


def _section_from_fields(ptype, data):
    prov = PROVIDERS[ptype]
    sec = {"type": ptype}
    for key, label, ftype, default, required in prov["fields"]:
        v = _clean(data.get(key, default))
        if ftype == "bool":
            v = "true" if v in ("true", "1", "on", "True") or data.get(key) is True else "false"
        if not v:
            if required:
                core.fail("%s: required field." % label)
            continue
        if ftype == "port" and not (v.isdigit() and 1 <= int(v) <= 65535):
            core.fail("%s: invalid port." % label)
        if ftype == "host" and not HOST_RE.match(v):
            core.fail("%s: invalid hostname." % label)
        if ftype == "url" and not re.match(r"^https?://[^\s]+$", v):
            core.fail("%s: an http:// or https:// address is required." % label)
        if ftype.startswith("select:") and v not in [o.split("=")[0] for o in ftype[7:].split(",")]:
            core.fail("%s: invalid choice." % label)
        sec[key] = _obscure(v) if ftype == "pass" else v
    if ptype == "s3" and sec.get("provider") != "AWS" and not sec.get("endpoint"):
        core.fail("This provider requires you to specify an endpoint.")
    return sec


def _check_name(name):
    name = _clean(name)
    if not NAME_RE.match(name):
        core.fail("The name must start with a letter or number, and can only contain letters, numbers, and hyphens or underscores (max. 32).")
    if _load().has_section(name):
        core.fail("An existing cloud storage with that name already exists.")
    if os.path.exists(mountpoint(name)) and (os.path.ismount(mountpoint(name)) or os.listdir(mountpoint(name))):
        core.fail("The folder %s is already in use." % mountpoint(name))
    return name


def _need_rclone():
    if not core.IS_LINUX:
        core.fail("Supported only on Linux.")
    if not rclone():
        core.fail("rclone is not installed.", 412)


# mount (systemd service)

POLLING = {"drive", "onedrive", "dropbox", "box", "pcloud"}  # these indicate changes made elsewhere


def _write_unit(name, subpath=""):
    uid, gid = core.first_user_ids()
    mp = mountpoint(name)
    remote = "%s:%s" % (name, subpath)
    # shorter cache for storage locations without change tracking, so files uploaded elsewhere are visible quickly
    dircache = "5m" if _load()[name].get("type") in POLLING else "1m"
    fusermount = core.which("fusermount3") or core.which("fusermount") or "/bin/fusermount"
    text = """[Unit]
Description=LapiOS cloud storage: {name}
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStartPre=/bin/mkdir -p "{mp}"
ExecStart="{rclone}" mount "{remote}" "{mp}" --config "{conf}" --allow-other --uid {uid} --gid {gid} --umask 002 \\
  --vfs-cache-mode writes --vfs-cache-max-size 2G --cache-dir "{cache}" --dir-cache-time {dircache} --poll-interval 1m \\
  --log-level NOTICE
ExecStop=-{fusermount} -uz "{mp}"
Restart=on-failure
RestartSec=20

[Install]
WantedBy=multi-user.target
""".format(name=name, mp=mp, rclone=rclone(), remote=remote, conf=CONF, uid=uid, gid=gid,
           cache=CACHE_DIR, fusermount=fusermount, dircache=dircache)
    with open(_unit_path(name), "w", encoding="utf-8") as f:
        f.write(text)
    core.run(["systemctl", "daemon-reload"], timeout=30)


def _start(name, wait=25):
    """Starting service and waiting for the volume to mount."""
    os.makedirs(mountpoint(name), exist_ok=True)
    os.makedirs(CACHE_DIR, mode=0o700, exist_ok=True)
    code, out, err = core.run(["systemctl", "enable", "--now", _unit(name)], timeout=60)
    if code != 0:
        core.fail("The service did not start: %s" % (err or out).strip())
    end = time.time() + wait
    while time.time() < end:
        if os.path.ismount(mountpoint(name)):
            return True
        if _state(name) == "failed":
            break
        time.sleep(0.5)
    return False


def _stop(name):
    core.run(["systemctl", "disable", "--now", _unit(name)], timeout=60)
    if os.path.ismount(mountpoint(name)):
        core.run([core.which("fusermount3") or core.which("fusermount") or "fusermount", "-uz", mountpoint(name)], timeout=30)


def _state(name):
    if not os.path.exists(_unit_path(name)):
        return "none"
    code, out, _ = core.run(["systemctl", "is-active", _unit(name)], timeout=10)
    return out.strip() or "unknown"


def _last_error(name):
    code, out, _ = core.run(["journalctl", "-u", _unit(name), "-n", "6", "--no-pager", "-o", "cat"], timeout=10)
    lines = [l for l in out.splitlines() if "ERROR" in l or "Fatal" in l or "error" in l.lower()]
    return (lines[-1] if lines else "").strip()[:300]


def _verify(name, subpath=""):
    """Quick test mount before to provide a clear error message (wrong password, wrong address …)."""
    code, out, err = core.run([rclone(), "lsd", "%s:%s" % (name, subpath), "--config", CONF, "--max-depth", "1",
                               "--contimeout", "15s", "--timeout", "30s", "--retries", "1", "--low-level-retries", "2"],
                              timeout=60)
    if code != 0:
        return _friendly(err or out)
    return None


def _friendly(text):
    lines = [l for l in text.splitlines() if "ERROR" in l or "Failed" in l] or text.splitlines()[-1:]
    msg = lines[-1] if lines else "unknown error"
    msg = re.sub(r"^\d{4}/\d\d/\d\d \d\d:\d\d:\d\d (ERROR|NOTICE|CRITICAL)?\s*:?\s*", "", msg)
    msg = msg.split("last error was:")[-1].strip()
    low = msg.lower()
    for keys, hint in ((("401", "403", "unauthorized", "authentication failed", "login incorrect", "permission denied",
                         "access denied", "invalidaccesskeyid", "signaturedoesnotmatch"), "invalid username, password or key"),
                       (("no such host", "name resolution"), "the server name cannot be resolved"),
                       (("connection refused",), "the server rejected the connection (wrong address or port?)"),
                       (("timeout", "i/o timeout", "deadline exceeded"), "timeout – the server did not respond"),
                       (("certificate", "x509"), "the server certificate is invalid"),
                       (("404", "not found", "nosuchbucket"), "the specified folder / bucket was not found")):
        if any(k in low for k in keys):
            return "%s (%s)" % (hint, msg[:160])
    return msg[:300]


def _create(name, section, subpath=""):
    cp = _load()
    cp[name] = section
    _save(cp)
    err = _verify(name, subpath)
    if err:
        cp = _load()
        cp.remove_section(name)
        _save(cp)
        core.fail("Connection failed: %s" % err)
    if subpath:
        cp = _load()
        cp[name]["lapios_path"] = subpath  # rclone ignores the unknown key
        _save(cp)
    _write_unit(name, subpath)
    ok = _start(name)
    core.events.add("ok" if ok else "warn", "Cloud storage added",
                    "%s (%s) → %s" % (name, PROVIDERS.get(section["type"], {}).get("label", section["type"]), mountpoint(name)),
                    "storage")
    return {"ok": True, "name": name, "mountpoint": mountpoint(name), "mounted": ok}


def _subpath(data):
    p = _clean(data.get("path", "")).strip("/")
    if p and (".." in p.split("/") or not re.match(r"^[^:\\]{1,200}$", p)):
        core.fail("Invalid root folder.")
    return p


# ----------------------------------------------------------------- OAuth Login

class _Auth:
    lock = threading.Lock()
    proc = None
    ptype = None
    started = 0
    out = []
    err = []

    @classmethod
    def stop(cls):
        with cls.lock:
            if cls.proc and cls.proc.poll() is None:
                cls.proc.kill()
                try:
                    cls.proc.wait(5)
                except subprocess.TimeoutExpired:
                    pass
            cls.proc = None

    @classmethod
    def _reader(cls, stream, sink):
        for line in iter(stream.readline, ""):
            sink.append(line.rstrip("\n"))
        stream.close()


def _local_get(url, follow=False):
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), *([] if follow else [NoRedirect()]))
    try:
        with opener.open(url, timeout=30) as r:
            return r.status, r.headers.get("Location"), r.read(4096)
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Location"), e.read(4096)


@router.post("/api/cloud/oauth/start")
def oauth_start(data: dict = Body(...)):
    _need_rclone()
    ptype = data.get("type")
    if not PROVIDERS.get(ptype, {}).get("oauth"):
        core.fail("Unknown provider.")
    _Auth.stop()
    with _Auth.lock:
        _Auth.out, _Auth.err = [], []
        _Auth.proc = subprocess.Popen([rclone(), "authorize", ptype, "--auth-no-open-browser", "--config", "/dev/null"],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                      text=True, errors="replace")
        _Auth.ptype, _Auth.started = ptype, time.time()
        for stream, sink in ((_Auth.proc.stdout, _Auth.out), (_Auth.proc.stderr, _Auth.err)):
            threading.Thread(target=_Auth._reader, args=(stream, sink), daemon=True).start()
    local = None
    end = time.time() + 15
    while time.time() < end and not local:
        for line in list(_Auth.err) + list(_Auth.out):
            m = re.search(r"(http://127\.0\.0\.1:%d/auth\?state=[\w-]+)" % AUTH_PORT, line)
            if m:
                local = m.group(1)
        if _Auth.proc.poll() is not None:
            break
        time.sleep(0.2)
    if not local:
        tail = " ".join(_Auth.err[-3:])
        _Auth.stop()
        core.fail("The rclone login did not start%s" % (": " + tail if tail else "."))
    status, location, _ = _local_get(local)
    if not location or not location.startswith("https://"):
        _Auth.stop()
        core.fail("Login name retrieval failed.")
    # 10 minutes after it shuts down automatically
    timer = threading.Timer(600, lambda started=_Auth.started: _Auth.started == started and _Auth.stop())
    timer.daemon = True
    timer.start()
    return {"auth_url": location}


def _parse_token_output(lines):
    text = "\n".join(lines)
    m = re.search(r"--->\s*(.+?)\s*<---", text, re.S)
    if not m:
        return None
    blob = m.group(1).strip()
    if blob.startswith("{"):
        return {"token": blob}
    try:  # new rclone: base64 encoded JSON with the full configuration ({"token": "...", "hostname": ...})
        raw = json.loads(base64.b64decode(blob + "=" * (-len(blob) % 4)).decode())
        return {k: v if isinstance(v, str) else json.dumps(v) for k, v in raw.items()}
    except Exception:
        return None


def _onedrive_drive(token_json):
    """The drive identifier and type for OneDrive is also required – this is provided by the Microsoft Graph."""
    try:
        access = json.loads(token_json)["access_token"]
        req = urllib.request.Request("https://graph.microsoft.com/v1.0/me/drive",
                                     headers={"Authorization": "Bearer " + access})
        with urllib.request.urlopen(req, timeout=20) as r:
            d = json.loads(r.read())
        return {"drive_id": d["id"], "drive_type": d.get("driveType") or "personal"}
    except Exception as e:
        core.fail("OneDrive drive retrieval failed: %s" % e)


@router.post("/api/cloud/oauth/finish")
def oauth_finish(data: dict = Body(...)):
    _need_rclone()
    name = _check_name(data.get("name"))
    raw = _clean(data.get("redirect_url"))
    if not _Auth.proc or _Auth.proc.poll() is not None and not _Auth.out:
        core.fail("Login expired or failed – try again.")
    u = urllib.parse.urlparse(raw)
    q = urllib.parse.parse_qs(u.query)
    if u.hostname not in ("127.0.0.1", "localhost") or (u.port or 80) != AUTH_PORT or "state" not in q:
        core.fail("This is not the expected address. Copy the address of the page that appears after login (which did not load), "
                  "This starts like: http://127.0.0.1:%d/ or http://localhost:%d/" % (AUTH_PORT, AUTH_PORT))
    if "error" in q:
        core.fail("The provider rejected access: %s" % q["error"][0])
    if "code" not in q:
        core.fail("The confirmation code is missing from the title.")
    if _Auth.proc.poll() is None:
        _local_get("http://127.0.0.1:%d/?%s" % (AUTH_PORT, u.query))
        try:
            _Auth.proc.wait(60)
        except subprocess.TimeoutExpired:
            pass
    time.sleep(0.3)
    conf = _parse_token_output(_Auth.out) or _parse_token_output(_Auth.err)
    ptype = _Auth.ptype
    _Auth.stop()
    if not conf or not conf.get("token"):
        core.fail("No access token received. %s" % " ".join(_Auth.err[-2:]))
    section = {"type": ptype}
    section.update(PROVIDERS[ptype].get("extra", {}))
    section.update(conf)
    if ptype == "onedrive":
        section.update(_onedrive_drive(section["token"]))
    return _create(name, section, _subpath(data))


@router.delete("/api/cloud/oauth")
def oauth_cancel():
    _Auth.stop()
    return {"ok": True}


# list, add, manage

@router.get("/api/cloud")
def cloud_list():
    out = []
    if core.IS_LINUX:
        cp = _load()
        for name in cp.sections():
            ptype = cp[name].get("type", "")
            mp = mountpoint(name)
            state = _state(name)
            mounted = os.path.ismount(mp)
            out.append({"name": name, "type": ptype, "label": PROVIDERS.get(ptype, {}).get("label", ptype),
                        "icon": PROVIDERS.get(ptype, {}).get("icon", ""), "mountpoint": mp, "mounted": mounted,
                        "state": state, "path": cp[name].get("lapios_path", ""),
                        "error": _last_error(name) if state == "failed" or (state == "active" and not mounted) else ""})
    providers = [{"id": k, "label": v["label"], "icon": v["icon"], "oauth": bool(v.get("oauth")),
                  "fields": [{"key": f[0], "label": f[1], "type": f[2].split(":")[0],
                              "options": [dict(zip(("value", "label"), o.split("=", 1))) for o in f[2][7:].split(",")]
                              if f[2].startswith("select:") else None, "default": f[3], "required": f[4]}
                             for f in v.get("fields", [])]}
                 for k, v in PROVIDERS.items()]
    ver = None
    if rclone():
        code, o, _ = core.run([rclone(), "version"], timeout=10)
        ver = o.split("\n")[0].replace("rclone", "").strip() if code == 0 else None
    return {"available": bool(rclone()) and core.IS_LINUX, "version": ver, "remotes": out, "providers": providers,
            "root": MOUNT_ROOT}


@router.post("/api/cloud/install")
def cloud_install():
    if not core.IS_LINUX:
        core.fail("Supported only on Linux.")
    # the distribution's own, self-signed repository
    for mgr, cmd in (("apt-get", "apt-get update -qq && apt-get install -y rclone fuse3"),
                     ("dnf", "dnf install -y rclone fuse3"), ("pacman", "pacman -S --noconfirm rclone fuse3"),
                     ("zypper", "zypper --non-interactive install rclone fuse3")):
        if core.which(mgr):
            job = core.jobs.command("Installation: rclone", ["sh", "-c", cmd], kind="system")
            return {"job": job.id}
    core.fail("Unsupported package manager not found.")


@router.post("/api/cloud")
def cloud_add(data: dict = Body(...)):
    _need_rclone()
    ptype = data.get("type")
    if ptype not in PROVIDERS or PROVIDERS[ptype].get("oauth"):
        core.fail("Unknown provider.")
    name = _check_name(data.get("name"))
    return _create(name, _section_from_fields(ptype, data.get("fields") or {}), _subpath(data))


def _existing(name):
    if not NAME_RE.match(name or "") or not _load().has_section(name):
        core.fail("No cloud storage found.", 404)


@router.post("/api/cloud/{name}/mount")
def cloud_mount(name: str):
    _need_rclone()
    _existing(name)
    if not os.path.exists(_unit_path(name)):
        _write_unit(name, _load()[name].get("lapios_path", ""))
    core.run(["systemctl", "reset-failed", _unit(name)], timeout=10)
    if not _start(name):
        core.fail("Mount failed: %s" % (_last_error(name) or "unknown error (see: journalctl -u %s)" % _unit(name)))
    return {"ok": True}


@router.post("/api/cloud/{name}/unmount")
def cloud_unmount(name: str):
    _existing(name)
    _stop(name)
    return {"ok": True}


@router.delete("/api/cloud/{name}")
def cloud_delete(name: str):
    _existing(name)
    _stop(name)
    try:
        os.remove(_unit_path(name))
    except OSError:
        pass
    core.run(["systemctl", "daemon-reload"], timeout=30)
    core.run(["systemctl", "reset-failed", _unit(name)], timeout=10)  # do not remain listed as an "failed" service
    mp = mountpoint(name)
    try:
        if not os.path.ismount(mp):
            os.rmdir(mp)
    except OSError:
        pass
    shutil.rmtree(os.path.join(CACHE_DIR, "vfs", name), ignore_errors=True)
    cp = _load()
    cp.remove_section(name)
    _save(cp)
    core.events.add("info", "Cloud storage removed", name, "storage")
    return {"ok": True}
