"""KanOS - common foundations: configuration, users, authentication (2FA), events, background jobs."""
import base64
import collections
import copy
import hashlib
import hmac
import json
import os
import re
import secrets
import shlex
import struct
import subprocess
import sys
import threading
import time
import uuid

from fastapi import HTTPException

VERSION = "1.6.0"
PRODUCT = "KanOS"
# Former names of the project: folders, files and archives made under them are still recognised
OLD_NAMES = ("lapios", "novaos")
IS_LINUX = sys.platform.startswith("linux")
IS_WINDOWS = os.name == "nt"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # Windows: no console window flashes for helper commands
PLATFORM = "windows" if IS_WINDOWS else ("linux" if IS_LINUX else sys.platform)
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB_DIR = os.path.join(BASE_DIR, "web")
APP_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("KANOS_DATA") or (
    os.path.join(os.environ.get("ProgramData") or r"C:\ProgramData", "KanOS") if IS_WINDOWS else "/var/lib/kanos")
APPS_DIR = os.path.join(DATA_DIR, "apps")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
SESSION_COOKIE = "lapi_session"
CSRF_HEADER = "x-lapi"
SELFTEST = os.environ.get("KANOS_SELFTEST") == "1"

os.makedirs(APPS_DIR, exist_ok=True)


def _protect_windows_data_dir():
    """Windows: ProgramData lets every user read new folders - the data folder (accounts, sessions, keys) is limited
    to SYSTEM and Administrators at every start, also if it was recreated without the installer."""
    if not IS_WINDOWS or SELFTEST:
        return
    try:
        subprocess.run(["icacls", DATA_DIR, "/inheritance:r", "/grant:r", "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F", "/Q"],
                       capture_output=True, timeout=60, creationflags=NO_WINDOW)
    except Exception as e:
        print("Could not protect the data folder:", e)


_protect_windows_data_dir()


# Help

WIN_PATH_RE = re.compile(r"^[A-Za-z]:\\")


def to_ui_paths(value, key=""):
    """Windows: paths go to the interface with forward slashes (C:/Users/...), like the Linux ones it is built for."""
    if isinstance(value, str):
        return value.replace("\\", "/") if key != "content" and "\n" not in value and WIN_PATH_RE.match(value) else value
    if isinstance(value, list):
        return [to_ui_paths(v, key) for v in value]
    if isinstance(value, dict):
        return {k: to_ui_paths(v, k) for k, v in value.items()}
    return value


def _path_route_class():
    from fastapi.routing import APIRoute
    if not IS_WINDOWS:
        return APIRoute
    import json as _json
    from fastapi.responses import JSONResponse

    class WindowsPathRoute(APIRoute):
        def get_route_handler(self):
            inner = super().get_route_handler()

            async def handler(request):
                resp = await inner(request)
                if isinstance(resp, JSONResponse) or resp.headers.get("content-type", "").startswith("application/json"):
                    try:
                        data = _json.loads(resp.body)
                    except Exception:
                        return resp
                    new = JSONResponse(to_ui_paths(data), status_code=resp.status_code)
                    for k, v in resp.headers.items():
                        if k.lower() not in ("content-length", "content-type"):
                            new.headers[k] = v
                    return new
                return resp
            return handler
    return WindowsPathRoute


def fail(msg, code=400):
    raise HTTPException(status_code=code, detail=msg)


ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[()][A-Za-z0-9]|\x1b[=>]")


def strip_ansi(text):
    return ANSI_RE.sub("", text)


def decode_output(data):
    """Command output as text: UTF-8 (docker, ssh, every Linux tool), or the console code page of Windows for the
    system tools that answer in the local language."""
    data = data or b""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("oem" if IS_WINDOWS else "utf-8", "replace")
    return text.replace("\r\n", "\n")


def run(cmd, timeout=30, input=None, cwd=None, env=None):
    """Executing command. Return: (exit code, stdout, stderr)."""
    e = None
    if env:
        e = dict(os.environ)
        e.update(env)
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout, input=input.encode("utf-8") if isinstance(input, str) else input,
                           cwd=cwd, env=e, creationflags=NO_WINDOW)
        return p.returncode, decode_output(p.stdout), decode_output(p.stderr)
    except FileNotFoundError:
        return 127, "", "The command not found: %s" % cmd[0]
    except subprocess.TimeoutExpired:
        return 124, "", "Timeout (%s s)" % timeout
    except OSError as ex:
        return 126, "", str(ex)


def is_link(path):
    """Symbolic link, or on Windows a junction too (os.path.islink does not know those): never entered, and when it is
    deleted only the link goes, not the folder it leads to."""
    if os.path.islink(path):
        return True
    if not IS_WINDOWS:
        return False
    try:
        return getattr(os.lstat(path), "st_reparse_tag", 0) == 0xA0000003  # IO_REPARSE_TAG_MOUNT_POINT
    except OSError:
        return False


def walk(top, topdown=True):
    """os.walk that never enters Windows junctions; they are listed among the folders."""
    if not IS_WINDOWS:
        yield from os.walk(top, topdown=topdown)
        return
    dirs, names = [], []
    try:
        with os.scandir(top) as it:
            for e in it:
                try:
                    (dirs if e.is_dir() else names).append(e.name)
                except OSError:
                    names.append(e.name)
    except OSError:
        return
    if topdown:
        yield top, dirs, names
    for d in list(dirs):
        p = os.path.join(top, d)
        if not is_link(p):
            yield from walk(p, topdown)
    if not topdown:
        yield top, dirs, names


def force_remove(path, fn=os.remove):
    """Deletes a file or link (fn=os.rmdir: an empty folder); on Windows the read-only attribute is cleared first."""
    try:
        fn(path)
    except PermissionError:
        if not IS_WINDOWS or is_link(path):
            raise
        os.chmod(path, 0o600)
        fn(path)


def remove_tree(path):
    """Deletes a folder with its content; links in it are removed, never followed."""
    for root, dirs, names in walk(path, topdown=False):
        for n in names:
            force_remove(os.path.join(root, n))
        for d in dirs:
            p = os.path.join(root, d)
            force_remove(p, os.remove if is_link(p) else os.rmdir)
    force_remove(path, os.rmdir)


def which(name):
    from shutil import which as _which
    return _which(name)


def is_root():
    """Running with full rights: root on Linux, an elevated administrator / SYSTEM on Windows."""
    if IS_WINDOWS:
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return IS_LINUX and os.geteuid() == 0


def can_chown():
    """File ownership can be handed over (Linux, as root); Windows has no uid/gid owners."""
    return IS_LINUX and is_root()


def first_user_ids():
    """The user ID (UID >= 1000) identifier - PUID/PGID default value."""
    try:
        import pwd
        users = sorted((u for u in pwd.getpwall() if 1000 <= u.pw_uid < 60000), key=lambda u: u.pw_uid)
        if users:
            return users[0].pw_uid, users[0].pw_gid
    except Exception:
        pass
    return 1000, 1000


WINDOWS_TZ = {  # Windows time zone names (tzutil /g) → IANA names used by the containers
    "Central Europe Standard Time": "Europe/Budapest", "Central European Standard Time": "Europe/Warsaw",
    "W. Europe Standard Time": "Europe/Berlin", "Romance Standard Time": "Europe/Paris", "GMT Standard Time": "Europe/London",
    "E. Europe Standard Time": "Europe/Chisinau", "FLE Standard Time": "Europe/Kiev", "GTB Standard Time": "Europe/Bucharest",
    "Russian Standard Time": "Europe/Moscow", "UTC": "UTC", "Coordinated Universal Time": "UTC",
    "Eastern Standard Time": "America/New_York", "Central Standard Time": "America/Chicago",
    "Mountain Standard Time": "America/Denver", "Pacific Standard Time": "America/Los_Angeles",
    "Tokyo Standard Time": "Asia/Tokyo", "China Standard Time": "Asia/Shanghai", "India Standard Time": "Asia/Kolkata",
    "AUS Eastern Standard Time": "Australia/Sydney",
    "Dateline Standard Time": "Etc/GMT+12", "UTC-11": "Etc/GMT+11", "Aleutian Standard Time": "America/Adak",
    "Hawaiian Standard Time": "Pacific/Honolulu", "Marquesas Standard Time": "Pacific/Marquesas",
    "Alaskan Standard Time": "America/Anchorage", "UTC-09": "Etc/GMT+9",
    "Pacific Standard Time (Mexico)": "America/Tijuana", "UTC-08": "Etc/GMT+8",
    "US Mountain Standard Time": "America/Phoenix", "Mountain Standard Time (Mexico)": "America/Mazatlan",
    "Yukon Standard Time": "America/Whitehorse", "Central America Standard Time": "America/Guatemala",
    "Easter Island Standard Time": "Pacific/Easter", "Central Standard Time (Mexico)": "America/Mexico_City",
    "Canada Central Standard Time": "America/Regina", "SA Pacific Standard Time": "America/Bogota",
    "Eastern Standard Time (Mexico)": "America/Cancun", "Haiti Standard Time": "America/Port-au-Prince",
    "Cuba Standard Time": "America/Havana", "US Eastern Standard Time": "America/Indiana/Indianapolis",
    "Turks And Caicos Standard Time": "America/Grand_Turk", "Paraguay Standard Time": "America/Asuncion",
    "Atlantic Standard Time": "America/Halifax", "Venezuela Standard Time": "America/Caracas",
    "Central Brazilian Standard Time": "America/Cuiaba", "SA Western Standard Time": "America/La_Paz",
    "Pacific SA Standard Time": "America/Santiago", "Newfoundland Standard Time": "America/St_Johns",
    "Tocantins Standard Time": "America/Araguaina", "E. South America Standard Time": "America/Sao_Paulo",
    "SA Eastern Standard Time": "America/Cayenne", "Argentina Standard Time": "America/Argentina/Buenos_Aires",
    "Greenland Standard Time": "America/Godthab", "Montevideo Standard Time": "America/Montevideo",
    "Magallanes Standard Time": "America/Punta_Arenas", "Saint Pierre Standard Time": "America/Miquelon",
    "Bahia Standard Time": "America/Bahia", "UTC-02": "Etc/GMT+2", "Azores Standard Time": "Atlantic/Azores",
    "Cape Verde Standard Time": "Atlantic/Cape_Verde", "Greenwich Standard Time": "Atlantic/Reykjavik",
    "Sao Tome Standard Time": "Africa/Sao_Tome", "Morocco Standard Time": "Africa/Casablanca",
    "W. Central Africa Standard Time": "Africa/Lagos", "Jordan Standard Time": "Asia/Amman",
    "Middle East Standard Time": "Asia/Beirut", "Egypt Standard Time": "Africa/Cairo",
    "Syria Standard Time": "Asia/Damascus", "West Bank Standard Time": "Asia/Hebron",
    "South Africa Standard Time": "Africa/Johannesburg", "Israel Standard Time": "Asia/Jerusalem",
    "South Sudan Standard Time": "Africa/Juba", "Kaliningrad Standard Time": "Europe/Kaliningrad",
    "Sudan Standard Time": "Africa/Khartoum", "Libya Standard Time": "Africa/Tripoli",
    "Namibia Standard Time": "Africa/Windhoek", "Arabic Standard Time": "Asia/Baghdad",
    "Turkey Standard Time": "Europe/Istanbul", "Arab Standard Time": "Asia/Riyadh",
    "Belarus Standard Time": "Europe/Minsk", "E. Africa Standard Time": "Africa/Nairobi",
    "Iran Standard Time": "Asia/Tehran", "Arabian Standard Time": "Asia/Dubai",
    "Astrakhan Standard Time": "Europe/Astrakhan", "Azerbaijan Standard Time": "Asia/Baku",
    "Russia Time Zone 3": "Europe/Samara", "Mauritius Standard Time": "Indian/Mauritius",
    "Saratov Standard Time": "Europe/Saratov", "Georgian Standard Time": "Asia/Tbilisi",
    "Volgograd Standard Time": "Europe/Volgograd", "Caucasus Standard Time": "Asia/Yerevan",
    "Afghanistan Standard Time": "Asia/Kabul", "West Asia Standard Time": "Asia/Tashkent",
    "Qyzylorda Standard Time": "Asia/Qyzylorda", "Ekaterinburg Standard Time": "Asia/Yekaterinburg",
    "Pakistan Standard Time": "Asia/Karachi", "Sri Lanka Standard Time": "Asia/Colombo",
    "Nepal Standard Time": "Asia/Kathmandu", "Central Asia Standard Time": "Asia/Bishkek",
    "Bangladesh Standard Time": "Asia/Dhaka", "Omsk Standard Time": "Asia/Omsk",
    "Myanmar Standard Time": "Asia/Yangon", "SE Asia Standard Time": "Asia/Bangkok",
    "Altai Standard Time": "Asia/Barnaul", "W. Mongolia Standard Time": "Asia/Hovd",
    "North Asia Standard Time": "Asia/Krasnoyarsk", "N. Central Asia Standard Time": "Asia/Novosibirsk",
    "Tomsk Standard Time": "Asia/Tomsk", "North Asia East Standard Time": "Asia/Irkutsk",
    "Singapore Standard Time": "Asia/Singapore", "W. Australia Standard Time": "Australia/Perth",
    "Taipei Standard Time": "Asia/Taipei", "Ulaanbaatar Standard Time": "Asia/Ulaanbaatar",
    "Aus Central W. Standard Time": "Australia/Eucla", "Transbaikal Standard Time": "Asia/Chita",
    "North Korea Standard Time": "Asia/Pyongyang", "Korea Standard Time": "Asia/Seoul",
    "Yakutsk Standard Time": "Asia/Yakutsk", "Cen. Australia Standard Time": "Australia/Adelaide",
    "AUS Central Standard Time": "Australia/Darwin", "E. Australia Standard Time": "Australia/Brisbane",
    "West Pacific Standard Time": "Pacific/Port_Moresby", "Tasmania Standard Time": "Australia/Hobart",
    "Vladivostok Standard Time": "Asia/Vladivostok", "Lord Howe Standard Time": "Australia/Lord_Howe",
    "Bougainville Standard Time": "Pacific/Bougainville", "Russia Time Zone 10": "Asia/Srednekolymsk",
    "Magadan Standard Time": "Asia/Magadan", "Norfolk Standard Time": "Pacific/Norfolk",
    "Sakhalin Standard Time": "Asia/Sakhalin", "Central Pacific Standard Time": "Pacific/Guadalcanal",
    "Russia Time Zone 11": "Asia/Kamchatka", "New Zealand Standard Time": "Pacific/Auckland", "UTC+12": "Etc/GMT-12",
    "Fiji Standard Time": "Pacific/Fiji", "Chatham Islands Standard Time": "Pacific/Chatham", "UTC+13": "Etc/GMT-13",
    "Tonga Standard Time": "Pacific/Tongatapu", "Samoa Standard Time": "Pacific/Apia",
    "Line Islands Standard Time": "Pacific/Kiritimati",
}


def local_timezone():
    if IS_WINDOWS:
        code, out, _e = run(["tzutil", "/g"], timeout=10)
        return WINDOWS_TZ.get(out.strip().replace("_dstoff", ""), "Europe/Budapest" if code != 0 else "UTC")
    try:
        with open("/etc/timezone") as f:
            tz = f.read().strip()
            if tz:
                return tz
    except Exception:
        pass
    try:
        target = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in target:
            return target.split("zoneinfo/", 1)[1]
    except Exception:
        pass
    return "Europe/Budapest"


def atomic_write_json(path, data, mode=0o600):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    try:
        os.chmod(tmp, mode)
    except OSError:
        pass
    os.replace(tmp, path)


# ----------------------------------------------------------------- configuration

DEFAULT_SETTINGS = {
    "accent": "#7c5cff",
    "brand_name": "",  # name in the top left corner and on the login page (empty: KanOS)
    "brand_logo": "",  # "custom:<time>" when an own logo is uploaded
    "wallpaper": "aurora",
    "data_root": "C:/KanOS-Data" if IS_WINDOWS else "/DATA",  # compose host paths: forward slashes
    "language": "en",
    "quick_links": [],
    "tile_order": [],
    "file_bookmarks": (["/", (os.environ.get("SystemDrive") or "C:") + "/", (os.environ.get("PUBLIC") or "C:\\Users\\Public").replace("\\", "/"),
                        "C:/KanOS-Data"] if IS_WINDOWS else ["/", "/home", "/DATA", "/media", "/mnt"]),
    "show_hidden": False,
    "ping_target": "8.8.8.8",
    "alerts": {
        "enabled": False, "type": "ntfy", "url": "", "telegram_token": "", "telegram_chat": "",
        "cpu": 95, "ram": 95, "disk": 90, "temp": 85, "boot": True, "updates": True, "backups": True,
        "internet": True, "security": True,
    },
    "dashboard": {"stats": True, "apps": True, "charts": True, "system": True, "links": True, "network": True},
    "automation": {"update_check": True, "system_updates": False, "system_reboot": False, "app_updates": False, "repo_updates": True, "docker_prune": False, "trash_days": 30,
                   "firewall_sync": True},
}


class Config:
    def __init__(self):
        self.lock = threading.RLock()
        self.data = {}
        self.load()

    def load(self):
        data = {}
        if os.path.exists(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                os.replace(CONFIG_PATH, CONFIG_PATH + ".corrupt-%d" % int(time.time()))
                data = {}
        data.setdefault("secret", secrets.token_hex(32))
        users = data.setdefault("users", {})
        old = data.pop("auth", None)  # 1.x (single-user) format adoption
        if old and old.get("username") and not users:
            users[old["username"]] = {"salt": old["salt"], "hash": old["hash"], "role": "admin", "roots": [],
                                      "ver": int(old.get("ver", 1)), "created": time.time()}
        settings = data.setdefault("settings", {})
        for key, val in DEFAULT_SETTINGS.items():
            if key not in settings or (isinstance(val, dict) and not isinstance(settings[key], dict)):
                settings[key] = copy.deepcopy(val)
            elif isinstance(val, dict):
                for k, v in val.items():
                    settings[key].setdefault(k, v)
        for key in ("samba_shares", "share_links", "backups"):
            data.setdefault(key, [])
        for b in data["backups"]:  # the setting had the former name of the project in it
            for old in OLD_NAMES:
                if "include_" + old in b:
                    val = b.pop("include_" + old)
                    b.setdefault("include_kanos", val)
        data.setdefault("state", {})
        self.data = data
        self.save()

    def save(self):
        with self.lock:
            atomic_write_json(CONFIG_PATH, self.data)

    @property
    def settings(self):
        return self.data["settings"]

    def update_settings(self, patch):
        with self.lock:
            for key, val in patch.items():
                if key not in DEFAULT_SETTINGS:
                    continue
                if isinstance(DEFAULT_SETTINGS[key], dict) and isinstance(val, dict):
                    for k, v in val.items():
                        if k in DEFAULT_SETTINGS[key]:
                            self.data["settings"][key][k] = v
                else:
                    self.data["settings"][key] = val
            self.save()
        return self.settings

    def state(self, key, default=None):
        return self.data["state"].get(key, default)

    def set_state(self, key, value):
        with self.lock:
            self.data["state"][key] = value
            self.save()


config = Config()


# ----------------------------------------------------------------- events (notification center)

class Events:
    LIMIT = 300

    def __init__(self):
        self.path = os.path.join(DATA_DIR, "events.json")
        self.lock = threading.Lock()
        try:
            with open(self.path, encoding="utf-8") as f:
                self.items = json.load(f)[-self.LIMIT:]
        except Exception:
            self.items = []
        self.seq = max([e.get("id", 0) for e in self.items] or [0])

    def add(self, level, title, message="", kind="system"):
        with self.lock:
            self.seq += 1
            self.items.append({"id": self.seq, "t": time.time(), "level": level, "title": title,
                               "message": str(message)[:2000], "kind": kind})
            self.items = self.items[-self.LIMIT:]
            try:
                atomic_write_json(self.path, self.items)
            except OSError:
                pass

    def list(self, limit=100):
        with self.lock:
            return list(reversed(self.items[-limit:]))

    def clear(self):
        with self.lock:
            self.items = []
            atomic_write_json(self.path, self.items)


events = Events()


# ----------------------------------------------------------------- users and authentication

PBKDF2_ROUNDS = 600000      # OWASP recommendation (PBKDF2-HMAC-SHA256)
LEGACY_ROUNDS = 240000      # Passwords before version 2.6; the system automatically converts them during login
USER_RE = re.compile(r"^[A-Za-z0-9_.@-]{3,32}$")
_DUMMY_SALT = secrets.token_hex(16)


def _hash(password, salt_hex, rounds=PBKDF2_ROUNDS):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), rounds).hex()


def users():
    return config.data["users"]


def is_setup_done():
    return bool(config.data.get("users"))


def public_user(name, u):
    return {"username": name, "role": u.get("role", "user"), "roots": u.get("roots", []),
            "totp": bool(u.get("totp")), "created": u.get("created")}


def validate_new_user(username, password, check_exists=True):
    if not USER_RE.match(username or ""):
        fail("Username 3-32 characters: letter, number, . _ - @")
    if check_exists and username in users():
        fail("User already exists.", 409)
    if not isinstance(password, str) or len(password) < 8:
        fail("The password must be at least 8 characters long.")


def clean_roots(roots):
    out = []
    for r in roots or []:
        r = str(r).strip()
        if not r:
            continue
        if IS_LINUX and not r.startswith("/"):
            fail("The directories must have absolute paths: %s" % r)
        out.append(os.path.normpath(r))
    return out


def create_user(username, password, role="admin", roots=None):
    salt = secrets.token_hex(16)
    with config.lock:
        users()[username] = {"salt": salt, "hash": _hash(password, salt), "rounds": PBKDF2_ROUNDS, "role": role,
                             "roots": clean_roots(roots), "ver": 1, "created": time.time()}
        config.save()


def set_password(username, password):
    salt = secrets.token_hex(16)
    with config.lock:
        u = users()[username]
        u["salt"] = salt
        u["hash"] = _hash(password, salt)
        u["rounds"] = PBKDF2_ROUNDS
        u["ver"] = int(u.get("ver", 0)) + 1  # all previous sessions invalidated
        end_user_sessions(username)
        config.save()


def rename_user(old, new):
    with config.lock:
        if new in users():
            fail("User already exists.", 409)
        users()[new] = users().pop(old)
        users()[new]["ver"] = int(users()[new].get("ver", 0)) + 1
        end_user_sessions(old)
        config.save()


def verify_credentials(username, password):
    """Valid data returns the user record."""
    u = users().get(username)
    if not u:
        _hash(password or "", _DUMMY_SALT)  # unknown user with the same response time
        return None
    rounds = int(u.get("rounds") or LEGACY_ROUNDS)
    if not hmac.compare_digest(_hash(password or "", u["salt"], rounds), u["hash"]):
        return None
    if rounds < PBKDF2_ROUNDS:  # old, weaker storage: now that we know the password, we recalculate
        salt = secrets.token_hex(16)
        with config.lock:
            u["salt"], u["hash"], u["rounds"] = salt, _hash(password, salt), PBKDF2_ROUNDS
            config.save()
    return u


# sessions: each login is a server-side entry (list, undo, confirmation)

ELEVATE_SECS = 900  # password confirmation is valid for this long for critical operations


def sessions():
    return config.data.setdefault("sessions", {})


def new_session(username, days, ip="", ua=""):
    sid = secrets.token_urlsafe(18)
    now = time.time()
    with config.lock:
        s = sessions()
        for k in [k for k, v in s.items() if v.get("exp", 0) < now or v.get("u") not in users()]:
            s.pop(k, None)  # expired and orphaned entries cleanup
        s[sid] = {"u": username, "created": now, "seen": now, "exp": now + days * 86400,
                  "ip": str(ip)[:64], "ua": str(ua)[:200], "elev": 0}
        config.save()
    return sid


def end_session(sid):
    with config.lock:
        if sessions().pop(sid, None) is not None:
            config.save()


def end_user_sessions(username, keep=None):
    with config.lock:
        s = sessions()
        for k in [k for k, v in s.items() if v.get("u") == username and k != keep]:
            s.pop(k, None)
        config.save()


def elevate(sid):
    with config.lock:
        sess = sessions().get(sid)
        if sess:
            sess["elev"] = time.time() + ELEVATE_SECS
    return time.time() + ELEVATE_SECS


def _b64(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def make_token(username, days, sid):
    u = users()[username]
    payload = _b64(json.dumps({"u": username, "e": int(time.time() + days * 86400), "v": u["ver"],
                               "s": sid}).encode())
    sig = hmac.new(config.data["secret"].encode(), payload.encode(), hashlib.sha256).hexdigest()
    return payload + "." + sig


def check_token(token):
    """In a valid session, the user data is returned (with the username key), otherwise None."""
    if not token or "." not in token:
        return None
    payload, sig = token.rsplit(".", 1)
    expected = hmac.new(config.data["secret"].encode(), payload.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        data = json.loads(_unb64(payload))
    except Exception:
        return None
    u = users().get(data.get("u"))
    now = time.time()
    if not u or data.get("e", 0) < now or data.get("v") != u.get("ver"):
        return None
    sess = sessions().get(data.get("s") or "")
    if not sess or sess.get("u") != data["u"] or sess.get("exp", 0) < now:
        return None  # logged out, rolled back or old (token without session ID)
    sess["seen"] = now
    out = public_user(data["u"], u)
    out["sid"] = data["s"]
    out["elevated"] = sess.get("elev", 0) > now
    return out


def require_elevated(request):
    if not current_user(request).get("elevated"):
        fail("Confirm your password for this operation.", 428)


def current_user(request):
    return getattr(request.state, "user", None) or {}


def is_admin(request):
    return current_user(request).get("role") == "admin"


def require_admin(request):
    if not is_admin(request):
        fail("Requires administrator privileges.", 403)


# --- TOTP (RFC 6238) two-factor authentication

def totp_new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def totp_code(secret, counter):
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return "%06d" % (value % 1000000)


def totp_check(secret, code, last_counter=0):
    """Returns the accepted counter (without reuse) or None."""
    code = re.sub(r"\s", "", str(code or ""))
    if not re.match(r"^\d{6}$", code) or not secret:
        return None
    now = int(time.time() // 30)
    for c in (now - 1, now, now + 1):
        if c > last_counter and hmac.compare_digest(totp_code(secret, c), code):
            return c
    return None


_login_fails = {}
_login_lock = threading.Lock()


def login_allowed(ip):
    now = time.time()
    with _login_lock:
        recent = [t for t in _login_fails.get(ip, []) if now - t < 300]
        _login_fails[ip] = recent
        return len(recent) < 8


def login_failed(ip):
    with _login_lock:
        _login_fails.setdefault(ip, []).append(time.time())


def login_fail_count(ip):
    now = time.time()
    with _login_lock:
        return len([t for t in _login_fails.get(ip, []) if now - t < 300])


def login_succeeded(ip):
    with _login_lock:
        _login_fails.pop(ip, None)


# background jobs

class Job:
    MAX_LINES = 4000

    def __init__(self, title, kind, owner):
        self.id = uuid.uuid4().hex[:12]
        self.title = title
        self.kind = kind
        self.owner = owner
        self.status = "running"
        self.progress = None
        self.lines = []
        self.offset = 0
        self.started = time.time()
        self.finished = None
        self.error = None
        self.result = None
        self.lock = threading.Lock()

    def log(self, text):
        parts = str(text).splitlines() or [""]
        with self.lock:
            for line in parts:
                self.lines.append(strip_ansi(line)[:2000])
            if len(self.lines) > self.MAX_LINES:
                drop = len(self.lines) - self.MAX_LINES + 500
                self.lines = self.lines[drop:]
                self.offset += drop

    def summary(self):
        return {"id": self.id, "title": self.title, "kind": self.kind, "status": self.status,
                "progress": self.progress, "started": self.started, "finished": self.finished,
                "error": self.error, "owner": self.owner}

    def detail(self, since=0):
        with self.lock:
            start = max(0, since - self.offset)
            out = self.summary()
            out["lines"] = self.lines[start:]
            out["next"] = self.offset + len(self.lines)
            out["result"] = self.result
        return out


class JobManager:
    def __init__(self):
        self.jobs = collections.OrderedDict()
        self.lock = threading.Lock()

    def start(self, title, fn, kind="task", owner=None, notify=True):
        job = Job(title, kind, owner)
        with self.lock:
            self.jobs[job.id] = job
            finished = [j for j in self.jobs.values() if j.status != "running"]
            while len(self.jobs) > 80 and finished:
                self.jobs.pop(finished.pop(0).id, None)

        def runner():
            try:
                job.result = fn(job)
                job.status = "done"
                if job.progress is not None:
                    job.progress = 1.0
            except Exception as e:  # noqa
                job.status = "error"
                job.error = str(e)
                job.log("ERROR: %s" % e)
            finally:
                job.finished = time.time()
            if notify and job.status == "error":
                events.add("err", "Failed job: %s" % title, job.error, "job")
            elif notify and kind in ("docker", "system", "backup") and job.finished - job.started > 5:
                events.add("ok", "Done: %s" % title, "", "job")

        threading.Thread(target=runner, daemon=True, name="job-" + job.id).start()
        return job

    def command(self, title, cmd, cwd=None, env=None, kind="command", after=None, owner=None):
        def fn(job):
            rc = stream_command(job, cmd, cwd=cwd, env=env)
            if rc != 0:
                raise RuntimeError("The command finished with error code %d" % rc)
            if after:
                return after(job)
            return None
        return self.start(title, fn, kind, owner)

    def get(self, job_id):
        return self.jobs.get(job_id)

    def list(self, user=None):
        with self.lock:
            items = list(self.jobs.values())
        if user and user.get("role") != "admin":
            items = [j for j in items if j.owner == user.get("username")]
        return [j.summary() for j in reversed(items)]


jobs = JobManager()


def stream_command(job, cmd, cwd=None, env=None):
    """Executing command, output is written line by line to the job log. Returns with exit code."""
    shell = isinstance(cmd, str)
    job.log("$ " + (cmd if shell else " ".join(shlex.quote(c) for c in cmd)))
    e = dict(os.environ)
    e.setdefault("DEBIAN_FRONTEND", "noninteractive")
    e["DOCKER_CLI_HINTS"] = "false"
    e.update(env or {})
    try:
        p = subprocess.Popen(cmd, shell=shell, cwd=cwd, env=e, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except FileNotFoundError:
        job.log("The command is not found.")
        return 127
    buf = b""
    while True:
        chunk = p.stdout.read1(65536) if hasattr(p.stdout, "read1") else p.stdout.read(4096)
        if not chunk:
            break
        buf += chunk
        parts = re.split(rb"\r\n|\n|\r", buf)
        buf = parts.pop()
        for part in parts:
            line = part.decode("utf-8", "replace").rstrip()
            if line:
                job.log(line)
    if buf.strip():
        job.log(buf.decode("utf-8", "replace"))
    return p.wait()
