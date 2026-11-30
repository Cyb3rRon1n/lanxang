"""
The security analyst's test suite: fictional incidents with known right answers (cases.json), graded without an AI
judge. `lanxang analyst test` runs it against one model; tools/analyst_scorecard.py measures models for the shipped
scorecard. Bump SUITE_VERSION whenever cases.json changes - scores only compare within one version.
"""

import json
from pathlib import Path

SUITE_VERSION = 1
CASES = Path(__file__).parent / "cases.json"


def load_cases():

    return json.loads(CASES.read_text())
