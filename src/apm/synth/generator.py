"""Deterministic generator for a synthetic ITSM environment with known ground truth."""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dataclasses import replace

from .scenarios import (
    BACKGROUND_CHANGES,
    CMDB_EXTRA,
    DECOY_CHANGES,
    HARD2_DECOY_CHANGES,
    HARD2_SCENARIOS,
    HARD3_DECOY_CHANGES,
    HARD3_SCENARIOS,
    HARD4_DECOY_CHANGES,
    HARD4_SCENARIOS,
    HARD_DECOY_CHANGES,
    HARD_NEGATIVES,
    HARD_NEGATIVES_EXTRA,
    HARD_SCENARIOS,
    HR_DRIFT,
    NOISE_TEMPLATES,
    NOISE_TEMPLATES_EXTRA,
    RCA_PATTERNS,
    SCENARIOS,
    Scenario,
)

PROFILES = ("easy", "hard", "hard2", "hard3", "hard4")

START = datetime(2026, 1, 5, 0, 0, tzinfo=timezone.utc)  # a Monday
BENIGN_LOGS = (
    ("INFO", "health check ok"),
    ("INFO", "scheduled backup completed"),
    ("INFO", "certificate check passed"),
    ("INFO", "connection pool size 20/50"),
    ("DEBUG", "cache hit ratio 0.91"),
)
RED_HERRING_LOGS = (
    ("WARN", "slow query detected (1.2s)"),
    ("WARN", "retrying upstream request (attempt 2)"),
    ("ERROR", "transient DNS lookup failure, retry succeeded"),
    ("WARN", "clock drift 180ms corrected"),
)

CMDB = [
    {"ci": "vpn-gw-01", "type": "network", "service": "Remote Access", "owner": "Network Operations", "depends_on": ["idp-01", "fw-edge-01"]},
    {"ci": "fw-edge-01", "type": "network", "service": "Network Security", "owner": "Security Operations", "depends_on": []},
    {"ci": "idp-01", "type": "identity", "service": "Identity", "owner": "Identity and Access", "depends_on": []},
    {"ci": "hr-portal-app-01", "type": "application", "service": "HR Portal", "owner": "Application Support", "depends_on": ["hr-portal-db-01", "idp-01"]},
    {"ci": "hr-portal-db-01", "type": "database", "service": "HR Portal", "owner": "Database Administration", "depends_on": []},
    {"ci": "fs-share-01", "type": "storage", "service": "File Services", "owner": "Infrastructure Operations", "depends_on": []},
    {"ci": "mail-gw-01", "type": "application", "service": "Email", "owner": "Messaging", "depends_on": ["idp-01"]},
    {"ci": "erp-app-01", "type": "application", "service": "ERP", "owner": "Application Support", "depends_on": ["erp-db-01", "idp-01"]},
    {"ci": "erp-db-01", "type": "database", "service": "ERP", "owner": "Database Administration", "depends_on": []},
    {"ci": "crm-app-01", "type": "application", "service": "CRM", "owner": "Application Support", "depends_on": ["idp-01"]},
    {"ci": "print-srv-01", "type": "server", "service": "Printing", "owner": "Service Desk", "depends_on": []},
    {"ci": "wifi-ctrl-01", "type": "network", "service": "Wireless", "owner": "Network Operations", "depends_on": []},
    {"ci": "laptop-fleet", "type": "endpoint", "service": "End User Computing", "owner": "End User Computing", "depends_on": []},
]
# Business view of each service: "core" functions matter more than ticket volume suggests, and some carry deadlines.
_CORE = {"vpn-gw-01", "idp-01", "mail-gw-01", "erp-app-01", "erp-db-01", "crm-app-01", "api-gw-01"}
_DEADLINE_DRIVEN = {"erp-app-01", "erp-db-01"}  # month-end close


_CATEGORY = {
    "vpn-gw-01": "Network", "fw-edge-01": "Network", "wifi-ctrl-01": "Network", "idp-01": "Access",
    "fs-share-01": "Infrastructure", "api-gw-01": "Infrastructure", "print-srv-01": "Hardware",
    "laptop-fleet": "Hardware",
}


# What monitoring would chart for each fault: (metric, normal level, level while failing). Problems with no findable
# cause have none.
_METRICS = {
    "P-VPN-REKEY": ("ike_rekey_failures", 1, 40), "P-HRPORTAL-LEAK": ("jvm_heap_used_percent", 45, 97),
    "P-FS-LOGROTATE": ("disk_used_percent", 62, 99), "P-ERP-MONTHEND": ("db_lock_wait_seconds", 2, 48),
    "P-VPN-DNS": ("dns_query_timeouts", 1, 312), "P-MAIL-DELAY": ("mail_queue_depth", 20, 1800),
    "P-ERP-DBPOOL": ("db_connections_in_use", 45, 100), "P-IDP-LATENCY": ("directory_lookup_p95_ms", 300, 4200),
    "P-WIFI-ROAM": ("client_deauths", 2, 60), "P-CRM-EXPORT": ("requests_rejected_429", 0, 180),
}


def _metric_rows(seed: int, days: int, cmdb: list[dict], scenarios, events: dict) -> list[dict]:
    """Hourly working-day series: CPU on every CI (ordinary noise) and the fault metrics, raised during failures."""
    rng = random.Random(f"{seed}-metrics")
    series = {(c["ci"], "cpu_percent"): (30, {}) for c in cmdb}
    for sc in scenarios:
        if sc.id in _METRICS and not sc.undetermined:
            name, normal, failing = _METRICS[sc.id]
            high = {e.replace(minute=0): failing for e in events.get(sc.id, [])}
            series[(sc.cause_ci or sc.ci, name)] = (normal, high)
    rows = []
    for (ci, metric), (normal, high) in series.items():
        for d in range(days):
            for hour in range(6, 21):
                ts = START + timedelta(days=d, hours=hour)
                base = high.get(ts, normal)
                value = max(0, round(base * rng.uniform(0.85, 1.15), 1))
                if metric.endswith("_percent"):
                    value = min(value, 100.0)
                rows.append({"ts": _iso(ts), "ci": ci, "metric": metric, "value": value})
    return rows


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Environment:
    seed: int
    days: int
    cmdb: list[dict]
    incidents: list[dict]
    changes: list[dict]
    logs: list[dict]
    ground_truth: dict = field(default_factory=dict)
    metrics: list[dict] = field(default_factory=list)

    def write(self, out_dir: str | Path) -> Path:
        """Write the observable data and, separately, the hidden ground truth."""
        out = Path(out_dir)
        (out / "env").mkdir(parents=True, exist_ok=True)
        (out / "eval").mkdir(parents=True, exist_ok=True)
        for name, rows in (("incidents", self.incidents), ("changes", self.changes), ("logs", self.logs),
                           ("metrics", self.metrics)):
            with open(out / "env" / f"{name}.jsonl", "w", encoding="utf-8") as f:
                for row in rows:
                    f.write(json.dumps(row) + "\n")
        (out / "env" / "cmdb.json").write_text(json.dumps(self.cmdb, indent=2), encoding="utf-8")
        # Agents must never read this directory.
        (out / "eval" / "ground_truth.json").write_text(json.dumps(self.ground_truth, indent=2), encoding="utf-8")
        return out


def _occurrence_days(rng: random.Random, sc: Scenario, days: int) -> list[int]:
    """Days on which the problem manifests, from onset to the end of the window."""
    out = []
    for d in range(sc.onset_day + 1, days):
        date = START + timedelta(days=d)
        if sc.month_end:
            nxt = date + timedelta(days=1)
            while nxt.weekday() >= 5:
                nxt += timedelta(days=1)
            if date.weekday() < 5 and nxt.month != date.month:
                out.append(d)
        elif sc.weekday is not None:
            if date.weekday() == sc.weekday:
                out.append(d)
        elif date.weekday() < 5 and rng.random() < 1.0 / sc.gap_days:
            out.append(d)
    return out


def generate(seed: int = 42, days: int = 90, noise_incidents: int | None = None, profile: str = "easy") -> Environment:
    """profile "easy": 3 large problems, light noise. "hard": adds a rare month-end problem, a second
    problem on the VPN CI, symptom drift, more lookalikes and about 5x the noise."""
    if profile not in PROFILES:
        raise ValueError(f"profile must be one of {PROFILES}")
    hard = profile in ("hard", "hard2", "hard3", "hard4")
    rng = random.Random(seed)
    scenarios: tuple[Scenario, ...] = SCENARIOS
    decoys = DECOY_CHANGES
    negatives = HARD_NEGATIVES
    noise_templates = NOISE_TEMPLATES
    if hard:
        scenarios = tuple(replace(s, **HR_DRIFT) if s.id == "P-HRPORTAL-LEAK" else s for s in SCENARIOS) + HARD_SCENARIOS
        decoys = DECOY_CHANGES + HARD_DECOY_CHANGES
        negatives = HARD_NEGATIVES + HARD_NEGATIVES_EXTRA
        noise_templates = NOISE_TEMPLATES + NOISE_TEMPLATES_EXTRA
    if profile in ("hard2", "hard3", "hard4"):
        scenarios = scenarios + HARD2_SCENARIOS
        decoys = decoys + HARD2_DECOY_CHANGES
    if profile in ("hard3", "hard4"):
        scenarios = scenarios + HARD3_SCENARIOS
        decoys = decoys + HARD3_DECOY_CHANGES
    cmdb = [dict(c) for c in CMDB]
    if profile == "hard4":
        scenarios = scenarios + HARD4_SCENARIOS
        decoys = decoys + HARD4_DECOY_CHANGES
        cmdb = cmdb + [dict(c) for c in CMDB_EXTRA]
    for c in cmdb:
        c["criticality"] = "core" if c["ci"] in _CORE else "standard"
        c["deadline_driven"] = c["ci"] in _DEADLINE_DRIVEN
    group_by_ci = {c["ci"]: c["owner"] for c in cmdb}
    if noise_incidents is None:
        noise_incidents = 700 if hard else 140
    if days <= max(sc.onset_day for sc in scenarios) + 14:
        raise ValueError("days is too short for the scenario onsets")

    # Changes
    changes: list[dict] = []
    key_for: dict[str, dict] = {}

    def add_change(key, day, ci, summary, details, ctype, risk, group):
        start = START + timedelta(days=day, hours=rng.choice([18, 19, 20, 21]))
        row = {
            "key": key,  # internal; removed before writing
            "short_description": summary,
            "ci": ci,
            "type": ctype,
            "risk": risk,
            "implemented_by": group,
            "planned_start": _iso(start),
            "planned_end": _iso(start + timedelta(hours=rng.choice([1, 2, 3]))),
            "state": "Closed Successful",
            "change_details": details,
        }
        changes.append(row)
        key_for[key] = row

    for sc in scenarios:
        if sc.undetermined and not sc.cause_change_summary:
            continue  # no change record exists for this problem's cause
        lci = sc.cause_ci or sc.ci  # an ambiguous change (undetermined problems) also lands here
        add_change(sc.id, sc.onset_day, lci, sc.cause_change_summary, sc.cause_change_details,
                   sc.cause_change_type, sc.cause_change_risk, group_by_ci[lci])
    for d in decoys:
        add_change(d["key"], d["onset_day"], d["ci"], d["summary"], d["details"], d["type"], d["risk"], d["group"])
    for ci, summary, details, ctype, risk, group in BACKGROUND_CHANGES:
        add_change(f"BG-{len(changes)}", rng.randint(1, days - 2), ci, summary, details, ctype, risk, group)
    changes.sort(key=lambda c: c["planned_start"])
    for i, c in enumerate(changes, start=1):
        c["number"] = f"CHG{i:07d}"
    change_number = {c["key"]: c["number"] for c in changes}

    # Incidents and logs
    incidents: list[dict] = []
    logs: list[dict] = []
    incident_scenario: dict[str, str | None] = {}  # filled after numbering, keyed by temp id

    def new_incident(opened, ci, short, desc, users, resolution, scenario):
        """Ticket metadata is drawn the same way for problem and noise tickets, so no single field gives away
        which is which. Only `users` differs, and its ranges overlap."""
        resolved = opened + timedelta(minutes=rng.randint(20, 240))
        owner = group_by_ci[ci]
        if users >= 20:
            priority = rng.choices(["P2", "P3"], [7, 3])[0]
        elif users > 1:
            priority = "P3"
        else:
            priority = rng.choices(["P3", "P4"], [3, 7])[0]
        row = {
            "_tmp": len(incidents),
            "opened_at": _iso(opened),
            "resolved_at": _iso(resolved),
            "caller": f"USR-{rng.randint(1, 400):04d}",  # pseudonymous id, no real people
            "short_description": short,
            "description": desc,
            "ci": ci,
            "service": next(c["service"] for c in cmdb if c["ci"] == ci),
            "category": _CATEGORY.get(ci, "Application"),
            "priority": priority,
            "assignment_group": rng.choice(["Service Desk", owner]),
            "affected_users": users,
            "state": "Resolved",
            "resolution_code": rng.choice(["Workaround", "Solution provided"]),
            "resolution_notes": resolution,
            "problem_id": None,
        }
        incidents.append(row)
        incident_scenario[row["_tmp"]] = scenario

    events: dict[str, list[datetime]] = {}
    for sc in scenarios:
        for d in _occurrence_days(rng, sc, days):
            event = START + timedelta(days=d, hours=rng.randint(*sc.hours), minutes=rng.randint(0, 59))
            events.setdefault(sc.id, []).append(event)
            # lines are listed cause first, so give them times in that order
            lines = [(sc.cause_ci or sc.ci, x) for x in sc.log_lines] + [(sc.ci, x) for x in sc.symptom_log_lines]
            offsets = sorted((rng.randint(0, 6) for _ in lines), reverse=True)
            for (ci, (level, msg)), back in zip(lines, offsets):
                logs.append({"ts": _iso(event - timedelta(minutes=back)), "ci": ci, "level": level, "message": msg})
            drifted = sc.drift_day is not None and d >= sc.drift_day
            symptoms = sc.drift_symptoms + sc.symptoms if drifted else sc.symptoms
            descs = sc.drift_descriptions + sc.descriptions if drifted else sc.descriptions
            for _ in range(rng.randint(*sc.burst)):
                opened = event + timedelta(minutes=rng.randint(2, 40))
                if sc.per_ci_symptoms:  # one problem reported against several CIs
                    inc_ci, ci_syms = rng.choice(sc.per_ci_symptoms)
                    sym = rng.choice(ci_syms)
                else:
                    inc_ci, sym = sc.ci, rng.choice(symptoms)
                users = rng.randint(*sc.affected_users) if rng.random() < 0.6 else 1
                new_incident(opened, inc_ci, sym, rng.choice(descs), users, rng.choice(sc.resolution_notes), sc.id)
                incidents[-1]["_event"] = event

    for sc in scenarios:  # loud lines that are NOT the cause: present before onset too
        if not sc.background_logs:
            continue
        for d in range(days):
            if (START + timedelta(days=d)).weekday() < 5 and rng.random() < 0.45:
                for level, msg in sc.background_logs:
                    logs.append({"ts": _iso(START + timedelta(days=d, hours=rng.randint(8, 18), minutes=rng.randint(0, 59))),
                                 "ci": sc.cause_ci or sc.ci, "level": level, "message": msg})

    for _ in range(noise_incidents):
        _group, _svc, ci, short, desc, resolution = rng.choice(noise_templates)
        opened = START + timedelta(days=rng.randint(0, days - 1), hours=rng.randint(7, 18), minutes=rng.randint(0, 59))
        users = rng.randint(2, 60) if rng.random() < 0.3 else 1  # real one-off outages hit many people too
        new_incident(opened, ci, short, desc, users, resolution, None)

    for hn in negatives:
        for _ in range(rng.randint(*((8, 15) if hard else (3, 5)))):
            opened = START + timedelta(days=rng.randint(0, days - 1), hours=rng.randint(7, 18), minutes=rng.randint(0, 59))
            users = rng.randint(2, 60) if rng.random() < 0.3 else 1
            new_incident(opened, hn["ci"], hn["short"], hn["desc"], users, hn["resolution"], None)

    # Number incidents chronologically and map ground truth
    incidents.sort(key=lambda r: r["opened_at"])
    truth_incidents: dict[str, list[str]] = {sc.id: [] for sc in scenarios}
    # When the user first saw the issue, as distinct from when it was reported (opened_at). Often left blank.
    clock = random.Random(f"{seed}-started")
    for row in incidents:
        opened = datetime.strptime(row["opened_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        event = row.pop("_event", None) or opened - timedelta(minutes=clock.randint(2, 40))
        started = event + (opened - event) * clock.uniform(0, 0.5)
        row["first_observed_at"] = None if clock.random() < 0.15 else _iso(started)
    for i, row in enumerate(incidents, start=1):
        row["number"] = f"INC{i:07d}"
        sid = incident_scenario[row.pop("_tmp")]
        if sid:
            truth_incidents[sid].append(row["number"])

    # Background logs: benign chatter plus red herrings on random CIs
    for _ in range(900):
        ci = rng.choice(cmdb)["ci"]
        level, msg = rng.choice(BENIGN_LOGS)
        logs.append({"ts": _iso(START + timedelta(days=rng.randint(0, days - 1), seconds=rng.randint(0, 86399))), "ci": ci, "level": level, "message": msg})
    for _ in range(120):
        ci = rng.choice(cmdb)["ci"]
        level, msg = rng.choice(RED_HERRING_LOGS)
        logs.append({"ts": _iso(START + timedelta(days=rng.randint(0, days - 1), seconds=rng.randint(0, 86399))), "ci": ci, "level": level, "message": msg})
    logs.sort(key=lambda r: r["ts"])

    # Ground truth (kept apart from the observable data)
    truth_problems = []
    for sc in scenarios:
        nums = truth_incidents[sc.id]
        truth_problems.append({
            "id": sc.id,
            "title": sc.title,
            "ci": sc.ci,
            "root_cause": sc.root_cause,
            "causal_change": None if sc.undetermined else change_number.get(sc.id),
            "expected_undetermined": sc.undetermined,
            "ambiguous_change": change_number.get(sc.id) if sc.undetermined else None,
            "incident_numbers": nums,
            "incident_count": len(nums),
            "workaround": sc.workaround,
            "permanent_fix": sc.permanent_fix,
            "mechanism_patterns": list(RCA_PATTERNS[sc.id]),
        })
    ground_truth = {
        "seed": seed,
        "profile": profile,
        "days": days,
        "problems": truth_problems,
        "decoy_changes": [change_number[d["key"]] for d in decoys],
        "hard_negative_cis": sorted({hn["ci"] for hn in negatives}),
    }

    for c in changes:
        c.pop("key")
    metrics = _metric_rows(seed, days, cmdb, scenarios, events)
    return Environment(seed, days, cmdb, incidents, changes, logs, ground_truth, metrics)
