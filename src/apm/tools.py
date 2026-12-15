"""In-process MCP server exposing the read-only ITSM store to agents."""

from __future__ import annotations

import json
from typing import Any

from claude_agent_sdk import create_sdk_mcp_server, tool

from .store import GROUP_KEYS, ITSMStore

SERVER_NAME = "itsm"


def _ok(obj: Any) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": json.dumps(obj, indent=1)}]}


def _err(msg: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": msg}], "is_error": True}


def build_itsm_server(store: ITSMStore, only: set[str] | None = None):
    """Return (server_config, allowed_tool_names). Every tool is read-only. `only` restricts an agent to a subset
    of tools (least privilege): names outside it are not approved, so they are denied."""

    @tool(
        "search_incidents",
        "Search incidents by keywords and filters. Returns compact rows (number, date, CI, priority, "
        "short description). Dates are YYYY-MM-DD. limit max 200.",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "keywords; matches short description and description"},
                "ci": {"type": "string"},
                "service": {"type": "string"},
                "since": {"type": "string"},
                "until": {"type": "string"},
                "limit": {"type": "integer"},
            },
        },
    )
    async def search_incidents(args):
        try:
            return _ok(store.search_incidents(**args))
        except Exception as e:  # tool errors go back to the model, not up the stack
            return _err(f"search_incidents failed: {e}")

    @tool("get_incident", "Get the full record of one incident, including description and resolution notes.",
          {"type": "object", "properties": {"number": {"type": "string"}}, "required": ["number"]})
    async def get_incident(args):
        return _ok(store.get_incident(args["number"]))

    @tool(
        "incident_counts",
        "Count incidents grouped by one field. Use it to find CIs, services or weeks with unusual repeat activity.",
        {
            "type": "object",
            "properties": {
                "group_by": {"type": "string", "enum": list(GROUP_KEYS)},
                "ci": {"type": "string"},
                "service": {"type": "string"},
                "since": {"type": "string"},
                "until": {"type": "string"},
                "min_count": {"type": "integer"},
            },
            "required": ["group_by"],
        },
    )
    async def incident_counts(args):
        return _ok(store.incident_counts(**args))

    @tool("cmdb_lookup", "Look up a configuration item: type, service, owner, dependencies and dependents.",
          {"type": "object", "properties": {"ci": {"type": "string"}}, "required": ["ci"]})
    async def cmdb_lookup(args):
        return _ok(store.cmdb_lookup(args["ci"]))

    @tool(
        "impact_metrics",
        "Compute recurrence and impact figures for a set of incident numbers (counts, cadence, user hours, "
        "impact_score 0-100). Always use this for numbers; never estimate them yourself.",
        {
            "type": "object",
            "properties": {"incident_numbers": {"type": "array", "items": {"type": "string"}, "maxItems": 500}},
            "required": ["incident_numbers"],
        },
    )
    async def impact_metrics(args):
        return _ok(store.impact_metrics(args["incident_numbers"]))

    @tool(
        "find_siblings",
        "Given the incident numbers of a candidate, return other incidents on the same CI with an identical short "
        "description that are not in your list. Call it before finalising each candidate, then decide which "
        "siblings belong. Keyword searches can miss these.",
        {
            "type": "object",
            "properties": {"incident_numbers": {"type": "array", "items": {"type": "string"}, "maxItems": 500}},
            "required": ["incident_numbers"],
        },
    )
    async def find_siblings(args):
        return _ok(store.find_siblings(args["incident_numbers"]))

    _dep = {"type": "boolean", "description": "also include the CIs this CI depends on"}
    _range = {"since": {"type": "string"}, "until": {"type": "string"}}

    @tool(
        "log_patterns",
        "Distinct log messages for a CI with counts, distinct days and first/last seen. Repeated lines collapse "
        "into one row, so use this first. min_level is DEBUG, INFO, WARN or ERROR. Dates are YYYY-MM-DD.",
        {"type": "object", "properties": {"ci": {"type": "string"}, "min_level": {"type": "string"},
                                          "include_dependencies": _dep, **_range}},
    )
    async def log_patterns(args):
        return _ok(store.log_patterns(**args))

    @tool(
        "search_logs",
        "Raw log lines, filtered by CI, minimum level, substring and date range. limit max 100.",
        {"type": "object", "properties": {"ci": {"type": "string"}, "min_level": {"type": "string"},
                                          "contains": {"type": "string"}, "include_dependencies": _dep,
                                          "limit": {"type": "integer"}, **_range}},
    )
    async def search_logs(args):
        return _ok(store.search_logs(**args))

    @tool(
        "list_changes",
        "Change records, oldest first, with number, start time, CI and summary. Filter by CI (optionally with its "
        "dependencies) and date range. Use get_change for the details.",
        {"type": "object", "properties": {"ci": {"type": "string"}, "include_dependencies": _dep,
                                          "limit": {"type": "integer"}, **_range}},
    )
    async def list_changes(args):
        return _ok(store.list_changes(**args))

    @tool("get_change", "Full change record including change_details (what was actually changed).",
          {"type": "object", "properties": {"number": {"type": "string"}}, "required": ["number"]})
    async def get_change(args):
        return _ok(store.get_change(args["number"]))

    @tool("list_metrics", "Monitoring series for a CI (as charted in Grafana or similar): median, peak and the first "
          "unusual point of each. Use it to confirm from telemetry what happened and when.",
          {"type": "object", "properties": {"ci": {"type": "string"}, "include_dependencies": _dep},
           "required": ["ci"]})
    async def list_metrics(args):
        return _ok(store.list_metrics(**args))

    @tool("query_metrics", 'Data points of one series, ref "ci/metric" from list_metrics. `above` keeps only higher '
          "values. limit max 200.",
          {"type": "object", "properties": {"ref": {"type": "string"}, "above": {"type": "number"},
                                            "limit": {"type": "integer"}, **_range}, "required": ["ref"]})
    async def query_metrics(args):
        return _ok(store.query_metrics(**args))

    tools = [list_metrics, query_metrics, search_incidents, get_incident, incident_counts, cmdb_lookup, impact_metrics, find_siblings,
             log_patterns, search_logs, list_changes, get_change]
    server = create_sdk_mcp_server(name=SERVER_NAME, version="0.1.0", tools=tools)
    allowed = [f"mcp__{SERVER_NAME}__{t.name}" for t in tools if only is None or t.name in only]
    return server, allowed
