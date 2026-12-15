"""First observed versus report time, telemetry cross-check, and evidence on every why."""

import json

import pytest

from apm import gate
from apm.schemas import Evidence, Hypothesis, RCAReport, Why
from apm.store import ITSMStore
from apm.synth import generate
from apm.verify import report_hash, verify_rca


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    env = generate(seed=1, profile="hard")
    out = env.write(tmp_path_factory.mktemp("forensics"))
    vpn = next(p for p in env.ground_truth["problems"] if p["id"] == "P-VPN-REKEY")
    return env, ITSMStore(out / "env"), vpn


def test_first_observed_is_tracked_apart_from_report_time(world):
    env, store, vpn = world
    known = [i for i in env.incidents if i["first_observed_at"]]
    assert 0 < len(known) < len(env.incidents)  # not every desk captures it
    assert all(i["first_observed_at"] <= i["opened_at"] for i in known)
    m = store.impact_metrics(vpn["incident_numbers"])
    assert m["first_observed"] <= m["first_seen"] and m["observed_time_recorded"] > 0


def test_telemetry_shows_the_fault_and_can_be_quoted(world):
    _, store, vpn = world
    series = {s["ref"]: s for s in store.list_metrics("vpn-gw-01")["series"]}
    fault = series["vpn-gw-01/ike_rekey_failures"]
    assert fault["unusual_points"] > 0 and series["vpn-gw-01/cpu_percent"]["unusual_points"] == 0
    change = store.get_change(vpn["causal_change"])
    assert fault["first_unusual"].split(" at ")[1] > change["planned_start"]
    assert store.verify_evidence("metric", fault["ref"], fault["first_unusual"])[0]
    assert not store.verify_evidence("metric", fault["ref"], "vpn-gw-01 ike_rekey_failures=9999 at 2026")[0]


def _report(store, vpn, metric=True, whys=None):
    change = Evidence(kind="change", ref=vpn["causal_change"], quote="sa-lifetime 28800 -> 3600", supports="s")
    log = Evidence(kind="log", ref="vpn-gw-01", quote="SA lifetime mismatch", supports="s")
    point = next(s for s in store.list_metrics("vpn-gw-01")["series"] if s["ref"].endswith("rekey_failures"))
    seen = Evidence(kind="metric", ref=point["ref"], quote=point["first_unusual"], supports="s")
    return RCAReport(
        candidate_id="C1", selected_root_cause="key lifetime", causal_change=vpn["causal_change"], confidence="high",
        evidence_sufficiency="sufficient", workaround="w", permanent_fix="f",
        hypotheses=[Hypothesis(statement="h", confidence="high", how_tested="t",
                               supporting=[change, log] + ([seen] if metric else []))],
        five_whys=whys or [Why(question="why drops?", answer="rekey fails", evidence=[log], established=True)],
    )


def _codes(store, vpn, report):
    entry = {"report": report.model_dump()}
    review = {"review": {"verdict": "approve"}, "rca_sha": report_hash(entry["report"])}
    return {f["code"] for f in gate.checks(entry, review, vpn["incident_numbers"], store)}


def test_cause_must_be_cross_checked_against_monitoring(world):
    _, store, vpn = world
    assert not _codes(store, vpn, _report(store, vpn))
    assert "not_cross_checked" in _codes(store, vpn, _report(store, vpn, metric=False))


def test_each_why_carries_its_own_evidence(world):
    _, store, vpn = world
    guess = Why(question="why was it changed?", answer="no review", evidence=[], established=True)
    honest = Why(question="why was it changed?", answer="no review?", evidence=[], established=False)
    assert "unproven_why" in _codes(store, vpn, _report(store, vpn, whys=[guess]))
    assert _codes(store, vpn, _report(store, vpn, whys=[honest])) == {"open_why"}
    invented = Why(question="q", answer="a", established=True,
                   evidence=[Evidence(kind="log", ref="vpn-gw-01", quote="firewall was switched off", supports="s")])
    assert verify_rca(_report(store, vpn, whys=[invented]), store)["unverified"]


def test_reports_with_plain_sentence_whys_still_load(world):
    _, store, vpn = world
    data = _report(store, vpn).model_dump()
    data["five_whys"] = ["Why? Because."]
    assert RCAReport.model_validate(data).five_whys[0].answer == "Why? Because."
    assert "whys_not_evidenced" in {f["code"] for f in gate._why_chain(data["five_whys"])}
