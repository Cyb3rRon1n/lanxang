"""
Measure models for the security analyst's shipped scorecard (lanxang/intelligence/scorecard.json).

    python tools/analyst_scorecard.py --host http://192.0.2.5:11434 --measured-on "RTX 4070 12 GB" qwen3:8b qwen3:14b

Each model must already be pulled on that Ollama; a model that is missing, will not load, or answers nothing is
skipped with a warning and gets no entry. For each one: warm it up, run the eval suite, read how much memory the
loaded model took (Ollama /api/ps, at Ollama's default context), store the entry and write the merged scorecard
(the same model is replaced), then unload it and rest. Prints a Markdown table for docs/hardware.md at the end.

--suite chat runs the chat suite instead and stores it as the "chat" part of a model's existing entry (the
analyst run supplies the memory figure, so measure the analyst first).
"""

import argparse
import json
import time
from datetime import date

import requests

from lanxang.config.models import LanxangConfig
from lanxang.intelligence import evals
from lanxang.intelligence.evals import chat, same_model


def present(host, model):

    tags = requests.get(f"{host}/api/tags", timeout=10).json().get("models", [])
    return any(same_model(row, model) for row in tags)


def warm(host, model):
    """Load the model before timing, so a cold load doesn't eat the first case's budget. False if it cannot load."""

    try:
        if not present(host, model):
            print(f"skip {model}: not pulled on {host}", flush=True)
            return False
        requests.post(f"{host}/api/generate", json={"model": model, "prompt": "", "keep_alive": "10m"},
                      timeout=300).raise_for_status()
        return True
    except (requests.RequestException, ValueError) as error:
        print(f"skip {model}: did not load on {host} ({error})", flush=True)
        return False


def loaded_gb(host, model):

    try:
        rows = requests.get(f"{host}/api/ps", timeout=10).json().get("models", [])
    except (requests.RequestException, ValueError):
        return None
    for row in rows:
        if same_model(row, model):
            return round(row.get("size", 0) / 1e9, 1)
    return None


def unload(host, model):

    requests.post(f"{host}/api/generate", json={"model": model, "keep_alive": 0}, timeout=60)


def usable(result, memory_gb):
    """'' when the result may be stored, else the reason it must not ship as a rating."""

    if not evals.reached(result):
        return "every case failed to reach the model"
    if memory_gb is None:
        return "Ollama did not report the loaded memory"
    return ""


def table(entries):

    def chatted(e):
        return f"{e['chat']['overall']}/100 {e['chat']['label']}" if e.get("chat") else "-"

    rows = ["| Model | Memory | Analyst | Chat | Seconds per brief |", "|---|---|---|---|---|"]
    rows += [f"| `{e['model']}` | {e['memory_gb']} GB | {e['overall']}/100 {e['label']} | {chatted(e)} | "
             f"{e['median_seconds']} |" for e in entries]
    return "\n".join(rows)


def chat_entry(result):

    keep = ("overall", "label", "scores", "median_seconds", "grounding_failures", "suite_version")
    return {key: result[key] for key in keep}


def measure(args, model, entries):
    """Run the suite on one warmed model and, when the result may ship, write the merged scorecard."""

    if args.suite == "chat" and model not in entries:
        print(f"skip {model}: no analyst entry yet (measure --suite analyst first)", flush=True)
        return
    suite = chat if args.suite == "chat" else evals
    settings = LanxangConfig(intelligence={"provider": "ollama", "model": model, "ollama_host": args.host})
    result = suite.run(settings, pause=args.pause, progress=lambda done, total, row: print(
        f"{model} {done}/{total} {row['id']}: {row['seconds']}s {row['problem'][:200] or 'ok'}", flush=True))
    memory = loaded_gb(args.host, model)
    reason = usable(result, memory if args.suite == "analyst" else 0)      # chat keeps the analyst's memory figure
    if reason:
        print(f"skip {model}: {reason}, not stored", flush=True)
        return
    if args.suite == "chat":
        entries[model] = {**entries[model], "chat": chat_entry(result)}
    else:
        kept = {"chat": entries[model]["chat"]} if entries.get(model, {}).get("chat") else {}
        entries[model] = {**evals.scorecard_entry(result, memory, args.measured_on, date.today().isoformat()), **kept}
    ordered = sorted(entries.values(), key=lambda entry: -entry["overall"])
    temporary = evals.SCORECARD.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(ordered, indent=2, ensure_ascii=False) + "\n")
    temporary.replace(evals.SCORECARD)
    print(f"{model} ({args.suite}): {result['overall']}/100 - {result['label']}", flush=True)


def main(argv=None):

    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--host", required=True, help="Ollama address, e.g. http://192.0.2.5:11434")
    parser.add_argument("--measured-on", required=True, help='The GPU, e.g. "RTX 4070 12 GB"')
    parser.add_argument("--pause", type=float, default=10.0, help="seconds between cases")
    parser.add_argument("--suite", choices=("analyst", "chat"), default="analyst", help="which test suite to run")
    parser.add_argument("--rest", type=float, default=60.0, help="seconds between models")
    parser.add_argument("models", nargs="+")
    args = parser.parse_args(argv)

    entries = {entry["model"]: entry for entry in evals.load_scorecard()}
    for index, model in enumerate(args.models):
        if index:
            time.sleep(args.rest)
        if not warm(args.host, model):
            continue
        try:
            measure(args, model, entries)
        finally:
            try:
                unload(args.host, model)
            except requests.RequestException as error:
                print(f"warning: could not unload {model} ({error})", flush=True)

    print(table(sorted(entries.values(), key=lambda entry: -entry["overall"])))


if __name__ == "__main__":
    main()
