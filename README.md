# Agentic Problem Management

AI agents that run ITIL problem management on a stream of incidents: find the recurring problems, rank them,
investigate the root cause, challenge that conclusion, and hand a person something they can approve or refuse.

Built with the [Claude Agent SDK](https://code.claude.com/docs/en/agent-sdk/python). All data is synthetic.

## The problem it addresses
Service desks close the same incident again and again because nobody has time to notice the pattern, trawl change
records and logs, and write up a root cause. This project automates that legwork and leaves the decisions to people.

## How it works
```
incidents ─► Pattern Detective ─► Triage Analyst ─► RCA Investigator ─► Critic ─► HUMAN ─► problem record
             groups recurring      ranks by impact    changes, logs,      tries to     open / reject /
             incidents             (scored in code)   CMDB; cites         disprove     sign off
                                                      evidence            the RCA
```

| Design choice | Why |
|---|---|
| Numbers are computed in code, never by a model | impact score, counts and durations are reproducible |
| Every quote an agent cites is checked against the data | an invented quote blocks sign-off |
| Each agent gets only the read-only tools it needs | no agent can change anything, or approve its own work |
| The Critic is a separate session that re-queries the data | a second opinion, not a re-read of the first |
| Approval is plain code outside the agents | a block needs a named person and a written reason to override |
| Every tool call and human decision is logged | `audit.jsonl` |

## Results
Scored against a hidden answer key that agents cannot read. Details and caveats: [docs/RESULTS.md](docs/RESULTS.md).

| Measure (hardest profile, one seed) | Result |
|---|---|
| Recurring problems found | 12 of 12, no false ones |
| Root cause correct, where one exists | 10 of 10 |
| Cases with no findable cause, handled honestly | 2 of 2 |
| Deliberately wrong RCAs the Critic rejected | 8 of 8 |
| Correct RCAs the Critic sent back for revision | 4 of 12 |

This is a small synthetic benchmark written by the same person as the agents. It shows the design works end to end,
not how it would perform on real ticket data.

## Quick start
Needs Python 3.10+. The agents need `ANTHROPIC_API_KEY`, or your own Claude Code sign-in; runs use your quota.
The data generator and tests need neither.

```bash
pip install -e ".[agents,dev]"
pytest                                           # offline, no model calls

apm-generate --profile hard --seed 1 --out data  # synthetic environment + hidden answer key
python -m apm.cli run --env data/env --out out   # all four agents, builds the approval queue
python -m apm.cli eval --out out                 # score against the answer key
```

### The human approval gate
```bash
python -m apm.cli queue --out out
python -m apm.cli show C1 --out out
python -m apm.cli open C1 --out out --by "Your Name"      # creates PRB0000001
python -m apm.cli signoff C1 --out out --by "Your Name"   # copies root cause, workaround and fix into it
python -m apm.cli reject C2 --out out --by "Your Name" --reason "duplicate of PRB0000001"
```
`signoff` is refused when the Critic did not approve, a quote cannot be verified, the named change does not exist or
came after the first incident, or there was no review. `--override "reason"` records why you went ahead anyway.

A sample queue item (root cause, Critic review and checks) is in [examples/queue_item.json](examples/queue_item.json).

### Testing the Critic
```bash
python -m apm.cli critic    --env data/env --out out
python -m apm.cli challenge --env data/env --out out --truth data/eval/ground_truth.json
```
`challenge` swaps in wrong causes and counts how many the Critic lets through.

## The synthetic environment
The generator plants problems with a **known root cause**, so output can be scored, not just eyeballed. From a seed it
writes `env/` (incidents, changes, logs, CMDB: what agents may read) and `eval/ground_truth.json` (the answer key).

| Profile | What makes it hard |
|---|---|
| `easy` | 3 large problems, 140 noise incidents, decoy changes, lookalike tickets, paraphrased symptoms |
| `hard` | 5 problems, down to 8 incidents; 700 noise incidents; two problems on one CI; wording drifts |
| `hard2` | adds a recurring problem with no findable cause |
| `hard3` | misleading logs, a cause on a dependency, one problem spread over 4 CIs, ambiguous evidence |
| `hard4` | vague change records ("per runbook") and a real dependency missing from the CMDB |

## Impact score
`35*min(count/100,1) + 30*min(user_hours/8000,1) + 25*min(users/2500,1) + 10*min(weeks/12,1)`

An absolute scale, so P1 (>=70), P2 (50-69), P3 (30-49) and P4 (<30) mean the same in every run.

## Limits
- Read-only prototype: it does not connect to ServiceNow or any live system.
- `--by` records a name; it does not authenticate the person.
- Overriding a block does not let you edit the root cause first.
- Synthetic logs are cleaner than real ones.

## Roadmap
1. Done: synthetic environment, Detective, Triage, Investigator, Critic, approval gate, evaluation
2. Next: Fix Planner, KEDB Librarian, Verifier (did the fix stop the incidents?)
3. Then: single-agent baseline against the multi-agent design, ServiceNow connector

## Safety principles
Agents suggest and draft; people approve. No production write access. Ticket, change and log text is treated as
untrusted input. User ids in the data are pseudonymous.
