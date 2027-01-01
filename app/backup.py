"""Backups (scheduled tar.gz archives, restore) and automated maintenance."""
import datetime
import os
import re
import tarfile
import threading
import time
import uuid

from fastapi import APIRouter, Body, Request

import core

router = APIRouter(route_class=core._path_route_class())

NAME_RE = re.compile(r"^[A-Za-z0-9áéíóöőúüűÁÉÍÓÖŐÚÜŰ _.-]{1,40}$")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_running = set()
_run_lock = threading.Lock()


def _backups():
    return core.config.data.setdefault("backups", [])


def _find(bid):
    for b in _backups():
        if b["id"] == bid:
            return b
    core.fail("Backup not found.", 404)


def _slug(name):
    table = str.maketrans("áéíóöőúüűÁÉÍÓÖŐÚÜŰ ", "aeiooouuuAEIOOOUUU-")
    s = re.sub(r"[^a-z0-9_.-]+", "-", name.translate(table).lower()).strip("-.")
    return s or "mentes"


def prefix(b):
    return "kanos-%s-" % _slug(b["name"])


def archives(b):
    out = []
    dest = b.get("dest")
    if not dest or not os.path.isdir(dest):
        return out
    pre = tuple(prefix(b).replace("kanos", n, 1) for n in ("kanos",) + core.OLD_NAMES)
    for n in os.listdir(dest):
        if n.startswith(pre) and n.endswith(".tar.gz"):
            p = os.path.join(dest, n)
            try:
                st = os.stat(p)
            except OSError:
                continue
            out.append({"name": n, "path": p, "size": st.st_size, "mtime": st.st_mtime})
    out.sort(key=lambda a: a["name"][a["name"].index("-"):], reverse=True)  # by date, whatever name it starts with
    return out


def _norm(p):
    """Absolute folder path; on Windows through the file manager's checks (drive letter, no ADS / device names)."""
    p = str(p or "").strip()
    if core.IS_WINDOWS:
        import files
        if not p:
            core.fail("Absolute path required: %s" % p)
        p = files.norm(p)
        if p == "/":
            core.fail("Choose a folder on a drive.")
        return p
    return os.path.normpath(p) if p else p


def _clean(data, existing=None):
    b = dict(existing or {})
    name = str(data.get("name", b.get("name", ""))).strip()
    if not NAME_RE.match(name):
        core.fail("Name 1-40 characters (letter, number, space, . _ -).")
    sources = [_norm(s) for s in data.get("sources", b.get("sources", [])) if str(s).strip()]
    include = bool(data.get("include_kanos", b.get("include_kanos", True)))
    if not sources and not include:
        core.fail("Specify at least one folder to save.")
    for s in sources:
        if core.IS_LINUX and not s.startswith("/"):
            core.fail("Absolute path required: %s" % s)
        if not os.path.exists(s):
            core.fail("The folder does not exist: %s" % s)
        if core.IS_LINUX and s in ("/", "/proc", "/sys", "/dev", "/run"):
            core.fail("This folder cannot be backed up: %s" % s)
    dest = _norm(data.get("dest", b.get("dest", "")))
    if core.IS_LINUX and not dest.startswith("/"):
        core.fail("The target directory should be an absolute path.")
    schedule = data.get("schedule", b.get("schedule", "daily"))
    if schedule not in ("manual", "daily", "weekly"):
        core.fail("Invalid schedule.")
    at = str(data.get("time", b.get("time", "03:00")))
    if not TIME_RE.match(at):
        core.fail("The date/time format is HH:MM (e.g., 03:00).")
    try:
        weekday = int(data.get("weekday", b.get("weekday", 6)))
        keep = int(data.get("keep", b.get("keep", 7)))
    except (TypeError, ValueError):
        core.fail("Invalid value.")
    if not 0 <= weekday <= 6 or not 1 <= keep <= 365:
        core.fail("Invalid day or retention number (1-365).")
    b.update(name=name, sources=sources, dest=dest, schedule=schedule, time=at, weekday=weekday, keep=keep,
             stop_apps=bool(data.get("stop_apps", b.get("stop_apps", False))), include_kanos=include)
    return b


@router.get("/api/backups")
def backups_list():
    out = []
    for b in _backups():
        item = dict(b)
        item["archives"] = archives(b)
        item["running"] = b["id"] in _running
        item["next"] = next_run(b)
        out.append(item)
    return {"backups": out}


def _confirm_sensitive(request, b):
    """A backup that packs KanOS's own data or secret files into a readable archive needs password confirmation."""
    import files
    if b.get("include_kanos") or any(files.is_secret_path(s) or any(files.is_secret_path(x) for x in (files.WIN_SECRET_DIRS if core.IS_WINDOWS else files.SECRET_DIRS)
                                                                     if os.path.normcase(x).startswith(os.path.normcase(s).rstrip(os.sep) + os.sep))
                                      for s in b["sources"]):
        core.require_elevated(request)


@router.post("/api/backups")
def backups_create(request: Request, data: dict = Body(...)):
    b = _clean(data)
    _confirm_sensitive(request, b)
    # due to "armed" mode, scheduled times before creation will not start an immediate backup
    b.update(id=uuid.uuid4().hex[:10], created=time.time(), last_run=0, last_status=None, armed=time.time())
    with core.config.lock:
        _backups().append(b)
        core.config.save()
    return b


@router.put("/api/backups/{bid}")
def backups_update(request: Request, bid: str, data: dict = Body(...)):
    b = _find(bid)
    new = _clean(data, b)
    if new.get("include_kanos") != b.get("include_kanos") or new["sources"] != b.get("sources"):
        _confirm_sensitive(request, new)
    with core.config.lock:
        b.update(new)
        b["armed"] = time.time()
        core.config.save()
    return b


@router.post("/api/backups/{bid}/delete")
def backups_delete(bid: str):
    _find(bid)
    with core.config.lock:
        core.config.data["backups"] = [b for b in _backups() if b["id"] != bid]
        core.config.save()
    return {"ok": True}


@router.post("/api/backups/{bid}/run")
def backups_run(bid: str):
    b = _find(bid)
    job = start_backup(b)
    if not job:
        core.fail("This backup is already running.", 409)
    return {"job": job.id}


def _find_archive(path):
    path = os.path.normpath(str(path))
    for b in _backups():
        for a in archives(b):
            if os.path.normpath(a["path"]) == path:
                return b, a
    core.fail("The archive was not found.", 404)


@router.get("/api/backups/download")
def backups_download(request: Request, archive: str):
    import files
    b, _a = _find_archive(archive)
    if b.get("include_kanos"):
        core.require_elevated(request)  # contains accounts, sessions and keys
    return files.serve_file(request, archive, True)


@router.post("/api/backups/archive/delete")
def archive_delete(data: dict = Body(...)):
    _b, a = _find_archive(data.get("archive"))
    os.remove(a["path"])
    return {"ok": True}


@router.post("/api/backups/restore")
def backups_restore(data: dict = Body(...)):
    import files
    b, a = _find_archive(data.get("archive"))
    mode = data.get("mode", "folder")
    if mode == "original":
        target = "/" if core.IS_LINUX else os.path.splitdrive(core.DATA_DIR)[0] + os.sep
    else:
        target = files.norm(data.get("folder") or "")
        if not os.path.isdir(target):
            core.fail("The target directory does not exist.")
        target = files.unique_target(target, a["name"].replace(".tar.gz", ""))
    stop = bool(data.get("stop_apps")) and mode == "original"

    def work(job):
        stopped = _stop_apps(job) if stop else []
        try:
            os.makedirs(target, exist_ok=True)
            job.log("Restore: %s → %s" % (a["name"], target))
            with tarfile.open(a["path"], "r:gz") as tf:
                _extract(tf, target, mode == "original")
            job.log("Done.")
        finally:
            _start_apps(job, stopped)
        core.events.add("ok", "Backup complete", "%s → %s" % (a["name"], target), "backup")
        return {"target": target}

    job = core.jobs.start("Backup: %s" % a["name"], work, kind="backup")
    return {"job": job.id, "target": target}


# backup execution

def _managed_running():
    import dock
    names = []
    by_project = {}
    for c in dock.list_containers():
        if c["project"] and c["state"] == "running":
            by_project[c["project"]] = True
    if os.path.isdir(core.APPS_DIR):
        for n in sorted(os.listdir(core.APPS_DIR)):
            if by_project.get(n) and dock.find_compose(os.path.join(core.APPS_DIR, n)):
                names.append(n)
    return names


def _stop_apps(job):
    import dock
    stopped = []
    for n in _managed_running():
        try:
            base, cwd = dock.stack_command(n)
        except Exception:
            continue
        job.log("Application shutdown: %s" % n)
        if core.stream_command(job, base + ["stop"], cwd=cwd) == 0:
            stopped.append(n)
    return stopped


def _start_apps(job, names):
    import dock
    for n in names:
        try:
            base, cwd = dock.stack_command(n)
            job.log("Application start: %s" % n)
            core.stream_command(job, base + ["up", "-d"], cwd=cwd)
        except Exception as e:
            job.log("Failed to start (%s): %s" % (n, e))


DRIVE_RE = re.compile(r"^@([A-Za-z])(?:/|$)")


def _arcname(path):
    """Name in the archive. Windows: folders of another drive than the system's go under "@D/", so that a restore to the
    original place finds the right drive (and C:\\Media does not mix with D:\\Media)."""
    drive, rest = os.path.splitdrive(path)
    rest = rest.replace("\\", "/").lstrip("/")
    home = os.path.splitdrive(core.DATA_DIR)[0]
    if core.IS_WINDOWS and len(drive) == 2 and drive.upper() != home.upper():
        return ("@%s/%s" % (drive[0].upper(), rest)).rstrip("/")
    return rest or "."


def _extract(tf, target, original):
    """Unpacks into the target; "original" on Windows: the entries under "@D/" go back to their own drive."""
    def unpack(members, where):
        if hasattr(tarfile, "tar_filter"):
            tf.extractall(where, members=members, filter="tar", numeric_owner=True)
        else:
            safe = [m for m in members if not m.isdev() and not os.path.isabs(m.name)
                    and ".." not in m.name.replace("\\", "/").split("/")]
            tf.extractall(where, members=safe, numeric_owner=True)

    # Archives made before the project was renamed: its own data belongs to the present data folder
    here = _arcname(core.DATA_DIR)
    old_dirs = [here[:-len("kanos")] + n for n in core.OLD_NAMES] if original and here.lower().endswith("/kanos") else []

    def moved(name):
        for o in old_dirs:
            if name.lower() == o.lower() or name.lower().startswith(o.lower() + "/"):
                return here + name[len(o):]
        return name

    drives, rest = {}, []
    for m in tf.getmembers():
        m.name = moved(m.name)
        if m.islnk():
            m.linkname = moved(m.linkname)
        hit = DRIVE_RE.match(m.name) if original and core.IS_WINDOWS else None
        if not hit:
            rest.append(m)
            continue
        m.name = m.name[3:] or "."
        if m.islnk() and DRIVE_RE.match(m.linkname):
            m.linkname = m.linkname[3:]
        drives.setdefault(hit.group(1).upper() + ":\\", []).append(m)
    for d in drives:
        if not os.path.isdir(d):
            raise RuntimeError("The %s drive is not available - nothing was restored." % d[:2])
    unpack(rest, target)
    for d, members in drives.items():
        unpack(members, d)


def _walk_files(src, excludes):
    """(full path, relative name) pairs, excluding excluded directories; does not follow symbolic links."""
    import files
    if not os.path.isdir(src) or core.is_link(src):
        yield src
        return
    for root, dirs, fnames in core.walk(src):
        dirs[:] = [d for d in dirs if not any(os.path.join(root, d) == e or os.path.join(root, d).startswith(e + os.sep)
                                              for e in excludes) and d not in files.TRASH_NAMES]
        yield root
        for f in fnames:
            yield os.path.join(root, f)


def run_backup(b, job):
    import files
    dest = b["dest"]
    os.makedirs(dest, exist_ok=True)
    sources = list(b["sources"])
    if b.get("include_kanos"):
        sources.append(core.DATA_DIR)
    excludes = [os.path.normpath(dest), os.path.normpath(os.path.join(core.DATA_DIR, "trash")),
                os.path.normpath(os.path.join(core.DATA_DIR, "docker-cli"))]  # Windows: copied Docker programs
    total = sum(files._tree_size(s) for s in sources) or 1
    job.progress = 0.0
    stamp = time.strftime("%Y%m%d-%H%M%S")
    final = os.path.join(dest, "%s%s.tar.gz" % (prefix(b), stamp))
    tmp = final + ".part"
    stopped = _stop_apps(job) if b.get("stop_apps") else []
    done = skipped = 0
    try:
        with tarfile.open(tmp, "w:gz", compresslevel=3) as tf:
            for src in sources:
                job.log("Backup: %s" % src)
                for path in _walk_files(src, excludes):
                    try:
                        tf.add(path, arcname=_arcname(path), recursive=False)
                        if os.path.isfile(path) and not core.is_link(path):
                            done += os.path.getsize(path)
                            job.progress = min(0.99, done / float(total))
                    except OSError as e:
                        skipped += 1
                        if skipped <= 50:
                            job.log("Skipped: %s (%s)" % (path, e.strerror or e))
        os.replace(tmp, final)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    finally:
        _start_apps(job, stopped)
    size = os.path.getsize(final)
    job.log("Archive: %s (%.1f MB)%s" % (final, size / 1048576.0, ", %d items skipped" % skipped if skipped else ""))
    old = archives(b)[b.get("keep", 7):]
    for a in old:
        try:
            os.remove(a["path"])
            job.log("Old backup deleted: %s" % a["name"])
        except OSError:
            pass
    return {"archive": final, "size": size, "skipped": skipped}


def start_backup(b):
    with _run_lock:
        if b["id"] in _running:
            return None
        _running.add(b["id"])

    def work(job):
        import admin
        try:
            res = run_backup(b, job)
            with core.config.lock:
                b.update(last_run=time.time(), last_status="ok", last_size=res["size"], last_error=None)
                core.config.save()
            core.events.add("ok", "Backup complete: %s" % b["name"], "%.1f MB" % (res["size"] / 1048576.0), "backup")
            return res
        except Exception as e:
            with core.config.lock:
                b.update(last_run=time.time(), last_status="error", last_error=str(e))
                core.config.save()
            admin.notify("Backup failed: %s" % b["name"], str(e), "err", "backup", flag="backups")
            raise
        finally:
            _running.discard(b["id"])

    return core.jobs.start("Backup: %s" % b["name"], work, kind="backup", notify=False)


# scheduler

def last_occurrence(hhmm, weekday=None, now=None):
    hh, mm = (int(x) for x in hhmm.split(":"))
    now = now or datetime.datetime.now()
    cand = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if cand > now:
        cand -= datetime.timedelta(days=1)
    if weekday is not None:
        while cand.weekday() != weekday:
            cand -= datetime.timedelta(days=1)
    return cand.timestamp()


def next_run(b):
    if b.get("schedule") == "manual":
        return None
    last = last_occurrence(b["time"], b["weekday"] if b["schedule"] == "weekly" else None)
    return last + (7 if b["schedule"] == "weekly" else 1) * 86400


def due(occurrence, last, armed):
    return occurrence > max(last or 0, armed or 0)


class Scheduler(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True, name="scheduler")

    def run(self):
        time.sleep(30)
        if not core.config.state("auto_armed"):
            core.config.set_state("auto_armed", time.time())
        while True:
            try:
                self.tick()
            except Exception as e:
                core.events.add("err", "Scheduled task error", str(e), "system")
            time.sleep(30)

    def _auto_due(self, key, hhmm, weekday=None):
        occ = last_occurrence(hhmm, weekday)
        if due(occ, core.config.state(key), core.config.state("auto_armed")):
            core.config.set_state(key, time.time())
            return True
        return False

    def tick(self):
        for b in list(_backups()):
            if b.get("schedule") in ("daily", "weekly") and b["id"] not in _running:
                occ = last_occurrence(b["time"], b["weekday"] if b["schedule"] == "weekly" else None)
                if due(occ, b.get("last_run"), b.get("armed")):
                    start_backup(b)
        auto = core.config.settings["automation"]
        if auto.get("update_check") and self._auto_due("auto_update_check", "06:00"):
            threading.Thread(target=self._update_check, daemon=True).start()
        if auto.get("trash_days") and self._auto_due("auto_trash", "03:30"):
            import files
            n = files.purge_trash(int(auto["trash_days"]))
            if n:
                core.events.add("info", "Empty trash", "%d old item permanently deleted" % n, "system")
        if auto.get("system_updates") and self._auto_due("auto_system_updates", "03:00", 6):
            import admin
            try:
                admin.start_upgrade("Automatic system update", bool(auto.get("system_reboot")))
            except Exception as e:
                core.events.add("err", "Automatic system update failed", str(e), "system")
        if auto.get("app_updates") and self._auto_due("auto_app_updates", "04:00", 6):
            self._update_apps()
        if auto.get("repo_updates", True) and time.time() - getattr(self, "_repo_last", 0) > 900:
            self._repo_last = time.time()
            threading.Thread(target=self._follow_repos, daemon=True).start()
        if auto.get("firewall_sync", True) and time.time() - getattr(self, "_fw_last", 0) > 300:
            self._fw_last = time.time()
            import firewall
            try:
                firewall.sync_ports()
            except Exception as e:
                core.events.add("warn", "Firewall synchronization failed", str(e), "security")
        if auto.get("docker_prune") and self._auto_due("auto_prune", "05:00", 6) and self._docker():
            core.jobs.command("Automatic Docker cleanup", ["docker", "image", "prune", "-f"], kind="docker")

    @staticmethod
    def _docker():
        import dock
        return dock.docker_available()

    @staticmethod
    def _follow_repos():
        import dock
        try:
            dock.follow_repos()
        except Exception as e:
            core.events.add("warn", "Repository update check failed", str(e), "docker")

    @staticmethod
    def _update_check():
        import admin
        try:
            pkgs = admin.check_updates()
        except Exception as e:
            core.events.add("warn", "Update check failed", str(e), "system")
            return
        if pkgs:
            admin.notify("Updates are available", "%d packages can be updated." % len(pkgs), "info", "system",
                         flag="updates")

    @staticmethod
    def _update_apps():
        import dock

        def work(job):
            names = [n for n in sorted(os.listdir(core.APPS_DIR)) if dock.find_compose(os.path.join(core.APPS_DIR, n))]
            for n in names:
                base, cwd = dock.stack_command(n)
                job.log("== %s ==" % n)
                for step in dock.update_steps(n):
                    if core.stream_command(job, base + step, cwd=cwd) != 0:
                        break
            core.stream_command(job, ["docker", "image", "prune", "-f"])
        if dock.docker_available():
            core.jobs.start("Automatic application updates", work, kind="docker")


scheduler = Scheduler()
