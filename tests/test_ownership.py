"""Who owns each piece of evidence, supplier write-ups, and reported time versus failure time."""

import json
import shutil

import pytest

from apm import gate
from apm.schemas import Evidence, Hypothesis, RCAReport
from apm.store import ITSMStore
from apm.synth import generate
from apm.verify import report_hash, verify_rca


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    out = generate(seed=1, profile="hard").write(tmp_path_factory.mktemp("own"))
    (out / "env" / "metrics.jsonl").unlink()  # telemetry checks have their own tests
    return out


@pytest.fixture(scope="module")
def vpn(base):
    truth = json.loads((base / "eval" / "ground_truth.json").read_text())
    return next(p for p in truth["problems"] if p["id"] == "P-VPN-REKEY")


@pytest.fixture
def env(base, vpn, tmp_path):
    """The VPN gateway belongs to a supplier, who has sent a write-up."""
    env = tmp_path / "env"
    shutil.copytree(base / "env", env)
    cmdb = json.loads((env / "cmdb.json").read_text())
    next(c for c in cmdb if c["ci"] == "vpn-gw-01")["supplier"] = "Acme Networks"
    (env / "cmdb.json").write_text(json.dumps(cmdb))
    report = {"id": "SUP0001", "supplier": "Acme Networks", "ci": "vpn-gw-01",
              "incident_numbers": vpn["incident_numbers"][:2],
              "statement": "We believe a shortened key lifetime on the gateway caused the drops."}
    (env / "supplier_reports.jsonl").write_text(json.dumps(report) + "\n")
    return env


def _evidence(kind, ref, quote):
    return Evidence(kind=kind, ref=ref, quote=quote, supports="s")


def _rca(vpn, *evidence):
    return RCAReport(
        candidate_id="C1", hypotheses=[Hypothesis(statement="h", confidence="high", supporting=list(evidence),
                                                  how_tested="t")],
        selected_root_cause="key lifetime", causal_change=vpn["causal_change"], confidence="high",
        evidence_sufficiency="sufficient", five_whys=["x"], workaround="w", permanent_fix="f",
    )


def _codes(vpn, report, store):
    entry = {"report": report.model_dump(), "verification": {}}
    review = {"review": {"verdict": "approve"}, "rca_sha": report_hash(entry["report"])}
    return {f["code"] for f in gate.checks(entry, review, vpn["incident_numbers"], store)}


SUPPLIER = ("supplier", "SUP0001", "shortened key lifetime on the gateway")
LOG = ("log", "vpn-gw-01", "SA lifetime mismatch")


def test_supplier_write_up_is_shown_with_the_incident_and_quotable(env, vpn):
    store = ITSMStore(env)
    assert store.get_incident(vpn["incident_numbers"][0])["supplier_reports"][0]["id"] == "SUP0001"
    assert store.verify_evidence(*SUPPLIER)[0]
    assert not store.verify_evidence("supplier", "SUP0001", "the supplier accepts full liability")[0]


def test_every_piece_of_evidence_has_an_owner(env, vpn):
    store = ITSMStore(env)
    report = _rca(vpn, _evidence(*SUPPLIER), _evidence(*LOG))
    owners = verify_rca(report, store)["evidence"]
    assert [o["owner"] for o in owners] == ["Network Operations"] * 2
    assert all(o["supplier"] == "Acme Networks" and o["verified"] for o in owners)


def test_supplier_account_alone_does_not_establish_a_cause(env, vpn):
    store = ITSMStore(env)
    alone = _codes(vpn, _rca(vpn, _evidence(*SUPPLIER)), store)
    assert {"supplier_claim_only", "failure_time_unconfirmed"} <= alone
    assert _codes(vpn, _rca(vpn, _evidence(*SUPPLIER), _evidence(*LOG)), store) <= {"no_telemetry", "open_why"}


def test_ticket_times_alone_do_not_confirm_when_it_failed(env, vpn):
    store = ITSMStore(env)
    change = _evidence("change", vpn["causal_change"], "sa-lifetime 28800 -> 3600")
    assert "failure_time_unconfirmed" in _codes(vpn, _rca(vpn, change), store)


def test_captured_failure_time_beats_report_time(env, vpn):
    rows = [json.loads(x) for x in (env / "incidents.jsonl").read_text().splitlines()]
    next(r for r in rows if r["number"] == vpn["incident_numbers"][-1])["first_observed_at"] = "2026-01-05T00:00:00Z"
    (env / "incidents.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert "cause_after_onset" in _codes(vpn, _rca(vpn, _evidence(*LOG)), ITSMStore(env))
