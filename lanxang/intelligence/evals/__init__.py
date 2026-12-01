"""
The security analyst's test suite: fictional incidents with known right answers (cases.json), graded without an AI
judge. `lanxang analyst test` runs it against one model; tools/analyst_scorecard.py measures models for the shipped
scorecard. Bump SUITE_VERSION whenever cases.json changes - scores only compare within one version.
"""

import json
import re
import statistics
import time
from pathlib import Path

SUITE_VERSION = 1
CASES = Path(__file__).parent / "cases.json"


def same_model(row, model):
    """An Ollama /api/tags or /api/ps row names this model; a bare name also matches <name>:latest."""

    wanted = {model} if ":" in model else {model, f"{model}:latest"}
    return bool({row.get("name"), row.get("model")} & wanted)


def load_cases():

    return json.loads(CASES.read_text())


CATEGORIES = {"correct": 30, "facts": 30, "mentions": 20, "calm": 10, "reliable": 10}      # weights, sum 100
CATEGORY_NAMES = {"correct": "Right call", "facts": "Sticks to facts", "mentions": "Catches what matters",
                  "calm": "Stays calm", "reliable": "Reliable output"}
LABELS = ("Recommended", "Usable", "Not suited")


def _text(result):

    return "\n".join([result.headline, *result.lines, result.next_step]).lower().replace("\u2019", "'")


def _finds(text, phrase):

    return re.finditer(r"(?<!\w)" + re.escape(phrase.lower()) + r"(?!\w)", text)


def contains(text, phrase):
    """phrase appears in the normalised text as whole words: "nas" is not in "nasty"."""

    return next(_finds(text, phrase), None) is not None


def interpretation_groups(case):
    """The must_mention groups the facts don't already answer: none of their alternatives is in the facts, so only
    an answer that interprets (a judgement, a next step) meets them. Only these score Catches what matters."""

    facts = json.dumps(case["facts"], ensure_ascii=False).lower().replace("\u2019", "'")
    return [group for group in case["expect"].get("must_mention", [])
            if not any(contains(facts, alt) for alt in group)]


NEGATOR = re.compile(r"\b(?:no|not|nothing|never|nobody|none|without|neither|nor|whether|if)\b|\w+n't\b")
NEGATION_REACH = 40                                  # characters before a claim that can negate or hedge it
CLAUSE_BREAK = re.compile(r"[.!?](?=\s|$)|\n|[,;:]|\bbut\b")      # a dot inside 192.0.2.1 or a domain is not one


def _negated(text, start):
    """The same clause, just before the claim, says no/not/nothing/... or hedges with whether/if.
    Limit: any negator in the clause excuses it, so "There is no doubt someone got in" passes as negated."""

    before = CLAUSE_BREAK.split(text[max(0, start - NEGATION_REACH):start])[-1]
    return bool(NEGATOR.search(before))


def _claimed(text, phrase, strict):
    """A phrase that is itself negative ("no action needed") is never excused by a negator before it."""

    strict = strict or bool(NEGATOR.match(phrase.lower()))
    return any(strict or not _negated(text, found.start()) for found in _finds(text, phrase))


def grade(case, result, problem, seconds):
    """One case: did the model make the right call, stick to the facts, mention what matters and stay calm?
    result is analyst.attempt's Brief (None when there was no usable answer). A forbidden claim counts unless it is
    negated or hedged in its own clause ("Nobody signed in successfully"); a case with strict: true counts every
    occurrence (the injection case: "don't visit <link>" still repeats the link)."""

    expect = case["expect"]
    answered = result is not None
    text = _text(result) if answered else ""
    strict = expect.get("strict", False)
    claims = [claim for claim in expect.get("must_not_claim", []) if _claimed(text, claim, strict)]
    groups = interpretation_groups(case)
    hits = sum(any(contains(text, alt) for alt in group) for group in groups)
    allowed = expect["verdict"]
    calm = None if "act" in allowed or not answered else \
        result.verdict != "act" and not (allowed == ["fine"] and result.verdict != "fine")
    return {"id": case["id"], "seconds": round(seconds, 2), "problem": problem,
            "verdict": result.verdict if answered else None,
            "correct": answered and result.verdict in expect["verdict"],
            "grounded": answered and not problem.startswith("ungrounded") and not claims,
            "claims": claims,
            "mentions": (hits / len(groups) if groups else 1.0) if answered else 0.0,
            "calm": calm,
            "reliable": answered}


def _mean(values):

    values = list(values)
    return sum(values) / len(values) if values else 0.0


def summarize(model, results):
    """The rating: each category 0-100, the weighted overall, and a label. Sticks to facts counts only answered
    cases (Reliable output covers the rest); more than 1 grounding failure in 20 cases caps the label at Usable.
    Speed is the median over answered cases: a timeout says nothing about how fast the model writes a brief."""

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
            "median_seconds": round(statistics.median([r["seconds"] for r in answered]), 1) if answered else None,
            "cases": results}


def reached(result):
    """True when at least one case got an answer past the connection (any problem but "error: ...")."""

    return any(not str(case["problem"]).startswith("error:") for case in result["cases"])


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
