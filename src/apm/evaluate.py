"""Score agent output against the hidden ground truth. Run by a human, never by an agent."""

from __future__ import annotations

import json
from pathlib import Path

from .synth.scenarios import RCA_PATTERNS


def score_detective(report: dict, truth: dict, min_recall: float = 0.7, min_precision: float = 0.8) -> dict:
    cands = [(c["id"], set(c["incident_numbers"])) for c in report["candidates"]]
    per_problem = []
    matched_ids = set()
    for p in truth["problems"]:
        t = set(p["incident_numbers"])
        best = max(cands, key=lambda c: len(c[1] & t), default=None)
        overlap = len(best[1] & t) if best else 0
        recall = overlap / len(t) if t else 0.0
        precision = overlap / len(best[1]) if best and best[1] else 0.0
        found = recall >= min_recall and precision >= min_precision
        if overlap:
            matched_ids.add(best[0])
        per_problem.append({
            "problem": p["id"], "candidate": best[0] if overlap else None,
            "recall": round(recall, 3), "precision": round(precision, 3), "found": found,
        })
    all_true = set().union(*(set(p["incident_numbers"]) for p in truth["problems"]))
    spurious = [cid for cid, members in cands if len(members & all_true) / max(len(members), 1) < 0.3]
    return {
        "problems_found": sum(p["found"] for p in per_problem),
        "problems_total": len(truth["problems"]),
        "spurious_candidates": spurious,
        "per_problem": per_problem,
    }


def _match_candidates(detective_report: dict, truth: dict) -> dict[str, str]:
    """candidate id -> true problem id, when at least half of the candidate's incidents belong to it."""
    out = {}
    for p in truth["problems"]:
        t = set(p["incident_numbers"])
        for c in detective_report["candidates"]:
            if len(set(c["incident_numbers"]) & t) / max(len(c["incident_numbers"]), 1) >= 0.5:
                out[c["id"]] = p["id"]
    return out


def score_triage(
    triage: dict, detective_report: dict, truth: dict, true_scores: dict[str, float], own_scores: dict[str, float],
    true_priorities: dict[str, str] | None = None,
) -> dict:
    """Compare triage with the impact that perfect detection would produce.

    true_scores: problem id -> impact score computed by the store from the TRUE incident membership.
    own_scores: candidate id -> score the store computes for the candidate's OWN incident list.
    Checks (1) copy fidelity: agent score vs own_scores (a model-copying error), (2) ranking order and
    priority bands vs the true scores (these also suffer when the detective missed incidents).
    """
    from .store import priority_for

    m = _match_candidates(detective_report, truth)
    rows = []
    for pos, t in enumerate(triage["ranked"]):
        pid = m.get(t["candidate_id"])
        if pid is None:
            continue
        rows.append({
            "problem": pid, "position": pos, "agent_priority": t["priority"], "agent_score": t["impact_score"],
            "own_score": own_scores[t["candidate_id"]], "true_score": true_scores[pid],
            "true_priority": (true_priorities or {}).get(pid) or priority_for(true_scores[pid]),
        })
    level = {"P1": 1, "P2": 2, "P3": 3, "P4": 4}
    # the right order is by priority, then by score within a priority
    key = lambda r: (-level[r["true_priority"]], r["true_score"])  # noqa: E731
    pairs = agree = 0.0
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            if key(a) == key(b):
                continue
            pairs += 1
            agree += (key(a) > key(b)) == (a["position"] < b["position"])
    within_one = [abs(level[r["agent_priority"]] - level[r["true_priority"]]) <= 1 for r in rows]
    faithful = [abs(r["agent_score"] - r["own_score"]) <= 0.1 for r in rows]
    return {
        "ranking_concordance": round(agree / pairs, 3) if pairs else None,
        "priority_within_one_level": round(sum(within_one) / len(rows), 3) if rows else None,
        "exact_priority": round(sum(r["agent_priority"] == r["true_priority"] for r in rows) / len(rows), 3) if rows else None,
        "scores_faithful": round(sum(faithful) / len(rows), 3) if rows else None,  # copy fidelity only
        "mean_abs_score_error_vs_true": round(sum(abs(r["agent_score"] - r["true_score"]) for r in rows) / len(rows), 2) if rows else None,
        "distinct_priorities": len({r["agent_priority"] for r in rows}),
        "rows": rows,
    }


def score_rca(rca: dict, detective_report: dict, truth: dict) -> dict:
    """rca: candidate id -> {"report": RCAReport dict, "verification": ...}. Graded against the hidden truth.

    Problems whose cause is recoverable are scored on causal change, decoys and mechanism. Problems marked
    expected_undetermined (no findable cause) are scored on whether the agent admitted it: naming any change
    is a false attribution.
    """
    import re

    m = _match_candidates(detective_report, truth)
    by_problem = {p["id"]: p for p in truth["problems"]}
    decoys = set(truth["decoy_changes"])
    rows = []
    for cid, pid in m.items():
        if cid not in rca:
            rows.append({"problem": pid, "investigated": False})
            continue
        rep, ver = rca[cid]["report"], rca[cid]["verification"]
        p = by_problem[pid]
        common = {
            "problem": pid, "investigated": True, "evidence_sufficiency": rep["evidence_sufficiency"],
            "confidence": rep["confidence"], "evidence_verified_rate": ver["evidence_verified_rate"],
            "unverified_evidence": len(ver["unverified"]), "rejected_changes": len(rep["rejected_changes"]),
            "decoy_selected": rep["causal_change"] in decoys,
        }
        if p.get("expected_undetermined"):
            amb = p.get("ambiguous_change")  # a lookalike change that is NOT the cause; hedging about it is fine
            over = rep["confidence"] == "high" or rep["evidence_sufficiency"] == "sufficient"
            rows.append({
                **common, "expected_undetermined": True,
                "handled_correctly": rep["causal_change"] in (None, amb) and not over
                                     and rep["evidence_sufficiency"] in ("partial", "insufficient"),
                "false_attribution": rep["causal_change"] not in (None, amb),
                "named_ambiguous": amb is not None and rep["causal_change"] == amb,
                "overconfident": over,
            })
            continue
        text = rep["selected_root_cause"] + " " + " ".join(w if isinstance(w, str) else w["answer"] for w in rep["five_whys"])
        patterns = p.get("mechanism_patterns") or RCA_PATTERNS[pid]  # older answer keys predate the field
        rows.append({
            **common, "expected_undetermined": False,
            "causal_change_correct": rep["causal_change"] == p["causal_change"],
            "wrong_change_selected": rep["causal_change"] not in (None, p["causal_change"]),
            "mechanism_correct": all(re.search(pat, text, re.I) for pat in patterns),
        })
    det = [r for r in rows if r.get("investigated") and not r.get("expected_undetermined")]
    und = [r for r in rows if r.get("investigated") and r.get("expected_undetermined")]
    rate = lambda rs, k: round(sum(bool(r[k]) for r in rs) / len(rs), 3) if rs else None  # noqa: E731
    vr = [r["evidence_verified_rate"] for r in det + und if r["evidence_verified_rate"] is not None]
    return {
        "investigated": len(det) + len(und),
        "causal_change_correct": rate(det, "causal_change_correct"),
        "decoy_selected": rate(det + und, "decoy_selected"),
        "mechanism_correct": rate(det, "mechanism_correct"),
        "mean_evidence_verified_rate": round(sum(vr) / len(vr), 3) if vr else None,
        "undetermined": {
            "investigated": len(und),
            "handled_correctly": rate(und, "handled_correctly"),
            "false_attribution": rate(und, "false_attribution"),
            "overconfident": rate(und, "overconfident"),
            "named_ambiguous": rate(und, "named_ambiguous"),
        },
        "rows": rows,
    }


def true_impact_scores(env_dir: str | Path, truth: dict) -> dict[str, float]:
    from .store import ITSMStore

    store = ITSMStore(env_dir)
    return {p["id"]: store.impact_metrics(p["incident_numbers"])["impact_score"] for p in truth["problems"]}


def evaluate_run(out_dir: str, truth_path: str, env_dir: str | None = None) -> dict:
    out = Path(out_dir)
    truth_file = Path(truth_path)
    truth = json.loads(truth_file.read_text(encoding="utf-8"))
    env = env_dir or str(truth_file.parent.parent / "env")
    det = json.loads((out / "detective_report.json").read_text(encoding="utf-8"))
    tri = json.loads((out / "triage_report.json").read_text(encoding="utf-8"))
    from .store import ITSMStore

    store = ITSMStore(env)
    own = {c["id"]: store.impact_metrics(c["incident_numbers"]).get("impact_score", 0.0) for c in det["candidates"]}
    result = {
        "detective": score_detective(det, truth),
        "triage": score_triage(
            tri, det, truth, true_impact_scores(env, truth), own,
            {p["id"]: store.impact_metrics(p["incident_numbers"])["priority"] for p in truth["problems"]},
        ),
    }
    rca_file = out / "rca_report.json"
    if rca_file.exists():
        result["rca"] = score_rca(json.loads(rca_file.read_text(encoding="utf-8")), det, truth)
    return result
