# Saved run for trying the approval gate offline

Recorded from a real run of the agents (claude-sonnet-5-5) on the `hard4` profile, seed 41, with the fixed data.
No Claude access is needed. Scores for this run are in [docs/RESULTS.md](../../docs/RESULTS.md).

Work on a copy, so the saved run stays clean:

```bash
cp -r examples/demo_run demo
python -m apm.cli queue --out demo/results
python -m apm.cli show C8 --out demo/results
python -m apm.cli open C8 --out demo/results --by "First Person"
python -m apm.cli signoff C8 --out demo/results --by "Second Person"
python -m apm.cli kedb --out demo/results
```
