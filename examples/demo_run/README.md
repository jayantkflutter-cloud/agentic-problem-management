# Saved run for trying the approval gate offline

Recorded from a real run of the agents on the `hard4` profile, seed 41. No Claude access is needed.

It was recorded **before** two changes, so do not read it as a current result: the data still leaked which tickets
were planted, and priorities came from ticket volume only (month-end close shows as P4).

Work on a copy, so the saved run stays clean:

```bash
cp -r examples/demo_run demo
python -m apm.cli queue --out demo/results
python -m apm.cli show C8 --out demo/results
python -m apm.cli open C8 --out demo/results --by "First Person"
python -m apm.cli signoff C8 --out demo/results --by "Second Person"
python -m apm.cli kedb --out demo/results
```
