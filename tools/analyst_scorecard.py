"""
Measure models for the security analyst's shipped scorecard (lanxang/intelligence/scorecard.json).

    python tools/analyst_scorecard.py --host http://192.0.2.5:11434 --measured-on "RTX 4070 12 GB" qwen3:8b qwen3:14b

Each model must already be pulled on that Ollama. For each one: run the eval suite, read how much memory the loaded
model took (Ollama /api/ps, at Ollama's default context), unload it, rest, and write the merged scorecard (the
same model is replaced). Prints a Markdown table for docs/hardware.md at the end.
"""

import argparse
import json
import time
from datetime import date

import requests

from lanxang.config.models import LanxangConfig
from lanxang.intelligence import evals


def loaded_gb(host, model):

    for row in requests.get(f"{host}/api/ps", timeout=10).json().get("models", []):
        if model in (row.get("name"), row.get("model")):
            return round(row.get("size", 0) / 1e9, 1)
    return None


def unload(host, model):

    requests.post(f"{host}/api/generate", json={"model": model, "keep_alive": 0}, timeout=60)


def table(entries):

    rows = ["| Model | Memory | Score | Rating | Seconds per brief |", "|---|---|---|---|---|"]
    rows += [f"| `{e['model']}` | {e['memory_gb']} GB | {e['overall']}/100 | {e['label']} | {e['median_seconds']} |"
             for e in entries]
    return "\n".join(rows)


def main(argv=None):

    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--host", required=True, help="Ollama address, e.g. http://192.0.2.5:11434")
    parser.add_argument("--measured-on", required=True, help='The GPU, e.g. "RTX 4070 12 GB"')
    parser.add_argument("--pause", type=float, default=10.0, help="seconds between cases")
    parser.add_argument("--rest", type=float, default=60.0, help="seconds between models")
    parser.add_argument("models", nargs="+")
    args = parser.parse_args(argv)

    entries = {entry["model"]: entry for entry in evals.load_scorecard()}
    for index, model in enumerate(args.models):
        if index:
            time.sleep(args.rest)
        settings = LanxangConfig(intelligence={"provider": "ollama", "model": model, "ollama_host": args.host})
        result = evals.run(settings, pause=args.pause, progress=lambda done, total, row, model=model: print(
            f"{model} {done}/{total} {row['id']}: {row['seconds']}s {row['problem'] or 'ok'}", flush=True))
        entries[model] = evals.scorecard_entry(result, loaded_gb(args.host, model), args.measured_on,
                                               date.today().isoformat())
        unload(args.host, model)
        ordered = sorted(entries.values(), key=lambda entry: -entry["overall"])
        evals.SCORECARD.write_text(json.dumps(ordered, indent=2, ensure_ascii=False) + "\n")
        print(f"{model}: {result['overall']}/100 - {result['label']}", flush=True)

    print(table(sorted(entries.values(), key=lambda entry: -entry["overall"])))


if __name__ == "__main__":
    main()
