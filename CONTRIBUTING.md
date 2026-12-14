# Contributing

This is a prototype of AI-assisted Problem Management, and ITSM knowledge is as useful here as code.

## Without writing code
Open an [issue](https://github.com/jayantkflutter-cloud/agentic-problem-management/issues) and tell us:

- where the process differs from how problem management works where you are;
- a recurring problem you have seen, **described in general terms**: symptom, what caused it, what made it hard to find;
- what you would need to see before signing off a root cause written by AI.

## Set up
You need Python 3.10 or later and Git. In a terminal such as Git Bash:

```bash
git clone https://github.com/jayantkflutter-cloud/agentic-problem-management.git
cd agentic-problem-management
python -m venv .venv
source .venv/Scripts/activate      # macOS or Linux: source .venv/bin/activate
pip install -e ".[agents,dev]"
pytest
```

The tests are offline and need no AI access. To see the approval flow, follow
[examples/demo_run](examples/demo_run/README.md). Running the agents needs Claude access and uses your own quota.

## Where to start

| Task | Start in | Needs AI access |
|---|---|---|
| Messier, more varied noise tickets (the most useful task right now) | `src/apm/synth/scenarios.py` | No |
| A baseline that groups tickets by wording with no AI, to compare against the agents | `src/apm/evaluate.py` | No |
| A new recurring-problem scenario from your experience | `src/apm/synth/scenarios.py`, `generator.py` | No |
| Proactive problem management: spot rising trends | `src/apm/store.py` | No |
| Known error search for the service desk | `src/apm/gate.py`, `cli.py` | No |
| Workaround availability and deadline dates in priority | `src/apm/store.py`, [docs/PROCESS.md](docs/PROCESS.md) | No |
| Major incident review drafts | `src/apm/agents/` | Yes |
| A Fix Planner agent that drafts the change request | `src/apm/agents/` | Yes |
| Import from ServiceNow or another ITSM tool (read-only) | new module | No |

Please open an issue before starting, so two people don't build the same thing.

## Ground rules
1. **No real data.** Never put real tickets, logs, names, hostnames or anything from an employer in an issue, a
   pull request or a test. Invent examples.
2. **Agents propose, people decide.** No agent gets a tool that writes, approves or closes.
3. **Numbers come from code**, not from a model.
4. **Agents never see the answer key** (`eval/`), and ticket fields must not give the answer away
   (`tests/test_no_leaks.py`).
5. **Tests stay offline.** Replace agent functions with fakes; `tests/conftest.py` blocks model calls.
6. **Report results as they are**, including runs that fail or score lower.

## Sending a change
Fork the repository, make a branch, add or update tests, check that `pytest` passes, and open a pull request that
says what changed and why. If it changes generated data, say so, because earlier results will no longer compare.

Contributions are accepted under the project's [MIT licence](LICENSE).
