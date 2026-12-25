"""LapiOS command-line tool: sudo lapios <command> (Windows: lapios <command> as administrator)"""
import getpass
import os
import re
import subprocess
import sys

SERVICE = "lapios"
UNIT = "/etc/systemd/system/%s.service" % SERVICE
APP = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(APP)
WINDOWS = os.name == "nt"
TASK = "LapiOS"  # Windows: scheduled task that runs LapiOS as SYSTEM at start-up
SERVICE_JSON = os.path.join(BASE, "lapios-service.json")
SUDO = "" if WINDOWS else "sudo "

HELP = """LapiOS command-line tool

Usage:  %(sudo)slapios <command>%(win)s

  status              status and access URL
  logs [-f]           log (-f follows it live)
  restart|start|stop  control the service
  reset-password      reset a forgotten password
  disable-2fa NAME    turn off two-factor authentication (lost phone)
  create-admin        create a new administrator account
  port NUMBER         change the web interface port
  selftest            run the full self-test (on an isolated instance)
  version             show the version
  uninstall           remove LapiOS
""" % {"sudo": SUDO, "win": "   (in an administrator PowerShell / command prompt)" if WINDOWS else ""}


def _win_conf():
    import json
    try:
        with open(SERVICE_JSON, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def unit_env(key, default=None):
    if WINDOWS:
        return str(_win_conf().get(key, default)) if _win_conf().get(key) is not None else default
    try:
        with open(UNIT) as f:
            for line in f:
                m = re.match(r"^Environment=%s=(.*)$" % key, line.strip())
                if m:
                    return m.group(1)
    except OSError:
        pass
    return default


def need_root():
    if WINDOWS:
        import ctypes
        if not ctypes.windll.shell32.IsUserAnAdmin():
            sys.exit("Run in an administrator PowerShell / command prompt: lapios " + " ".join(sys.argv[1:]))
    elif os.geteuid() != 0:
        sys.exit("Run as root: sudo lapios " + " ".join(sys.argv[1:]))


def _win_task(action):
    if action == "stop":
        return subprocess.call(["schtasks", "/End", "/TN", TASK], stdout=subprocess.DEVNULL)
    if action == "start":
        return subprocess.call(["schtasks", "/Run", "/TN", TASK], stdout=subprocess.DEVNULL)
    if action == "restart":
        _win_task("stop")
        import time
        time.sleep(2)
        return _win_task("start")
    if action == "is-active":
        # Get-ScheduledTask: its state is a number, schtasks answers in the language of Windows
        out = subprocess.run(["powershell", "-NoProfile", "-Command", "[int](Get-ScheduledTask -TaskName '%s').State" % TASK],
                             capture_output=True, text=True, errors="replace").stdout
        return 0 if out.strip() == "4" else 3
    return 1


def systemctl(*args):
    if WINDOWS:
        return _win_task(args[0]) if args and args[0] in ("stop", "start", "restart", "is-active") else 0
    return subprocess.call(["systemctl"] + list(args))


def load_core():
    default_data = os.path.join(os.environ.get("ProgramData") or r"C:\ProgramData", "LapiOS") if WINDOWS else "/var/lib/%s" % SERVICE
    os.environ.setdefault("LAPIOS_DATA", unit_env("LAPIOS_DATA", default_data))
    sys.path.insert(0, APP)
    import core
    return core


def ask_password():
    while True:
        p1 = getpass.getpass("New password (min. 8 characters): ")
        if len(p1) < 8:
            print("Too short.")
            continue
        if getpass.getpass("Repeat password: ") != p1:
            print("The two passwords do not match.")
            continue
        return p1


def with_service_stopped(fn):
    """The configuration can only be modified while the service is stopped (otherwise it will overwrite the
    memory)."""
    was_active = (_win_task("is-active") if WINDOWS else subprocess.call(["systemctl", "is-active", "--quiet", "lapios"])) == 0
    if was_active:
        systemctl("stop", SERVICE)
    try:
        fn()
    finally:
        if was_active:
            systemctl("start", SERVICE)


def cmd_reset_password(args):
    need_root()
    core = load_core()
    users = core.users()
    if not users:
        print("No user exists – open the interface in your browser to create an account.")
        return
    admins = [n for n, u in users.items() if u.get("role") == "admin"]
    print("Users: " + ", ".join("%s%s" % (n, " (admin)" if n in admins else "") for n in sorted(users)))
    name = (args[0] if args else input("Username [%s]: " % (admins[0] if admins else "")).strip()) or admins[0]
    if name not in users:
        sys.exit("User not found: %s" % name)
    pw = ask_password()

    def go():
        c = load_core()
        c.config.load()
        c.set_password(name, pw)
        c.events.add("warn", "Password reset from command line", name, "security")
    with_service_stopped(go)
    print("Ready. Log in with the new password.")


def cmd_disable_2fa(args):
    need_root()
    if not args:
        sys.exit("Use: %slapios disable-2fa USERNAME" % SUDO)

    def go():
        c = load_core()
        c.config.load()
        u = c.users().get(args[0])
        if not u:
            sys.exit("User not found.")
        u.pop("totp", None)
        u.pop("totp_last", None)
        c.config.save()
        c.events.add("warn", "2FA disabled from command line", args[0], "security")
    with_service_stopped(go)
    print("Two-factor authentication is disabled.")


def cmd_create_admin(args):
    need_root()
    core = load_core()
    name = input("New administrator user name: ").strip()
    if not core.USER_RE.match(name):
        sys.exit("Invalid username (3-32 characters: letter, number, . _ - @).")
    if name in core.users():
        sys.exit("Such user already exists (use the reset-password command).")
    pw = ask_password()

    def go():
        c = load_core()
        c.config.load()
        c.create_user(name, pw, "admin")
    with_service_stopped(go)
    print("Administrator created: %s" % name)


def cmd_port(args):
    need_root()
    if not args or not args[0].isdigit() or not 1 <= int(args[0]) <= 65535:
        sys.exit("Use: %slapios port 8080" % SUDO)
    if WINDOWS:
        import json
        conf = _win_conf()
        old = str(conf.get("LAPIOS_PORT", "80"))
        conf["LAPIOS_PORT"] = int(args[0])
        with open(SERVICE_JSON, "w", encoding="utf-8") as f:
            json.dump(conf, f, indent=1)
        subprocess.call(["netsh", "advfirewall", "firewall", "delete", "rule", "name=LapiOS"], stdout=subprocess.DEVNULL)
        subprocess.call(["netsh", "advfirewall", "firewall", "add", "rule", "name=LapiOS", "dir=in", "action=allow",
                         "protocol=TCP", "localport=%s" % args[0], "profile=private,domain"], stdout=subprocess.DEVNULL)
        _win_task("restart")
        print("The LapiOS is now accessible on port %s (was: %s)." % (args[0], old))
        return
    with open(UNIT) as f:
        text = f.read()
    text = re.sub(r"Environment=LAPIOS_PORT=\d+", "Environment=LAPIOS_PORT=%s" % args[0], text)
    with open(UNIT, "w") as f:
        f.write(text)
    systemctl("daemon-reload")
    systemctl("restart", SERVICE)
    if subprocess.call(["sh", "-c", "command -v ufw >/dev/null && ufw status | grep -q 'Status: active'"]) == 0:
        subprocess.call(["ufw", "allow", "%s/tcp" % args[0]])
    print("The LapiOS is now accessible on port %s." % args[0])


def cmd_status(_args):
    if WINDOWS:
        print("LapiOS task: %s" % ("running" if _win_task("is-active") == 0 else "not running"))
    else:
        systemctl("--no-pager", "status", SERVICE)
    port = unit_env("LAPIOS_PORT", "80")
    try:
        if WINDOWS:
            import socket
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
            s.close()
        else:
            ip = subprocess.check_output(["hostname", "-I"], text=True).split()[0]
    except Exception:
        ip = "SERVER_IP"
    print("Web interface: http://%s%s" % (ip, "" if port == "80" else ":" + port))


def main():
    args = sys.argv[1:]
    if not args or args[0] in ("help", "-h", "--help"):
        print(HELP)
        return
    cmd, rest = args[0], args[1:]
    if cmd == "status":
        cmd_status(rest)
    elif cmd == "logs" and WINDOWS:
        log = os.path.join(load_core().DATA_DIR, "lapios.log")
        try:
            with open(log, encoding="utf-8", errors="replace") as f:
                print("".join(f.readlines()[-200:]), end="")
        except OSError:
            print("No log yet: %s" % log)
    elif cmd == "logs":
        os.execvp("journalctl", ["journalctl", "-u", SERVICE, "--no-pager", "-n", "200"] +
                  (["-f"] if "-f" in rest else []))
    elif cmd in ("restart", "start", "stop"):
        need_root()
        sys.exit(systemctl(cmd, SERVICE))
    elif cmd == "reset-password":
        cmd_reset_password(rest)
    elif cmd == "disable-2fa":
        cmd_disable_2fa(rest)
    elif cmd == "create-admin":
        cmd_create_admin(rest)
    elif cmd == "port":
        cmd_port(rest)
    elif cmd == "selftest":
        need_root()
        sys.exit(subprocess.call([sys.executable, os.path.join(BASE, "tests", "selftest.py")] + rest))
    elif cmd == "version":
        print(load_core().VERSION)
    elif cmd == "uninstall":
        need_root()
        if WINDOWS:
            sys.exit(subprocess.call(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                      os.path.join(BASE, "uninstall.ps1")] + rest))
        os.execvp("bash", ["bash", os.path.join(BASE, "uninstall.sh")] + rest)
    else:
        print("Unknown command: %s\n" % cmd)
        print(HELP)
        sys.exit(2)


if __name__ == "__main__":
    main()
