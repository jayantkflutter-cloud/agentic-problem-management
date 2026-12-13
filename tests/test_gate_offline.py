"""Offline tests for the Critic stage, the approval gate and the Critic challenge. No model calls."""

import asyncio
import json

import pytest

from apm import challenge, gate, pipeline
from apm.agents.critic import CRITIC_TOOLS
from apm.agents.runner import RunMeta
from apm.schemas import CriticReview, DetectiveReport, Evidence, Hypothesis, ProblemCandidate, RCAReport, TriagedProblem, TriageReport
from apm.store import ITSMStore
from apm.synth import generate


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    return generate(seed=1, profile="hard").write(tmp_path_factory.mktemp("gate"))


@pytest.fixture(scope="module")
def truth(env):
    return json.loads((env / "eval" / "ground_truth.json").read_text())


@pytest.fixture(scope="module")
def vpn(truth):
    return next(p for p in truth["problems"] if p["id"] == "P-VPN-REKEY")


def _rca(change, quote="sa-lifetime 28800 -> 3600"):
    ev = Evidence(kind="change", ref=change or "vpn-gw-01", quote=quote, supports="s")
    return RCAReport(
        candidate_id="C1", hypotheses=[Hypothesis(statement="h", confidence="high", supporting=[ev], how_tested="t")],
        selected_root_cause="SA lifetime cut", causal_change=change, confidence="high",
        evidence_sufficiency="sufficient", five_whys=["x"], workaround="reconnect", permanent_fix="restore lifetime",
    )


def _write_run(out, env, p, rca, verdict="approve"):
    store = ITSMStore(env / "env")
    cand = ProblemCandidate(id="C1", title="VPN drops", ci=p["ci"], service="s", incident_numbers=p["incident_numbers"],
                            symptom_summary="s", recurrence_pattern="r", why_not_noise="w", confidence="high")
    tri = TriagedProblem(candidate_id="C1", priority="P1", impact_score=75, incident_count=1,
                         estimated_user_hours_lost=1, rationale="r", recommended_next_step="n")
    out.mkdir(exist_ok=True)
    (out / "detective_report.json").write_text(DetectiveReport(candidates=[cand], coverage_notes="").model_dump_json())
    (out / "triage_report.json").write_text(TriageReport(ranked=[tri]).model_dump_json())
    entry = {"report": rca.model_dump(), "verification": pipeline.verify_rca(rca, store)}
    (out / "rca_report.json").write_text(json.dumps({"C1": entry}))
    if verdict:
        review = CriticReview(candidate_id="C1", verdict=verdict, timing_ok=True, mechanism_ok=True,
                              log_signature_ok=True, confidence_ok=True, summary="checked")
        (out / "critic_report.json").write_text(json.dumps({"C1": {"review": review.model_dump()}}))
    gate.build_queue(out, env / "env")
    return out


def _codes(out):
    return {f["code"] for f in gate.get_item(out, "C1")["checks"]}


def test_open_then_sign_off(env, vpn, tmp_path):
    out = _write_run(tmp_path / "r", env, vpn, _rca(vpn["causal_change"]))
    assert gate.get_item(out, "C1")["status"] == "pending_approval" and not _codes(out)
    with pytest.raises(gate.GateError):  # sign-off cannot skip opening the problem
        gate.sign_off(out, "C1", "alex")
    rec = gate.open_problem(out, "C1", "alex")
    assert rec["number"] == "PRB0000001" and "permanent_fix" not in rec  # no fix before sign-off
    rec = gate.sign_off(out, "C1", "alex")
    assert rec["status"] == "rca_approved" and rec["permanent_fix"] == "restore lifetime"
    assert json.loads((out / "approval_queue.json").read_text())[0]["status"] == "rca_approved"
    with pytest.raises(gate.GateError):
        gate.sign_off(out, "C1", "alex")
    log = [json.loads(x) for x in (out / "audit.jsonl").read_text().splitlines()]
    assert [r["action"] for r in log if r["event"] == "human_decision"] == ["open", "signoff"]


@pytest.mark.parametrize("verdict,code", [("reject", "critic_reject"), ("revise", "critic_revise"), (None, "not_reviewed")])
def test_critic_blocks_sign_off_until_a_reason_is_given(env, vpn, tmp_path, verdict, code):
    out = _write_run(tmp_path / "r", env, vpn, _rca(vpn["causal_change"]), verdict=verdict)
    assert code in _codes(out)
    gate.open_problem(out, "C1", "alex")
    with pytest.raises(gate.GateError, match=code):
        gate.sign_off(out, "C1", "alex")
    with pytest.raises(gate.GateError):
        gate.sign_off(out, "C1", "alex", override="   ")
    rec = gate.sign_off(out, "C1", "alex", override="confirmed with the network team")
    assert rec["history"][-1]["overridden"] == [code]


def test_code_checks_do_not_rely_on_the_critic(env, vpn, truth, tmp_path):
    out = _write_run(tmp_path / "a", env, vpn, _rca(vpn["causal_change"], quote="invented firewall text"))
    assert "unverified_evidence" in _codes(out)
    out = _write_run(tmp_path / "b", env, vpn, _rca("CHG9999999"))
    assert "unknown_change" in _codes(out)
    store = ITSMStore(env / "env")
    first = store.impact_metrics(vpn["incident_numbers"])["first_seen"]
    later = next(c for c in store.changes if c["planned_start"] > first)
    out = _write_run(tmp_path / "c", env, vpn, _rca(later["number"], quote=later["change_details"]))
    assert "cause_after_onset" in _codes(out)


def test_reject_needs_name_and_reason(env, vpn, tmp_path):
    out = _write_run(tmp_path / "r", env, vpn, _rca(vpn["causal_change"]))
    with pytest.raises(gate.GateError):
        gate.reject(out, "C1", "alex", "")
    with pytest.raises(gate.GateError):
        gate.open_problem(out, "C1", " ")
    assert gate.reject(out, "C1", "alex", "duplicate")["status"] == "rejected"
    with pytest.raises(gate.GateError):
        gate.open_problem(out, "C1", "alex")


def test_pipeline_refuses_to_overwrite_human_decisions(env, vpn, tmp_path):
    out = _write_run(tmp_path / "r", env, vpn, _rca(vpn["causal_change"]))
    gate.open_problem(out, "C1", "alex")
    with pytest.raises(ValueError, match="human decisions"):
        asyncio.run(pipeline.run_pipeline(str(env / "env"), str(out)))


def test_cmdb_quote_from_the_reverse_dependency_list_verifies(env):
    store = ITSMStore(env / "env")
    ci, user = next((d, c["ci"]) for c in store.cmdb for d in c["depends_on"])
    assert store.verify_evidence("cmdb", ci, user)[0]


def test_critic_is_read_only():
    assert CRITIC_TOOLS <= {"get_incident", "impact_metrics", "cmdb_lookup", "log_patterns", "search_logs",
                            "list_changes", "get_change"}


def test_challenge_builds_wrong_reports_and_scores_them(env, vpn, truth, tmp_path):
    out = _write_run(tmp_path / "r", env, vpn, _rca(vpn["causal_change"]))
    store = ITSMStore(env / "env")
    det = json.loads((out / "detective_report.json").read_text())
    rca = json.loads((out / "rca_report.json").read_text())
    cases = challenge.build_cases(store, det, rca, truth)
    bad = cases["C1"]["entry"]
    assert cases["C1"]["kind"] == "wrong_change" and bad["report"]["causal_change"] != vpn["causal_change"]
    assert bad["verification"]["unverified"] == []  # it must not be catchable by quote checking alone
    assert vpn["causal_change"] not in json.dumps(bad)  # no hint towards the right answer

    def verdicts(v):
        return {"C1": {"review": {"verdict": v}}}

    s = challenge.score(cases, verdicts("reject"), verdicts("approve"), {"C1"})["aggregate"]
    assert (s["corrupted_caught"], s["correct_flagged"]) == (1, 0)
    s = challenge.score(cases, verdicts("approve"), verdicts("revise"), {"C1"})["aggregate"]
    assert (s["corrupted_caught"], s["correct_flagged"]) == (0, 1)


def test_pipeline_runs_critic_and_flags_a_rejection(env, vpn, tmp_path, monkeypatch):
    meta = RunMeta("a", 1, 0.01, "s", 0.1)
    cand = ProblemCandidate(id="C1", title="t", ci=vpn["ci"], service="s", incident_numbers=vpn["incident_numbers"],
                            symptom_summary="s", recurrence_pattern="r", why_not_noise="w", confidence="high")
    tri = TriagedProblem(candidate_id="C1", priority="P1", impact_score=1, incident_count=1,
                         estimated_user_hours_lost=1, rationale="r", recommended_next_step="n")

    async def det(*a, **k):
        return DetectiveReport(candidates=[cand], coverage_notes=""), meta

    async def triage(*a, **k):
        return TriageReport(ranked=[tri]), meta

    async def rca(*a, **k):
        return _rca(vpn["causal_change"]), meta

    async def critic(*a, **k):
        return CriticReview(candidate_id="C1", verdict="reject", timing_ok=False, mechanism_ok=False,
                            log_signature_ok=False, confidence_ok=False, summary="no"), meta

    for name, fake in (("run_pattern_detective", det), ("run_triage_analyst", triage),
                       ("run_rca_investigator", rca), ("run_critic", critic)):
        monkeypatch.setattr(pipeline, name, fake)
    summary = asyncio.run(pipeline.run_pipeline(str(env / "env"), str(tmp_path)))
    assert summary["reviewed"] == 1 and summary["total_cost_usd"] == 0.04
    assert "critic_reject" in _codes(tmp_path)
