"""The benchmark is only meaningful if ticket metadata does not give the answer away."""

import pytest

from apm.store import ITSMStore, business_priority
from apm.synth import generate

FIELDS = {
    "priority": lambda i: i["priority"],
    "resolution_code": lambda i: i["resolution_code"],
    "assignment_group": lambda i: i["assignment_group"] == "Service Desk",
    "many_users": lambda i: i["affected_users"] > 1,
}


@pytest.mark.parametrize("profile,seed", [("hard", 1), ("hard3", 31), ("hard4", 41)])
def test_no_single_field_identifies_problem_tickets(profile, seed):
    env = generate(seed=seed, profile=profile)
    truth = {n for p in env.ground_truth["problems"] for n in p["incident_numbers"]}
    for name, key in FIELDS.items():
        groups = {}
        for i in env.incidents:
            groups.setdefault(key(i), []).append(i["number"] in truth)
        for value, hits in groups.items():
            share = sum(hits) / len(hits)
            if len(hits) >= 100:
                assert 0.05 < share < 0.85, f"{name}={value} is {share:.0%} problem tickets"
    for ci in {i["ci"] for i in env.incidents}:  # one category per CI, so it cannot separate tickets
        assert len({i["category"] for i in env.incidents if i["ci"] == ci}) == 1


def test_cause_is_logged_before_its_effect():
    env = generate(seed=41, profile="hard4")
    starts = [r["ts"] for r in env.logs if "GL_CONSOLIDATION started" in r["message"]]
    waits = [r["ts"] for r in env.logs if "GL_BALANCES" in r["message"]]
    assert starts and len(starts) == len(waits) and all(s <= w for s, w in zip(starts, waits))


def test_business_impact_can_raise_priority_but_never_lower_it(tmp_path):
    erp = {"ci": "erp-app-01", "criticality": "core", "deadline_driven": True}
    assert business_priority(7.5, [erp])[0] == "P2"
    assert business_priority(7.5, [{"ci": "print-srv-01", "criticality": "standard"}])[0] == "P4"
    assert business_priority(90, [erp])[0] == "P1"
    store = ITSMStore(generate(seed=1, profile="hard").write(tmp_path) / "env")
    numbers = [i["number"] for i in store.incidents if i["ci"] == "erp-app-01"][:8]
    assert store.impact_metrics(numbers)["priority"] in ("P1", "P2")
