"""MergeFS (mergerfs): Combines multiple disks as a single shared folder, without formatting. Files remain on their
original disks (each disk remains readable individually); the merged folder shows the contents of the disks
together, and new files are written to one of the disks according to the chosen rules. If a disk fails, only the
files on it are lost. Each merge is a "lapios-pool-<name>" systemd service: it waits for the disks to be ready
upon startup (without mergerfs writing to empty mount folders – the root disk –), and starts before Docker, so
that applications can already see the ready folder."""
import os
import re
import time

import psutil
from fastapi import APIRouter, Body

import core
import storage

router = APIRouter()

UNIT_PREFIX = "lapios-pool-"
UNIT_DIR = "/etc/systemd/system"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,30}$")
PATH_RE = re.compile(r"^/[A-Za-z0-9._/-]{1,200}$")  # The : is a mergerfs mount point, spaces are prohibited due to systemd
MOUNT_PREFIXES = ("/mnt/", "/media/", "/DATA/", "/srv/")
SYSTEM_MOUNTS = ("/", "/boot", "/boot/efi", "/usr", "/var", "/home", "/opt")
POLICIES = {
    "mfs": "Most free space – the new file will be placed on the disk with the most space",
    "epmfs": "Existing folder – the new file will be placed where its folder already exists (e.g., a series remains on a disk)",
    "ff": "Loading in progress – loading the first disk until the minimum free space is depleted, then the next one",
}
WAIT_SECONDS = 120


# Help

def _load():
    return dict(core.config.data.get("pools") or {})


def _save(pools):
    with core.config.lock:
        core.config.data["pools"] = pools
        core.config.save()


def _unit(name):
    return UNIT_PREFIX + name + ".service"


def _unit_path(name):
    return os.path.join(UNIT_DIR, _unit(name))


def mount_of(path):
    """The mount point where the path resides."""
    p = os.path.realpath(path)
    while not os.path.ismount(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    return p


def _fuse_unmount(mp):
    fm = core.which("fusermount3") or core.which("fusermount") or "fusermount"
    core.run([fm, "-uz", mp], timeout=30)


def mergerfs():
    return core.which("mergerfs")


def validate(name, mountpoint, branches, policy, minfree, pools, mounts=None):
    """Input validation. mounts: {mount point: file system} – can be used for testing."""
    if not NAME_RE.match(name or ""):
        core.fail("The name can only be lowercase, numbers, '-' and '_' characters (max. 31 characters).")
    if name in pools:
        core.fail("An existing pool with that name already exists.", 409)
    if policy not in POLICIES:
        core.fail("Unknown placement rule.")
    if not isinstance(minfree, int) or not 1 <= minfree <= 10000:
        core.fail("The minimum free space should be between 1 and 10000 GB.")
    mountpoint = os.path.normpath(mountpoint or "")
    if not PATH_RE.match(mountpoint) or not mountpoint.startswith(MOUNT_PREFIXES):
        core.fail("The shared folder should be located under /mnt, /media, /DATA or /srv, and should only contain letters, numbers, '.', '-', '_' "
                  "include (space)")
    if os.path.ismount(mountpoint) or (os.path.isdir(mountpoint) and os.listdir(mountpoint)):
        core.fail("The shared folder is already in use or not empty: %s" % mountpoint)
    if os.path.exists(mountpoint) and not os.path.isdir(mountpoint):
        core.fail("A file exists at the shared folder location: %s" % mountpoint)
    if any(p["mountpoint"] == mountpoint for p in pools.values()):
        core.fail("This folder is already part of another pool.")
    if mounts is None:
        mounts = {p.mountpoint: p.fstype for p in psutil.disk_partitions(all=True)}
    if not isinstance(branches, list) or len(branches) < 2:
        core.fail("Select at least two drives (folders).")
    clean, devs = [], set()
    for b in branches:
        b = os.path.normpath(str(b or ""))
        if not PATH_RE.match(b):
            core.fail("Invalid route (must not contain spaces or ':') %s" % b)
        if not os.path.isdir(b):
            core.fail("The folder does not exist: %s" % b)
        mp = mount_of(b)
        if mp in SYSTEM_MOUNTS or mp not in mounts:
            core.fail("The %s is on the system disk – only a separate disk (or its folder) can be pooled." % b)
        if mounts[mp].startswith("fuse") or mounts[mp] in storage.NET_FS:
            core.fail("The %s is on a network or FUSE drive – only local disk pooling is supported." % b)
        dev = os.stat(b).st_dev
        if dev in devs:
            core.fail("Two selected folders are on the same disk – choose one per disk.")
        devs.add(dev)
        for other in [mountpoint] + [p["mountpoint"] for p in pools.values()]:
            if b == other or b.startswith(other + "/") or other.startswith(b + "/"):
                core.fail("The %s overlaps with a pooled folder (%s)." % (b, other))
        clean.append(b)
    return mountpoint, clean


def unit_text(name, p, mounts):
    """Describes the service. mounts: mount points under branches (expects these on startup)."""
    opts = ("cache.files=off,dropcacheonclose=true,category.create=%s,minfreespace=%dG,moveonenospc=true,"
            "allow_other,fsname=lapios-%s" % (p["policy"], p["minfree"], name))
    fm = core.which("fusermount3") or core.which("fusermount") or "/bin/fusermount"
    # the systemd would replace the $ symbol itself, therefore $$ (the shell receives the $ symbol this way)
    wait = ("/bin/sh -c 'for m in %s; do i=0; until mountpoint -q \"$$m\"; do i=$$((i+1)); "
            "if [ $i -gt %d ]; then echo \"The disk is not mounted: $m\"; exit 1; fi; sleep 2; done; done"
            % (" ".join(mounts), WAIT_SECONDS // 2))
    return """[Unit]
Description=LapiOS drive pool: {name}
After=local-fs.target
Before=docker.service
RequiresMountsFor={mounts}

[Service]
Type=forking
ExecStartPre={wait}
ExecStartPre=-{fm} -uz {mp}
ExecStartPre=/bin/mkdir -p {mp}
ExecStart={mergerfs} -o {opts} {branches} {mp}
ExecStop=-{fm} -uz {mp}
Restart=on-failure
RestartSec=15
TimeoutStartSec={timeout}

[Install]
WantedBy=multi-user.target
""".format(name=name, mounts=" ".join(mounts), wait=wait, fm=fm, mp=p["mountpoint"], opts=opts,
           mergerfs=mergerfs() or "/usr/bin/mergerfs", branches=":".join(p["branches"]), timeout=WAIT_SECONDS + 60)


def _state(name):
    code, out, _ = core.run(["systemctl", "is-active", _unit(name)], timeout=10)
    return out.strip() or "unknown"


def _last_error(name):
    _c, out, _e = core.run(["journalctl", "-u", _unit(name), "-n", "8", "--no-pager", "-o", "cat"], timeout=10)
    return "\n".join(out.strip().splitlines()[-4:])[:600]


def _usage(path):
    try:
        u = psutil.disk_usage(path)
        return {"total": u.total, "used": u.used, "free": u.free, "percent": u.percent}
    except OSError:
        return None


def _containers_using(mountpoint):
    """Containers that use the pooled folder (or one of its subfolders)."""
    try:
        import dock
        out = []
        for c in dock.list_containers():
            d = dock.api().inspect_container(c["id"])
            for m in d.get("Mounts") or []:
                src = m.get("Source") or ""
                if src == mountpoint or src.startswith(mountpoint + "/"):
                    out.append(c["name"])
                    break
        return out
    except Exception:
        return []


# endpoints

@router.get("/api/storage/pools")
def pools_list():
    out = []
    for name, p in sorted(_load().items()):
        mounted = os.path.ismount(p["mountpoint"])
        out.append(dict(p, name=name, policy_label=POLICIES.get(p["policy"], p["policy"]), state=_state(name),
                        mounted=mounted, usage=_usage(p["mountpoint"]) if mounted else None,
                        error=None if mounted else _last_error(name),
                        branch_info=[{"path": b, "mounted": os.path.ismount(mount_of(b)) and mount_of(b) != "/",
                                      "usage": _usage(b)} for b in p["branches"]]))
    # selectable local data disks (without the system disk)
    candidates = []
    fixed = storage.fstab_mountpoints()
    for part in psutil.disk_partitions(all=False):
        mp = part.mountpoint
        if mp in SYSTEM_MOUNTS or mp.startswith(("/boot", "/snap", "/var/lib/docker")) or part.fstype in ("vfat", "squashfs"):
            continue
        if any(mp == p["mountpoint"] for p in _load().values()):
            continue
        candidates.append({"mountpoint": mp, "device": part.device, "fstype": part.fstype, "usage": _usage(mp),
                           "persistent": mp in fixed})
    return {"pools": out, "candidates": candidates, "mergerfs": bool(mergerfs()), "policies": POLICIES}


@router.post("/api/storage/pools")
def pool_create(data: dict = Body(...)):
    if not core.IS_LINUX:
        core.fail("Supported only on Linux.")
    if not mergerfs():
        core.fail("The mergerfs is not installed.", 412)
    pools = _load()
    name = str(data.get("name") or "").strip()
    try:
        minfree = int(data.get("minfree", 10))
    except (TypeError, ValueError):
        minfree = 0
    mp, branches = validate(name, str(data.get("mountpoint") or "/mnt/" + name), data.get("branches"),
                            str(data.get("policy") or "mfs"), minfree, pools)
    mounts = sorted({mount_of(b) for b in branches})
    added = [m for m in mounts if storage.persist_mount(m)]  # mount the disks even after restart
    p = {"mountpoint": mp, "branches": branches, "policy": str(data.get("policy") or "mfs"), "minfree": minfree,
         "created": time.time()}
    with open(_unit_path(name), "w", encoding="utf-8") as f:
        f.write(unit_text(name, p, mounts))
    core.run(["systemctl", "daemon-reload"], timeout=30)
    os.makedirs(mp, exist_ok=True)
    code, out, err = core.run(["systemctl", "enable", "--now", _unit(name)], timeout=WAIT_SECONDS + 30)
    end = time.time() + 15
    while code == 0 and time.time() < end and not os.path.ismount(mp):
        time.sleep(0.5)
    if not os.path.ismount(mp):
        msg = _last_error(name) or (err or out).strip()
        core.run(["systemctl", "disable", "--now", _unit(name)], timeout=60)
        os.remove(_unit_path(name))
        core.run(["systemctl", "daemon-reload"], timeout=30)
        try:
            os.rmdir(mp)
        except OSError:
            pass
        core.fail("The pool merge did not start:\n%s" % msg)
    uid, gid = core.first_user_ids()
    try:  # The pooled folder's root should be the user's primary, (branch roots are not affected)
        os.chown(mp, uid, gid)
    except OSError:
        pass
    pools[name] = p
    _save(pools)
    core.events.add("ok", "Volume pool created", "%s → %s" % (" + ".join(branches), mp), "storage")
    storage.psutil_cache_reset()
    return {"ok": True, "name": name, "mountpoint": mp, "persisted": added}


@router.post("/api/storage/pools/{name}/remove")
def pool_remove(name: str, data: dict = Body(None)):
    pools = _load()
    p = pools.get(name)
    if not p:
        core.fail("No such pool found.", 404)
    users = _containers_using(p["mountpoint"])
    if users and not (data or {}).get("force"):
        core.fail("These applications use the pooled folder: %s. Disable them first. "
                  "Otherwise, writing to the system disk would be performed after pooling is removed." % ", ".join(users), 409)
    core.run(["systemctl", "disable", "--now", _unit(name)], timeout=90)
    if os.path.ismount(p["mountpoint"]):
        _fuse_unmount(p["mountpoint"])
    if os.path.ismount(p["mountpoint"]):
        core.fail("The pooled volume cannot be unmounted (something is still using it).")
    if os.path.exists(_unit_path(name)):
        os.remove(_unit_path(name))
    core.run(["systemctl", "daemon-reload"], timeout=30)
    core.run(["systemctl", "reset-failed", _unit(name)], timeout=10)
    try:
        os.rmdir(p["mountpoint"])  # only if empty (the unmounted volume must be empty)
    except OSError:
        pass
    pools.pop(name)
    _save(pools)
    core.events.add("ok", "Pool merged", "%s(The files remained on the disks)" % name, "storage")
    storage.psutil_cache_reset()
    return {"ok": True}


@router.post("/api/storage/pools/{name}/restart")
def pool_restart(name: str):
    if name not in _load():
        core.fail("No such pool found.", 404)
    code, out, err = core.run(["systemctl", "restart", _unit(name)], timeout=WAIT_SECONDS + 30)
    if code != 0:
        core.fail("Restart failed:\n%s" % (_last_error(name) or (err or out).strip()))
    return {"ok": True}
