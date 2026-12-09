import json
import socket
import urllib.parse

import docker


def get_client(node=None):
    """
    node, when given (a FleetNode), connects to that node's remote
    Docker daemon over SSH instead of the local one - docker-py's own
    ssh:// transport (requires paramiko; use_ssh_client=True makes it
    shell out to the system ssh binary for the actual connection
    rather than paramiko's own implementation, matching how the rest
    of lanxang/fleet/ already connects).
    """

    try:
        if node:
            return docker.DockerClient(
                base_url=f"ssh://{node.user}@{node.host}:{node.port}",
                use_ssh_client=True
            )

        return docker.from_env()

    except Exception:
        return None



def reachable_url(url, client=None, resolve=socket.getaddrinfo):
    """url as this process can reach it. lanxang-scan runs on the host network, where a compose service name
    (http://jellyfin:8096) doesn't resolve: then use the port that container (or compose service) publishes on
    the host. Anything else, or no Docker, leaves the url as it is."""

    parts = urllib.parse.urlsplit(url)
    try:
        resolve(parts.hostname, None)
        return url
    except OSError:
        pass
    port = parts.port or (443 if parts.scheme == "https" else 80)
    try:
        client = client or get_client()
        try:
            container = client.containers.get(parts.hostname)
        except Exception:
            found = client.containers.list(filters={"label": f"com.docker.compose.service={parts.hostname}"})
            container = found[0] if found else None
        bound = (container.ports.get(f"{port}/tcp") if container else None) or []
    except Exception:
        return url
    for binding in bound:
        ip = binding.get("HostIp") or "0.0.0.0"
        if ":" not in ip and binding.get("HostPort"):
            return parts._replace(netloc=f"{'127.0.0.1' if ip == '0.0.0.0' else ip}:{binding['HostPort']}").geturl()
    return url


def collect_containers():

    client = get_client()

    if not client:
        return {
            "available": False,
            "containers": []
        }


    containers = []

    for container in client.containers.list(
        all=True
    ):

        containers.append(
            {
                "name": container.name,
                "image": container.image.tags,
                "status": container.status,
                "id": container.short_id,
            }
        )


    return {
        "available": True,
        "containers": containers
    }


def get_container_info(name, node=None):

    client = get_client(node)

    if not client:
        return {
            "found": False,
            "error": "Docker unavailable"
        }

    try:
        container = client.containers.get(name)

    except docker.errors.NotFound:
        return {
            "found": False,
            "error": f"No container named '{name}' found"
        }

    host_config = container.attrs.get("HostConfig", {})

    # `docker run --cpus` (the common path) sets NanoCpus, not
    # CpuPeriod/CpuQuota - confirmed against a real container: `docker
    # inspect` shows CpuPeriod=0/CpuQuota=0 even though a real limit is
    # enforced (cAdvisor reads the actual kernel cgroup values and
    # reports the equivalent CpuQuota/CpuPeriod correctly - it's only
    # this HostConfig field in `docker inspect` that doesn't reflect
    # NanoCpus back into the legacy fields). CpuPeriod/CpuQuota are the
    # fallback for a limit set that way directly instead.
    nano_cpus = host_config.get("NanoCpus") or 0
    cpu_period = host_config.get("CpuPeriod") or 0
    cpu_quota = host_config.get("CpuQuota") or 0
    memory = host_config.get("Memory") or 0

    if nano_cpus:
        cpu_limit_cores = nano_cpus / 1_000_000_000

    elif cpu_quota and cpu_period:
        cpu_limit_cores = cpu_quota / cpu_period

    else:
        cpu_limit_cores = None

    return {
        "found": True,
        "name": container.name,
        "image": container.image.tags,
        "status": container.status,
        "cpu_limit_cores": cpu_limit_cores,
        "memory_limit_bytes": memory if memory else None,
    }


def restart_container(name, node=None):

    client = get_client(node)

    if not client:
        return {
            "success": False,
            "error": "Docker unavailable"
        }

    try:
        container = client.containers.get(name)

    except docker.errors.NotFound:
        return {
            "success": False,
            "error": f"No container named '{name}' found"
        }

    previous_status = container.status

    try:
        container.restart()

    except Exception as error:
        return {
            "success": False,
            "error": str(error)
        }

    return {
        "success": True,
        "previous_status": previous_status
    }


def resize_container(name, cpus=None, mem_limit=None, node=None):
    """
    Live-update a container's CPU/memory limit - no restart. Only
    includes the fields actually given, so a cpus-only resize doesn't
    touch memory at all, and vice versa.

    Deliberately does NOT use docker-py's container.update() /
    cpu_period+cpu_quota - verified against a real container created
    the standard way (`docker run --cpus=0.5`, which is what `docker
    ps`/`docker run` actually do): Docker sets NanoCPUs, not
    CpuPeriod/CpuQuota, and the daemon then rejects a period/quota
    update on that same container with a real 409 Conflict
    ("CPU Period cannot be updated as NanoCPUs has already been
    set"). docker-py's container.update() wrapper has no NanoCPUs
    parameter at all (confirmed against the installed docker-py 7.2.0
    - its update_container() signature simply doesn't accept it), so
    this posts the raw Docker Engine API request directly instead,
    reusing docker-py's own session/transport (client.api, a
    requests.Session with the Docker socket adapter already
    registered) rather than adding a new HTTP dependency or shelling
    out to the docker CLI. docker.utils.parse_bytes() (the same public
    helper container.update() uses internally) parses a human memory
    string ("512m", "1g") into raw bytes for the request body.
    """

    client = get_client(node)

    if not client:
        return {
            "success": False,
            "error": "Docker unavailable"
        }

    try:
        container = client.containers.get(name)

    except docker.errors.NotFound:
        return {
            "success": False,
            "error": f"No container named '{name}' found"
        }

    body = {}

    if cpus is not None:
        body["NanoCPUs"] = int(cpus * 1_000_000_000)

    if mem_limit is not None:
        body["Memory"] = docker.utils.parse_bytes(mem_limit)

    try:
        response = client.api.post(
            f"{client.api.base_url}/containers/{container.id}/update",
            data=json.dumps(body),
            headers={"Content-Type": "application/json"}
        )

        response.raise_for_status()

    except Exception as error:
        return {
            "success": False,
            "error": str(error)
        }

    return {
        "success": True
    }


def stop_container(name, node=None):

    client = get_client(node)

    if not client:
        return {
            "success": False,
            "error": "Docker unavailable"
        }

    try:
        container = client.containers.get(name)

    except docker.errors.NotFound:
        return {
            "success": False,
            "error": f"No container named '{name}' found"
        }

    previous_status = container.status

    try:
        container.stop()

    except Exception as error:
        return {
            "success": False,
            "error": str(error)
        }

    return {
        "success": True,
        "previous_status": previous_status
    }


def get_container_logs(name, tail=100):

    client = get_client()

    if not client:
        return {
            "found": False,
            "error": "Docker unavailable"
        }

    try:
        container = client.containers.get(name)

    except docker.errors.NotFound:
        return {
            "found": False,
            "error": f"No container named '{name}' found"
        }

    try:
        raw = container.logs(
            tail=tail,
            timestamps=False
        )

    except Exception as error:
        return {
            "found": False,
            "error": str(error)
        }

    return {
        "found": True,
        "name": container.name,
        "logs": raw.decode("utf-8", errors="replace")
    }


def search_container_logs(name, pattern, since_minutes=1440, max_matches=25):
    """
    grep for a container's log: every line matching `pattern` (regex,
    case-insensitive; an invalid regex is searched as plain text) within
    the last `since_minutes`. Returns the total count plus the most recent
    matches - "how often, since when" is usually the diagnosis (0 kills
    for 9 days, then 282 today), not any single line.
    """

    import re
    import time

    client = get_client()

    if not client:
        return {
            "found": False,
            "error": "Docker unavailable"
        }

    try:
        container = client.containers.get(name)

    except docker.errors.NotFound:
        return {
            "found": False,
            "error": f"No container named '{name}' found"
        }

    try:
        regex = re.compile(pattern, re.IGNORECASE)

    except re.error:
        regex = re.compile(re.escape(pattern), re.IGNORECASE)

    minutes = max(1, min(int(since_minutes or 1440), 7 * 1440))

    try:
        raw = container.logs(
            since=int(time.time()) - minutes * 60,
            timestamps=True
        )

    except Exception as error:
        return {
            "found": False,
            "error": str(error)
        }

    matches = [
        line[:300]
        for line in raw.decode("utf-8", errors="replace").splitlines()
        if regex.search(line)
    ]

    return {
        "found": True,
        "name": container.name,
        "pattern": pattern,
        "since_minutes": minutes,
        "total_matches": len(matches),
        "first_match": matches[0][:40] if matches else None,
        "matches": matches[-max(1, min(int(max_matches), 200)):]
    }
