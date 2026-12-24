"""Storage: Disks, SMART status, Mount/Unmount, Samba shares."""
import json
import os
import re
import shutil
import time

import psutil
from fastapi import APIRouter, Body, Request

import core

router = APIRouter()

NO_MOUNT_FS = {"swap", "LVM2_member", "linux_raid_member", "crypto_LUKS", "zfs_member", "bcache", ""}
NO_UNIX_PERM_FS = {"vfat", "exfat", "ntfs", "ntfs3", "fuseblk"}
FSTAB = "/etc/fstab"
FSTAB_TAG = "# lapios"


def _bool(v):
    return v in (True, 1, "1", "true")


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def lsblk():
    cols = "NAME,KNAME,PATH,SIZE,TYPE,FSTYPE,MOUNTPOINT,LABEL,UUID,MODEL,SERIAL,ROTA,TRAN,RM,VENDOR"
    code, out, err = core.run(["lsblk", "-J", "-b", "-o", cols], timeout=20)
    if code != 0:  # old util-linux: no PATH column
        code, out, err = core.run(["lsblk", "-J", "-b", "-o", cols.replace("PATH,", "")], timeout=20)
    if code != 0:
        core.fail("lsblk is not executable: %s" % (err or out).strip(), 501)
    try:
        data = json.loads(out)
    except ValueError:
        core.fail("The lsblk output cannot be interpreted.", 500)
    return data.get("blockdevices") or []


def _node(d):
    path = d.get("path") or "/dev/" + (d.get("kname") or d.get("name"))
    mp = d.get("mountpoint")
    usage = None
    if mp and mp != "[SWAP]":
        try:
            u = psutil.disk_usage(mp)
            usage = {"total": u.total, "used": u.used, "free": u.free, "percent": u.percent}
        except OSError:
            pass
    return {
        "name": d.get("name"), "path": path, "size": _int(d.get("size")), "type": d.get("type"),
        "fstype": d.get("fstype") or "", "mountpoint": mp or "", "label": d.get("label") or "",
        "uuid": d.get("uuid") or "", "model": (d.get("model") or "").strip(),
        "serial": (d.get("serial") or "").strip(), "vendor": (d.get("vendor") or "").strip(),
        "rotational": _bool(d.get("rota")), "removable": _bool(d.get("rm")), "tran": d.get("tran") or "",
        "usage": usage, "children": [_node(c) for c in d.get("children") or []],
    }


def _flatten(nodes):
    for n in nodes:
        yield n
        for c in _flatten(n["children"]):
            yield c


@router.get("/api/storage/disks")
def disks():
    nodes = [_node(d) for d in lsblk() if d.get("type") not in ("loop", "ram", "rom", "zram")
             and not str(d.get("name", "")).startswith(("zram", "loop"))]
    fixed = fstab_mountpoints()
    for n in _flatten(nodes):  # Mounted, but will not mount automatically after restart?
        n["persistent"] = not n["mountpoint"] or n["mountpoint"] == "[SWAP]" or n["mountpoint"] in fixed
    return {"disks": nodes, "smartctl": core.which("smartctl") is not None}


def fstab_mountpoints():
    out = set()
    for line in _fstab_lines():
        f = line.split()
        if len(f) >= 2 and not f[0].startswith("#"):
            out.add(f[1].replace("\\040", " "))
    return out


def persist_mount(mp):
    """Attaching local partition is fixed to fstab ("nofail"), to mount after reboot. Returns: True if a new entry
    was created; False if already fixed."""
    mp = os.path.normpath(str(mp or ""))
    if mp in fstab_mountpoints():
        return False
    if mp == "/" or mp.startswith("/boot") or any(c.isspace() for c in mp):
        core.fail("This mount point cannot be attached from here: %s" % mp)
    node = next((n for n in _flatten([_node(d) for d in lsblk()]) if n["mountpoint"] == mp), None)
    if not node or not node["uuid"] or node["fstype"] in NO_MOUNT_FS:
        core.fail("No mounted local partition found at this location: %s" % mp)
    fstype = "auto" if node["fstype"] in ("ntfs", "exfat") else node["fstype"]
    opts = _mount_options(node["fstype"])
    options = "defaults,noatime,nofail,x-systemd.device-timeout=30s" + ("," + opts if opts else "")
    old = _fstab_lines()
    _fstab_write(old + ["UUID=%s  %s  %s  %s  0  2  %s" % (node["uuid"], mp, fstype, options, FSTAB_TAG)])
    code, out, err = core.run(["findmnt", "--verify", "--tab-file", FSTAB], timeout=20)
    if code != 0:  # invalid fstab file, the machine would not boot properly – we are restoring
        _fstab_write(old)
        core.fail("The fstab check reported an error, backup not saved:" + (out or err).strip()[-600:])
    core.run(["systemctl", "daemon-reload"], timeout=30)
    return True


@router.post("/api/storage/persist")
def persist(data: dict = Body(...)):
    if not core.IS_LINUX:
        core.fail("Supported only on Linux.")
    return {"ok": True, "added": persist_mount(data.get("mountpoint"))}


@router.get("/api/storage/smart")
def smart(dev: str):
    if not core.which("smartctl"):
        return {"available": False}
    known = {n["path"]: n for n in _flatten([_node(d) for d in lsblk()]) if n["type"] == "disk"}
    if dev not in known:
        core.fail("Ismeretlen lemez.")
    code, out, err = core.run(["smartctl", "-a", "-j", dev], timeout=60)
    try:
        data = json.loads(out)
    except ValueError:
        data = {}
    if (code & 0b11 or "smart_status" not in data) and known[dev]["tran"] == "usb":
        code, out, err = core.run(["smartctl", "-a", "-j", "-d", "sat", dev], timeout=60)
        try:
            data = json.loads(out)
        except ValueError:
            data = {}
    if not data:
        core.fail("SMART data is unreadable: %s" % (err or out).strip()[:300])
    attrs = []
    for a in (data.get("ata_smart_attributes") or {}).get("table") or []:
        attrs.append({"id": a.get("id"), "name": a.get("name"), "value": a.get("value"), "worst": a.get("worst"),
                      "thresh": a.get("thresh"), "raw": (a.get("raw") or {}).get("string"),
                      "failing": a.get("when_failed") not in (None, "")})
    status = data.get("smart_status") or {}
    msgs = [m.get("string") for m in (data.get("smartctl") or {}).get("messages") or [] if m.get("string")]
    return {
        "available": True,
        "passed": status.get("passed"),
        "model": data.get("model_name") or data.get("model_family"),
        "serial": data.get("serial_number"),
        "firmware": data.get("firmware_version"),
        "capacity": (data.get("user_capacity") or {}).get("bytes"),
        "temperature": (data.get("temperature") or {}).get("current"),
        "power_on_hours": (data.get("power_on_time") or {}).get("hours"),
        "power_cycles": data.get("power_cycle_count"),
        "attributes": attrs,
        "nvme": data.get("nvme_smart_health_information_log"),
        "messages": msgs,
    }


def _safe_dirname(text):
    text = re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("._-")
    return text[:40] or "disk"


def _fstab_lines():
    try:
        with open(FSTAB) as f:
            return f.read().splitlines()
    except OSError:
        return []


def _fstab_write(lines):
    shutil.copy2(FSTAB, FSTAB + ".lapios.bak")
    tmp = FSTAB + ".hp-tmp"
    with open(tmp, "w") as f:
        f.write("\n".join(lines).rstrip("\n") + "\n")
    os.chmod(tmp, 0o644)
    os.replace(tmp, FSTAB)


def _mount_options(fstype):
    if fstype in NO_UNIX_PERM_FS:
        uid, gid = core.first_user_ids()
        return "uid=%d,gid=%d,umask=0002" % (uid, gid)
    return ""


def _free_mountpoint(name):
    base = "/media/" + _safe_dirname(name)
    mp, i = base, 1
    while os.path.exists(mp) and (not os.path.isdir(mp) or os.path.ismount(mp) or os.listdir(mp)):
        i += 1
        mp = "%s_%d" % (base, i)
    os.makedirs(mp, exist_ok=True)
    return mp


@router.post("/api/storage/mount")
def mount(data: dict = Body(...)):
    if not core.IS_LINUX:
        core.fail("Supported only on Linux.")
    return mount_device(str(data.get("path", "")), bool(data.get("persist")))


def mount_device(dev, persist):
    parts = {n["path"]: n for n in _flatten([_node(d) for d in lsblk()])}
    node = parts.get(dev)
    if not node or node["type"] == "disk" and node["children"]:
        core.fail("Unknown or unmountable device.")
    if node["mountpoint"]:
        core.fail("The device is already mounted: %s" % node["mountpoint"])
    if node["fstype"] in NO_MOUNT_FS:
        core.fail("This partition (%s) cannot be mounted directly." % (node["fstype"] or "unknown filesystem"))
    mp = _free_mountpoint(node["label"] or node["name"])
    opts = _mount_options(node["fstype"])
    cmd = ["mount"] + (["-o", opts] if opts else []) + [dev, mp]
    code, out, err = core.run(cmd, timeout=60)
    if code != 0:
        try:
            os.rmdir(mp)
        except OSError:
            pass
        core.fail("Mount failed: %s" % (err or out).strip())
    if persist and node["uuid"]:
        fstype = "auto" if node["fstype"] in ("ntfs", "exfat") else node["fstype"]
        options = "defaults,nofail,x-systemd.device-timeout=10s" + ("," + opts if opts else "")
        lines = [l for l in _fstab_lines() if not (l.endswith(FSTAB_TAG) and l.split()[:1] == ["UUID=" + node["uuid"]])]
        lines.append("UUID=%s  %s  %s  %s  0  2  %s" % (node["uuid"], mp, fstype, options, FSTAB_TAG))
        _fstab_write(lines)
    psutil_cache_reset()
    return {"ok": True, "mountpoint": mp}


ALLOWED_UNMOUNT = ("/media/", "/mnt/", "/DATA/", "/srv/", "/run/media/")


@router.post("/api/storage/unmount")
def unmount(data: dict = Body(...)):
    mp = os.path.normpath(str(data.get("mountpoint", "")))
    if not mp.startswith(ALLOWED_UNMOUNT) or not os.path.ismount(mp):
        core.fail("Only mount points below /media, /mnt, /DATA or /srv can be selected from here.")
    code, out, err = core.run(["umount", mp], timeout=60)
    if code != 0:
        core.fail("Unmount failed (using something?): %s" % (err or out).strip())
    lines = _fstab_lines()
    keep = [l for l in lines if not (l.endswith(FSTAB_TAG) and len(l.split()) > 1 and l.split()[1] == mp)]
    if len(keep) != len(lines):
        _fstab_write(keep)
    cred = _cred_path(os.path.basename(mp))
    if os.path.exists(cred):
        os.remove(cred)
    if mp.startswith("/media/"):
        try:
            os.rmdir(mp)
        except OSError:
            pass
    psutil_cache_reset()
    return {"ok": True}


def psutil_cache_reset():
    import sysinfo
    sysinfo._disk_cache["t"] = 0


# Network drives (SMB / NFS)

CRED_DIR = "/etc/lapios"
NET_HOST_RE = re.compile(r"^[A-Za-z0-9.\-:\[\]]{1,253}$")
SMB_SHARE_RE = re.compile(r"^[A-Za-z0-9 _.$-][A-Za-z0-9 _.$/-]{0,120}$")
NFS_PATH_RE = re.compile(r"^/[A-Za-z0-9 _./-]{0,200}$")
NET_FS = ("cifs", "smb3", "nfs", "nfs4")


def _cred_path(name):
    return os.path.join(CRED_DIR, "cred-%s" % name)


def _proc_mounts():
    out = []
    try:
        with open("/proc/mounts") as f:
            for line in f:
                p = line.split()
                if len(p) >= 3:
                    out.append({"source": p[0].replace("\\040", " "), "mountpoint": p[1].replace("\\040", " "),
                                "type": p[2]})
    except OSError:
        pass
    return out


@router.get("/api/storage/netmounts")
def netmounts():
    mounts = [m for m in _proc_mounts() if m["type"] in NET_FS]
    for m in mounts:
        try:
            u = psutil.disk_usage(m["mountpoint"])
            m["usage"] = {"total": u.total, "used": u.used, "percent": u.percent}
        except OSError:
            m["usage"] = None
    return {"mounts": mounts, "cifs": bool(core.which("mount.cifs")), "nfs": bool(core.which("mount.nfs"))}


@router.post("/api/storage/helpers/install")
def helpers_install(data: dict = Body(...)):
    kind = data.get("kind")
    pkgs = {"cifs": {"apt-get": "cifs-utils", "dnf": "cifs-utils", "pacman": "cifs-utils", "zypper": "cifs-utils"},
            "nfs": {"apt-get": "nfs-common", "dnf": "nfs-utils", "pacman": "nfs-utils", "zypper": "nfs-client"},
            "mergerfs": {"apt-get": "mergerfs fuse3", "dnf": "mergerfs", "pacman": "mergerfs", "zypper": "mergerfs"}}
    if kind not in pkgs:
        core.fail("Ismeretlen csomag.")
    for mgr, cmd in (("apt-get", "apt-get update -qq && apt-get install -y %s"), ("dnf", "dnf install -y %s"),
                     ("pacman", "pacman -S --noconfirm %s"), ("zypper", "zypper --non-interactive install %s")):
        if core.which(mgr):
            job = core.jobs.command("Installing: %s" % pkgs[kind][mgr], ["sh", "-c", cmd % pkgs[kind][mgr]], kind="system")
            return {"job": job.id}
    core.fail("Unsupported package manager not found.")


@router.post("/api/storage/netmounts")
def netmount_add(data: dict = Body(...)):
    if not core.IS_LINUX:
        core.fail("Supported only on Linux.")
    kind = data.get("type")
    host = str(data.get("host", "")).strip()
    share = str(data.get("share", "")).strip().strip("/") if kind == "smb" else str(data.get("share", "")).strip()
    if kind not in ("smb", "nfs"):
        core.fail("Unknown type.")
    if not NET_HOST_RE.match(host):
        core.fail("Invalid server address.")
    if kind == "smb" and not SMB_SHARE_RE.match(share):
        core.fail("Invalid share name.")
    if kind == "nfs" and not NFS_PATH_RE.match(share):
        core.fail("The NFS path must start with a label (e.g. /volume1/media).")
    if kind == "smb" and not core.which("mount.cifs"):
        core.fail("The cifs-utils package is not installed.")
    if kind == "nfs" and not core.which("mount.nfs"):
        core.fail("The NFS client is not installed.")
    name = _safe_dirname(str(data.get("name") or share.split("/")[-1] or host))
    mp = _free_mountpoint(name)
    name = os.path.basename(mp)
    cred = _cred_path(name)
    if kind == "smb":
        source = "//%s/%s" % (host, share)
        uid, gid = core.first_user_ids()
        opts = ["uid=%d" % uid, "gid=%d" % gid, "iocharset=utf8", "file_mode=0664", "dir_mode=0775"]
        ver = str(data.get("version") or "")
        if ver:
            if ver not in ("1.0", "2.0", "2.1", "3.0", "3.1.1"):
                core.fail("Invalid SMB version.")
            opts.append("vers=" + ver)
        if data.get("guest"):
            opts.append("guest")
        else:
            user = str(data.get("username", ""))
            pw = str(data.get("password", ""))
            if not user or any(c in user + pw for c in "\n\r"):
                core.fail("Enter username and password (or choose guest access).")
            os.makedirs(CRED_DIR, mode=0o700, exist_ok=True)
            fd = os.open(cred, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write("username=%s\npassword=%s\n" % (user, pw))
            opts.append("credentials=" + cred)
        fstype = "cifs"
    else:
        source = "%s:%s" % (host, share)
        opts = ["rw"]
        fstype = "nfs"
    code, out, err = core.run(["mount", "-t", fstype, source, mp, "-o", ",".join(opts)], timeout=60)
    if code != 0:
        try:
            os.rmdir(mp)
        except OSError:
            pass
        if os.path.exists(cred):
            os.remove(cred)
        core.fail("Mount failed: %s" % (err or out).strip())
    if data.get("persist"):
        line = "%s  %s  %s  %s  0  0  %s" % (source.replace(" ", "\\040"), mp, fstype,
                                              ",".join(opts + ["_netdev", "nofail"]), FSTAB_TAG)
        _fstab_write([l for l in _fstab_lines() if not (l.endswith(FSTAB_TAG) and l.split()[1:2] == [mp])] + [line])
    psutil_cache_reset()
    core.events.add("ok", "Network volume mounted", "%s → %s" % (source, mp), "storage")
    return {"ok": True, "mountpoint": mp}


# disk formatting

FS_TYPES = {"ext4": ("mkfs.ext4", "0FC63DAF-8483-4772-8E79-3D69D8477DE4"),
            "exfat": ("mkfs.exfat", "EBD0A0A2-B9E5-4433-87C0-68B6B72699C7")}
LABEL_RE = re.compile(r"^[A-Za-z0-9_-]{1,11}$")
SPECIAL_FS = {"LVM2_member", "linux_raid_member", "zfs_member", "crypto_LUKS", "bcache"}


def _swaps():
    try:
        with open("/proc/swaps") as f:
            return {l.split()[0] for l in f.read().splitlines()[1:] if l.strip()}
    except OSError:
        return set()


def check_formattable(node, confirm):
    """Only disks can be formatted that have nothing mounted on them and are not part of a special volume."""
    if not node or node["type"] != "disk":
        core.fail("Ismeretlen lemez.")
    if confirm != node["name"]:
        core.fail("Confirmation required: %s" % node["name"])
    swaps = _swaps()
    for n in _flatten([node]):
        if n["mountpoint"]:
            core.fail("A portion of the disk is mounted (%s). Unmount it first." % n["mountpoint"])
        if n["path"] in swaps:
            core.fail("Disk has an active swap area.")
        if n["fstype"] in SPECIAL_FS:
            core.fail("The disk is part of an LVM/RAID/encrypted volume – this cannot be formatted from here.")


@router.post("/api/storage/format")
def format_disk(data: dict = Body(...)):
    if not core.IS_LINUX:
        core.fail("Supported only on Linux.")
    disk = str(data.get("disk", ""))
    fstype = data.get("fstype", "ext4")
    label = str(data.get("label", "")).strip()
    if fstype not in FS_TYPES:
        core.fail("Unknown file system.")
    if not LABEL_RE.match(label):
        core.fail("Label 1-11 characters: letter, number, _ or -.")
    tool, guid = FS_TYPES[fstype]
    if not core.which(tool):
        core.fail("The %s not found (%s)." % (tool, "apt install exfatprogs" if fstype == "exfat" else "e2fsprogs"))
    if not core.which("sfdisk") or not core.which("wipefs"):
        core.fail("sfdisk/wipefs (util-linux) not found.")
    nodes = {n["path"]: n for n in _flatten([_node(d) for d in lsblk()])}
    node = nodes.get(disk)
    check_formattable(node, str(data.get("confirm", "")))
    do_mount = bool(data.get("mount", True))

    def work(job):
        def step(cmd, inp=None):
            job.log("$ " + " ".join(cmd))
            code, out, err = core.run(cmd, timeout=600, input=inp)
            for line in (out + err).splitlines():
                job.log(line)
            if code != 0:
                raise RuntimeError("Failed step: %s" % cmd[0])
        for child in node["children"]:
            step(["wipefs", "-a", child["path"]])
        step(["wipefs", "-a", disk])
        step(["sfdisk", "--label", "gpt", disk], "type=%s\n" % guid)
        if core.which("udevadm"):
            core.run(["udevadm", "settle"], timeout=60)
        if core.which("partprobe"):
            core.run(["partprobe", disk], timeout=60)
        part = None
        for _ in range(20):
            fresh = {n["path"]: n for n in _flatten([_node(d) for d in lsblk()])}
            kids = (fresh.get(disk) or {}).get("children") or []
            if kids:
                part = kids[0]["path"]
                break
            time.sleep(0.5)
        if not part:
            raise RuntimeError("The new partition did not appear.")
        if fstype == "ext4":
            step(["mkfs.ext4", "-F", "-L", label, part])
        else:
            step(["mkfs.exfat", "-n", label, part])
        if core.which("udevadm"):
            core.run(["udevadm", "settle"], timeout=60)
        time.sleep(1)
        if do_mount:
            res = mount_device(part, True)
            job.log("Mounting: %s (automatic mounting)" % res["mountpoint"])
            if fstype == "ext4" and core.is_root():
                uid, gid = core.first_user_ids()
                os.chown(res["mountpoint"], uid, gid)
        core.events.add("ok", "Disk formatted", "%s → %s (%s)" % (disk, label, fstype), "storage")
        return {"partition": part}

    core.events.add("warn", "Disk formatting started", "%s (%s)" % (disk, node.get("model") or ""), "storage")
    job = core.jobs.start("Formatting: %s" % disk, work, kind="system")
    return {"job": job.id}


# ----------------------------------------------------------------- Samba

SAMBA_INCLUDE = "/etc/samba/lapios.conf"
SMB_CONF = "/etc/samba/smb.conf"
SHARE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,30}$")


def _smb_service():
    for name in ("smbd", "smb"):
        code, out, _ = core.run(["systemctl", "list-unit-files", name + ".service", "--no-legend"], timeout=10)
        if code == 0 and out.strip():
            return name
    return "smbd"


def _shares():
    return core.config.data.setdefault("samba_shares", [])


def _owner_name(path):
    """Owner of the shared folder; root is never forced (that would give root write access over the network)."""
    try:
        import pwd
        st = os.stat(path)
        return pwd.getpwuid(st.st_uid).pw_name if st.st_uid != 0 else None
    except Exception:
        return None


def _write_samba():
    if not os.path.isdir(os.path.dirname(SAMBA_INCLUDE)):
        return
    blocks =["# LapiOS generates this file - manual modifications will be overwritten."]
    for s in _shares():
        owner = _owner_name(s["path"])
        blocks.append("[%s]\n   path = %s\n   comment = %s\n   browseable = yes\n   read only = %s\n"
                      "   guest ok = %s\n%s   create mask = 0664\n   directory mask = 0775\n"
                      % (s["name"], s["path"], s.get("comment") or "LapiOS share",
                         "yes" if s.get("readonly") else "no", "yes" if s.get("guest") else "no",
                         "   force user = %s\n" % owner if owner else ""))
    with open(SAMBA_INCLUDE, "w") as f:
        f.write("\n".join(blocks))
    try:
        with open(SMB_CONF) as f:
            conf = f.read()
    except OSError:
        conf = "[global]\n   workgroup = WORKGROUP\n   server string = %h\n   map to guest = bad user\n"
    if SAMBA_INCLUDE not in conf:
        conf = conf.rstrip("\n") + "\n\n# LapiOS shares\ninclude = %s\n" % SAMBA_INCLUDE
        with open(SMB_CONF, "w") as f:
            f.write(conf)
    core.run(["systemctl", "reload-or-restart", _smb_service()], timeout=60)


@router.get("/api/storage/samba")
def samba_status():
    installed = core.which("smbd") is not None
    running = False
    if installed:
        code, out, _ = core.run(["systemctl", "is-active", _smb_service()], timeout=10)
        running = out.strip() == "active"
    users = []
    if installed and core.which("pdbedit"):
        code, out, _ = core.run(["pdbedit", "-L"], timeout=10)
        users = [l.split(":")[0] for l in out.splitlines() if ":" in l]
    return {"installed": installed, "running": running, "shares": _shares(), "users": users}


@router.post("/api/storage/samba/install")
def samba_install():
    mgr = None
    for name, cmd in (("apt-get", ["apt-get", "install", "-y", "samba"]), ("dnf", ["dnf", "install", "-y", "samba"]),
                      ("pacman", ["pacman", "-S", "--noconfirm", "samba"]),
                      ("zypper", ["zypper", "--non-interactive", "install", "samba"])):
        if core.which(name):
            mgr = cmd
            break
    if not mgr:
        core.fail("Unsupported package manager not found.")

    def work(job):
        if mgr[0] == "apt-get":
            core.stream_command(job, ["apt-get", "update"])
        if core.stream_command(job, mgr) != 0:
            raise RuntimeError("Installation failed.")
        _write_samba()
        core.stream_command(job, ["systemctl", "enable", "--now", _smb_service()])
    job = core.jobs.start("Install Samba", work, kind="system")
    return {"job": job.id}


@router.post("/api/storage/samba/shares")
def samba_add(request: Request, data: dict = Body(...)):
    if not core.which("smbd"):
        core.fail("Samba is not installed.")
    name = str(data.get("name", "")).strip()
    path = os.path.normpath(str(data.get("path", "")))
    if not SHARE_RE.match(name) or name.lower() in ("global", "homes", "printers", "print$"):
        core.fail("Invalid share name.")
    if not path.startswith("/") or not os.path.isdir(path) or any(c in path for c in "\n\r"):
        core.fail("The folder does not exist.")
    import dock
    if dock.sensitive_host_path(path):
        if data.get("guest") and not data.get("readonly"):
            core.fail("A system folder cannot be shared writable for guests.", 403)
        core.require_elevated(request)
    comment = re.sub(r"[\r\n\[\]]", " ", str(data.get("comment") or ""))[:80]
    with core.config.lock:
        shares = [s for s in _shares() if s["name"].lower() != name.lower()]
        shares.append({"name": name, "path": path, "readonly": bool(data.get("readonly")),
                       "guest": bool(data.get("guest")), "comment": comment})
        core.config.data["samba_shares"] = shares
        core.config.save()
    _write_samba()
    return {"ok": True}


@router.post("/api/storage/samba/shares/remove")
def samba_remove(data: dict = Body(...)):
    name = str(data.get("name", ""))
    with core.config.lock:
        core.config.data["samba_shares"] = [s for s in _shares() if s["name"] != name]
        core.config.save()
    _write_samba()
    return {"ok": True}


@router.post("/api/storage/samba/user")
def samba_user(data: dict = Body(...)):
    user = str(data.get("username", "")).strip()
    pw = str(data.get("password", ""))
    try:
        import pwd
        if pwd.getpwnam(user).pw_uid == 0:
            core.fail("The root user cannot get a Samba password.", 403)
    except (KeyError, ImportError):
        core.fail("No such Linux user exists: %s" % user)
    if len(pw) < 4 or "\n" in pw:
        core.fail("The password must be at least 4 characters long.")
    code, out, err = core.run(["smbpasswd", "-a", "-s", user], input="%s\n%s\n" % (pw, pw), timeout=20)
    if code != 0:
        core.fail((err or out).strip())
    core.run(["smbpasswd", "-e", user], timeout=20)
    return {"ok": True}


@router.get("/api/storage/users")
def linux_users():
    try:
        import pwd
        return {"users": sorted(u.pw_name for u in pwd.getpwall() if 1000 <= u.pw_uid < 60000)}
    except ImportError:
        return {"users": []}
