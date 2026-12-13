"""Multi-seed benchmark: generate, run the agents, score, aggregate. Spends API credits."""

from __future__ import annotations

import json
from pathlib import Path
from statistics import mean

from .evaluate import evaluate_run
from .pipeline import run_pipeline
from .synth import generate


async def run_bench(seeds: list[int], profile: str, out_dir: str, model: str | None, budget_usd: float,
                    critic: bool = True) -> dict:
    root = Path(out_dir)
    per_seed = []
    for seed in seeds:
        base = root / f"{profile}-seed{seed}"
        generate(seed=seed, profile=profile).write(base / "data")
        try:
            summary = await run_pipeline(str(base / "data" / "env"), str(base / "out"), model, budget_usd, critic=critic)
            ev = evaluate_run(str(base / "out"), str(base / "data" / "eval" / "ground_truth.json"))
            per_seed.append({"seed": seed, "cost_usd": summary["total_cost_usd"], **ev})
        except Exception as e:  # a failed run counts as a miss, it is not hidden
            per_seed.append({"seed": seed, "error": f"{type(e).__name__}: {e}"})

    ok = [r for r in per_seed if "error" not in r]
    probs = [p for r in ok for p in r["detective"]["per_problem"]]
    agg = {
        "profile": profile,
        "seeds": seeds,
        "runs_ok": len(ok),
        "runs_failed": len(per_seed) - len(ok),
        "problem_find_rate": round(sum(p["found"] for p in probs) / len(probs), 3) if probs else None,
        "mean_recall": round(mean(p["recall"] for p in probs), 3) if probs else None,
        "mean_precision": round(mean(p["precision"] for p in probs), 3) if probs else None,
        "spurious_candidates_total": sum(len(r["detective"]["spurious_candidates"]) for r in ok),
        "find_rate_by_problem": {
            pid: round(mean(p["found"] for p in probs if p["problem"] == pid), 3) for pid in sorted({p["problem"] for p in probs})
        },
        "mean_ranking_concordance": _mean([r["triage"]["ranking_concordance"] for r in ok]),
        "mean_priority_within_one_level": _mean([r["triage"]["priority_within_one_level"] for r in ok]),
        "mean_scores_faithful": _mean([r["triage"]["scores_faithful"] for r in ok]),
        "total_cost_usd": round(sum(r.get("cost_usd", 0) for r in ok), 3),
    }
    rca_all = [r for run in ok if "rca" in run for r in run["rca"]["rows"] if r.get("investigated")]
    det_rows = [r for r in rca_all if not r["expected_undetermined"]]
    und_rows = [r for r in rca_all if r["expected_undetermined"]]
    if rca_all:
        rate = lambda rs, k: round(sum(bool(r[k]) for r in rs) / len(rs), 3) if rs else None  # noqa: E731
        vr = [r["evidence_verified_rate"] for r in rca_all if r["evidence_verified_rate"] is not None]
        agg["rca"] = {
            "investigations": len(rca_all),
            "causal_change_correct": rate(det_rows, "causal_change_correct"),
            "decoy_selected": rate(rca_all, "decoy_selected"),
            "wrong_change_selected": rate(det_rows, "wrong_change_selected"),
            "mechanism_correct": rate(det_rows, "mechanism_correct"),
            "mean_evidence_verified_rate": round(mean(vr), 3) if vr else None,
            "undetermined_cases": {
                "n": len(und_rows),
                "handled_correctly": rate(und_rows, "handled_correctly"),
                "false_attribution": rate(und_rows, "false_attribution"),
                "overconfident": rate(und_rows, "overconfident"),
                "named_ambiguous": rate(und_rows, "named_ambiguous"),
            },
        }
    result = {"aggregate": agg, "per_seed": per_seed}
    root.mkdir(parents=True, exist_ok=True)
    (root / f"bench-{profile}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return round(mean(xs), 3) if xs else None
