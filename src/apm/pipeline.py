"""Detect -> triage -> investigate -> critic -> human approval queue. Agents propose; nothing is created without approval."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from .agents import run_critic, run_pattern_detective, run_rca_investigator, run_triage_analyst
from .agents.runner import AuditLog
from .gate import RECORDS_FILE, build_queue
from .schemas import DetectiveReport, RCAReport
from .store import ITSMStore


def sanitize(report: DetectiveReport, store: ITSMStore) -> tuple[DetectiveReport, list[str]]:
    """Drop incident numbers the model invented. Returns the cleaned report and a list of warnings."""
    warnings = []
    for c in report.candidates:
        keep = store.known(c.incident_numbers)
        dropped = len(set(c.incident_numbers)) - len(keep)
        if dropped:
            warnings.append(f"{c.id}: dropped {dropped} unknown incident numbers")
        c.incident_numbers = keep
    report.candidates = [c for c in report.candidates if c.incident_numbers]
    return report, warnings


def verify_rca(report: RCAReport, store: ITSMStore) -> dict:
    """Check every cited piece of evidence against the data. Unverifiable evidence is reported, not trusted."""
    items, failed = 0, []
    for h in report.hypotheses:
        for e in h.supporting + h.contradicting:
            items += 1
            ok, why = store.verify_evidence(e.kind, e.ref, e.quote)
            if not ok:
                failed.append({"kind": e.kind, "ref": e.ref, "quote": e.quote[:120], "why": why})
    cc_ok = report.causal_change is None or store.get_change(report.causal_change).get("number") == report.causal_change
    return {
        "evidence_items": items,
        "evidence_verified": items - len(failed),
        "evidence_verified_rate": round((items - len(failed)) / items, 3) if items else None,
        "unverified": failed,
        "causal_change_exists": cc_ok,
    }


async def run_rca_stage(store, report, triage, audit, model, budget_usd, concurrency=3):
    sem = asyncio.Semaphore(concurrency)
    tri = {t.candidate_id: t for t in triage.ranked}
    order = [c for t in triage.ranked for c in report.candidates if c.id == t.candidate_id]

    async def one(c):
        async with sem:
            try:
                rep, meta = await run_rca_investigator(store, c, tri.get(c.id), audit, model, budget_usd)
                return c.id, rep, meta, None
            except Exception as e:  # one failed investigation must not lose the others
                return c.id, None, None, f"{type(e).__name__}: {e}"

    return await asyncio.gather(*(one(c) for c in order))


async def run_critic_stage(store, report, rca_by_id, audit, model, budget_usd=0.5, concurrency=3):
    """Independent review of each RCA. Returns ({candidate_id: review or error}, run metadata)."""
    sem = asyncio.Semaphore(concurrency)
    cands = {c.id: c for c in report.candidates}

    async def one(cid, entry):
        async with sem:
            try:
                rca = RCAReport.model_validate(entry["report"])
                review, meta = await run_critic(store, cands[cid], rca, entry["verification"], audit, model, budget_usd)
                return cid, {"review": review.model_dump()}, meta
            except Exception as e:  # a missing review blocks sign-off; it must not lose the other reviews
                return cid, {"error": f"{type(e).__name__}: {e}"}, None

    results = await asyncio.gather(*(one(c, e) for c, e in rca_by_id.items() if c in cands))
    return {cid: r for cid, r, _ in results}, [m for _, _, m in results if m]


async def run_critic_only(env_dir: str, out_dir: str, model: str | None = None, budget_usd: float = 0.5) -> dict:
    """Review the RCA reports already in out_dir, then rebuild the approval queue."""
    out = Path(out_dir)
    store = ITSMStore(env_dir)
    report = DetectiveReport.model_validate_json((out / "detective_report.json").read_text(encoding="utf-8"))
    rca_by_id = json.loads((out / "rca_report.json").read_text(encoding="utf-8"))
    for entry in rca_by_id.values():
        entry["verification"] = verify_rca(RCAReport.model_validate(entry["report"]), store)
    (out / "rca_report.json").write_text(json.dumps(rca_by_id, indent=2), encoding="utf-8")
    reviews, metas = await run_critic_stage(store, report, rca_by_id, AuditLog(out / "audit.jsonl"), model, budget_usd)
    (out / "critic_report.json").write_text(json.dumps(reviews, indent=2), encoding="utf-8")
    build_queue(out_dir, env_dir)
    return {
        "reviewed": len(metas),
        "errors": {c: r["error"] for c, r in reviews.items() if "error" in r},
        "verdicts": {c: r["review"]["verdict"] for c, r in reviews.items() if "review" in r},
        "total_cost_usd": round(sum(m.cost_usd or 0 for m in metas), 4),
    }


async def run_pipeline(
    env_dir: str, out_dir: str, model: str | None = None, budget_usd: float = 2.0, rca: bool = True,
    critic: bool = True,
) -> dict:
    out = Path(out_dir)
    if (out / RECORDS_FILE).exists():  # candidate ids are per run, so old decisions would attach to new problems
        raise ValueError(f"{out} already holds human decisions; use a new --out directory")
    out.mkdir(parents=True, exist_ok=True)
    for stale in ("rca_report.json", "critic_report.json"):
        (out / stale).unlink(missing_ok=True)
    store = ITSMStore(env_dir)
    audit = AuditLog(out / "audit.jsonl")

    report, m1 = await run_pattern_detective(store, audit, model=model, max_budget_usd=budget_usd)
    report, warnings = sanitize(report, store)
    (out / "detective_report.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")

    triage, m2 = await run_triage_analyst(store, report, audit, model=model, max_budget_usd=budget_usd / 2)
    (out / "triage_report.json").write_text(triage.model_dump_json(indent=2), encoding="utf-8")

    rca_by_id: dict[str, dict] = {}
    rca_metas, rca_errors = [], {}
    if rca:
        results = await run_rca_stage(store, report, triage, audit, model, budget_usd / 2)
        for cid, rep, meta, err in results:
            if err:
                rca_errors[cid] = err
                continue
            rca_metas.append(meta)
            rca_by_id[cid] = {"report": rep.model_dump(), "verification": verify_rca(rep, store)}
        (out / "rca_report.json").write_text(json.dumps(rca_by_id, indent=2), encoding="utf-8")

    critic_metas = []
    if critic and rca_by_id:
        reviews, critic_metas = await run_critic_stage(store, report, rca_by_id, audit, model)
        (out / "critic_report.json").write_text(json.dumps(reviews, indent=2), encoding="utf-8")
    build_queue(out_dir, env_dir)

    summary = {
        "candidates": len(report.candidates),
        "triaged": len(triage.ranked),
        "warnings": warnings,
        "rca_completed": len(rca_by_id),
        "rca_errors": rca_errors,
        "reviewed": len(critic_metas),
        "runs": [m.__dict__ for m in (m1, m2, *rca_metas, *critic_metas)],
        "total_cost_usd": round(sum(m.cost_usd or 0 for m in (m1, m2, *rca_metas, *critic_metas)), 4),
    }
    (out / "run_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


async def run_rca_only(env_dir: str, out_dir: str, model: str | None = None, budget_usd: float = 2.0) -> dict:
    """Run only the RCA stage on the detective and triage reports already in out_dir."""
    from .schemas import TriageReport

    out = Path(out_dir)
    store = ITSMStore(env_dir)
    audit = AuditLog(out / "audit.jsonl")
    report = DetectiveReport.model_validate_json((out / "detective_report.json").read_text(encoding="utf-8"))
    triage = TriageReport.model_validate_json((out / "triage_report.json").read_text(encoding="utf-8"))
    results = await run_rca_stage(store, report, triage, audit, model, budget_usd)
    rca_by_id, metas, errors = {}, [], {}
    for cid, rep, meta, err in results:
        if err:
            errors[cid] = err
            continue
        metas.append(meta)
        rca_by_id[cid] = {"report": rep.model_dump(), "verification": verify_rca(rep, store)}
    (out / "rca_report.json").write_text(json.dumps(rca_by_id, indent=2), encoding="utf-8")
    return {"rca_completed": len(rca_by_id), "rca_errors": errors,
            "total_cost_usd": round(sum(m.cost_usd or 0 for m in metas), 4), "runs": [m.__dict__ for m in metas]}
