"""Docker Management: containers, images, volumes, networks, compose applications and app store."""
import base64
import json
import os
import re
import secrets
import shutil
import threading
import time

from fastapi import APIRouter, Body, HTTPException, Request

import core
import sysinfo
if core.IS_WINDOWS:
    import windocker

router = APIRouter(route_class=core._path_route_class())

ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
IMAGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:@-]{0,254}$")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
COMPOSE_FILES = ("docker-compose.yml", "docker-compose.yaml", "compose.yaml", "compose.yml")

_client = None
_client_lock = threading.Lock()


def reset_client():
    """After an unsuccessful request: Docker may have been stopped, restarted or updated - connect again next time."""
    global _client
    with _client_lock:
        _client = None


def docker_available():
    """Is the docker command there? (Windows: Docker Desktop is looked up, also in the users' profiles.)"""
    return windocker.ensure() if core.IS_WINDOWS else core.which("docker") is not None


def client(required=True):
    global _client
    with _client_lock:
        if _client is None:
            if core.IS_WINDOWS:
                windocker.ensure()
            try:
                import docker
                c = docker.from_env(timeout=120)
                c.ping()
                _client = c
            except Exception:
                _client = None
    if _client is None and required:
        core.fail("Docker is not accessible. Install or start Docker Desktop." if core.IS_WINDOWS
                  else "Docker is not accessible. Install or start the Docker service.", 503)
    return _client


def api():
    return client().api


def engine_running():
    c = client(required=False)
    if c:
        try:
            c.ping()
            return True
        except Exception:  # stopped since the last request
            reset_client()
    return False


def wait_for_engine(job, timeout=240):
    """Windows, before an application is started: Docker Desktop does not run until somebody starts it - start it here,
    and wait for its engine."""
    if not core.IS_WINDOWS or engine_running():
        return
    job.log("Docker is not running - starting Docker Desktop…")
    try:
        windocker.start_desktop()
    except HTTPException as e:
        raise RuntimeError(e.detail)
    reset_client()
    end = time.time() + timeout
    while time.time() < end:
        time.sleep(3)
        if engine_running():
            job.log("Docker is running.")
            return
    raise RuntimeError("Docker Desktop did not start in time. Open it on the computer running KanOS and check its message.")


def check_id(cid):
    if not ID_RE.match(cid or ""):
        core.fail("Invalid identifier.")
    return cid


def docker_error(e):
    msg = getattr(e, "explanation", None) or str(e)
    if isinstance(msg, bytes):
        msg = msg.decode("utf-8", "replace")
    core.fail("Docker error: %s" % msg)


_compose = None


def compose_cmd():
    global _compose
    if _compose:
        return _compose
    docker_available()
    code, _, _ = core.run(["docker", "compose", "version"], timeout=20)
    if code == 0:
        _compose = ["docker", "compose", "--ansi", "never"]
    elif core.which("docker-compose"):
        _compose = ["docker-compose"]
    return _compose


# ----------------------------------------------------------------- background thread statistics

class StatsWorker(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True, name="docker-stats")
        self.stats = {}
        self.wanted = 0

    def touch(self):
        self.wanted = time.time()

    @staticmethod
    def _pct(text):
        try:
            return float(str(text).strip().rstrip("%"))
        except ValueError:
            return 0.0

    def run(self):
        while True:
            if time.time() - self.wanted > 60 or not core.which("docker"):
                time.sleep(2)
                continue
            code, out, _ = core.run(["docker", "stats", "--no-stream", "--no-trunc", "--format", "{{json .}}"],
                                    timeout=30)
            if code == 0:
                fresh = {}
                for line in out.splitlines():
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    cid = (d.get("ID") or d.get("Container") or "")[:12]
                    fresh[cid] = {"cpu": self._pct(d.get("CPUPerc")), "mem": self._pct(d.get("MemPerc")),
                                  "mem_usage": d.get("MemUsage", ""), "net": d.get("NetIO", ""),
                                  "block": d.get("BlockIO", ""), "pids": d.get("PIDs", "")}
                self.stats = fresh
            time.sleep(3)


stats_worker = StatsWorker()


# ----------------------------------------------------------------- status, installation

@router.get("/api/docker/status")
def docker_status():
    installed = docker_available()
    c = client(required=False) if installed else None
    out = {"installed": installed, "running": c is not None, "compose": False, "version": None}
    if core.IS_WINDOWS:
        out["error"] = windocker.error()
    if c:
        try:
            try:
                v = c.version()
            except Exception:  # the kept connection is from before a Docker restart, or Docker has been stopped
                reset_client()
                c = client(required=False)
                if not c:
                    out["running"] = False
                    return out
                v = c.version()
            out["version"] = v.get("Version")
            info = c.api.info()
            out.update(containers=info.get("Containers"), running_containers=info.get("ContainersRunning"),
                       images=info.get("Images"), storage_driver=info.get("Driver"),
                       root_dir=info.get("DockerRootDir"), os_type=info.get("OSType"))
        except Exception:
            pass
        out["compose"] = compose_cmd() is not None
    return out


@router.post("/api/docker/install")
def docker_install():
    if not core.IS_LINUX:
        core.fail("Install Docker Desktop from docker.com on the computer running KanOS.")
    script = ("set -e; if command -v curl >/dev/null; then curl -fsSL https://get.docker.com -o /tmp/get-docker.sh; "
              "else wget -qO /tmp/get-docker.sh https://get.docker.com; fi; sh /tmp/get-docker.sh; "
              "systemctl enable --now docker; rm -f /tmp/get-docker.sh; docker --version; docker compose version")
    job = core.jobs.command("Docker installation", ["sh", "-c", script], kind="docker")
    return {"job": job.id}


@router.post("/api/docker/service/{action}")
def docker_service(action: str):
    if action not in ("start", "restart"):
        core.fail("Unknown operation.")
    if core.IS_WINDOWS:  # takes a minute or so; the interface follows it with /api/docker/status
        windocker.start_desktop()
        reset_client()
        return {"ok": True, "starting": True}
    code, out, err = core.run(["systemctl", action, "docker"], timeout=60)
    reset_client()
    if code != 0:
        core.fail((err or out).strip() or "Failed.")
    return {"ok": True}


# containers

def _ports(c):
    out, seen = [], set()
    for p in c.get("Ports") or []:
        if p.get("PublicPort"):
            key = (p["PublicPort"], p.get("Type", "tcp"))
            if key in seen:
                continue
            seen.add(key)
            public = any(q.get("PublicPort") == p["PublicPort"] and q.get("Type", "tcp") == key[1]
                         and q.get("IP") not in ("127.0.0.1", "::1") for q in c["Ports"])
            out.append({"host": p["PublicPort"], "container": p.get("PrivatePort"), "proto": p.get("Type", "tcp"),
                        "public": public})
    out.sort(key=lambda x: x["host"])
    return out


def _summary(c, stats):
    labels = c.get("Labels") or {}
    names = c.get("Names") or []
    return {
        "id": c["Id"], "short": c["Id"][:12],
        "name": names[0].lstrip("/") if names else c["Id"][:12],
        "image": c.get("Image", ""), "image_id": c.get("ImageID", ""), "state": c.get("State", ""),
        "status": c.get("Status", ""), "created": c.get("Created", 0), "ports": _ports(c),
        "project": labels.get("com.docker.compose.project"),
        "service": labels.get("com.docker.compose.service"),
        "network_mode": (c.get("HostConfig") or {}).get("NetworkMode", ""),
        "stats": stats.get(c["Id"][:12]),
        "labels": {k: v for k, v in labels.items() if k.startswith("com.docker.compose.")},
    }


def list_containers():
    c = client(required=False)
    if not c:
        return []
    try:
        raw = c.api.containers(all=True)
    except Exception:
        reset_client()
        return []
    return [_summary(x, stats_worker.stats) for x in raw]


@router.get("/api/docker/containers")
def containers():
    stats_worker.touch()
    client()
    return {"containers": sorted(list_containers(), key=lambda x: (x["state"] != "running", x["name"]))}


@router.get("/api/docker/containers/{cid}")
def container_detail(cid: str):
    check_id(cid)
    try:
        d = api().inspect_container(cid)
    except Exception as e:
        docker_error(e)
    cfg = d.get("Config") or {}
    host = d.get("HostConfig") or {}
    nets = (d.get("NetworkSettings") or {}).get("Networks") or {}
    return {
        "id": d["Id"], "name": d.get("Name", "").lstrip("/"), "image": cfg.get("Image"),
        "created": d.get("Created"), "state": d.get("State"), "env": cfg.get("Env") or [],
        "cmd": cfg.get("Cmd"), "entrypoint": cfg.get("Entrypoint"), "labels": cfg.get("Labels") or {},
        "mounts": [{"type": m.get("Type"), "source": m.get("Source") or m.get("Name"),
                    "dest": m.get("Destination"), "rw": m.get("RW")} for m in d.get("Mounts") or []],
        "ports": host.get("PortBindings") or {}, "restart": (host.get("RestartPolicy") or {}).get("Name") or "no",
        "network_mode": host.get("NetworkMode"), "privileged": host.get("Privileged"),
        "networks": {k: {"ip": v.get("IPAddress"), "gateway": v.get("Gateway"), "mac": v.get("MacAddress")}
                     for k, v in nets.items()},
    }


@router.post("/api/docker/containers/{cid}/action")
def container_action(cid: str, data: dict = Body(...)):
    check_id(cid)
    action = data.get("action")
    if action not in ("start", "stop", "restart", "pause", "unpause", "kill", "remove"):
        core.fail("Unknown operation.")
    a = api()
    try:
        if action == "start":
            a.start(cid)
        elif action == "stop":
            a.stop(cid, timeout=20)
        elif action == "restart":
            a.restart(cid, timeout=20)
        elif action == "pause":
            a.pause(cid)
        elif action == "unpause":
            a.unpause(cid)
        elif action == "kill":
            a.kill(cid)
        elif action == "remove":
            a.remove_container(cid, v=bool(data.get("volumes")), force=True)
    except Exception as e:
        docker_error(e)
    if action in ("start", "restart", "unpause"):
        import firewall
        firewall.sync_ports_later(None, delay=5)
    return {"ok": True}


@router.get("/api/docker/containers/{cid}/logs")
def container_logs(cid: str, tail: int = 500):
    check_id(cid)
    try:
        raw = api().logs(cid, stdout=True, stderr=True, tail=max(10, min(tail, 5000)), timestamps=True)
    except Exception as e:
        docker_error(e)
    return {"logs": core.strip_ansi(raw.decode("utf-8", "replace"))}


@router.post("/api/docker/containers/{cid}/restart-policy")
def restart_policy(cid: str, data: dict = Body(...)):
    check_id(cid)
    pol = data.get("policy")
    if pol not in ("no", "always", "unless-stopped", "on-failure"):
        core.fail("Invalid restart rule.")
    try:
        api().update_container(cid, restart_policy={"Name": pol, "MaximumRetryCount": 0})
    except Exception as e:
        docker_error(e)
    return {"ok": True}


@router.post("/api/docker/containers/{cid}/update")
def container_update(cid: str):
    """Image update and container recreation (for containers created with compose)."""
    check_id(cid)
    try:
        d = api().inspect_container(cid)
    except Exception as e:
        docker_error(e)
    labels = (d.get("Config") or {}).get("Labels") or {}
    project = labels.get("com.docker.compose.project")
    if not project:
        core.fail("Only containers installed with compose (or from the app store) can be automatically updated.")
    return stack_action(project, {"action": "update"})


# ----------------------------------------------------------------- images, volumes, networks

@router.get("/api/docker/images")
def images():
    a = api()
    used = {}
    for c in list_containers():
        used[c["image_id"]] = used.get(c["image_id"], 0) + 1
    out = []
    for img in a.images():
        out.append({"id": img["Id"], "short": img["Id"].replace("sha256:", "")[:12],
                    "tags": [t for t in (img.get("RepoTags") or []) if t != "<none>:<none>"],
                    "size": img.get("Size", 0), "created": img.get("Created", 0),
                    "used": used.get(img["Id"], 0)})
    out.sort(key=lambda i: -i["created"])
    return {"images": out}


@router.post("/api/docker/images/remove")
def image_remove(data: dict = Body(...)):
    iid = str(data.get("id", "")).replace("sha256:", "")
    check_id(iid)
    try:
        api().remove_image(iid, force=bool(data.get("force")))
    except Exception as e:
        docker_error(e)
    return {"ok": True}


@router.post("/api/docker/images/pull")
def image_pull(data: dict = Body(...)):
    image = str(data.get("image", "")).strip()
    if not IMAGE_RE.match(image):
        core.fail("Invalid image name.")
    client()
    job = core.jobs.command("Image download: %s" % image, ["docker", "pull", image], kind="docker")
    return {"job": job.id}


@router.get("/api/docker/volumes")
def volumes():
    a = api()
    used = {}
    for c in a.containers(all=True):
        for m in c.get("Mounts") or []:
            if m.get("Type") == "volume" and m.get("Name"):
                used.setdefault(m["Name"], []).append((c.get("Names") or ["?"])[0].lstrip("/"))
    out = []
    for v in (a.volumes() or {}).get("Volumes") or []:
        out.append({"name": v["Name"], "driver": v.get("Driver"), "mountpoint": v.get("Mountpoint"),
                    "created": v.get("CreatedAt"), "used_by": used.get(v["Name"], [])})
    out.sort(key=lambda v: v["name"])
    return {"volumes": out}


@router.post("/api/docker/volumes/remove")
def volume_remove(data: dict = Body(...)):
    name = check_id(str(data.get("name", "")))
    try:
        api().remove_volume(name)
    except Exception as e:
        docker_error(e)
    return {"ok": True}


@router.get("/api/docker/networks")
def networks():
    out = []
    for n in api().networks():
        cfg = ((n.get("IPAM") or {}).get("Config") or [{}])
        out.append({"id": n["Id"], "name": n["Name"], "driver": n.get("Driver"), "scope": n.get("Scope"),
                    "subnet": (cfg[0] or {}).get("Subnet") if cfg else None,
                    "builtin": n["Name"] in ("bridge", "host", "none")})
    out.sort(key=lambda n: (not n["builtin"], n["name"]))
    return {"networks": out}


@router.post("/api/docker/networks/remove")
def network_remove(data: dict = Body(...)):
    nid = check_id(str(data.get("id", "")))
    try:
        api().remove_network(nid)
    except Exception as e:
        docker_error(e)
    return {"ok": True}


@router.get("/api/docker/df")
def docker_df():
    try:
        d = api().df()
    except Exception as e:
        docker_error(e)
    images_size = sum(i.get("Size", 0) for i in d.get("Images") or [])
    containers_size = sum(c.get("SizeRw", 0) or 0 for c in d.get("Containers") or [])
    volumes_size = sum(((v.get("UsageData") or {}).get("Size") or 0) for v in d.get("Volumes") or []
                       if ((v.get("UsageData") or {}).get("Size") or 0) > 0)
    build = sum(b.get("Size", 0) for b in d.get("BuildCache") or [])
    return {"images": images_size, "containers": containers_size, "volumes": volumes_size, "build": build}


@router.post("/api/docker/prune")
def prune(data: dict = Body(...)):
    a = api()
    freed, lines = 0, []
    try:
        if data.get("containers"):
            r = a.prune_containers()
            freed += r.get("SpaceReclaimed") or 0
            lines.append("Containers: %d deleted" % len(r.get("ContainersDeleted") or []))
        if data.get("images"):
            r = a.prune_images(filters={"dangling": False})
            freed += r.get("SpaceReclaimed") or 0
            lines.append("Images: %d deleted" % len(r.get("ImagesDeleted") or []))
        if data.get("volumes"):
            r = a.prune_volumes()
            freed += r.get("SpaceReclaimed") or 0
            lines.append("Volumes: %d deleted" % len(r.get("VolumesDeleted") or []))
        if data.get("networks"):
            r = a.prune_networks()
            lines.append("Networks: %d deleted" % len(r.get("NetworksDeleted") or []))
        if data.get("build"):
            r = a.prune_builds()
            freed += r.get("SpaceReclaimed") or 0
            lines.append("Cache build deleted")
    except Exception as e:
        docker_error(e)
    return {"freed": freed, "summary": lines}


# ----------------------------------------------------------------- compose applications (stacks)

def stack_dir(name):
    if not NAME_RE.match(name or ""):
        core.fail("Invalid name: only lowercase, numbers, '-' and '_' characters (max. 40 characters).")
    return os.path.join(core.APPS_DIR, name)


def find_compose(d):
    for fn in COMPOSE_FILES:
        p = os.path.join(d, fn)
        if os.path.isfile(p):
            return p
    return None


OLD_META = tuple(n + ".json" for n in core.OLD_NAMES + ("homepanel",))  # written under the former names


def read_meta(d):
    for fn in ("kanos.json",) + OLD_META:
        try:
            with open(os.path.join(d, fn), encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            continue
    return {}


def write_meta(d, meta):
    with open(os.path.join(d, "kanos.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)
    for fn in OLD_META:
        if os.path.exists(os.path.join(d, fn)):
            os.remove(os.path.join(d, fn))


def _external_projects(conts):
    out = {}
    for c in conts:
        p = c["project"]
        if not p:
            continue
        out.setdefault(p, [])
    if not out:
        return {}
    try:
        raw = api().containers(all=True)
    except Exception:
        return {}
    info = {}
    for c in raw:
        labels = c.get("Labels") or {}
        p = labels.get("com.docker.compose.project")
        if p in out and p not in info:
            info[p] = {"workdir": labels.get("com.docker.compose.project.working_dir"),
                       "files": labels.get("com.docker.compose.project.config_files")}
    return info


def _own_files(d):
    """Does the stack folder hold more than KanOS puts there (build recipe, env files, folders of an application
    installed before 1.5.0)? Then the relative paths of its compose file mean this folder."""
    known = {"docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml", "kanos.json", ".env"} | set(OLD_META)
    return any(n not in known and not re.search(r"\.(bak|tmp|part)$", n) for n in os.listdir(d))


def stack_command(name):
    """The compose command is based on a specific stack (owned or external)."""
    cmd = compose_cmd()
    if not cmd:
        core.fail("The Docker Compose file is not accessible.")
    d = stack_dir(name)
    f = find_compose(d)
    if f:
        if core.IS_WINDOWS and not _own_files(d):
            # Relative folders (./data) must not land in the protected KanOS folder: the containers work with the
            # rights of the user running Docker Desktop, who has no access there
            root = core.config.settings.get("data_root") or core.DEFAULT_SETTINGS["data_root"]
            work = os.path.join(os.path.normpath(root), "AppData", name)
            try:
                os.makedirs(work, exist_ok=True)
                # The .env file is taken from the protected folder only: other users can write to the working folder
                env = os.path.join(d, ".env")
                if not os.path.exists(env):
                    open(env, "a").close()
                return cmd + ["-p", name, "-f", f, "--env-file", env, "--project-directory", work], work
            except OSError:
                pass
        return cmd + ["-p", name, "-f", f], d
    info = _external_projects([{"project": name}]).get(name) or {}
    files = [x for x in (info.get("files") or "").split(",") if x]
    workdir = info.get("workdir")
    if not files or not all(os.path.isfile(x) for x in files):
        core.fail("The '%s' compose file was not found on this machine." % name, 404)
    base = cmd + ["-p", name]
    for x in files:
        base += ["-f", x]
    if workdir and os.path.isdir(workdir):
        base += ["--project-directory", workdir]
    return base, workdir or os.path.dirname(files[0])


@router.get("/api/stacks")
def stacks():
    conts = list_containers()
    by_project = {}
    for c in conts:
        if c["project"]:
            by_project.setdefault(c["project"], []).append(c)
    out = []
    names = set()
    if os.path.isdir(core.APPS_DIR):
        for name in sorted(os.listdir(core.APPS_DIR)):
            d = os.path.join(core.APPS_DIR, name)
            if not os.path.isdir(d) or not find_compose(d):
                continue
            names.add(name)
            meta = read_meta(d)
            out.append(_stack_summary(name, meta, by_project.get(name, []), True))
    ext = _external_projects([c for c in conts if c["project"] and c["project"] not in names])
    for p, lst in by_project.items():
        if p in names:
            continue
        info = ext.get(p, {})
        s = _stack_summary(p, {}, lst, False)
        s["workdir"] = info.get("workdir")
        out.append(s)
    return {"stacks": out, "compose": compose_cmd() is not None, "docker": client(required=False) is not None}


def _stack_summary(name, meta, conts, managed):
    running = sum(1 for c in conts if c["state"] == "running")
    if not conts:
        state = "stopped"
    elif running == len(conts):
        state = "running"
    elif running:
        state = "partial"
    else:
        state = "stopped"
    ports = sorted({p["host"] for c in conts for p in c["ports"] if p["proto"] == "tcp"})
    return {"name": name, "title": meta.get("title") or name, "icon": meta.get("icon"),
            "app_id": meta.get("app_id"), "web_port": meta.get("port"), "web_path": meta.get("path") or "/",
            "noweb": bool(meta.get("noweb")),
            "scheme": meta.get("scheme") or "http", "managed": managed, "state": state,
            "containers": [{"id": c["id"], "name": c["name"], "state": c["state"], "status": c["status"],
                            "image": c["image"]} for c in conts],
            "ports": ports, "installed": meta.get("installed"), "note": meta.get("note")}


def _validate_compose(content, workdir):
    cmd = compose_cmd()
    if not cmd:
        core.fail("Docker Compose is not accessible. Install Docker.")
    tmp = os.path.join(workdir, ".validate-%s.yml" % secrets.token_hex(4))
    os.makedirs(workdir, exist_ok=True)
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(content)
        code, out, err = core.run(cmd + ["-f", tmp, "config", "-q"], timeout=30, cwd=workdir)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    if code != 0:
        core.fail("Invalid compose file:" + core.strip_ansi((err or out).strip()))


def require_linux_containers():
    """Docker Desktop can be switched to Windows containers - the app store is made of Linux ones."""
    if core.IS_WINDOWS:
        try:
            wrong = api().info().get("OSType") == "windows"
        except Exception as e:
            reset_client()
            docker_error(e)
        if wrong:
            core.fail("Docker Desktop runs Windows containers. Right-click its tray icon and choose \"Switch to Linux containers\".")


def prepare_data_root():
    if core.IS_WINDOWS:
        try:
            windocker.prepare_data_root(core.config.settings.get("data_root") or core.DEFAULT_SETTINGS["data_root"])
        except Exception as e:  # the installation can still work: the log of the application shows more
            core.events.add("warn", "The app data folder could not be prepared", str(e), "docker")


def used_ports():
    """Ports in use, and on Windows also the ones reserved by the system."""
    busy = sysinfo.listening_ports()
    return busy | windocker.excluded_ports(range(1, 65536)) if core.IS_WINDOWS else busy


TRANSIENT_RE = re.compile(r"\b50[0234] |retry-after|too ?many ?requests|TLS handshake timeout|i/o timeout|connection reset|"
                          r"unexpected EOF|request canceled", re.I)


def _up_job(name, title, open_ports=None):
    prepare_data_root()
    base, cwd = stack_command(name)

    def work(job):
        rc = core.stream_command(job, base + ["up", "-d", "--remove-orphans"], cwd=cwd)
        for wait in (5, 20):  # an overloaded registry or a dropped connection: the parts already downloaded are kept
            if rc == 0 or not TRANSIENT_RE.search("\n".join(job.lines[-6:])):
                break
            job.log("The download was interrupted - trying again in %d seconds." % wait)
            time.sleep(wait)
            rc = core.stream_command(job, base + ["up", "-d", "--remove-orphans"], cwd=cwd)
        if rc != 0:
            raise RuntimeError("The startup failed (see the log).")
        import firewall
        if open_ports:
            for line in firewall.open_app_ports(name, open_ports):
                job.log(line)
        if core.IS_WINDOWS:
            for line in firewall.sync_ports(name):
                job.log(line)
        elif firewall.ufw_active():
            job.log("Firewall: the application ports will automatically open within a few seconds.")
            firewall.sync_ports_later(name)
        job.log("The application is running.")
    return core.jobs.start(title, work, kind="docker")


@router.post("/api/stacks")
def stack_create(data: dict = Body(...)):
    name = str(data.get("name", "")).strip()
    d = stack_dir(name)
    content = data.get("compose") or ""
    if os.path.exists(d) or name in {c["project"] for c in list_containers()}:
        core.fail("An application with this name already exists.", 409)
    if not content.strip():
        core.fail("The compose content is empty.")
    client()
    os.makedirs(d)
    try:
        _validate_compose(content, d)
    except Exception:
        shutil.rmtree(d, ignore_errors=True)
        raise
    with open(os.path.join(d, "docker-compose.yml"), "w", encoding="utf-8") as f:
        f.write(content)
    port = data.get("web_port")
    write_meta(d, {"title": data.get("title") or name, "icon": data.get("icon") or "",
                   "port": int(port) if str(port or "").isdigit() else None, "path": "/", "scheme": "http",
                   "installed": time.time(), "custom": True})
    job = _up_job(name, "Installing: %s" % name)
    return {"job": job.id}


@router.get("/api/stacks/{name}/compose")
def stack_get_compose(name: str):
    d = stack_dir(name)
    f = find_compose(d)
    if not f:
        base, _ = stack_command(name)
        files = [base[i + 1] for i, x in enumerate(base) if x == "-f"]
        f = files[0] if files else None
    if not f:
        core.fail("Not found.", 404)
    with open(f, encoding="utf-8") as fh:
        return {"content": fh.read(), "path": f, "meta": read_meta(d)}


@router.put("/api/stacks/{name}/compose")
def stack_put_compose(name: str, data: dict = Body(...)):
    d = stack_dir(name)
    f = find_compose(d)
    if not f:
        core.fail("Only applications created in KanOS can be edited.", 404)
    content = data.get("content") or ""
    _validate_compose(content, d)
    shutil.copy2(f, f + ".bak")
    with open(f, "w", encoding="utf-8") as fh:
        fh.write(content)
    meta = read_meta(d)
    for key in ("title", "icon"):
        if data.get(key) is not None:
            meta[key] = data[key]
    if "web_port" in data:
        p = str(data.get("web_port") or "")
        meta["port"] = int(p) if p.isdigit() else None
    write_meta(d, meta)
    if data.get("apply"):
        job = _up_job(name, "Reinstall: %s" % name)
        return {"job": job.id}
    return {"ok": True}


def update_steps(name):
    """Update steps: we rebuild the on-premise services (refresh with the base image), download the rest."""
    f = find_compose(stack_dir(name))
    built = False
    if f:
        with open(f, encoding="utf-8") as fh:
            built = any(l.strip().startswith("build:") for l in fh)
    if built:
        return [["pull", "--ignore-buildable"], ["build", "--pull"], ["up", "-d", "--remove-orphans"]]
    return [["pull"], ["up", "-d", "--remove-orphans"]]


@router.post("/api/stacks/{name}/action")
def stack_action(name: str, data: dict = Body(...)):
    action = data.get("action")
    base, cwd = stack_command(name)
    steps = {
        "start": [["up", "-d"]],
        "stop": [["stop"]],
        "restart": [["restart"]],
        "down": [["down"]],
        "update": update_steps(name),
        "remove": [["down", "--remove-orphans"] + (["-v"] if data.get("volumes") else [])],
    }
    if action not in steps:
        core.fail("Unknown operation.")
    managed_dir = stack_dir(name) if find_compose(stack_dir(name)) else None
    if action == "remove" and not managed_dir:
        core.fail("External compose project cannot be deleted from here; use the 'Shutdown and Delete' (down) operation.")
    titles = {"start": "Start", "stop": "Stop", "restart": "Restart", "down": "Shutdown and deletion",
              "update": "Update", "remove": "Remove"}

    def work(job):
        if action in ("start", "restart", "update"):
            wait_for_engine(job)
        elif core.IS_WINDOWS and not engine_running():
            raise RuntimeError("Docker is not accessible. Install or start Docker Desktop.")
        for step in steps[action]:
            rc = core.stream_command(job, base + step, cwd=cwd)
            if rc != 0:
                raise RuntimeError("The operation failed (see the log).")
        if action == "update":
            core.stream_command(job, ["docker", "image", "prune", "-f"])
        if action in ("start", "restart", "update"):
            import firewall
            firewall.sync_ports_later(name)
        if action == "remove" and managed_dir:
            import firewall
            for line in firewall.close_app_ports(name):
                job.log(line)
            shutil.rmtree(managed_dir, ignore_errors=True)
            job.log("Application deleted. The data directories (bind mount) remained untouched.")
        job.log("Done.")

    job = core.jobs.start("%s: %s" % (titles[action], name), work, kind="docker")
    return {"job": job.id}


# ----------------------------------------------------------------- apps that follow their GitHub repository
# "follow" in the catalog: GitHub builds the image from every change of the repository; when it changes, the installed
# application is updated. A stopped application, or one whose image the user has set to something else, is left alone.
FOLLOW_RETRY = 6 * 3600  # the same image is not tried again sooner after a failed update


def _follow_compose(text, follow):
    """The compose text with the followed image, or None if the application uses another image."""
    images = app_images({"compose": text.splitlines()})
    if follow["image"] in images:
        return text
    if follow.get("was") in images:  # installed before it followed the repository
        return "\n".join(l.replace(follow["was"], follow["image"]) if l.split("image:", 1)[-1].strip() == follow["was"] else l
                         for l in text.split("\n"))
    return None


def _follow_changed(image, containers):
    """The digest of the image in the registry if a container runs another one, otherwise None."""
    c = client()
    repo = image.rsplit(":", 1)[0]
    # the name comes from the settings of the container: the list shows only an ID once the tag has moved on
    details = [c.api.inspect_container(x["id"]) for x in containers]
    details = [d for d in details if d["Config"]["Image"].split("@")[0].rsplit(":", 1)[0] == repo]
    if not details:
        return None
    digest = c.images.get_registry_data(image).id
    for d in details:
        if not any(x.endswith("@" + digest) for x in c.images.get(d["Image"]).attrs.get("RepoDigests") or []):
            return digest
    return None


def follow_repos():
    if not os.path.isdir(core.APPS_DIR) or not docker_available() or not client(required=False):
        return []
    apps = {a["id"]: a["follow"] for a in catalog()["apps"] if a.get("follow")}
    started, conts = [], list_containers()
    for name in sorted(os.listdir(core.APPS_DIR)):
        d = os.path.join(core.APPS_DIR, name)
        f, follow = find_compose(d), apps.get(read_meta(d).get("app_id"))
        if not f or not follow:
            continue
        with open(f, encoding="utf-8") as fh:
            text = fh.read()
        new = _follow_compose(text, follow)
        running = [c for c in conts if c["project"] == name and c["state"] == "running"]
        if new is None or not running:
            continue
        try:
            digest = _follow_changed(follow["image"], running)
        except Exception:  # no internet, or the registry does not answer: next time
            continue
        tried = (core.config.state("follow") or {}).get(name) or {}
        if not digest or (tried.get("digest") == digest and time.time() - tried.get("time", 0) < FOLLOW_RETRY):
            continue
        core.config.set_state("follow", dict(core.config.state("follow") or {}, **{name: {"digest": digest, "time": time.time()}}))
        if new != text:
            shutil.copy2(f, f + ".bak")
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(new)
        core.events.add("info", "Application update from its repository", "%s: %s" % (name, follow["repo"]), "docker")
        stack_action(name, {"action": "update"})
        started.append(name)
    return started


@router.get("/api/stacks/{name}/logs")
def stack_logs(name: str, tail: int = 300):
    base, cwd = stack_command(name)
    code, out, err = core.run(base + ["logs", "--no-color", "--tail", str(max(10, min(tail, 3000)))],
                              timeout=30, cwd=cwd)
    return {"logs": core.strip_ansi(out + err)}


# ----------------------------------------------------------------- app store

_catalog = None
# Docker Desktop has no real host network and no USB devices: the catalog names the ports to publish instead
# ("windows_ports"), what else differs ("windows_env", "windows_extra": Tailscale hands its traffic over to this
# computer, because its container is not on the host network), and leaves out what cannot work ("windows": false)
WINDOWS_NOTE = "On Windows, automatic discovery of devices on the network is not available - add them by IP address."

# The app store only installs from trusted sources. Order: exact prefix → publisher label.
# official: the project's official image; linuxserver: LinuxServer.io; docker: Docker Official Image
# community": widely used, open-source community image (marked separately).
TRUSTED_PUBLISHERS = {
    "lscr.io/linuxserver/": "linuxserver",
    "ghcr.io/immich-app/": "official", "ghcr.io/home-assistant/": "official", "ghcr.io/esphome/": "official",
    "ghcr.io/advplyr/": "official", "ghcr.io/open-webui/": "official", "ghcr.io/paperless-ngx/": "official",
    "ghcr.io/mealie-recipes/": "official", "ghcr.io/dgtlmoon/": "official", "ghcr.io/sysadminsmedia/": "official",
    "ghcr.io/lapi17/": "official", "ghcr.io/alexta69/": "official", "ghcr.io/flaresolverr/": "official", "ghcr.io/wg-easy/": "official",
    "ghcr.io/requarks/": "official", "ghcr.io/koush/": "official", "ghcr.io/gethomepage/": "official",
    "registry.gitlab.com/crafty-controller/": "official", "codeberg.org/forgejo/": "official",
    "docker.n8n.io/n8nio/": "official", "docker.io/valkey/": "official", "docker.io/library/": "docker",
    "jellyfin/": "official", "emby/": "official", "deluan/": "official", "fallenbagel/": "official",
    "photoprism/": "official", "nodered/": "official", "pihole/": "official", "adguard/": "official",
    "vaultwarden/": "official", "jc21/": "official", "louislam/": "official", "portainer/": "official",
    "gitea/": "official", "grafana/": "official", "corentinth/": "official", "ollama/": "official",
    "tailscale/": "official", "binwiederhier/": "official", "gotify/": "official", "freshrss/": "official",
    "sissbruecker/": "official", "neosmemo/": "official", "stirlingtools/": "official", "excalidraw/": "official",
    "bellamy/": "official", "amir20/": "official", "gotson/": "official", "jvmilazz0/": "official",
    "cloudflare/": "official", "owncast/": "official", "triliumnext/": "official", "joplin/": "official",
    "kanboard/": "official", "tombursch/": "official", "etherpad/": "official", "jgraph/": "official",
    "koenkk/": "official", "homebridge/": "official", "jenkins/": "official", "prom/": "official",
    "netdata/": "official", "vikunja/": "official", "nicolargo/": "official", "dpage/": "official", "2fauth/": "official",
    "itzg/": "community", "jlesage/": "community", "qmcgaw/": "community",
}
PUBLISHER_LABELS = {"official": "Official", "linuxserver": "LinuxServer.io", "docker": "Docker Official",
                    "community": "Community", "built": "Local build"}
BUILDS_DIR = os.path.join(core.APP_DIR, "builds")
LOCAL_IMAGE = "kanos-local/"  # KanOS images built on the server have the prefix image-


def build_dir(app):
    """The catalog app's build recipe (Dockerfile + supporting files), if available."""
    b = app.get("build")
    if not b or not re.match(r"^[a-z0-9-]+$", b):
        return None
    d = os.path.join(BUILDS_DIR, b)
    return d if os.path.isfile(os.path.join(d, "Dockerfile")) else None


def build_base_images(app):
    d = build_dir(app)
    if not d:
        return []
    with open(os.path.join(d, "Dockerfile"), encoding="utf-8") as f:
        return [l.split()[1] for l in f if l.strip().upper().startswith("FROM ") and len(l.split()) > 1]


def image_publisher(image):
    """The image source from the trusted list, or None if not enabled source."""
    img = image.split("@")[0]
    for prefix, kind in TRUSTED_PUBLISHERS.items():
        if img.startswith(prefix):
            return kind
    first = img.split("/")[0]
    if "/" not in img or (first in ("docker.io",) and img.count("/") == 1):
        return "docker"  # pl. postgres:16, redis:7 – Docker Official Images
    return None


def app_images(app):
    return [line.split("image:", 1)[1].strip() for line in app["compose"] if line.strip().startswith("image:")]


def app_publisher(app):
    kinds = set()
    for i in app_images(app):
        if i.startswith(LOCAL_IMAGE):
            # locally built: only with your own recipe, reliable base image and designated official download source
            bases = build_base_images(app)
            ok = bases and all(image_publisher(b) for b in bases) and app.get("build_source")
            kinds.add("built" if ok else None)
        else:
            kinds.add(image_publisher(i))
    if None in kinds:
        return None
    for k in ("built", "community", "linuxserver", "official", "docker"):
        if k in kinds:
            return k
    return None


def windows_compose(app):
    """The compose template for Docker Desktop: published ports instead of the host network, no mount propagation."""
    out = []
    for line in app["compose"]:
        if line.strip() == "network_mode: host":
            ports = app.get("windows_ports") or []
            pad = line[:len(line) - len(line.lstrip())]
            if ports:
                out += [pad + "ports:"] + [pad + "  - '%s'" % p for p in ports]
            continue
        out.append(line.replace(":ro,rslave", ":ro"))
        if line.strip() == "environment:" and app.get("windows_env"):
            pad = line[:len(line) - len(line.lstrip())]
            out += [pad + "  - '%s'" % e for e in app["windows_env"]]
    return out + list(app.get("windows_extra") or [])


def catalog():
    global _catalog
    if _catalog is None:
        with open(os.path.join(core.APP_DIR, "catalog.json"), encoding="utf-8") as f:
            data = json.load(f)
        # firewall: source app not allowed to be published
        apps = []
        for a in data["apps"]:
            if core.IS_WINDOWS:
                if a.get("windows") is False:
                    continue
                a["compose"] = windows_compose(a)
                if a.get("windows_discovery"):
                    a["note"] = WINDOWS_NOTE
            pub = app_publisher(a)
            if pub:
                a["publisher"] = pub
                a["publisher_label"] = PUBLISHER_LABELS[pub]
                a["images"] = app_images(a)
                if pub == "built":
                    a["images"] = ["base image: " + ", ".join(build_base_images(a)), "program: " + a["build_source"]]
                apps.append(a)
        data["apps"] = apps
        _catalog = data
    return _catalog


def _defaults():
    uid, gid = core.first_user_ids()
    return {"DATA_ROOT": core.config.settings.get("data_root") or "/DATA", "TZ": core.local_timezone(),
            "PUID": str(uid), "PGID": str(gid)}


@router.get("/api/appstore")
def appstore():
    cat = catalog()
    installed = {}
    if os.path.isdir(core.APPS_DIR):
        for name in os.listdir(core.APPS_DIR):
            meta = read_meta(os.path.join(core.APPS_DIR, name))
            if meta.get("app_id"):
                installed.setdefault(meta["app_id"], []).append(name)
    return {"apps": cat["apps"], "categories": cat["categories"], "defaults": _defaults(), "installed": installed}


def _find_app(app_id):
    for a in catalog()["apps"]:
        if a["id"] == app_id:
            return a
    core.fail("Unknown application.", 404)


def _clean_value(field, value):
    value = str(value if value is not None else "").strip()
    ftype = field.get("type", "text")
    label = field.get("label", field["key"])
    if ftype == "path" and core.IS_WINDOWS:
        value = value.replace("\\", "/")  # D:\Media → D:/Media (Docker Desktop accepts forward slashes)
    if any(c in value for c in "\"'\\\n\r\t{}"):
        core.fail("%s: must not contain quotes, apostrophes, curly braces, backslashes or line breaks."
                  % label)
    if ftype == "port":
        if not value.isdigit() or not 1 <= int(value) <= 65535:
            core.fail("%s: invalid port." % label)
    elif ftype == "path":
        win = core.IS_WINDOWS and re.match(r"^[A-Za-z]:(/|$)", value)
        if not (value.startswith("/") or win) or "//" in value or "/../" in value + "/":
            core.fail("%s: a valid absolute path is required." % label)
        value = value.rstrip("/") or "/"
        if win and len(value) == 2:
            value += "/"
    elif not value and field.get("required", True):
        core.fail("%s: required field." % label)
    if value and field.get("min") and len(value) < int(field["min"]):
        core.fail("%s: at least %s characters required." % (label, field["min"]))
    return value.replace("$", "$$")  # a compose custom variable substitution


def _fill(text, ctx):
    for key, val in ctx.items():
        text = text.replace("{{%s}}" % key, val)
    return text


def render(app, name, values):
    ctx = dict(_defaults())
    ctx["NAME"] = name
    ctx["SECRET"] = secrets.token_hex(24)
    ctx["APPKEY"] = "base64:" + base64.b64encode(secrets.token_bytes(32)).decode()
    ctx["HOSTIP"] = sysinfo.primary_ip()
    base = dict(ctx)
    for field in app.get("fields", []):
        raw = values.get(field["key"])
        if raw is None or (str(raw).strip() == "" and field.get("type") in ("port", "path")):
            raw = _fill(field.get("default", ""), base)
        ctx[field["key"]] = _clean_value(field, raw)
    compose = app["compose"]
    text = "\n".join(compose) + "\n" if isinstance(compose, list) else compose
    return _fill(text, ctx), ctx


def _make_dirs(path, uid, gid):
    """Create folder; the newly created subvolumes are owned by the PUID/PGID user."""
    missing = []
    p = path
    while p and p != "/" and not os.path.exists(p):
        missing.append(p)
        p = os.path.dirname(p)
    os.makedirs(path, exist_ok=True)
    if core.IS_LINUX and os.geteuid() == 0:
        for m in missing:
            try:
                os.chown(m, uid, gid)
            except OSError:
                pass


@router.post("/api/appstore/render")
def appstore_render(data: dict = Body(...)):
    app = _find_app(data.get("app_id"))
    name = str(data.get("name") or app["id"])
    stack_dir(name)
    text, _ = render(app, name, data.get("fields") or {})
    return {"compose": text}


@router.post("/api/appstore/check")
def appstore_check(data: dict = Body(...)):
    """Pre-installation check: occupied ports and existing data folders (e.g., previous CasaOS installation)."""
    app = _find_app(data.get("app_id"))
    name = str(data.get("name") or app["id"]).strip()
    stack_dir(name)
    _text, ctx = render(app, name, data.get("fields") or {})
    existing, busy_ports = [], []
    for field in app.get("fields", []):
        if field.get("type") == "path":
            p = ctx[field["key"]].replace("$$", "$")
            try:
                if os.path.isdir(p) and os.listdir(p):
                    existing.append({"label": field.get("label"), "path": p})
            except OSError:
                pass
    busy = used_ports()
    for field in app.get("fields", []):
        if field.get("type") == "port" and int(ctx[field["key"]]) in busy:
            busy_ports.append(int(ctx[field["key"]]))
    for p in app.get("open_ports", []):
        num = int(str(p).split("/")[0])
        if num in busy:
            busy_ports.append(num)
    return {"existing": existing, "busy_ports": sorted(set(busy_ports))}


def sensitive_host_path(p):
    """Host folder whose mounting into a container amounts to control over the machine (system folders, their
    parents, home folders with .ssh / shell start-up files)."""
    import files
    if core.IS_WINDOWS and re.match(r"^[A-Za-z]:", p):
        w = os.path.normpath(p.replace("/", "\\"))
        if len(w) <= 3 or files.is_system_path(w):  # a whole drive, Windows, Program Files, AppData, .ssh
            return True
        if any(os.path.normcase(d).startswith(os.path.normcase(w).rstrip("\\") + "\\") for d in files.WIN_SYSTEM_DIRS):
            return True
        parts = [x for x in w.split("\\") if x]
        return len(parts) <= 3 and len(parts) >= 2 and parts[1].lower() == "users"  # C:\Users, C:\Users\<name>
    if core.IS_WINDOWS and ("pipe" in p.lower() and p.startswith(("//", "\\\\"))):
        return True  # the Docker engine's named pipe
    if core.IS_WINDOWS and p.startswith(("/", "\\")):
        return True  # /c/Windows, /host_mnt/c, \\\\?\\C:: other names of the drives, or the inside of the virtual machine
    p = os.path.normpath(p)
    if re.match(r"^/dev/(tty(USB|ACM|AMA)\d+|serial/by-id/[^/]+)$", p):  # a serial adapter (e.g. Zigbee stick) is fine
        return False
    if p == "/" or files.is_system_path(p) or any(p == r or p.startswith(r + "/") for r in ("/run", "/var/run")):
        return True
    if any(s.startswith(p.rstrip("/") + "/") for s in files.SYSTEM_PREFIXES):
        return True
    parts = [x for x in p.split("/") if x]
    return parts[:1] == ["home"] and len(parts) <= 2


@router.post("/api/appstore/install")
def appstore_install(request: Request, data: dict = Body(...)):
    app = _find_app(data.get("app_id"))
    name = str(data.get("name") or app["id"]).strip()
    d = stack_dir(name)
    if not compose_cmd():
        core.fail("Docker / docker compose is not installed. Install it from the Docker website.")
    if os.path.exists(d) or name in {c["project"] for c in list_containers()}:
        core.fail("An application with the name '%s' already exists. Provide a different name." % name, 409)
    if any(c["name"] == name for c in list_containers()):
        core.fail("A container with the name '%s' already exists. Please provide a different name." % name, 409)
    values = data.get("fields") or {}
    text, ctx = render(app, name, values)
    if data.get("compose"):
        # An edited compose file is the same as a custom application (POST /api/stacks): password confirmation
        core.require_elevated(request)
        text = str(data["compose"])
    if any(f.get("type") == "path" and sensitive_host_path(ctx[f["key"]].replace("$$", "$")) for f in app.get("fields", [])):
        core.require_elevated(request)
    client()
    require_linux_containers()
    busy = used_ports()
    for field in app.get("fields", []):
        if field.get("type") == "port" and int(ctx[field["key"]]) in busy:
            core.fail("The %s port is already in use on this machine. Choose another." % ctx[field["key"]], 409)
    for p in app.get("open_ports", []):
        if int(str(p).split("/")[0]) in busy:
            core.fail("The %s port is already in use – likely another application is running (e.g., under CasaOS). "
                      "Unmount it first." % p, 409)
    os.makedirs(d)
    try:
        if build_dir(app):  # local app: the recipe goes into the application folder (build: ./build)
            shutil.copytree(build_dir(app), os.path.join(d, "build"))
        _validate_compose(text, d)
    except Exception:
        shutil.rmtree(d, ignore_errors=True)
        raise
    with open(os.path.join(d, "docker-compose.yml"), "w", encoding="utf-8") as f:
        f.write(text)
    web = app.get("web") or {}
    port = None
    if web.get("port_field"):
        port = int(ctx.get(web["port_field"]))
    elif web.get("port"):
        port = int(web["port"])
    write_meta(d, {"app_id": app["id"], "title": app["title"], "icon": app.get("icon", ""), "port": port,
                   "path": web.get("path", "/"), "scheme": web.get("scheme", "http"), "noweb": not web,
                   "installed": time.time(), "note": app.get("note")})
    prepare_data_root()
    puid, pgid = core.first_user_ids()
    for field in app.get("fields", []):
        if field.get("type") == "path" and field.get("create", True):
            uid, gid = puid, pgid
            if field.get("chown"):  # pl. an image that runs with a fixed UID (n8n: 1000)
                uid, gid = (int(x) for x in str(field["chown"]).split(":"))
            base = ctx[field["key"]].replace("$$", "$")
            try:
                _make_dirs(base, uid, gid)
                for sub in field.get("subdirs", []):  # pre-created subfolders with the same owner
                    _make_dirs(os.path.join(base, sub), uid, gid)
            except OSError:
                pass
    job = _up_job(name, "Installing: %s" % app["title"], app.get("open_ports"))
    return {"job": job.id, "name": name}


# tiles for the home page

@router.get("/api/apps/tiles")
def tiles():
    conts = list_containers()
    by_project = {}
    for c in conts:
        if c["project"]:
            by_project.setdefault(c["project"], []).append(c)
    out, managed = [], set()
    if os.path.isdir(core.APPS_DIR):
        for name in sorted(os.listdir(core.APPS_DIR)):
            d = os.path.join(core.APPS_DIR, name)
            if not os.path.isdir(d) or not find_compose(d):
                continue
            managed.add(name)
            meta = read_meta(d)
            s = _stack_summary(name, meta, by_project.get(name, []), True)
            port = None if meta.get("noweb") else (meta.get("port") or (s["ports"][0] if s["ports"] else None))
            out.append({"name": name, "title": s["title"], "icon": s["icon"], "port": port,
                        "path": s["web_path"], "scheme": s["scheme"], "state": s["state"], "stack": name})
    import csettings
    for c in conts:
        if c["project"] in managed:
            continue
        files = [f for f in (c["labels"].get("com.docker.compose.project.config_files") or "").split(",") if f]
        main = csettings.casaos_meta(files[0]).get("main") if files else None
        if main and c["service"] and c["service"] != main:
            continue  # multiple container CasaOS app only the main service has a tile
        meta = csettings.container_meta(c["name"], c["labels"], c["ports"])
        if not meta.get("port"):
            continue
        image = c["image"].split("@")[0].split("/")[-1].split(":")[0]
        scheme = meta.get("scheme") or ("https" if meta["port"] in (443, 8443, 9443) else "http")
        out.append({"name": c["name"], "title": meta.get("title") or c["name"], "icon": meta.get("icon") or image,
                    "port": meta["port"], "path": meta.get("path") or "/", "scheme": scheme, "state": c["state"],
                    "container": c["id"]})
    return {"tiles": out}
