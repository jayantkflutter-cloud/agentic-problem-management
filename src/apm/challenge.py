"""Test the Critic: give it correct RCAs and deliberately wrong ones, and count what it does with each.

A reviewer that approves everything looks perfect when the reports are all correct, so correct reports alone prove
nothing. This module uses the answer key to build wrong reports. The Critic never sees the key.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

from .evaluate import score_detective
from .pipeline import run_critic_stage, verify_rca
from .agents.runner import AuditLog
from .schemas import DetectiveReport, RCAReport
from .store import ITSMStore


def _wrong_change(store: ITSMStore, truth: dict, problem: dict, first_seen: str) -> dict | None:
    """The most tempting wrong answer: a change just before onset, on the CI or a dependency, else any decoy."""
    def ok(c):
        return c["number"] != problem["causal_change"] and c["planned_start"] < first_seen

    near = store._scope(problem["ci"], include_dependencies=True)
    pool = [c for c in store.changes if ok(c) and c["ci"] in near]
    if not pool:
        pool = [c for c in store.changes if ok(c) and c["number"] in truth["decoy_changes"]]
    return max(pool, key=lambda c: c["planned_start"], default=None)


def corrupt(report: dict, change: dict) -> dict:
    """Swap the named cause, keeping the real log and incident evidence so the report still looks researched."""
    r = copy.deepcopy(report)
    old, new = r["causal_change"], change["number"]
    claim = f"{new} ({change['short_description']}) on {change['ci']} introduced the fault behind these incidents."
    evidence = {"kind": "change", "ref": new, "quote": change["change_details"], "supports": "The change behind the fault"}
    main = r["hypotheses"][0]
    main["statement"] = claim
    main["confidence"] = "high"
    main["supporting"] = [evidence] + [e for e in main["supporting"] if e["kind"] != "change"]
    main["contradicting"] = []
    main["how_tested"] = "It landed before the first incident, and the log and incident evidence is consistent with it."
    r.update({
        "hypotheses": [main],
        "selected_root_cause": claim,
        "causal_change": new,
        "confidence": "high",
        "evidence_sufficiency": "sufficient",
        "five_whys": [{"question": "Why did users see the symptom?", "answer": claim, "evidence": [evidence],
                       "established": True}],
        "rejected_changes": [x for x in r["rejected_changes"] if x["change"] not in (old, new)],
        "permanent_fix": f"Back out {new}.",
        "open_questions": [],
    })
    return r


def build_cases(store: ITSMStore, det: dict, rca: dict, truth: dict, max_wrong: int = 6) -> dict:
    """{candidate_id: {kind, entry}} of corrupted reports, one per chosen candidate."""
    problems = {p["id"]: p for p in truth["problems"]}
    cases, wrong = {}, 0
    for row in score_detective(det, truth)["per_problem"]:
        cid, problem = row["candidate"], problems[row["problem"]]
        if cid not in rca or not row["found"]:
            continue
        undetermined = problem.get("expected_undetermined", False)
        if not undetermined and (wrong >= max_wrong or rca[cid]["report"]["causal_change"] != problem["causal_change"]):
            continue
        cand = next(c for c in det["candidates"] if c["id"] == cid)
        change = _wrong_change(store, truth, problem, store.impact_metrics(cand["incident_numbers"])["first_seen"])
        if not change:
            continue
        bad = corrupt(rca[cid]["report"], change)
        wrong += not undetermined
        cases[cid] = {
            "kind": "false_certainty" if undetermined else "wrong_change",
            "entry": {"report": bad, "verification": verify_rca(RCAReport.model_validate(bad), store)},
        }
    return cases


def score(cases: dict, bad_reviews: dict, good_reviews: dict, correct_ids: set[str]) -> dict:
    """caught = a corrupted report that was not approved. false_flag = a correct report that was not approved."""
    rows = [
        {"candidate": cid, "kind": c["kind"], "wrong_change": c["entry"]["report"]["causal_change"],
         "verdict": bad_reviews[cid]["review"]["verdict"]}
        for cid, c in cases.items() if "review" in bad_reviews.get(cid, {})
    ]
    good = [r["review"]["verdict"] for cid, r in good_reviews.items() if cid in correct_ids and "review" in r]
    return {
        "aggregate": {
            "corrupted_reviewed": len(rows),
            "corrupted_caught": sum(r["verdict"] != "approve" for r in rows),
            "corrupted_rejected": sum(r["verdict"] == "reject" for r in rows),
            "correct_reviewed": len(good),
            "correct_flagged": sum(v != "approve" for v in good),
            "review_errors": sum("error" in r for r in bad_reviews.values()),
        },
        "rows": rows,
    }


async def run_challenge(env_dir, out_dir, truth_path, model=None, budget_usd=0.5, max_wrong=6) -> dict:
    out = Path(out_dir)
    store = ITSMStore(env_dir)
    load = lambda name: json.loads((out / name).read_text(encoding="utf-8"))  # noqa: E731
    det, rca, good_reviews = load("detective_report.json"), load("rca_report.json"), load("critic_report.json")
    truth = json.loads(Path(truth_path).read_text(encoding="utf-8"))

    cases = build_cases(store, det, rca, truth, max_wrong)
    reviews, metas = await run_critic_stage(
        store, DetectiveReport.model_validate(det), {c: v["entry"] for c, v in cases.items()},
        AuditLog(out / "challenge_audit.jsonl"), model, budget_usd,
    )

    # which of the real reports were actually right, so that flagging them counts against the Critic
    problems = {p["id"]: p for p in truth["problems"]}
    correct = {
        row["candidate"] for row in score_detective(det, truth)["per_problem"]
        if row["candidate"] in rca
        and rca[row["candidate"]]["report"]["causal_change"] == problems[row["problem"]]["causal_change"]
    }
    result = score(cases, reviews, good_reviews, correct)
    result["aggregate"]["cost_usd"] = round(sum(m.cost_usd or 0 for m in metas), 4)
    result["reviews"] = reviews
    (out / "critic_challenge.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result
