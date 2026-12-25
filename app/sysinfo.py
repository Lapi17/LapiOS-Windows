"""System Monitoring: Real-time measurements, logs, processes, network devices."""
import collections
import json
import os
import platform
import re
import select
import signal
import socket
import struct
import threading
import time
import urllib.request

import psutil
from fastapi import APIRouter, Body, Request
from fastapi.responses import StreamingResponse

import core
import gpu as gpucard

router = APIRouter()

# These network mounts are virtual; their traffic is not counted towards the aggregated traffic.
# otherwise the Docker traffic would be duplicated.
# nvidia-smi fields → keys for the interface (extended list falls back to the base in older drivers)
GPU_FIELDS_BASIC = [("name", "name"), ("utilization.gpu", "util"), ("memory.used", "mem_used"),
                    ("memory.total", "mem_total"), ("temperature.gpu", "temp")]
GPU_FIELDS = GPU_FIELDS_BASIC + [("utilization.encoder", "enc"), ("utilization.decoder", "dec"),
                                 ("power.draw", "power"), ("power.limit", "power_limit"), ("fan.speed", "fan"),
                                 ("encoder.stats.sessionCount", "enc_sessions"), ("clocks.current.graphics", "clock")]
VIRTUAL_NIC = re.compile(r"^(lo|veth|docker|br-|virbr|vnet|tun|tap|wg|tailscale|zt|cni|flannel|cali|"
                         r"kube|vxlan|dummy|ifb|sit|ip6tnl|gre|nordlynx|hassio|lxc|lxd)")
PHYS_DISK = re.compile(r"^(sd[a-z]+|hd[a-z]+|vd[a-z]+|xvd[a-z]+|nvme\d+n\d+|mmcblk\d+)$")
SKIP_FS = {"squashfs", "tmpfs", "devtmpfs", "overlay", "proc", "sysfs", "cgroup", "cgroup2", "autofs",
           "devpts", "mqueue", "tracefs", "debugfs", "securityfs", "pstore", "bpf", "configfs",
           "fusectl", "hugetlbfs", "ramfs", "efivarfs", "nsfs", "binfmt_misc", "rpc_pipefs",
           "fuse.gvfsd-fuse", "fuse.portal", "iso9660", "fuse.lxcfs", "nfsd",
           "fuse.rclone"}  # cloud storage: a size query would be a network call


def _safe(fn, default):
    """psutil call that may be unavailable on a platform (e.g. counters disabled on Windows) - never breaks a page."""
    try:
        return fn()
    except Exception:
        return default


def cpu_temperature():
    try:
        temps = psutil.sensors_temperatures()
    except Exception:
        return None
    if not temps:
        return None
    for key in ("coretemp", "k10temp", "zenpower", "cpu_thermal", "cpu-thermal", "soc_thermal",
                "cpu0_thermal", "acpitz"):
        vals = [t.current for t in temps.get(key, []) if t.current and 0 < t.current < 150]
        if vals:
            return round(max(vals), 1)
    vals = [t.current for lst in temps.values() for t in lst if t.current and 0 < t.current < 150]
    return round(max(vals), 1) if vals else None


class Collector(threading.Thread):
    INTERVAL = 2.0

    def __init__(self):
        super().__init__(daemon=True, name="collector")
        self.short = collections.deque(maxlen=1800)    # 1 hour, 2 sec resolution
        self.long = collections.deque(maxlen=10080)    # 7 days, 1 minute resolution
        self.latest = {}
        self.cores = []
        self.nics = {}
        self.gpu = None
        self.lock = threading.Lock()
        self._acc = []
        self._acc_min = None
        self._prev_net = None
        self._prev_disk = None
        self._prev_t = None
        self.has_nvidia = core.which("nvidia-smi") is not None
        self.history_path = os.path.join(core.DATA_DIR, "history.json")
        self._load_history()

    def _load_history(self):
        try:
            with open(self.history_path, encoding="utf-8") as f:
                data = json.load(f)
            cutoff = time.time() - 7 * 86400
            for p in data.get("long", []):
                if p.get("t", 0) > cutoff:
                    self.long.append(p)
        except Exception:
            pass

    def save_history(self):
        with self.lock:
            data = {"long": list(self.long)}
        tmp = self.history_path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, separators=(",", ":"))
            os.replace(tmp, self.history_path)
        except Exception as e:
            print("Backup failed:", e)

    def run(self):
        _safe(lambda: psutil.cpu_percent(None), None)
        _safe(lambda: psutil.cpu_percent(None, percpu=True), None)
        last_save = time.time()
        while True:
            try:
                self.sample()
            except Exception as e:
                print("Measurement error:", e)
            if time.time() - last_save > 300:
                self.save_history()
                last_save = time.time()
            time.sleep(self.INTERVAL)

    def _disk_counters(self):
        try:
            if core.IS_LINUX:
                per = psutil.disk_io_counters(perdisk=True) or {}
                r = w = 0
                for name, c in per.items():
                    if PHYS_DISK.match(name):
                        r += c.read_bytes
                        w += c.write_bytes
                return (r, w)
            d = psutil.disk_io_counters()
            return (d.read_bytes, d.write_bytes) if d else None
        except Exception:
            return None

    def _gpu(self):
        """NVIDIA GPU data (nvidia-smi). If the driver is not running, we attempt retry every second."""
        if time.time() < getattr(self, "_gpu_retry", 0):
            return None
        fields = getattr(self, "_gpu_fields", None) or GPU_FIELDS
        code, out, err = core.run(["nvidia-smi", "--query-gpu=" + ",".join(f for f, _k in fields),
                                   "--format=csv,noheader,nounits"], timeout=5)
        if code != 0 and fields is GPU_FIELDS and "valid field" in (out + err).lower():
            self._gpu_fields = GPU_FIELDS_BASIC  # old driver: does not recognize extended fields
            return self._gpu()
        if code != 0:
            self._gpu_retry = time.time() + 60
            return None
        self._gpu_fields = fields
        gpus = []
        for line in out.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) != len(fields):
                continue
            g = {"vendor": "nvidia"}
            for (_f, key), val in zip(fields, parts):
                if key == "name":
                    g[key] = val
                else:
                    try:
                        g[key] = float(val)
                    except ValueError:
                        g[key] = None  # [N/A] – e.g. no fan data in passive cooling
            gpus.append(g)
        return gpus or None

    def sample(self):
        now = time.time()
        cpu = _safe(lambda: psutil.cpu_percent(None), 0.0)
        cores = _safe(lambda: psutil.cpu_percent(None, percpu=True), [])
        vm = psutil.virtual_memory()
        sw = _safe(psutil.swap_memory, None)
        nets = _safe(lambda: psutil.net_io_counters(pernic=True), {}) or {}
        disk = self._disk_counters()
        # Reading sensors affects many sysfs files – refresh every 10 seconds
        if now - getattr(self, "_temp_t", 0) >= 10:
            self._temp_t, self._temp = now, cpu_temperature()
        temp = self._temp
        rx = tx = dr = dw = 0.0
        nic_rates = {}
        dt = (now - self._prev_t) if self._prev_t else 0
        if dt > 0:
            for name, c in nets.items():
                p = self._prev_net.get(name)
                if not p:
                    continue
                r = max(0, c.bytes_recv - p.bytes_recv) / dt
                t = max(0, c.bytes_sent - p.bytes_sent) / dt
                nic_rates[name] = {"rx": round(r), "tx": round(t)}
                if not VIRTUAL_NIC.match(name):
                    rx += r
                    tx += t
            if disk and self._prev_disk:
                dr = max(0, disk[0] - self._prev_disk[0]) / dt
                dw = max(0, disk[1] - self._prev_disk[1]) / dt
        self._prev_net, self._prev_disk, self._prev_t = nets, disk, now
        try:
            load1 = round(os.getloadavg()[0], 2)
        except (OSError, AttributeError):
            load1 = None
        point = {
            "t": round(now, 1), "cpu": round(cpu, 1),
            "mem": round((vm.total - vm.available) / vm.total * 100, 1) if vm.total else 0,
            "swap": round(sw.percent, 1) if sw else 0, "rx": round(rx), "tx": round(tx),
            "dr": round(dr), "dw": round(dw), "temp": temp, "load": load1,
        }
        gpu = (self._gpu() if self.has_nvidia else None) or []
        gpu = (gpu + gpucard.read(skip_nvidia=bool(gpu))) or None  # AMD, Intel
        if gpu:
            point["gpu"] = gpu[0]["util"]
        with self.lock:
            self.short.append(point)
            self.latest = point
            self.cores = [round(c, 1) for c in cores]
            self.nics = nic_rates
            self.gpu = gpu
            self._aggregate(point)

    def _aggregate(self, point):
        minute = int(point["t"] // 60)
        if self._acc_min is None:
            self._acc_min = minute
        if minute != self._acc_min and self._acc:
            avg = {"t": self._acc_min * 60 + 30}
            for key in self._acc[0]:
                if key == "t":
                    continue
                vals = [p[key] for p in self._acc if p.get(key) is not None]
                if vals:
                    avg[key] = round(sum(vals) / len(vals), 1)
                else:
                    avg[key] = None
            self.long.append(avg)
            self._acc = []
            self._acc_min = minute
        self._acc.append(point)

    def history(self, rng):
        spans = {"15m": (900, "short"), "1h": (3600, "short"), "6h": (21600, "long"),
                 "24h": (86400, "long"), "7d": (604800, "long")}
        secs, src = spans.get(rng, spans["15m"])
        cutoff = time.time() - secs
        with self.lock:
            pts = [p for p in (self.short if src == "short" else self.long) if p["t"] >= cutoff]
        return downsample(pts, 500)


def downsample(points, limit):
    if len(points) <= limit:
        return points
    size = len(points) / float(limit)
    out = []
    for i in range(limit):
        bucket = points[int(i * size):int((i + 1) * size)] or [points[min(len(points) - 1, int(i * size))]]
        avg = {"t": bucket[-1]["t"]}
        for key in bucket[0]:
            if key == "t":
                continue
            vals = [p[key] for p in bucket if p.get(key) is not None]
            avg[key] = round(sum(vals) / len(vals), 1) if vals else None
        out.append(avg)
    return out


collector = Collector()


# ----------------------------------------------------------------- monitor ping (internet connection quality)

PING_RE = re.compile(r"[=<]\s*([\d.,]+)\s*ms", re.I)


class PingMonitor(threading.Thread):
    """Pings the target every 5 seconds (defaults to 8.8.8.8). Keeps the last 10 minutes raw, the older one per-
    minute aggregated (7 days), and also saves to disk."""
    INTERVAL = 5
    WINDOW = 600
    RANGES = {"10m": 600, "3h": 10800, "6h": 21600, "24h": 86400, "1w": 604800}

    def __init__(self):
        super().__init__(daemon=True, name="ping")
        self.points = collections.deque(maxlen=self.WINDOW // self.INTERVAL + 2)
        self.long = collections.deque(maxlen=10080)  # per minute: t, ms (average), hi, n (samples), ok (replies)
        self._acc, self._acc_min = [], None
        self.lock = threading.Lock()
        self.target = None
        self.history_path = os.path.join(core.DATA_DIR, "ping_history.json")
        try:
            with open(self.history_path, encoding="utf-8") as f:
                data = json.load(f)
            if data.get("target") == self.configured_target():
                cutoff = time.time() - 7 * 86400
                self.long.extend(p for p in data.get("long", []) if p.get("t", 0) > cutoff)
                self.target = data["target"]
        except Exception:
            pass

    def save_history(self):
        with self.lock:
            data = {"target": self.target, "long": list(self.long)}
        tmp = self.history_path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, separators=(",", ":"))
            os.replace(tmp, self.history_path)
        except Exception as e:
            print("Ping history save failed:", e)

    @staticmethod
    def _minute(acc, minute):
        ok = [p["ms"] for p in acc if p["ms"] is not None]
        return {"t": minute * 60 + 30, "ms": round(sum(ok) / len(ok), 1) if ok else None,
                "hi": max(ok) if ok else None, "lo": min(ok) if ok else None, "n": len(acc), "ok": len(ok)}

    def _aggregate(self, point):
        minute = int(point["t"] // 60)
        if self._acc_min is None:
            self._acc_min = minute
        if minute != self._acc_min and self._acc:
            self.long.append(self._minute(self._acc, self._acc_min))
            self._acc = []
            self._acc_min = minute
        self._acc.append(point)

    @staticmethod
    def configured_target():
        t = str(core.config.settings.get("ping_target") or "8.8.8.8").strip()
        return t if HOST_RE.match(t) else "8.8.8.8"

    _seq = 0

    @staticmethod
    def _checksum(data):
        if len(data) % 2:
            data += b"\x00"
        s = sum(struct.unpack("!%dH" % (len(data) // 2), data))
        s = (s >> 16) + (s & 0xFFFF)
        s += s >> 16
        return ~s & 0xFFFF

    @classmethod
    def icmp_ping(cls, host, timeout=2.0):
        """Native ICMP echo (root: raw socket, otherwise ping-socket) – does not start a separate process. Return:
        ms, None (no response) or False (unusable, external ping needed)."""
        try:
            addr = socket.gethostbyname(host)
        except OSError:
            return None
        sock, raw = None, True
        for kind in (socket.SOCK_RAW, socket.SOCK_DGRAM):
            try:
                sock = socket.socket(socket.AF_INET, kind, socket.IPPROTO_ICMP)
                raw = kind == socket.SOCK_RAW
                break
            except (PermissionError, OSError):
                continue
        if sock is None:
            return False
        try:
            cls._seq = (cls._seq + 1) & 0xFFFF
            ident = os.getpid() & 0xFFFF
            payload = b"lapios-ping-" + struct.pack("!d", time.time())
            header = struct.pack("!BBHHH", 8, 0, 0, ident, cls._seq)
            header = struct.pack("!BBHHH", 8, 0, cls._checksum(header + payload), ident, cls._seq)
            t0 = time.perf_counter()
            sock.sendto(header + payload, (addr, 0))
            while True:
                left = timeout - (time.perf_counter() - t0)
                if left <= 0:
                    return None
                ready, _, _ = select.select([sock], [], [], left)
                if not ready:
                    return None
                data, src = sock.recvfrom(2048)
                if raw:
                    data = data[(data[0] & 0x0F) * 4:]  # IP header truncation
                if len(data) < 8:
                    continue
                typ, _code, _sum, rid, rseq = struct.unpack("!BBHHH", data[:8])
                # with a ping socket the kernel rewrites the identifier, so only the sequence number is checked
                if typ == 0 and rseq == cls._seq and src[0] == addr and (not raw or rid == ident):
                    return round((time.perf_counter() - t0) * 1000, 1)
        except OSError:
            return None
        finally:
            sock.close()

    @classmethod
    def ping_once(cls, host):
        """Response time ms, or None if no response received."""
        if core.IS_LINUX and ":" not in host:
            res = cls.icmp_ping(host)
            if res is not False:
                return res
        if core.which("ping"):
            cmd = ["ping", "-c", "1", "-W", "2", host] if core.IS_LINUX else ["ping", "-n", "1", "-w", "2000", host]
            code, out, _ = core.run(cmd, timeout=6, env={"LC_ALL": "C"})
            if code != 0:
                return None
            m = PING_RE.search(out)
            return round(float(m.group(1).replace(",", ".")), 1) if m else None
        t0 = time.time()  # ping command missing, TCP connection timeout (DNS port)
        try:
            socket.create_connection((host, 53), timeout=2).close()
            return round((time.time() - t0) * 1000, 1)
        except OSError:
            return None

    def run(self):
        last_save = time.time()
        while True:
            started = time.time()
            host = self.configured_target()
            if host != self.target:
                with self.lock:  # new target: the old measurements can no longer be compared
                    self.points.clear()
                    self.long.clear()
                    self._acc, self._acc_min = [], None
                    self.target = host
            try:
                ms = self.ping_once(host)
            except Exception:
                ms = None
            with self.lock:
                point = {"t": round(time.time(), 1), "ms": ms}
                self.points.append(point)
                self._aggregate(point)
            if time.time() - last_save > 300:
                self.save_history()
                last_save = time.time()
            time.sleep(max(0.5, self.INTERVAL - (time.time() - started)))

    def summary(self, series=False, rng="10m"):
        secs = self.RANGES.get(rng, self.WINDOW)
        cutoff = time.time() - secs
        with self.lock:
            raw = list(self.points)
            if secs > self.WINDOW:
                mins = [p for p in self.long if p["t"] >= cutoff]
                if self._acc:
                    mins.append(self._minute(self._acc, self._acc_min))
        last = raw[-1]["ms"] if raw else None
        if secs <= self.WINDOW:
            pts = [p for p in raw if p["t"] >= cutoff]
            ok = [p["ms"] for p in pts if p["ms"] is not None]
            n, n_ok = len(pts), len(ok)
            avg = round(sum(ok) / n_ok, 1) if ok else None
            lo, hi = (min(ok), max(ok)) if ok else (None, None)
        else:
            pts = [{"t": p["t"], "ms": p["ms"]} for p in mins]
            n = sum(p["n"] for p in mins)
            n_ok = sum(p["ok"] for p in mins)
            got = [p for p in mins if p["ok"]]
            avg = round(sum(p["ms"] * p["ok"] for p in got) / n_ok, 1) if n_ok else None
            lo = min((p.get("lo", p["ms"]) for p in got), default=None)
            hi = max((p["hi"] for p in got), default=None)
            pts = downsample(pts, 480)
        out = {
            "target": self.target or self.configured_target(), "range": rng if rng in self.RANGES else "10m",
            "span": secs, "count": n, "last": last, "avg": avg, "min": lo, "max": hi,
            "loss": round((n - n_ok) * 100.0 / n, 1) if n else None,
        }
        if series:
            out["points"] = pts
        return out


pinger = PingMonitor()


# ----------------------------------------------------------------- static information

def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip().strip("\x00")
    except Exception:
        return ""


_static = None


def static_info():
    global _static
    if _static:
        return _static
    os_name = platform.system() + " " + platform.release()
    if core.IS_WINDOWS:
        os_name = "Windows %s (build %s)" % (platform.release(), platform.version())
    for line in (_read("/etc/os-release") if core.IS_LINUX else "").splitlines():
        if line.startswith("PRETTY_NAME="):
            os_name = line.split("=", 1)[1].strip().strip('"')
    cpu_model = ""
    for line in _read("/proc/cpuinfo").splitlines():
        key = line.split(":", 1)[0].strip().lower()
        if key in ("model name", "hardware", "cpu model") and ":" in line:
            cpu_model = line.split(":", 1)[1].strip()
            break
    if not cpu_model:
        cpu_model = platform.processor() or platform.machine()
    model = _read("/sys/firmware/devicetree/base/model")
    if not model:
        vendor = _read("/sys/devices/virtual/dmi/id/sys_vendor")
        product = _read("/sys/devices/virtual/dmi/id/product_name")
        model = (vendor + " " + product).strip()
    try:
        freq = psutil.cpu_freq()
        max_freq = round(freq.max or freq.current) if freq else None
    except Exception:
        max_freq = None
    _static = {
        "hostname": socket.gethostname(),
        "os": os_name,
        "kernel": platform.release(),
        "arch": platform.machine(),
        "cpu_model": cpu_model,
        "cores_logical": psutil.cpu_count(logical=True),
        "cores_physical": psutil.cpu_count(logical=False),
        "cpu_max_mhz": max_freq,
        "model": model,
        "mem_total": psutil.virtual_memory().total,
        "boot_time": psutil.boot_time(),
        "python": platform.python_version(),
        "version": core.VERSION,
    }
    return _static


def primary_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


_disk_cache = {"t": 0, "data": []}


def disks_summary():
    if time.time() - _disk_cache["t"] < 10:
        return _disk_cache["data"]
    out, seen = [], set()
    for p in _safe(lambda: psutil.disk_partitions(all=False), []):
        if not p.fstype or p.fstype in SKIP_FS:
            continue
        mp = p.mountpoint
        if mp.startswith(("/snap", "/var/lib/docker", "/boot", "/run", "/sys", "/proc", "/dev")):
            continue
        if p.device in seen:
            continue
        try:
            u = psutil.disk_usage(mp)
        except Exception:
            continue
        if u.total == 0:
            continue
        seen.add(p.device)
        out.append({"device": p.device, "mountpoint": mp, "fstype": p.fstype, "total": u.total,
                    "used": u.used, "free": u.free, "percent": u.percent})
    system_root = (os.environ.get("SystemDrive", "C:") + "\\") if core.IS_WINDOWS else "/"
    out.sort(key=lambda d: (d["mountpoint"].upper() != system_root.upper(), d["mountpoint"]))
    _disk_cache.update(t=time.time(), data=out)
    return out


# endpoints

@router.get("/api/system/info")
def system_info():
    info = dict(static_info())
    info["ip"] = primary_ip()
    info["uptime"] = time.time() - info["boot_time"]
    return info


_top_lock = threading.Lock()
_top_cache = {"t": 0, "data": None}
_cid_names = {"t": 0, "map": {}}
CGROUP_RE = re.compile(r"(?:docker[-/]|containerd[-/]|libpod-)([0-9a-f]{64})")


def _container_names():
    """Container ID → name mapping (cached for 15s)"""
    if time.time() - _cid_names["t"] > 15:
        try:
            import dock
            names = {c["id"]: c["name"] for c in dock.list_containers()}
        except Exception:
            names = {}
        _cid_names.update(t=time.time(), map=names)
    return _cid_names["map"]


_pid_cid = {}  # PID → container ID (a process cgroup does not change, just read it once)


def _container_of(pid, names):
    if pid not in _pid_cid:
        try:
            with open("/proc/%d/cgroup" % pid) as f:
                m = CGROUP_RE.search(f.read())
            _pid_cid[pid] = m.group(1) if m else None
        except OSError:
            return None
    cid = _pid_cid[pid]
    return names.get(cid) if cid else None


def top_processes(n=5):
    """Most CPU and memory-intensive processes; those with the same name and those belonging to the same container
    are combined. CPU percentage is relative to the total machine capacity (as the main metric). At least ~1.5mp
    is needed between two calls for psutil to provide real CPU values, so we cache the result for a short time."""
    with _top_lock:
        if _top_cache["data"] is not None and time.time() - _top_cache["t"] < 1.5:
            return _top_cache["data"]
        ncpu = psutil.cpu_count() or 1
        names = _container_names() if core.IS_LINUX else {}
        groups = {}
        for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent", "memory_info"], ad_value=None):
            info = p.info
            if not info["pid"]:
                continue  # Windows "System Idle Process"
            cont = _container_of(info["pid"], names) if names else None
            key = ("c", cont) if cont else ("p", info.get("name") or "?")
            g = groups.get(key)
            if g is None:
                g = groups[key] = {"name": key[1], "container": bool(cont), "cpu": 0.0, "mem": 0.0, "rss": 0, "count": 0}
            mi = info.get("memory_info")
            g["cpu"] += (info.get("cpu_percent") or 0) / ncpu
            g["mem"] += info.get("memory_percent") or 0
            g["rss"] += mi.rss if mi else 0
            g["count"] += 1
        vals = list(groups.values())
        if len(_pid_cid) > 4096:
            _pid_cid.clear()  # Cleanup of old (non-existent) PIDs

        def pick(key):
            out = []
            for g in sorted(vals, key=lambda x: -x[key])[:n]:
                if g[key] <= 0:
                    continue
                out.append({"name": g["name"], "container": g["container"], "count": g["count"],
                            "pct": round(g[key], 1), "rss": g["rss"]})
            return out

        data = {"cpu": pick("cpu"), "mem": pick("mem")}
        _top_cache.update(t=time.time(), data=data)
        return data


# ----------------------------------------------------------------- GPU: being used, driver exists

_gpu_proc_cache = {"t": 0, "data": []}


def gpu_processes():
    """Processes using the GPU (e.g., Jellyfin transcoding), pooled per container – cached for up to 5 seconds."""
    if not collector.has_nvidia or time.time() - _gpu_proc_cache["t"] < 5:
        return _gpu_proc_cache["data"]
    code, out, _ = core.run(["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory",
                             "--format=csv,noheader,nounits"], timeout=5)
    groups = {}
    if code == 0:
        names = _container_names()
        for line in out.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) != 3 or not parts[0].isdigit():
                continue
            cont = _container_of(int(parts[0]), names)
            key = cont or os.path.basename(parts[1]) or "?"
            g = groups.setdefault(key, {"name": key, "container": bool(cont), "mem": 0.0, "count": 0})
            try:
                g["mem"] += float(parts[2])
            except ValueError:
                pass
            g["count"] += 1
    _gpu_proc_cache.update(t=time.time(), data=sorted(groups.values(), key=lambda x: -x["mem"]))
    return _gpu_proc_cache["data"]


_gpu_hw = {"t": 0, "data": None}


def gpu_hardware():
    """Built-in NVIDIA card even if the driver is not running (e.g., a reboot is needed after installation)."""
    if not core.IS_LINUX or time.time() - _gpu_hw["t"] < 300:
        return _gpu_hw["data"]
    data = None
    code, out, _ = core.run(["lspci", "-mm"], timeout=5)
    if code == 0:
        for line in out.splitlines():
            if "NVIDIA" in line and re.search(r'"(VGA compatible controller|3D controller)"', line):
                m = re.findall(r'"([^"]*)"', line)
                name = m[2] if len(m) > 2 else "NVIDIA GPU"
                br = re.search(r"\[([^\]]+)\]", name)
                data = {"name": "NVIDIA " + (br.group(1) if br else name),
                        "driver": os.path.exists("/proc/driver/nvidia/version"),
                        "smi": core.which("nvidia-smi") is not None}
                break
    _gpu_hw.update(t=time.time(), data=data)
    return data


# applications network traffic

_net_lock = threading.Lock()
_net_state = {"t": 0, "map_t": 0, "groups": {}, "prev": {}, "data": []}
TUNNEL_NIC = re.compile(r"^(lo|tun|wg|tailscale|nordlynx)")


def _net_groups():
    """Network namespace → application name and a PID running within it. Containers using the shared network (e.g.,
    Transmission and VPN helper container networks: network_mode: service:…) form a single entry; hosts using
    the host network (network_mode: host) are excluded as their traffic cannot be isolated."""
    import csettings
    import dock
    running = [c for c in dock.list_containers() if c["state"] == "running"]
    by_id = {c["id"]: c for c in running}
    members = {}
    for c in running:
        mode = c.get("network_mode") or ""
        if mode in ("host", "none"):
            continue
        owner = c["id"]
        if mode.startswith("container:"):
            ref = mode.split(":", 1)[1]
            owner = next((x["id"] for x in running if x["id"].startswith(ref) or x["name"] == ref), None)
            if not owner:
                continue
        members.setdefault(owner, []).append(c)
    groups = {}
    for owner, conts in members.items():
        try:
            pid = (dock.api().inspect_container(owner).get("State") or {}).get("Pid")
        except Exception:
            continue
        if not pid:
            continue
        groups[owner] = {"name": _app_title(conts, csettings), "pid": pid}
    return groups


def _app_title(conts, csettings):
    """The application name: compose application, for projects, the project name (e.g., Immich server, redis and
    database appear as one item), otherwise the container's name. VPN helper containers do not have names."""
    main = sorted(conts, key=lambda c: bool(re.search(r"-vpn(-port)?$", c["name"])))[0]
    project = main.get("project")
    try:
        if project:
            import dock
            d = os.path.join(core.APPS_DIR, project)
            if dock.find_compose(d):
                return dock.read_meta(d).get("title") or project
            files = [f for f in (main["labels"].get("com.docker.compose.project.config_files") or "").split(",") if f]
            cm = csettings.casaos_meta(files[0]) if files else {}
            return cm.get("title") or project
        return csettings.container_meta(main["name"], main["labels"]).get("title") or main["name"]
    except Exception:
        return project or main["name"]


def _ns_bytes(pid):
    rx = tx = 0
    with open("/proc/%d/net/dev" % pid) as f:
        for line in f.readlines()[2:]:
            name, _, rest = line.partition(":")
            if TUNNEL_NIC.match(name.strip()):
                continue  # VPN traffic on the physical (eth0) volume is encrypted as usual
            cols = rest.split()
            rx += int(cols[0])
            tx += int(cols[8])
    return rx, tx


def top_network(n=3):
    """Most network traffic generating applications (containers) – from /proc without docker stats."""
    if not core.IS_LINUX:
        return []
    with _net_lock:
        st = _net_state
        now = time.time()
        if now - st["t"] < 1.5:
            return st["data"]
        if now - st["map_t"] > 15:
            st["groups"], st["map_t"] = _net_groups(), now
        prev, cur, out = st["prev"], {}, []
        for key, g in st["groups"].items():
            try:
                rx, tx = _ns_bytes(g["pid"])
            except (OSError, ValueError, IndexError):
                st["map_t"] = 0  # The container has restarted – it will reread the next time around
                continue
            cur[key] = (now, rx, tx)
            p = prev.get(key)
            if p and now > p[0] and rx >= p[1] and tx >= p[2]:
                dt = now - p[0]
                out.append({"name": g["name"], "rx": round((rx - p[1]) / dt), "tx": round((tx - p[2]) / dt)})
        apps = {}
        for x in out:  # an application with multiple containers (on a separate network) combined
            a = apps.setdefault(x["name"], {"name": x["name"], "rx": 0, "tx": 0})
            a["rx"] += x["rx"]
            a["tx"] += x["tx"]
        out = sorted(apps.values(), key=lambda x: -(x["rx"] + x["tx"]))
        st.update(t=now, prev=cur, data=[x for x in out if x["rx"] + x["tx"] > 0][:n])
        return st["data"]


@router.get("/api/system/live")
def system_live(top: int = 0, ping: int = 0):
    with collector.lock:
        point = dict(collector.latest)
        cores = list(collector.cores)
        nics = dict(collector.nics)
        gpu = collector.gpu
    nvidia = any(g["vendor"] == "nvidia" for g in gpu or [])
    vm = psutil.virtual_memory()
    sw = _safe(psutil.swap_memory, None)
    try:
        load = [round(x, 2) for x in os.getloadavg()]
    except (OSError, AttributeError):
        load = None
    try:
        freq = psutil.cpu_freq()
        cur_freq = round(freq.current) if freq else None
    except Exception:
        cur_freq = None
    return {
        "point": point,
        "top": dict(top_processes(), net=top_network()) if top else None,
        "ping": pinger.summary(series=bool(ping)),
        "cores": cores,
        "freq": cur_freq,
        "mem": {"total": vm.total, "available": vm.available, "used": vm.total - vm.available,
                "cached": getattr(vm, "cached", 0), "buffers": getattr(vm, "buffers", 0),
                "percent": point.get("mem", vm.percent)},
        "swap": {"total": sw.total, "used": sw.used, "percent": sw.percent} if sw else {"total": 0, "used": 0, "percent": 0},
        "disks": disks_summary(),
        "nics": nics,
        "load": load,
        "uptime": time.time() - psutil.boot_time(),
        "procs": len(psutil.pids()),
        "gpu": gpu,
        "gpu_procs": gpu_processes() if top and nvidia and collector.has_nvidia else None,
        "gpu_hw": None if nvidia else gpu_hardware(),
    }


@router.get("/api/system/history")
def system_history(range: str = "15m"):
    return {"points": collector.history(range)}


@router.get("/api/system/ping")
def system_ping(range: str = "10m"):
    return pinger.summary(series=True, rng=range)


@router.get("/api/system/sensors")
def system_sensors():
    out = {"temps": [], "fans": []}
    try:
        for chip, entries in (psutil.sensors_temperatures() or {}).items():
            for i, t in enumerate(entries):
                out["temps"].append({"chip": chip, "label": t.label or "%s #%d" % (chip, i + 1),
                                     "current": t.current, "high": t.high, "critical": t.critical})
    except Exception:
        pass
    try:
        for chip, entries in (psutil.sensors_fans() or {}).items():
            for i, f in enumerate(entries):
                out["fans"].append({"chip": chip, "label": f.label or "%s #%d" % (chip, i + 1),
                                    "rpm": f.current})
    except Exception:
        pass
    return out


@router.get("/api/system/processes")
def processes():
    ncpu = psutil.cpu_count() or 1
    out = []
    attrs = ["pid", "name", "username", "cpu_percent", "memory_percent", "memory_info", "status",
             "create_time", "cmdline", "num_threads", "ppid"]
    for p in psutil.process_iter(attrs, ad_value=None):
        info = p.info
        mem = info.get("memory_info")
        cmd = info.get("cmdline") or []
        out.append({
            "pid": info["pid"], "ppid": info.get("ppid"), "name": info.get("name") or "?",
            "user": info.get("username") or "", "cpu": round((info.get("cpu_percent") or 0) / ncpu, 1),
            "mem": round(info.get("memory_percent") or 0, 2), "rss": mem.rss if mem else 0,
            "status": info.get("status") or "", "started": info.get("create_time") or 0,
            "threads": info.get("num_threads") or 0, "cmd": " ".join(cmd)[:500],
        })
    return {"processes": out}


@router.post("/api/system/processes/{pid}/signal")
def process_signal(pid: int, data: dict = Body(...)):
    if pid in (0, 1) or pid == os.getpid():
        core.fail("This operation cannot be interrupted.")
    sig_name = data.get("signal", "TERM")
    sigs = {"TERM": signal.SIGTERM, "KILL": getattr(signal, "SIGKILL", signal.SIGTERM),
            "HUP": getattr(signal, "SIGHUP", signal.SIGTERM)}
    if sig_name not in sigs:
        core.fail("Unknown identifier.")
    try:
        psutil.Process(pid).send_signal(sigs[sig_name])
    except psutil.NoSuchProcess:
        core.fail("The process has stopped running.", 404)
    except psutil.AccessDenied:
        core.fail("Access denied.", 403)
    return {"ok": True}


# network

_win_net = {"t": 0, "gw": None, "dns": []}


def _windows_net():
    """Default gateway and DNS servers on Windows (PowerShell NetTCPIP / DnsClient modules), cached for a minute."""
    if time.time() - _win_net["t"] < 60:
        return _win_net
    script = ("$g = Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue | Sort-Object RouteMetric | "
              "Select-Object -First 1 -ExpandProperty NextHop; "
              "$d = Get-DnsClientServerAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | "
              "ForEach-Object { $_.ServerAddresses }; Write-Output (\"GW=\" + $g); $d | Sort-Object -Unique | "
              "ForEach-Object { Write-Output (\"DNS=\" + $_) }")
    code, out, _e = core.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=20)
    gw, dns = None, []
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("GW=") and len(line) > 3:
            gw = line[3:]
        elif line.startswith("DNS=") and line[4:] not in dns:
            dns.append(line[4:])
    _win_net.update(t=time.time(), gw=gw, dns=dns)
    return _win_net


def default_gateway():
    if core.IS_WINDOWS:
        return _windows_net()["gw"]
    for line in _read("/proc/net/route").splitlines()[1:]:
        parts = line.split()
        if len(parts) > 2 and parts[1] == "00000000":
            try:
                return socket.inet_ntoa(bytes.fromhex(parts[2])[::-1])
            except Exception:
                pass
    return None


def dns_servers():
    if core.IS_WINDOWS:
        return list(_windows_net()["dns"])
    out = []
    for line in _read("/etc/resolv.conf").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == "nameserver":
            out.append(parts[1])
    return out


@router.get("/api/net/interfaces")
def net_interfaces():
    addrs = _safe(psutil.net_if_addrs, {})
    stats = _safe(psutil.net_if_stats, {})
    io = _safe(lambda: psutil.net_io_counters(pernic=True), {}) or {}
    with collector.lock:
        rates = dict(collector.nics)
    af_link = getattr(psutil, "AF_LINK", -1)
    out = []
    for name, lst in addrs.items():
        st = stats.get(name)
        c = io.get(name)
        item = {"name": name, "up": bool(st and st.isup), "speed": st.speed if st else 0,
                "mtu": st.mtu if st else 0, "ipv4": [], "ipv6": [], "mac": "",
                "virtual": bool(VIRTUAL_NIC.match(name)),
                "rx_total": c.bytes_recv if c else 0, "tx_total": c.bytes_sent if c else 0,
                "rx": rates.get(name, {}).get("rx", 0), "tx": rates.get(name, {}).get("tx", 0)}
        for a in lst:
            if a.family == socket.AF_INET:
                item["ipv4"].append({"addr": a.address, "netmask": a.netmask})
            elif a.family == socket.AF_INET6:
                item["ipv6"].append(a.address.split("%")[0])
            elif a.family == af_link:
                item["mac"] = a.address
        out.append(item)
    out.sort(key=lambda i: (i["virtual"], not i["up"], i["name"]))
    return {"interfaces": out, "gateway": default_gateway(), "dns": dns_servers(),
            "hostname": socket.gethostname(), "ip": primary_ip()}


@router.get("/api/net/ports")
def net_ports():
    out, seen = [], set()
    try:
        conns = psutil.net_connections(kind="inet")
    except psutil.AccessDenied:
        core.fail("To retrieve the port list, root privileges are required.", 403)
    except Exception as e:
        core.fail("The port list is not available: %s" % e)
    names = {}
    for c in conns:
        is_tcp = c.type == socket.SOCK_STREAM
        if is_tcp and c.status != psutil.CONN_LISTEN:
            continue
        if not is_tcp and c.raddr:
            continue
        if not c.laddr:
            continue
        key = (is_tcp, c.laddr.ip, c.laddr.port)
        if key in seen:
            continue
        seen.add(key)
        pname = ""
        if c.pid:
            if c.pid not in names:
                try:
                    names[c.pid] = psutil.Process(c.pid).name()
                except Exception:
                    names[c.pid] = ""
            pname = names[c.pid]
        out.append({"proto": "TCP" if is_tcp else "UDP", "ip": c.laddr.ip, "port": c.laddr.port,
                    "pid": c.pid, "process": pname,
                    "ipv6": c.family == socket.AF_INET6})
    out.sort(key=lambda x: (x["port"], x["proto"]))
    established = 0
    for c in conns:
        if c.status == psutil.CONN_ESTABLISHED:
            established += 1
    return {"ports": out, "established": established}


def listening_ports():
    try:
        return {c.laddr.port for c in psutil.net_connections(kind="inet")
                if c.laddr and (c.status == psutil.CONN_LISTEN or c.type == socket.SOCK_DGRAM)}
    except Exception:
        return set()


HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-:]{0,252}$")


@router.post("/api/net/ping")
def ping(data: dict = Body(...)):
    host = str(data.get("host", "")).strip()
    if not HOST_RE.match(host):
        core.fail("Invalid address.")
    if core.IS_LINUX:
        cmd = ["ping", "-c", "4", "-W", "2", host]
    else:
        cmd = ["ping", "-n", "4", host]
    code, out, err = core.run(cmd, timeout=25)
    ok = code == 0 and (not core.IS_WINDOWS or "ttl=" in out.lower())  # Windows: "unreachable" also exits with 0
    return {"ok": ok, "output": (out + err).strip()}


@router.post("/api/net/traceroute")
def traceroute(data: dict = Body(...)):
    host = str(data.get("host", "")).strip()
    if not HOST_RE.match(host):
        core.fail("Invalid address.")
    if core.IS_WINDOWS:
        cmd = ["tracert", "-d", "-h", "20", "-w", "2000", host]
    elif core.which("traceroute"):
        cmd = ["traceroute", "-w", "2", "-q", "1", "-m", "20", host]
    elif core.which("tracepath"):
        cmd = ["tracepath", "-m", "20", host]
    else:
        core.fail("Neither traceroute nor tracepath is installed.")
    code, out, err = core.run(cmd, timeout=90)
    return {"ok": code == 0, "output": (out + err).strip()}


@router.post("/api/net/dns")
def dns_lookup(data: dict = Body(...)):
    host = str(data.get("host", "")).strip()
    if not HOST_RE.match(host):
        core.fail("Invalid address.")
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as e:
        return {"ok": False, "output": "Resolution failed: %s" % e}
    addrs = sorted({i[4][0] for i in infos})
    return {"ok": True, "output": "\n".join(addrs)}


_block = os.urandom(1024 * 1024)


@router.get("/api/net/speedtest/download")
def speedtest_download(mb: int = 50):
    mb = max(1, min(int(mb), 1000))

    def gen():
        for _ in range(mb):
            yield _block

    return StreamingResponse(gen(), media_type="application/octet-stream",
                             headers={"Cache-Control": "no-store", "Content-Length": str(mb * 1024 * 1024)})


@router.post("/api/net/speedtest/upload")
async def speedtest_upload(request: Request):
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
    return {"bytes": total}


@router.get("/api/net/publicip")
def public_ip():
    for url in ("https://api.ipify.org", "https://ifconfig.me/ip", "https://icanhazip.com"):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "curl/8"})
            with urllib.request.urlopen(req, timeout=6) as r:
                ip = r.read(100).decode().strip()
                if ip:
                    return {"ip": ip}
        except Exception:
            continue
    core.fail("The public IP cannot be resolved (no internet?).", 502)
