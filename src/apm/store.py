"""Read-only data access for agents.

All reasoning about *what the data says* happens in the agents. All arithmetic
(counts, durations, impact scores) happens here, in plain Python, so numbers in
a problem record are reproducible and never invented by a model.

The store only ever loads the ``env`` directory. It refuses to open the
evaluation directory, so the answer key cannot reach an agent through a tool.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

_STOP = {
    "the", "a", "an", "is", "are", "to", "of", "on", "in", "for", "and", "or", "my", "me", "i",
    "it", "at", "be", "with", "from", "after", "has", "have", "not", "no", "cannot", "can",
}
_FMT = "%Y-%m-%dT%H:%M:%SZ"
LEVELS = {"DEBUG": 0, "INFO": 1, "WARN": 2, "ERROR": 3}
GROUP_KEYS = ("ci", "service", "category", "priority", "assignment_group", "week", "short_description")


def _parse(ts: str) -> datetime:
    return datetime.strptime(ts, _FMT).replace(tzinfo=timezone.utc)


def _tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in _STOP and len(t) > 1}


# Reference scale: a problem that hits every cap is a "worst realistic quarter" problem (about 100 incidents,
# 8000 user-hours, 2500 reported users, a quarter of sustained activity). Weights sum to 100.
SCORE_CAPS = {"count": 100, "user_hours": 8000, "users": 2500, "weeks": 12}
SCORE_WEIGHTS = {"count": 35, "user_hours": 30, "users": 25, "weeks": 10}
PRIORITY_BANDS = ((70, "P1"), (50, "P2"), (30, "P3"), (0, "P4"))


def priority_for(score: float) -> str:
    return next(p for floor, p in PRIORITY_BANDS if score >= floor)


def business_priority(score: float, cis: list[dict]) -> tuple[str, list[str]]:
    """Volume sets the starting band; business impact can only raise it. Computed here, never by a model."""
    level = int(priority_for(score)[1])
    reasons = [f"impact score {score} gives P{level}"]
    core = sorted(c["ci"] for c in cis if c.get("criticality") == "core")
    if core and level > 1:
        level -= 1
        reasons.append(f"raised one level: core business service ({', '.join(core)})")
    deadline = sorted(c["ci"] for c in cis if c.get("deadline_driven"))
    if deadline and level > 2:
        level = 2
        reasons.append(f"raised to P2: a business deadline depends on {', '.join(deadline)}")
    return f"P{level}", reasons


def impact_score(count: int, user_hours: float, total_users: int, weeks_active: int) -> float:
    """Transparent 0-100 impact score on an absolute scale, so priorities mean the same in every run."""
    v = {"count": count, "user_hours": user_hours, "users": total_users, "weeks": weeks_active}
    return round(sum(SCORE_WEIGHTS[k] * min(v[k] / SCORE_CAPS[k], 1) for k in v), 1)


class ITSMStore:
    def __init__(self, env_dir: str | Path):
        env = Path(env_dir).resolve()
        if "eval" in {p.lower() for p in env.parts[-2:]}:
            raise ValueError("refusing to load the evaluation directory into the agent data store")
        self._env_dir = env
        self.incidents: list[dict] = self._jsonl(env / "incidents.jsonl")
        self.changes: list[dict] = self._jsonl(env / "changes.jsonl")  # used by later agents
        self.logs: list[dict] = self._jsonl(env / "logs.jsonl")  # used by later agents
        self.cmdb: list[dict] = json.loads((env / "cmdb.json").read_text(encoding="utf-8"))
        # optional: what third parties have told us (their root cause write-up, and a deep dive if they share one)
        path = env / "supplier_reports.jsonl"
        self.supplier_reports: list[dict] = self._jsonl(path) if path.exists() else []
        # optional export from monitoring (Grafana, Prometheus and the like): ts, ci, metric, value
        path = env / "metrics.jsonl"
        self.metrics: list[dict] = self._jsonl(path) if path.exists() else []
        self._by_number = {i["number"]: i for i in self.incidents}
        self._cmdb = {c["ci"]: c for c in self.cmdb}

    @staticmethod
    def _jsonl(path: Path) -> list[dict]:
        with open(path, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    # ---- reads -------------------------------------------------------------

    @staticmethod
    def _compact(i: dict) -> dict:
        return {
            "number": i["number"],
            "opened_at": i["opened_at"],
            "ci": i["ci"],
            "priority": i["priority"],
            "short_description": i["short_description"],
        }

    def _filter(self, ci=None, service=None, since=None, until=None) -> list[dict]:
        out = []
        for i in self.incidents:
            if ci and i["ci"] != ci:
                continue
            if service and i["service"] != service:
                continue
            if since and i["opened_at"][:10] < since:
                continue
            if until and i["opened_at"][:10] > until:
                continue
            out.append(i)
        return out

    def search_incidents(self, query=None, ci=None, service=None, since=None, until=None, limit=50) -> dict:
        limit = max(1, min(int(limit or 50), 200))
        rows = self._filter(ci, service, since, until)
        if query:
            q = _tokens(query)
            scored = []
            for i in rows:
                score = len(q & _tokens(i["short_description"] + " " + i["description"]))
                if score:
                    scored.append((score, i))
            scored.sort(key=lambda x: (-x[0], x[1]["opened_at"]))
            rows = [i for _, i in scored]
        else:
            rows = sorted(rows, key=lambda i: i["opened_at"])
        return {
            "total_matches": len(rows),
            "returned": min(len(rows), limit),
            "incidents": [self._compact(i) for i in rows[:limit]],
        }

    def get_incident(self, number: str) -> dict:
        i = self._by_number.get(number)
        if not i:
            return {"error": f"unknown incident {number}"}
        record = {k: v for k, v in i.items() if k != "problem_id"}
        linked = [r for r in self.supplier_reports if number in r.get("incident_numbers", [])]
        if linked:
            record["supplier_reports"] = linked
        return record

    def incident_counts(self, group_by: str, ci=None, service=None, since=None, until=None, min_count=1) -> dict:
        if group_by not in GROUP_KEYS:
            return {"error": f"group_by must be one of {list(GROUP_KEYS)}"}
        c: Counter = Counter()
        for i in self._filter(ci, service, since, until):
            if group_by == "week":
                y, w, _ = _parse(i["opened_at"]).isocalendar()
                key = f"{y}-W{w:02d}"
            else:
                key = i[group_by]
            c[key] += 1
        rows = [{"key": k, "count": n} for k, n in c.most_common() if n >= int(min_count)]
        return {"group_by": group_by, "groups": rows[:60]}

    def cmdb_lookup(self, ci: str) -> dict:
        rec = self._cmdb.get(ci)
        if not rec:
            return {"error": f"unknown CI {ci}"}
        return {**rec, "depended_on_by": sorted(c["ci"] for c in self.cmdb if ci in c["depends_on"])}

    @staticmethod
    def observed(incident: dict) -> str:
        """Earliest time on the ticket: `first_observed_at` where captured, else when it was reported."""
        return incident.get("first_observed_at") or incident["opened_at"]

    def impact_metrics(self, incident_numbers: list[str]) -> dict:
        found = [self._by_number[n] for n in dict.fromkeys(incident_numbers) if n in self._by_number]
        unknown = [n for n in incident_numbers if n not in self._by_number]
        if not found:
            return {"error": "no known incidents", "unknown": unknown}
        opened = sorted(_parse(i["opened_at"]) for i in found)
        durations = [(_parse(i["resolved_at"]) - _parse(i["opened_at"])).total_seconds() / 3600 for i in found]
        user_hours = sum(i["affected_users"] * d for i, d in zip(found, durations))
        total_users = sum(i["affected_users"] for i in found)
        days = sorted({o.date() for o in opened})
        gaps = [(b - a).days for a, b in zip(days, days[1:])]
        weeks = {o.isocalendar()[:2] for o in opened}
        score = impact_score(len(found), user_hours, total_users, len(weeks))
        wd = Counter(o.strftime("%a") for o in opened)
        hr = Counter(o.hour for o in opened)
        priority, why = business_priority(score, [self._cmdb.get(c, {"ci": c}) for c in sorted({i["ci"] for i in found})])
        return {
            "priority": priority,
            "priority_reasons": why,
            "incident_count": len(found),
            "distinct_days": len(days),
            "weeks_active": len(weeks),
            "first_observed": min(self.observed(i) for i in found),
            "observed_time_recorded": sum(bool(i.get("first_observed_at")) for i in found),
            "first_seen": opened[0].strftime(_FMT),  # first report
            "last_seen": opened[-1].strftime(_FMT),
            "mean_gap_between_active_days": round(sum(gaps) / len(gaps), 1) if gaps else None,
            "weekday_distribution": dict(wd.most_common()),
            "top_hours_utc": [{"hour": h, "count": n} for h, n in hr.most_common(3)],
            "total_affected_users_reported": total_users,
            "estimated_user_hours_lost": round(user_hours, 1),
            "total_resolution_hours": round(sum(durations), 1),
            "priority_mix": dict(Counter(i["priority"] for i in found)),
            "cis": dict(Counter(i["ci"] for i in found)),
            "impact_score": score,
            "unknown_incident_numbers": unknown,
            "notes": "user hours is an upper-bound estimate: reports of one event by several users are summed.",
        }

    # ---- logs, changes, evidence (used by the RCA Investigator) ---------------------------------

    def _scope(self, ci: str | None, include_dependencies: bool) -> set[str] | None:
        """The CI, plus everything it depends on (transitively), when asked."""
        if not ci:
            return None
        seen, todo = set(), [ci]
        while todo:
            c = todo.pop()
            if c in seen:
                continue
            seen.add(c)
            if include_dependencies:
                todo.extend(self._cmdb.get(c, {}).get("depends_on", []))
        return seen

    def _log_rows(self, ci, min_level, contains, since, until, include_dependencies):
        scope = self._scope(ci, include_dependencies)
        floor = LEVELS.get((min_level or "DEBUG").upper(), 0)
        needle = contains.lower() if contains else None
        for r in self.logs:
            if scope is not None and r["ci"] not in scope:
                continue
            if LEVELS.get(r["level"], 0) < floor:
                continue
            if needle and needle not in r["message"].lower():
                continue
            if since and r["ts"][:10] < since:
                continue
            if until and r["ts"][:10] > until:
                continue
            yield r

    def search_logs(self, ci=None, min_level=None, contains=None, since=None, until=None, include_dependencies=False, limit=40) -> dict:
        rows = list(self._log_rows(ci, min_level, contains, since, until, include_dependencies))
        limit = max(1, min(int(limit or 40), 100))
        return {"total_matches": len(rows), "returned": min(len(rows), limit), "logs": rows[:limit]}

    def log_patterns(self, ci=None, min_level="WARN", since=None, until=None, include_dependencies=False) -> dict:
        """Distinct log messages with counts and timing. Repeated lines collapse into one row."""
        groups: dict[tuple, list[str]] = {}
        for r in self._log_rows(ci, min_level, None, since, until, include_dependencies):
            groups.setdefault((r["ci"], r["level"], r["message"]), []).append(r["ts"])
        rows = [
            {"ci": ci_, "level": lv, "message": msg, "count": len(ts), "distinct_days": len({t[:10] for t in ts}),
             "first_seen": min(ts), "last_seen": max(ts)}
            for (ci_, lv, msg), ts in groups.items()
        ]
        rows.sort(key=lambda r: -r["count"])
        return {"patterns": rows[:40], "total_patterns": len(rows)}

    def list_changes(self, ci=None, since=None, until=None, include_dependencies=False, limit=50) -> dict:
        scope = self._scope(ci, include_dependencies)
        rows = []
        for c in self.changes:
            if scope is not None and c["ci"] not in scope:
                continue
            if since and c["planned_start"][:10] < since:
                continue
            if until and c["planned_start"][:10] > until:
                continue
            rows.append({k: c[k] for k in ("number", "planned_start", "ci", "short_description", "type", "risk", "state")})
        rows.sort(key=lambda r: r["planned_start"])
        limit = max(1, min(int(limit or 50), 100))
        return {"total_matches": len(rows), "changes": rows[:limit]}

    def get_change(self, number: str) -> dict:
        for c in self.changes:
            if c["number"] == number:
                return c
        return {"error": f"unknown change {number}"}

    def verify_evidence(self, kind: str, ref: str, quote: str) -> tuple[bool, str]:
        """Does the cited record exist and really contain the quoted text? Deterministic anti-hallucination check."""
        q = " ".join(quote.lower().split())
        if len(q) < (4 if kind == "cmdb" else 12):  # a fragment such as "chec" proves nothing
            return False, "quote too short to verify"
        if kind == "change":
            c = next((c for c in self.changes if c["number"] == ref), None)
            hay = (c["short_description"] + " " + c["change_details"]) if c else None
        elif kind == "log":
            hay = " || ".join(r["message"] for r in self.logs if r["ci"] == ref) if any(r["ci"] == ref for r in self.logs) else None
        elif kind == "incident":
            i = self._by_number.get(ref)
            hay = " ".join(str(i[k]) for k in ("short_description", "description", "resolution_notes")) if i else None
        elif kind == "cmdb":
            # search what the agent was shown, including the derived depended_on_by list
            hay = json.dumps(self.cmdb_lookup(ref)) if ref in self._cmdb else None
        elif kind == "supplier":
            r = next((r for r in self.supplier_reports if r["id"] == ref), None)
            hay = f"{r.get('statement', '')} {r.get('deep_dive', '')}" if r else None
        elif kind == "metric":
            lines = [self._metric_line(r) for r in self.metrics if f"{r['ci']}/{r['metric']}" == ref]
            hay = " || ".join(lines) if lines else None
        else:
            return False, f"unknown evidence kind {kind}"
        if hay is None:
            return False, f"{kind} {ref} does not exist"
        return (q in " ".join(hay.lower().split()), "ok" if q in " ".join(hay.lower().split()) else "quote not found in record")

    def evidence_owner(self, kind: str, ref: str) -> dict:
        """Who holds a piece of evidence: the owning team from the CMDB, and the supplier if it is a third party's."""
        ci, supplier = ref.split("/")[0], None  # metric refs are "ci/metric"
        if kind == "change":
            ci = self.get_change(ref).get("ci")
        elif kind == "incident":
            ci = self._by_number.get(ref, {}).get("ci")
        elif kind == "supplier":
            report = next((r for r in self.supplier_reports if r["id"] == ref), {})
            ci, supplier = report.get("ci"), report.get("supplier")
        rec = self._cmdb.get(ci, {})
        return {"ci": ci, "owner": rec.get("owner"), "supplier": supplier or rec.get("supplier")}

    # ---- telemetry --------------------------------------------------------------------------------

    @staticmethod
    def _metric_line(r: dict) -> str:
        return f"{r['ci']} {r['metric']}={r['value']} at {r['ts']}"

    def list_metrics(self, ci: str, include_dependencies=False) -> dict:
        """One summary per series. `first_unusual` is the first point above 1.3 times the median."""
        scope = self._scope(ci, include_dependencies) or set()
        groups: dict[tuple[str, str], list[dict]] = {}
        for r in self.metrics:
            if r["ci"] in scope:
                groups.setdefault((r["ci"], r["metric"]), []).append(r)
        out = []
        for (c, name), rows in sorted(groups.items()):
            values = sorted(r["value"] for r in rows)
            median = values[len(values) // 2]
            threshold = max(median * 1.3, median + 1)
            unusual = [r for r in rows if r["value"] > threshold]
            first = min(unusual, key=lambda r: r["ts"], default=None)
            out.append({"ref": f"{c}/{name}", "median": median, "max": values[-1], "threshold": round(threshold, 1),
                        "unusual_points": len(unusual), "unusual_days": len({r["ts"][:10] for r in unusual}),
                        "first_unusual": self._metric_line(first) if first else None})
        return {"series": out}

    def query_metrics(self, ref: str, since=None, until=None, above=None, limit=60) -> dict:
        """Points of one series ("ci/metric"), optionally only those above a value."""
        rows = [r for r in self.metrics if f"{r['ci']}/{r['metric']}" == ref
                and (not since or r["ts"][:10] >= since) and (not until or r["ts"][:10] <= until)
                and (above is None or r["value"] > above)]
        limit = max(1, min(int(limit or 60), 200))
        return {"total_matches": len(rows), "points": [self._metric_line(r) for r in rows[:limit]]}

    def observed_at(self, kind: str, ref: str, quote: str) -> str | None:
        """When a cited log line or metric point was recorded."""
        if kind == "log":
            return self.first_logged(ref, quote)
        q = " ".join(quote.lower().split())
        return min((r["ts"] for r in self.metrics
                    if f"{r['ci']}/{r['metric']}" == ref and q in self._metric_line(r).lower()), default=None)

    def first_logged(self, ci: str, quote: str) -> str | None:
        """When a cited log line was first written."""
        q = " ".join(quote.lower().split())
        return min((r["ts"] for r in self.logs if r["ci"] == ci and q in " ".join(r["message"].lower().split())),
                   default=None)

    def find_siblings(self, incident_numbers: list[str]) -> dict:
        """Incidents NOT in the given set that share a CI and an identical short description with one that is.

        Keyword searches can skip incidents that use the same words as ones already found; this closes that gap
        deterministically. The agent still decides whether each sibling belongs.
        """
        given = set(incident_numbers)
        keys = {(i["ci"], i["short_description"].strip().lower()) for n in given if (i := self._by_number.get(n))}
        groups: dict[tuple[str, str], list[dict]] = {}
        for i in self.incidents:
            k = (i["ci"], i["short_description"].strip().lower())
            if k in keys and i["number"] not in given:
                groups.setdefault(k, []).append(i)
        out = []
        for (ci, _), rows in sorted(groups.items(), key=lambda kv: -len(kv[1])):
            rows.sort(key=lambda r: r["opened_at"])
            out.append({
                "ci": ci,
                "short_description": rows[0]["short_description"],
                "count": len(rows),
                "first_seen": rows[0]["opened_at"],
                "last_seen": rows[-1]["opened_at"],
                "incident_numbers": [r["number"] for r in rows],
            })
        return {"sibling_groups": out, "total_siblings": sum(g["count"] for g in out)}

    def known(self, numbers: list[str]) -> list[str]:
        return [n for n in dict.fromkeys(numbers) if n in self._by_number]
