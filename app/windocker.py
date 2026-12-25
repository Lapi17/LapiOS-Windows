"""Docker Desktop on Windows, found on every kind of installation.

LapiOS runs as SYSTEM, Docker Desktop belongs to a signed-in user. Newer Docker Desktop versions are installed per user
(%LOCALAPPDATA%\\Programs\\DockerDesktop) and put docker.exe only on the PATH of that user, so SYSTEM finds neither the
docker command nor its compose plugin. This module looks for the installation (all users, one user, custom folder), and
makes the command line tools available to LapiOS:

- tools in Program Files (only administrators can change them) are used where they are;
- tools in a user's profile are never run as SYSTEM directly, because that user could replace them: they are copied into
  the protected LapiOS data folder, and the copy is used only if it carries a valid signature of Docker Inc.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time

import core

TOOLS = ("docker.exe", "docker-compose.exe", "docker-buildx.exe")
CLI_ROOT = os.path.join(core.DATA_DIR, "docker-cli")
PIPES = ("dockerDesktopLinuxEngine", "docker_engine")
SIGNER_RE = re.compile(r'(^|,\s*)O="?Docker,? Inc\.?"?\s*(,|$)', re.I)
RECHECK = 60  # seconds between two looks at the installation (it may be installed or updated while LapiOS runs)

_lock = threading.Lock()
_state = {"t": 0.0, "bin": None, "key": None, "error": ""}
_own_host = None   # the DOCKER_HOST value set by LapiOS (one set by the administrator is never replaced)
_granted = set()


def _powershell():
    return os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", "WindowsPowerShell", "v1.0", "powershell.exe")


# ----------------------------------------------------------------- finding the installation

def _program_files():
    return [os.path.normcase(os.path.normpath(p)) + os.sep for p in
            {os.environ.get("ProgramFiles"), os.environ.get("ProgramW6432")} if p]


def _protected(path):
    p = os.path.normcase(os.path.realpath(path))
    return any(p.startswith(r) for r in _program_files())


def _reg_values(root, key, name):
    """The value from the key, and from each of its subkeys when the key ends with \\*."""
    import winreg
    out = []
    try:
        if key.endswith("\\*"):
            with winreg.OpenKey(root, key[:-2]) as k:
                subs = [winreg.EnumKey(k, i) for i in range(winreg.QueryInfoKey(k)[0])]
            for s in subs:
                out += [(s, v) for _, v in _reg_values(root, key[:-1] + s, name)]
            return out
        with winreg.OpenKey(root, key) as k:
            v = winreg.QueryValueEx(k, name)[0]
            if v:
                out.append(("", os.path.expandvars(str(v))))
    except OSError:
        pass
    return out


def _local_path(p):
    """C:\\... only: a user can write any folder into the own registry, and SYSTEM must not be led to a network share."""
    return re.match(r"[A-Za-z]:[\\/]", p) is not None


def installations():
    """Docker Desktop folders: [(folder, SID of the owner or None for all users)], existing ones only."""
    import winreg
    uninstall = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Docker Desktop"
    found = [(os.path.join(p, "Docker", "Docker"), None) for p in
             (os.environ.get("ProgramW6432"), os.environ.get("ProgramFiles")) if p]
    found += [(v, None) for _, v in _reg_values(winreg.HKEY_LOCAL_MACHINE, uninstall, "InstallLocation")]
    if core.is_root():
        profiles = _reg_values(winreg.HKEY_LOCAL_MACHINE,
                               r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList\*", "ProfileImagePath")
        for sid, home in profiles:
            if not sid.startswith(("S-1-5-21-", "S-1-12-1-")):
                continue
            found.append((os.path.join(home, "AppData", "Local", "Programs", "DockerDesktop"), sid))
            found += [(v, sid) for _, v in _reg_values(winreg.HKEY_USERS, sid + "\\" + uninstall, "InstallLocation")]
    else:  # a development copy without administrator rights
        found.append((os.path.join(os.environ.get("LOCALAPPDATA") or "", "Programs", "DockerDesktop"), ""))
        found += [(v, "") for _, v in _reg_values(winreg.HKEY_CURRENT_USER, uninstall, "InstallLocation")]
    out, seen = [], set()
    for d, sid in found:
        key = os.path.normcase(os.path.normpath(d))
        if key not in seen and _local_path(d) and os.path.isfile(os.path.join(d, "resources", "bin", "docker.exe")):
            seen.add(key)
            out.append((os.path.normpath(d), sid))
    return out


def _tool_paths(folder):
    res = os.path.join(folder, "resources")
    out = {}
    for name in TOOLS:
        for sub in ("cli-plugins", "bin") if name != "docker.exe" else ("bin",):
            p = os.path.join(res, sub, name)
            if os.path.isfile(p):
                out[name] = p
                break
    return out


# ----------------------------------------------------------------- the command line tools

def signed_by_docker(paths):
    """Valid Authenticode signature of Docker Inc. on every file."""
    script = ("$ErrorActionPreference='Stop'; foreach ($p in ($env:LAPIOS_CHECK -split '\\|')) { "
              "$s = Get-AuthenticodeSignature -LiteralPath $p; '{0}|{1}' -f [int]$s.Status, $s.SignerCertificate.Subject }")
    env = {"LAPIOS_CHECK": "|".join(paths), "PSModulePath": os.path.join(os.path.dirname(_powershell()), "Modules")}
    code, out, _err = core.run([_powershell(), "-NoProfile", "-NonInteractive", "-Command", script], timeout=120, env=env)
    lines = [l.strip() for l in out.splitlines() if l.strip()]
    return code == 0 and len(lines) == len(paths) and all(
        l.startswith("0|") and SIGNER_RE.search(l[2:]) for l in lines)


def _protected_copy(tools):
    """Signature-checked copy in the data folder (SYSTEM and Administrators only). Returns the folder."""
    ident = "|".join("%s:%d:%d" % (n, os.path.getsize(p), os.stat(p).st_mtime_ns) for n, p in sorted(tools.items()))
    dest = os.path.join(CLI_ROOT, hashlib.sha256(ident.encode()).hexdigest()[:16])
    if all(os.path.isfile(os.path.join(dest, n)) for n in tools):
        return dest
    tmp = dest + ".new"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    try:
        for name, src in tools.items():
            shutil.copyfile(src, os.path.join(tmp, name))
        # The copy is checked, not the original: nobody else can change it any more
        if not signed_by_docker([os.path.join(tmp, n) for n in tools]):
            raise RuntimeError("The Docker command line tools are not signed by Docker Inc. - they are not used.")
        shutil.rmtree(dest, ignore_errors=True)
        os.replace(tmp, dest)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    for old in os.listdir(CLI_ROOT):  # earlier Docker versions (one still running stays until the next time)
        p = os.path.join(CLI_ROOT, old)
        if old != "config" and p != dest and os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
    return dest


def _write_config(plugin_dirs):
    """Docker CLI settings of LapiOS: the compose and buildx plugins are named explicitly (SYSTEM has no user profile).
    Registry sign-ins made with "docker login" in the LapiOS terminal are kept."""
    d = os.path.join(CLI_ROOT, "config")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "config.json")
    conf = None
    for p in (path, os.path.join(os.path.expanduser("~"), ".docker", "config.json")):
        try:
            with open(p, encoding="utf-8") as f:
                conf = json.load(f)
            if p != path:
                conf = {"auths": conf["auths"]} if conf.get("auths") else {}
            break
        except (OSError, ValueError, AttributeError):
            continue
    conf = conf if isinstance(conf, dict) else {}
    if conf.get("cliPluginsExtraDirs") != plugin_dirs or not os.path.isfile(path):
        conf["cliPluginsExtraDirs"] = plugin_dirs
        core.atomic_write_json(path, conf)
    os.environ["DOCKER_CONFIG"] = d


def _use_path(folder):
    parts = [p for p in (os.environ.get("PATH") or "").split(os.pathsep) if p]
    old = _state["bin"]
    parts = [p for p in parts if p not in (old, folder)]
    os.environ["PATH"] = os.pathsep.join([folder] + parts)
    _state["bin"] = folder


def _set_host():
    """The engine's named pipe: Docker Desktop's Linux engine if it is there, otherwise the default one."""
    global _own_host
    if os.environ.get("DOCKER_HOST") and os.environ["DOCKER_HOST"] != _own_host:
        return
    try:
        pipes = set(os.listdir("\\\\.\\pipe\\"))
    except OSError:
        pipes = set()
    name = next((p for p in PIPES if p in pipes), PIPES[-1])
    _own_host = "npipe:////./pipe/" + name
    os.environ["DOCKER_HOST"] = _own_host


def ensure(force=False):
    """Makes the docker command available to LapiOS; cheap when nothing changed. Returns whether it is available."""
    if not core.IS_WINDOWS:
        return core.which("docker") is not None
    with _lock:
        _set_host()
        if not force and time.time() - _state["t"] < (RECHECK if _state["bin"] else 5):
            return core.which("docker") is not None
        _state["t"] = time.time()
        try:
            _find_tools()
            _state["error"] = ""
        except Exception as e:  # noqa
            if str(e) != _state["error"]:
                core.events.add("err", "Docker cannot be used", str(e), "docker")
            _state["error"] = str(e)
        return core.which("docker") is not None


def _find_tools():
    candidates = [(d, sid, _tool_paths(d)) for d, sid in installations()]
    candidates.sort(key=lambda c: not _protected(c[2]["docker.exe"]))
    for folder, _sid, tools in candidates:
        key = (folder, tuple(sorted((n, os.stat(p).st_mtime_ns) for n, p in tools.items())))
        if key == _state["key"] and _state["bin"] and os.path.isfile(os.path.join(_state["bin"], "docker.exe")):
            return
        if not core.is_root() or all(_protected(p) for p in tools.values()):
            if core.is_root():
                _write_config(sorted({os.path.dirname(p) for n, p in tools.items() if n != "docker.exe"}))
            _use_path(os.path.dirname(tools["docker.exe"]))
        else:
            copy = _protected_copy(tools)
            _write_config([copy])
            _use_path(copy)
        _state["key"] = key
        return


def error():
    return _state["error"]


# ----------------------------------------------------------------- Docker Desktop itself

def start_desktop():
    """Starts Docker Desktop in the session of the signed-in user (it cannot run as SYSTEM)."""
    inst = installations()
    if not inst:
        core.fail("Docker Desktop was not found on this computer.", 404)

    def exe_of(folder):
        return os.path.join(folder, "Docker Desktop.exe")

    if not core.is_root():
        subprocess.Popen([exe_of(inst[0][0])], cwd=inst[0][0], creationflags=core.NO_WINDOW)
        return
    import win32con
    import win32process
    import win32profile
    import win32security
    import win32ts
    for s in win32ts.WTSEnumerateSessions(win32ts.WTS_CURRENT_SERVER_HANDLE):
        if s["State"] not in (win32ts.WTSActive, win32ts.WTSDisconnected) or not s["SessionId"]:
            continue
        try:
            token = win32ts.WTSQueryUserToken(s["SessionId"])
        except Exception:  # noqa - nobody is signed in to this session
            continue
        try:
            sid = win32security.ConvertSidToStringSid(win32security.GetTokenInformation(token, win32security.TokenUser)[0])
            folder = next((d for d, owner in inst if owner == sid), None) or next((d for d, owner in inst if not owner), None)
            if not folder:
                continue
            si = win32process.STARTUPINFO()
            si.lpDesktop = "winsta0\\default"
            env = win32profile.CreateEnvironmentBlock(token, False)
            handles = win32process.CreateProcessAsUser(token, exe_of(folder), '"%s"' % exe_of(folder), None, None, False,
                                                       win32con.CREATE_NEW_PROCESS_GROUP | win32con.CREATE_UNICODE_ENVIRONMENT,
                                                       env, folder, si)
            handles[0].Close()
            handles[1].Close()
            return
        finally:
            token.Close()
    core.fail("Docker Desktop runs in the session of a Windows user: sign in to Windows on this computer with the user "
              "who installed it.", 409)


def _engine_user():
    """SID of the user running Docker Desktop - its containers reach the host folders with this user's rights."""
    import psutil
    import win32security
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower() == "com.docker.backend.exe":
            try:
                return win32security.LookupAccountName(None, p.username())[0]
            except Exception:  # noqa
                continue
    return None


def prepare_data_root(root):
    """The app data folder must be writable for the user running Docker Desktop, otherwise the containers cannot save
    anything. The folder is created here if the installer has not done so."""
    if not core.IS_WINDOWS:
        return
    root = os.path.normpath(root)
    if len(root) <= 3:
        return  # a whole drive: its permissions are not touched
    os.makedirs(root, exist_ok=True)
    if not core.is_root():
        return
    import win32security
    sid = _engine_user()
    if not sid:
        return
    text = win32security.ConvertSidToStringSid(sid)
    if (root, text) in _granted:
        return
    modify, both = 0x1301BF, 3  # OBJECT_INHERIT_ACE | CONTAINER_INHERIT_ACE
    ok_sids = {text, "S-1-1-0", "S-1-5-11", "S-1-5-32-545"}  # Everyone, Authenticated Users, Users
    dacl = win32security.GetFileSecurity(root, win32security.DACL_SECURITY_INFORMATION).GetSecurityDescriptorDacl()
    for i in range(dacl.GetAceCount() if dacl else 0):
        (kind, flags), mask, ace_sid = dacl.GetAce(i)[:3]
        if kind == 0 and flags & both == both and not flags & 8 and mask & modify == modify \
                and win32security.ConvertSidToStringSid(ace_sid) in ok_sids:
            break
    else:
        if dacl is not None:
            # /L: a link put in place of the folder is not followed
            code, out, err = core.run(["icacls", root, "/grant", "*%s:(OI)(CI)M" % text, "/L", "/Q"], timeout=300)
            if code != 0:
                raise OSError("The app data folder cannot be prepared: %s" % (err or out).strip()[:300])
    _granted.add((root, text))


# ----------------------------------------------------------------- ports

_excluded = {"t": 0.0, "ranges": []}


def excluded_ports(ports):
    """Ports reserved by Windows (Hyper-V, WSL): nothing listens on them, but Docker cannot open them either."""
    if not core.IS_WINDOWS:
        return set()
    if time.time() - _excluded["t"] > 60:
        code, out, _e = core.run(["netsh", "interface", "ipv4", "show", "excludedportrange", "protocol=tcp"], timeout=15)
        if code == 0:
            _excluded["ranges"] = [(int(a), int(b)) for a, b in re.findall(r"^\s*(\d+)\s+(\d+)\s*(?:\*\s*)?$", out, re.M)]
        _excluded["t"] = time.time()
    # "*" marks administered exclusions, e.g. of Docker Desktop itself; both kinds refuse a new listener
    return {p for p in ports if any(a <= p <= b for a, b in _excluded["ranges"])}


FIREWALL_KEY = r"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules"


def firewall_blocks_docker():
    """Windows adds a blocking rule when its firewall question about Docker was dismissed; it wins over every allow rule."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, FIREWALL_KEY) as k:
            for i in range(winreg.QueryInfoKey(k)[1]):
                v = str(winreg.EnumValue(k, i)[1]).lower()
                if "action=block" in v and "active=true" in v and "dir=in" in v and "com.docker.backend.exe" in v:
                    return True
    except OSError:
        pass
    return False
