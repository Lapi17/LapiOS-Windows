"""File Manager: browsing, uploading, downloading (Range), operations, compression, trash, space allocation,
sharing."""
import errno
import gzip
import html
import json
import mimetypes
import os
import re
import secrets
import shutil
import stat
import tarfile
import tempfile
import time
import urllib.parse
import uuid
import zipfile
from typing import List

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from starlette.concurrency import run_in_threadpool

import core

router = APIRouter(route_class=core._path_route_class())

PROTECTED = {"/", "/bin", "/boot", "/dev", "/etc", "/home", "/lib", "/lib32", "/lib64", "/libx32", "/opt",
             "/proc", "/root", "/run", "/sbin", "/srv", "/sys", "/usr", "/var", "/mnt", "/media", "/tmp",
             "/usr/bin", "/usr/lib", "/usr/sbin", "/usr/local", "/var/lib", "/var/log", "/DATA",
             os.path.normpath(core.DATA_DIR), os.path.normpath(core.BASE_DIR)}
TRASH_NAME = ".kanos-trash"
BACKUP_NAMES = ("kanos-",) + tuple(n + "-" for n in core.OLD_NAMES)  # archives of the backup module
TRASH_NAMES = (TRASH_NAME,) + tuple(".%s-trash" % n for n in core.OLD_NAMES)  # trash made under the former names


def _win_env(name, default):
    return os.path.normpath(os.environ.get(name) or default)


# Windows: folders whose modification means control over the machine (system, programs, start-up / AppData,
# SSH keys) and secrets (registry hives with password hashes, sshd host keys, KanOS data)
WIN_SYSTEM_DIRS = (_win_env("SystemRoot", r"C:\Windows"), _win_env("ProgramFiles", r"C:\Program Files"),
                   _win_env("ProgramFiles(x86)", r"C:\Program Files (x86)"), _win_env("ProgramData", r"C:\ProgramData"),
                   _win_env("SystemDrive", "C:") + "\\Recovery", _win_env("SystemDrive", "C:") + "\\Boot")
WIN_SECRET_DIRS = (os.path.join(_win_env("SystemRoot", r"C:\Windows"), "System32", "config"),
                   os.path.join(_win_env("SystemRoot", r"C:\Windows"), "Panther"),  # unattended set-up files (passwords)
                   os.path.join(_win_env("SystemRoot", r"C:\Windows"), "repair"),
                   os.path.join(_win_env("ProgramData", r"C:\ProgramData"), "ssh"),
                   os.path.join(_win_env("ProgramData", r"C:\ProgramData"), "Microsoft", "Crypto"),
                   os.path.join(_win_env("ProgramData", r"C:\ProgramData"), "Docker"))
WIN_RESERVED = re.compile(r"^(con|prn|aux|nul|com[0-9\u00b9\u00b2\u00b3]|lpt[0-9\u00b9\u00b2\u00b3]|conin\$|conout\$)(\..*)?$", re.I)
WIN_BAD_CHARS = set('<>:"|?*') | {chr(c) for c in range(32)}


def win_component_ok(part):
    """Windows file name part: no drive / alternate data stream (:), no reserved device name (CON, NUL, COM1...),
    no trailing dot or space (Windows silently drops them, so "Windows." would mean "Windows")."""
    return bool(part) and not (set(part) & WIN_BAD_CHARS) and not WIN_RESERVED.match(part) and part[-1] not in ". "
if core.IS_WINDOWS:
    _sd = _win_env("SystemDrive", "C:") + "\\"
    PROTECTED = {os.path.normcase(x) for x in (_sd, os.path.join(_sd, "Users"), _win_env("PUBLIC", r"C:\Users\Public"),
                                                 os.path.normpath(core.DATA_DIR), os.path.normpath(core.BASE_DIR))
                 + WIN_SYSTEM_DIRS} | {"%s:\\" % chr(c) for c in range(ord("a"), ord("z") + 1)} | {"/"}


def _win_under(p, d):
    p, d = os.path.normcase(p), os.path.normcase(d).rstrip("\\")
    return p == d or p.startswith(d + "\\")

mimetypes.add_type("text/markdown", ".md")
mimetypes.add_type("text/plain", ".log")
mimetypes.add_type("text/plain", ".conf")
mimetypes.add_type("text/plain", ".ini")
mimetypes.add_type("text/yaml", ".yml")
mimetypes.add_type("text/yaml", ".yaml")
mimetypes.add_type("video/x-matroska", ".mkv")
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("audio/flac", ".flac")


# routes and permissions

def norm(path):
    if not isinstance(path, str) or not path or "\x00" in path:
        core.fail("Invalid route.")
    if core.IS_LINUX:
        if not path.startswith("/"):
            core.fail("Absolute route required.")
        return os.path.normpath("/" + path.lstrip("/"))
    if core.IS_WINDOWS:
        if path in ("/", "\\"):
            return "/"  # virtual root: the list of drives
        p = path.replace("/", "\\")
        if re.match(r"^\\[A-Za-z]:", p):
            p = p[1:]
        if not re.match(r"^[A-Za-z]:(\\|$)", p) or p.startswith("\\\\"):
            core.fail("Absolute route required (e.g. C:/Users).")
        p = os.path.normpath(p if len(p) > 2 else p + "\\")
        if any(not win_component_ok(c) for c in p[3:].split("\\") if c):
            core.fail("Invalid route (Windows does not allow : < > | ? * or a trailing dot/space in names).")
        return p[0].upper() + p[1:]
    return os.path.abspath(path)


def windows_drives():
    import string
    return ["%s:\\" % c for c in string.ascii_uppercase if os.path.isdir("%s:\\" % c)]


def _within(path, root):
    if core.IS_WINDOWS and "/" in (path, root):
        return root == "/"
    rp = os.path.normcase(os.path.realpath(path))
    rr = os.path.normcase(os.path.realpath(root))
    return rp == rr or rp.startswith(rr.rstrip(os.sep) + os.sep)


def access(request, path):
    """Regular user can only work in the folders assigned to them (cannot escape via symbolic link)."""
    user = core.current_user(request)
    if user.get("role") == "admin":
        if not user.get("elevated") and is_secret_path(path):
            core.fail("Confirm your password for this operation.", 428)
        return path
    for root in user.get("roots") or []:
        if _within(path, root):
            return path
    core.fail("Access denied to this folder.", 403)


SECRET_FILES = ("/etc/shadow", "/etc/shadow-", "/etc/gshadow", "/etc/gshadow-", "/etc/sudoers")
SECRET_DIRS = ("/root", "/etc/ssh", "/etc/sudoers.d")


def is_secret_path(path):
    """Passwords, keys and KanOS's own data (accounts, sessions, tokens): even reading them needs confirmation."""
    if core.IS_WINDOWS:
        data = os.path.realpath(core.DATA_DIR)
        for p in {os.path.normpath(path), os.path.realpath(path)}:
            low = os.path.normcase(p) + "\\"
            if "\\.ssh\\" in low or any(_win_under(p, d) for d in WIN_SECRET_DIRS):
                return True
            # a profile's AppData (browser cookies, app tokens) and its registry hive (NTUSER.DAT)
            if re.search(r"\\users\\[^\\]+\\(appdata\\|ntuser\.dat)", low):
                return True
            if _win_under(p, data) and not _win_under(p, os.path.join(data, "trash")):
                return True
            base = os.path.basename(p).lower()
            if base.startswith(BACKUP_NAMES) and ".tar.gz" in base:
                for b in core.config.data.get("backups") or []:
                    if b.get("include_kanos") and b.get("dest") and _win_under(os.path.dirname(p), b["dest"]) \
                            and os.path.normcase(os.path.dirname(p)) == os.path.normcase(os.path.normpath(b["dest"])):
                        return True
        return False
    if not core.IS_LINUX:
        return False
    data = os.path.realpath(core.DATA_DIR)
    trash = os.path.join(data, "trash")
    for p in {os.path.normpath(path), os.path.realpath(path)}:
        if p in SECRET_FILES or "/.ssh/" in p + "/":
            return True
        if any(p == d or p.startswith(d + "/") for d in SECRET_DIRS):
            return True
        if (p == data or p.startswith(data + "/")) and not (p == trash or p.startswith(trash + "/")):
            return True
        base = os.path.basename(p)
        if base.startswith(BACKUP_NAMES) and ".tar.gz" in base:  # backup archive that contains the KanOS data
            for b in core.config.data.get("backups") or []:
                if b.get("include_kanos") and b.get("dest") and os.path.dirname(p) == os.path.normpath(b["dest"]):
                    return True
    return False


def apath(request, path):
    return access(request, norm(path))


# System folders: writing here (as root) is equivalent to full control over the machine, so use a new password.
# confirmation required – cannot e.g. write to /etc/sudoers or authorized_keys with a stolen session.
SYSTEM_PREFIXES = ("/etc", "/usr", "/boot", "/root", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/opt",
                   "/var/lib", "/var/spool", "/proc", "/sys", "/dev")


def is_system_path(path):
    if core.IS_WINDOWS:
        for p in {os.path.normpath(path), os.path.realpath(path)}:
            low = os.path.normcase(p) + "\\"
            if any(_win_under(p, d) for d in WIN_SYSTEM_DIRS) or "\\.ssh\\" in low \
                    or re.search(r"\\users\\[^\\]+\\appdata\\", low):  # a profile's AppData: start-up, settings
                return True
            if os.path.dirname(p) == p:  # a drive root itself
                return True
        return False
    if not core.IS_LINUX:
        return False
    for p in {path, os.path.realpath(path)}:
        if any(p == s or p.startswith(s + "/") for s in SYSTEM_PREFIXES) or "/.ssh/" in p + "/":
            return True
    return False


def wpath(request, path):
    """Access operation goal: access control + confirmation in system directory."""
    p = apath(request, path)
    if is_system_path(p):
        core.require_elevated(request)
    return p


def check_not_protected(request, path):
    if path in PROTECTED or (core.IS_WINDOWS and (os.path.normcase(path) in PROTECTED
                                                   or os.path.normcase(os.path.realpath(path)) in PROTECTED)):
        core.fail("System folder operation not allowed: %s" % path, 403)
    roots = core.current_user(request).get("roots") or []
    if core.current_user(request).get("role") != "admin" and any(os.path.normpath(r) == path for r in roots):
        core.fail("The shared root folder cannot be modified.", 403)


def valid_name(name):
    if not isinstance(name, str) or not name or name in (".", "..") or "/" in name or "\x00" in name \
            or (not core.IS_LINUX and "\\" in name) or (core.IS_WINDOWS and not win_component_ok(name)):
        core.fail("Invalid name.")
    if len(name.encode("utf-8")) > 255:
        core.fail("The name is too long.")
    return name


_owner_cache = {}


def _owner(uid, gid):
    key = (uid, gid)
    if key not in _owner_cache:
        try:
            import grp
            import pwd
            try:
                u = pwd.getpwuid(uid).pw_name
            except KeyError:
                u = str(uid)
            try:
                g = grp.getgrgid(gid).gr_name
            except KeyError:
                g = str(gid)
        except ImportError:
            u, g = "", ""
        _owner_cache[key] = (u, g)
    return _owner_cache[key]


def inherit_owner(path):
    """The newly created item will be owned by the parent folder's owner (when running as root)."""
    if not core.can_chown():
        return
    try:
        st = os.stat(os.path.dirname(path))
        os.lchown(path, st.st_uid, st.st_gid)
    except OSError:
        pass


def entry_info(path, name=None):
    st = os.lstat(path)
    is_link = stat.S_ISLNK(st.st_mode)
    is_dir = stat.S_ISDIR(st.st_mode)
    size = st.st_size
    target = None
    broken = False
    if is_link:
        try:
            target = os.readlink(path)
            tst = os.stat(path)
            is_dir = stat.S_ISDIR(tst.st_mode)
            size = tst.st_size
        except OSError:
            broken = True
    owner, group = _owner(getattr(st, "st_uid", 0), getattr(st, "st_gid", 0))
    return {
        "name": name or os.path.basename(path) or path, "path": path, "dir": is_dir,
        "size": 0 if is_dir else size, "mtime": st.st_mtime, "mode": stat.filemode(st.st_mode),
        "perm": "%03o" % (st.st_mode & 0o777), "owner": owner, "group": group, "link": is_link,
        "target": target, "broken": broken,
        "mime": None if is_dir else (mimetypes.guess_type(path)[0] or ""),
    }


# browsing, download

@router.get("/api/files/list")
def list_dir(request: Request, path: str = "/"):
    path = apath(request, path)
    if core.IS_WINDOWS and path == "/":
        items = []
        for d in windows_drives():
            try:
                items.append(dict(entry_info(d, d[:2]), name=d[:2]))
            except OSError:
                continue
        return {"path": "/", "parent": None, "items": items, "disk": None}
    if not os.path.isdir(path):
        core.fail("The folder does not exist: %s" % path, 404)
    items = []
    try:
        with os.scandir(path) as it:
            for e in it:
                if e.name in TRASH_NAMES:
                    continue
                try:
                    items.append(entry_info(e.path, e.name))
                except OSError:
                    continue
    except PermissionError:
        core.fail("Access denied.", 403)
    items.sort(key=lambda i: (not i["dir"], i["name"].casefold()))
    try:
        usage = shutil.disk_usage(path)
        disk = {"total": usage.total, "free": usage.free, "used": usage.used}
    except OSError:
        disk = None
    parent = os.path.dirname(path) if path != os.path.dirname(path) else ("/" if core.IS_WINDOWS else None)
    return {"path": path, "parent": parent, "items": items, "disk": disk}


@router.get("/api/files/stat")
def file_stat(request: Request, path: str):
    path = apath(request, path)
    if not os.path.lexists(path):
        core.fail("Not found.", 404)
    return entry_info(path)


def content_disposition(kind, name):
    fallback = name.encode("ascii", "ignore").decode().replace('"', "").replace("\\", "") or "download"
    return "%s; filename=\"%s\"; filename*=UTF-8''%s" % (kind, fallback, urllib.parse.quote(name, safe=""))


def serve_file(request, path, dl):
    st = os.stat(path)
    size = st.st_size
    mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
    if mime.startswith("text/") or mime in ("application/json", "application/javascript", "application/xml"):
        mime += "; charset=utf-8"
    start, end, status = 0, size - 1, 200
    rng = request.headers.get("range", "")
    if rng.startswith("bytes=") and size > 0:
        spec = rng[6:].split(",")[0].strip()
        first, _, last = spec.partition("-")
        try:
            if first == "":
                start = max(0, size - int(last))
            else:
                start = int(first)
                if last:
                    end = min(int(last), size - 1)
        except ValueError:
            start, end = 0, size - 1
        if start >= size or start > end:
            return Response(status_code=416, headers={"Content-Range": "bytes */%d" % size})
        status = 206
    length = max(0, end - start + 1)

    def gen():
        with open(path, "rb") as f:
            f.seek(start)
            remaining = length
            while remaining > 0:
                chunk = f.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    headers = {
        "Accept-Ranges": "bytes", "Content-Length": str(length),
        "Last-Modified": time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(st.st_mtime)),
        "Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff",
        "Content-Disposition": content_disposition("attachment" if dl else "inline", os.path.basename(path)),
    }
    if not mime.startswith("application/pdf"):
        # The server's stored HTML/SVG cannot run with the user interface's permissions.
        headers["Content-Security-Policy"] = "sandbox"
    if status == 206:
        headers["Content-Range"] = "bytes %d-%d/%d" % (start, end, size)
    return StreamingResponse(gen(), status_code=status, media_type=mime, headers=headers)


@router.get("/api/files/raw")
def raw_file(request: Request, path: str, dl: int = 0):
    path = apath(request, path)
    if not os.path.isfile(path):
        core.fail("The file does not exist.", 404)
    return serve_file(request, path, dl)


class _Sink:
    """No output found in the zipfile; we continuously transmit the bytes."""

    def __init__(self):
        self.buf = bytearray()

    def write(self, data):
        self.buf += data
        return len(data)

    def flush(self):
        pass

    def drain(self):
        data = bytes(self.buf)
        del self.buf[:]
        return data


def _zip_add(zf, sink, full, arc, confine=None):
    if not os.path.isfile(full):
        return
    if confine and not _within(full, confine):
        return  # The content of a symbolic link pointing outside the folder cannot be included in the ZIP.
    try:
        zi = zipfile.ZipInfo.from_file(full, arc, strict_timestamps=False)
    except OSError:
        return
    zi.compress_type = zipfile.ZIP_STORED
    try:
        with open(full, "rb") as src, zf.open(zi, "w", force_zip64=True) as dst:
            while True:
                chunk = src.read(1024 * 1024)
                if not chunk:
                    break
                dst.write(chunk)
                data = sink.drain()
                if data:
                    yield data
    except OSError:
        return
    data = sink.drain()
    if data:
        yield data


def zip_stream(paths, confine=False):
    """ZIP process. confine=True: content within specified folders only (limited user, public link)."""
    sink = _Sink()
    with zipfile.ZipFile(sink, "w", zipfile.ZIP_STORED, allowZip64=True) as zf:
        for p in paths:
            base = os.path.dirname(p.rstrip("/")) or "/"
            if os.path.isdir(p):
                for root, dirs, files in core.walk(p):
                    dirs[:] = [d for d in dirs if d not in TRASH_NAMES]
                    rel_root = os.path.relpath(root, base).replace(os.sep, "/")
                    if not files and not dirs:
                        zf.writestr(zipfile.ZipInfo(rel_root + "/"), b"")
                    for fname in files:
                        for chunk in _zip_add(zf, sink, os.path.join(root, fname), rel_root + "/" + fname,
                                              p if confine else None):
                            yield chunk
            else:
                for chunk in _zip_add(zf, sink, p, os.path.basename(p)):
                    yield chunk
    data = sink.drain()
    if data:
        yield data


@router.get("/api/files/zip")
def download_zip(request: Request, path: List[str] = Query(...)):
    paths = [apath(request, p) for p in path]
    for p in paths:
        if not os.path.exists(p):
            core.fail("Not found: %s" % p, 404)
    name = (os.path.basename(paths[0].rstrip("/")) or "root") if len(paths) == 1 else "letoltes"
    return StreamingResponse(zip_stream(paths, confine=not core.is_admin(request)), media_type="application/zip",
                             headers={"Content-Disposition": content_disposition("attachment", name + ".zip")})


# upload, create, rename

@router.put("/api/files/upload")
async def upload(request: Request, dir: str, name: str, overwrite: int = 0):
    base = wpath(request, dir)
    rel = name.replace("\\", "/").strip("/")
    parts = rel.split("/")
    if not rel or any(p in ("", ".", "..") or "\x00" in p or (core.IS_WINDOWS and not win_component_ok(p)) for p in parts):
        core.fail("Invalid filename.")
    target = os.path.join(base, *parts)
    parent = os.path.dirname(target)
    access(request, parent)  # cannot create directories even before (cannot exit through symbolic link)
    if is_system_path(parent):
        core.require_elevated(request)
    if not os.path.isdir(parent):
        def mk():
            missing = []
            p = parent
            while not os.path.exists(p):
                missing.append(p)
                p = os.path.dirname(p)
            os.makedirs(parent, exist_ok=True)
            for m in reversed(missing):
                inherit_owner(m)
        await run_in_threadpool(mk)
    access(request, parent)
    if os.path.isdir(target):
        core.fail("This named folder already exists: %s" % rel, 409)
    if os.path.exists(target) and not overwrite:
        core.fail("The file already exists: %s" % rel, 409)
    tmp = os.path.join(parent, ".lapi-upload-%s.part" % uuid.uuid4().hex[:10])
    f = open(tmp, "wb")
    try:
        buf = bytearray()
        async for chunk in request.stream():
            buf += chunk
            if len(buf) >= 4 * 1024 * 1024:
                await run_in_threadpool(f.write, bytes(buf))
                buf = bytearray()
        if buf:
            await run_in_threadpool(f.write, bytes(buf))
        f.close()
        os.replace(tmp, target)
        inherit_owner(target)
    except BaseException:
        f.close()
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return {"ok": True, "path": target}


@router.post("/api/files/mkdir")
def make_dir(request: Request, data: dict = Body(...)):
    parent = wpath(request, data.get("path"))
    target = os.path.join(parent, valid_name(data.get("name")))
    if os.path.lexists(target):
        core.fail("An item with this name already exists.", 409)
    os.makedirs(target)
    inherit_owner(target)
    return {"ok": True, "path": target}


@router.post("/api/files/newfile")
def new_file(request: Request, data: dict = Body(...)):
    parent = wpath(request, data.get("path"))
    target = os.path.join(parent, valid_name(data.get("name")))
    if os.path.lexists(target):
        core.fail("An item with this name already exists.", 409)
    with open(target, "x"):
        pass
    inherit_owner(target)
    return {"ok": True, "path": target}


@router.post("/api/files/rename")
def rename(request: Request, data: dict = Body(...)):
    src = wpath(request, data.get("path"))
    check_not_protected(request, src)
    if not os.path.lexists(src):
        core.fail("Not found.", 404)
    dst = os.path.join(os.path.dirname(src), valid_name(data.get("name")))
    if dst == src:
        return {"ok": True, "path": dst}
    if os.path.lexists(dst):
        core.fail("An item with this name already exists.", 409)
    os.rename(src, dst)
    return {"ok": True, "path": dst}


def _remove(path):
    if core.is_link(path) or not os.path.isdir(path):
        core.force_remove(path)
    elif core.IS_WINDOWS:
        core.remove_tree(path)
    else:
        shutil.rmtree(path)


def _count_entries(path):
    if core.is_link(path) or not os.path.isdir(path):
        return 1
    n = 1
    for _root, dirs, files in core.walk(path):
        n += len(dirs) + len(files)
    return n


def _remove_tracked(path, tick):
    """Like the _remove, but iterates over each element (top-to-bottom), so the process is trackable."""
    if core.is_link(path) or not os.path.isdir(path):
        core.force_remove(path)
        tick()
        return
    for root, dirs, files in core.walk(path, topdown=False):
        for f in files:
            core.force_remove(os.path.join(root, f))
            tick()
        for d in dirs:
            dp = os.path.join(root, d)
            if core.is_link(dp):
                os.remove(dp)  # link to folder: we only delete the link
            else:
                core.force_remove(dp, os.rmdir)
            tick()
    core.force_remove(path, os.rmdir)
    tick()


def removal_job(request, title, items):
    """Permanent deletion as a background job, with percentage progress indicator (may take minutes for large
    folders). items: [(path, file_to_delete_or_None)] – e.g., when deleting items in the trash, the associated
    .json descriptor."""
    def work(job):
        job.progress = 0.0
        job.log("Calculating elements…")
        state = {"done": 0, "total": sum(_count_entries(p) for p, _x in items if os.path.lexists(p)) or 1}
        job.log("%d file and folder deletion…" % state["total"])

        def tick():
            state["done"] += 1
            job.progress = min(0.999, state["done"] / float(state["total"]))

        errors = []
        for path, extra in items:
            try:
                if os.path.lexists(path):
                    _remove_tracked(path, tick)
                if extra and os.path.exists(extra):
                    os.remove(extra)
            except OSError as e:
                errors.append("%s: %s" % (path, e.strerror or e))
        if errors:
            raise RuntimeError("Some items cannot be deleted:" + "\n".join(errors[:20]))
        job.log("Ready – %d items deleted." % len(items))
        return {"count": len(items)}

    return core.jobs.start(title, work, kind="files", owner=core.current_user(request).get("username"))


# ----------------------------------------------------------------- trash

def _mount_root(path):
    p = os.path.abspath(path)
    while not os.path.ismount(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    return p


def _main_trash():
    return os.path.join(core.DATA_DIR, "trash")


def trash_dir_for(path):
    parent = os.path.dirname(path)
    try:
        same = os.stat(parent).st_dev == os.stat(core.DATA_DIR).st_dev
    except OSError:
        same = False
    d = _main_trash() if same else os.path.join(_mount_root(parent), TRASH_NAME)
    os.makedirs(d, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def trash_dirs():
    import sysinfo
    out = [_main_trash()]
    roots = {"/"} if core.IS_LINUX else set()
    for d in sysinfo.disks_summary():
        roots.add(d["mountpoint"])
    for r in sorted(roots):
        out += [os.path.join(r, n) for n in TRASH_NAMES]
    seen, res = set(), []
    for d in out:
        if os.path.isdir(d) and os.path.realpath(d) not in seen:
            seen.add(os.path.realpath(d))
            res.append(d)
    return res


def _in_trash(path):
    rp = os.path.realpath(path)
    return any(_within(rp, d) for d in [_main_trash()] + [os.path.join(_mount_root(path), n) for n in TRASH_NAMES])


def move_to_trash(path, user):
    d = trash_dir_for(path)
    tid = uuid.uuid4().hex[:16]
    is_dir = os.path.isdir(path) and not core.is_link(path)
    size = 0 if is_dir else os.lstat(path).st_size
    try:
        os.rename(path, os.path.join(d, tid))
    except OSError as e:
        if e.errno == errno.EXDEV:
            core.fail("This item cannot be moved to the trash (other file system). Permanently delete (Shift+Delete).")
        raise
    core.atomic_write_json(os.path.join(d, tid + ".json"), {
        "id": tid, "name": os.path.basename(path), "orig": path, "deleted": time.time(), "dir": is_dir,
        "size": size, "user": user}, 0o600)


def _trash_items():
    items = []
    for d in trash_dirs():
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for n in names:
            if not n.endswith(".json"):
                continue
            meta_path = os.path.join(d, n)
            try:
                with open(meta_path, encoding="utf-8") as f:
                    meta = json.load(f)
            except (OSError, ValueError):
                continue
            item_path = os.path.join(d, meta.get("id", ""))
            if not os.path.lexists(item_path):
                try:
                    os.remove(meta_path)
                except OSError:
                    pass
                continue
            meta["_dir"] = d
            items.append(meta)
    items.sort(key=lambda m: -m.get("deleted", 0))
    return items


def _visible_trash(request):
    items = _trash_items()
    user = core.current_user(request)
    if user.get("role") != "admin":
        roots = user.get("roots") or []
        items = [m for m in items if any(_within(m["orig"], r) or os.path.normpath(m["orig"]).startswith(
            os.path.normpath(r).rstrip("/") + "/") for r in roots)]
    return items


def _purge_item(m):
    path = os.path.join(m["_dir"], m["id"])
    if os.path.lexists(path):
        _remove(path)
    try:
        os.remove(os.path.join(m["_dir"], m["id"] + ".json"))
    except OSError:
        pass


def purge_trash(days):
    cutoff = time.time() - days * 86400
    count = 0
    for m in _trash_items():
        if m.get("deleted", 0) < cutoff:
            try:
                _purge_item(m)
                count += 1
            except OSError:
                pass
    return count


@router.post("/api/files/delete")
def delete(request: Request, data: dict = Body(...)):
    paths = [wpath(request, p) for p in data.get("paths") or []]
    if not paths:
        core.fail("No selected item.")
    for p in paths:
        check_not_protected(request, p)
    permanent = bool(data.get("permanent"))
    user = core.current_user(request).get("username")
    errors, remove = [], []
    for p in paths:
        try:
            if not os.path.lexists(p):
                continue
            if permanent or _in_trash(p):
                remove.append(p)
            else:
                move_to_trash(p, user)  # rename – immediate
        except OSError as e:
            errors.append("%s: %s" % (p, e.strerror or e))
    if errors:
        core.fail("Some items cannot be deleted:" + "\n".join(errors))
    if remove:  # permanent deletion background job, with ongoing process
        title = "Permanent deletion: %s" % (os.path.basename(remove[0]) if len(remove) == 1 else "%d elem" % len(remove))
        return {"job": removal_job(request, title, [(p, None) for p in remove]).id}
    return {"ok": True}


@router.get("/api/trash")
def trash_list(request: Request):
    items = _visible_trash(request)
    return {"items": [{k: v for k, v in m.items() if k != "_dir"} for m in items],
            "days": core.config.settings["automation"].get("trash_days", 30)}


def _pick(request, ids):
    ids = set(ids or [])
    picked = [m for m in _visible_trash(request) if m["id"] in ids]
    if not picked:
        core.fail("Trash not found.", 404)
    return picked


@router.post("/api/trash/restore")
def trash_restore(request: Request, data: dict = Body(...)):
    restored = []
    for m in _pick(request, data.get("ids")):
        parent = os.path.dirname(m["orig"])
        access(request, parent)
        os.makedirs(parent, exist_ok=True)
        target = unique_target(parent, m["name"])
        os.rename(os.path.join(m["_dir"], m["id"]), target)
        os.remove(os.path.join(m["_dir"], m["id"] + ".json"))
        restored.append(target)
    return {"ok": True, "restored": restored}


def _trash_job(request, title, items):
    return removal_job(request, title, [(os.path.join(m["_dir"], m["id"]), os.path.join(m["_dir"], m["id"] + ".json"))
                                        for m in items])


@router.post("/api/trash/delete")
def trash_delete(request: Request, data: dict = Body(...)):
    items = _pick(request, data.get("ids"))
    return {"job": _trash_job(request, "Permanent deletion from the trash: %d items" % len(items), items).id}


@router.post("/api/trash/empty")
def trash_empty(request: Request):
    items = _visible_trash(request)
    if not items:
        return {"ok": True, "count": 0}
    return {"job": _trash_job(request, "Trash emptying: %d items" % len(items), items).id, "count": len(items)}


# copying, moving

def unique_target(dest_dir, name):
    target = os.path.join(dest_dir, name)
    if not os.path.lexists(target):
        return target
    stem, ext = os.path.splitext(name)
    if os.path.isdir(target) or not ext or len(ext) > 6:
        stem, ext = name, ""
    i = 1
    while True:
        cand = os.path.join(dest_dir, "%s (%d)%s" % (stem, i, ext))
        if not os.path.lexists(cand):
            return cand
        i += 1


def _tree_size(path):
    total = 0
    if core.is_link(path):
        return 0
    if os.path.isfile(path):
        return os.path.getsize(path)
    for root, _dirs, files in core.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


def _copy(src, dst, job, state):
    if core.is_link(src):
        if os.path.islink(src):
            os.symlink(os.readlink(src), dst)
        else:  # Windows junction
            import _winapi
            _winapi.CreateJunction(os.readlink(src).replace("\\\\?\\", ""), dst)
        return
    st = os.stat(src)
    if stat.S_ISDIR(st.st_mode):
        os.makedirs(dst, exist_ok=True)
        with os.scandir(src) as it:
            for e in it:
                _copy(e.path, os.path.join(dst, e.name), job, state)
    elif stat.S_ISREG(st.st_mode):
        with open(src, "rb") as fs, open(dst, "wb") as fd:
            while True:
                chunk = fs.read(4 * 1024 * 1024)
                if not chunk:
                    break
                fd.write(chunk)
                state["done"] += len(chunk)
                if state["total"]:
                    job.progress = min(0.999, state["done"] / float(state["total"]))
    else:
        return  # device files, FIFOs are not copied
    try:
        shutil.copystat(src, dst)
        if core.can_chown():
            os.chown(dst, st.st_uid, st.st_gid)
    except OSError:
        pass


@router.post("/api/files/transfer")
def transfer(request: Request, data: dict = Body(...)):
    mode = data.get("mode")
    if mode not in ("copy", "move"):
        core.fail("Unknown operation.")
    paths = [(wpath if mode == "move" else apath)(request, p) for p in data.get("paths") or []]
    dest = wpath(request, data.get("dest"))
    if not paths:
        core.fail("No selected item.")
    if not os.path.isdir(dest):
        core.fail("The target directory does not exist.", 404)
    for p in paths:
        if not os.path.lexists(p):
            core.fail("Not found: %s" % p, 404)
        if mode == "move":
            check_not_protected(request, p)
        if dest == p or dest.startswith(p.rstrip("/") + "/"):
            core.fail("Folder cannot be copied/moved into itself: %s" % p)
    verb = "Copy" if mode == "copy" else "Move"

    def work(job):
        state = {"done": 0, "total": sum(_tree_size(p) for p in paths)}
        job.progress = 0.0
        for p in paths:
            name = os.path.basename(p.rstrip("/"))
            if mode == "move" and os.path.dirname(p) == dest:
                continue
            target = unique_target(dest, name)
            job.log("%s: %s -> %s" % (verb, p, target))
            if mode == "move":
                try:
                    os.rename(p, target)
                    state["done"] += _tree_size(target)
                    continue
                except OSError as e:
                    if e.errno != errno.EXDEV:
                        raise
                _copy(p, target, job, state)
                _remove(p)
            else:
                _copy(p, target, job, state)
        job.log("Done.")
        return {"dest": dest}

    job = core.jobs.start("%s: %d elem → %s" % (verb, len(paths), dest), work, kind="files",
                          owner=core.current_user(request).get("username"))
    return {"job": job.id}


# ----------------------------------------------------------------- text editing

@router.get("/api/files/text")
def read_text(request: Request, path: str):
    path = apath(request, path)
    if not os.path.isfile(path):
        core.fail("The file does not exist.", 404)
    if os.path.getsize(path) > 5 * 1024 * 1024:
        core.fail("The file is too large for the editor (max. 5 MB).", 413)
    with open(path, "rb") as f:
        raw = f.read()
    if b"\x00" in raw[:8192]:
        core.fail("Binary file, cannot be edited as text.", 415)
    try:
        text, enc = raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        text, enc = raw.decode("latin-1"), "latin-1"
    return {"path": path, "content": text, "encoding": enc, "writable": os.access(path, os.W_OK)}


@router.post("/api/files/text")
def write_text(request: Request, data: dict = Body(...)):
    path = wpath(request, data.get("path"))
    content = data.get("content")
    if not isinstance(content, str):
        core.fail("Missing content.")
    enc = data.get("encoding") or "utf-8"
    if enc not in ("utf-8", "latin-1"):
        enc = "utf-8"
    st = os.stat(path) if os.path.exists(path) else None
    tmp = path + ".lapi-tmp"
    with open(tmp, "w", encoding=enc, newline="") as f:
        f.write(content)
    if st:
        try:
            os.chmod(tmp, stat.S_IMODE(st.st_mode))
            if core.can_chown():
                os.chown(tmp, st.st_uid, st.st_gid)
        except OSError:
            pass
    os.replace(tmp, path)
    if not st:
        inherit_owner(path)
    return {"ok": True}


# archives

ARCHIVE_EXT = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz", ".gz", ".7z", ".rar")


def _archive_base(name):
    low = name.lower()
    for ext in sorted(ARCHIVE_EXT, key=len, reverse=True):
        if low.endswith(ext):
            return name[:-len(ext)] or name
    return name


def safe_extract_tar(tf, dest, job=None):
    if hasattr(tarfile, "data_filter"):
        tf.extractall(dest, filter="data")
        return
    safe = []
    for m in tf.getmembers():
        if m.isdev() or not _within(os.path.join(dest, m.name), dest):
            if job:
                job.log("Skipped: %s" % m.name)
            continue
        if (m.issym() or m.islnk()) and not _within(os.path.join(dest, os.path.dirname(m.name), m.linkname), dest):
            if job:
                job.log("Missing (outbound link): %s" % m.name)
            continue
        safe.append(m)
    tf.extractall(dest, members=safe)


def _extract_base(dest):
    """Folder for the working directory: dest itself, or its closest parent that the nobody user can get to
    (home folders are 0750 on Ubuntu, 7-Zip could not open anything in them)."""
    if not (core.is_root() and core.IS_LINUX):
        return dest
    base = "/"
    for part in [p for p in os.path.realpath(dest).split("/") if p]:
        nxt = os.path.join(base, part)
        if not os.stat(nxt).st_mode & 0o001:
            return base if base != "/" else tempfile.gettempdir()
        base = nxt
    return dest


def _nobody():
    try:
        import pwd
        pw = pwd.getpwnam("nobody")
        return pw.pw_uid, pw.pw_gid
    except (ImportError, KeyError):
        return 65534, 65534


def _others_can_read(path):
    """Can an unauthorized user access the file?"""
    try:
        if not os.stat(path).st_mode & stat.S_IROTH:
            return False
        d = os.path.dirname(os.path.abspath(path))
        while True:
            if not os.stat(d).st_mode & stat.S_IXOTH:
                return False
            if d == os.path.dirname(d):
                return True
            d = os.path.dirname(d)
    except OSError:
        return False


def _sanitize_tree(root, job):
    """After unpacking: external links, device files, and setuid bits removal."""
    for cur, dirs, files in core.walk(root):
        for n in dirs + files:
            p = os.path.join(cur, n)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                # absolute link to the target folder would point to the wrong location – keep it internal, relative
                if os.readlink(p).startswith("/") or not _within(p, root):
                    os.remove(p)
                    job.log("Unmounted (external link): %s" % os.path.relpath(p, root))
                    if n in dirs:
                        dirs.remove(n)
            elif not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)):
                os.remove(p)
                job.log("Removed (special file): %s" % os.path.relpath(p, root))
            elif st.st_mode & 0o6000:
                os.chmod(p, stat.S_IMODE(st.st_mode) & ~0o6000)


def _extract_external(job, build, archive, dest):
    """7z/unrar: these programs can follow symbolic links within an archive, allowing a malicious archive root to
    write anywhere. Therefore, we extract it into an empty temporary directory as a user without permissions
    (nobody), then inspect the contents, and only then place it in the target directory."""
    work = tempfile.mkdtemp(prefix=".kanos-extract-", dir=_extract_base(dest))
    try:
        out = os.path.join(work, "out")
        os.makedirs(out)
        src, prefix = archive, []
        if core.is_root() and core.IS_LINUX:  # Windows: 7-Zip restores no links unless -snl; the tree is checked below
            if not core.which("setpriv"):
                raise RuntimeError("To securely extract, setpriv (util-linux) is required.")
            uid, gid = _nobody()
            if not _others_can_read(archive):  # a nobody user cannot access: own copy
                src = os.path.join(work, "archive" + os.path.splitext(archive)[1].lower())
                shutil.copyfile(archive, src)
                os.chown(src, uid, gid)
            for p in (work, out):
                os.chown(p, uid, gid)
            os.chmod(work, 0o700)
            prefix = ["setpriv", "--reuid=%d" % uid, "--regid=%d" % gid, "--clear-groups", "--inh-caps=-all", "--"]
        rc = core.stream_command(job, prefix + build(src, out), env={"HOME": work})
        if rc != 0 and not os.listdir(out):
            raise RuntimeError("Mount failed.")
        _sanitize_tree(out, job)
        for n in os.listdir(out):
            try:
                os.rename(os.path.join(out, n), os.path.join(dest, n))
            except OSError as e:
                if e.errno != errno.EXDEV or os.path.lexists(os.path.join(dest, n)):
                    raise
                shutil.move(os.path.join(out, n), os.path.join(dest, n))  # dest is on another disk
        if rc != 0:
            raise RuntimeError("Unpacking failed with errors: intact files unpacked, "
                               "Missing invalid or dangerous elements (see log).")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _extract(path, dest, job):
    low = path.lower()
    if low.endswith(".zip"):
        with zipfile.ZipFile(path) as zf:
            members = zf.infolist()
            total = sum(m.file_size for m in members) or 1
            done = 0
            for m in members:
                if not _within(os.path.join(dest, m.filename), dest):
                    job.log("Missing (dangerous route): %s" % m.filename)
                    continue
                zf.extract(m, dest)
                done += m.file_size
                job.progress = min(0.999, done / float(total))
    elif tarfile.is_tarfile(path):
        with tarfile.open(path, "r:*") as tf:
            safe_extract_tar(tf, dest, job)
    elif low.endswith(".gz"):
        out = os.path.join(dest, os.path.basename(path)[:-3])
        with gzip.open(path, "rb") as fs, open(out, "wb") as fd:
            shutil.copyfileobj(fs, fd, 4 * 1024 * 1024)
    elif low.endswith((".7z", ".rar")):
        tool = core.which("7z") or core.which("7za") or core.which("7zz")
        if not tool and core.IS_WINDOWS:
            for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
                exe = os.path.join(base or "", "7-Zip", "7z.exe")
                if base and os.path.isfile(exe):
                    tool = exe
                    break
        if tool:
            build = lambda src, out: [tool, "x", "-y", "-o" + out, src]  # noqa: E731
        elif low.endswith(".rar") and core.which("unrar"):
            build = lambda src, out: ["unrar", "x", "-o+", src, out + "/"]  # noqa: E731
        else:
            raise RuntimeError("To extract, install 7-Zip (%s)." % ("winget install 7zip.7zip" if core.IS_WINDOWS else "apt install p7zip-full"))
        _extract_external(job, build, path, dest)
    else:
        raise RuntimeError("Unsupported archive format.")


@router.post("/api/files/extract")
def extract(request: Request, data: dict = Body(...)):
    path = apath(request, data.get("path"))
    if not os.path.isfile(path):
        core.fail("The file does not exist.", 404)
    parent = os.path.dirname(path)
    if is_system_path(parent):
        core.require_elevated(request)
    if core.IS_WINDOWS and path.lower().endswith((".7z", ".rar")) and core.current_user(request).get("role") != "admin":
        # Windows has no unprivileged account to run 7-Zip as (Linux uses nobody): 7z/rar stays with administrators
        core.fail("On Windows only administrators can extract 7z and rar archives.", 403)
    dest = unique_target(parent, _archive_base(os.path.basename(path)))

    def work(job):
        os.makedirs(dest)
        inherit_owner(dest)
        job.log("Extract here: %s" % dest)
        _extract(path, dest, job)
        if core.can_chown():
            st = os.stat(parent)
            for root, dirs, files in core.walk(dest):
                for n in dirs + files:
                    try:
                        os.lchown(os.path.join(root, n), st.st_uid, st.st_gid)
                    except OSError:
                        pass
        job.log("Done.")
        return {"dest": dest}

    job = core.jobs.start("Extracting: %s" % os.path.basename(path), work, kind="files",
                          owner=core.current_user(request).get("username"))
    return {"job": job.id}


@router.post("/api/files/compress")
def compress(request: Request, data: dict = Body(...)):
    paths = [apath(request, p) for p in data.get("paths") or []]
    if not paths:
        core.fail("No selected item.")
    parent = os.path.dirname(paths[0].rstrip("/"))
    if is_system_path(parent):
        core.require_elevated(request)
    name = valid_name(data.get("name") or (os.path.basename(paths[0]) + ".zip"))
    if not name.lower().endswith(".zip"):
        name += ".zip"
    target = unique_target(parent, name)
    confine = not core.is_admin(request)

    def work(job):
        total = sum(_tree_size(p) for p in paths) or 1
        done = 0
        job.progress = 0.0
        tmp = target + ".part"
        try:
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, allowZip64=True, compresslevel=6) as zf:
                for p in paths:
                    base = os.path.dirname(p.rstrip("/"))
                    items = []
                    if os.path.isdir(p):
                        for root, dirs, files in core.walk(p):
                            dirs[:] = [d for d in dirs if d not in TRASH_NAMES]
                            if not dirs and not files:
                                zf.writestr(os.path.relpath(root, base).replace(os.sep, "/") + "/", b"")
                            items += [os.path.join(root, f) for f in files]
                    else:
                        items = [p]
                    for full in items:
                        if not os.path.isfile(full):
                            continue
                        if confine and not _within(full, p):
                            job.log("Missing (link outside the folder): %s" % full)
                            continue
                        arc = os.path.relpath(full, base).replace(os.sep, "/")
                        zi = zipfile.ZipInfo.from_file(full, arc, strict_timestamps=False)
                        zi.compress_type = zipfile.ZIP_DEFLATED
                        with open(full, "rb") as src, zf.open(zi, "w", force_zip64=True) as dst:
                            while True:
                                chunk = src.read(4 * 1024 * 1024)
                                if not chunk:
                                    break
                                dst.write(chunk)
                                done += len(chunk)
                                job.progress = min(0.999, done / float(total))
            os.replace(tmp, target)
            inherit_owner(target)
        except BaseException:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise
        job.log("Created: %s" % target)
        return {"path": target}

    job = core.jobs.start("Compression: %s" % os.path.basename(target), work, kind="files",
                          owner=core.current_user(request).get("username"))
    return {"job": job.id}


# searching, size, occupancy

@router.get("/api/files/search")
def search(request: Request, path: str, q: str):
    root = apath(request, path)
    needle = q.strip().casefold()
    if len(needle) < 2:
        core.fail("At least 2 characters are required.")
    results, deadline, truncated = [], time.time() + 15, False
    skip = {"/proc", "/sys", "/dev", "/run"}
    for cur, dirs, files in core.walk(root):
        dirs[:] = [d for d in dirs if os.path.join(cur, d) not in skip and d not in TRASH_NAMES]
        for n in dirs + files:
            if needle in n.casefold():
                try:
                    results.append(entry_info(os.path.join(cur, n), n))
                except OSError:
                    continue
                if len(results) >= 300:
                    truncated = True
                    break
        if truncated or time.time() > deadline:
            truncated = True
            break
    return {"items": results, "truncated": truncated}


@router.get("/api/files/size")
def dir_size(request: Request, path: str):
    root = apath(request, path)
    total, count, deadline, partial = 0, 0, time.time() + 30, False
    if os.path.isfile(root):
        return {"size": os.path.getsize(root), "files": 1, "partial": False}
    for cur, dirs, files in core.walk(root):
        for f in files:
            try:
                total += os.lstat(os.path.join(cur, f)).st_size
                count += 1
            except OSError:
                pass
        if time.time() > deadline:
            partial = True
            break
    return {"size": total, "files": count, "partial": partial}


def _py_tree_size(path, dev, deadline):
    total = 0
    stack = [path]
    while stack:
        if time.time() > deadline:
            return total, True
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        if core.is_link(e.path):
                            continue
                        # Windows on a DirEntry.stat() st_dev value is always 0, we don't filter for file system there
                        if not core.IS_LINUX or st.st_dev == dev:
                            stack.append(e.path)
                    else:
                        total += st.st_size
        except OSError:
            continue
    return total, False


@router.get("/api/files/usage")
def usage(request: Request, path: str):
    """What is occupying space? The size of direct folders and files (does not exceed filesystem limits)."""
    root = apath(request, path)
    if not os.path.isdir(root):
        core.fail("The folder does not exist.", 404)
    entries = []
    with os.scandir(root) as it:
        for e in it:
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            entries.append((e, st))
    items, partial = [], False
    dirs = [e for e, st in entries if stat.S_ISDIR(st.st_mode)]
    for e, st in entries:
        if not stat.S_ISDIR(st.st_mode):
            items.append({"name": e.name, "path": e.path, "dir": False, "size": st.st_size})
    sizes = {}
    if dirs and core.IS_LINUX and core.which("du") and len(dirs) <= 3000:
        code, out, err = core.run(["du", "-xsb", "--"] + [e.path for e in dirs], timeout=300)
        for line in out.splitlines():
            size, _, p = line.partition("\t")
            if size.isdigit():
                sizes[p] = int(size)
        partial = code == 124
    deadline = time.time() + 90
    root_dev = os.stat(root).st_dev
    for e in dirs:
        if e.path in sizes:
            size = sizes[e.path]
        elif core.is_link(e.path) or os.stat(e.path, follow_symlinks=False).st_dev != root_dev:
            size = 0
        else:
            size, part = _py_tree_size(e.path, root_dev, deadline)
            partial = partial or part
        items.append({"name": e.name, "path": e.path, "dir": True, "size": size})
    items.sort(key=lambda i: -i["size"])
    return {"path": root, "items": items, "total": sum(i["size"] for i in items), "partial": partial}


@router.post("/api/files/chmod")
def chmod(request: Request, data: dict = Body(...)):
    path = wpath(request, data.get("path"))
    check_not_protected(request, path)
    mode_s = str(data.get("mode", "")).strip()
    if not mode_s or len(mode_s) > 4 or any(c not in "01234567" for c in mode_s):
        core.fail("Invalid permissions (e.g., 755).")
    mode = int(mode_s, 8)
    owner = str(data.get("owner") or "").strip()
    if mode & 0o6000 or owner.split(":")[0] in ("root", "0"):
        core.require_elevated(request)  # setuid/setgid or a root-owned file: a way to gain root
    targets = [path]
    if data.get("recursive") and os.path.isdir(path):
        for root, dirs, files in core.walk(path):
            targets += [os.path.join(root, n) for n in dirs + files]
    user, _, group = owner.partition(":")
    for t in targets:
        if core.is_link(t):
            continue
        os.chmod(t, mode)
        if owner:
            try:
                shutil.chown(t, user=user or None, group=group or None)
            except (LookupError, OSError) as e:
                core.fail("Owner modification failed: %s" % e)
    return {"ok": True}


# sharing links

def _links():
    return core.config.data.setdefault("share_links", [])


def _link_valid(link):
    if link.get("expires") and link["expires"] < time.time():
        return False
    if link.get("max") and link.get("downloads", 0) >= link["max"]:
        return False
    if not os.path.exists(link["path"]):
        return False
    # the shared element has not been replaced since (e.g., to a symbolic link pointing elsewhere)
    if link.get("real") and os.path.realpath(link["path"]) != link["real"]:
        return False
    # The creator still exists and can access it now (deleted user / revoked folder)
    owner = core.users().get(link.get("user"))
    if not owner:
        return False
    if owner.get("role") != "admin" and not any(_within(link["path"], r) for r in owner.get("roots") or []):
        return False
    return True


@router.get("/api/shares")
def shares_list(request: Request):
    user = core.current_user(request)
    out = []
    for l in _links():
        if user.get("role") != "admin" and l.get("user") != user.get("username"):
            continue
        item = dict(l)
        item["valid"] = _link_valid(l)
        out.append(item)
    return {"links": sorted(out, key=lambda l: -l.get("created", 0))}


@router.post("/api/shares")
def shares_create(request: Request, data: dict = Body(...)):
    path = apath(request, data.get("path"))
    if not os.path.exists(path):
        core.fail("Not found.", 404)
    try:
        days = max(0, min(int(data.get("days") or 0), 365))
        mx = max(0, min(int(data.get("max") or 0), 100000))
    except (TypeError, ValueError):
        core.fail("Invalid value.")
    link = {"token": secrets.token_urlsafe(18), "path": path, "real": os.path.realpath(path),
            "name": os.path.basename(path) or path,
            "dir": os.path.isdir(path), "created": time.time(), "expires": time.time() + days * 86400 if days else 0,
            "max": mx, "downloads": 0, "user": core.current_user(request).get("username")}
    with core.config.lock:
        _links().append(link)
        core.config.save()
    return link


@router.post("/api/shares/remove")
def shares_remove(request: Request, data: dict = Body(...)):
    user = core.current_user(request)
    token = data.get("token")
    with core.config.lock:
        before = len(_links())
        core.config.data["share_links"] = [
            l for l in _links() if not (l["token"] == token and (user.get("role") == "admin" or l.get("user") == user.get("username")))]
        if len(_links()) == before:
            core.fail("Not found.", 404)
        core.config.save()
    return {"ok": True}


def _find_link(token):
    for l in _links():
        if secrets.compare_digest(l["token"], str(token)):
            return l
    return None


SHARE_PAGE = """<!doctype html><html lang="hu"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><meta name="robots" content="noindex"><style>
body{{margin:0;min-height:100vh;display:grid;place-items:center;background:radial-gradient(900px 600px at 10% 0%,rgba(124,92,255,.3),transparent 60%),#080b12;
color:#e7eaf3;font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;padding:20px;box-sizing:border-box}}
.c{{width:420px;max-width:100%;background:rgba(18,22,33,.85);border:1px solid rgba(255,255,255,.1);border-radius:18px;padding:30px;text-align:center}}
h1{{font-size:19px;margin:12px 0 4px;word-break:break-word}}p{{color:#8b93a7;margin:4px 0}}
a.b{{display:inline-block;margin-top:20px;background:#7c5cff;color:#fff;text-decoration:none;padding:11px 26px;border-radius:10px;font-weight:600}}
.i{{width:56px;height:56px;border-radius:14px;margin:0 auto;display:grid;place-items:center;background:rgba(124,92,255,.18);font-size:28px}}
small{{display:block;margin-top:22px;color:#5d6577}}</style></head><body><div class="c">{body}<small>Megosztva KanOS-szal</small></div></body></html>"""


@router.get("/s/{token}")
def share_page(token: str):
    link = _find_link(token)
    if not link or not _link_valid(link):
        body = '⛔Invalid or expired link<br/>Request a new link from the sender.'
        return HTMLResponse(SHARE_PAGE.format(title="Expired link", body=body), status_code=404)
    if link["dir"]:
        size = "folder (downloaded as ZIP)"
    else:
        try:
            n = os.path.getsize(link["path"])
            size = "%.1f MB" % (n / 1048576.0) if n >= 1048576 else "%.1f KB" % (n / 1024.0)
        except OSError:
            size = ""
    exp = "Expires: %s" % time.strftime("%Y.%m.%d. %H:%M", time.localtime(link["expires"])) if link.get("expires") else ""
    body = '<div class="i">%s</div><h1>%s</h1><p>%s</p><p>%s</p><a class="b" href="/s/%s/dl">Download</a>' % (
        "📁" if link["dir"] else "📄", html.escape(link["name"]), html.escape(size), html.escape(exp), html.escape(token))
    return HTMLResponse(SHARE_PAGE.format(title=html.escape(link["name"]), body=body),
                        headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY"})


@router.get("/s/{token}/dl")
def share_download(token: str, request: Request):
    link = _find_link(token)
    if not link or not _link_valid(link):
        return HTMLResponse(SHARE_PAGE.format(title="Expired link", body='⛔Invalid or expired link'),
                            status_code=404)
    if not request.headers.get("range") or request.headers.get("range", "").startswith("bytes=0-"):
        with core.config.lock:
            link["downloads"] = link.get("downloads", 0) + 1
            core.config.save()
    if link["dir"]:
        return StreamingResponse(zip_stream([link["path"]], confine=True), media_type="application/zip",
                                 headers={"Content-Disposition": content_disposition("attachment", link["name"] + ".zip")})
    return serve_file(request, link["path"], True)
