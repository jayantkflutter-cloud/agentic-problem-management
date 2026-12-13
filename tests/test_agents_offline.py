"""Offline tests: data layer, tool wiring, scoring and pipeline plumbing. No API calls."""

import asyncio
import json

import pytest

from apm import pipeline
from apm.agents.runner import RunMeta
from apm.evaluate import score_detective, score_triage
from apm.schemas import DetectiveReport, ProblemCandidate, TriageReport, TriagedProblem
from apm.store import ITSMStore
from apm.synth import generate
from apm.tools import build_itsm_server


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    out = generate(seed=42).write(tmp_path_factory.mktemp("data"))
    return out


@pytest.fixture(scope="module")
def store(env):
    return ITSMStore(env / "env")


@pytest.fixture(scope="module")
def truth(env):
    return json.loads((env / "eval" / "ground_truth.json").read_text())


def test_store_refuses_eval_dir(env):
    with pytest.raises(ValueError):
        ITSMStore(env / "eval")


def test_tool_names_are_namespaced_and_read_only(store):
    _, allowed = build_itsm_server(store)
    assert all(n.startswith("mcp__itsm__") for n in allowed)
    assert "mcp__itsm__find_siblings" in allowed
    assert not any(w in n for n in allowed for w in ("create", "update", "close", "delete", "write"))


def test_search_and_counts(store):
    r = store.search_incidents(query="vpn disconnect", ci="vpn-gw-01", limit=5)
    assert r["returned"] == 5 and r["total_matches"] >= 5
    top = store.incident_counts("ci")["groups"][0]
    assert top["key"] == "vpn-gw-01"
    assert "error" in store.incident_counts("nonsense")


def test_search_hides_nothing_but_exposes_no_label(store):
    inc = store.get_incident(store.incidents[0]["number"])
    assert "problem_id" not in inc and "scenario" not in json.dumps(inc)


def test_find_siblings_recovers_missing_incidents(store, truth):
    p = truth["problems"][0]
    given, held_out = p["incident_numbers"][:-10], set(p["incident_numbers"][-10:])
    sib = store.find_siblings(given)
    found = {n for g in sib["sibling_groups"] for n in g["incident_numbers"]}
    assert held_out <= found and not (found & set(given))
    assert store.find_siblings(["INC9999999"])["total_siblings"] == 0


def test_impact_metrics_on_true_problem(store, truth):
    p = truth["problems"][0]
    m = store.impact_metrics(p["incident_numbers"])
    assert m["incident_count"] == p["incident_count"]
    assert 0 <= m["impact_score"] <= 100
    assert store.impact_metrics(["INC9999999"])["error"]


def test_impact_score_orders_by_size(store, truth):
    scores = {p["id"]: store.impact_metrics(p["incident_numbers"])["impact_score"] for p in truth["problems"]}
    biggest = max(truth["problems"], key=lambda p: p["incident_count"])["id"]
    assert scores[biggest] == max(scores.values())


def _perfect_report(truth):
    return {"candidates": [{"id": f"C{i}", "incident_numbers": p["incident_numbers"]} for i, p in enumerate(truth["problems"])]}


def test_scoring_perfect_and_degraded(truth):
    perfect = score_detective(_perfect_report(truth), truth)
    assert perfect["problems_found"] == perfect["problems_total"] and not perfect["spurious_candidates"]

    bad = _perfect_report(truth)
    bad["candidates"][0]["incident_numbers"] = bad["candidates"][0]["incident_numbers"][:3]  # low recall
    bad["candidates"].append({"id": "CX", "incident_numbers": ["INC0000001", "INC0000002"]})  # noise
    scored = score_detective(bad, truth)
    assert scored["problems_found"] == scored["problems_total"] - 1
    assert scored["spurious_candidates"] == ["CX"]


def test_triage_scoring(store, truth):
    from apm.evaluate import true_impact_scores

    true_scores = true_impact_scores(store_dir(store), truth)
    rep = _perfect_report(truth)
    order = sorted(range(len(truth["problems"])), key=lambda i: -true_scores[truth["problems"][i]["id"]])
    from apm.store import priority_for

    tri = {"ranked": [
        {"candidate_id": f"C{i}", "priority": priority_for(true_scores[truth["problems"][i]["id"]]),
         "impact_score": true_scores[truth["problems"][i]["id"]]} for i in order]}
    own = {f"C{i}": true_scores[p["id"]] for i, p in enumerate(truth["problems"])}
    s = score_triage(tri, rep, truth, true_scores, own)
    assert s["ranking_concordance"] == 1.0 and s["scores_faithful"] == 1.0 and s["exact_priority"] == 1.0

    tri["ranked"].reverse()  # wrong order
    assert score_triage(tri, rep, truth, true_scores, own)["ranking_concordance"] == 0.0
    tri["ranked"][0]["impact_score"] = 99.0  # fabricated number
    assert score_triage(tri, rep, truth, true_scores, own)["scores_faithful"] < 1.0


def store_dir(store):
    return store._env_dir


def _cand(cid, nums):
    return ProblemCandidate(id=cid, title="t", ci="vpn-gw-01", service="s", incident_numbers=nums,
                            symptom_summary="s", recurrence_pattern="r", why_not_noise="w", confidence="high")


def test_sanitize_drops_invented_incidents(store):
    real = store.incidents[0]["number"]
    rep = DetectiveReport(candidates=[_cand("C1", [real, "INC9999999"]), _cand("C2", ["INC8888888"])], coverage_notes="")
    clean, warnings = pipeline.sanitize(rep, store)
    assert [c.id for c in clean.candidates] == ["C1"] and clean.candidates[0].incident_numbers == [real]
    assert warnings


def test_pipeline_writes_outputs_and_queues_for_approval(env, tmp_path, monkeypatch, store):
    real = [i["number"] for i in store.incidents[:6]]

    async def fake_detective(store, audit, model=None, max_budget_usd=2.0):
        return DetectiveReport(candidates=[_cand("C1", real)], coverage_notes="fake"), RunMeta("d", 3, 0.01, "s", 0.1)

    async def fake_triage(store, report, audit, model=None, max_budget_usd=1.0):
        t = TriagedProblem(candidate_id="C1", priority="P2", impact_score=55, incident_count=6,
                           estimated_user_hours_lost=10, rationale="r", recommended_next_step="n")
        return TriageReport(ranked=[t]), RunMeta("t", 2, 0.02, "s", 0.1)

    monkeypatch.setattr(pipeline, "run_pattern_detective", fake_detective)
    monkeypatch.setattr(pipeline, "run_triage_analyst", fake_triage)
    summary = asyncio.run(pipeline.run_pipeline(str(env / "env"), str(tmp_path), rca=False))
    assert summary["total_cost_usd"] == 0.03
    queue = json.loads((tmp_path / "approval_queue.json").read_text())
    assert queue[0]["status"] == "pending_approval"
