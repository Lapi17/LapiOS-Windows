"""AMD and Intel graphics cards (NVIDIA: nvidia-smi in sysinfo.py) – read from the system itself, no extra program.

Linux: sysfs (amdgpu, radeon, i915, xe). Windows: the same sources as Task Manager (D3DKMT and performance counters),
which work with every vendor; power draw and fan speed of AMD cards come from the AMD driver's own library (ADL).
Every value may be None: the interface only shows what the card reports. Memory is in MiB, as with nvidia-smi.
"""
import glob
import os
import re
import time

import core

VENDORS = {0x1002: "AMD", 0x8086: "Intel", 0x10DE: "NVIDIA", 0x5143: "Qualcomm"}
MIB = 1048576
SYS_DRM = "/sys/class/drm"


def _entry(vendor, name):
    return {"vendor": vendor.lower(), "name": name, "util": None, "mem_used": None, "mem_total": None, "temp": None,
            "power": None, "power_limit": None, "fan": None, "clock": None, "video": None}


# ------------------------------------------------------------------ Linux

def _read(*path):
    try:
        with open(os.path.join(*path), encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return None


def _num(*path):
    try:
        return float(_read(*path))
    except (TypeError, ValueError):
        return None


class LinuxReader:
    def __init__(self):
        self._names = {}
        self._idle = {}  # card → (time, idle milliseconds)

    def _name(self, dev, vendor):
        if dev in self._names:
            return self._names[dev]
        name = _read(dev, "product_name") or ""
        slot = re.search(r"^PCI_SLOT_NAME=([0-9a-fA-F:.]+)$", _read(dev, "uevent") or "", re.M)
        if not name and slot and core.which("lspci"):
            code, out, _ = core.run(["lspci", "-mm", "-s", slot.group(1)], timeout=5)
            m = re.findall(r'"([^"]*)"', out) if code == 0 else []
            if len(m) > 2:
                br = re.search(r"\[([^\]]+)\]", m[2])
                name = br.group(1) if br else m[2]
        name = name or "GPU"
        self._names[dev] = name if name.upper().startswith(vendor.upper()) else "%s %s" % (vendor, name)
        return self._names[dev]

    def _intel_util(self, card, dev):
        """Intel has no load value: the share of time the card did not spend in its idle state."""
        idle = None
        for pattern in (os.path.join(card, "gt", "gt0", "rc6_residency_ms"), os.path.join(card, "power", "rc6_residency_ms"),
                        os.path.join(dev, "tile0", "gt0", "gtidle", "idle_residency_ms")):
            idle = _num(pattern)
            if idle is not None:
                break
        if idle is None:
            return None
        now = time.monotonic()
        prev = self._idle.get(card)
        self._idle[card] = (now, idle)
        if not prev or now - prev[0] < 0.2 or idle < prev[1]:
            return None
        return round(max(0.0, min(100.0, 100 - (idle - prev[1]) / ((now - prev[0]) * 10))), 1)

    def read(self):
        gpus = []
        for card in sorted(glob.glob(os.path.join(SYS_DRM, "card*"))):
            if not re.search(r"card\d+$", card):
                continue  # connectors: card0-HDMI-A-1
            dev = os.path.join(card, "device")
            try:
                vendor = VENDORS.get(int(_read(dev, "vendor") or "0", 16))
            except ValueError:
                continue
            if vendor not in ("AMD", "Intel"):
                continue
            g = _entry(vendor, self._name(dev, vendor))
            gpus.append(g)
            if _read(dev, "power", "runtime_status") == "suspended":
                g["util"] = 0.0  # switched off to save power: reading its sensors would wake it up
                continue
            g["util"] = _num(dev, "gpu_busy_percent") if vendor == "AMD" else self._intel_util(card, dev)
            g["video"] = _num(dev, "vcn_busy_percent")
            used, total = _num(dev, "mem_info_vram_used"), _num(dev, "mem_info_vram_total")
            if total and used is not None:
                g["mem_used"], g["mem_total"] = used / MIB, total / MIB
            for hw in sorted(glob.glob(os.path.join(dev, "hwmon", "hwmon*"))):
                t = _num(hw, "temp1_input")
                if t is not None and 0 < t < 150000:
                    g["temp"] = round(t / 1000, 1)
                p = _num(hw, "power1_average")
                p = _num(hw, "power1_input") if p is None else p
                if p is not None:
                    g["power"] = round(p / 1e6, 1)
                cap = _num(hw, "power1_cap")
                if cap:
                    g["power_limit"] = round(cap / 1e6)
                rpm, top, pwm = _num(hw, "fan1_input"), _num(hw, "fan1_max"), _num(hw, "pwm1")
                if rpm is not None and top:
                    g["fan"] = round(min(100.0, rpm / top * 100))
                elif pwm is not None:
                    g["fan"] = round(min(100.0, pwm / 255 * 100))
        return gpus


# ------------------------------------------------------------------ Windows

class WindowsReader:
    RESCAN = 60  # seconds: a driver update or restart gives the card a new identifier

    def __init__(self):
        import ctypes as c
        from ctypes import wintypes as w
        self.c, self.w = c, w

        class LUID(c.Structure):
            _fields_ = [("lo", w.DWORD), ("hi", w.LONG)]

        class AdapterInfo(c.Structure):
            _fields_ = [("handle", c.c_uint), ("luid", LUID), ("sources", c.c_ulong), ("precise", w.BOOL)]

        class Enum(c.Structure):
            _fields_ = [("count", c.c_ulong), ("adapters", c.POINTER(AdapterInfo))]

        class Query(c.Structure):
            _fields_ = [("handle", c.c_uint), ("type", c.c_uint), ("data", c.c_void_p), ("size", c.c_uint)]

        class Perf(c.Structure):
            _fields_ = [("index", c.c_uint32), ("mem_freq", c.c_uint64), ("max_mem_freq", c.c_uint64),
                        ("max_mem_freq_oc", c.c_uint64), ("mem_bw", c.c_uint64), ("pcie_bw", c.c_uint64),
                        ("fan_rpm", c.c_uint32), ("power", c.c_uint32), ("temp", c.c_uint32), ("state", c.c_ubyte)]

        class Value(c.Structure):
            _fields_ = [("status", w.DWORD), ("value", c.c_double)]

        class Item(c.Structure):
            _fields_ = [("name", c.c_wchar_p), ("v", Value)]

        self.AdapterInfo, self.Enum, self.Query, self.Perf, self.Item = AdapterInfo, Enum, Query, Perf, Item
        sysdir = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        self.gdi = c.WinDLL(os.path.join(sysdir, "gdi32.dll"))
        self.adapters, self._scan_t = [], 0.0
        self._start_counters(os.path.join(sysdir, "pdh.dll"))
        self.adl = None
        try:
            self.adl = _Adl(os.path.join(sysdir, "atiadlxx.dll"))
        except Exception:
            pass  # no AMD driver

    # --- adapters
    def _query(self, handle, kind, buf):
        c = self.c
        q = self.Query(handle, kind, c.addressof(buf), c.sizeof(buf))
        return self.gdi.D3DKMTQueryAdapterInfo(c.byref(q)) == 0

    def _scan(self):
        c = self.c
        for a in self.adapters:
            self.gdi.D3DKMTCloseAdapter(c.byref(c.c_uint(a["handle"])))
        self.adapters, self._scan_t = [], time.monotonic()
        e = self.Enum(0, None)
        if self.gdi.D3DKMTEnumAdapters2(c.byref(e)) != 0 or not e.count:
            return
        arr = (self.AdapterInfo * e.count)()
        e.adapters = arr
        if self.gdi.D3DKMTEnumAdapters2(c.byref(e)) != 0:
            return
        for a in arr[:e.count]:
            kind, ids, seg = c.c_uint(), (c.c_uint * 7)(), (c.c_ulonglong * 3)()
            name, addr = (c.c_wchar * (260 * 4))(), (c.c_uint * 3)()
            ok = self._query(a.handle, 15, kind) and self._query(a.handle, 31, ids)
            vendor = VENDORS.get(ids[1]) if ok else None
            # only real cards that can draw: no software renderer, remote desktop or virtual display
            if not vendor or not kind.value & 1 or kind.value & 4:
                self.gdi.D3DKMTCloseAdapter(c.byref(c.c_uint(a.handle)))
                continue
            title = c.wstring_at(name) if self._query(a.handle, 8, name) else ""
            title = re.sub(r"\((R|TM)\)", "", title)
            self._query(a.handle, 3, seg)
            self.adapters.append({
                "handle": a.handle, "luid": "luid_0x%08x_0x%08x" % (a.luid.hi & 0xFFFFFFFF, a.luid.lo), "vendor": vendor,
                "name": re.sub(r"\s+", " ", title).strip() or vendor + " GPU", "mem": seg[0],
                "pci": tuple(addr) if self._query(a.handle, 6, addr) else None})

    # --- performance counters
    def _start_counters(self, dll):
        c, w = self.c, self.w
        self.pdh = p = c.WinDLL(dll)
        p.PdhOpenQueryW.argtypes = [c.c_wchar_p, c.c_size_t, c.POINTER(c.c_void_p)]
        p.PdhAddEnglishCounterW.argtypes = [c.c_void_p, c.c_wchar_p, c.c_size_t, c.POINTER(c.c_void_p)]
        p.PdhCollectQueryData.argtypes = [c.c_void_p]
        p.PdhGetFormattedCounterArrayW.argtypes = [c.c_void_p, w.DWORD, c.POINTER(w.DWORD), c.POINTER(w.DWORD), c.c_void_p]
        self.query, self.counters = c.c_void_p(), {}
        if p.PdhOpenQueryW(None, 0, c.byref(self.query)) != 0:
            return
        for key, path in (("engine", r"\GPU Engine(*)\Utilization Percentage"), ("mem", r"\GPU Adapter Memory(*)\Dedicated Usage")):
            h = c.c_void_p()
            if p.PdhAddEnglishCounterW(self.query, path, 0, c.byref(h)) == 0:  # English names work on every language
                self.counters[key] = h
        p.PdhCollectQueryData(self.query)

    def _values(self, key):
        c, w = self.c, self.w
        h = self.counters.get(key)
        if not h:
            return None
        size, count = w.DWORD(0), w.DWORD(0)
        for _ in range(3):  # the list may grow between the two calls
            buf = (c.c_byte * size.value)() if size.value else None
            r = self.pdh.PdhGetFormattedCounterArrayW(h, 0x200, c.byref(size), c.byref(count), buf) & 0xFFFFFFFF
            if r == 0 and buf is not None:
                items = c.cast(buf, c.POINTER(self.Item))
                return [(items[i].name.lower(), items[i].v.value) for i in range(count.value) if items[i].v.status in (0, 1)]
            if r != 0x800007D2:  # PDH_MORE_DATA
                return None
        return None

    def read(self):
        if not self._scan_t or time.monotonic() - self._scan_t > self.RESCAN:
            self._scan()
        if not self.adapters:
            return []
        self.pdh.PdhCollectQueryData(self.query)
        engine, mem = self._values("engine"), self._values("mem")
        gpus = []
        for a in self.adapters:
            g = _entry(a["vendor"], a["name"])
            if engine is not None:
                g.update(engine_load(engine, a["luid"]))
            if a["mem"]:
                g["mem_total"] = a["mem"] / MIB
                g["mem_used"] = sum(v for n, v in mem or [] if n.startswith(a["luid"])) / MIB if mem is not None else None
            if len(self.adapters) == 1 or g["util"]:  # an idle second card may be switched off: do not wake it up
                perf = self.Perf()
                if self._query(a["handle"], 62, perf) and 0 < perf.temp < 1500:
                    g["temp"] = perf.temp / 10
                if self.adl and a["vendor"] == "AMD":
                    g.update(self.adl.read(a["pci"]))
            gpus.append(g)
        return gpus


def engine_load(values, luid):
    """Load as in Task Manager: the processes are added up per engine, and the busiest engine counts."""
    engines = {}
    for name, v in values:
        m = re.search(r"(luid_0x[0-9a-f]+_0x[0-9a-f]+)_(phys_\d+_eng_\d+)_engtype_(.*)$", name)
        if m and m.group(1) == luid:
            key = (m.group(2), m.group(3))
            engines[key] = engines.get(key, 0.0) + v
    video = [v for (_e, kind), v in engines.items() if "video" in kind]
    return {"util": round(min(100.0, max(engines.values(), default=0.0)), 1),
            "video": round(min(100.0, max(video)), 1) if video else None}


class _Adl:
    """AMD Display Library, part of the AMD driver (System32): temperature, power draw, fan."""
    TEMP, FAN, ASIC_POWER, BOARD_POWER, CLOCK = 8, 15, 23, 73, 1

    def __init__(self, dll):
        import ctypes as c
        self.c = c
        self.lib = c.WinDLL(dll)

        class Info(c.Structure):
            _fields_ = [("size", c.c_int), ("index", c.c_int), ("udid", c.c_char * 256), ("bus", c.c_int), ("device", c.c_int),
                        ("function", c.c_int), ("vendor", c.c_int), ("name", c.c_char * 256), ("display", c.c_char * 256),
                        ("present", c.c_int), ("exist", c.c_int), ("path", c.c_char * 256), ("path_ext", c.c_char * 256),
                        ("pnp", c.c_char * 256), ("os_index", c.c_int)]

        class Log(c.Structure):
            _fields_ = [("size", c.c_int), ("sensors", (c.c_int * 2) * 256)]

        self.Info, self.Log = Info, Log
        self._buffers = []

        def alloc(n):
            self._buffers.append(c.create_string_buffer(max(1, n)))
            return c.addressof(self._buffers[-1])

        self._alloc = c.WINFUNCTYPE(c.c_void_p, c.c_int)(alloc)  # must stay alive as long as the library
        self.ctx = c.c_void_p()
        if self.lib.ADL2_Main_Control_Create(self._alloc, 1, c.byref(self.ctx)) != 0:
            raise OSError("ADL is not available")
        self.index = {}

    def _find(self, pci):
        if pci not in self.index:
            c, n = self.c, self.c.c_int()
            self.lib.ADL2_Adapter_NumberOfAdapters_Get(self.ctx, c.byref(n))
            if n.value > 0:
                arr = (self.Info * n.value)()
                if self.lib.ADL2_Adapter_AdapterInfo_Get(self.ctx, arr, c.sizeof(arr)) == 0:
                    for i in arr:
                        self.index.setdefault((i.bus, i.device, i.function), i.index)
            self.index.setdefault(pci, None)
        return self.index[pci]

    def read(self, pci):
        i = self._find(pci) if pci else None
        log = self.Log()
        if i is None or self.lib.ADL2_New_QueryPMLogData_Get(self.ctx, i, self.c.byref(log)) != 0:
            return {}
        get = lambda k: log.sensors[k][1] if log.sensors[k][0] else None  # noqa: E731
        power = get(self.BOARD_POWER)
        out = {"temp": get(self.TEMP), "fan": get(self.FAN), "clock": get(self.CLOCK),
               "power": get(self.ASIC_POWER) if power is None else power}
        return {k: float(v) for k, v in out.items() if v is not None and 0 <= v < 10000}


# ------------------------------------------------------------------ common

_reader = None
_retry = 0.0


def read(skip_nvidia=False):
    """The graphics cards, the one with the most memory first. Never raises: a missing card must not break the monitoring."""
    global _reader, _retry
    if time.monotonic() < _retry:
        return []
    try:
        if _reader is None:
            _reader = WindowsReader() if core.IS_WINDOWS else LinuxReader()
        gpus = [g for g in _reader.read() if not (skip_nvidia and g["vendor"] == "nvidia")]
        return sorted(gpus, key=lambda g: -(g["mem_total"] or 0))
    except Exception as e:
        print("The graphics card cannot be read:", e)
        _reader, _retry = None, time.monotonic() + 300
        return []
