from __future__ import annotations

import argparse
import asyncio
import json

from . import gate
from .bench import run_bench
from .challenge import run_challenge
from .evaluate import evaluate_run
from .pipeline import run_critic_only, run_pipeline, run_rca_only


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="apm")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="run all agents and build the approval queue (uses Claude)")
    r.add_argument("--env", default="data/env", help="observable data directory (never the eval directory)")
    r.add_argument("--out", default="out")
    r.add_argument("--model", default=None, help="model alias or id; default is the SDK default")
    r.add_argument("--budget", type=float, default=2.0, help="USD cap for the detective; triage gets half")

    r.add_argument("--no-rca", action="store_true", help="stop after triage")
    r.add_argument("--no-critic", action="store_true", help="skip the Critic review")
    r.add_argument("--known", default=None, help="problem_records.json of an earlier run, to spot duplicates")

    c = sub.add_parser("rca", help="run only the RCA Investigator on an existing run's detective and triage reports")
    c.add_argument("--env", required=True)
    c.add_argument("--out", required=True)
    c.add_argument("--model", default=None)
    c.add_argument("--budget", type=float, default=1.0, help="USD cap per investigation")

    e = sub.add_parser("eval", help="score a finished run against the hidden ground truth")
    e.add_argument("--out", default="out")
    e.add_argument("--truth", default="data/eval/ground_truth.json")

    b = sub.add_parser("bench", help="multi-seed benchmark: generate, run, score (spends API credits)")
    b.add_argument("--profile", choices=["easy", "hard", "hard2", "hard3", "hard4"], default="hard")
    b.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    b.add_argument("--out", default="bench")
    b.add_argument("--model", default=None)
    b.add_argument("--budget", type=float, default=2.0, help="USD cap per run for the detective")

    b.add_argument("--no-critic", action="store_true")

    k = sub.add_parser("critic", help="review the RCA reports of an existing run (uses Claude)")
    k.add_argument("--env", required=True)
    k.add_argument("--out", required=True)
    k.add_argument("--model", default=None)
    k.add_argument("--budget", type=float, default=0.5, help="USD cap per review")

    h = sub.add_parser("challenge", help="feed the Critic deliberately wrong RCAs and count how many it catches (uses Claude)")
    h.add_argument("--env", required=True)
    h.add_argument("--out", required=True)
    h.add_argument("--truth", required=True)
    h.add_argument("--model", default=None)
    h.add_argument("--budget", type=float, default=0.5, help="USD cap per review")
    h.add_argument("--max-wrong", type=int, default=6, help="how many wrong-change reports to build")

    q = sub.add_parser("queue", help="list the approval queue")
    q.add_argument("--out", default="out")
    s = sub.add_parser("show", help="show one item of the approval queue")
    s.add_argument("candidate")
    s.add_argument("--out", default="out")
    for name, text in (("open", "approve opening a problem record"), ("reject", "reject a candidate"),
                       ("signoff", "sign off the root cause of an open problem")):
        d = sub.add_parser(name, help=f"HUMAN DECISION: {text}")
        d.add_argument("candidate")
        d.add_argument("--out", default="out")
        d.add_argument("--by", required=True, help="who is deciding")
        d.add_argument("--reason" if name == "reject" else "--note", required=name == "reject", default=None, dest="note")
        if name == "signoff":
            d.add_argument("--override", default=None, help="reason for signing off despite blocking checks")

    for name, text in (("fix", "record that the permanent fix went in"), ("close", "close after the fix is proven"),
                       ("reopen", "reopen a problem that came back")):
        d = sub.add_parser(name, help=f"HUMAN DECISION: {text}")
        d.add_argument("candidate")
        d.add_argument("--out", default="out")
        d.add_argument("--by", required=True, help="who is deciding")
        if name == "fix":
            d.add_argument("--change", required=True, help="change reference that delivered the fix")
            d.add_argument("--on", required=True, help="date implemented, YYYY-MM-DD")
        elif name == "close":
            d.add_argument("--as-of", required=True, help="date to check for recurrence up to, YYYY-MM-DD")
        else:
            d.add_argument("--reason", required=True)
    for name, text in (("kedb", "list known errors"), ("metrics", "process measures for a review meeting")):
        sub.add_parser(name, help=text).add_argument("--out", default="out")

    a = p.parse_args(argv)
    try:
        _dispatch(a)
    except gate.GateError as e:
        raise SystemExit(f"refused: {e}")
    except FileNotFoundError as e:
        raise SystemExit(f"error: file not found: {e.filename}. Check --env and --out, or run the pipeline first.")
    except ValueError as e:
        raise SystemExit(f"error: {e}")


def _dispatch(a: argparse.Namespace) -> None:
    if a.cmd == "bench":
        res = asyncio.run(run_bench(a.seeds, a.profile, a.out, a.model, a.budget, critic=not a.no_critic))
        out = res["aggregate"]
    elif a.cmd == "rca":
        out = asyncio.run(run_rca_only(a.env, a.out, a.model, a.budget))
    elif a.cmd == "critic":
        out = asyncio.run(run_critic_only(a.env, a.out, a.model, a.budget))
    elif a.cmd == "challenge":
        out = asyncio.run(run_challenge(a.env, a.out, a.truth, a.model, a.budget, a.max_wrong))["aggregate"]
    elif a.cmd == "run":
        out = asyncio.run(run_pipeline(a.env, a.out, a.model, a.budget, rca=not a.no_rca, critic=not a.no_critic,
                                       known_records=a.known))
    elif a.cmd == "queue":
        print(gate.format_queue(a.out))
        return
    elif a.cmd == "show":
        out = gate.get_item(a.out, a.candidate)
    elif a.cmd == "open":
        out = gate.open_problem(a.out, a.candidate, a.by, a.note)
    elif a.cmd == "reject":
        out = gate.reject(a.out, a.candidate, a.by, a.note)
    elif a.cmd == "signoff":
        out = gate.sign_off(a.out, a.candidate, a.by, a.note, a.override)
    elif a.cmd == "fix":
        out = gate.implement_fix(a.out, a.candidate, a.by, a.change, a.on)
    elif a.cmd == "close":
        out = gate.close(a.out, a.candidate, a.by, a.as_of)
    elif a.cmd == "reopen":
        out = gate.reopen(a.out, a.candidate, a.by, a.reason)
    elif a.cmd == "kedb":
        out = gate.known_errors(a.out)
    elif a.cmd == "metrics":
        out = gate.metrics(a.out)
    else:
        out = evaluate_run(a.out, a.truth)
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
