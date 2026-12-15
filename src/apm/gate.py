"""Human approval gate. Plain code: no agent has a tool that can reach any function here.

Lifecycle of a problem record:
    open --signoff--> known_error --fix--> fix_implemented --close--> closed
(a candidate can instead be rejected; a fixed or closed problem can be reopened)

Checks can *block* a sign-off; a person may override a block with a written reason. Some things are refused
outright: signing off with no root cause, or signing off your own record. Checks are recomputed from the stage
reports and the data at the moment of sign-off, not read from the queue file.

Limit: names are not authenticated, and anyone who can edit the run's files can edit its records.
"""

from __future__ import annotations

import json
import os
import time
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from .agents.runner import AuditLog
from .schemas import RCAReport
from .store import ITSMStore
from .verify import report_hash, verify_rca

QUEUE_FILE = "approval_queue.json"
RECORDS_FILE = "problem_records.json"
RUN_FILE = "run_env.json"
MONITOR_DAYS = 14  # how long a fix is watched before the problem may be closed


class GateError(RuntimeError):
    pass


def _load(out: Path, name: str, default=None):
    path = out / name
    if not path.exists():
        if default is not None:
            return default
        raise GateError(f"{path} not found; run the pipeline first")
    return json.loads(path.read_text(encoding="utf-8"))


def _save(out: Path, name: str, data) -> None:
    (out / name).write_text(json.dumps(data, indent=2), encoding="utf-8")


def _flag(code: str, severity: str, detail: str) -> dict:
    return {"code": code, "severity": severity, "detail": detail}


def checks(rca: dict | None, review: dict | None, incident_numbers: list[str], store: ITSMStore) -> list[dict]:
    """Facts computed in code, so the approver does not have to trust either agent for them."""
    if not rca:
        return [_flag("no_rca", "refuse", "no root cause analysis is available")]
    flags = []
    report = rca["report"]
    ver = verify_rca(RCAReport.model_validate(report), store)
    if ver["unverified"]:
        flags.append(_flag("unverified_evidence", "block", f"{len(ver['unverified'])} quote(s) not found in the data"))
    number = report["causal_change"]
    if number is None:
        flags.append(_flag("undetermined", "refuse", "no root cause identified; keep the problem open"))
    else:
        if not any(h["supporting"] for h in report["hypotheses"]):
            flags.append(_flag("no_evidence", "block", "a cause is named but no evidence is cited"))
        change = store.get_change(number)
        if "error" in change:
            flags.append(_flag("unknown_change", "block", f"{number} does not exist"))
        else:
            metrics = store.impact_metrics(incident_numbers)
            onset = _onset(incident_numbers, store)
            if onset and change["planned_start"] > onset:
                flags.append(_flag("cause_after_onset", "block", f"{number} is later than the first incident"))
            cis = metrics.get("cis", {})
            related = {c["number"] for ci in cis
                       for c in store.list_changes(ci=ci, include_dependencies=True, limit=100)["changes"]}
            if number not in related:  # a warning only: the CMDB itself may be incomplete
                flags.append(_flag("not_in_cmdb_path", "warn",
                                   f"{change['ci']} is not a recorded dependency of {', '.join(cis)}"))
    if number is not None:
        flags += _timing_and_supplier(report, number, store)
        flags += _why_chain(report["five_whys"])
    if report["confidence"] == "high" and report["evidence_sufficiency"] != "sufficient":
        flags.append(_flag("overconfident", "warn", "high confidence without sufficient evidence"))
    if not review or "review" not in review:
        flags.append(_flag("not_reviewed", "block", (review or {}).get("error", "the Critic has not reviewed this")))
    elif review.get("rca_sha") != report_hash(report):
        flags.append(_flag("stale_review", "block", "the report changed after the Critic reviewed it"))
    elif review["review"]["verdict"] != "approve":
        flags.append(_flag("critic_" + review["review"]["verdict"], "block", review["review"]["summary"]))
    return flags


def _onset(incident_numbers: list[str], store: ITSMStore) -> str | None:
    """Earliest known start of the issue, falling back to report time where the start was not captured."""
    found = [store.get_incident(n) for n in incident_numbers]
    return min((store.started(i) for i in found if "opened_at" in i), default=None)


def _timing_and_supplier(report: dict, number: str, store: ITSMStore) -> list[dict]:
    supporting = [e for h in report["hypotheses"] for e in h["supporting"]]
    if not supporting:
        return []  # already blocked as no_evidence
    flags = []
    start = store.get_change(number).get("planned_start")
    seen = [store.observed_at(e["kind"], e["ref"], e["quote"]) for e in supporting if e["kind"] in ("log", "metric")]
    if not (start and any(t and t >= start for t in seen)):
        flags.append(_flag("failure_time_unconfirmed", "block",
                           "no cited log line or metric point is recorded after the change; ticket times are only a "
                           "starting point"))
    ci = store.get_change(number).get("ci")
    if not any(r["ci"] == ci for r in store.metrics):
        flags.append(_flag("no_telemetry", "warn", f"no monitoring data for {ci} to cross-check against"))
    elif not any(e["kind"] == "metric" for e in supporting):
        flags.append(_flag("not_cross_checked", "block", f"monitoring data exists for {ci} but none is cited"))
    theirs = [e for e in supporting if e["kind"] == "supplier"]
    if theirs and not any(e["kind"] in ("log", "metric") for e in supporting):
        flags.append(_flag("supplier_claim_only", "block",
                           "the cause rests on the supplier's account with nothing in our logs or monitoring to back it"))
    return flags


def _why_chain(whys: list) -> list[dict]:
    """Each why must carry its own proof, or say that it is not established."""
    if any(isinstance(w, str) for w in whys):
        return [_flag("whys_not_evidenced", "warn", "this report predates evidence on each why")]
    bare = [n for n, w in enumerate(whys, 1) if w["established"] and not w["evidence"]]
    if bare:
        return [_flag("unproven_why", "block", f"why {', '.join(map(str, bare))} stated as fact without evidence")]
    open_ones = [n for n, w in enumerate(whys, 1) if not w["established"]]
    if open_ones:
        return [_flag("open_why", "warn", f"why {', '.join(map(str, open_ones))} not yet established")]
    return []


def _cause_owner(number: str | None, store: ITSMStore) -> dict:
    change = store.get_change(number) if number else {}
    if "ci" not in change:
        return {}
    return {**store.evidence_owner("change", number), "implemented_by": change.get("implemented_by")}


def _duplicate_of(incident_numbers: list[str], known: list[dict]) -> str | None:
    mine = set(incident_numbers)
    for r in known:
        if r.get("number") and len(mine & set(r["incident_numbers"])) >= 0.5 * len(mine):
            return r["number"]
    return None


def _env_dir(out: Path) -> Path:
    env = Path(_load(out, RUN_FILE)["env"])
    return env if env.is_absolute() else (out / env)


def build_queue(out_dir: str | Path, env_dir: str | Path, known_records: str | Path | None = None) -> list[dict]:
    """Assemble the approval queue from the stage reports in out_dir.

    known_records: problem_records.json of an earlier run, so a problem already on file is not opened twice.
    """
    out = Path(out_dir)
    store = ITSMStore(env_dir)
    try:
        env_ref = Path(os.path.relpath(Path(env_dir).resolve(), out.resolve())).as_posix()  # portable
    except ValueError:  # different drive on Windows
        env_ref = str(Path(env_dir).resolve())
    if known_records is None and (out / RUN_FILE).exists():
        known_records = _load(out, RUN_FILE).get("known_records")
    known = []
    if known_records:
        path = Path(known_records).resolve()
        if not path.exists():
            raise GateError(f"{path} not found")
        known = json.loads(path.read_text(encoding="utf-8"))
        known_records = str(path)
    _save(out, RUN_FILE, {"env": env_ref, "known_records": known_records})

    candidates = {c["id"]: c for c in _load(out, "detective_report.json")["candidates"]}
    triage = _load(out, "triage_report.json")["ranked"]
    rca = _load(out, "rca_report.json", default={})
    reviews = _load(out, "critic_report.json", default={})
    records = _load(out, RECORDS_FILE, default=[])
    queue = []
    for t in triage:
        cid = t["candidate_id"]
        cand = candidates.get(cid)
        if not cand:
            continue
        record = _record_for(records, cid)
        entry = rca.get(cid)
        evidence = verify_rca(RCAReport.model_validate(entry["report"]), store)["evidence"] if entry else []
        queue.append({
            "candidate_id": cid,
            "status": record["status"] if record else "pending_approval",
            "duplicate_of": _duplicate_of(cand["incident_numbers"], known),
            "candidate": cand,
            "triage": t,
            "rca": entry,
            "evidence": evidence,
            "critic": reviews.get(cid),
            "checks": checks(rca.get(cid), reviews.get(cid), cand["incident_numbers"], store),
        })
    _save(out, QUEUE_FILE, queue)
    return queue


def get_item(out_dir: str | Path, candidate_id: str) -> dict:
    out = Path(out_dir)
    item = next((i for i in _load(out, QUEUE_FILE) if i["candidate_id"] == candidate_id), None)
    if not item:
        raise GateError(f"{candidate_id} is not in the approval queue")
    record = _record_for(_load(out, RECORDS_FILE, default=[]), candidate_id)
    return {**item, "status": record["status"] if record else "pending_approval", "record": record}


def format_queue(out_dir: str | Path) -> str:
    out = Path(out_dir)
    records = _load(out, RECORDS_FILE, default=[])
    rows = [f"{'ID':<5}{'PRI':<5}{'STATUS':<18}{'CRITIC':<9}{'BLOCKS':<24}TITLE"]
    for i in _load(out, QUEUE_FILE):
        rec = _record_for(records, i["candidate_id"])
        critic = (i["critic"] or {}).get("review", {}).get("verdict", "-")
        blocks = [f["code"] for f in i["checks"] if f["severity"] != "warn"]
        if i.get("duplicate_of"):
            blocks.insert(0, "duplicate:" + i["duplicate_of"])
        rows.append(
            f"{i['candidate_id']:<5}{i['triage']['priority']:<5}{rec['status'] if rec else 'pending_approval':<18}"
            f"{critic:<9}{(','.join(blocks) or '-'):<23} {i['candidate']['title'][:70]}"
        )
    return "\n".join(rows)


def _record_for(records: list[dict], candidate_id: str) -> dict | None:
    return next((r for r in records if r["candidate_id"] == candidate_id), None)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _require_person(by: str) -> str:
    if not (by or "").strip():
        raise GateError("a decision needs the name of the person making it (--by)")
    return by.strip()


def _require_text(value: str | None, what: str) -> str:
    if not (value or "").strip():
        raise GateError(f"{what} is required")
    return value.strip()


def _require_date(value: str, what: str) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise GateError(f"{what} must be a date as YYYY-MM-DD") from None


def _commit(out: Path, records: list[dict], record: dict, action: str, by: str, **detail) -> dict:
    record["history"].append({"ts": _now(), "action": action, "by": by, **detail})
    _save(out, RECORDS_FILE, records)
    queue = _load(out, QUEUE_FILE)
    for item in queue:
        if item["candidate_id"] == record["candidate_id"]:
            item["status"] = record["status"]
    _save(out, QUEUE_FILE, queue)
    AuditLog(out / "audit.jsonl").record("human", "human_decision", action=action, by=by,
                                         candidate_id=record["candidate_id"], **detail)
    return record


def _decide_new(out_dir, candidate_id: str, by: str) -> tuple[Path, list[dict], dict, str]:
    out, by = Path(out_dir), _require_person(by)
    item = get_item(out, candidate_id)
    if item["record"]:
        raise GateError(f"{candidate_id} was already decided: {item['status']}")
    return out, _load(out, RECORDS_FILE, default=[]), item, by


def _existing(out_dir, candidate_id: str, by: str, *allowed: str) -> tuple[Path, list[dict], dict, str]:
    out, by = Path(out_dir), _require_person(by)
    records = _load(out, RECORDS_FILE, default=[])
    record = _record_for(records, candidate_id)
    status = record["status"] if record else "pending_approval"
    if status not in allowed:
        raise GateError(f"{candidate_id} is {status}; this needs a problem that is {' or '.join(allowed)}")
    return out, records, record, by


def open_problem(out_dir, candidate_id: str, by: str, note: str | None = None) -> dict:
    out, records, item, by = _decide_new(out_dir, candidate_id, by)
    if item.get("duplicate_of"):
        raise GateError(f"{candidate_id} is already on file as {item['duplicate_of']}; add the incidents to that record")
    number = f"PRB{1 + sum(r['number'] is not None for r in records):07d}"
    record = {
        "number": number,
        "candidate_id": candidate_id,
        "status": "open",
        "title": item["candidate"]["title"],
        "ci": item["candidate"]["ci"],
        "priority": item["triage"]["priority"],
        "incident_numbers": item["candidate"]["incident_numbers"],  # the cross-reference back to tickets
        "opened_by": by,
        "history": [],
    }
    records.append(record)
    return _commit(out, records, record, "open", by, note=note)


def reject(out_dir, candidate_id: str, by: str, reason: str) -> dict:
    reason = _require_text(reason, "a reason")
    out, records, item, by = _decide_new(out_dir, candidate_id, by)
    record = {"number": None, "candidate_id": candidate_id, "status": "rejected",
              "title": item["candidate"]["title"], "incident_numbers": item["candidate"]["incident_numbers"],
              "history": []}
    records.append(record)
    return _commit(out, records, record, "reject", by, note=reason)


def sign_off(out_dir, candidate_id: str, by: str, note: str | None = None, override: str | None = None) -> dict:
    out, records, record, by = _existing(out_dir, candidate_id, by, "open")
    if by.casefold() == record["opened_by"].casefold():
        raise GateError("the person who opened the problem cannot also sign off its root cause")
    store = ITSMStore(_env_dir(out))
    rca = _load(out, "rca_report.json", default={}).get(candidate_id)
    review = _load(out, "critic_report.json", default={}).get(candidate_id)
    flags = checks(rca, review, record["incident_numbers"], store)

    def text(found):
        return "; ".join(f"{f['code']} ({f['detail']})" for f in found)

    refused = [f for f in flags if f["severity"] == "refuse"]
    if refused:
        raise GateError("cannot be signed off: " + text(refused))
    blocks = [f for f in flags if f["severity"] == "block"]
    override = (override or "").strip() or None
    if blocks and not override:
        raise GateError("blocked by: " + text(blocks) + '. Add --override "reason" to sign off anyway.')
    report = rca["report"]
    record["status"] = "known_error"
    record["known_error"] = {
        "symptoms": record["title"],
        "ci": record["ci"],
        "service_owner": store.cmdb_lookup(record["ci"]).get("owner"),  # who runs what users lost
        "cause_owner": _cause_owner(report["causal_change"], store),  # who has to fix it
        "evidence": verify_rca(RCAReport.model_validate(report), store)["evidence"],
        "cause": report["selected_root_cause"],
        "causal_change": report["causal_change"],
        "confidence": report["confidence"],
        "workaround": report["workaround"],
        "permanent_fix": report["permanent_fix"],
        "created": _now(),
        "reviewed_by": "Critic agent: " + ((review or {}).get("review", {}).get("verdict") or "not reviewed"),
        "approved_by": by,
    }
    return _commit(out, records, record, "signoff", by, note=note, override=override,
                   overridden=[f["code"] for f in blocks])


def implement_fix(out_dir, candidate_id: str, by: str, change: str, on: str) -> dict:
    """Record that the permanent fix went in, under which change, so its effect can be watched."""
    change = _require_text(change, "the change reference")
    when = _require_date(on, "--on")
    out, records, record, by = _existing(out_dir, candidate_id, by, "known_error")
    record["status"] = "fix_implemented"
    record["fix"] = {"change": change, "implemented_on": when.isoformat()}
    return _commit(out, records, record, "fix", by, change=change, implemented_on=when.isoformat())


def recurrences(store: ITSMStore, record: dict) -> list[str]:
    """Incidents with the same CI and short description as the problem's own, opened after the fix day."""
    after = record["fix"]["implemented_on"]
    groups = store.find_siblings(record["incident_numbers"])["sibling_groups"]
    candidates = [n for g in groups for n in g["incident_numbers"]] + record["incident_numbers"]
    return sorted(n for n in candidates if store.get_incident(n).get("opened_at", "")[:10] > after)


def close(out_dir, candidate_id: str, by: str, as_of: str) -> dict:
    """Close only after the fix has been watched and nothing matching has come back."""
    today = _require_date(as_of, "--as-of")
    out, records, record, by = _existing(out_dir, candidate_id, by, "fix_implemented")
    due = date.fromisoformat(record["fix"]["implemented_on"]) + timedelta(days=MONITOR_DAYS)
    if today < due:
        raise GateError(f"the fix is still being watched; it can be closed from {due}")
    store = ITSMStore(_env_dir(out))
    back = [n for n in recurrences(store, record) if store.get_incident(n)["opened_at"][:10] <= today.isoformat()]
    if back:
        raise GateError(f"{len(back)} matching incident(s) since the fix, e.g. {', '.join(back[:3])}; use 'reopen'")
    record["status"] = "closed"
    return _commit(out, records, record, "close", by, as_of=today.isoformat())


def reopen(out_dir, candidate_id: str, by: str, reason: str) -> dict:
    reason = _require_text(reason, "a reason")
    out, records, record, by = _existing(out_dir, candidate_id, by, "fix_implemented", "closed")
    record["status"] = "open"
    return _commit(out, records, record, "reopen", by, note=reason)


def known_errors(out_dir) -> list[dict]:
    """The known error database: every signed-off cause, with its workaround and linked incidents."""
    return [
        {"problem": r["number"], "status": r["status"], **r["known_error"], "incident_numbers": r["incident_numbers"]}
        for r in _load(Path(out_dir), RECORDS_FILE, default=[]) if "known_error" in r
    ]


def metrics(out_dir) -> dict:
    """Process measures for a review meeting."""
    out = Path(out_dir)
    queue, records = _load(out, QUEUE_FILE), _load(out, RECORDS_FILE, default=[])
    decided = {r["candidate_id"] for r in records}
    return {
        "candidates": len(queue),
        "awaiting_decision": sum(i["candidate_id"] not in decided for i in queue),
        "by_status": dict(Counter(r["status"] for r in records)),
        "problems_by_priority": dict(Counter(r["priority"] for r in records if r["number"])),
        "incidents_covered": len({n for r in records if r["number"] for n in r["incident_numbers"]}),
        "sign_offs_overridden": sum(1 for r in records for h in r["history"] if h.get("override")),
        "reopened": sum(1 for r in records for h in r["history"] if h["action"] == "reopen"),
    }
