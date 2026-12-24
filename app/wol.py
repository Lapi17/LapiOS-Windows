"""Network devices: switch other machines on (Wake-on-LAN) and off (SSH with LapiOS's own key), with live state.

A device is "on" when it answers on the network (a TCP connection is accepted or refused on a common port, or it
answers ping). Waking is only allowed while it is off, shutting down only while it is on - the server checks this
itself, not just the interface. The SSH key is generated on first use (DATA_DIR/ssh, 0600); no password is stored.
The remote shutdown command is fixed per operating system, the user cannot supply a command.
"""
import errno
import ipaddress
import os
import re
import socket
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from fastapi import APIRouter, Body

import core

router = APIRouter()

MAX_DEVICES = 100
MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")
HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-:]{0,252}$")
USER_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,63}$")
OS_KINDS = ("linux", "windows", "macos")
# Ports where a running PC/NAS usually answers (SSH, SMB, RDP, HTTP(S), Windows discovery, NetBIOS)
PROBE_PORTS = (22, 445, 3389, 80, 443, 5357, 139)
TRANSITION_SECONDS = 180
REFUSED_OR_OPEN = {0, errno.ECONNREFUSED, getattr(errno, "WSAECONNREFUSED", 10061)}  # Windows: 10061
CACHE_SECONDS = 4
SHUTDOWN_CMD = {
    "linux": 'if [ "$(id -u)" = 0 ]; then systemctl poweroff || shutdown -h now; else sudo -n systemctl poweroff; fi',
    "macos": "sudo -n /sbin/shutdown -h now",
    "windows": "shutdown /s /t 0",
}
NULL_DEV = "NUL" if core.IS_WINDOWS else "/dev/null"
SSH_DIR = os.path.join(core.DATA_DIR, "ssh")
KEY = os.path.join(SSH_DIR, "id_ed25519")
KNOWN_HOSTS = os.path.join(SSH_DIR, "known_hosts")

_lock = threading.Lock()
_pending = {}  # id -> ("start" | "stop", deadline)
_cache = {"t": 0.0, "data": None}


# ----------------------------------------------------------------- storage

def _devices():
    with core.config.lock:
        devs = core.config.data.get("devices")
        if devs is None:
            devs = []
            for d in core.config.settings.get("wol_devices") or []:  # list from earlier versions (only wake)
                try:
                    devs.append(clean(d if isinstance(d, dict) else {}))
                except Exception:
                    continue
            core.config.data["devices"] = devs[:MAX_DEVICES]
            core.config.settings.pop("wol_devices", None)
            core.config.save()
        return core.config.data["devices"]


def _find(did):
    for d in _devices():
        if d["id"] == did:
            return d
    core.fail("Device not found.", 404)


def _ipv4(value, what):
    try:
        return str(ipaddress.IPv4Address(value))
    except ValueError:
        core.fail("Invalid %s (IPv4 address, e.g. 192.168.0.255)." % what)


def clean(data, existing=None):
    """Validated device record."""
    b = dict(existing or {})
    name = str(data.get("name", b.get("name", ""))).strip()
    if not 1 <= len(name) <= 40 or any(ord(c) < 32 for c in name):
        core.fail("The name must be 1-40 characters.")
    mac = str(data.get("mac", b.get("mac", ""))).strip()
    if not MAC_RE.match(mac):
        core.fail("Invalid MAC address (format: AA:BB:CC:DD:EE:FF).")
    host = str(data.get("host", b.get("host", "")) or "").strip()
    if host and not HOST_RE.match(host):
        core.fail("Invalid address (IP address or host name).")
    bc = str(data.get("broadcast", b.get("broadcast", "")) or "").strip()
    if bc:
        bc = _ipv4(bc, "broadcast address")
    off = data.get("off", b.get("off")) or {}
    if not isinstance(off, dict):
        core.fail("Invalid shutdown settings.")
    method = off.get("method") or "none"
    if method not in ("none", "ssh"):
        core.fail("Unknown shutdown method.")
    out_off = {"method": method}
    if method == "ssh":
        if not host:
            core.fail("Shutting down needs the device's address (IP or host name).")
        if off.get("os") not in OS_KINDS:
            core.fail("Choose the operating system of the device.")
        user = str(off.get("user", "")).strip()
        if not USER_RE.match(user):
            core.fail("Invalid user name (letters, numbers, . _ -).")
        try:
            port = int(off.get("port") or 22)
        except (TypeError, ValueError):
            port = 0
        if not 1 <= port <= 65535:
            core.fail("Invalid port (1–65535).")
        out_off.update({"os": off["os"], "user": user, "port": port})
    return {"id": b.get("id") or uuid.uuid4().hex[:10], "name": name,
            "mac": mac.replace("-", ":").upper(), "host": host, "broadcast": bc, "off": out_off}


# ----------------------------------------------------------------- network helpers

def _arp():
    """IPv4 neighbour table: {ip: mac} (complete entries only)."""
    out = {}
    if core.IS_WINDOWS:  # arp -a: "  192.168.0.50     aa-bb-cc-dd-ee-ff     dynamic"
        _c, text, _e = core.run(["arp", "-a"], timeout=10)
        for line in text.splitlines():
            p = line.split()
            if len(p) >= 3 and MAC_RE.match(p[1]) and p[1] not in ("ff-ff-ff-ff-ff-ff", "00-00-00-00-00-00"):
                out[p[0]] = p[1].replace("-", ":").upper()
        return out
    try:
        with open("/proc/net/arp", encoding="ascii", errors="replace") as f:
            next(f, None)
            for line in f:
                p = line.split()
                if len(p) >= 4 and p[2] != "0x0" and p[3] != "00:00:00:00:00:00":
                    out[p[0]] = p[3].upper()
    except OSError:
        pass
    return out


def _resolve(d):
    """IP address of the device: its own address, or looked up by MAC in the neighbour table."""
    if d.get("host"):
        try:
            return socket.getaddrinfo(d["host"], None, socket.AF_INET)[0][4][0]
        except (OSError, IndexError, UnicodeError):
            return None
    for ip, mac in _arp().items():
        if mac == d["mac"]:
            return ip
    return None


def _tcp_alive(ip, port, timeout=0.8):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        code = s.connect_ex((ip, port))
        return code in REFUSED_OR_OPEN  # a refused connection is also an answer from a running machine
    except OSError:
        return False
    finally:
        s.close()


def _online(ip):
    if not ip:
        return None
    with ThreadPoolExecutor(len(PROBE_PORTS)) as ex:
        if any(ex.map(lambda p: _tcp_alive(ip, p), PROBE_PORTS)):
            return True
    code, out, _e = core.run(["ping", "-c", "1", "-W", "1", ip] if core.IS_LINUX else ["ping", "-n", "1", "-w", "1000", ip], timeout=4)
    if core.IS_WINDOWS:  # Windows ping exits with 0 for "Destination host unreachable" too - only a real reply counts
        return code == 0 and "ttl=" in out.lower()
    return code == 0


def _state(d, ip, online):
    now = time.time()
    with _lock:
        p = _pending.get(d["id"])
        if p and (now > p[1] or (p[0] == "start" and online) or (p[0] == "stop" and online is False)):
            _pending.pop(d["id"], None)
            p = None
    if p and p[0] == "start":
        return "starting"
    if p and p[0] == "stop":
        return "stopping"
    if online is None:
        return "unknown"
    return "on" if online else "off"


def _probe(d):
    ip = _resolve(d)
    online = _online(ip)
    return {"id": d["id"], "ip": ip, "online": online, "state": _state(d, ip, online)}


def _status_all(fresh=False):
    with _lock:
        if not fresh and _cache["data"] is not None and time.time() - _cache["t"] < CACHE_SECONDS:
            return _cache["data"]
    devs = list(_devices())
    if devs:
        with ThreadPoolExecutor(min(16, len(devs))) as ex:
            data = {r["id"]: r for r in ex.map(_probe, devs)}
    else:
        data = {}
    with _lock:
        _cache.update(t=time.time(), data=data)
    return data


def _invalidate():
    with _lock:
        _cache["data"] = None


def _broadcasts(d):
    """Target addresses for the magic packet: the given one, or every physical network's broadcast address."""
    if d.get("broadcast"):
        return [d["broadcast"]]
    out = ["255.255.255.255"]
    try:
        import psutil
        stats = psutil.net_if_stats()
        for name, addrs in psutil.net_if_addrs().items():
            if name == "lo" or name.startswith(("docker", "br-", "veth", "virbr", "tun", "wg", "tailscale")):
                continue
            if name in stats and not stats[name].isup:
                continue
            for a in addrs:
                if a.family == socket.AF_INET and a.broadcast and a.broadcast not in out:
                    out.append(a.broadcast)
    except Exception:
        pass
    return out


def send_magic(mac, targets):
    raw = bytes.fromhex(mac.replace(":", "").replace("-", ""))
    packet = b"\xff" * 6 + raw * 16
    sent = 0
    err = None
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for t in targets:
            for port in (9, 7):
                try:
                    s.sendto(packet, (t, port))
                    sent += 1
                except OSError as e:
                    err = e
    finally:
        s.close()
    if not sent:
        core.fail("Send error: %s" % err)
    return sent


# ----------------------------------------------------------------- SSH

def ensure_key():
    if os.path.isfile(KEY) and os.path.isfile(KEY + ".pub"):
        return
    if not core.which("ssh-keygen"):
        core.fail("The SSH client is not installed (%s)." % ("Windows: Settings > Apps > Optional features > OpenSSH Client"
                                                            if core.IS_WINDOWS else "Debian/Ubuntu: apt install openssh-client"))
    os.makedirs(SSH_DIR, mode=0o700, exist_ok=True)
    os.chmod(SSH_DIR, 0o700)
    for f in (KEY, KEY + ".pub"):
        if os.path.exists(f):
            os.remove(f)
    code, _o, err = core.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "lapios@" + socket.gethostname(), "-f", KEY], timeout=30)
    if code != 0:
        core.fail("Could not create the SSH key: %s" % err.strip()[:300])
    os.chmod(KEY, 0o600)


def public_key():
    ensure_key()
    with open(KEY + ".pub", encoding="ascii") as f:
        return f.read().strip()


def _ssh(d, ip, command, timeout=25):
    ensure_key()
    off = d["off"]
    cmd = ["ssh", "-i", KEY, "-p", str(off["port"]), "-l", off["user"],
           "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "PasswordAuthentication=no",
           "-o", "KbdInteractiveAuthentication=no", "-o", "ConnectTimeout=6", "-o", "ServerAliveInterval=3",
           "-o", "ServerAliveCountMax=2", "-o", "StrictHostKeyChecking=accept-new", "-o", "UserKnownHostsFile=" + KNOWN_HOSTS,
           "-o", "GlobalKnownHostsFile=" + NULL_DEV, "-o", "LogLevel=ERROR", "-F", NULL_DEV, "-T", "--", ip, command]
    return core.run(cmd, timeout=timeout)


def _ssh_error(err):
    e = err.strip()
    low = e.lower()
    if "remote host identification has changed" in low or "host key verification failed" in low:
        return "The device's SSH host key has changed. If you reinstalled it, use \"Forget host key\", then try again."
    if "permission denied" in low:
        return "The device did not accept the LapiOS SSH key – add the public key on the device (see the device settings)."
    if "a password is required" in low or "a terminal is required" in low:
        return "The user may not shut down the device without a password – allow it with the sudoers line shown in the device settings."
    if "connection refused" in low:
        return "SSH is not running on the device (connection refused)."
    if "timed out" in low or "no route to host" in low or "unreachable" in low:
        return "The device cannot be reached over SSH."
    return "SSH error: %s" % (e[-300:] or "unknown")


# ----------------------------------------------------------------- API

def _public(d):
    return dict(d)


@router.get("/api/net/devices")
def list_devices():
    return {"devices": [_public(d) for d in _devices()],
            "key": public_key() if os.path.isfile(KEY + ".pub") else "",
            "commands": SHUTDOWN_CMD}


@router.get("/api/net/devices/status")
def devices_status(fresh: int = 0):
    return {"status": _status_all(bool(fresh))}


@router.get("/api/net/devices/key")
def device_key():
    return {"key": public_key()}


@router.post("/api/net/devices")
def add_device(data: dict = Body(...)):
    with core.config.lock:
        devs = _devices()
        if len(devs) >= MAX_DEVICES:
            core.fail("Too many devices (max. %d)." % MAX_DEVICES)
        d = clean(data)
        if any(x["mac"] == d["mac"] for x in devs):
            core.fail("A device with this MAC address already exists.", 409)
        devs.append(d)
        core.config.save()
    _invalidate()
    return {"device": d}


@router.put("/api/net/devices/{did}")
def update_device(did: str, data: dict = Body(...)):
    with core.config.lock:
        old = _find(did)
        d = clean(data, old)
        if any(x["mac"] == d["mac"] and x["id"] != did for x in _devices()):
            core.fail("A device with this MAC address already exists.", 409)
        old.clear()
        old.update(d)
        core.config.save()
    _invalidate()
    return {"device": d}


@router.delete("/api/net/devices/{did}")
def delete_device(did: str):
    with core.config.lock:
        _find(did)
        core.config.data["devices"] = [x for x in _devices() if x["id"] != did]
        core.config.save()
    with _lock:
        _pending.pop(did, None)
    _invalidate()
    return {"ok": True}


@router.post("/api/net/devices/lookup")
def lookup_mac(data: dict = Body(...)):
    """MAC address of a running device by its IP / host name (from the neighbour table)."""
    host = str(data.get("host", "")).strip()
    if not HOST_RE.match(host):
        core.fail("Invalid address (IP address or host name).")
    ip = _resolve({"host": host, "mac": ""})
    if not ip:
        core.fail("The address could not be resolved.")
    _online(ip)  # fills the neighbour table
    mac = _arp().get(ip)
    if not mac:
        core.fail("No MAC address found – the device must be switched on and on the same local network.", 404)
    return {"mac": mac, "ip": ip}


@router.post("/api/net/devices/{did}/wake")
def wake_device(did: str):
    d = _find(did)
    st = _probe(d)
    if st["online"]:
        core.fail("The device is already on.", 409)
    send_magic(d["mac"], _broadcasts(d))
    with _lock:
        _pending[did] = ("start", time.time() + TRANSITION_SECONDS)
    _invalidate()
    core.events.add("info", "Wake-on-LAN sent", d["name"], "network")
    return {"ok": True, "state": "starting"}


@router.post("/api/net/devices/{did}/shutdown")
def shutdown_device(did: str):
    d = _find(did)
    if d["off"]["method"] != "ssh":
        core.fail("Shutting down is not set up for this device.")
    st = _probe(d)
    if not st["online"]:
        core.fail("The device is already off.", 409)
    code, _out, err = _ssh(d, st["ip"], SHUTDOWN_CMD[d["off"]["os"]])
    # The connection may drop while the machine powers off - that also counts as success
    if code != 0 and not (code == 255 and "closed by remote host" in err.lower()):
        core.fail(_ssh_error(err) if code != 124 else "The device did not answer in time over SSH.")
    with _lock:
        _pending[did] = ("stop", time.time() + TRANSITION_SECONDS)
    _invalidate()
    core.events.add("info", "Device shut down", d["name"], "network")
    return {"ok": True, "state": "stopping"}


@router.post("/api/net/devices/{did}/test")
def test_device(did: str):
    d = _find(did)
    if d["off"]["method"] != "ssh":
        core.fail("Shutting down is not set up for this device.")
    st = _probe(d)
    if not st["online"]:
        core.fail("The device is off – switch it on to test the connection.", 409)
    code, out, err = _ssh(d, st["ip"], "echo lapios-ok")
    if code != 0 or "lapios-ok" not in out:
        core.fail(_ssh_error(err))
    return {"ok": True}


@router.post("/api/net/devices/{did}/forget-hostkey")
def forget_hostkey(did: str):
    d = _find(did)
    if not os.path.isfile(KNOWN_HOSTS):
        return {"ok": True}
    names = {d["host"]} | ({_resolve(d)} - {None})
    for n in names:
        for target in (n, "[%s]:%d" % (n, d["off"].get("port", 22))):
            core.run(["ssh-keygen", "-R", target, "-f", KNOWN_HOSTS], timeout=10)
    try:
        os.remove(KNOWN_HOSTS + ".old")
    except OSError:
        pass
    return {"ok": True}
