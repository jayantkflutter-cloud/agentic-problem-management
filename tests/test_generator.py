from datetime import datetime

from apm.synth import generate
from apm.synth.scenarios import SCENARIOS


def _ts(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ")


def test_deterministic():
    a, b = generate(seed=7), generate(seed=7)
    assert a.incidents == b.incidents
    assert a.changes == b.changes
    assert a.ground_truth == b.ground_truth


def test_different_seeds_differ():
    assert generate(seed=1).incidents != generate(seed=2).incidents


def test_each_problem_recurs_enough_to_be_detectable():
    env = generate(seed=42)
    for p in env.ground_truth["problems"]:
        assert p["incident_count"] >= 8, p["id"]


def test_incidents_follow_the_causal_change():
    env = generate(seed=42)
    changes = {c["number"]: c for c in env.changes}
    by_number = {i["number"]: i for i in env.incidents}
    for p in env.ground_truth["problems"]:
        change_start = _ts(changes[p["causal_change"]]["planned_start"])
        for n in p["incident_numbers"]:
            assert _ts(by_number[n]["opened_at"]) > change_start


def test_ground_truth_does_not_leak_into_observable_data():
    env = generate(seed=42)
    for i in env.incidents:
        assert i["problem_id"] is None
        assert not any(k.startswith("_") or k == "scenario" for k in i)
    assert all("key" not in c for c in env.changes)
    blob = " ".join(i["description"] + i["resolution_notes"] for i in env.incidents)
    for sc in SCENARIOS:
        assert sc.root_cause not in blob


def test_decoys_and_hard_negatives_exist():
    env = generate(seed=42)
    assert len(env.ground_truth["decoy_changes"]) == 2
    assert any("hotel wifi" in i["short_description"] for i in env.incidents)


def test_unique_numbers_and_valid_cis():
    env = generate(seed=42)
    cis = {c["ci"] for c in env.cmdb}
    assert len({i["number"] for i in env.incidents}) == len(env.incidents)
    assert len({c["number"] for c in env.changes}) == len(env.changes)
    assert all(i["ci"] in cis for i in env.incidents)
    assert all(c["ci"] in cis for c in env.changes)


def test_write_separates_env_from_eval(tmp_path):
    out = generate(seed=3).write(tmp_path)
    assert (out / "env" / "incidents.jsonl").exists()
    assert (out / "eval" / "ground_truth.json").exists()
    assert not (out / "env" / "ground_truth.json").exists()
