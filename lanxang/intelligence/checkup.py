"""
The daily check-up for a local model: one short request, with a reply of limited length. The whole snapshot repeats a
disk for every mount and lists every container's image and network addresses; with the tools and the eight actions
explained it filled a 16k context several times over, and a small model with no limit on its answer talked in circles
until the request timed out. What counts as a problem is decided here, not by the model: it overlooks a pool at 88% and
drops an alert now and then. It explains each problem and sums up the rest.
"""

from lanxang.actions import is_action_grounded
from lanxang.intelligence.providers import AIProviderError, AnalysisResult
from lanxang.intelligence.providers.base import Recommendation, SuggestedAction

NEARLY_FULL = 85            # percent
PROBLEMS_MAX = 3            # explained one by one; the summary is told how many more there are
MAX_TOKENS = 700            # about 45 s on a small iGPU; the limits in _schema() end a normal answer well before

PROMPT = (
    "You write the daily check-up of a home server setup for its owner. You get JSON facts. Use only these facts and "
    "exact names from them.\n"
    "summary: 1 or 2 short plain sentences, under 40 words in all, on how things are. Problems first. With no problems, "
    "say that all is well. A container in containers_not_running that no problem mentions was probably stopped on "
    "purpose.\n"
    "For each entry in problems, under the same key:\n"
    "detail: 1 or 2 short sentences: what it means for the owner and what to check first. Don't guess at causes the "
    "facts don't show.\n"
    "severity: critical when data or an important service is at risk now, warning when it needs attention soon, else info.\n"
    "restart: the container's name if starting it again could help, else null."
)


def check_up(provider, environment, alerts=()):
    """AnalysisResult from one request; raises AIProviderError like the provider does. environment:
    KnowledgeQueries.latest_environment(); alerts: AlertStore.listing()["open"]. The only action that can come with it
    is starting a stopped container that the problem names, and like every action that asks before it runs."""

    found = _problems(environment, alerts)
    listed = {f"p{number}": text for number, text in enumerate(found[:PROBLEMS_MAX], 1)}
    stopped = [c["name"] for c in _containers(environment) if c.get("status") != "running" and c.get("name")]
    facts = {"problems": {key: ": ".join(filter(None, text)) for key, text in listed.items()},
             "more_problems": len(found) - len(listed), **digest(environment)}
    data = provider.structured(PROMPT, facts, _schema(facts["problems"], stopped), max_tokens=MAX_TOKENS)
    if not isinstance(data, dict) or any(key not in data for key in ("summary", *listed)):
        raise AIProviderError("The model left out part of the check-up.")

    out = []
    for key, (title, _) in listed.items():
        said = data[key]
        action = SuggestedAction(type="restart_container", target=said["restart"]) if said.get("restart") else None
        out.append(Recommendation(title=title, detail=_whole(said["detail"]), severity=said["severity"],
                                  action=action if action and is_action_grounded(action, environment) else None))

    return AnalysisResult(summary=_whole(data["summary"]), recommendations=out, plan=None)


def _schema(problems, stopped):

    fields = {"summary": {"type": "string", "maxLength": 450}}
    for key, text in problems.items():
        named = [name for name in stopped if name.lower() in text.lower()]
        fields[key] = {
            "type": "object",
            "properties": {
                "detail": {"type": "string", "maxLength": 300},
                "severity": {"type": "string", "enum": ["info", "warning", "critical"]},
                "restart": {"anyOf": [{"type": "string", "enum": named}, {"type": "null"}]} if named else {"type": "null"}},
            "required": ["detail", "severity", "restart"], "additionalProperties": False}

    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


def _problems(environment, alerts):
    """[(title, detail)]: open alerts first (not the ones marked as expected), then what the snapshot shows."""

    out = [(a.get("title") or "", (a.get("detail") or "")[:200]) for a in alerts if not a.get("expected")]
    nodes = (environment.get("virtualization") or {}).get("nodes") or []
    for node in nodes:
        out += [(f"Pool {p.get('name')} on {node.get('name')} is {p['health']}", "") for p in node.get("zfs") or []
                if str(p.get("health") or "ONLINE").upper() != "ONLINE"]
        out += [(f"Disk {d.get('dev')} on {node.get('name')} reports {d['health']}", d.get("model") or "")
                for d in node.get("disks") or []
                if str(d.get("health") or "PASSED").upper() not in ("PASSED", "OK", "UNKNOWN")]
    used = [(d.get("mountpoint"), d.get("used_percent")) for d in _one_per_disk(environment.get("storage"))]
    used += [(f"{s.get('storage')} on {n.get('name')}", _percent(s.get("used"), s.get("total")))
             for n in nodes for s in n.get("storage") or []]
    out += [(f"{name} is {percent:.0f}% full", "") for name, percent in sorted(used, key=lambda u: -(u[1] or 0))
            if (percent or 0) >= NEARLY_FULL]

    return out


def digest(environment):
    """The rest of the environment in a few lines. Parts with nothing in them are left out."""

    hardware, topology = environment.get("hardware") or {}, environment.get("topology") or {}
    virtual = environment.get("virtualization") or {}
    containers = _containers(environment)

    out = {
        "host": {"name": (environment.get("system") or {}).get("hostname"),
                 "memory_percent": (hardware.get("memory") or {}).get("used_percent"),
                 "disks": [f"{d.get('mountpoint')}: {d.get('used_percent')}% used"
                           for d in _one_per_disk(environment.get("storage"))]},
        "containers_running": sum(c.get("status") == "running" for c in containers),
        "containers_not_running": [f"{c.get('name')} ({c.get('status')})" for c in containers if c.get("status") != "running"],
        "proxmox_nodes": [{"name": n.get("name"), "status": n.get("status"), "cpu_percent": round((n.get("cpu") or 0) * 100),
                           "memory_percent": _percent(n.get("mem"), n.get("maxmem"))} for n in virtual.get("nodes") or []],
        "guests": [f"{g.get('name')} ({g.get('status')})" for g in virtual.get("guests") or [] if not g.get("template")],
        "machines_not_answering": [h.get("name") for h in topology.get("lan") or [] if h.get("reachable") is False],
    }

    return {key: value for key, value in out.items() if value}


def _containers(environment):

    return [c for found in (environment.get("containers") or {}).values() if isinstance(found, dict)
            for c in found.get("containers") or []]


def _one_per_disk(rows):
    """A disk is listed once per mount; the shortest mount point names it."""

    disks = {}
    for row in rows or []:
        kept = disks.get(row.get("device"))
        if not kept or len(row.get("mountpoint") or "") < len(kept.get("mountpoint") or ""):
            disks[row.get("device")] = row
    return list(disks.values())


def _percent(used, total):

    return round(used / total * 100) if used is not None and total else None


def _whole(text):
    """The text up to its last full sentence, when the length limit cut it off."""

    text = text.strip()
    end = max(text.rfind(mark) for mark in (". ", "! ", "? "))
    return text if text.endswith((".", "!", "?")) or end < 0 else text[:end + 1]
