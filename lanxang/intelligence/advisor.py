"""
The model advisor, step 1: find out what the AI machine has (GPU memory, RAM) so a model can be suggested for it.

Where the numbers come from, in order: the machine Lanxang itself runs on, a machine already under Updates (its
lanxang-update-status script reports gpus and RAM), or a dropdown choice the owner makes when Lanxang can't read the
machine. The answer is saved as the posture status "ai_hardware", so the Setup panel reads it without re-probing.
"""

import socket
import subprocess
from pathlib import Path
from urllib.parse import urlparse

from lanxang.intelligence.evals import LABELS, same_model
from lanxang.posture.store import PostureStore

STATUS = "ai_hardware"
NO_GPU = ("no GPU visible from Lanxang's container - list this machine under Updates (Setup \u2192 Updates) or "
          "choose below")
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


# An AMD chip built into the CPU (an APU) reports only the small slice of RAM the firmware sets aside as "VRAM",
# while models really load into the shared pool. The kernel files don't name the chip, so this is a guess: a tiny
# VRAM figure next to a lot of RAM. It misreads a machine with an old low-end AMD card and 32 GB+ of RAM as
# unified, and misses an APU whose firmware reserves 4 GB or more; the "Not right?" choice covers both.
APU_VRAM_MB = 4096
APU_RAM_MB = 32 * 1024


def likely_apu(gpus, ram_mb):

    return bool(ram_mb and ram_mb >= APU_RAM_MB) and any(
        gpu.get("name") == "AMD GPU" and gpu.get("memory_mb") is not None and gpu["memory_mb"] < APU_VRAM_MB
        for gpu in gpus)


def _hardware(gpus, ram_mb, source, machine, now):

    return {"gpus": gpus, "ram_mb": ram_mb, "unified": is_unified(gpus) or likely_apu(gpus, ram_mb),
            "source": source, "machine": machine, "at": now.isoformat(timespec="seconds")}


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


def _is_this_machine(address, ips):
    """An Updates address that points back at the machine Lanxang runs on (by name, loopback or IP)."""

    address = address.lower()
    if address in LOOPBACK or address in ips:
        return True
    if address in {socket.gethostname().lower(), socket.getfqdn().lower()}:
        return True
    try:
        return socket.gethostbyname(address) in ips
    except OSError:
        return False


def this_machine_host(settings):
    """
    The Updates entry for the machine Lanxang itself runs on, or None. The shipped compose file runs Lanxang in a
    container on the host network, so Ollama on "localhost" is the same box, but the container can't see its GPU;
    reading that box over SSH (as Updates already does) gets the real numbers.
    """

    ips = local_ips()

    return next((host for host in settings.updates.hosts if _is_this_machine(host.host, ips)), None)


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
    """
    GPUs from nvidia-smi; a line whose total isn't a number (a failure message, [N/A]) isn't a GPU - except a
    unified-memory chip (GB10), which has no VRAM of its own and reports "[N/A]". It is kept with memory unknown, so
    its name marks the machine as unified.
    """

    try:
        result = run(["nvidia-smi", "--query-gpu=name,memory.total,memory.used", "--format=csv,noheader,nounits"],
                     capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return []
    gpus = []
    for line in (result.stdout or "").splitlines()[:8]:
        name, _, rest = line.partition(",")
        total, _, used = rest.partition(",")
        name, total, used = name.strip(), total.strip(), used.strip()
        if name and total.isdigit():
            gpus.append({"name": name, "memory_mb": int(total), "used_mb": int(used) if used.isdigit() else None})
        elif name and total == "[N/A]" and is_unified([{"name": name}]):
            gpus.append({"name": name, "memory_mb": None, "used_mb": None})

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


def _read_ssh(host, now, updates, check):
    """An Updates machine read now; the answer is saved to the Updates store too."""

    from lanxang.updates import UpdateStore, collect

    payload, error = (check or collect.check_ssh)(host)
    (updates or UpdateStore()).save(host.name, "ssh", payload or {}, error, now)
    if error:
        return None, f"couldn't read {host.name}: {error}"
    found_hw = payload.get("hardware")
    if found_hw is None:
        return None, f"update lanxang-update-status on {host.name} to report its GPU and memory"

    return _hardware(found_hw["gpus"], found_hw["ram_mb"], "ssh", host.name, now), None


def detect(settings, *, now, store=None, updates=None, check=None, local=None):
    """
    (Hardware, None) or (None, reason). A local read that sees no GPU from inside a container falls back to this
    same machine's Updates entry over SSH, when there is one.
    """

    kind, found = target(settings)
    if kind == "none":
        return None, found
    if kind == "local":
        hardware, reason = (local or (lambda: read_local(now=now)))()
        same = this_machine_host(settings) if reason == NO_GPU else None
        if same is not None:
            hardware, reason = _read_ssh(same, now, updates, check)
    else:
        hardware, reason = _read_ssh(found, now, updates, check)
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


# Room the operating system, the display and Ollama's own overhead keep for themselves.
HEADROOM_GB = 1.5
UNIFIED_SHARE = 0.75
RAM_RESERVE_GB = 4


def _ram_gb(hw):
    """RAM in GB; unknown (a GPU size picked by hand) counts as none, so a guess never promises spill-over room."""

    return (hw.get("ram_mb") or 0) / 1024


def usable_gb(hw):
    """Memory a model can really use: a share of the shared pool, or all GPU memory minus headroom."""

    if hw.get("unified"):
        return UNIFIED_SHARE * _ram_gb(hw)
    total = sum(gpu.get("memory_mb") or 0 for gpu in hw.get("gpus") or []) / 1024

    return max(total - HEADROOM_GB, 0.0) if total else 0.0


def fit(memory_gb, hw):
    """"fits" in GPU memory, "slow" when it must spill into RAM, None when it can't run here at all."""

    usable = usable_gb(hw)
    if memory_gb <= usable:
        return "fits"
    spill = _ram_gb(hw) - RAM_RESERVE_GB if hw.get("unified") else usable + max(_ram_gb(hw) - RAM_RESERVE_GB, 0)

    return "slow" if memory_gb <= spill else None


def free_gb(hw):
    """GPU memory nobody is using right now; None when the machine doesn't report usage."""

    gpus = [gpu for gpu in hw.get("gpus") or [] if gpu.get("used_mb") is not None and gpu.get("memory_mb") is not None]
    if not gpus:
        return None

    return sum(gpu["memory_mb"] - gpu["used_mb"] for gpu in gpus) / 1024


def own_results(statuses, prefix="analyst_test"):
    """The owner's own test runs ({model: result}) from posture statuses saved as <prefix>:<model>
    (analyst_test, or chat_test for the chat suite)."""

    found = {}
    for source, row in statuses.items():
        if source.startswith(prefix + ":") and row.get("ok", True) and isinstance(row.get("detail"), dict) \
                and {"overall", "label"} <= row["detail"].keys():
            found[source.partition(":")[2]] = {**row["detail"], "date": row["updated_at"].date().isoformat()}

    return found


def _chat(entry, own_chat):
    """The chat rating: the owner's own chat test, else the scorecard's, else None (not measured)."""

    mine = own_chat.get(entry["model"])
    rated = mine or entry.get("chat")
    return {"overall": rated["overall"], "label": rated["label"], "own": bool(mine),
            "date": mine.get("date") if mine else None} if rated else None


def _row(entry, hw, own, installed, own_chat):

    mine = own.get(entry["model"])
    rated = mine or entry

    return {"model": entry["model"], "memory_gb": entry["memory_gb"], "overall": rated["overall"],
            "label": rated["label"], "median_seconds": rated.get("median_seconds", entry.get("median_seconds")),
            "fit": fit(entry["memory_gb"], hw),
            "installed": None if installed is None else any(_named(name, entry["model"]) for name in installed),
            "own": {"overall": mine["overall"], "label": mine["label"], "date": mine.get("date")} if mine else None,
            "chat": _chat(entry, own_chat)}


def _overall_label(row, with_chat=True):
    """(label, score) a suggestion goes by: the weaker of the analyst and chat labels and the mean score, since
    one model serves both; the analyst's alone when chat isn't measured for every row (comparing one model's two
    scores with another's one would favour whichever was never chat-tested)."""

    if not (with_chat and row["chat"]):
        return row["label"], row["overall"]
    label = max(row["label"], row["chat"]["label"], key=LABELS.index)
    return label, (row["overall"] + row["chat"]["overall"]) / 2


def _named(name, model):

    return same_model({"name": name}, model)


def _suggest(rows, with_chat):
    """(suggested, runner_up, why): the best Recommended that fits, else the best Usable that fits."""

    fits = [row for row in rows if row["fit"] == "fits"]
    best = [row for row in fits if _overall_label(row, with_chat)[0] == "Recommended"]
    why = None
    if not best:
        best = [row for row in fits if _overall_label(row, with_chat)[0] == "Usable"]
        why = "No Recommended model fits; this is the best that does (Usable)."
    if not best:
        return None, None, ("No model that fits rates Usable or better." if fits
                            else "No rated model fits this machine's memory.")
    top = max(best, key=lambda row: _overall_label(row, with_chat)[1])
    faster = [row for row in best if row is not top and row["median_seconds"] is not None
              and (top["median_seconds"] is None or row["median_seconds"] < top["median_seconds"])]

    return top, min(faster, key=lambda row: row["median_seconds"]) if faster else None, why


def advise(hw, scorecard, own, installed, own_chat=None):
    """
    What to run on this machine. `own` is own_results(); `installed` is Ollama's model names, None when it can't be
    asked. Only the shipped scorecard's models are rated; an installed name outside it is listed as unrated, with
    the owner's own test result when there is one (shown only: a suggestion needs the scorecard's memory size).
    """

    own_chat = own_chat or {}
    rows = [_row(entry, hw, own, installed, own_chat) for entry in scorecard]
    with_chat = all(row["chat"] for row in rows)
    rows.sort(key=lambda row: ({"fits": 0, "slow": 1}.get(row["fit"], 2), -_overall_label(row, with_chat)[1]))
    suggested, runner_up, why = _suggest(rows, with_chat)
    unrated = [{"name": name, "own": own.get(name), "own_chat": own_chat.get(name)} for name in installed or []
               if not any(_named(name, entry["model"]) for entry in scorecard)]
    busy = None
    free = free_gb(hw)
    if suggested and free is not None and suggested["memory_gb"] > free:
        used = sum(gpu.get("used_mb") or 0 for gpu in hw["gpus"]) / 1024
        busy = f"{used:.1f} GB was in use by other programs at the last check; loading may fail while they run."

    return {"usable_gb": usable_gb(hw), "rows": rows, "suggested": suggested, "runner_up": runner_up, "why": why,
            "unrated": unrated, "busy_warning": busy}
