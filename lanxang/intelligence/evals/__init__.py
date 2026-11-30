"""
The security analyst's test suite: fictional incidents with known right answers (cases.json), graded without an AI
judge. `lanxang analyst test` runs it against one model; tools/analyst_scorecard.py measures models for the shipped
scorecard. Bump SUITE_VERSION whenever cases.json changes - scores only compare within one version.
"""

import json
import statistics
import time
from pathlib import Path

SUITE_VERSION = 1
CASES = Path(__file__).parent / "cases.json"


def load_cases():

    return json.loads(CASES.read_text())


CATEGORIES = {"correct": 30, "facts": 30, "mentions": 20, "calm": 10, "reliable": 10}      # weights, sum 100
CATEGORY_NAMES = {"correct": "Right call", "facts": "Sticks to facts", "mentions": "Catches what matters",
                  "calm": "Stays calm", "reliable": "Reliable output"}
LABELS = ("Recommended", "Usable", "Not suited")


def _text(result):

    return "\n".join([result.headline, *result.lines, result.next_step]).lower().replace("\u2019", "'")


def grade(case, result, problem, seconds):
    """One case: did the model make the right call, stick to the facts, mention what matters and stay calm?
    result is analyst.attempt's Brief (None when there was no usable answer)."""

    expect = case["expect"]
    answered = result is not None
    text = _text(result) if answered else ""
    claims = [claim for claim in expect.get("must_not_claim", []) if claim.lower() in text]
    groups = expect.get("must_mention", [])
    hits = sum(any(alt.lower() in text for alt in group) for group in groups)
    return {"id": case["id"], "seconds": round(seconds, 2), "problem": problem,
            "verdict": result.verdict if answered else None,
            "correct": answered and result.verdict in expect["verdict"],
            "grounded": answered and not problem.startswith("ungrounded") and not claims,
            "claims": claims,
            "mentions": (hits / len(groups) if groups else 1.0) if answered else 0.0,
            "calm": None if "act" in expect["verdict"] else (answered and result.verdict != "act"),
            "reliable": answered}


def _mean(values):

    values = list(values)
    return sum(values) / len(values) if values else 0.0


def summarize(model, results):
    """The rating: each category 0-100, the weighted overall, and a label. Sticks to facts counts only answered
    cases (Reliable output covers the rest); more than 1 grounding failure in 20 cases caps the label at Usable."""

    answered = [r for r in results if r["verdict"] is not None]
    scores = {"correct": _mean(r["correct"] for r in results),
              "facts": _mean(r["grounded"] for r in answered),
              "mentions": _mean(r["mentions"] for r in results),
              "calm": _mean(r["calm"] for r in results if r["calm"] is not None),
              "reliable": _mean(r["reliable"] for r in results)}
    overall = round(sum(scores[key] * weight for key, weight in CATEGORIES.items()))
    failures = sum(1 for r in answered if not r["grounded"])
    label = LABELS[0] if overall >= 80 else LABELS[1] if overall >= 60 else LABELS[2]
    if label == LABELS[0] and failures * 20 > len(results):
        label = LABELS[1]
    if not answered:
        label = LABELS[2]
    return {"model": model, "suite_version": SUITE_VERSION, "overall": overall, "label": label,
            "scores": {key: round(value * 100) for key, value in scores.items()}, "grounding_failures": failures,
            "median_seconds": statistics.median([r["seconds"] for r in results]) if results else None,
            "cases": results}


def run(settings, provider=None, cases=None, pause=0.0, progress=None, clock=time.monotonic, sleep=time.sleep):
    """Every case through the model, one at a time, resting `pause` seconds between cases."""

    from lanxang.intelligence import analyst

    if provider is None:
        from lanxang.intelligence.providers import get_provider
        provider = get_provider(settings.intelligence)
    cases = cases if cases is not None else load_cases()
    results = []
    for index, case in enumerate(cases):
        if index and pause:
            sleep(pause)
        started = clock()
        result, problem = analyst.attempt(settings, case["facts"], provider)
        results.append(grade(case, result, problem, clock() - started))
        if progress:
            progress(index + 1, len(cases), results[-1])
    return summarize(settings.intelligence.model, results)


SCORECARD = Path(__file__).parent.parent / "scorecard.json"           # lanxang/intelligence/scorecard.json


def load_scorecard(path=None):
    """The shipped ratings, measured by tools/analyst_scorecard.py."""

    return json.loads((path or SCORECARD).read_text())


def scorecard_entry(result, memory_gb, measured_on, date):

    keep = ("model", "overall", "label", "scores", "median_seconds", "grounding_failures", "suite_version")
    return {**{key: result[key] for key in keep}, "memory_gb": memory_gb, "measured_on": measured_on, "date": date}
