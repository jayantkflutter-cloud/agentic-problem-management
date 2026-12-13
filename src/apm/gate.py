"""Human approval gate. Plain code: no agent has a tool that can reach any function here.

Two decisions, both made by a person:
  1. open a problem record for a candidate (or reject it)
  2. sign off its root cause; only then are the workaround and permanent fix copied into the record

Deterministic checks and the Critic's verdict can *block* a sign-off. A person may override a block, but must give
a reason, which is stored in the record and the audit log.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from .agents.runner import AuditLog
from .store import ITSMStore

QUEUE_FILE = "approval_queue.json"
RECORDS_FILE = "problem_records.json"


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
        return [_flag("no_rca", "block", "no root cause analysis is available")]
    flags = []
    report, ver = rca["report"], rca["verification"]
    if ver["unverified"]:
        flags.append(_flag("unverified_evidence", "block", f"{len(ver['unverified'])} quote(s) not found in the data"))
    number = report["causal_change"]
    if number is None:
        flags.append(_flag("undetermined", "warn", "no causal change identified"))
    else:
        change = store.get_change(number)
        if "error" in change:
            flags.append(_flag("unknown_change", "block", f"{number} does not exist"))
        else:
            metrics = store.impact_metrics(incident_numbers)
            if change["planned_start"] > metrics.get("first_seen", change["planned_start"]):
                flags.append(_flag("cause_after_onset", "block", f"{number} is later than the first incident"))
            cis = metrics.get("cis", {})
            related = {c["number"] for ci in cis for c in store.list_changes(ci=ci, include_dependencies=True, limit=100)["changes"]}
            if number not in related:  # a warning only: the CMDB itself may be incomplete
                flags.append(_flag("not_in_cmdb_path", "warn", f"{change['ci']} is not a recorded dependency of {', '.join(cis)}"))
    if report["confidence"] == "high" and report["evidence_sufficiency"] != "sufficient":
        flags.append(_flag("overconfident", "warn", "high confidence without sufficient evidence"))
    if not review or "review" not in review:
        flags.append(_flag("not_reviewed", "block", (review or {}).get("error", "the Critic has not reviewed this")))
    elif review["review"]["verdict"] != "approve":
        flags.append(_flag("critic_" + review["review"]["verdict"], "block", review["review"]["summary"]))
    return flags


def build_queue(out_dir: str | Path, env_dir: str | Path) -> list[dict]:
    """Assemble the approval queue from the stage reports in out_dir."""
    out = Path(out_dir)
    store = ITSMStore(env_dir)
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
        queue.append({
            "candidate_id": cid,
            "status": record["status"] if record else "pending_approval",
            "candidate": cand,
            "triage": t,
            "rca": rca.get(cid),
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
        blocks = ",".join(f["code"] for f in i["checks"] if f["severity"] == "block") or "-"
        rows.append(
            f"{i['candidate_id']:<5}{i['triage']['priority']:<5}{rec['status'] if rec else 'pending_approval':<18}"
            f"{critic:<9}{blocks:<24}{i['candidate']['title'][:70]}"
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


def open_problem(out_dir, candidate_id: str, by: str, note: str | None = None) -> dict:
    out, records, item, by = _decide_new(out_dir, candidate_id, by)
    number = f"PRB{1 + sum(r['number'] is not None for r in records):07d}"
    record = {
        "number": number,
        "candidate_id": candidate_id,
        "status": "open",
        "title": item["candidate"]["title"],
        "ci": item["candidate"]["ci"],
        "priority": item["triage"]["priority"],
        "incident_numbers": item["candidate"]["incident_numbers"],
        "history": [],
    }
    records.append(record)
    return _commit(out, records, record, "open", by, note=note)


def reject(out_dir, candidate_id: str, by: str, reason: str) -> dict:
    if not (reason or "").strip():
        raise GateError("rejecting a candidate needs a reason")
    out, records, item, by = _decide_new(out_dir, candidate_id, by)
    record = {"number": None, "candidate_id": candidate_id, "status": "rejected",
              "title": item["candidate"]["title"], "incident_numbers": item["candidate"]["incident_numbers"], "history": []}
    records.append(record)
    return _commit(out, records, record, "reject", by, note=reason)


def sign_off(out_dir, candidate_id: str, by: str, note: str | None = None, override: str | None = None) -> dict:
    out, by = Path(out_dir), _require_person(by)
    item = get_item(out, candidate_id)
    if item["status"] != "open":
        raise GateError(f"{candidate_id} is {item['status']}; only an open problem can be signed off (use 'open' first)")
    if not item["rca"]:
        raise GateError(f"{candidate_id} has no root cause analysis to sign off")
    blocks = [f for f in item["checks"] if f["severity"] == "block"]
    override = (override or "").strip() or None
    if blocks and not override:
        raise GateError("blocked by: " + "; ".join(f"{f['code']} ({f['detail']})" for f in blocks)
                        + ". Add --override \"reason\" to sign off anyway.")
    records = _load(out, RECORDS_FILE)
    record = _record_for(records, candidate_id)
    report = item["rca"]["report"]
    record["status"] = "rca_approved"
    record.update({k: report[k] for k in ("selected_root_cause", "causal_change", "confidence", "workaround", "permanent_fix")})
    return _commit(out, records, record, "signoff", by, note=note, override=override,
                   overridden=[f["code"] for f in blocks])
