import json

from lanxang.intelligence import analyst, evals


def test_cases_are_well_formed():
    cases = evals.load_cases()
    assert len(cases) == 20 and len({c["id"] for c in cases}) == len(cases)
    for case in cases:
        facts, expect = case["facts"], case["expect"]
        assert case["about"] and set(facts) <= {"messages", "devices", "access", "daily"}
        assert facts.get("messages") or facts.get("daily")
        assert all(set(m) == {"text", "key"} for m in facts.get("messages", []))
        assert expect["verdict"] and set(expect["verdict"]) <= set(analyst.VERDICTS)
        assert set(expect) <= {"verdict", "must_mention", "must_not_claim"}
        for group in expect.get("must_mention", []):
            assert group and all(isinstance(alt, str) and alt for alt in group)
        blob = json.dumps(case).lower()
        assert "192.168." not in blob and "10.0." not in blob and "172.16." not in blob   # documentation ranges only
