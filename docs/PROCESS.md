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
Symptoms, CI, owner group, cause, causal change, confidence, workaround, permanent fix, created date, reviewer and
approver. `python -m apm.cli kedb` lists them.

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
