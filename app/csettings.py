"""Edit container settings (similar to the "Settings" window in CasaOS). For containers created with Compose
(LapiOS, CasaOS, manual compose), modify the Compose file service with a backup, verification, and rollback in
case of error. For standalone (docker run) containers, recreate them while preserving the existing
configuration; if the new one fails to start, revert to the old one."""
import copy
import json
import os
import re
import shutil
import time

from fastapi import APIRouter, Body

import core
import dock

router = APIRouter()

MB = 1024 * 1024
IMAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:-]{0,250}$")
TAG_RE = re.compile(r"^([A-Za-z0-9_][A-Za-z0-9_.-]{0,127}|@sha256:[a-f0-9]{64})$")
ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,127}$")
VOL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
CAP_RE = re.compile(r"^[A-Z_]{2,40}$")
NET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
ANON_VOL_RE = re.compile(r"^[0-9a-f]{64}$")
RESTARTS = ("no", "always", "unless-stopped", "on-failure")
# NVIDIA GPU for the container (video encoding/decoding, CUDA) – equivalent to Docker "--gpus all
GPU_CAPS = ["gpu", "compute", "video", "utility"]


def nvidia_available():
    """Is NVIDIA driver and Container Toolkit, or is a GPU available for a container?"""
    if core.IS_WINDOWS:  # Docker Desktop (WSL 2) contains the container toolkit
        return core.which("nvidia-smi") is not None
    return bool(core.which("nvidia-smi") and (core.which("nvidia-container-runtime-hook") or core.which("nvidia-ctk")))


def _is_gpu_request(r):
    caps = [c for group in (r.get("Capabilities") or r.get("capabilities") or []) for c in
            (group if isinstance(group, list) else [group])]
    return (r.get("Driver") or r.get("driver")) == "nvidia" or "gpu" in caps


def has_gpu(hc):
    return hc.get("Runtime") == "nvidia" or any(_is_gpu_request(r) for r in hc.get("DeviceRequests") or [])


# Help

WIN_ABS_RE = re.compile(r"^[A-Za-z]:[\\/]")
WIN_VM_RE = re.compile(r"^(?:/run/desktop/mnt/host|/host_mnt|/mnt/host)/([A-Za-z])(/.*)?$")


def is_host_path(p):
    """A folder of the host (not a volume name); on Windows also C:/..."""
    return p.startswith("/") or bool(core.IS_WINDOWS and WIN_ABS_RE.match(p))


def show_host_path(p):
    """Docker Desktop may name a Windows folder by its place inside its virtual machine."""
    if not core.IS_WINDOWS or not p:
        return p
    m = WIN_VM_RE.match(p)
    if m:
        return m.group(1).upper() + ":" + (m.group(2) or "/")
    return p.replace("\\", "/") if WIN_ABS_RE.match(p) else p


def split_image(ref):
    ref = ref or ""
    if "@" in ref:
        name, digest = ref.split("@", 1)
        return name, "@" + digest
    last = ref.rsplit("/", 1)[-1]
    if ":" in last:
        name, tag = ref.rsplit(":", 1)
        return name, tag
    return ref, "latest"


def join_image(name, tag):
    if tag.startswith("@"):
        return name + tag
    return "%s:%s" % (name, tag or "latest")


def _yaml():
    try:
        import yaml
        return yaml
    except ImportError:
        core.fail("The PyYAML package is missing – rerun the LapiOS installer.", 500)


def compose_env():
    """The CasaOS compose files can use the $PUID/$PGID/$TZ variables – we always provide them."""
    uid, gid = core.first_user_ids()
    env = {"PUID": str(uid), "PGID": str(gid), "TZ": core.local_timezone()}
    for k, v in env.items():
        os.environ.setdefault(k, v)
    return env


def compose_source(d):
    labels = (d.get("Config") or {}).get("Labels") or {}
    project = labels.get("com.docker.compose.project")
    service = labels.get("com.docker.compose.service")
    files = [f for f in (labels.get("com.docker.compose.project.config_files") or "").split(",") if f]
    if project and service and files and all(os.path.isfile(f) for f in files):
        return {"type": "compose", "project": project, "service": service, "files": files,
                "workdir": labels.get("com.docker.compose.project.working_dir")}
    return {"type": "standalone"}


_cmeta_cache = {}


def casaos_meta(path):
    """The CasaOS stores the app name, icon, and web port within the "x-casaos" section of the compose file."""
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return {}
    hit = _cmeta_cache.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    meta = {}
    try:
        import yaml
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        x = data.get("x-casaos") or {}
        title = x.get("title")
        if isinstance(title, dict):
            title = title.get("hu_hu") or title.get("en_us") or next(iter(title.values()), None)
        port = str(x.get("port_map") or x.get("webui_port") or "").strip()
        meta = {"title": title if isinstance(title, str) else None, "icon": x.get("icon"),
                "port": int(port) if port.isdigit() else None, "path": x.get("index") or "/",
                "scheme": x.get("scheme") or "http", "main": x.get("main")}
    except Exception:
        meta = {}
    _cmeta_cache[path] = (mtime, meta)
    return meta


def container_meta(name, labels=None, ports=None):
    """Display data (title, icon, web address) – LapiOS settings > CasaOS data > default."""
    labels = labels or {}
    project = labels.get("com.docker.compose.project")
    out = {"title": name, "icon": "", "port": None, "path": "/", "scheme": "http"}
    files = [f for f in (labels.get("com.docker.compose.project.config_files") or "").split(",") if f]
    if files:
        cm = casaos_meta(files[0])
        out.update({k: v for k, v in cm.items() if v and k != "main"})
    if project:
        d = os.path.join(core.APPS_DIR, project)
        if dock.find_compose(d):
            m = dock.read_meta(d)
            out.update({k: m[k] for k in ("title", "icon", "port", "path", "scheme") if m.get(k)})
    saved = (core.config.data.get("container_meta") or {}).get(name) or {}
    out.update({k: v for k, v in saved.items() if v not in (None, "")})
    if not out["port"] and ports:
        tcp = [p["host"] for p in ports if p.get("proto") == "tcp"]
        out["port"] = tcp[0] if tcp else None
    return out


# reading

def _image_defaults(image_id):
    try:
        img = dock.api().inspect_image(image_id)
        c = img.get("Config") or {}
        return set(c.get("Env") or []), c.get("Cmd")
    except Exception:
        return set(), None


def read_settings(cid):
    try:
        d = dock.api().inspect_container(cid)
    except Exception as e:
        dock.docker_error(e)
    cfg, hc = d.get("Config") or {}, d.get("HostConfig") or {}
    img_env, img_cmd = _image_defaults(d.get("Image"))
    name = d.get("Name", "").lstrip("/")
    image, tag = split_image(cfg.get("Image"))
    env = []
    for e in cfg.get("Env") or []:
        if e in img_env:
            continue
        k, _, v = e.partition("=")
        env.append({"key": k, "value": v})
    raw_ports = {}
    for cport, binds in (hc.get("PortBindings") or {}).items():
        num, _, proto = cport.partition("/")
        for b in binds or []:
            key = (str(b.get("HostPort") or ""), num)
            raw_ports.setdefault(key, set()).add(proto or "tcp")
    ports = [{"host": h, "container": c, "proto": "both" if len(p) > 1 else p.pop()} for (h, c), p in raw_ports.items()]
    ports.sort(key=lambda p: (int(p["container"]) if p["container"].isdigit() else 0))
    volumes = []
    for m in d.get("Mounts") or []:
        if m.get("Type") == "bind":
            volumes.append({"host": show_host_path(m.get("Source")), "container": m.get("Destination"), "ro": not m.get("RW", True)})
        elif m.get("Type") == "volume":
            volumes.append({"host": m.get("Name"), "container": m.get("Destination"), "ro": not m.get("RW", True),
                            "anonymous": bool(ANON_VOL_RE.match(m.get("Name") or ""))})
    devices = [{"host": x.get("PathOnHost"), "container": x.get("PathInContainer")} for x in hc.get("Devices") or []]
    cmd = cfg.get("Cmd") if cfg.get("Cmd") != img_cmd else None
    src = compose_source(d)
    pub = [{"host": int(p["host"]), "proto": "tcp" if p["proto"] in ("tcp", "both") else "udp"} for p in ports if p["host"].isdigit()]
    meta = container_meta(name, cfg.get("Labels") or {}, pub)
    try:
        nets = sorted(n["Name"] for n in dock.api().networks())
    except Exception:
        nets = ["bridge", "host"]
    import psutil
    return {
        "id": d["Id"], "name": name, "image": image, "tag": tag, "network": hc.get("NetworkMode") or "bridge",
        "ports": ports, "volumes": volumes, "env": env, "devices": devices, "command": cmd or [],
        "privileged": bool(hc.get("Privileged")), "memory_mb": int((hc.get("Memory") or 0) // MB),
        "cpu_shares": int(hc.get("CpuShares") or 0), "restart": (hc.get("RestartPolicy") or {}).get("Name") or "no",
        "cap_add": hc.get("CapAdd") or [], "meta": meta, "source": src, "networks": nets,
        "gpu": has_gpu(hc), "gpu_available": nvidia_available(),
        "mem_total_mb": int(psutil.virtual_memory().total // MB), "running": bool((d.get("State") or {}).get("Running")),
    }


@router.get("/api/docker/containers/{cid}/settings")
def get_settings(cid: str):
    dock.check_id(cid)
    return read_settings(cid)


# ----------------------------------------------------------------- verification

def _port(v, what):
    s = str(v).strip()
    if not s.isdigit() or not 1 <= int(s) <= 65535:
        core.fail("Invalid %s port: %s" % (what, v))
    return s


def _abs(p, what):
    p = str(p or "").strip()
    if not p.startswith("/") or "\n" in p or ":" in p:
        core.fail("Invalid %s path: %s (absolute, without colon)" % (what, p))
    return p.rstrip("/") or "/"


def clean_spec(s, current):
    out = {}
    image = str(s.get("image", "")).strip()
    tag = str(s.get("tag", "") or "latest").strip()
    if not IMAGE_RE.match(image):
        core.fail("Invalid Docker image file name.")
    if not TAG_RE.match(tag):
        core.fail("Invalid tag.")
    out["image"], out["tag"] = image, tag
    name = str(s.get("name", "")).strip()
    if not dock.ID_RE.match(name):
        core.fail("Invalid container name (letters, numbers, . _ -).")
    out["name"] = name
    net = str(s.get("network", "") or current["network"]).strip()
    if not NET_RE.match(net):
        core.fail("Invalid network.")
    out["network"] = net
    ports, seen = [], set()
    for p in s.get("ports") or []:
        if not str(p.get("host", "")).strip() and not str(p.get("container", "")).strip():
            continue
        # empty host port = Docker chooses a random free port
        h = _port(p.get("host"), "host") if str(p.get("host", "")).strip() else ""
        c = _port(p.get("container"), "container")
        proto = p.get("proto") or "tcp"
        if proto not in ("tcp", "udp", "both"):
            core.fail("Invalid protocol.")
        for pr in (("tcp", "udp") if proto == "both" else (proto,)):
            if h and (h, pr) in seen:
                core.fail("The %s/%s host port appears twice." % (h, pr))
            seen.add((h, pr))
        ports.append({"host": h, "container": c, "proto": proto})
    out["ports"] = ports
    vols = []
    for v in s.get("volumes") or []:
        host = str(v.get("host", "")).strip()
        cont = str(v.get("container", "")).strip()
        if not host and not cont:
            continue
        if core.IS_WINDOWS and WIN_ABS_RE.match(host):
            host = host.replace("\\", "/")
            if any(c in host[2:] for c in ':\n"*?<>|') or "/../" in host + "/":
                core.fail("Invalid %s path: %s (absolute, without colon)" % ("host", host))
            host = host.rstrip("/") if len(host) > 3 else host
        elif host.startswith("/"):
            host = _abs(host, "host")
        elif not VOL_NAME_RE.match(host):
            core.fail("Invalid volume: %s (absolute path or volume name)" % host)
        vols.append({"host": host, "container": _abs(cont, "container"), "ro": bool(v.get("ro"))})
    out["volumes"] = vols
    env, keys = [], set()
    for e in s.get("env") or []:
        k = str(e.get("key", "")).strip()
        if not k:
            continue
        if not ENV_KEY_RE.match(k) or k in keys:
            core.fail("Invalid or duplicate environment variable: %s" % k)
        val = str(e.get("value", ""))
        if "\x00" in val:
            core.fail("The %s value contains invalid characters." % k)
        keys.add(k)
        env.append({"key": k, "value": val})
    out["env"] = env
    devs = []
    for dv in s.get("devices") or []:
        if not str(dv.get("host", "")).strip():
            continue
        h = _abs(dv.get("host"), "device")
        devs.append({"host": h, "container": _abs(dv.get("container") or h, "device")})
    out["devices"] = devs
    cmd = s.get("command") or []
    if isinstance(cmd, str):
        cmd = [cmd]
    if not isinstance(cmd, list) or any(not isinstance(x, str) or "\x00" in x for x in cmd):
        core.fail("Invalid command.")
    out["command"] = [x for x in cmd if x != ""]
    out["privileged"] = bool(s.get("privileged"))
    try:
        mem = int(s.get("memory_mb") or 0)
        cpu = int(s.get("cpu_shares") or 0)
    except (TypeError, ValueError):
        core.fail("Invalid resource value.")
    if mem and mem < 6:
        core.fail("The memory limit must be at least 6 MB (0 = unlimited).")
    if cpu and not 2 <= cpu <= 262144:
        core.fail("Invalid CPU weight.")
    out["memory_mb"], out["cpu_shares"] = mem, cpu
    restart = s.get("restart") or "unless-stopped"
    if restart not in RESTARTS:
        core.fail("Invalid restart mode.")
    out["restart"] = restart
    caps = [c.strip().upper() for c in (s.get("cap_add") or []) if str(c).strip()]
    if any(not CAP_RE.match(c) for c in caps):
        core.fail("Invalid capability (cap-add), e.g., NET_ADMIN")
    out["cap_add"] = caps
    out["gpu"] = bool(s.get("gpu", current.get("gpu", False)))
    if out["gpu"] and not current.get("gpu") and not nvidia_available():
        core.fail("The GPU cannot be assigned to the container: no NVIDIA driver or NVIDIA Container Toolkit is installed.")
    meta = s.get("meta") or {}
    port = str(meta.get("port") or "").strip()
    scheme = meta.get("scheme") if meta.get("scheme") in ("http", "https") else "http"
    path = str(meta.get("path") or "/").strip() or "/"
    if not path.startswith("/") or any(c in path for c in "\"'<> \n"):
        core.fail("Invalid web route.")
    icon = str(meta.get("icon") or "").strip()
    if icon and not (re.match(r"^https?://[^\s\"'<>]+$", icon) or re.match(r"^[a-z0-9-]{1,60}$", icon)):
        core.fail("The icon should be an image URL (https://…) or icon name.")
    out["meta"] = {"title": str(meta.get("title") or name).strip()[:60], "icon": icon,
                   "port": int(_port(port, "web")) if port else None, "path": path, "scheme": scheme}
    return out


def save_meta(name, project, meta):
    with core.config.lock:
        cm = core.config.data.setdefault("container_meta", {})
        cm[name] = meta
        core.config.save()
    if project:
        d = os.path.join(core.APPS_DIR, project)
        if dock.find_compose(d):
            m = dock.read_meta(d)
            m.update({k: meta[k] for k in ("title", "icon", "port", "path", "scheme")})
            m["noweb"] = not meta.get("port")
            dock.write_meta(d, m)


def _changed(spec, cur, keys):
    return any(json.dumps(spec[k], sort_keys=True) != json.dumps(cur[k], sort_keys=True) for k in keys)


CONTAINER_KEYS = ("image", "tag", "name", "network", "ports", "volumes", "env", "devices", "command", "privileged",
                  "memory_mb", "cpu_shares", "restart", "cap_add", "gpu")


@router.post("/api/docker/containers/{cid}/settings")
def post_settings(cid: str, data: dict = Body(...)):
    dock.check_id(cid)
    cur = read_settings(cid)
    spec = clean_spec(data, cur)
    project = cur["source"].get("project")
    save_meta(cur["name"] if spec["name"] == cur["name"] else spec["name"], project, spec["meta"])
    if spec["name"] != cur["name"]:
        with core.config.lock:
            (core.config.data.get("container_meta") or {}).pop(cur["name"], None)
            core.config.save()
    cur_norm = clean_spec(dict(cur, meta={}), cur)
    if not _changed(spec, cur_norm, CONTAINER_KEYS):
        return {"ok": True, "changed": False}
    if spec["name"] != cur["name"]:
        if any(c["name"] == spec["name"] for c in dock.list_containers()):
            core.fail("Such a named container already exists.", 409)
    if cur["source"]["type"] == "compose":
        job = apply_compose(cur, cur_norm, spec)
    else:
        job = apply_standalone(cur, cur_norm, spec)
    return {"ok": True, "changed": True, "job": job.id}


# ----------------------------------------------------------------- compose service modification

def _esc(v):
    return str(v).replace("$", "$$")


def _service_file(src):
    yaml = _yaml()
    for f in src["files"]:
        with open(f, encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        if src["service"] in (data.get("services") or {}):
            return f, data
    core.fail("The service (%s) cannot be found in the compose file." % src["service"], 404)


def patch_service(data, svc_name, project, cur, spec):
    svc = data["services"][svc_name]
    top_vols = data.get("volumes") or {}
    svc["image"] = join_image(spec["image"], spec["tag"])
    svc["container_name"] = spec["name"]
    if spec["network"] != cur["network"]:
        svc["network_mode"] = spec["network"]
        svc.pop("networks", None)
    if spec["network"] == "host":
        svc.pop("ports", None)
    elif spec["ports"]:
        lst = []
        for p in spec["ports"]:
            for pr in (("tcp", "udp") if p["proto"] == "both" else (p["proto"],)):
                lst.append("%s%s%s" % (p["host"] + ":" if p["host"] else "", p["container"], "/udp" if pr == "udp" else ""))
        svc["ports"] = lst
    else:
        svc.pop("ports", None)
    vols = []
    for v in spec["volumes"]:
        src = v["host"]
        if not is_host_path(src):
            if ANON_VOL_RE.match(src):
                continue  # anonymous volume: when recreated by compose, it is automatically maintained
            short = src[len(project) + 1:] if project and src.startswith(project + "_") else src
            if short in top_vols:
                src = short
            elif src not in top_vols:
                data.setdefault("volumes", {})
                if data["volumes"] is None:
                    data["volumes"] = {}
                data["volumes"][src] = {"external": True} if _volume_exists(src) else {}
        vols.append("%s:%s%s" % (src, v["container"], ":ro" if v["ro"] else ""))
    if vols:
        svc["volumes"] = vols
    else:
        svc.pop("volumes", None)
    if spec["env"]:
        svc["environment"] = {e["key"]: _esc(e["value"]) for e in spec["env"]}
    else:
        svc.pop("environment", None)
    if spec["devices"]:
        svc["devices"] = ["%s:%s" % (x["host"], x["container"]) for x in spec["devices"]]
    else:
        svc.pop("devices", None)
    if spec["command"] != cur["command"]:
        if spec["command"]:
            svc["command"] = [_esc(x) for x in spec["command"]]
        else:
            svc.pop("command", None)
    if spec["privileged"]:
        svc["privileged"] = True
    else:
        svc.pop("privileged", None)
    limits = ((svc.get("deploy") or {}).get("resources") or {}).get("limits")
    if spec["memory_mb"]:
        svc["mem_limit"] = "%dm" % spec["memory_mb"]
        if isinstance(limits, dict) and "memory" in limits:
            limits["memory"] = "%dM" % spec["memory_mb"]
    else:
        svc.pop("mem_limit", None)
        if isinstance(limits, dict):
            limits.pop("memory", None)
    if spec["cpu_shares"]:
        svc["cpu_shares"] = spec["cpu_shares"]
    else:
        svc.pop("cpu_shares", None)
    svc["restart"] = spec["restart"]
    if spec.get("gpu", False) != cur.get("gpu", False):
        _patch_gpu(svc, spec["gpu"])
    if spec["cap_add"]:
        svc["cap_add"] = spec["cap_add"]
    else:
        svc.pop("cap_add", None)
    return data


def _patch_gpu(svc, on):
    """Request GPU in the compose service (deploy.resources.reservations.devices) or remove it."""
    deploy = svc.setdefault("deploy", {}) or {}
    svc["deploy"] = deploy
    res = deploy.setdefault("resources", {}) or {}
    deploy["resources"] = res
    reserv = res.setdefault("reservations", {}) or {}
    res["reservations"] = reserv
    devices = [d for d in reserv.get("devices") or [] if not _is_gpu_request(d)]
    if on:
        devices.append({"driver": "nvidia", "count": "all", "capabilities": list(GPU_CAPS)})
    else:
        if svc.get("runtime") == "nvidia":
            svc.pop("runtime")
    if devices:
        reserv["devices"] = devices
    else:
        reserv.pop("devices", None)
    for parent, key in ((res, "reservations"), (deploy, "resources"), (svc, "deploy")):
        if not parent.get(key):
            parent.pop(key, None)


def _volume_exists(name):
    try:
        dock.api().inspect_volume(name)
        return True
    except Exception:
        return False


def _compose_base(src):
    cmd = dock.compose_cmd()
    if not cmd:
        core.fail("The Docker Compose file is not accessible.")
    base = cmd + ["-p", src["project"]]
    for f in src["files"]:
        base += ["-f", f]
    if src.get("workdir") and os.path.isdir(src["workdir"]):
        base += ["--project-directory", src["workdir"]]
    return base, (src.get("workdir") if src.get("workdir") and os.path.isdir(src["workdir"]) else os.path.dirname(src["files"][0]))


def apply_compose(cur, cur_norm, spec):
    yaml = _yaml()
    src = cur["source"]
    path, data = _service_file(src)
    patch_service(data, src["service"], src["project"], cur_norm, spec)
    text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, default_flow_style=False, width=4096)
    env = compose_env()
    base, cwd = _compose_base(src)
    backup = path + ".lapios.bak"
    shutil.copy2(path, backup)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    code, out, err = core.run(base + ["config", "-q"], timeout=60, cwd=cwd, env=env)
    if code != 0:
        shutil.copy2(backup, path)
        core.fail("The modified compose file is invalid, backup not created: \n" + core.strip_ansi((err or out).strip())[:800])
    image_changed = (spec["image"], spec["tag"]) != (cur_norm["image"], cur_norm["tag"])

    def work(job):
        job.log("Compose file: %s (backup: %s)" % (path, backup))
        if image_changed:
            if core.stream_command(job, base + ["pull", src["service"]], cwd=cwd, env=env) != 0:
                shutil.copy2(backup, path)
                raise RuntimeError("Failed to download the new image – settings did not change.")
        rc = core.stream_command(job, base + ["up", "-d", "--no-deps", src["service"]], cwd=cwd, env=env)
        ok = rc == 0 and _wait_running(spec["name"], job, cur["running"])
        if not ok:
            job.log("Error – restoring previous settings…")
            shutil.copy2(backup, path)
            core.stream_command(job, base + ["up", "-d", "--no-deps", src["service"]], cwd=cwd, env=env)
            raise RuntimeError("The container failed to start with the new settings, the previous state has been restored.")
        job.log("Ready – the container is running with the new settings.")
        core.events.add("ok", "Container settings saved", spec["name"], "docker")
        import firewall
        firewall.sync_ports_later(src["project"], delay=5)

    return core.jobs.start("Settings: %s" % spec["name"], work, kind="docker")


def _wait_running(name, job, must_run, seconds=8):
    """Monitor for a few seconds to ensure the new container is running (and doesn't immediately crash)."""
    if not must_run:
        return True
    deadline = time.time() + seconds
    state = {}
    while time.time() < deadline:
        time.sleep(1)
        try:
            state = dock.api().inspect_container(name).get("State") or {}
        except Exception:
            state = {}
        if state.get("Status") in ("exited", "dead"):
            break
    if state.get("Running") and not state.get("Restarting"):
        return True
    try:
        logs = dock.api().logs(name, tail=30).decode("utf-8", "replace")
        job.log("container log")
        job.log(core.strip_ansi(logs))
    except Exception:
        pass
    return False


# ----------------------------------------------------------------- independent container recreation

def build_create_config(d, cur, spec):
    """The old container configuration starts from, only replacing the edited fields."""
    conf = copy.deepcopy(d.get("Config") or {})
    hc = copy.deepcopy(d.get("HostConfig") or {})
    img_env, _ = _image_defaults(d.get("Image"))
    hidden = [e for e in conf.get("Env") or [] if e in img_env and e.split("=", 1)[0] not in {x["key"] for x in spec["env"]}]
    conf["Image"] = join_image(spec["image"], spec["tag"])
    conf["Env"] = hidden + ["%s=%s" % (e["key"], e["value"]) for e in spec["env"]]
    if spec["command"] != cur["command"]:
        conf["Cmd"] = spec["command"] or None
    if conf.get("Hostname") == d["Id"][:12]:
        conf.pop("Hostname", None)
    exposed = dict(conf.get("ExposedPorts") or {})
    bindings = {}
    for p in spec["ports"]:
        for pr in (("tcp", "udp") if p["proto"] == "both" else (p["proto"],)):
            key = "%s/%s" % (p["container"], pr)
            exposed[key] = {}
            bindings.setdefault(key, []).append({"HostIp": "", "HostPort": p["host"]})
    conf["ExposedPorts"] = exposed or None
    hc["PortBindings"] = {} if spec["network"] == "host" else bindings
    hc["Binds"] = ["%s:%s%s" % (v["host"], v["container"], ":ro" if v["ro"] else "") for v in spec["volumes"]]
    hc["Mounts"] = [m for m in hc.get("Mounts") or [] if m.get("Type") not in ("bind", "volume")]
    hc["Devices"] = [{"PathOnHost": x["host"], "PathInContainer": x["container"], "CgroupPermissions": "rwm"}
                     for x in spec["devices"]]
    hc["Privileged"] = spec["privileged"]
    hc["Memory"] = spec["memory_mb"] * MB
    hc["MemorySwap"] = -1 if spec["memory_mb"] else 0
    hc["CpuShares"] = spec["cpu_shares"]
    hc["RestartPolicy"] = {"Name": spec["restart"], "MaximumRetryCount": 0}
    hc["CapAdd"] = spec["cap_add"] or None
    if spec.get("gpu", False) != cur.get("gpu", False):
        reqs = [r for r in hc.get("DeviceRequests") or [] if not _is_gpu_request(r)]
        if spec["gpu"]:
            reqs.append({"Driver": "nvidia", "Count": -1, "DeviceIDs": None, "Capabilities": [list(GPU_CAPS)],
                         "Options": {}})
        elif hc.get("Runtime") == "nvidia":
            hc["Runtime"] = "runc"
        hc["DeviceRequests"] = reqs or None
    hc["NetworkMode"] = spec["network"]
    conf["HostConfig"] = hc
    nets = ((d.get("NetworkSettings") or {}).get("Networks") or {})
    extra = []
    if spec["network"] not in ("host", "none") and not spec["network"].startswith("container:"):
        ep = nets.get(spec["network"])
        if ep:
            conf["NetworkingConfig"] = {"EndpointsConfig": {spec["network"]: {
                "Aliases": [a for a in ep.get("Aliases") or [] if a != d["Id"][:12]] or None,
                "IPAMConfig": ep.get("IPAMConfig"), "Links": ep.get("Links")}}}
        if spec["network"] == cur["network"]:
            extra = [(n, ep2) for n, ep2 in nets.items() if n != spec["network"]]
    return conf, extra


def apply_standalone(cur, cur_norm, spec):
    api = dock.api()
    try:
        d = api.inspect_container(cur["id"])
    except Exception as e:
        dock.docker_error(e)
    conf, extra_nets = build_create_config(d, cur_norm, spec)
    image = conf["Image"]
    old_name = cur["name"]
    was_running = cur["running"]

    def work(job):
        try:
            api.inspect_image(image)
        except Exception:
            if core.stream_command(job, ["docker", "pull", image]) != 0:
                raise RuntimeError("Image download failed – container did not change.")
        temp_name = "%s-lapios-old-%d" % (old_name, int(time.time()))
        job.log("Stop and rename old container: %s" % temp_name)
        if was_running:
            api.stop(cur["id"], timeout=20)
        api.rename(cur["id"], temp_name)
        new_id = None
        try:
            res = api._post_json(api._url("/containers/create"), data=conf, params={"name": spec["name"]})
            new_id = api._result(res, True)["Id"]
            for n, ep in extra_nets:
                try:
                    api.connect_container_to_network(new_id, n, aliases=[a for a in ep.get("Aliases") or [] if a != d["Id"][:12]] or None)
                except Exception as e:
                    job.log("Warning: Failed to mount to network %s: %s" % (n, e))
            job.log("Container created, starting…")
            api.start(new_id)
            if not _wait_running(spec["name"], job, True):
                raise RuntimeError("The new container did not start.")
        except Exception as e:
            job.log("ERROR: %s – restoring…" % (getattr(e, "explanation", None) or e))
            if new_id:
                try:
                    api.remove_container(new_id, force=True)
                except Exception:
                    pass
            api.rename(cur["id"], old_name)
            if was_running:
                api.start(cur["id"])
            raise RuntimeError("The container failed to start with the new settings, it reverted to the original. (%s)" %
                               (getattr(e, "explanation", None) or e))
        api.remove_container(cur["id"], v=False)
        job.log("Ready – the old container has been deleted (its volumes remain).")
        core.events.add("ok", "Container settings saved", spec["name"], "docker")
        import firewall
        firewall.sync_ports_later(None, delay=5)

    return core.jobs.start("Settings: %s" % spec["name"], work, kind="docker")
