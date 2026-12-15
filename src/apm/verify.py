"""Deterministic verification of an RCA report against the data. Used by the pipeline and again at sign-off."""

from __future__ import annotations

import hashlib
import json

from .schemas import RCAReport
from .store import ITSMStore


def verify_rca(report: RCAReport, store: ITSMStore) -> dict:
    """Check every cited piece of evidence against the data. Unverifiable evidence is reported, not trusted.

    This proves a quote exists in the record it names, not that it supports the conclusion."""
    items, failed, owned = 0, [], []
    cited = [e for h in report.hypotheses for e in h.supporting + h.contradicting]
    cited += [e for why in report.five_whys for e in why.evidence]
    for e in cited:
        items += 1
        ok, why = store.verify_evidence(e.kind, e.ref, e.quote)
        owned.append({"kind": e.kind, "ref": e.ref, "verified": ok, **store.evidence_owner(e.kind, e.ref)})
        if not ok:
            failed.append({"kind": e.kind, "ref": e.ref, "quote": e.quote[:120], "why": why})
    cc_ok = report.causal_change is None or store.get_change(report.causal_change).get("number") == report.causal_change
    return {
        "evidence_items": items,
        "evidence_verified": items - len(failed),
        "evidence_verified_rate": round((items - len(failed)) / items, 3) if items else None,
        "unverified": failed,
        "evidence": owned,  # who holds each item; stamped from the data, never by a model
        "causal_change_exists": cc_ok,
    }


def report_hash(report: dict) -> str:
    """Ties a Critic review to the exact report it read."""
    return hashlib.sha256(json.dumps(report, sort_keys=True).encode("utf-8")).hexdigest()
