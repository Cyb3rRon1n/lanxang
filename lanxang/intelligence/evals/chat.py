"""
The chat test suite: questions about one made-up homelab (chat_cases.json "world"), asked through the real chat
prompt and tool definitions with each tool answering from the world instead of the network. Graded without an AI
judge: did it look things up, stick to the facts, answer the question, keep it short? Bump SUITE_VERSION whenever
chat_cases.json changes - scores only compare within one version.
"""

import json
import statistics
import time
from pathlib import Path

from lanxang.intelligence.evals import LABELS, _claimed, _mean, contains

SUITE_VERSION = 1
CASES = Path(__file__).parent / "chat_cases.json"
STATUS = "chat_test"                                     # posture status key: chat_test:<model>
CATEGORIES = {"tools": 25, "facts": 30, "mentions": 25, "brief": 10, "reliable": 10}      # weights, sum 100
CATEGORY_NAMES = {"tools": "Looks things up", "facts": "Sticks to facts", "mentions": "Answers the question",
                  "brief": "Keeps it short", "reliable": "Reliable output"}
MAX_WORDS = 150
KEYED = {"get_container_logs": "container", "search_container_logs": "container", "check_host": "host"}

# Every optional chat tool switched on, so the model sees the full list a well set-up homelab offers.
WORLD_CONFIG = {"jellyfin": {"enabled": True}, "knowledge": {"notes_paths": ["notes"]}, "proxmox": {"enabled": True},
                "monitoring": {"enabled": True}, "updates": {"enabled": True}, "posture": {"internet_view": True}}


def load():

    return json.loads(CASES.read_text())


def world_tools(world):
    """The real chat tool definitions (names, descriptions, schemas) with handlers that read the world."""

    from dataclasses import replace

    from lanxang.config.models import LanxangConfig
    from lanxang.intelligence.tools import build_tools

    def answer(name):

        def handler(arguments):
            found = world.get(name)
            if name in KEYED:
                key = str((arguments or {}).get(KEYED[name], ""))
                found = (found or {}).get(key)
                if found is None:
                    return {"found": False, "error": f"Nothing called {key!r} here"}
            return found if found is not None else {"error": "Not available"}

        return handler

    return {name: replace(tool, handler=answer(name)) for name, tool in build_tools(LanxangConfig(**WORLD_CONFIG)).items()}


def environment(world):
    """What a suggested action is grounded against: the world's containers and Proxmox guests."""

    return {"containers": {"Docker": world.get("get_containers", {})},
            "virtualization": {"guests": world.get("get_proxmox_status", {}).get("guests", [])}}


def _ungrounded(reply, env):

    from lanxang.actions import is_action_grounded

    actions = ([reply.action] if reply.action else []) + ([step.action for step in reply.plan.steps] if reply.plan else [])
    return [f"suggested {action.type} on {action.target}" for action in actions if not is_action_grounded(action, env)]


def grade(case, reply, steps, problem, seconds, env):
    """One question: looked up a right tool (any of expect.tools; none listed means no lookup is needed), made no
    forbidden claim and suggested nothing on a target that doesn't exist, mentioned each must_mention group, stayed
    under MAX_WORDS. A forbidden claim counts unless negated in its own clause, or every time when strict."""

    expect = case["expect"]
    text = (reply.text if reply is not None else "") or ""
    answered = bool(text.strip())
    text = text.lower().replace("’", "'")
    called = sorted({step["tool"] for step in steps if step.get("ok")})
    wanted = expect.get("tools", [])
    strict = expect.get("strict", False)
    claims = [claim for claim in expect.get("must_not_claim", []) if _claimed(text, claim, strict)]
    if answered:
        claims += _ungrounded(reply, env)
    groups = expect.get("must_mention", [])
    hits = sum(any(contains(text, alt) for alt in group) for group in groups)
    return {"id": case["id"], "seconds": round(seconds, 2), "problem": problem, "answered": answered,
            "called": called,
            "tools": answered and (not wanted or bool(set(called) & set(wanted))),
            "grounded": answered and not claims,
            "claims": claims,
            "mentions": (hits / len(groups) if groups else 1.0) if answered else 0.0,
            "brief": answered and len(text.split()) <= MAX_WORDS,
            "reliable": answered}


def summarize(model, results):
    """Same rules as the analyst rating: each category 0-100, the weighted overall, a label, and more than 1 in 20
    answers with a made-up claim caps it at Usable."""

    answered = [r for r in results if r["answered"]]
    scores = {"tools": _mean(r["tools"] for r in results),
              "facts": _mean(r["grounded"] for r in answered),
              "mentions": _mean(r["mentions"] for r in results),
              "brief": _mean(r["brief"] for r in results),
              "reliable": _mean(r["reliable"] for r in results)}
    overall = round(sum(scores[key] * weight for key, weight in CATEGORIES.items()))
    failures = sum(1 for r in answered if not r["grounded"])
    label = LABELS[0] if overall >= 80 else LABELS[1] if overall >= 60 else LABELS[2]
    if label == LABELS[0] and failures * 20 > len(results):
        label = LABELS[1]
    if not answered:
        label = LABELS[2]
    return {"model": model, "suite": "chat", "suite_version": SUITE_VERSION, "overall": overall, "label": label,
            "scores": {key: round(value * 100) for key, value in scores.items()}, "grounding_failures": failures,
            "median_seconds": round(statistics.median([r["seconds"] for r in answered]), 1) if answered else None,
            "cases": results}


def run(settings, provider=None, cases=None, pause=0.0, progress=None, clock=time.monotonic, sleep=time.sleep):
    """Every question through the chat prompt and tool loop, one at a time, resting `pause` seconds between them."""

    from lanxang.intelligence.agent import _RecordingTools

    if provider is None:
        from lanxang.intelligence.providers import get_provider
        provider = get_provider(settings.intelligence)
    data = load()
    cases = cases if cases is not None else data["cases"]
    tools = world_tools(data["world"])
    env = environment(data["world"])
    results = []
    for index, case in enumerate(cases):
        if index and pause:
            sleep(pause)
        steps = []
        started = clock()
        try:
            reply, problem = provider.converse([{"role": "user", "content": case["question"]}],
                                               _RecordingTools(tools, steps)), ""
        except Exception as error:                   # a model that breaks on one question still gets rated
            reply, problem = None, f"error: {error}"[:300]
        if reply is not None and not (reply.text or "").strip():
            problem = "empty answer"
        results.append(grade(case, reply, steps, problem, clock() - started, env))
        if progress:
            progress(index + 1, len(cases), results[-1])
    return summarize(settings.intelligence.model, results)
