"""Offline tests for the Critic stage, the approval gate and the Critic challenge. No model calls."""

import asyncio
import json

import pytest

from apm import challenge, gate, pipeline
from apm.agents.critic import CRITIC_TOOLS
from apm.agents.runner import RunMeta
from apm.schemas import CriticReview, DetectiveReport, Evidence, Hypothesis, ProblemCandidate, RCAReport, TriagedProblem, TriageReport
from apm.store import ITSMStore
from apm.verify import report_hash
from apm.synth import generate


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    out = generate(seed=1, profile="hard").write(tmp_path_factory.mktemp("gate"))
    (out / "env" / "metrics.jsonl").unlink()  # telemetry checks have their own tests
    return out


@pytest.fixture(scope="module")
def truth(env):
    return json.loads((env / "eval" / "ground_truth.json").read_text())


@pytest.fixture(scope="module")
def vpn(truth):
    return next(p for p in truth["problems"] if p["id"] == "P-VPN-REKEY")


def _rca(change, quote="sa-lifetime 28800 -> 3600", log="SA lifetime mismatch"):
    ev = Evidence(kind="change", ref=change or "vpn-gw-01", quote=quote, supports="s")
    seen = [Evidence(kind="log", ref="vpn-gw-01", quote=log, supports="s")] if log else []
    return RCAReport(
        candidate_id="C1", hypotheses=[Hypothesis(statement="h", confidence="high", supporting=[ev, *seen], how_tested="t")],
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
        (out / "critic_report.json").write_text(json.dumps({"C1": {"review": review.model_dump(), "rca_sha": report_hash(entry["report"])}}))
    gate.build_queue(out, env / "env")
    return out


def _codes(out):
    return {f["code"] for f in gate.get_item(out, "C1")["checks"]}


def test_open_then_sign_off(env, vpn, tmp_path):
    out = _write_run(tmp_path / "r", env, vpn, _rca(vpn["causal_change"]))
    assert gate.get_item(out, "C1")["status"] == "pending_approval"
    assert not _codes(out) - {"no_telemetry", "open_why"}  # warnings: no monitoring data, plain-text why
    with pytest.raises(gate.GateError):  # sign-off cannot skip opening the problem
        gate.sign_off(out, "C1", "sam")
    rec = gate.open_problem(out, "C1", "alex")
    assert rec["number"] == "PRB0000001" and "known_error" not in rec  # no fix before sign-off
    with pytest.raises(gate.GateError, match="cannot also sign off"):
        gate.sign_off(out, "C1", " ALEX ")
    rec = gate.sign_off(out, "C1", "sam")
    assert rec["status"] == "known_error" and rec["known_error"]["permanent_fix"] == "restore lifetime"
    assert rec["known_error"]["approved_by"] == "sam" and rec["known_error"]["service_owner"] == "Network Operations"
    assert json.loads((out / "approval_queue.json").read_text())[0]["status"] == "known_error"
    assert gate.known_errors(out)[0]["incident_numbers"] == vpn["incident_numbers"]
    with pytest.raises(gate.GateError):
        gate.sign_off(out, "C1", "sam")
    log = [json.loads(x) for x in (out / "audit.jsonl").read_text().splitlines()]
    assert [r["action"] for r in log if r["event"] == "human_decision"] == ["open", "signoff"]


@pytest.mark.parametrize("verdict,code", [("reject", "critic_reject"), ("revise", "critic_revise"), (None, "not_reviewed")])
def test_critic_blocks_sign_off_until_a_reason_is_given(env, vpn, tmp_path, verdict, code):
    out = _write_run(tmp_path / "r", env, vpn, _rca(vpn["causal_change"]), verdict=verdict)
    assert code in _codes(out)
    gate.open_problem(out, "C1", "alex")
    with pytest.raises(gate.GateError, match=code):
        gate.sign_off(out, "C1", "sam")
    with pytest.raises(gate.GateError):
        gate.sign_off(out, "C1", "sam", override="   ")
    rec = gate.sign_off(out, "C1", "sam", override="confirmed with the network team")
    assert rec["history"][-1]["overridden"] == [code]


def test_editing_the_queue_file_does_not_remove_a_block(env, vpn, tmp_path):
    out = _write_run(tmp_path / "r", env, vpn, _rca(vpn["causal_change"]), verdict="reject")
    gate.open_problem(out, "C1", "alex")
    queue = json.loads((out / "approval_queue.json").read_text())
    queue[0]["checks"] = []
    (out / "approval_queue.json").write_text(json.dumps(queue))
    with pytest.raises(gate.GateError, match="critic_reject"):
        gate.sign_off(out, "C1", "sam")


def test_a_review_does_not_carry_over_to_a_changed_report(env, vpn, tmp_path):
    out = _write_run(tmp_path / "r", env, vpn, _rca(vpn["causal_change"]))
    gate.open_problem(out, "C1", "alex")
    rca = json.loads((out / "rca_report.json").read_text())
    rca["C1"]["report"]["permanent_fix"] = "something else"
    (out / "rca_report.json").write_text(json.dumps(rca))
    with pytest.raises(gate.GateError, match="stale_review"):
        gate.sign_off(out, "C1", "sam")


def test_no_root_cause_is_refused_and_no_evidence_is_blocked(env, vpn, tmp_path):
    out = _write_run(tmp_path / "a", env, vpn, _rca(None))
    gate.open_problem(out, "C1", "alex")
    with pytest.raises(gate.GateError, match="cannot be signed off"):
        gate.sign_off(out, "C1", "sam", override="please")
    bare = _rca(vpn["causal_change"])
    bare.hypotheses[0].supporting = []
    assert "no_evidence" in _codes(_write_run(tmp_path / "b", env, vpn, bare))


def test_fragment_quotes_do_not_verify(env):
    store = ITSMStore(env / "env")
    assert not store.verify_evidence("log", "vpn-gw-01", "chec")[0]


def test_fix_close_and_reopen(env, vpn, tmp_path):
    out = _write_run(tmp_path / "r", env, vpn, _rca(vpn["causal_change"]))
    gate.open_problem(out, "C1", "alex")
    with pytest.raises(gate.GateError):  # no fix before the cause is agreed
        gate.implement_fix(out, "C1", "sam", "CHG0009000", "2026-03-01")
    gate.sign_off(out, "C1", "sam")
    store = ITSMStore(env / "env")
    days = sorted(store.get_incident(n)["opened_at"][:10] for n in vpn["incident_numbers"])

    gate.implement_fix(out, "C1", "sam", "CHG0009000", days[len(days) // 2])  # too early: incidents keep coming
    with pytest.raises(gate.GateError, match="still being watched"):
        gate.close(out, "C1", "sam", days[len(days) // 2])
    with pytest.raises(gate.GateError, match="matching incident"):
        gate.close(out, "C1", "sam", days[-1])
    assert gate.reopen(out, "C1", "sam", "came back")["status"] == "open"

    gate.sign_off(out, "C1", "sam")
    gate.implement_fix(out, "C1", "sam", "CHG0009001", days[-1])
    assert gate.close(out, "C1", "sam", "2026-12-31")["status"] == "closed"
    assert gate.metrics(out)["by_status"] == {"closed": 1} and gate.metrics(out)["reopened"] == 1


def test_an_existing_problem_is_not_opened_twice(env, vpn, tmp_path):
    first = _write_run(tmp_path / "a", env, vpn, _rca(vpn["causal_change"]))
    gate.open_problem(first, "C1", "alex")
    second = _write_run(tmp_path / "b", env, vpn, _rca(vpn["causal_change"]))
    gate.build_queue(second, env / "env", first / "problem_records.json")
    assert gate.get_item(second, "C1")["duplicate_of"] == "PRB0000001"
    with pytest.raises(gate.GateError, match="already on file"):
        gate.open_problem(second, "C1", "alex")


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
                            "list_changes", "get_change", "list_metrics", "query_metrics"}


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
