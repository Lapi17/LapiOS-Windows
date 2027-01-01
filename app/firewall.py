"""Firewall (UFW) management."""
import re
import threading

from fastapi import APIRouter, Body

import core

router = APIRouter()

PORT_RE = re.compile(r"^\d{1,5}(:\d{1,5})?$")
SRC_RE = re.compile(r"^[0-9A-Fa-f:.]+(/\d{1,3})?$")
RULE_RE = re.compile(r"^\[\s*(\d+)\]\s+(.+?)\s{2,}(ALLOW|DENY|REJECT|LIMIT)(?:\s+(IN|OUT|FWD))?\s+(.+?)(?:\s+#\s*(.*))?$")


def parse_status(numbered, verbose):
    rules = []
    for line in numbered.splitlines():
        m = RULE_RE.match(line.strip())
        if not m:
            continue
        num, to, action, direction, src, comment = m.groups()
        rules.append({"num": int(num), "to": to.strip(), "action": action, "direction": direction or "IN",
                      "from": src.strip(), "comment": (comment or "").strip(), "v6": "(v6)" in to})
    active = "Status: active" in verbose or "Status: active" in numbered
    defaults = {}
    m = re.search(r"Default:\s*(\w+)\s*\(incoming\),\s*(\w+)\s*\(outgoing\)", verbose)
    if m:
        defaults = {"incoming": m.group(1), "outgoing": m.group(2)}
    return {"active": active, "rules": rules, "defaults": defaults}


def _ufw(args, timeout=30):
    code, out, err = core.run(["ufw"] + args, timeout=timeout)
    if code != 0:
        core.fail((err or out).strip() or "The ufw command failed.")
    return out


APP_PORT_RE = re.compile(r"^\d{1,5}(/(tcp|udp))?$")


def ufw_active():
    if not core.which("ufw"):
        return False
    code, out, _ = core.run(["ufw", "status"], timeout=15)
    return code == 0 and "Status: active" in out


# ----------------------------------------------------------------- Windows Defender Firewall
# Docker Desktop installed for one user has no firewall rule, so the applications would only be reachable on the machine
# itself. Every published port gets its own rule, on private and domain networks only (like the KanOS interface).

WIN_RULE = "KanOS app: %s %s"
WIN_RULES_OLD = ("LapiOS app: %s %s",)  # rules made under the former name
_win_lock = threading.Lock()


def _win_rules():
    return core.config.data.setdefault("win_firewall", {})


def _win_open(tag, ports):
    if not core.is_root():
        return []
    out = []
    with _win_lock:
        have = _win_rules().get(tag, [])
        for p in ports:
            p = str(p) if "/" in str(p) else "%s/tcp" % p
            if p in have or not APP_PORT_RE.match(p):
                continue
            num, proto = p.split("/")
            rule = "name=" + WIN_RULE % (tag, p)
            core.run(["netsh", "advfirewall", "firewall", "delete", "rule", rule], timeout=30)
            code, o, e = core.run(["netsh", "advfirewall", "firewall", "add", "rule", rule, "dir=in", "action=allow",
                                   "protocol=" + proto.upper(), "localport=" + num, "profile=private,domain"], timeout=30)
            if code == 0:
                have = have + [p]
                out.append("Firewall: %s opened (%s)" % (p, tag))
            else:
                out.append("Firewall error (%s) : %s" % (p, (e or o).strip()))
        if have != _win_rules().get(tag, []):
            with core.config.lock:
                _win_rules()[tag] = have
                core.config.save()
    return out


def _win_close(tag):
    if not core.is_root():
        return []
    with _win_lock:
        ports = _win_rules().get(tag) or []
        for p in ports:
            for rule in (WIN_RULE,) + WIN_RULES_OLD:
                core.run(["netsh", "advfirewall", "firewall", "delete", "rule", "name=" + rule % (tag, p)], timeout=30)
        if ports:
            with core.config.lock:
                _win_rules().pop(tag, None)
                core.config.save()
    return ["Firewall: %d rule deleted" % len(ports)] if ports else []


def _win_sync(project):
    import dock
    out = []
    for c in dock.list_containers():
        if c["state"] != "running" or (project and c["project"] != project):
            continue
        tag = c["project"] or c["name"]
        if not tag.startswith(("kanos-selftest", "kanosselftest")):
            out += _win_open(tag, ["%d/%s" % (p["host"], p["proto"]) for p in c["ports"]
                                   if p["proto"] in ("tcp", "udp") and p.get("public", True)])
    if out:
        core.events.add("info", "Firewall: ports open", "\n".join(out), "security")
    return out


def open_app_ports(name, ports):
    """Host network application ports for use by network applications (Docker does not open these on UFW)."""
    if core.IS_WINDOWS:
        return _win_open(name, ports)
    if not ufw_active():
        return []
    out = []
    for p in ports:
        if not APP_PORT_RE.match(str(p)):
            continue
        code, o, e = core.run(["ufw", "allow", str(p), "comment", "KanOS: %s" % name], timeout=30)
        out.append("Firewall: %s open" % p if code == 0 else "Firewall error (%s) : %s" % (p, (e or o).strip()))
    return out


def close_app_ports(name):
    if core.IS_WINDOWS:
        return _win_close(name)
    if not ufw_active():
        return []
    code, numbered, _ = core.run(["ufw", "status", "numbered"], timeout=20)
    tags = tuple("%s: %s" % (n, name) for n in ("KanOS", "LapiOS", "NovaOS"))
    nums = sorted((r["num"] for r in parse_status(numbered, "")["rules"] if r["comment"] in tags), reverse=True)
    for n in nums:  # Descending order to prevent sequence numbers from skipping
        core.run(["ufw", "--force", "delete", str(n)], timeout=30)
    return ["Firewall: %d rule deleted" % len(nums)] if nums else []


def _container_ports(api, cid):
    """Container external accessible ports: published ports, monitored ports on the host network."""
    import socket
    import psutil
    d = api.inspect_container(cid)
    if not (d.get("State") or {}).get("Running"):
        return set(), d
    hc = d.get("HostConfig") or {}
    ports = set()
    if hc.get("NetworkMode") == "host":
        try:
            top = api.top(cid)
            idx = top["Titles"].index("PID")
            pids = {int(p[idx]) for p in top["Processes"] or []}
        except Exception:
            pids = set()
        try:
            conns = psutil.net_connections(kind="inet")
        except Exception:
            conns = []
        for c in conns:
            if c.pid not in pids or not c.laddr:
                continue
            ip = c.laddr.ip
            if ip.startswith("127.") or ip == "::1":
                continue
            if c.type == socket.SOCK_STREAM and c.status == psutil.CONN_LISTEN:
                ports.add("%d/tcp" % c.laddr.port)
            elif c.type == socket.SOCK_DGRAM and c.laddr.port < 32768:  # high UDP port outgoing (temporary) sockets
                ports.add("%d/udp" % c.laddr.port)
    else:
        for key, binds in (hc.get("PortBindings") or {}).items():
            num, _, proto = key.partition("/")
            for b in binds or []:
                hp = str(b.get("HostPort") or "").split("-")[0]
                if hp.isdigit() and (b.get("HostIp") or "") not in ("127.0.0.1", "::1"):
                    ports.add("%s/%s" % (hp, proto or "tcp"))
    return ports, d


def sync_ports(project=None):
    """All running container ports will be opened on the UFW if the firewall is active (excluding already permitted
    ones)."""
    if core.IS_WINDOWS:
        return _win_sync(project)
    if not ufw_active():
        return []
    import dock
    c = dock.client(required=False)
    if not c:
        return []
    api = c.api
    code, numbered, _ = core.run(["ufw", "status", "numbered"], timeout=20)
    allowed = set()
    for r in parse_status(numbered, "")["rules"]:
        if r["action"] in ("ALLOW", "LIMIT") and r["from"].replace(" (v6)", "").strip() == "Anywhere":
            allowed.add(r["to"].replace(" (v6)", "").strip())
    out = []
    for cont in api.containers(filters={"status": "running"}):
        labels = cont.get("Labels") or {}
        proj = labels.get("com.docker.compose.project")
        if project and proj != project:
            continue
        tag = proj or (cont.get("Names") or ["?"])[0].lstrip("/")
        if tag.startswith(("kanos-selftest", "kanosselftest")):
            continue  # self-checks temporary containers
        try:
            ports, _d = _container_ports(api, cont["Id"])
        except Exception:
            continue
        for p in sorted(ports):
            num = p.split("/")[0]
            if p in allowed or num in allowed:
                continue
            code, o, e = core.run(["ufw", "allow", p, "comment", "KanOS: %s" % tag], timeout=30)
            if code == 0:
                allowed.add(p)
                out.append("Firewall: %s opened (%s)" % (p, tag))
            else:
                out.append("Firewall error (%s) : %s" % (p, (e or o).strip()))
    if out:
        core.events.add("info", "Firewall: ports open", "\n".join(out), "security")
    return out


def sync_ports_later(project=None, delay=8):
    """After startup, the host's network apps need time to start and monitor – running in the background, deferred."""
    import time

    def run():
        for wait in (delay, 25):
            time.sleep(wait)
            try:
                sync_ports(project)
            except Exception as e:  # noqa
                core.events.add("warn", "Firewall synchronization failed", str(e), "security")
    threading.Thread(target=run, daemon=True).start()


@router.post("/api/firewall/sync")
def sync_endpoint():
    if not core.which("ufw"):
        core.fail("The UFW is not installed.")
    if not ufw_active():
        return {"opened": [], "message": "The firewall is disabled – all ports are accessible."}
    return {"opened": sync_ports()}


@router.get("/api/firewall")
def status():
    if not core.which("ufw"):
        return {"installed": False}
    code, numbered, _ = core.run(["ufw", "status", "numbered"], timeout=20)
    code, verbose, _ = core.run(["ufw", "status", "verbose"], timeout=20)
    out = parse_status(numbered, verbose)
    out["installed"] = True
    out["ssh_port"] = _ssh_port()
    return out


def _ssh_port():
    try:
        import psutil
        for c in psutil.net_connections(kind="tcp"):
            if c.status == psutil.CONN_LISTEN and c.pid:
                try:
                    if psutil.Process(c.pid).name() == "sshd":
                        return c.laddr.port
                except Exception:
                    continue
    except Exception:
        pass
    return 22


@router.post("/api/firewall/install")
def install():
    if core.which("apt-get"):
        cmd = "apt-get update -qq && apt-get install -y ufw"
    elif core.which("dnf"):
        cmd = "dnf install -y ufw"
    elif core.which("pacman"):
        cmd = "pacman -S --noconfirm ufw"
    else:
        core.fail("Unsupported package manager not found.")
    job = core.jobs.command("Firewall (UFW) installation", ["sh", "-c", cmd], kind="system")
    return {"job": job.id}


@router.post("/api/firewall/enable")
def enable():
    import os
    port = os.environ.get("KANOS_PORT", "80")
    # Firewall protection: SSH and KanOS port always remain open.
    _ufw(["allow", "%d/tcp" % _ssh_port(), "comment", "SSH (KanOS)"])
    _ufw(["allow", "%s/tcp" % port, "comment", "KanOS"])
    _ufw(["--force", "enable"])
    core.events.add("info", "Firewall enabled", "", "security")
    return {"ok": True}


@router.post("/api/firewall/disable")
def disable():
    _ufw(["disable"])
    core.events.add("warn", "Firewall disabled", "", "security")
    return {"ok": True}


@router.post("/api/firewall/rules")
def add_rule(data: dict = Body(...)):
    port = str(data.get("port", "")).strip()
    proto = data.get("proto", "tcp")
    action = data.get("action", "allow")
    src = str(data.get("from") or "").strip()
    comment = re.sub(r"Invalid input.", "", str(data.get("comment") or ""))[:60]
    if not PORT_RE.match(port) or not all(1 <= int(p) <= 65535 for p in port.split(":")):
        core.fail("Invalid port (e.g. 8080 or 6000:6010).")
    if ":" in port and proto == "any":
        core.fail("Port range: select protocol (TCP or UDP).")
    if proto not in ("tcp", "udp", "any"):
        core.fail("Invalid protocol.")
    if action not in ("allow", "deny", "limit"):
        core.fail("Invalid operation.")
    if src and src.lower() not in ("any", "anywhere") and not SRC_RE.match(src):
        core.fail("Invalid source (IP address or subnet, e.g. 192.168.1.0/24).")
    args = [action]
    if proto != "any":
        args += ["proto", proto]
    args += ["from", src if src and src.lower() not in ("anywhere",) else "any", "to", "any", "port", port]
    if comment:
        args += ["comment", comment]
    _ufw(args)
    return {"ok": True}


@router.post("/api/firewall/rules/delete")
def delete_rule(data: dict = Body(...)):
    try:
        num = int(data.get("num"))
    except (TypeError, ValueError):
        core.fail("Invalid rule.")
    _ufw(["--force", "delete", str(num)])
    return {"ok": True}
