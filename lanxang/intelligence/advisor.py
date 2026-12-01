"""
The model advisor, step 1: find out what the AI machine has (GPU memory, RAM) so a model can be suggested for it.

Where the numbers come from, in order: the machine Lanxang itself runs on, a machine already under Updates (its
lanxang-update-status script reports gpus and RAM), or a dropdown choice the owner makes when Lanxang can't read the
machine. The answer is saved as the posture status "ai_hardware", so the Setup panel reads it without re-probing.
"""

import ipaddress
import socket
import subprocess
from pathlib import Path
from urllib.parse import urlparse

from lanxang.posture.store import PostureStore

STATUS = "ai_hardware"
NO_GPU = "no GPU visible from where Lanxang runs (normal in Docker)"
LOOPBACK = {"localhost", "127.0.0.1", "::1", "host.docker.internal"}

# (key, label, gb, unified): the dropdown for a machine Lanxang can't read.
MANUAL = (
    ("cpu", "CPU only", 0, False),
    ("6", "6 GB GPU", 6, False),
    ("8", "8 GB GPU", 8, False),
    ("12", "12 GB GPU", 12, False),
    ("16", "16 GB GPU", 16, False),
    ("24", "24 GB GPU", 24, False),
    ("32", "32 GB GPU", 32, False),
    ("48", "48 GB GPU", 48, False),
    ("unified", "64-128 GB unified memory", 64, True),
)

# These chips share one pool of memory with the CPU, so "VRAM" isn't the limit. A name list: it only knows the
# parts below, extend it as machines appear.
UNIFIED_NAMES = ("gb10", "radeon 8060s", "radeon 8050s", "radeon 890m")


def is_unified(gpus):

    return any(name in (gpu.get("name") or "").lower() for gpu in gpus for name in UNIFIED_NAMES)


def _hardware(gpus, ram_mb, source, machine, now):

    return {"gpus": gpus, "ram_mb": ram_mb, "unified": is_unified(gpus), "source": source, "machine": machine,
            "at": now.isoformat(timespec="seconds")}


def local_ips():
    """Lanxang's own IPv4 addresses (the scan's helper, so both agree on what "this machine" is)."""

    from lanxang.devices.ports import _local_ips

    return _local_ips()


def _same_machine(a, b):
    """Two names that resolve to one address are one machine."""

    try:
        return socket.gethostbyname(a) == socket.gethostbyname(b)
    except OSError:
        return False


def target(settings):
    """("local", None) | ("ssh", UpdateHost) | ("none", reason): which machine runs the AI, and can Lanxang read it."""

    hostname = (urlparse(settings.intelligence.ollama_host).hostname or "").lower()
    if hostname in LOOPBACK or hostname in local_ips():
        return "local", None
    for host in settings.updates.hosts:
        if host.host.lower() == hostname or (hostname and _same_machine(host.host, hostname)):
            return "ssh", host

    return "none", "the AI machine isn't one Lanxang can read; add it under Updates or choose below"


def _nvidia(run):
    """GPUs from nvidia-smi; a line whose total isn't a number (a failure message, [N/A]) isn't a GPU."""

    try:
        result = run(["nvidia-smi", "--query-gpu=name,memory.total,memory.used", "--format=csv,noheader,nounits"],
                     capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return []
    gpus = []
    for line in (result.stdout or "").splitlines()[:8]:
        name, _, rest = line.partition(",")
        total, _, used = rest.partition(",")
        if name.strip() and total.strip().isdigit():
            gpus.append({"name": name.strip(), "memory_mb": int(total), "used_mb": int(used) if used.strip().isdigit() else None})

    return gpus


def _read_int(path):
    try:
        text = path.read_text().strip()
    except OSError:
        return None

    return int(text) if text.isdigit() else None


def _amd(root):
    """AMD GPUs from the kernel's VRAM files (bytes there, megabytes here)."""

    gpus = []
    for card in sorted(Path(root or "/").glob("sys/class/drm/card*/device")):
        total, used = _read_int(card / "mem_info_vram_total"), _read_int(card / "mem_info_vram_used")
        if total is not None:
            gpus.append({"name": "AMD GPU", "memory_mb": total // 1048576,
                         "used_mb": None if used is None else used // 1048576})

    return gpus


def _ram_mb(root):
    try:
        for line in (Path(root or "/") / "proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass

    return None


def read_local(run=subprocess.run, root="", now=None):
    """
    This machine's hardware, read the way the script reads a remote one. Any GPU it can see is reported, even in a
    container. No GPU inside a container proves nothing (the container just can't see it), so that is a reason, not
    "CPU only"; outside a container it is a real CPU-only box.
    """

    from lanxang.clock import utcnow

    gpus = _nvidia(run) + _amd(root)
    if not gpus and (Path(root or "/") / ".dockerenv").exists():
        return None, NO_GPU

    return _hardware(gpus, _ram_mb(root), "local", "this machine", now or utcnow()), None


def detect(settings, *, now, store=None, updates=None, check=None, local=None):
    """(Hardware, None) or (None, reason). An ssh machine is refreshed now and saved to the Updates store too."""

    kind, found = target(settings)
    if kind == "none":
        return None, found
    if kind == "local":
        hardware, reason = (local or (lambda: read_local(now=now)))()
    else:
        from lanxang.updates import UpdateStore, collect

        payload, error = (check or collect.check_ssh)(found)
        (updates or UpdateStore()).save(found.name, "ssh", payload or {}, error, now)
        if error:
            return None, f"couldn't read {found.name}: {error}"
        found_hw = payload.get("hardware")
        if found_hw is None:
            return None, f"update lanxang-update-status on {found.name} to report its GPU and memory"
        hardware, reason = _hardware(found_hw["gpus"], found_hw["ram_mb"], "ssh", found.name, now), None
    if hardware is None:
        return None, reason
    (store or PostureStore()).set_status(STATUS, True, hardware, now)

    return hardware, None


def choose(key, now, store=None):
    """The dropdown's answer, saved like a detected one. RAM isn't asked, so it stays None."""

    for k, label, gb, unified in MANUAL:
        if k == key:
            gpus = [{"name": label, "memory_mb": gb * 1024, "used_mb": None}] if gb and not unified else []
            hardware = _hardware(gpus, gb * 1024 if unified else None, "you", label, now)
            hardware["unified"] = unified
            (store or PostureStore()).set_status(STATUS, True, hardware, now)

            return hardware
    raise ValueError(f"unknown hardware choice: {key}")


def saved(store=None):

    status = (store or PostureStore()).statuses().get(STATUS)

    return status["detail"] if status and status["ok"] else None
