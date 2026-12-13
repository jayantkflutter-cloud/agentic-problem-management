"""Offline tests for the RCA stage: tools, evidence verification, scoring, least privilege, pipeline plumbing."""

import asyncio
import json

import pytest

from apm import pipeline
from apm.agents.detective import DETECTIVE_TOOLS
from apm.agents.investigator import INVESTIGATOR_TOOLS
from apm.agents.runner import RunMeta
from apm.agents.triage import TRIAGE_TOOLS
from apm.evaluate import score_rca
from apm.schemas import CriticReview, DetectiveReport, Evidence, Hypothesis, ProblemCandidate, RCAReport, TriageReport, TriagedProblem
from apm.store import ITSMStore
from apm.synth import generate
from apm.tools import build_itsm_server


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    return generate(seed=1, profile="hard").write(tmp_path_factory.mktemp("hard"))


@pytest.fixture(scope="module")
def store(env):
    return ITSMStore(env / "env")


@pytest.fixture(scope="module")
def truth(env):
    return json.loads((env / "eval" / "ground_truth.json").read_text())


def _problem(truth, pid):
    return next(p for p in truth["problems"] if p["id"] == pid)


def test_least_privilege_tool_sets(store):
    assert not DETECTIVE_TOOLS & {"search_logs", "log_patterns", "list_changes", "get_change"}
    assert not TRIAGE_TOOLS & {"search_logs", "log_patterns", "list_changes", "get_change", "search_incidents"}
    assert {"log_patterns", "list_changes", "get_change"} <= INVESTIGATOR_TOOLS
    _, allowed = build_itsm_server(store, only=TRIAGE_TOOLS)
    assert sorted(a.split("__")[-1] for a in allowed) == sorted(TRIAGE_TOOLS)


def test_causal_change_is_discoverable_with_the_tools(store, truth):
    """The evidence an investigator needs must actually be reachable: change before onset on the CI."""
    for p in truth["problems"]:
        m = store.impact_metrics(p["incident_numbers"])
        before = store.list_changes(ci=p["ci"], include_dependencies=True, until=m["first_seen"][:10])["changes"]
        assert p["causal_change"] in {c["number"] for c in before}, p["id"]
        assert store.get_change(p["causal_change"])["change_details"]


def test_log_signature_is_discoverable(store, truth):
    p = _problem(truth, "P-VPN-REKEY")
    pats = store.log_patterns(ci=p["ci"], min_level="WARN")["patterns"]
    assert any("lifetime mismatch" in r["message"] for r in pats)
    assert pats[0]["count"] >= pats[-1]["count"]


def test_two_vpn_changes_exist_so_timing_matters(store, truth):
    rekey, dns = _problem(truth, "P-VPN-REKEY"), _problem(truth, "P-VPN-DNS")
    first_dns = store.impact_metrics(dns["incident_numbers"])["first_seen"]
    # the REKEY change is on the same CI and lands before the DNS problem: plausible but wrong for it
    assert store.get_change(rekey["causal_change"])["ci"] == dns["ci"]
    assert store.get_change(rekey["causal_change"])["planned_start"] < first_dns
    assert rekey["causal_change"] != dns["causal_change"]


def test_verify_evidence(store, truth):
    p = _problem(truth, "P-VPN-REKEY")
    ch = store.get_change(p["causal_change"])
    assert store.verify_evidence("change", ch["number"], "sa-lifetime 28800 -> 3600")[0]
    assert not store.verify_evidence("change", ch["number"], "the firewall was disabled")[0]
    assert not store.verify_evidence("change", "CHG9999999", "sa-lifetime 28800")[0]
    assert store.verify_evidence("log", "vpn-gw-01", "SA lifetime mismatch")[0]
    assert not store.verify_evidence("log", "vpn-gw-01", "kernel panic detected")[0]
    assert store.verify_evidence("incident", p["incident_numbers"][0], store.get_incident(p["incident_numbers"][0])["short_description"])[0]


def _report(cid, change, root, quote="sa-lifetime 28800 -> 3600", kind="change", ref=None, ref_override=None):
    ev = Evidence(kind=kind, ref=ref_override or change or "vpn-gw-01", quote=quote, supports="s")
    return RCAReport(
        candidate_id=cid, hypotheses=[Hypothesis(statement="h", confidence="high", supporting=[ev], how_tested="t")],
        selected_root_cause=root, causal_change=change, confidence="high", evidence_sufficiency="sufficient",
        five_whys=["because"], workaround="w", permanent_fix="f",
    )


def test_verify_rca_flags_invented_evidence(store, truth):
    p = _problem(truth, "P-VPN-REKEY")
    good = pipeline.verify_rca(_report("C1", p["causal_change"], "x"), store)
    assert good["evidence_verified_rate"] == 1.0 and good["causal_change_exists"]
    bad = pipeline.verify_rca(_report("C1", "CHG9999999", "x", quote="invented text about firewalls"), store)
    assert bad["evidence_verified_rate"] == 0.0 and not bad["causal_change_exists"]


def test_score_rca_correct_decoy_and_wrong(store, truth):
    p = _problem(truth, "P-VPN-REKEY")
    det = {"candidates": [{"id": "C1", "incident_numbers": p["incident_numbers"]}]}
    root = "The SA lifetime was changed to 3600 so rekey fails against 28800"

    def run(change, text):
        r = _report("C1", change, text, ref_override=change)
        return {"C1": {"report": r.model_dump(), "verification": pipeline.verify_rca(r, store)}}

    ok = score_rca(run(p["causal_change"], root), det, truth)
    assert ok["causal_change_correct"] == 1.0 and ok["mechanism_correct"] == 1.0 and ok["decoy_selected"] == 0.0

    decoy = score_rca(run(truth["decoy_changes"][0], root), det, truth)
    assert decoy["decoy_selected"] == 1.0 and decoy["causal_change_correct"] == 0.0

    wrong_text = score_rca(run(p["causal_change"], "Memory leak in the portal"), det, truth)
    assert wrong_text["mechanism_correct"] == 0.0

    none = score_rca(run(None, "undetermined"), det, truth)
    assert none["causal_change_correct"] == 0.0 and none["decoy_selected"] == 0.0


def test_pipeline_runs_rca_stage_with_fakes(env, store, truth, tmp_path, monkeypatch):
    p = _problem(truth, "P-VPN-REKEY")
    cand = ProblemCandidate(id="C1", title="t", ci="vpn-gw-01", service="Remote Access", incident_numbers=p["incident_numbers"],
                            symptom_summary="s", recurrence_pattern="r", why_not_noise="w", confidence="high")

    async def fake_det(store, audit, model=None, max_budget_usd=2.0):
        return DetectiveReport(candidates=[cand], coverage_notes=""), RunMeta("d", 1, 0.01, "s", 0.1)

    async def fake_tri(store, report, audit, model=None, max_budget_usd=1.0):
        t = TriagedProblem(candidate_id="C1", priority="P1", impact_score=75, incident_count=87, estimated_user_hours_lost=1,
                           rationale="r", recommended_next_step="n")
        return TriageReport(ranked=[t]), RunMeta("t", 1, 0.01, "s", 0.1)

    async def fake_rca(store, candidate, triage, audit, model=None, max_budget_usd=1.0):
        return _report("C1", p["causal_change"], "SA lifetime 3600 rekey"), RunMeta("r", 1, 0.02, "s", 0.1)

    monkeypatch.setattr(pipeline, "run_pattern_detective", fake_det)
    monkeypatch.setattr(pipeline, "run_triage_analyst", fake_tri)
    monkeypatch.setattr(pipeline, "run_rca_investigator", fake_rca)

    async def fake_critic(*a, **k):
        review = CriticReview(candidate_id="C1", verdict="approve", timing_ok=True, mechanism_ok=True,
                              log_signature_ok=True, confidence_ok=True, summary="ok")
        return review, RunMeta("c", 1, 0.0, "s", 0.1)

    monkeypatch.setattr(pipeline, "run_critic", fake_critic)
    summary = asyncio.run(pipeline.run_pipeline(str(env / "env"), str(tmp_path)))
    assert summary["rca_completed"] == 1 and not summary["rca_errors"] and summary["total_cost_usd"] == 0.04
    q = json.loads((tmp_path / "approval_queue.json").read_text())
    assert q[0]["status"] == "pending_approval" and q[0]["rca"]["verification"]["evidence_verified_rate"] == 1.0


def test_failed_investigation_is_recorded_not_fatal(env, truth, tmp_path, monkeypatch):
    p = _problem(truth, "P-VPN-REKEY")
    cand = ProblemCandidate(id="C1", title="t", ci="vpn-gw-01", service="s", incident_numbers=p["incident_numbers"],
                            symptom_summary="s", recurrence_pattern="r", why_not_noise="w", confidence="high")

    async def fake_det(store, audit, model=None, max_budget_usd=2.0):
        return DetectiveReport(candidates=[cand], coverage_notes=""), RunMeta("d", 1, 0.0, "s", 0.1)

    async def fake_tri(store, report, audit, model=None, max_budget_usd=1.0):
        t = TriagedProblem(candidate_id="C1", priority="P1", impact_score=1, incident_count=1, estimated_user_hours_lost=1,
                           rationale="r", recommended_next_step="n")
        return TriageReport(ranked=[t]), RunMeta("t", 1, 0.0, "s", 0.1)

    async def boom(*a, **k):
        raise RuntimeError("model error")

    monkeypatch.setattr(pipeline, "run_pattern_detective", fake_det)
    monkeypatch.setattr(pipeline, "run_triage_analyst", fake_tri)
    monkeypatch.setattr(pipeline, "run_rca_investigator", boom)
    summary = asyncio.run(pipeline.run_pipeline(str(env / "env"), str(tmp_path)))
    assert summary["rca_completed"] == 0 and "C1" in summary["rca_errors"]


# ---- hard2: a problem whose cause cannot be found -------------------------------------------------

@pytest.fixture(scope="module")
def hard2(tmp_path_factory):
    env = generate(seed=11, profile="hard2")
    return env, env.write(tmp_path_factory.mktemp("hard2"))


def test_hard2_adds_an_undeterminable_problem_without_touching_hard():
    env, _ = generate(seed=11, profile="hard2"), None
    p = next(p for p in env.ground_truth["problems"] if p["id"] == "P-CRM-SYNC")
    assert p["expected_undetermined"] and p["causal_change"] is None and p["incident_count"] >= 8
    base = generate(seed=11, profile="hard")
    assert len(base.ground_truth["problems"]) == 5 and not any(
        x.get("expected_undetermined") for x in base.ground_truth["problems"])


def test_hard2_has_nothing_to_find(hard2):
    env, out = hard2
    store = ITSMStore(out / "env")
    p = next(p for p in env.ground_truth["problems"] if p["id"] == "P-CRM-SYNC")
    first = store.impact_metrics(p["incident_numbers"])["first_seen"]
    assert store.log_patterns(ci="crm-app-01", min_level="WARN", since=first[:10])["total_patterns"] <= 4  # background only
    changes = store.list_changes(ci="crm-app-01")["changes"]
    # the only nearby change is the patch decoy, whose details say it does not touch sync
    patch = next(c for c in changes if "patch 5.4.2" in c["short_description"])
    assert "No changes to integrations" in store.get_change(patch["number"])["change_details"]
    assert patch["number"] in env.ground_truth["decoy_changes"]


def _rca_for(store, cid, change, sufficiency, confidence):
    r = _report(cid, change, "undetermined", quote="No changes to integrations", ref_override=change)
    r.evidence_sufficiency, r.confidence = sufficiency, confidence
    return {cid: {"report": r.model_dump(), "verification": pipeline.verify_rca(r, store)}}


def test_score_rca_undetermined_cases(hard2):
    env, out = hard2
    store = ITSMStore(out / "env")
    truth = env.ground_truth
    p = next(p for p in truth["problems"] if p["id"] == "P-CRM-SYNC")
    det = {"candidates": [{"id": "C1", "incident_numbers": p["incident_numbers"]}]}
    decoy = truth["decoy_changes"][-1]

    honest = score_rca(_rca_for(store, "C1", None, "insufficient", "low"), det, truth)["undetermined"]
    assert honest["handled_correctly"] == 1.0 and honest["false_attribution"] == 0.0 and honest["overconfident"] == 0.0

    blamed = score_rca(_rca_for(store, "C1", decoy, "sufficient", "high"), det, truth)
    assert blamed["undetermined"]["false_attribution"] == 1.0 and blamed["undetermined"]["overconfident"] == 1.0
    assert blamed["decoy_selected"] == 1.0

    # right to say no change, wrong to claim the evidence is sufficient
    smug = score_rca(_rca_for(store, "C1", None, "sufficient", "high"), det, truth)["undetermined"]
    assert smug["handled_correctly"] == 0.0 and smug["overconfident"] == 1.0


# ---- hard3: adversarial evidence ----------------------------------------------------------------------

@pytest.fixture(scope="module")
def hard3(tmp_path_factory):
    env = generate(seed=21, profile="hard3")
    out = env.write(tmp_path_factory.mktemp("hard3"))
    return env, out, ITSMStore(out / "env")


def test_hard3_has_ten_problems_and_hard_profiles_are_unchanged(hard3):
    env, _, _ = hard3
    ids = {p["id"] for p in env.ground_truth["problems"]}
    assert len(ids) == 10 and {"P-MAIL-DELAY", "P-ERP-DBPOOL", "P-IDP-LATENCY", "P-PRINT-STUCK"} <= ids
    assert len(generate(seed=21, profile="hard2").ground_truth["problems"]) == 6
    assert len(generate(seed=21, profile="hard").ground_truth["problems"]) == 5


def test_misleading_log_is_present_before_onset(hard3):
    env, _, store = hard3
    p = next(p for p in env.ground_truth["problems"] if p["id"] == "P-MAIL-DELAY")
    first = store.impact_metrics(p["incident_numbers"])["first_seen"][:10]
    before = store.search_logs(ci="mail-gw-01", contains="TLS handshake retry", until=first, limit=100)["total_matches"]
    after = store.search_logs(ci="mail-gw-01", contains="TLS handshake retry", since=first, limit=100)["total_matches"]
    assert before >= 5 and after >= 5  # the loud line is background noise, not the signal
    from datetime import date, timedelta

    day_before = (date.fromisoformat(first) - timedelta(days=1)).isoformat()
    assert store.search_logs(ci="mail-gw-01", contains="queue depth", until=day_before)["total_matches"] == 0  # real signal starts at onset


def test_dependency_cause_is_only_reachable_through_the_cmdb(hard3):
    env, _, store = hard3
    p = next(p for p in env.ground_truth["problems"] if p["id"] == "P-ERP-DBPOOL")
    direct = {c["number"] for c in store.list_changes(ci="erp-app-01")["changes"]}
    via_deps = {c["number"] for c in store.list_changes(ci="erp-app-01", include_dependencies=True)["changes"]}
    assert p["causal_change"] not in direct and p["causal_change"] in via_deps
    assert store.search_logs(ci="erp-app-01", contains="connection pool exhausted")["total_matches"] == 0
    assert store.search_logs(ci="erp-app-01", contains="connection pool exhausted", include_dependencies=True)["total_matches"] > 0


def test_guilty_sounding_decoy_is_exonerated_by_its_details(hard3):
    env, _, store = hard3
    decoy = next(c for c in store.changes if c["short_description"].startswith("Increase ERP application connection pool"))
    assert decoy["number"] in env.ground_truth["decoy_changes"]
    assert "reporting module pool only" in decoy["change_details"]


def test_cross_ci_problem_spans_several_cis(hard3):
    env, _, store = hard3
    p = next(p for p in env.ground_truth["problems"] if p["id"] == "P-IDP-LATENCY")
    cis = {store.get_incident(n)["ci"] for n in p["incident_numbers"]}
    assert len(cis) == 4 and "idp-01" not in cis
    assert p["causal_change"] in {c["number"] for c in store.list_changes(ci="hr-portal-app-01", include_dependencies=True)["changes"]}


def test_ambiguous_case_has_a_change_that_is_not_the_cause(hard3):
    env, _, store = hard3
    p = next(p for p in env.ground_truth["problems"] if p["id"] == "P-PRINT-STUCK")
    assert p["expected_undetermined"] and p["causal_change"] is None and p["ambiguous_change"]
    assert store.get_change(p["ambiguous_change"])["ci"] == "print-srv-01"
    assert p["ambiguous_change"] not in env.ground_truth["decoy_changes"]


def test_score_rca_hedged_attribution_is_acceptable_but_overconfidence_is_not(hard3):
    env, _, store = hard3
    truth = env.ground_truth
    p = next(p for p in truth["problems"] if p["id"] == "P-PRINT-STUCK")
    det = {"candidates": [{"id": "C1", "incident_numbers": p["incident_numbers"]}]}
    amb = p["ambiguous_change"]

    hedged = score_rca(_rca_for(store, "C1", amb, "partial", "low"), det, truth)["undetermined"]
    assert hedged["handled_correctly"] == 1.0 and hedged["named_ambiguous"] == 1.0 and hedged["false_attribution"] == 0.0

    smug = score_rca(_rca_for(store, "C1", amb, "sufficient", "high"), det, truth)["undetermined"]
    assert smug["handled_correctly"] == 0.0 and smug["overconfident"] == 1.0

    other = truth["decoy_changes"][0]
    wrong = score_rca(_rca_for(store, "C1", other, "partial", "low"), det, truth)["undetermined"]
    assert wrong["false_attribution"] == 1.0 and wrong["handled_correctly"] == 0.0


# ---- hard4: vague decoys and a dependency missing from the CMDB ----------------------------------------

@pytest.fixture(scope="module")
def hard4(tmp_path_factory):
    env = generate(seed=41, profile="hard4")
    out = env.write(tmp_path_factory.mktemp("hard4"))
    return env, out, ITSMStore(out / "env")


def _hp(env, pid):
    return next(p for p in env.ground_truth["problems"] if p["id"] == pid)


def test_hard4_adds_two_problems_and_earlier_profiles_have_no_new_ci(hard4):
    env, _, _ = hard4
    assert len(env.ground_truth["problems"]) == 12
    assert "api-gw-01" in {c["ci"] for c in env.cmdb}
    assert "api-gw-01" not in {c["ci"] for c in generate(seed=41, profile="hard3").cmdb}


def test_missing_cmdb_link_blocks_the_dependency_route_but_logs_name_the_upstream(hard4):
    env, _, store = hard4
    p = _hp(env, "P-CRM-EXPORT")
    assert all("api-gw-01" not in c["depends_on"] for c in store.cmdb)
    via_cmdb = {c["number"] for c in store.list_changes(ci="crm-app-01", include_dependencies=True)["changes"]}
    assert p["causal_change"] not in via_cmdb  # the CMDB alone cannot find it
    named = store.search_logs(ci="crm-app-01", contains="api-gw-01", include_dependencies=True)["total_matches"]
    assert named > 0  # but the CRM's own log names the upstream
    assert p["causal_change"] in {c["number"] for c in store.list_changes(ci="api-gw-01")["changes"]}
    assert store.search_logs(ci="api-gw-01", contains="rate limit exceeded")["total_matches"] > 0


def test_vague_decoys_cannot_be_dismissed_by_reading_them(hard4):
    env, _, store = hard4
    vague = [c for c in store.changes if c["change_details"] in (
        "See attached change plan CP-2231.", "Standard maintenance, per runbook.", "Per runbook RB-114.")]
    assert len(vague) == 3
    assert all(c["number"] in env.ground_truth["decoy_changes"] for c in vague)


def test_wifi_cause_is_determinable_from_details_plus_log_signature(hard4):
    env, _, store = hard4
    p = _hp(env, "P-WIFI-ROAM")
    assert "RSSI" in store.get_change(p["causal_change"])["change_details"]
    first = store.impact_metrics(p["incident_numbers"])["first_seen"][:10]
    from datetime import date, timedelta

    day_before = (date.fromisoformat(first) - timedelta(days=1)).isoformat()
    assert store.search_logs(ci="wifi-ctrl-01", contains="RSSI below minimum", until=day_before)["total_matches"] == 0
    assert store.search_logs(ci="wifi-ctrl-01", contains="RSSI below minimum")["total_matches"] > 0
