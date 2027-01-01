"""KanOS self-test. It starts an isolated, temporary KanOS instance (with a separate data folder, only on
127.0.0.1, on a random port) and tests the API, then shuts it down and clears everything. It does not touch the
real settings and files. Run: sudo kanos selftest (or: python3 tests/selftest.py)"""
import base64
import http.cookiejar
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(BASE, "app")
IS_LINUX = sys.platform.startswith("linux")
IS_WINDOWS = os.name == "nt"


def _under_wine():
    """Wine runs the Windows build for testing, but without performance counters, ping.exe and the OpenSSH tools."""
    if not IS_WINDOWS:
        return False
    try:
        import ctypes
        return hasattr(ctypes.windll.ntdll, "wine_get_version")
    except Exception:
        return False


WINE = _under_wine()


def same_path(a, b):
    """The Windows edition sends paths with forward slashes (C:/x) - compare them as the OS does."""
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))
FULL_OS = not WINE  # psutil counters, interfaces, port list, ping are available
COLOR = sys.stdout.isatty()
results = []


def mark(name, ok, detail=""):
    results.append((name, ok, detail))
    sym = ("\033[32m✔\033[0m" if COLOR else "OK  ") if ok else ("\033[31m✘\033[0m" if COLOR else "FAIL")
    print("  %s %s%s" % (sym, name, "" if ok else "  →  %s" % str(detail)[:300]), flush=True)


def check(name, fn):
    try:
        res = fn()
        mark(name, res is not False, "" if res is not False else "condition not met")
    except Exception as e:  # noqa
        mark(name, False, "%s: %s" % (type(e).__name__, e))


def section(title):
    print("\n" + ("\033[1m%s\033[0m" % title if COLOR else title), flush=True)


def sample_values(app):
    """Fills in the template fields as a user would (password, required text fields)."""
    vals = {}
    for f in app["fields"]:
        if f.get("type") == "password":
            vals[f["key"]] = "Teszt1234jelszoHosszu2026"
        elif f.get("type", "text") == "text" and not f.get("default") and f.get("required", True):
            vals[f["key"]] = "teszt"
    return vals


# unit tests (internal functions)
DATA = ""


def unit_tests(tmp):
    section("Internal functions")
    import core
    import firewall
    import admin
    import storage
    import backup
    import dock

    if IS_WINDOWS:
        check("Sensitive host folders for containers (Windows)", lambda: all(dock.sensitive_host_path(x) for x in
              ("C:/", "D:/", "C:/Windows", "C:/Windows/System32", "C:/Program Files/x", "C:/Users", "C:/Users/bob",
               "C:/Users/bob/AppData/Roaming", "C:/Users/bob/.ssh", "C:/ProgramData", "//./pipe/docker_engine"))
              and not any(dock.sensitive_host_path(x) for x in ("C:/KanOS-Data", "C:/KanOS-Data/AppData/x",
                                                               "C:/Users/bob/Videos", "D:/Media")))
        import files
        check("Windows system and secret folders", lambda: files.is_system_path("C:\\Windows\\System32")
              and files.is_system_path("C:\\Users\\bob\\AppData\\Roaming\\Microsoft") and files.is_system_path("D:\\")
              and not files.is_system_path("D:\\Media") and files.is_secret_path("C:\\Windows\\System32\\config\\SAM")
              and files.is_secret_path(os.path.join(core.DATA_DIR, "config.json")) and not files.is_secret_path("D:\\Media\\a.mkv"))
        def rejected(fn, *args):
            try:
                fn(*args)
            except Exception:
                return True
            return False
        check("Windows: unsafe names rejected (ADS, device names, trailing dot/space, drive)", lambda: all(
              rejected(files.valid_name, n) for n in ("a:b", "CON", "nul.txt", "COM1", "x.", "x ", "a|b", "C:"))
              and files.valid_name("Mappa ő.txt") == "Mappa ő.txt")
        check("Windows: NTFS path tricks rejected", lambda: all(rejected(files.norm, p) for p in (
              "C:/Windows::$INDEX_ALLOCATION/System32", "C:/Windows./System32", "C:/x/CON", "//server/share", "\\\\?\\C:\\Windows")))
        check("Windows: profile AppData, NTUSER.DAT and set-up files are secret", lambda: files.is_secret_path("C:\\Users\\bob\\AppData\\Local\\x")
              and files.is_secret_path("C:\\Users\\bob\\NTUSER.DAT") and files.is_secret_path(os.path.join(os.environ.get("SystemRoot", "C:\\Windows"), "Panther", "unattend.xml"))
              and not files.is_secret_path("C:\\Users\\bob\\Videos\\a.mkv"))
        import csettings
        import windocker
        check("Windows: host folders in the container settings", lambda: csettings.is_host_path("D:/Media") and csettings.is_host_path("d:\\Media")
              and not csettings.is_host_path("volume_name") and csettings.show_host_path("/run/desktop/mnt/host/c/Users/x") == "C:/Users/x"
              and csettings.show_host_path("C:\\a\\b") == "C:/a/b" and csettings.show_host_path("/var/run/docker.sock") == "/var/run/docker.sock")
        import vpn
        def t_engine():
            import types
            log, state, old = [], {"up": False}, (dock.engine_running, windocker.start_desktop, dock.time)
            dock.engine_running = lambda: state["up"]
            windocker.start_desktop = lambda: state.update(up=True)
            dock.time = types.SimpleNamespace(time=time.time, sleep=lambda s: None)
            try:
                dock.wait_for_engine(types.SimpleNamespace(log=log.append))
            finally:
                dock.engine_running, windocker.start_desktop, dock.time = old
            return len(log) == 2 and state["up"]
        check("Windows: starting an application starts Docker Desktop first", t_engine)
        check("Windows: VPN key folder stays in its place", lambda: all(os.path.dirname(os.path.dirname(vpn.key_dir(
              {"project": a}, b))) == os.path.join(core.DATA_DIR, "vpn") for a, b in (("..", "x"), ("x", ".."), ("a/../..", "b\\.."), (".", "."))))
        check("Windows: other names of the drives need confirmation too", lambda: all(dock.sensitive_host_path(p) for p in (
              "/c/Windows", "/host_mnt/c", "/mnt/host/c", "//c/Users", "\\\\?\\C:\\", "C:/Windows")) and not dock.sensitive_host_path("D:/Media"))
        check("Windows: Docker is looked for on local drives only", lambda: windocker._local_path("D:\\Docker")
              and not any(windocker._local_path(p) for p in ("\\\\host\\share", "//host/share", "\\\\?\\UNC\\host\\x", "Docker", "")))
        check("Windows: Docker tools only with the signature of Docker Inc.", lambda: bool(windocker.SIGNER_RE.search(
              "CN=Docker Inc, O=Docker Inc, L=Palo Alto, S=California, C=US")) and not windocker.SIGNER_RE.search("CN=Docker Inc, O=Evil Ltd")
              and (WINE or not windocker.signed_by_docker([sys.executable])))
        check("Windows: no host network or USB in the app store", lambda: not any("network_mode: host" in l or "rslave" in l
              for x in dock.catalog()["apps"] for l in x["compose"]) and "zigbee2mqtt" not in {x["id"] for x in dock.catalog()["apps"]}
              and "host.docker.internal" in "".join(next(x for x in dock.catalog()["apps"] if x["id"] == "tailscale")["compose"])
              and any("8123:8123" in l for l in next(x for x in dock.catalog()["apps"] if x["id"] == "homeassistant")["compose"]))

        def t_drives():
            home = os.path.splitdrive(core.DATA_DIR)[0]
            other = "D:" if home.upper() != "D:" else "E:"
            return backup._arcname(home + "\\x\\a.txt") == "x/a.txt" and backup._arcname(other + "\\x\\a.txt") == "@%s/x/a.txt" % other[0]
        check("Windows: backups keep the drive", t_drives)
        check("Windows: output in the local language", lambda: core.decode_output("árvíz".encode("utf-8")) == "árvíz"
              and isinstance(core.decode_output(b"\xa0\x82\r\n"), str))
        check("Windows paths for the interface", lambda: files.norm("C:/Users/x") == "C:\\Users\\x" and files.norm("/") == "/"
              and files.norm("d:\\") == "D:\\" and core.to_ui_paths({"p": "C:\\a\\b", "content": "C:\\x"}) == {"p": "C:/a/b", "content": "C:\\x"})
    else:
        check("Sensitive host folders for containers / shares", lambda: all(dock.sensitive_host_path(x) for x in
              ("/", "/etc", "/var", "/home", "/home/user", "/root/.ssh", "/var/run/docker.sock", "/run", "/dev/sda"))
              and not any(dock.sensitive_host_path(x) for x in ("/DATA", "/DATA/AppData/x", "/home/user/Videos", "/mnt/1tb/Media", "/dev/ttyUSB0")))
        check("Samba never forces root", lambda: storage._owner_name("/") is None)
    import ghupdate
    check("GitHub update: versions, package names", lambda: ghupdate._ver("v1.10.0") > ghupdate._ver("1.9.9")
          and ghupdate._ver("x") is None and ghupdate.asset_name("1.4.0") in ("KanOS-Windows-1.4.0.zip", "kanos-installer-1.4.0.sh"))
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization as _ser
        _k = Ed25519PrivateKey.generate()
        _pub = _k.public_key().public_bytes(_ser.Encoding.Raw, _ser.PublicFormat.Raw).hex()

        def t_sig():
            old = ghupdate.RELEASE_PUBLIC_KEY
            ghupdate.RELEASE_PUBLIC_KEY = _pub
            try:
                pkg = b"package bytes"
                ghupdate.verify(pkg, _k.sign(pkg))  # a valid signature passes
                for bad in ((pkg + b"!", _k.sign(pkg)), (pkg, Ed25519PrivateKey.generate().sign(pkg)), (pkg, b"x" * 64)):
                    try:
                        ghupdate.verify(*bad)
                        return False
                    except Exception:
                        pass
                return True
            finally:
                ghupdate.RELEASE_PUBLIC_KEY = old
        check("GitHub update: only packages signed with the release key", t_sig)
    except ImportError:
        mark("GitHub update: signature check (cryptography not installed)", False, "pip install cryptography")
    def t_update_task():
        import xml.etree.ElementTree as ET
        text = ghupdate._task_xml(r"C:\Data & Co\update\run-update.ps1")
        ns = "{http://schemas.microsoft.com/windows/2004/02/mit/task}"
        root = ET.fromstring(text.split("?>", 1)[1])
        assert r'"C:\Data & Co\update\run-update.ps1"' in root.find(".//%sArguments" % ns).text
        assert "StartBoundary" not in text  # no date: its format depends on the language of Windows
        if IS_WINDOWS and not WINE:  # the Task Scheduler itself reads the definition (nothing is registered)
            import pythoncom
            import win32com.client
            pythoncom.CoInitialize()
            service = win32com.client.Dispatch("Schedule.Service")
            service.Connect()
            task = service.NewTask(0)
            task.XmlText = text
            assert task.Principal.UserId in ("S-1-5-18", "SYSTEM") and task.Actions.Count == 1
        return True
    check("GitHub update: Windows update task (any language)", t_update_task)
    check("GitHub update: release key is a valid Ed25519 public key", lambda: len(bytes.fromhex(ghupdate.RELEASE_PUBLIC_KEY)) == 32)

    def t_extract():
        def zipped(names):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                for n in names:
                    zf.writestr(n, b"x")
            return buf.getvalue()
        ok_pkg = ghupdate._extract(zipped(["KanOS-Windows-9.9.9/install.ps1", "KanOS-Windows-9.9.9/app/core.py"]), "9.9.9")
        good = os.path.isfile(os.path.join(ok_pkg, "install.ps1")) and os.path.isfile(os.path.join(ok_pkg, "app", "core.py"))
        bad = 0
        for names in (["KanOS-Windows-9.9.9/../evil.ps1"], ["other/install.ps1"], ["KanOS-Windows-9.9.9/C:/x"]):
            try:
                ghupdate._extract(zipped(names), "9.9.9")
            except Exception:
                bad += 1
        return good and bad == 3
    check("GitHub update: package paths checked", t_extract)

    def t_old_names():
        import backup
        import files
        import vpn
        d = os.path.join(core.DATA_DIR, "oldnames")
        app_dir = os.path.join(d, "app")
        os.makedirs(app_dir)
        with open(os.path.join(app_dir, "lapios.json"), "w") as f:
            f.write('{"title": "Regi"}')
        assert dock.read_meta(app_dir)["title"] == "Regi"
        dock.write_meta(app_dir, {"title": "Uj"})
        assert dock.read_meta(app_dir)["title"] == "Uj" and os.listdir(app_dir) == ["kanos.json"]
        for n in ("lapios-teszt-20260101-000000.tar.gz", "kanos-teszt-20260301-000000.tar.gz", "novaos-teszt-20250101-000000.tar.gz",
                  "lapios-mas-20260101-000000.tar.gz"):
            open(os.path.join(d, n), "w").close()
        assert [a["name"][:6] for a in backup.archives({"name": "teszt", "dest": d})] == ["kanos-", "lapios", "novaos"]
        src = {"workdir": app_dir, "files": [os.path.join(app_dir, "x.yml")]}
        assert vpn.vpn_dir(src, "a").endswith(os.path.join(".kanos-vpn", "a"))
        os.makedirs(os.path.join(app_dir, ".lapios-vpn", "a"))
        assert vpn.vpn_dir(src, "a").endswith(os.path.join(".lapios-vpn", "a"))
        assert files.TRASH_NAMES == (".kanos-trash", ".lapios-trash", ".novaos-trash")
        # an archive of the former data folder is restored into the present one
        real, name = core.DATA_DIR, "KanOS" if IS_WINDOWS else "kanos"
        try:
            core.DATA_DIR = os.path.join(d, "root", name)
            pre = backup._arcname(core.DATA_DIR)[:-5]
            arch = os.path.join(d, "a.tar")
            with tarfile.open(arch, "w") as tf:
                for n in ("lapios/config.json", "lapiosx/b.txt"):
                    ti = tarfile.TarInfo(pre + n)
                    ti.size = 1
                    tf.addfile(ti, io.BytesIO(b"1"))
            out = os.path.join(d, "out")
            with tarfile.open(arch) as tf:
                backup._extract(tf, out, True)
            assert os.path.isfile(os.path.join(out, pre, name, "config.json")) and os.path.isfile(os.path.join(out, pre, "lapiosx", "b.txt"))
        finally:
            core.DATA_DIR = real
        # settings written under the former name
        cfg = os.path.join(d, "config.json")
        with open(cfg, "w") as f:
            json.dump({"backups": [{"name": "a", "include_lapios": True}, {"name": "b", "include_novaos": False}]}, f)
        path = core.CONFIG_PATH
        try:
            core.CONFIG_PATH = cfg
            got = core.Config().data["backups"]
        finally:
            core.CONFIG_PATH = path
        assert got == [{"name": "a", "include_kanos": True}, {"name": "b", "include_kanos": False}]
        return True
    check("Files and settings made under the former names (LapiOS, NovaOS)", t_old_names)
    secret = base64.b32encode(b"12345678901234567890").decode()
    check("TOTP – RFC 4226 tesztvektorok", lambda: core.totp_code(secret, 0) == "755224" and core.totp_code(secret, 1) == "287082"
          and core.totp_code(secret, 9) == "520489")
    check("TOTP – repeated code rejected", lambda: (lambda c: c is not None and core.totp_check(
        secret, core.totp_code(secret, c), c) is None)(core.totp_check(secret, core.totp_code(secret, int(time.time() // 30)))))

    ufw_num = """Status: active

     To                         Action      From
     --                         ------      ----
[ 1] 22/tcp                     ALLOW IN    Anywhere                   # SSH (KanOS)
[ 2] 80/tcp                     ALLOW IN    Anywhere
[ 3] 6000:6010/udp              DENY IN     192.168.1.0/24
[ 4] 22/tcp (v6)                ALLOW IN    Anywhere (v6)              # SSH (KanOS)
"""
    ufw_verbose = "Status: active\nLogging: on (low)\nDefault: deny (incoming), allow (outgoing), disabled (routed)\n"

    def t_ufw():
        r = firewall.parse_status(ufw_num, ufw_verbose)
        rules = r["rules"]
        return (r["active"] and len(rules) == 4 and rules[0]["to"] == "22/tcp" and rules[0]["comment"] == "SSH (KanOS)"
                and rules[2]["action"] == "DENY" and rules[2]["from"] == "192.168.1.0/24" and rules[3]["v6"]
                and r["defaults"] == {"incoming": "deny", "outgoing": "allow"})
    check("UFW output interpretation", t_ufw)

    apt = ("Listing... Done\nbash/jammy-updates 5.1-6ubuntu1.1 amd64 [upgradable from: 5.1-6ubuntu1]\n"
           "curl/jammy-security 7.81.0-1ubuntu1.16 amd64 [upgradable from: 7.81.0-1ubuntu1.15]\n")
    check("apt update list interpretation", lambda: [p["name"] for p in admin._parse_updates("apt-get", apt)] == ["bash", "curl"]
          and admin._parse_updates("apt-get", apt)[0]["old"] == "5.1-6ubuntu1")
    import sysinfo
    linux_ping = "PING 8.8.8.8 (8.8.8.8) 56(84) bytes of data.\n64 bytes from 8.8.8.8: icmp_seq=1 ttl=117 time=12.4 ms\n"
    win_ping = "Response 8.8.8.8: packet=32 time=9 ms TTL=117"
    win_lt = "Reply from 192.168.0.1: bytes=32 time<1ms TTL=64\n"
    check("Ping output interpretation (Linux/Windows)", lambda: [float(sysinfo.PING_RE.search(x).group(1)) for x in (linux_ping, win_ping, win_lt)] == [12.4, 9.0, 1.0])
    check("pacman update list interpretation", lambda: admin._parse_updates("pacman", "linux 6.1.1 -> 6.1.2\n")[0]["new"] == "6.1.2")

    lsblk_new = {"name": "sda", "kname": "sda", "path": "/dev/sda", "size": 500107862016, "type": "disk", "fstype": None,
                 "mountpoint": None, "rota": True, "rm": False, "tran": "sata", "model": "WDC  ",
                 "children": [{"name": "sda1", "path": "/dev/sda1", "size": 1000, "type": "part", "fstype": "ext4",
                               "mountpoint": None, "label": "adat", "uuid": "abc", "rota": True, "rm": False}]}
    lsblk_old = {"name": "sdb", "kname": "sdb", "size": "1000", "type": "disk", "fstype": None, "mountpoint": None,
                 "rota": "0", "rm": "1", "tran": "usb"}
    check("lsblk JSON (new format)", lambda: (lambda n: n["rotational"] and n["model"] == "WDC" and n["children"][0]["label"] == "adat")(
        storage._node(lsblk_new)))
    check("lsblk JSON (legacy format)", lambda: (lambda n: n["path"] == "/dev/sdb" and n["size"] == 1000 and not n["rotational"]
                                                 and n["removable"])(storage._node(lsblk_old)))

    def t_format_guard():
        n = storage._node(lsblk_new)
        try:
            storage.check_formattable(n, "rossz")
            return False
        except Exception:
            pass
        n["children"][0]["mountpoint"] = "/"
        try:
            storage.check_formattable(n, "sda")
            return False
        except Exception:
            pass
        n["children"][0]["mountpoint"] = ""
        storage.check_formattable(n, "sda")
        return True
    check("Formatting protection (confirmation, mounted partition)", t_format_guard)

    import csettings
    check("Image name split", lambda: csettings.split_image("lscr.io/linuxserver/transmission:4.1.3") == ("lscr.io/linuxserver/transmission", "4.1.3")
          and csettings.split_image("localhost:5000/app") == ("localhost:5000/app", "latest")
          and csettings.join_image(*csettings.split_image("nginx@sha256:" + "a" * 64)) == "nginx@sha256:" + "a" * 64)

    def t_patch():
        data = {"services": {"web": {"image": "x:1", "networks": ["n"], "privileged": True, "environment": ["OLD=1"],
                                     "x-casaos": {"keep": 1}}},
                "volumes": {"data": {}}, "x-casaos": {"title": {"en_us": "Web"}}}
        cur = {"network": "proj_default", "command": []}
        spec = {"image": "nginx", "tag": "1.27", "name": "web1", "network": "proj_default",
                "ports": [{"host": "8080", "container": "80", "proto": "both"}, {"host": "", "container": "81", "proto": "tcp"}],
                "volumes": [{"host": "/srv/a", "container": "/a", "ro": True}, {"host": "proj_data", "container": "/d", "ro": False},
                            {"host": "f" * 64, "container": "/anon", "ro": False}],
                "env": [{"key": "PASS", "value": "a$b"}], "devices": [], "command": [], "privileged": False,
                "memory_mb": 512, "cpu_shares": 2048, "restart": "always", "cap_add": ["NET_ADMIN"]}
        out = csettings.patch_service(data, "web", "proj", cur, spec)["services"]["web"]
        return (out["image"] == "nginx:1.27" and out["container_name"] == "web1" and out["ports"] == ["8080:80", "8080:80/udp", "81"]
                and out["volumes"] == ["/srv/a:/a:ro", "data:/d"] and out["environment"] == {"PASS": "a$$b"}
                and "privileged" not in out and out["mem_limit"] == "512m" and out["cpu_shares"] == 2048
                and out["networks"] == ["n"] and out["x-casaos"] == {"keep": 1} and out["cap_add"] == ["NET_ADMIN"])
    check("Compose service modification (escape, volumes, ports)", t_patch)

    def t_gpu_patch():
        svc = {"image": "x", "deploy": {"resources": {"limits": {"memory": "1G"},
                                                      "reservations": {"devices": [{"driver": "other", "capabilities": ["tpu"]}]}}}}
        csettings._patch_gpu(svc, True)
        devs = svc["deploy"]["resources"]["reservations"]["devices"]
        assert {"driver": "nvidia", "count": "all", "capabilities": csettings.GPU_CAPS} in devs and len(devs) == 2
        assert csettings.has_gpu({"DeviceRequests": [{"Driver": "nvidia", "Capabilities": [["gpu"]]}]})
        assert csettings.has_gpu({"Runtime": "nvidia"}) and not csettings.has_gpu({"DeviceRequests": None})
        csettings._patch_gpu(svc, False)
        assert svc["deploy"] == {"resources": {"limits": {"memory": "1G"},
                                               "reservations": {"devices": [{"driver": "other", "capabilities": ["tpu"]}]}}}
        plain = {"image": "x", "runtime": "nvidia"}
        csettings._patch_gpu(plain, True)
        csettings._patch_gpu(plain, False)
        return plain == {"image": "x"}  # on shutdown, no empty deploy section remains
    check("Container GPU switch (compose: on/off, other devices remain)", t_gpu_patch)

    def t_gpu_linux():
        import gpu
        base = tempfile.mkdtemp()

        def put(path, value):
            f = os.path.join(base, *path.split("/"))
            os.makedirs(os.path.dirname(f), exist_ok=True)
            with open(f, "w", encoding="utf-8") as h:
                h.write(value + "\n")
        old = gpu.SYS_DRM
        try:
            for k, v in {"vendor": "0x1002", "product_name": "Radeon RX 7800 XT", "gpu_busy_percent": "37", "mem_info_vram_used": "2147483648",
                         "mem_info_vram_total": "17163091968", "hwmon/hwmon3/temp1_input": "51000", "hwmon/hwmon3/power1_average": "79000000",
                         "hwmon/hwmon3/power1_cap": "263000000", "hwmon/hwmon3/pwm1": "51"}.items():
                put("card1/device/" + k, v)
            put("card0/device/vendor", "0x8086")
            put("card0/device/product_name", "UHD Graphics 630")
            put("card0/gt/gt0/rc6_residency_ms", "1000")
            put("card2/device/vendor", "0x1af4")  # virtual machine: not a real card
            put("card3/device/vendor", "0x10de")  # NVIDIA: nvidia-smi
            put("card4/device/vendor", "0x1002")  # switched off: must not be woken up
            put("card4/device/power/runtime_status", "suspended")
            put("card4/device/gpu_busy_percent", "99")
            put("card1-HDMI-A-1/device/vendor", "0x1002")
            gpu.SYS_DRM = base
            r = gpu.LinuxReader()
            r.read()
            time.sleep(0.4)
            put("card0/gt/gt0/rc6_residency_ms", "1100")
            g = r.read()
            assert len(g) == 3, g
            assert g[1]["name"] == "AMD Radeon RX 7800 XT" and g[1]["util"] == 37 and g[1]["temp"] == 51 and g[1]["power"] == 79, g[1]
            assert g[1]["power_limit"] == 263 and g[1]["fan"] == 20 and g[1]["mem_used"] == 2048, g[1]
            assert g[0]["name"] == "Intel UHD Graphics 630" and 40 < g[0]["util"] < 95 and g[0]["temp"] is None, g[0]
            assert g[2]["util"] == 0, g[2]
        finally:
            gpu.SYS_DRM = old
            shutil.rmtree(base, ignore_errors=True)
    check("AMD and Intel graphics cards (Linux)", t_gpu_linux)

    def t_gpu_load():
        import gpu
        v = [("pid_1_luid_0x0_0xeb9e_phys_0_eng_0_engtype_3d", 20.0), ("pid_2_luid_0x0_0xeb9e_phys_0_eng_0_engtype_3d", 15.0),
             ("pid_1_luid_0x0_0xeb9e_phys_0_eng_7_engtype_video codec engine", 10.0), ("pid_1_luid_0x0_0xffff_phys_0_eng_0_engtype_3d", 90.0)]
        assert gpu.engine_load(v, "luid_0x0_0xeb9e") == {"util": 35.0, "video": 10.0}
        assert gpu.engine_load([], "luid_0x0_0xeb9e") == {"util": 0.0, "video": None}
        assert isinstance(gpu.read(), list)  # on this machine: whatever is in it, no error
    check("Graphics card load, reading on this machine", t_gpu_load)

    def t_spec_guard():
        cur = {"network": "bridge"}
        base = {"image": "nginx", "tag": "latest", "name": "web", "restart": "always", "meta": {}}
        bad = [dict(base, image="bad image"), dict(base, ports=[{"host": "99999", "container": "80"}]),
               dict(base, volumes=[{"host": "relativ/ut", "container": "/a"}]), dict(base, env=[{"key": "1ROSSZ", "value": ""}]),
               dict(base, cap_add=["net admin"]), dict(base, name="a b")]
        for b in bad:
            try:
                csettings.clean_spec(b, cur)
                return False
            except Exception:
                pass
        return csettings.clean_spec(base, cur)["image"] == "nginx"
    check("Container settings validation (invalid values rejected)", t_spec_guard)

    import copy
    import vpn
    k1, k2 = "A" * 43 + "=", "B" * 42 + "Q="
    wg_text = ("[Interface]\n# Key for MyServer\n# NAT-PMP (Port Forwarding) = on\nPrivateKey = %s\n"
               "Address = 10.2.0.2/32, 2a07:b944::2:2/128\nDNS = 10.2.0.1\n\n[Peer]\n# HU#13\nPublicKey = %s\n"
               "AllowedIPs = 0.0.0.0/0, ::/0\nEndpoint = 146.70.120.210:51820\nPersistentKeepalive = 25\n" % (k1, k2))

    def t_wg_parse():
        wg = vpn.parse_wg(wg_text)
        assert wg == {"port_forwarding": True, "private_key": k1, "public_key": k2, "preshared_key": "",
                      "addresses": "10.2.0.2/32", "endpoint_ip": "146.70.120.210", "endpoint_port": "51820"}, wg
        assert vpn.parse_wg(wg_text.replace("# NAT-PMP (Port Forwarding) = on", "# NAT-PMP (Port Forwarding) = off"))["port_forwarding"] is False
        bad = ["", wg_text.replace(k1, "rossz"), wg_text.replace("146.70.120.210:51820", "146.70.120.210"),
               wg_text.replace("10.2.0.2/32, ", ""), wg_text + "\n[Peer]\nPublicKey = %s\n" % k2,
               wg_text.replace("PublicKey = %s" % k2, "PublicKey = %s'\nx" % k2[:-1])]
        for b in bad:
            try:
                vpn.parse_wg(b)
                return False
            except Exception:
                pass
        return True
    check("VPN: WireGuard configuration processing (IPv6 omission, invalid data rejection)", t_wg_parse)

    def t_vpn_compose():
        orig = {"services": {"transmission": {"image": "lscr.io/linuxserver/transmission:latest", "container_name": "transmission",
                                              "restart": "unless-stopped", "hostname": "tr", "networks": ["n"],
                                              "environment": ["USER=", "PASS=a$$b"], "ports": ["9091:9091", "51413:51413/udp"],
                                              "depends_on": ["db"], "volumes": ["/DATA/x:/config"]},
                             "db": {"image": "redis:7", "networks": ["n"]}},
                "networks": {"n": {}}}
        data = copy.deepcopy(orig)
        wg = vpn.parse_wg(wg_text)
        src = {"workdir": tmp, "files": [os.path.join(tmp, "docker-compose.yml")]}
        d, env = vpn.enable_compose(data, "transmission", src, wg, True, "Europe/Budapest")
        sv = data["services"]
        app, gl, ps = sv["transmission"], sv["transmission-vpn"], sv["transmission-vpn-port"]
        assert list(sv) == ["transmission", "transmission-vpn", "transmission-vpn-port", "db"], list(sv)
        assert app["network_mode"] == "service:transmission-vpn" and "ports" not in app and "networks" not in app and "hostname" not in app
        assert app["depends_on"] == {"db": {"condition": "service_started"}, "transmission-vpn": {"condition": "service_healthy", "restart": True}}
        assert gl["ports"] == ["9091:9091", "51413:51413/udp"] and gl["networks"] == ["n"] and gl["container_name"] == "transmission-vpn"
        assert gl["environment"]["VPN_PORT_FORWARDING_PROVIDER"] == "protonvpn" and k1 not in vpn._dump(data)
        assert ps["environment"] == {"USER": "", "PASS": "a$$b"} and ps["network_mode"] == "service:transmission-vpn"
        assert "WIREGUARD_PRIVATE_KEY=%s\n" % k1 in env and "WIREGUARD_ADDRESSES=10.2.0.2/32\n" in env
        try:
            vpn.enable_compose(data, "transmission", src, wg, True, "UTC")
            return False
        except Exception:
            pass
        if dock.compose_cmd():  # the modified file is valid according to docker compose
            os.makedirs(d, exist_ok=True)
            os.makedirs(vpn.key_dir(src, "transmission"), exist_ok=True)
            with open(os.path.join(vpn.key_dir(src, "transmission"), "vpn.env"), "w") as f:
                f.write(env)
            cf = os.path.join(tmp, "vpn-compose.yml")
            with open(cf, "w") as f:
                f.write(vpn._dump(data))
            code, out, err = core.run(dock.compose_cmd() + ["-f", cf, "config", "-q"], timeout=60, cwd=tmp)
            assert code == 0, err or out
        vpn.disable_compose(data, "transmission")
        assert data["services"]["transmission"] == orig["services"]["transmission"] and set(data["services"]) == {"transmission", "db"}
        assert vpn.X_KEY not in data
        host = {"services": {"a": {"image": "x", "network_mode": "host"}}}
        try:
            vpn.enable_compose(host, "a", src, wg, False, "UTC")
            return False
        except Exception:
            return True
    check("VPN: enable and disable (restore to default, key not in compose file)", t_vpn_compose)

    import pool
    import storage

    def t_pool_validate():
        bad = [("Rossz Nev", "/mnt/x", ["/a", "/b"], "mfs", 10), ("ok", "/etc/pool", ["/a", "/b"], "mfs", 10),
               ("ok", "/mnt/x", ["/a"], "mfs", 10), ("ok", "/mnt/x", ["/a", "/b"], "rossz", 10),
               ("ok", "/mnt/x", ["/a", "/b"], "mfs", 0), ("ok", "/mnt/sz koz", ["/a", "/b"], "mfs", 10)]
        for args in bad:
            try:
                pool.validate(*args, pools={}, mounts={})
                return False
            except Exception:
                pass
        # The folder on the system disk and two folders on the same disk: rejected
        d1, d2 = os.path.join(tmp, "ag1"), os.path.join(tmp, "ag2")
        os.makedirs(d1), os.makedirs(d2)
        root_mp = pool.mount_of(d1)
        for mounts in ({}, {root_mp: "ext4"}):
            try:
                pool.validate("ok", "/mnt/kanos-selftest-nincs", [d1, d2], "mfs", 10, {}, mounts=mounts)
                return False
            except Exception:
                pass
        if os.path.ismount("/mnt/1tb") and os.path.ismount("/mnt/3tb"):  # on the real server: two disks
            mp, br = pool.validate("ok", "/mnt/kanos-selftest-nincs/", ["/mnt/1tb", "/mnt/3tb/"], "epmfs", 20, {})
            assert mp == "/mnt/kanos-selftest-nincs" and br == ["/mnt/1tb", "/mnt/3tb"]
            try:  # overlap with an existing pool
                pool.validate("ok2", "/mnt/kanos-x", ["/mnt/1tb", "/mnt/3tb"], "mfs", 10,
                              {"a": {"mountpoint": "/mnt/1tb/pool", "branches": []}})
                return False
            except Exception:
                pass
        return True
    check("Mount-pool: input validation (disk, disk twice, invalid name/path)", t_pool_validate)

    def t_pool_unit():
        p = {"mountpoint": "/mnt/pool", "branches": ["/mnt/1tb", "/mnt/3tb/media"], "policy": "epmfs", "minfree": 20}
        u = pool.unit_text("pool", p, ["/mnt/1tb", "/mnt/3tb"])
        assert "/mnt/1tb:/mnt/3tb/media /mnt/pool" in u and "category.create=epmfs" in u and "minfreespace=20G" in u
        assert "RequiresMountsFor=/mnt/1tb /mnt/3tb" in u and "Before=docker.service" in u and "Type=forking" in u
        assert "$$m" in u and '"$m"' not in u  # do not replace systemd with shell variables
        return True
    check("Volume pool creation: service description (waiting for disks, before Docker)", t_pool_unit)

    def t_persist():
        if not (os.path.ismount("/mnt/1tb") and os.path.exists("/etc/fstab")):
            return True
        fake = os.path.join(tmp, "fstab")
        shutil.copy("/etc/fstab", fake)
        old = storage.FSTAB
        storage.FSTAB = fake
        try:
            was = "/mnt/1tb" in storage.fstab_mountpoints()
            added = storage.persist_mount("/mnt/1tb")
            assert added is (not was)
            assert "/mnt/1tb" in storage.fstab_mountpoints() and storage.persist_mount("/mnt/1tb") is False
            line = [l for l in open(fake) if " /mnt/1tb " in l][0]
            assert line.startswith("UUID=") and "nofail" in line, line
            before = open(fake).read()
            assert storage.persist_mount("/") is False  # already in fstab: cannot access it
            try:
                storage.persist_mount("/nincs/ilyen/csatolas")
                return False
            except Exception:
                pass
            return open(fake).read() == before
        finally:
            storage.FSTAB = old
    check("Disk mounting to fstab (on temporary copy, nofail, findmnt check)", t_persist)

    import datetime

    def t_sched():
        now = datetime.datetime(2026, 3, 15, 10, 0)  # Sunday
        daily = backup.last_occurrence("03:00", None, now)
        weekly = backup.last_occurrence("04:00", 2, now)  # szerda
        d1 = datetime.datetime.fromtimestamp(daily)
        w1 = datetime.datetime.fromtimestamp(weekly)
        return (d1 == datetime.datetime(2026, 3, 15, 3, 0) and w1 == datetime.datetime(2026, 3, 11, 4, 0)
                and backup.due(daily, 0, daily - 10) and not backup.due(daily, daily + 1, 0))
    check("Backup schedule time calculation", t_sched)

    def t_catalog():
        cat = dock.catalog()
        ids = [a["id"] for a in cat["apps"]]
        assert len(ids) == len(set(ids)), "duplicated identifier"
        cats = {c["id"] for c in cat["categories"]}
        for a in cat["apps"]:
            assert a["category"] in cats, a["id"]
            vals = sample_values(a)
            text, _ = dock.render(a, a["id"], vals)
            assert "{{" not in text, a["id"]
            assert text.startswith("services:"), a["id"]
            for p in a.get("open_ports", []):
                assert firewall.APP_PORT_RE.match(p), (a["id"], p)
            if "network_mode: host" in text and a.get("web"):
                # host network unreachable - Docker does not open port on UFW – we need to open the web port
                assert a.get("open_ports"), "%s: host network but no open_ports" % a["id"]
        return len(cat["apps"])
    check("App Store templates (%s)" % "all", t_catalog)

    def t_trusted():
        with open(os.path.join(APP, "catalog.json"), encoding="utf-8") as f:
            raw = json.load(f)["apps"]
        apps = dock.catalog()["apps"]
        dropped = sorted({a["id"] for a in raw if not (IS_WINDOWS and a.get("windows") is False)} - {a["id"] for a in apps})
        assert not dropped, "unreliable source image: %s" % dropped
        assert all(a.get("publisher") in dock.PUBLISHER_LABELS for a in apps)
        # unknown publisher or disguised route cannot be passed
        assert dock.image_publisher("randomuser/miner:latest") is None
        assert dock.image_publisher("ghcr.io/evil/linuxserver/x") is None
        assert dock.image_publisher("lscr.io/linuxserver/plex:latest") == "linuxserver"
        assert dock.image_publisher("redis:7-alpine") == "docker"
        # local build: only with your own recipe and reliable base image
        grass = [a for a in apps if a["id"] == "grass"]
        assert grass and grass[0]["publisher"] == "built", "grass"
        assert all(dock.image_publisher(b) for b in dock.build_base_images(grass[0]))
        fake = {"compose": ["    image: kanos-local/valami:latest"], "build": "nincs-ilyen", "build_source": "x"}
        assert dock.app_publisher(fake) is None
        assert dock.app_publisher(dict(grass[0], build_source="")) is None
        return True
    check("App Store: only images from trusted sources", t_trusted)

    def t_follow():
        follow = [a["follow"] for a in dock.catalog()["apps"] if a.get("follow")]
        assert follow and all(f["repo"].startswith("https://github.com/") and dock.image_publisher(f["image"]) for f in follow)
        f = {"image": "ghcr.io/x/a:edge", "was": "ghcr.io/x/a:latest"}
        old = "services:\n  a:\n    image: ghcr.io/x/a:latest\n    ports: ['1:1']\n"
        assert dock._follow_compose(old, f) == old.replace(":latest", ":edge")
        assert dock._follow_compose(old.replace(":latest", ":edge"), f) == old.replace(":latest", ":edge")
        assert dock._follow_compose(old.replace(":latest", ":1.0.0"), f) is None  # pinned by the user
        return True
    check("App Store: applications that follow their repository", t_follow)

    def t_ping_ranges():
        pm = sysinfo.PingMonitor()
        now = time.time()
        with pm.lock:
            pm.long.clear()
            pm.points.clear()
            pm._acc, pm._acc_min = [], None
            for i in range(240):  # 4 hours of measurement, 5 seconds per interval (previous ones aggregated per minute)
                t0 = now - (240 - i) * 60
                for k in range(12):
                    p = {"t": t0 + k * 5, "ms": None if (i == 10 and k < 6) else 20.0 + (i % 2)}
                    pm._aggregate(p)
                    if t0 + k * 5 > now - 600:
                        pm.points.append(p)
        s3 = pm.summary(series=True, rng="3h")
        s6 = pm.summary(series=True, rng="6h")
        s10 = pm.summary(series=True, rng="10m")
        bad = pm.summary(rng="xx")
        return (s3["count"] < s6["count"] and s6["count"] == 240 * 12 and s6["loss"] == round(6 * 100.0 / (240 * 12), 1)
                and s3["loss"] == 0 and s6["min"] == 20.0 and s6["max"] == 21.0 and 20.0 <= s6["avg"] <= 21.0
                and len(s6["points"]) <= 480 and s10["range"] == "10m" and bad["range"] == "10m"
                and s10["count"] <= 121 and s6["span"] == 21600)
    check("Ping history periodically (10 minutes – 1 week)", t_ping_ranges)

    import cloud

    def t_cloud_token():
        tok = '{"access_token":"a","token_type":"Bearer","refresh_token":"r","expiry":"2030-01-01T00:00:00Z"}'
        old = ["Paste the following into your remote machine --->", tok, "<---End paste"]
        blob = base64.b64encode(json.dumps({"token": tok, "hostname": "eapi.pcloud.com"}).encode()).decode().rstrip("=")
        new = ["Paste the following into your remote machine --->", blob, "<---End paste"]
        a, b = cloud._parse_token_output(old), cloud._parse_token_output(new)
        return (a == {"token": tok} and b == {"token": tok, "hostname": "eapi.pcloud.com"}
                and cloud._parse_token_output(["Waiting for code..."]) is None)
    check("Cloud Storage: rclone token output interpretation", t_cloud_token)

    def t_cloud_validate():
        bad = [("sftp", {"host": "rossz host;id", "port": "22", "user": "a", "pass": "b"}),
               ("sftp", {"host": "nas", "port": "99999", "user": "a", "pass": "b"}),
               ("webdav", {"url": "ftp://x", "vendor": "other"}),
               ("webdav", {"url": "https://x", "vendor": "hamis"}),
               ("s3", {"provider": "Other", "access_key_id": "k", "secret_access_key": "s"}),
               ("ftp", {"host": "nas", "port": "21", "user": "a\nb", "pass": "c"})]
        for ptype, fields in bad:
            try:
                cloud._section_from_fields(ptype, fields)
                return False
            except Exception:
                pass
        ok = cloud._section_from_fields("s3", {"provider": "AWS", "access_key_id": "k", "secret_access_key": "s"})
        return ok == {"type": "s3", "provider": "AWS", "access_key_id": "k", "secret_access_key": "s"}
    check("Cloud storage: fields verification", t_cloud_validate)
    check("Cloud storage: understandable error message", lambda: cloud._friendly(
        "2026/10/25 16:34:51 ERROR : : error listing: couldn't list files: 401 Unauthorized\n"
        "2026/10/25 16:34:51 Failed to lsd with 2 errors: last error was: couldn't list files: 401 Unauthorized: 401 Unauthorized")
        .startswith("invalid username"))

    def t_rehash():
        core.create_user("rehash", "RegiJelszo1")
        u = core.users()["rehash"]
        u["hash"], u["rounds"] = core._hash("RegiJelszo1", u["salt"], core.LEGACY_ROUNDS), None  # Storage before version 2.6
        ok = core.verify_credentials("rehash", "RegiJelszo1") is not None and u["rounds"] == core.PBKDF2_ROUNDS
        ok = ok and core.verify_credentials("rehash", "RegiJelszo1") is not None and core.verify_credentials("rehash", "rossz") is None
        core.users().pop("rehash")
        return ok
    check("Password storage: old passwords are being converted to a stronger (600 000 PBKDF2)", t_rehash)

    def t_tokens():
        core.create_user("tokenteszt", "TokenJelszo1")
        sid = core.new_session("tokenteszt", 1)
        tok = core.make_token("tokenteszt", 1, sid)
        ok = core.check_token(tok)["username"] == "tokenteszt" and core.check_token(tok)["elevated"] is False
        legacy = tok.split(".")[0]
        ok = ok and core.check_token(legacy + ".00") is None  # unsigned / forged
        core.end_session(sid)
        ok = ok and core.check_token(tok) is None
        core.users().pop("tokenteszt")
        return ok
    check("Session tokens (signature, revocation)", t_tokens)

    import main as mainmod
    check("Operations requiring confirmation list", lambda: all(mainmod.needs_elevation(m, p) for m, p in (
        ("WS", "/api/terminal/ws"), ("POST", "/api/users"), ("DELETE", "/api/users/x"), ("PUT", "/api/system/cron"),
        ("POST", "/api/storage/format"), ("POST", "/api/system/kanos-update/run"), ("POST", "/api/stacks"),
        ("POST", "/api/docker/containers/abc/settings"))) and not any(mainmod.needs_elevation(m, p) for m, p in (
        ("GET", "/api/users"), ("POST", "/api/files/mkdir"), ("GET", "/api/terminal"), ("POST", "/api/stacks/x/action"))))
    import files as fileslib
    if IS_LINUX:
        check("Detecting system folders", lambda: all(fileslib.is_system_path(p) for p in (
            "/etc", "/etc/sudoers", "/root/x", "/home/user/.ssh/authorized_keys", "/var/lib/kanos", "/usr/bin"))
            and not any(fileslib.is_system_path(p) for p in ("/DATA/Media", "/home/user/Dokumentumok", "/mnt/usb", "/tmp/x")))

        def t_owner():
            import pwd
            nobody = pwd.getpwnam("nobody")
            mk = lambda mode, uid, gid=0: os.stat_result((mode, 0, 0, 1, uid, gid, 20000, 0, 0, 0))  # noqa: E731
            return (admin._trusted_owner(mk(0o100644, 0)) == "root"
                    and admin._trusted_owner(mk(0o100666, 0)) is None                       # anyone can write
                    and admin._trusted_owner(mk(0o100644, nobody.pw_uid)) is None           # unreliable owner
                    and admin._trusted_owner(mk(0o100664, 0, nobody.pw_gid)) is None)       # unreliable group can write
        check("Refreshing installer: only writable files owned by trusted owners, not writable by strangers", t_owner)

        def t_sanitize():
            d = os.path.join(tmp, "sanitize")
            os.makedirs(os.path.join(d, "al"))
            open(os.path.join(d, "al", "jo.txt"), "w").close()
            os.symlink("/etc/passwd", os.path.join(d, "kifele"))
            os.symlink("al/jo.txt", os.path.join(d, "befele"))
            os.symlink("/etc", os.path.join(d, "al", "rendszer"))
            os.mkfifo(os.path.join(d, "cso"))
            with open(os.path.join(d, "suid"), "w"):
                pass
            os.chmod(os.path.join(d, "suid"), 0o4755)

            class J:
                def log(self, *_a):
                    pass
            fileslib._sanitize_tree(d, J())
            return (not os.path.lexists(os.path.join(d, "kifele")) and os.path.islink(os.path.join(d, "befele"))
                    and not os.path.lexists(os.path.join(d, "al", "rendszer")) and not os.path.exists(os.path.join(d, "cso"))
                    and not os.stat(os.path.join(d, "suid")).st_mode & 0o4000)
        check("After unpacking: external links, special files, removal of setuid bits", t_sanitize)

    compose = dock.compose_cmd() if dock.client(required=False) else None
    if compose:
        def t_compose():
            bad = []
            d = os.path.join(tmp, "composecheck")
            os.makedirs(d, exist_ok=True)
            for a in dock.catalog()["apps"]:
                vals = sample_values(a)
                text, _ = dock.render(a, a["id"], vals)
                p = os.path.join(d, "c.yml")
                with open(p, "w") as f:
                    f.write(text)
                shutil.rmtree(os.path.join(d, "build"), ignore_errors=True)
                if dock.build_dir(a):
                    shutil.copytree(dock.build_dir(a), os.path.join(d, "build"))
                code, out, err = core.run(compose + ["-f", p, "config", "-q"], timeout=60, cwd=d)
                if code != 0:
                    bad.append("%s: %s" % (a["id"], (err or out).strip()[:120]))
            if bad:
                raise AssertionError("; ".join(bad))
        check("Templates validation with docker compose", t_compose)
    else:
        print("  Docker Compose is not accessible, template compose validation is skipped")


# ==================================================================== API tests on a temporary instance

class Client:
    def __init__(self, base):
        self.base = base
        self.jar = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.pw = None  # if confirmed: in critical operation (428) confirms and retries as the interface

    def req(self, method, path, body=None, headers=None, raw=False, nova=True):
        r = self._req(method, path, body, headers, raw, nova)
        if r[0] == 428 and self.pw and path != "/api/auth/elevate":
            if self._req("POST", "/api/auth/elevate", {"password": self.pw}, None, False, True)[0] == 200:
                r = self._req(method, path, body, headers, raw, nova)
        return r

    def _req(self, method, path, body=None, headers=None, raw=False, nova=True):
        h = dict(headers or {})
        if nova:
            h["X-Lapi"] = "1"
        data = None
        if body is not None:
            if isinstance(body, (bytes, bytearray)):
                data = bytes(body)
            else:
                data = json.dumps(body).encode()
                h["Content-Type"] = "application/json"
        r = urllib.request.Request(self.base + path, data=data, method=method, headers=h)
        try:
            with self.op.open(r, timeout=60) as resp:
                content = resp.read()
                return resp.status, (content if raw else json.loads(content or b"{}")), resp.headers
        except urllib.error.HTTPError as e:
            content = e.read()
            try:
                return e.code, json.loads(content), e.headers
            except Exception:
                return e.code, content, e.headers

    def cookie(self):
        for c in self.jar:
            if c.name == "lapi_session":
                return "%s=%s" % (c.name, c.value)
        return ""


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def api_tests(tmp):
    section("Temporary KanOS instance started")
    port = free_port()
    global DATA
    data = DATA = os.path.join(tmp, "data")
    fs = os.path.join(tmp, "fs")
    os.makedirs(data)
    os.makedirs(fs)
    env = dict(os.environ, KANOS_DATA=data, KANOS_PORT=str(port), KANOS_HOST="127.0.0.1", KANOS_SELFTEST="1",
               KANOS_CLOUD_ROOT=os.path.join(tmp, "cloud"), PYTHONUNBUFFERED="1")
    log_path = os.path.join(tmp, "server.log")
    log = open(log_path, "w")
    proc = subprocess.Popen([sys.executable, os.path.join(APP, "main.py")], env=env, stdout=log, stderr=subprocess.STDOUT)
    base = "http://127.0.0.1:%d" % port
    a = Client(base)
    try:
        for _ in range(80):
            if proc.poll() is not None:
                break
            try:
                s, d, _ = a.req("GET", "/api/auth/status")
                if s == 200:
                    break
            except Exception:
                time.sleep(0.25)
        up = proc.poll() is None
        mark("The server started", up, "see: %s" % log_path)
        if not up:
            log.close()
            with open(log_path) as f:
                print(f.read()[-3000:])
            return
        run_api(a, base, fs)
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()
        if any(not ok for _n, ok, _d in results):
            with open(log_path) as f:
                tail = f.read()[-2500:]
            if tail.strip():
                print("--- server log (end) ---" + tail)


def wait_job(c, jid):
    d = {}
    for _ in range(300):
        s, d, _ = c.req("GET", "/api/jobs/" + jid)
        if d.get("status") != "running":
            return d
        time.sleep(0.2)
    return d


def run_api(a, base, fs):
    q = urllib.parse.urlencode
    sys.path.insert(0, APP)
    import core as corelib

    section("Authentication and security")
    s, d, _ = a.req("GET", "/api/auth/status")
    check("Initial state: no account", lambda: s == 200 and d["setup"] is False)
    check("Protected endpoint access without authentication → 401", lambda: a.req("GET", "/api/system/live")[0] == 401)
    check("CSRF header missing → 403", lambda: a.req("POST", "/api/auth/setup", {"username": "admin", "password": "x" * 9}, nova=False)[0] == 403)
    check("Password too short rejected", lambda: a.req("POST", "/api/auth/setup", {"username": "admin", "password": "rovid"})[0] == 400)
    check("Create administrator", lambda: a.req("POST", "/api/auth/setup", {"username": "admin", "password": "Jelszo1234"})[0] == 200)
    check("Second configuration prohibited", lambda: a.req("POST", "/api/auth/setup", {"username": "b", "password": "Jelszo1234"})[0] == 409)
    check("Logged in state", lambda: a.req("GET", "/api/auth/me")[1].get("role") == "admin")
    a.pw = "Jelszo1234"
    anon = Client(base)
    check("Invalid password → 401", lambda: anon.req("POST", "/api/auth/login", {"username": "admin", "password": "rossz"})[0] == 401)
    security_tests(a, base)

    section("System Information")
    time.sleep(2.5)
    check("System Info", lambda: bool(a.req("GET", "/api/system/info")[1].get("hostname")))
    check("Live data", lambda: "cpu" in a.req("GET", "/api/system/live")[1]["point"])
    if IS_WINDOWS:
        for ep in ("/api/storage/pools", "/api/storage/disks", "/api/cloud", "/api/firewall", "/api/services", "/api/system/cron",
                   "/api/system/updates", "/api/system/kanos-update", "/api/system/time", "/api/logs"):
            check("Windows: Linux-only feature answers 501 (%s)" % ep, lambda ep=ep: a.req("GET", ep)[0] == 501)
    else:
        check("Volume-pool list", lambda: (lambda d: isinstance(d["pools"], list) and isinstance(d["candidates"], list)
              and "mfs" in d["policies"] and all(c["mountpoint"] != "/" for c in d["candidates"]))(a.req("GET", "/api/storage/pools")[1]))
    if FULL_OS:
        check("Top processes and network usage applications", lambda: (lambda t: isinstance(t["cpu"], list) and isinstance(t["net"], list)
          and all({"name", "rx", "tx"} <= set(x) for x in t["net"]) and len(t["net"]) <= 3)(a.req("GET", "/api/system/live?top=1")[1]["top"]))
    if FULL_OS:
        check("Ping monitoring (8.8.8.8)", lambda: (lambda pg: pg["target"] == "8.8.8.8" and pg["count"] >= 1 and isinstance(pg["points"], list))(a.req("GET", "/api/system/live?ping=1")[1]["ping"]))
    check("Ping History (24 hours)", lambda: (lambda pg: pg["range"] == "24h" and pg["span"] == 86400 and isinstance(pg["points"], list))(a.req("GET", "/api/system/ping?range=24h")[1]))
    check("Invalid ping destination rejected", lambda: a.req("PUT", "/api/settings", {"ping_target": "8.8.8.8; id"})[0] == 400)
    if FULL_OS:
        check("Top 5 CPU/Memory Consumers", lambda: (lambda t: len(t["mem"]) == 5 and all(0 <= x["pct"] <= 100 for x in t["cpu"] + t["mem"]))(a.req("GET", "/api/system/live?top=1")[1]["top"]))
    for rng in ("15m", "1h", "24h", "7d"):
        check("History (%s)" % rng, lambda rng=rng: a.req("GET", "/api/system/history?range=" + rng)[0] == 200)
    check("Folyamatlista", lambda: len(a.req("GET", "/api/system/processes")[1]["processes"]) > 3)
    check("Szenzorok", lambda: a.req("GET", "/api/system/sensors")[0] == 200)
    if FULL_OS:
        check("Network mounts", lambda: len(a.req("GET", "/api/net/interfaces")[1]["interfaces"]) > 0)
        check("Monitoring ports", lambda: a.req("GET", "/api/net/ports")[0] == 200)
        check("Ping 127.0.0.1", lambda: a.req("POST", "/api/net/ping", {"host": "127.0.0.1"})[1].get("ok"))
    else:
        check("Network interfaces answer (Wine: may be empty)", lambda: a.req("GET", "/api/net/interfaces")[0] == 200)
    check("Command injection rejected", lambda: a.req("POST", "/api/net/ping", {"host": "-c1;id"})[0] == 400)
    devices_tests(a)
    check("Speed test download", lambda: len(a.req("GET", "/api/net/speedtest/download?mb=2", raw=True)[1]) == 2 * 1048576)
    check("Upload speed test", lambda: a.req("POST", "/api/net/speedtest/upload", b"x" * 300000)[1]["bytes"] == 300000)
    check("Status check", lambda: len(a.req("GET", "/api/system/diagnostics")[1]["checks"]) > 5)
    if not IS_WINDOWS:
        check("KanOS update: status", lambda: (lambda r: r["current"] and isinstance(r["candidates"], list))(a.req("GET", "/api/system/kanos-update")[1]))
    if not IS_WINDOWS:
        check("KanOS update: invalid installer rejected", lambda: a.req("PUT", "/api/system/kanos-update/upload", b"#!/bin/sh\nrm -rf /\n" * 1000)[0] == 400
          and a.req("POST", "/api/system/kanos-update/run", {"path": "/etc/passwd"})[0] in (400, 404))

    def t_port():
        r = a.req("GET", "/api/system/kanos-update")[1]
        if not isinstance(r.get("port"), int):
            return False
        if not r["candidates"]:
            return True
        path = r["candidates"][0]["path"]
        busy = socket.socket()
        busy.bind(("127.0.0.1", 0))
        busy.listen(1)
        try:  # failed to start on invalid or busy port
            return (a.req("POST", "/api/system/kanos-update/run", {"path": path, "port": 0})[0] == 400
                    and a.req("POST", "/api/system/kanos-update/run", {"path": path, "port": "abc"})[0] == 400
                    and a.req("POST", "/api/system/kanos-update/run", {"path": path, "port": busy.getsockname()[1]})[0] == 409)
        finally:
            busy.close()
    if not IS_WINDOWS:
        check("KanOS Port Configuration: Invalid and busy port rejected", t_port)
    check("Docker status", lambda: "installed" in a.req("GET", "/api/docker/status")[1])
    check("App Store", lambda: len(a.req("GET", "/api/appstore")[1]["apps"]) >= 50)
    check("Application tiles", lambda: a.req("GET", "/api/apps/tiles")[0] == 200)
    if not IS_WINDOWS:
        check("Cloud storage providers", lambda: (lambda r: len(r["providers"]) >= 10 and isinstance(r["remotes"], list))(a.req("GET", "/api/cloud")[1]))
    if not IS_WINDOWS:
        check("Cloud storage: invalid name and unknown provider rejected", lambda: a.req("POST", "/api/cloud", {"type": "webdav", "name": "../x", "fields": {}})[0] in (400, 412)
          and a.req("POST", "/api/cloud", {"type": "ismeretlen", "name": "x"})[0] in (400, 412)
          and a.req("POST", "/api/cloud/oauth/start", {"type": "webdav"})[0] in (400, 412))
    old_data = os.path.join(fs, "regi-jellyfin")
    os.makedirs(os.path.join(old_data, "config"))
    open(os.path.join(old_data, "config", "system.xml"), "w").close()
    if IS_LINUX:  # the application store accepts Linux (absolute /) paths
        check("Pre-installation check: Detect existing data", lambda: (lambda r: len(r["existing"]) == 1
          and r["existing"][0]["path"].endswith("regi-jellyfin") and isinstance(r["busy_ports"], list))(
        a.req("POST", "/api/appstore/check", {"app_id": "jellyfin", "name": "jellyfin", "fields": {"DATA": old_data, "MEDIA": fs + "/nincs", "PORT": str(free_port())}})[1]))
    check("Gzip compression", lambda: a.req("GET", "/js/core.js", raw=True, nova=False,
                                          headers={"Accept-Encoding": "gzip"})[2].get("Content-Encoding") == "gzip")

    section("File Manager")
    sub = os.path.join(fs, "Mappa ő")
    content = os.urandom(150000)
    check("Create folder", lambda: a.req("POST", "/api/files/mkdir", {"path": fs, "name": "Mappa ő"})[0] == 200)
    check("Upload (named entity)", lambda: a.req("PUT", "/api/files/upload?" + q({"dir": sub, "name": "kép árvíztűrő.bin"}), content)[0] == 200)
    if IS_WINDOWS:
        check("Windows: upload cannot switch drive or use ADS", lambda: all(a.req("PUT", "/api/files/upload?" + q({"dir": sub, "name": n}), b"x")[0] == 400
              for n in ("C:/Windows/x.txt", "al/C:/x.txt", "x.txt:rejtett", "CON")))
        check("Windows: data folder setting (D:\\Data → D:/Data, relative rejected)", lambda:
              a.req("PUT", "/api/settings", {"data_root": "D:\\Data"})[1]["settings"]["data_root"] == "D:/Data"
              and a.req("PUT", "/api/settings", {"data_root": "Data"})[0] == 400
              and a.req("PUT", "/api/settings", {"data_root": "C:/KanOS-Data"})[0] == 200)
    check("Upload conflict → 409", lambda: a.req("PUT", "/api/files/upload?" + q({"dir": sub, "name": "kép árvíztűrő.bin"}), content)[0] == 409)
    check("Exiting the folder (..) is prohibited", lambda: a.req("PUT", "/api/files/upload?" + q({"dir": sub, "name": "../x.txt"}), b"x")[0] == 400)
    check("Embedded Upload", lambda: a.req("PUT", "/api/files/upload?" + q({"dir": sub, "name": "al/mappa/a.txt"}), b"hello")[0] == 200
          and os.path.isfile(os.path.join(sub, "al", "mappa", "a.txt")))
    fp = os.path.join(sub, "kép árvíztűrő.bin")
    check("Listing", lambda: "kép árvíztűrő.bin" in [i["name"] for i in a.req("GET", "/api/files/list?" + q({"path": sub}))[1]["items"]])
    check("Download", lambda: a.req("GET", "/api/files/raw?" + q({"path": fp}), raw=True)[1] == content)
    check("Partial download (Range)", lambda: (lambda r: r[0] == 206 and r[1] == content[100:200])(
        a.req("GET", "/api/files/raw?" + q({"path": fp}), raw=True, headers={"Range": "bytes=100-199"})))
    check("Map download in ZIP format", lambda: zipfile.ZipFile(io.BytesIO(
        a.req("GET", "/api/files/zip?" + q([("path", sub)]), raw=True)[1])).read("Mappa ő/kép árvíztűrő.bin") == content)
    tp = os.path.join(sub, "jegyzet.txt")
    check("Text file writing/reading", lambda: a.req("POST", "/api/files/text", {"path": tp, "content": "Hello world!"})[0] == 200
          and a.req("GET", "/api/files/text?" + q({"path": tp}))[1]["content"] == "Hello world!")
    check("Rename", lambda: a.req("POST", "/api/files/rename", {"path": tp, "name": "uj.txt"})[0] == 200)
    s, d, _ = a.req("POST", "/api/files/compress", {"paths": [sub], "name": "csomag.zip"})
    check("Compression", lambda: wait_job(a, d["job"])["status"] == "done" and os.path.isfile(os.path.join(fs, "csomag.zip")))
    s, d, _ = a.req("POST", "/api/files/extract", {"path": os.path.join(fs, "csomag.zip")})
    check("Extract", lambda: wait_job(a, d["job"])["status"] == "done"
          and os.path.isfile(os.path.join(fs, "csomag", "Mappa ő", "kép árvíztűrő.bin")))
    seven = shutil.which("7z") or shutil.which("7zz")
    if IS_LINUX and seven:
        src7 = os.path.join(fs, "7zforras")
        os.makedirs(src7)
        with open(os.path.join(src7, "rendes.txt"), "w") as f:
            f.write("ok")
        os.symlink("/etc/passwd", os.path.join(src7, "kifele"))
        os.symlink("rendes.txt", os.path.join(src7, "belso"))
        subprocess.run([seven, "a", "-snl", os.path.join(fs, "proba.7z"), "rendes.txt", "kifele", "belso"], cwd=src7,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        s, d, _ = a.req("POST", "/api/files/extract", {"path": os.path.join(fs, "proba.7z")})
        out7 = os.path.join(fs, "proba")
        # 7-Zip 23 leaves out the outward link itself and reports an error for it; older versions leave it to KanOS
        check("7z extraction: requires permissions and a non-zero link", lambda: (lambda j: j["status"] == "done"
              or any("Dangerous link" in x for x in j["lines"]))(wait_job(a, d["job"]))
              and os.path.isfile(os.path.join(out7, "rendes.txt")) and os.path.islink(os.path.join(out7, "belso"))
              and not os.path.lexists(os.path.join(out7, "kifele"))
              and not any(n.startswith(".kanos-extract-") for n in os.listdir(out7)))
    os.makedirs(os.path.join(fs, "cel"))
    s, d, _ = a.req("POST", "/api/files/transfer", {"mode": "copy", "paths": [sub], "dest": os.path.join(fs, "cel")})
    check("Copy", lambda: wait_job(a, d["job"])["status"] == "done" and os.path.isfile(os.path.join(fs, "cel", "Mappa ő", "al", "mappa", "a.txt")))
    check("Folder relocation to self-imposed quarantine is prohibited", lambda: a.req("POST", "/api/files/transfer", {"mode": "move", "paths": [sub], "dest": sub})[0] == 400)
    check("Search", lambda: len(a.req("GET", "/api/files/search?" + q({"path": fs, "q": "árvíz"}))[1]["items"]) >= 2)
    check("Reservation analysis", lambda: a.req("GET", "/api/files/usage?" + q({"path": fs}))[1]["total"] > 300000)

    section("Trash")
    target = os.path.join(fs, "cel")
    check("Delete to trash", lambda: a.req("POST", "/api/files/delete", {"paths": [target]})[0] == 200 and not os.path.exists(target))
    items = []
    check("Trash listing", lambda: (items.extend(a.req("GET", "/api/trash")[1]["items"]) or True) and any(same_path(i["orig"], target) for i in items))
    check("Restore", lambda: a.req("POST", "/api/trash/restore", {"ids": [i["id"] for i in items if same_path(i["orig"], target)]})[0] == 200
          and os.path.isdir(target))
    # small link with: permanent deletion background job, running; the link's target cannot be deleted
    keep = os.path.join(fs, "megtartando")
    os.makedirs(keep)
    open(os.path.join(keep, "fontos.txt"), "w").close()
    for d in ("a", "a/b", "a/b/c"):
        os.makedirs(os.path.join(target, d), exist_ok=True)
        for k in range(3):
            open(os.path.join(target, d, "f%d.txt" % k), "w").close()
    if IS_WINDOWS and not WINE:  # a junction: symbolic links need administrator rights, and junctions are the usual kind
        import _winapi
        _winapi.CreateJunction(keep, os.path.join(target, "a", "link"))
    else:
        os.symlink(keep, os.path.join(target, "a", "link"))
    if IS_WINDOWS:
        os.chmod(os.path.join(target, "a", "f0.txt"), 0o400)  # read-only attribute

    def t_perm():
        s, d, _ = a.req("POST", "/api/files/delete", {"paths": [target], "permanent": True})
        j = wait_job(a, d["job"])
        return (s == 200 and j["status"] == "done" and j["progress"] == 1.0 and not os.path.exists(target)
                and os.path.exists(os.path.join(keep, "fontos.txt")) and not a.req("GET", "/api/trash")[1]["items"])
    check("Permanent deletion (background job, running process, link target remains)", t_perm)
    shutil.rmtree(keep)
    open(os.path.join(fs, "torlendo.txt"), "w").close()
    a.req("POST", "/api/files/delete", {"paths": [os.path.join(fs, "torlendo.txt")]})

    def t_empty():
        s, d, _ = a.req("POST", "/api/trash/empty")
        return s == 200 and d["count"] == 1 and wait_job(a, d["job"])["status"] == "done" and not a.req("GET", "/api/trash")[1]["items"]
    check("Trash cleanup (background job)", t_empty)

    section("Share links")
    link = {}
    check("Create link", lambda: link.update(a.req("POST", "/api/shares", {"path": fp, "days": 1, "max": 2})[1]) or bool(link.get("token")))
    check("Public page (without login)", lambda: anon.req("GET", "/s/" + link["token"], raw=True)[0] == 200)
    check("Public download", lambda: anon.req("GET", "/s/%s/dl" % link["token"], raw=True)[1] == content)
    check("Download limit", lambda: anon.req("GET", "/s/%s/dl" % link["token"], raw=True)[0] == 200
          and anon.req("GET", "/s/%s/dl" % link["token"], raw=True)[0] == 404)
    check("Ismeretlen link → 404", lambda: anon.req("GET", "/s/nincs-ilyen", raw=True)[0] == 404)
    check("Unmount", lambda: a.req("POST", "/api/shares/remove", {"token": link["token"]})[0] == 200)

    section("Users and permissions")
    shared = os.path.join(fs, "csalad")
    os.makedirs(shared)
    check("User creation", lambda: a.req("POST", "/api/users", {"username": "anna", "password": "AnnaJelszo1",
                                                                         "role": "user", "roots": [shared]})[0] == 200)
    u = Client(base)
    check("User login", lambda: u.req("POST", "/api/auth/login", {"username": "anna", "password": "AnnaJelszo1"})[0] == 200)
    check("Local folder is accessible", lambda: u.req("GET", "/api/files/list?" + q({"path": shared}))[0] == 200)
    check("Upload to own folder", lambda: u.req("PUT", "/api/files/upload?" + q({"dir": shared, "name": "a.txt"}), b"x")[0] == 200)
    ulink = {}
    check("User creates sharing link", lambda: ulink.update(u.req("POST", "/api/shares", {"path": os.path.join(shared, "a.txt")})[1])
          or anon.req("GET", "/s/%s/dl" % ulink.get("token", "x"), raw=True)[0] == 200)
    if IS_LINUX:
        secret = os.path.join(fs, "titkos.txt")
        with open(secret, "w") as f:
            f.write("TITOK")
        os.symlink(secret, os.path.join(shared, "kifele.txt"))
        check("ZIP download: the content of the link pointing outside the folder will not be included", lambda: (lambda z: "csalad/a.txt" in z.namelist()
              and not any(n.endswith("kifele.txt") for n in z.namelist()))(zipfile.ZipFile(io.BytesIO(
                  u.req("GET", "/api/files/zip?" + q([("path", shared)]), raw=True)[1]))))
        check("Cannot be read through an outgoing link", lambda: u.req("GET", "/api/files/raw?" + q({"path": os.path.join(shared, "kifele.txt")}), raw=True)[0] == 403)
    check("Other folder blocked", lambda: u.req("GET", "/api/files/list?" + q({"path": fs}))[0] == 403)
    check("Exit blocked on ../ path", lambda: u.req("GET", "/api/files/list?" + q({"path": shared + "/.."}))[0] == 403)
    check("Root directory cannot be deleted", lambda: u.req("POST", "/api/files/delete", {"paths": [shared]})[0] == 403)
    check("Administrator endpoint blocked", lambda: u.req("GET", "/api/docker/status")[0] == 403
          and u.req("GET", "/api/services")[0] == 403 and u.req("GET", "/api/users")[0] == 403
          and u.req("GET", "/api/cloud")[0] == 403)
    check("Alert tokens hidden", lambda: "alerts" not in u.req("GET", "/api/settings")[1]["settings"])
    check("Settings modification is disabled", lambda: u.req("PUT", "/api/settings", {"accent": "#ff0000"})[0] == 403)
    check("Last administrator cannot be deleted", lambda: a.req("PUT", "/api/users/admin", {"role": "user", "roots": [fs]})[0] == 400)
    check("User deletion", lambda: a.req("DELETE", "/api/users/anna")[0] == 200
          and u.req("GET", "/api/auth/me")[0] == 401)
    check("Deleted user sharing link has stopped working", lambda: anon.req("GET", "/s/%s/dl" % ulink.get("token", "x"), raw=True)[0] == 404)

    section("Two-Factor Authentication (2FA)")
    st = {}
    check("2FA setup started", lambda: st.update(a.req("POST", "/api/auth/totp/setup")[1]) or st["uri"].startswith("otpauth://"))
    check("Code error rejected", lambda: a.req("POST", "/api/auth/totp/enable", {"code": "000000"})[0] == 400)
    now = int(time.time() // 30)
    check("Enable 2FA", lambda: a.req("POST", "/api/auth/totp/enable", {"code": corelib.totp_code(st["secret"], now)})[0] == 200)
    c2 = Client(base)
    check("Login without code → request code", lambda: c2.req("POST", "/api/auth/login", {"username": "admin", "password": "Jelszo1234"})[1].get("need_totp"))
    check("Invalid password → 401", lambda: c2.req("POST", "/api/auth/login", {"username": "admin", "password": "Jelszo1234", "code": "123456"})[0] == 401)
    check("Login with correct password", lambda: c2.req("POST", "/api/auth/login", {"username": "admin", "password": "Jelszo1234",
                                                                              "code": corelib.totp_code(st["secret"], now + 1)})[0] == 200)
    check("Disable 2FA", lambda: a.req("POST", "/api/auth/totp/disable", {"password": "Jelszo1234"})[0] == 200)

    section("backup")
    src = os.path.join(fs, "Mappa ő")
    bk = {}
    check("Backup creation", lambda: bk.update(a.req("POST", "/api/backups", {
        "name": "Test backup", "sources": [src], "dest": os.path.join(fs, "mentesek"), "schedule": "manual",
        "keep": 2, "include_kanos": True})[1]) or bool(bk.get("id")))
    s, d, _ = a.req("POST", "/api/backups/%s/run" % bk.get("id", "x"))
    check("Run backup", lambda: wait_job(a, d["job"])["status"] == "done")
    arch = []
    check("Backup completed", lambda: arch.extend(a.req("GET", "/api/backups")[1]["backups"][0]["archives"]) or len(arch) == 1)
    check("Archive content", lambda: any(n.endswith("kép árvíztűrő.bin") for n in tarfile.open(arch[0]["path"]).getnames()))
    restore_dir = os.path.join(fs, "vissza")
    os.makedirs(restore_dir)
    s, d, _ = a.req("POST", "/api/backups/restore", {"archive": arch[0]["path"] if arch else "", "mode": "folder", "folder": restore_dir})
    check("Restore to folder", lambda: wait_job(a, d["job"])["status"] == "done" and any(
        f == "kép árvíztűrő.bin" for _r, _d, fl in os.walk(restore_dir) for f in fl))
    check("Foreign file restore is disabled", lambda: a.req("POST", "/api/backups/restore", {"archive": fp, "mode": "folder", "folder": restore_dir})[0] == 404)
    check("Delete backup", lambda: a.req("POST", "/api/backups/%s/delete" % bk["id"])[0] == 200)

    section("Settings and Events")
    png = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
           b"\x00\x00\x00\rIDATx\x9cc\xf8\xcf\xc0\xf0\x1f\x00\x05\x00\x01\xff\x89\x99=\x1d\x00\x00\x00\x00IEND\xaeB`\x82")
    check("Own name in the top left corner", lambda: a.req("PUT", "/api/settings", {"brand_name": "Otthoni szerver"})[1]["settings"]["brand_name"] == "Otthoni szerver"
          and Client(base).req("GET", "/api/auth/status")[1]["brand_name"] == "Otthoni szerver"
          and a.req("PUT", "/api/settings", {"brand_name": "x" * 31})[0] == 400)
    check("Own logo: PNG accepted, served without login", lambda: a.req("PUT", "/api/settings/logo", png)[0] == 200
          and (lambda r: r[0] == 200 and r[1] == png and r[2].get("Content-Type") == "image/png")(
              Client(base).req("GET", "/api/settings/logo", raw=True, nova=False))
          and Client(base).req("GET", "/api/auth/status")[1]["brand_logo"].startswith("custom:"))
    check("Own logo: SVG and other files rejected", lambda: a.req("PUT", "/api/settings/logo",
          b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>')[0] == 400
          and a.req("PUT", "/api/settings/logo", b"MZ" + b"\x00" * 100)[0] == 400)
    up = {}
    check("Shortcut icon: own image uploaded and served", lambda: up.update(a.req("PUT", "/api/settings/icon", png)[1]) or (
          re.match(r"^upload:[a-f0-9]{16}$", up.get("icon", "")) is not None
          and (lambda r: r[0] == 200 and r[1] == png and r[2].get("Content-Type") == "image/png")(
              a.req("GET", "/api/icons/" + up["icon"][7:], raw=True))
          and Client(base).req("GET", "/api/icons/" + up["icon"][7:], raw=True)[0] == 401))
    check("Shortcut icon: SVG rejected, bad id 404, saved in a shortcut", lambda: a.req("PUT", "/api/settings/icon", b"<svg onload=alert(1)>")[0] == 400
          and a.req("GET", "/api/icons/..%2Fconfig.json", raw=True)[0] == 404
          and a.req("PUT", "/api/settings", {"quick_links": [{"name": "Fájlok", "url": "https://drive.example.com", "icon": up.get("icon", "")}]})[0] == 200
          and a.req("PUT", "/api/settings", {"quick_links": []})[0] == 200)
    check("Own logo: only administrators can change it", lambda: Client(base).req("PUT", "/api/settings/logo", png)[0] == 401)
    check("Default name and logo restored", lambda: a.req("DELETE", "/api/settings/logo")[0] == 200
          and a.req("PUT", "/api/settings", {"brand_name": ""})[0] == 200
          and Client(base).req("GET", "/api/settings/logo", raw=True, nova=False)[0] == 404
          and (lambda st: st["brand_name"] == "" and st["brand_logo"] == "")(Client(base).req("GET", "/api/auth/status")[1]))
    check("Save settings", lambda: a.req("PUT", "/api/settings", {"accent": "#10b981", "automation": {"trash_days": 14}})[1]["settings"]["automation"]["trash_days"] == 14)
    check("Automatic Linux/Docker update settings", lambda: (lambda a2: a2["system_updates"] is True and a2["system_reboot"] is False
          and a2["app_updates"] is True)(a.req("PUT", "/api/settings", {"automation": {"system_updates": 1, "system_reboot": 0, "app_updates": True}})[1]["settings"]["automation"]))
    check("Language setting (English by default, invalid rejected)", lambda: a.req("GET", "/api/settings")[1]["settings"]["language"] == "en"
          and a.req("PUT", "/api/settings", {"language": "hu"})[1]["settings"]["language"] == "hu"
          and a.req("PUT", "/api/settings", {"language": "xx"})[0] == 400 and a.req("PUT", "/api/settings", {"language": "en"})[0] == 200)
    check("Hungarian dictionary is served", lambda: len(a.req("GET", "/i18n/hu.json", nova=False)[1]) > 500)
    check("Invalid color rejected", lambda: a.req("PUT", "/api/settings", {"accent": "piros"})[0] == 400)
    check("Tile order backup", lambda: a.req("PUT", "/api/settings", {"tile_order": ["a:jellyfin", "l:http://router", "a:jellyfin"]})[1]
          ["settings"]["tile_order"] == ["a:jellyfin", "l:http://router"]
          and a.req("PUT", "/api/settings", {"tile_order": "rossz"})[0] == 400 and a.req("PUT", "/api/settings", {"tile_order": [1]})[0] == 400)
    check("Event Log", lambda: any(e["kind"] == "security" for e in a.req("GET", "/api/events")[1]["events"]))
    check("Background jobs list", lambda: len(a.req("GET", "/api/jobs")[1]["jobs"]) >= 3)
    check("Static interface", lambda: b"KanOS" in a.req("GET", "/", raw=True, nova=False)[1])

    if IS_LINUX:
        section("Linux system features")
        if shutil.which("systemctl"):
            check("Services list", lambda: len(a.req("GET", "/api/services")[1]["services"]) > 3)
        check("System Log", lambda: a.req("GET", "/api/logs?lines=20")[0] == 200)
        check("Disks (lsblk)", lambda: a.req("GET", "/api/storage/disks")[0] == 200)
        check("Network drives", lambda: a.req("GET", "/api/storage/netmounts")[0] == 200)
        check("Samba status", lambda: a.req("GET", "/api/storage/samba")[0] == 200)
        check("Firewall status", lambda: a.req("GET", "/api/firewall")[0] == 200)
        check("Updates status", lambda: a.req("GET", "/api/system/updates")[0] == 200)
        if shutil.which("crontab"):
            check("Read Cron", lambda: a.req("GET", "/api/system/cron")[0] == 200)
        a.req("POST", "/api/auth/elevate", {"password": a.pw})  # the terminal requires confirmation
        check("Terminal (PTY + WebSocket)", lambda: terminal_test(base, a.cookie()))
        if shutil.which("rclone") and shutil.which("systemctl") and os.geteuid() == 0:
            cloud_tests(a, fs)
        else:
            print("  rclone/root missing, resulting in the cloud storage mount test failure")
    if IS_WINDOWS and not WINE:
        section("Windows system features")
        a.req("POST", "/api/auth/elevate", {"password": a.pw})  # the terminal requires confirmation
        check("Terminal (ConPTY + WebSocket)", lambda: terminal_test(base, a.cookie()))
    if (IS_LINUX or IS_WINDOWS) and a.req("GET", "/api/docker/status")[1].get("running"):
        a.req("POST", "/api/auth/elevate", {"password": a.pw})
        check("Docker containers", lambda: a.req("GET", "/api/docker/containers")[0] == 200)
        check("Docker images", lambda: a.req("GET", "/api/docker/images")[0] == 200)
        check("Compose applications", lambda: a.req("GET", "/api/stacks")[0] == 200)
        if IS_WINDOWS:  # the same docker command as KanOS uses, also when it is not on the PATH of this user
            import windocker
            windocker.ensure(True)
        docker_settings_tests(a, fs)
    check("Logout", lambda: a.req("POST", "/api/auth/logout")[0] == 200 and a.req("GET", "/api/auth/me")[0] == 401)


def devices_tests(a):
    section("Network devices (Wake-on-LAN, shutdown)")
    base = {"name": "Teszt gép", "mac": "02-00-00-00-00-01", "host": "127.0.0.1", "off": {"method": "none"}}
    check("Invalid MAC rejected", lambda: a.req("POST", "/api/net/devices", dict(base, mac="02:00:00:00:00"))[0] == 400)
    check("Invalid SSH user rejected", lambda: a.req("POST", "/api/net/devices", dict(base, off={"method": "ssh", "os": "linux", "user": "x;id"}))[0] == 400)
    check("Invalid broadcast rejected", lambda: a.req("POST", "/api/net/devices", dict(base, broadcast="1.2.3.4; id"))[0] == 400)
    check("SSH shutdown needs an address", lambda: a.req("POST", "/api/net/devices", dict(base, host="", off={"method": "ssh", "os": "linux", "user": "lapi"}))[0] == 400)
    s, d, _ = a.req("POST", "/api/net/devices", base)
    on = d.get("device", {}) if s == 200 else {}
    check("Add device (MAC normalised)", lambda: s == 200 and on.get("mac") == "02:00:00:00:00:01")
    check("Duplicate MAC rejected", lambda: a.req("POST", "/api/net/devices", dict(base, name="Másik"))[0] == 409)
    s2, d2, _ = a.req("POST", "/api/net/devices", {"name": "Kikapcsolt", "mac": "02:00:00:00:00:02", "host": "192.0.2.1",
                                                  "off": {"method": "ssh", "os": "windows", "user": "lapi", "port": 22}})
    off = d2.get("device", {}) if s2 == 200 else {}
    check("Add device with SSH shutdown", lambda: s2 == 200 and off.get("off", {}).get("os") == "windows")
    st = {}
    check("State: running device is on, unreachable is off", lambda: st.update(a.req("GET", "/api/net/devices/status?fresh=1")[1]["status"]) or (
        st[on["id"]]["state"] == "on" and st[off["id"]]["state"] == "off"))
    check("Waking a device that is on → refused", lambda: a.req("POST", "/api/net/devices/%s/wake" % on["id"])[0] == 409)
    check("Shutting down a device that is off → refused", lambda: a.req("POST", "/api/net/devices/%s/shutdown" % off["id"])[0] == 409)
    check("Shutdown without setup → refused", lambda: a.req("POST", "/api/net/devices/%s/shutdown" % on["id"])[0] == 400)
    check("Wake a device that is off → starting", lambda: a.req("POST", "/api/net/devices/%s/wake" % off["id"])[1].get("state") == "starting"
          and a.req("GET", "/api/net/devices/status?fresh=1")[1]["status"][off["id"]]["state"] == "starting")
    if shutil.which("ssh-keygen"):
        check("KanOS SSH key", lambda: a.req("GET", "/api/net/devices/key")[1]["key"].startswith("ssh-ed25519 "))
    check("Edit device", lambda: a.req("PUT", "/api/net/devices/%s" % on["id"], {"name": "Átnevezett"})[1]["device"]["name"] == "Átnevezett")
    check("Delete devices", lambda: all(a.req("DELETE", "/api/net/devices/%s" % x["id"])[0] == 200 for x in (on, off))
          and a.req("GET", "/api/net/devices")[1]["devices"] == [])
    check("Old Wake-on-LAN list no longer in settings", lambda: "wol_devices" not in a.req("GET", "/api/settings")[1].get("settings", a.req("GET", "/api/settings")[1]))
    check("Dangerous shortcut address rejected", lambda: a.req("PUT", "/api/settings", {"quick_links": [{"name": "x", "url": "javascript://%0aalert(1)"}]})[0] == 400
          and a.req("PUT", "/api/settings", {"quick_links": [{"name": "Router", "url": "http://192.168.0.1", "icon": "openwrt"}]})[0] == 200
          and a.req("PUT", "/api/settings", {"quick_links": []})[0] == 200)
    check("Invalid favourite folder rejected", lambda: a.req("PUT", "/api/settings", {"file_bookmarks": ["relative/path"]})[0] == 400)


def security_tests(a, base):
    section("Sessions and confirmation")
    login = {"username": "admin", "password": "Jelszo1234"}
    c = Client(base)
    check("Second device login", lambda: c.req("POST", "/api/auth/login", login)[0] == 200)
    sess = {}
    check("Sessions list", lambda: sess.update(a.req("GET", "/api/auth/sessions")[1]) or (
        len(sess["sessions"]) >= 2 and sum(1 for s in sess["sessions"] if s["current"]) == 1))
    other = [s["id"] for s in sess.get("sessions", []) if not s["current"]]
    check("Disconnecting another device → immediately logs you out", lambda: c.req("GET", "/api/auth/me")[0] == 200
          and a.req("POST", "/api/auth/sessions/revoke", {"id": other[0]})[0] == 200 and c.req("GET", "/api/auth/me")[0] == 401)
    d = Client(base)
    d.req("POST", "/api/auth/login", login)
    old = d.cookie()
    check("After logout, the old cookie is not usable", lambda: d.req("POST", "/api/auth/logout")[0] == 200
          and Client(base).req("GET", "/api/auth/me", headers={"Cookie": old})[0] == 401)
    check("Cookie rejection failed", lambda: Client(base).req("GET", "/api/auth/me", headers={"Cookie": old[:-4] + "abcd"})[0] == 401)
    e = Client(base)
    e.req("POST", "/api/auth/login", login)
    check("Verified state after successful login", lambda: e.req("GET", "/api/auth/me")[1].get("elevated") is True)
    e.req("POST", "/api/auth/unelevate")
    newuser = {"username": "probauser", "password": "ProbaJelszo1", "role": "user", "roots": ["/tmp"]}
    check("Critical operation confirmation required → 428", lambda: e.req("POST", "/api/users", newuser)[0] == 428
          and "probauser" not in [u["username"] for u in a.req("GET", "/api/users")[1]["users"]])
    check("Invalid password cannot be confirmed", lambda: e.req("POST", "/api/auth/elevate", {"password": "rossz"})[0] == 403)
    check("Confirmation successful, operation completed", lambda: e.req("POST", "/api/auth/elevate", {"password": "Jelszo1234"})[0] == 200
          and e.req("POST", "/api/users", newuser)[0] == 200 and e.req("DELETE", "/api/users/probauser")[0] == 200)
    e.req("POST", "/api/auth/unelevate")
    if IS_LINUX:
        check("System folder write without confirmation → 428", lambda: e.req("POST", "/api/files/mkdir", {"path": "/etc", "name": "kanos-proba"})[0] == 428
              and not os.path.exists("/etc/kanos-proba"))
    check("Terminal cannot open without confirmation", lambda: ws_closed_code(base, e.cookie()) == 4428)
    if IS_WINDOWS:
        check("System folder write without confirmation → 428 (Windows)", lambda: e.req("POST", "/api/files/mkdir",
              {"path": os.environ.get("SystemRoot", "C:\\Windows"), "name": "kanos-proba"})[0] == 428
              and not os.path.exists(os.path.join(os.environ.get("SystemRoot", "C:\\Windows"), "kanos-proba")))
    else:
        check("Mount volume confirmation required → 428", lambda: e.req("POST", "/api/storage/pools", {"name": "x"})[0] == 428
              and e.req("POST", "/api/storage/persist", {"mountpoint": "/mnt/x"})[0] == 428)
    check("GitHub update without confirmation → 428", lambda: e.req("POST", "/api/system/github-update/run")[0] == 428)
    check("VPN enabled without confirmation → 428", lambda: e.req("POST", "/api/vpn/%s/enable" % ("a" * 12), {"config": "x"})[0] == 428)
    store = a.req("GET", "/api/appstore")[1]
    store_apps = store.get("apps", store) if isinstance(store, dict) else store
    app_id = next((x["id"] for x in store_apps if isinstance(x, dict) and x.get("id")), "")
    check("App store: edited compose without confirmation → 428", lambda: e.req("POST", "/api/appstore/install",
          {"app_id": app_id, "name": "kanosproba428", "compose": "services:\n  x:\n    image: alpine\n    privileged: true\n"})[0] in (428, 400)
          and not os.path.exists(os.path.join(DATA, "apps", "kanosproba428")))
    fd, suid = tempfile.mkstemp(prefix="kanos-suid-")
    os.close(fd)
    if IS_WINDOWS:
        check("Windows: chmod answers 501", lambda: e.req("POST", "/api/files/chmod", {"path": suid, "mode": "4755"})[0] == 501)
    else:
        check("Setuid permission without confirmation → 428", lambda: e.req("POST", "/api/files/chmod", {"path": suid, "mode": "4755"})[0] == 428
              and not os.stat(suid).st_mode & 0o4000)
    os.remove(suid)
    check("Reading KanOS data / keys without confirmation → 428", lambda: e.req("GET", "/api/files/raw?path=" + urllib.parse.quote(os.path.join(DATA, "config.json")))[0] == 428
          and e.req("GET", "/api/files/list?path=" + urllib.parse.quote(
              os.path.join(os.environ.get("SystemRoot", "C:\\Windows"), "System32", "config") if IS_WINDOWS else "/root"))[0] == 428)
    check("Backup of the KanOS data without confirmation → 428", lambda: e.req("POST", "/api/backups", {
        "name": "Proba428", "sources": [], "dest": tempfile.gettempdir(), "schedule": "manual", "keep": 1, "include_kanos": True})[0] == 428)
    if shutil.which("smbd") and not IS_WINDOWS:
        check("Samba: writable guest share of a system folder refused", lambda: e.req("POST", "/api/storage/samba/shares",
              {"name": "proba", "path": "/etc", "guest": True})[0] == 403)
    e.req("POST", "/api/auth/logout")
    _s, _d, hdr = a.req("GET", "/", raw=True, nova=False)
    csp = hdr.get("Content-Security-Policy") or ""
    check("Strict CSP on the interface", lambda: "script-src 'self'" in csp and "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
          and "object-src 'none'" in csp and "frame-ancestors 'self'" in csp)
    check("Security headers on the API", lambda: (lambda h: h.get("Cross-Origin-Resource-Policy") == "same-origin"
          and h.get("X-Content-Type-Options") == "nosniff")(a.req("GET", "/api/auth/me")[2]))


def ws_closed_code(base, cookie):
    """WebSocket handshake with the terminal; server shutdown code (e.g. 4428), or 0 if successful."""
    import base64 as b64
    host, port = base.split("//")[1].split(":")
    s = socket.create_connection((host, int(port)), timeout=10)
    key = b64.b64encode(os.urandom(16)).decode()
    s.sendall(("GET /api/terminal/ws?cols=80&rows=24 HTTP/1.1\r\nHost: %s:%s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\nOrigin: %s\r\nCookie: %s\r\n\r\n"
               % (host, port, key, base, cookie)).encode())
    data = b""
    try:
        while b"\r\n\r\n" not in data:
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
        head, _, rest = data.partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n")[0]:
            return -1
        while len(rest) < 4:
            chunk = s.recv(4096)
            if not chunk:
                break
            rest += chunk
        if rest and rest[0] & 0x0F == 0x8 and len(rest) >= 4:  # close frame
            return int.from_bytes(rest[2:4], "big")
        return 0
    finally:
        s.close()


def wait_for(fn, secs=25):
    end = time.time() + secs
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.5)
    return False


def cloud_tests(a, fs):
    """Cloud storage with real rclone mount: a local rclone WebDAV server named "cloud"."""
    section("Cloud storage (rclone, with local WebDAV server)")
    q = urllib.parse.urlencode
    srv_dir = os.path.join(fs, "webdav-szerver")
    os.makedirs(srv_dir)
    port = free_port()
    srv = subprocess.Popen(["rclone", "serve", "webdav", srv_dir, "--addr", "127.0.0.1:%d" % port, "--user", "teszt",
                            "--pass", "TesztJelszo99", "--config", "/dev/null"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    name = "nvselftest%d" % (os.getpid() % 100000)
    url = "http://127.0.0.1:%d/" % port

    def fields(pw):
        return {"type": "webdav", "name": name, "fields": {"url": url, "vendor": "other", "user": "teszt", "pass": pw}}

    def port_open():
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            return True
        except OSError:
            return False
    try:
        mark("WebDAV test server started", wait_for(port_open, 15))
        check("Start OAuth login (Google Drive)", lambda: a.req("POST", "/api/cloud/oauth/start", {"type": "drive"})[1]
              .get("auth_url", "").startswith("https://accounts.google.com/") and a.req("DELETE", "/api/cloud/oauth")[0] == 200)
        check("Invalid password → understandable error, no trace remains", lambda: a.req("POST", "/api/cloud", fields("RosszJelszo"))[0] == 400
              and not any(r["name"] == name for r in a.req("GET", "/api/cloud")[1]["remotes"]))
        open(os.path.join(srv_dir, "kintrol.txt"), "w").close()
        res = {}
        check("Add WebDAV storage and mount", lambda: res.update(a.req("POST", "/api/cloud", fields("TesztJelszo99"))[1]) or res.get("mounted") is True)
        mp = res.get("mountpoint", "/nincs")
        check("The same name is rejected again", lambda: a.req("POST", "/api/cloud", fields("TesztJelszo99"))[0] == 400)
        check("Upload to the file manager to cloud storage", lambda: a.req("PUT", "/api/files/upload?" + q({"dir": mp, "name": "felhő.txt"}), b"felho")[0] == 200
              and wait_for(lambda: os.path.isfile(os.path.join(srv_dir, "felhő.txt"))))
        check("List files in cloud storage", lambda: "kintrol.txt" in [
            i["name"] for i in a.req("GET", "/api/files/list?" + q({"path": mp}))[1].get("items", [])])
        check("Mounting is not displayed as a disk", lambda: all(d["mountpoint"] != mp for d in a.req("GET", "/api/system/live")[1]["disks"]))
        check("Unmount", lambda: a.req("POST", "/api/cloud/%s/unmount" % name)[0] == 200 and not os.path.ismount(mp))
        check("Remount", lambda: a.req("POST", "/api/cloud/%s/mount" % name)[0] == 200 and os.path.ismount(mp))
        check("Uninstall (service and settings also)", lambda: a.req("DELETE", "/api/cloud/" + name)[0] == 200
              and not os.path.exists("/etc/systemd/system/kanos-cloud-%s.service" % name) and not os.path.ismount(mp)
              and not any(r["name"] == name for r in a.req("GET", "/api/cloud")[1]["remotes"])
              and os.path.isfile(os.path.join(srv_dir, "felhő.txt")))
    finally:
        if os.path.exists("/etc/systemd/system/kanos-cloud-%s.service" % name):
            a.req("DELETE", "/api/cloud/" + name)
        srv.terminate()
        try:
            srv.wait(10)
        except subprocess.TimeoutExpired:
            srv.kill()


def docker_settings_tests(a, fs):
    """Container settings with real Docker: independent and compose container modification, incorrect setting
    restore."""
    section("Container Settings (using real Docker test containers)")
    image = "alpine:3.20"
    if subprocess.call(["docker", "image", "inspect", image], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) != 0:
        if subprocess.call(["docker", "pull", "-q", image], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) != 0:
            print("  - The alpine test image cannot be downloaded (no internet?), the test is missing")
            return
    tag = "%d" % (time.time() * 1000 % 10 ** 9)
    solo = "kanos-selftest-solo-" + tag
    project = "kanosselftest" + tag
    cname = "kanos-selftest-compose-" + tag
    cdir = os.path.join(fs, "composeproj")
    os.makedirs(cdir)
    cfile = os.path.join(cdir, "docker-compose.yml")
    try:
        subprocess.check_call(["docker", "run", "-d", "--init", "--name", solo, "-e", "FOO=1", "--restart", "no", image, "sleep", "3600"],
                              stdout=subprocess.DEVNULL)

        def settings(name):
            return a.req("GET", "/api/docker/containers/%s/settings" % name)[1]

        cur = settings(solo)
        check("Read Settings (Standalone)", lambda: cur["source"]["type"] == "standalone"
              and {"key": "FOO", "value": "1"} in cur["env"] and cur["command"] == ["sleep", "3600"])
        new = dict(cur, env=[{"key": "FOO", "value": "2"}, {"key": "BAR", "value": "a$b"}], restart="unless-stopped",
                   memory_mb=128, volumes=[{"host": fs, "container": "/adat", "ro": True}],
                   meta={"title": "Test app", "icon": "", "port": "", "path": "/", "scheme": "http"})
        s, d, _ = a.req("POST", "/api/docker/containers/%s/settings" % solo, new)
        check("Independent container modification", lambda: s == 200 and wait_job(a, d["job"])["status"] == "done")
        after = settings(solo)
        check("New settings are valid", lambda: after["running"] and after["restart"] == "unless-stopped"
              and after["memory_mb"] == 128 and {"key": "BAR", "value": "a$b"} in after["env"]
              and {"key": "FOO", "value": "2"} in after["env"] and any(v["container"] == "/adat" and v["ro"] for v in after["volumes"]))
        check("Display data saved", lambda: after["meta"]["title"] == "Test app")
        bad = dict(after, command=["/nincs-ilyen-parancs"])
        s, d, _ = a.req("POST", "/api/docker/containers/%s/settings" % solo, bad)
        check("Invalid configuration → automatic restore", lambda: s == 200 and wait_job(a, d["job"])["status"] == "error"
              and settings(solo)["running"] and settings(solo)["command"] == ["sleep", "3600"])

        with open(cfile, "w") as f:
            f.write("services:\n  app:\n    image: %s\n    container_name: %s\n    command: ['sleep', '3600']\n    init: true\n"
                    "    environment:\n      A: '1'\n    restart: 'no'\n" % (image, cname))
        subprocess.check_call(["docker", "compose", "-p", project, "-f", cfile, "up", "-d"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)
        cur = settings(cname)
        check("Read Settings (compose)", lambda: cur["source"]["type"] == "compose" and cur["source"]["service"] == "app")
        new = dict(cur, env=[{"key": "A", "value": "2"}, {"key": "PRICE", "value": "5$"}], restart="always",
                   ports=[{"host": str(free_port()), "container": "8080", "proto": "tcp"}])
        s, d, _ = a.req("POST", "/api/docker/containers/%s/settings" % cname, new)
        check("Modify container", lambda: s == 200 and wait_job(a, d["job"])["status"] == "done")
        after = settings(cname)
        check("Compose file and container updated", lambda: after["running"] and after["restart"] == "always"
              and {"key": "A", "value": "2"} in after["env"] and {"key": "PRICE", "value": "5$"} in after["env"]
              and len(after["ports"]) == 1 and os.path.exists(cfile + ".kanos.bak"))
    finally:
        subprocess.call(["docker", "rm", "-f", solo], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if os.path.exists(cfile):
            subprocess.call(["docker", "compose", "-p", project, "-f", cfile, "down"], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
        subprocess.call(["docker", "rm", "-f", cname], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def terminal_test(base, cookie):
    from websockets.sync.client import connect
    url = base.replace("http://", "ws://") + "/api/terminal/ws?cols=80&rows=24"
    with connect(url, additional_headers={"Cookie": cookie}, open_timeout=10) as ws:
        ws.send(json.dumps({"t": "i", "d": "echo NOVA_$((40+2))%s" % ("\r" if IS_WINDOWS else "\n")}))
        buf = ""
        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                buf += ws.recv(timeout=2)
            except TimeoutError:
                continue
            if "NOVA_42" in buf:
                return True
    raise AssertionError("no response from the shell")


def main():
    for stream in (sys.stdout, sys.stderr):  # Windows console: cp1252 cannot print arrows and accents
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    print("KanOS self-check")
    tmp = tempfile.mkdtemp(prefix="kanos-selftest-")
    try:
        os.environ["KANOS_DATA"] = os.path.join(tmp, "unitdata")
        os.environ["KANOS_SELFTEST"] = "1"  # no permission changes on the temporary folder (works without administrator rights)
        os.makedirs(os.environ["KANOS_DATA"], exist_ok=True)
        sys.path.insert(0, APP)
        part = sys.argv[1] if len(sys.argv) > 1 else ""  # "unit" or "api": one half only (they can run side by side)
        if part != "api":
            unit_tests(tmp)
        if part != "unit":
            api_tests(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    failed = [r for r in results if not r[1]]
    print("\n%d tests, %d passed, %d failed" % (len(results), len(results) - len(failed), len(failed)))
    if failed:
        print("Failed: " + ", ".join(n for n, _o, _d in failed))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
