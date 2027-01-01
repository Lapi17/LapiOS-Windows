"""VPN traffic for an application: WireGuard connection with a Gluetun helper container. Upon activation, a
"<service>-vpn" Gluetun service is placed in the compose file, and the application uses its network mode
(network_mode: service:…). This ensures all application traffic goes through the VPN; if the VPN is down, there
is no internet (the Gluetun firewall acts as a kill switch). Web ports move to the Gluetun container and are
accessible from the local network. Original settings are preserved in the "x-kanos-vpn" section, restoring all
settings upon shutdown. WireGuard keys are stored separately in an env file readable only by root. For ProtonVPN
port forwarding (NAT-PMP), Gluetun requests the port; for Transmission, a small helper container
("<service>-vpn-port") automatically sets it as the Transmission peer port."""
import copy
import ipaddress
import os
import re
import shutil
import socket
import time

from fastapi import APIRouter, Body, Request

import core
import csettings
import dock

router = APIRouter()

GLUETUN_IMAGE = "qmcgaw/gluetun:v3"
X_KEY = "x-kanos-vpn"
DIR_NAMES = (".kanos-vpn",) + tuple(".%s-vpn" % n for n in core.OLD_NAMES)  # apps set up under the former names keep their folder
KEY_RE = re.compile(r"^[A-Za-z0-9+/]{42}[AEIMQUYcgkosw048]=$")
HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}$")
PF_RE = re.compile(r"^#\s*NAT-PMP.*=\s*on\s*$", re.I)
MAX_CONF = 64 * 1024
# these keys conflict with network_mode: service:... setting – the VPN is moved to the container or skipped
MOVE_KEYS = ("ports", "networks", "dns", "dns_search", "extra_hosts")
DROP_KEYS = ("hostname", "domainname", "mac_address", "links", "network_mode")

# Transmission: Gluetun-forwarded port (/tmp/gluetun/forwarded_port) set as peer port
PORT_SYNC_SCRIPT = """\
last=""; n=0
while true; do
  p=$$(cat /gluetun/forwarded_port 2>/dev/null)
  if [[ "$$p" =~ ^[0-9]+$$ ]] && { [[ "$$p" != "$$last" ]] || (( n % 10 == 0 )); }; then
    auth=(); [[ -n "$$USER" ]] && auth=(-n "$$USER:$$PASS")
    if transmission-remote 127.0.0.1:9091 "$${auth[@]}" -p "$$p" >/dev/null 2>&1; then
      [[ "$$p" != "$$last" ]] && echo "Transmission peer port: $$p"
      last=$$p
    fi
  fi
  n=$$((n + 1))
  if [[ -n "$$last" ]]; then sleep 60; else sleep 10; fi
done
"""


# ----------------------------------------------------------------- WireGuard configuration

def parse_wg(text):
    """WireGuard .conf (e.g., downloaded from the ProtonVPN website) processing for Gluetun."""
    text = str(text or "")
    if not text.strip():
        core.fail("Enter the WireGuard configuration (.conf file content).")
    if len(text) > MAX_CONF:
        core.fail("The configuration is too large – a WireGuard .conf file with a few lines.")
    vals, section, pf = {}, None, False
    for raw in text.splitlines():
        line = raw.strip()
        if PF_RE.match(line):
            pf = True
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().lower()
            if section == "peer" and "peer" in vals:
                core.fail("The configuration contains multiple [Peer] sections – only one server can be specified.")
            vals.setdefault(section, {})
            continue
        key, sep, val = line.partition("=")
        if not sep or section not in ("interface", "peer"):
            continue
        vals[section][key.strip().lower()] = val.strip()
    iface, peer = vals.get("interface") or {}, vals.get("peer") or {}
    out = {"port_forwarding": pf}
    for name, sec, key in (("private_key", iface, "privatekey"), ("public_key", peer, "publickey")):
        v = sec.get(key, "")
        if not KEY_RE.match(v):
            core.fail("Missing or invalid %s in the configuration." % ("PrivateKey" if key == "privatekey" else "PublicKey"))
        out[name] = v
    psk = peer.get("presharedkey", "")
    if psk and not KEY_RE.match(psk):
        core.fail("Invalid PreSharedKey in configuration.")
    out["preshared_key"] = psk
    addrs = []
    for a in iface.get("address", "").split(","):
        try:
            ip = ipaddress.ip_interface(a.strip())
        except ValueError:
            continue
        if ip.version == 4:  # The Docker network is IPv6-disabled by default – Gluetun would report an error in this case
            addrs.append(str(ip))
    if not addrs:
        core.fail("The configuration lacks an IPv4 address.")
    out["addresses"] = ",".join(addrs)
    host, _, port = peer.get("endpoint", "").rpartition(":")
    if not host or not port.isdigit() or not 1 <= int(port) <= 65535 or not HOST_RE.match(host):
        core.fail("Missing or invalid Endpoint (IPv4:port) in configuration.")
    try:
        ipaddress.IPv4Address(host)
    except ValueError:
        try:  # Gluetun accepts only IP addresses – we resolve the name now
            host = socket.getaddrinfo(host, None, socket.AF_INET)[0][4][0]
        except OSError:
            core.fail("The Endpoint URL (%s) cannot be resolved." % host)
    out["endpoint_ip"], out["endpoint_port"] = host, port
    return out


def _read_conf(request, data):
    if data.get("path"):
        import files
        p = files.apath(request, str(data["path"]))
        if not os.path.isfile(p):
            core.fail("The file was not found: %s" % p, 404)
        if os.path.getsize(p) > MAX_CONF:
            core.fail("The file is too large – a WireGuard .conf file with a few lines.")
        with open(p, encoding="utf-8", errors="replace") as f:
            return f.read()
    return data.get("config")


# compose helper functions

def names(svc):
    return svc + "-vpn", svc + "-vpn-port"


def vpn_dir(src, svc):
    base = src.get("workdir") if src.get("workdir") and os.path.isdir(src["workdir"]) else os.path.dirname(src["files"][0])
    for n in DIR_NAMES:
        if os.path.isdir(os.path.join(base, n, svc)):
            return os.path.join(base, n, svc)
    return os.path.join(base, DIR_NAMES[0], svc)


def key_dir(src, svc):
    """Folder of the env file with the WireGuard keys. Windows: apart from the state folder that is mounted into the
    containers, in the protected KanOS data folder (only the compose command, run by KanOS, reads it)."""
    if core.IS_WINDOWS:
        # Both names come from container labels, which anybody using Docker can set: never "..", never a separator
        def safe(n):
            n = re.sub(r"[^A-Za-z0-9_.-]", "_", n or "app")
            return n if n.strip(".") else "_" * len(n)
        return os.path.join(core.DATA_DIR, "vpn", safe(src.get("project")), safe(svc))
    return vpn_dir(src, svc)


def _env_value(svc, key):
    env = svc.get("environment") or {}
    if isinstance(env, dict):
        v = env.get(key)
        return "" if v is None else str(v)
    for e in env:
        k, _, v = str(e).partition("=")
        if k == key:
            return v
    return ""


def is_transmission(svc):
    return "transmission" in str(svc.get("image") or "").lower()


def _owner(data, service):
    """Which application service does it belong to (itself or the VPN / port helper container)?"""
    rec = data.get(X_KEY) or {}
    for app_svc in rec:
        if service in (app_svc,) + names(app_svc):
            return app_svc
    return None


def enable_compose(data, svc_name, src, wg, port_forwarding, tz):
    """The compose data structure modification (writing to the file and starting the call is the caller's job).
    Returns: (vpn_dir, env content)."""
    services = data.get("services") or {}
    svc = services.get(svc_name)
    if svc is None:
        core.fail("The service cannot be found in the compose file.", 404)
    if _owner(data, svc_name):
        core.fail("This application is already running through VPN (or a VPN helper container).")
    mode = str(svc.get("network_mode") or "")
    if mode and mode != "bridge":
        core.fail("The application uses a custom network mode (%s) – it cannot be routed through a VPN." % mode)
    vpn_name, port_name = names(svc_name)
    if vpn_name in services or port_name in services:
        core.fail("The service named '%s' already exists in the compose file." % vpn_name, 409)
    cname = svc.get("container_name") or svc_name
    d = vpn_dir(src, svc_name)
    record = {"dir": d, "endpoint": "%s:%s" % (wg["endpoint_ip"], wg["endpoint_port"]),
              "port_forwarding": bool(port_forwarding), "enabled": time.time(), "orig": {}}
    vpn = {"image": GLUETUN_IMAGE, "container_name": cname + "-vpn", "restart": svc.get("restart") or "unless-stopped",
           "cap_add": ["NET_ADMIN"], "devices": ["/dev/net/tun:/dev/net/tun"], "env_file": [os.path.join(key_dir(src, svc_name), "vpn.env")],
           "environment": {"TZ": tz, "VPN_SERVICE_PROVIDER": "custom", "VPN_TYPE": "wireguard",
                           "VPN_PORT_FORWARDING": "on" if port_forwarding else "off"},
           "volumes": ["%s:/tmp/gluetun" % os.path.join(d, "state")]}
    if port_forwarding:
        vpn["environment"]["VPN_PORT_FORWARDING_PROVIDER"] = "protonvpn"
    for key in MOVE_KEYS + DROP_KEYS:
        if key in svc:
            record["orig"][key] = svc.pop(key)
            if key in MOVE_KEYS:
                vpn[key] = copy.deepcopy(record["orig"][key])  # separate instance: do not use YAML reference (&id001)
    if "depends_on" in svc:
        record["orig"]["depends_on"] = svc["depends_on"]
        deps = svc["depends_on"]
        deps = dict(deps) if isinstance(deps, dict) else {k: {"condition": "service_started"} for k in deps}
    else:
        deps = {}
    deps[vpn_name] = {"condition": "service_healthy", "restart": True}
    svc["depends_on"] = deps
    svc["network_mode"] = "service:" + vpn_name
    new = {vpn_name: vpn}
    if port_forwarding and is_transmission(svc):
        record["port_sync"] = True
        new[port_name] = {"image": svc.get("image"), "container_name": cname + "-vpn-port",
                          "restart": svc.get("restart") or "unless-stopped", "network_mode": "service:" + vpn_name,
                          "depends_on": [svc_name], "entrypoint": ["/bin/bash", "-c"], "command": [PORT_SYNC_SCRIPT],
                          "environment": {"USER": _env_value(svc, "USER"), "PASS": _env_value(svc, "PASS")},
                          "volumes": ["%s:/gluetun:ro" % os.path.join(d, "state")]}
    # services are directly written to the file after the application
    ordered = {}
    for k, v in services.items():
        ordered[k] = v
        if k == svc_name:
            ordered.update(new)
    data["services"] = ordered
    data.setdefault(X_KEY, {})
    if data[X_KEY] is None:
        data[X_KEY] = {}
    data[X_KEY][svc_name] = record
    env = ["# KanOS VPN – WireGuard keys (%s)" % svc_name,
           "WIREGUARD_PRIVATE_KEY=" + wg["private_key"], "WIREGUARD_PUBLIC_KEY=" + wg["public_key"],
           "WIREGUARD_ENDPOINT_IP=" + wg["endpoint_ip"], "WIREGUARD_ENDPOINT_PORT=" + wg["endpoint_port"],
           "WIREGUARD_ADDRESSES=" + wg["addresses"]]
    if wg.get("preshared_key"):
        env.append("WIREGUARD_PRESHARED_KEY=" + wg["preshared_key"])
    return d, "\n".join(env) + "\n"


def disable_compose(data, svc_name):
    """Restore the original settings. Returns the VPN folder path."""
    rec = (data.get(X_KEY) or {}).get(svc_name)
    if not rec:
        core.fail("This application does not run through VPN.")
    services = data["services"]
    svc = services[svc_name]
    vpn_name, port_name = names(svc_name)
    svc.pop("network_mode", None)
    svc.pop("depends_on", None)
    for key, val in (rec.get("orig") or {}).items():
        svc[key] = val
    services.pop(vpn_name, None)
    services.pop(port_name, None)
    data[X_KEY].pop(svc_name, None)
    if not data[X_KEY]:
        data.pop(X_KEY)
    return rec.get("dir")


# endpoints

def _context(cid):
    dock.check_id(cid)
    cur = csettings.read_settings(cid)
    src = cur["source"]
    if src["type"] != "compose":
        core.fail("VPN can only be configured for the Compose app (e.g., the app installed from the app store).")
    path, data = csettings._service_file(src)
    for old in core.OLD_NAMES:  # set up under the former name of the project
        if "x-%s-vpn" % old in data:
            val = data.pop("x-%s-vpn" % old)
            data.setdefault(X_KEY, val)
    return cur, src, path, data


def _dump(data):
    yaml = csettings._yaml()

    class Dumper(yaml.SafeDumper):
        def ignore_aliases(self, _data):
            return True

    def text(dumper, value):  # multi-line text (the port synchronization script) readable in a block
        return dumper.represent_scalar("tag:yaml.org,2002:str", value, style="|" if "\n" in value else None)

    Dumper.add_representer(str, text)
    return yaml.dump(data, Dumper=Dumper, sort_keys=False, allow_unicode=True, default_flow_style=False, width=4096)


def _read_file(p):
    try:
        with open(p, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _container(name):
    try:
        return dock.api().inspect_container(name)
    except Exception:
        return None


@router.get("/api/vpn/{cid}")
def vpn_status(cid: str):
    cur, src, _path, data = _context(cid)
    svc = _owner(data, src["service"]) or src["service"]
    rec = (data.get(X_KEY) or {}).get(svc)
    out = {"service": svc, "helper": svc != src["service"], "enabled": bool(rec), "image": GLUETUN_IMAGE,
           "transmission": is_transmission((data.get("services") or {}).get(svc) or {})}
    if not rec:
        return out
    vpn_name, port_name = names(svc)
    services = data.get("services") or {}
    vc = _container((services.get(vpn_name) or {}).get("container_name") or vpn_name)
    state = (vc or {}).get("State") or {}
    state_dir = os.path.join(rec.get("dir") or "", "state")
    out.update({"endpoint": rec.get("endpoint"), "port_forwarding": rec.get("port_forwarding"),
                "port_sync": bool(rec.get("port_sync")), "since": rec.get("enabled"),
                "container": (vc or {}).get("Name", "").lstrip("/") or None, "running": bool(state.get("Running")),
                "health": (state.get("Health") or {}).get("Status"),
                "public_ip": _read_file(os.path.join(state_dir, "ip")) or None,
                "forwarded_port": _read_file(os.path.join(state_dir, "forwarded_port")) or None})
    return out


def _run_steps(job, base, cwd, env, steps):
    for args in steps:
        if core.stream_command(job, base + args, cwd=cwd, env=env) != 0:
            return False
    return True


def _rm(names_):
    for n in names_:
        try:
            dock.api().remove_container(n, force=True)
        except Exception:
            pass


def _wait_healthy(name, job, seconds=120):
    deadline = time.time() + seconds
    status = None
    while time.time() < deadline:
        time.sleep(2)
        st = ((_container(name) or {}).get("State") or {})
        status = (st.get("Health") or {}).get("Status")
        if status == "healthy":
            return True
        if st.get("Status") in ("exited", "dead"):
            break
    job.log("The VPN connection failed (status: %s)." % (status or "not running"))
    try:
        logs = dock.api().logs(name, tail=40).decode("utf-8", "replace")
        job.log("--- VPN log ---")
        job.log("\n".join(l for l in core.strip_ansi(logs).splitlines() if "key" not in l.lower()))
    except Exception:
        pass
    return False


def _apply(cur, src, path, text, title, before, after, cleanup=None, pull=()):
    """Replace Compose file with a backup and verification, then restart; if error, revert. before: remove old
    containers before startup (to avoid port conflicts); after(job): verify after startup (False → revert);
    pull: preload services."""
    env = csettings.compose_env()
    base, cwd = csettings._compose_base(src)
    backup = path + ".kanos.bak"
    shutil.copy2(path, backup)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    code, out, err = core.run(base + ["config", "-q"], timeout=60, cwd=cwd, env=env)
    if code != 0:
        shutil.copy2(backup, path)
        if cleanup:
            cleanup(False)
        core.fail("The modified compose file is invalid, backup not created: \n" + core.strip_ansi((err or out).strip())[:800])

    def work(job):
        job.log("Compose file: %s (backup: %s)" % (path, backup))
        # download failed even before the old containers were shut down – if it fails, nothing changes
        if pull and not _run_steps(job, base, cwd, env, [["pull"] + list(pull)]):
            shutil.copy2(backup, path)
            if cleanup:
                cleanup(False)
            raise RuntimeError("VPN image download failed – nothing changed.")
        _rm(before)
        ok = _run_steps(job, base, cwd, env, [["up", "-d"]]) and after(job)
        if not ok:
            job.log("Error – restoring previous settings…")
            shutil.copy2(backup, path)
            _rm(before)
            _run_steps(job, base, cwd, env, [["up", "-d"]])
            if cleanup:
                cleanup(False)
            raise RuntimeError("The modification failed, the previous state has been restored.")
        if cleanup:
            cleanup(True)
        import firewall
        firewall.sync_ports_later(src["project"], delay=5)

    return core.jobs.start(title, work, kind="docker")


@router.post("/api/vpn/{cid}/enable")
def vpn_enable(cid: str, request: Request, data: dict = Body(...)):
    cur, src, path, compose = _context(cid)
    svc = src["service"]
    wg = parse_wg(_read_conf(request, data))
    pf = wg["port_forwarding"] if data.get("port_forwarding") is None else bool(data.get("port_forwarding"))
    d, env_text = enable_compose(compose, svc, src, wg, pf, core.local_timezone())
    vpn_name, port_name = names(svc)
    services = compose["services"]
    vpn_cname = services[vpn_name]["container_name"]
    os.makedirs(os.path.join(d, "state"), mode=0o700, exist_ok=True)
    os.chmod(os.path.dirname(d), 0o700)
    kd = key_dir(src, svc)
    os.makedirs(kd, mode=0o700, exist_ok=True)
    env_path = os.path.join(kd, "vpn.env")
    fd = os.open(env_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(env_text)

    def cleanup(ok):
        if not ok:
            shutil.rmtree(d, ignore_errors=True)
            shutil.rmtree(kd, ignore_errors=True)

    def after(job):
        if not _wait_healthy(vpn_cname, job):
            return False
        ip = _read_file(os.path.join(d, "state", "ip"))
        job.log("VPN connection is up%s." % (" – public IP: " + ip if ip else ""))
        if pf:
            for _ in range(15):
                port = _read_file(os.path.join(d, "state", "forwarded_port"))
                if port:
                    job.log("Forwarded port: %s%s" % (port, " (Transmission gets it automatically)"
                                                            if port_name in services else ""))
                    break
                time.sleep(2)
            else:
                job.log("Warning: port forwarding is not yet responding (VPN still works).")
        core.events.add("ok", "VPN enabled", cur["name"], "docker")
        return True

    job = _apply(cur, src, path, _dump(compose), "VPN enabled: %s" % cur["name"], [cur["name"]], after, cleanup,
                 pull=[vpn_name])
    return {"job": job.id}


@router.post("/api/vpn/{cid}/disable")
def vpn_disable(cid: str, data: dict = Body(None)):
    cur, src, path, compose = _context(cid)
    svc = _owner(compose, src["service"]) or src["service"]
    vpn_name, port_name = names(svc)
    services = compose.get("services") or {}
    helpers = [(services.get(n) or {}).get("container_name") or n for n in (vpn_name, port_name) if n in services]
    app_cname = (services.get(svc) or {}).get("container_name") or svc
    d = disable_compose(compose, svc)

    def after(job):
        c = _container(app_cname)
        if not ((c or {}).get("State") or {}).get("Running"):
            job.log("The application failed to start without VPN.")
            return False
        core.events.add("ok", "VPN disabled", app_cname, "docker")
        job.log("Ready – the application runs without VPN.")
        return True

    def cleanup(ok):
        if ok and d and os.path.basename(os.path.dirname(d)) in DIR_NAMES:
            shutil.rmtree(d, ignore_errors=True)
            shutil.rmtree(key_dir(src, svc), ignore_errors=True)

    job = _apply(cur, src, path, _dump(compose), "VPN disabled: %s" % app_cname, helpers + [app_cname], after, cleanup)
    return {"job": job.id}
