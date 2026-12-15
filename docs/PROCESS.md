# Process design

## Priority
Ticket volume sets the starting band; business impact can only raise it. Computed in code.

1. Impact score 0-100 from incident count, user hours, users and weeks active: P1 from 70, P2 from 50, P3 from 30.
2. A core business service raises it one level.
3. A service that a business deadline depends on (month-end close) is at least P2.

So a month-end close failure with eight tickets ranks above a noisier printing fault.

## Lifecycle
```
candidate --open--> open --signoff--> known_error --fix--> fix_implemented --close--> closed
          --reject--> rejected                                  ^--------- reopen --------'
```

| Rule | Reason |
|---|---|
| Sign-off needs a second person | the opener should not approve their own record |
| No root cause, no sign-off | without a cause it is not a known error |
| A fix is watched for 14 days before closing | a change marked successful may not stop the incidents |
| Matching incidents after the fix block closing | the evidence decides, not the change record |
| Records keep their incident numbers | the cross-reference back to affected users |
| `--known` flags candidates already on file | one record per problem |

## Known error record
Symptoms, CI, service owner, cause owner, owned evidence, cause, causal change, confidence, workaround, permanent fix, created date, reviewer and
approver. `python -m apm.cli kedb` lists them.

## Evidence ownership and suppliers
Every piece of evidence is stamped, in code, with the team that owns it and the supplier if it belongs to a third
party. The known error record names the **service owner** (what users lost) separately from the **cause owner** (who
has to fix it), so a handoff goes to the right party.

To mark a component as a supplier's, add `"supplier": "Name"` to its CMDB entry. A supplier's write-up goes in an
optional `supplier_reports.jsonl` beside the incidents, one per line:

```json
{"id": "SUP0001", "supplier": "Acme", "ci": "api-gw-01", "incident_numbers": ["INC0000001"],
 "statement": "Their root cause, to the best of their knowledge", "deep_dive": "Optional detail they share"}
```

The agents see it with the linked incidents, as the supplier's account to be tested. A cause resting on it with no
log of ours to back it is blocked.

## Ticket data is a starting point
| Time | Field | Meaning |
|---|---|---|
| First observed | `first_observed_at` | when the user first saw the issue, where it was captured |
| Reported | `opened_at` | when someone told the service desk |

The incident form should ask both. The fault may have begun before anyone saw it, so timing is checked against the
first observed time, falling back to the report time, and confirmed from telemetry or logs.

## Root cause forensics
- The Investigator treats ticket text, triage notes and supplier accounts as claims to test.
- It cross-checks monitoring data. An export from Grafana, Prometheus or similar goes in `metrics.jsonl`
  (`ts`, `ci`, `metric`, `value`). There is no live connection to those tools yet.
- It keeps asking why until the evidence runs out. **Every why carries its own evidence**, or is marked not
  established.

Sign-off is blocked when monitoring data exists for the causing component and none is cited, when no log or metric
backs the timing, or when a why is stated as fact without evidence.

## Measures
`python -m apm.cli metrics`: candidates awaiting a decision, records by status and priority, incidents covered,
sign-offs that overrode a block, and reopenings.

## Source
The business-impact priority factors (core function, deadline, number affected), the single-problem knowledge record
with reviewer and approver, ticket cross-referencing and keeping a fix under watch are adapted from Gary Walker,
*IT Problem Management* (Prentice Hall, 2001). That book is about service desks and uses "problem" for what ITIL now
calls an incident, so its ideas are applied here to problem records rather than followed literally.

Not yet covered from it: workaround availability and deadline dates as priority inputs, service levels with
time-based escalation, and trend metrics such as tickets per user supported.
