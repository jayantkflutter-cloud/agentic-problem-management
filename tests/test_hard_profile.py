from collections import Counter
from datetime import datetime

import pytest

from apm.store import ITSMStore, priority_for
from apm.synth import generate


@pytest.fixture(scope="module")
def hard():
    return generate(seed=1, profile="hard")


def test_hard_has_five_problems_and_more_noise(hard):
    ids = [p["id"] for p in hard.ground_truth["problems"]]
    assert {"P-ERP-MONTHEND", "P-VPN-DNS"} <= set(ids) and len(ids) == 5
    assert len(hard.incidents) > 3 * len(generate(seed=1).incidents) * 0.9
    assert hard.ground_truth["profile"] == "hard"


def test_two_problems_share_one_ci(hard):
    cis = Counter(p["ci"] for p in hard.ground_truth["problems"])
    assert cis["vpn-gw-01"] == 2


def test_small_problem_is_small_but_detectable(hard):
    p = next(p for p in hard.ground_truth["problems"] if p["id"] == "P-ERP-MONTHEND")
    by = {i["number"]: i for i in hard.incidents}
    days = {by[n]["opened_at"][:10] for n in p["incident_numbers"]}
    assert 5 <= p["incident_count"] <= 12 and len(days) >= 3
    for d in days:  # last business day of the month
        dt = datetime.strptime(d, "%Y-%m-%d")
        assert dt.weekday() < 5 and (dt.day + 3 > 28)


def test_symptom_drift_introduces_new_wording(hard):
    p = next(p for p in hard.ground_truth["problems"] if p["id"] == "P-HRPORTAL-LEAK")
    by = {i["number"]: i for i in hard.incidents}
    texts = {by[n]["short_description"] for n in p["incident_numbers"]}
    assert "Timesheet submission just spins" in texts or "Payslip page unavailable" in texts or "Leave request page shows gateway error" in texts


def test_hard_is_deterministic_and_easy_unchanged():
    assert generate(seed=5, profile="hard").incidents == generate(seed=5, profile="hard").incidents
    assert len(generate(seed=5).ground_truth["problems"]) == 3


def test_scores_spread_across_priority_bands(hard, tmp_path):
    out = hard.write(tmp_path)
    store = ITSMStore(out / "env")
    scores = {p["id"]: store.impact_metrics(p["incident_numbers"])["impact_score"] for p in hard.ground_truth["problems"]}
    bands = {priority_for(s) for s in scores.values()}
    assert len(bands) >= 3, scores
    assert scores["P-VPN-REKEY"] == max(scores.values())
    assert scores["P-ERP-MONTHEND"] == min(scores.values())
    assert max(scores.values()) < 100  # no saturation
