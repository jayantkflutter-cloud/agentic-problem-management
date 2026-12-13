from __future__ import annotations

import argparse

from .generator import generate


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Generate a synthetic ITSM environment with hidden problems.")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--days", type=int, default=90)
    p.add_argument("--noise", type=int, default=None, help="unrelated one-off incidents (default 140 easy, 700 hard and hard2)")
    p.add_argument("--profile", choices=["easy", "hard", "hard2", "hard3", "hard4"], default="easy")
    p.add_argument("--out", default="data", help="output directory")
    a = p.parse_args(argv)

    env = generate(seed=a.seed, days=a.days, noise_incidents=a.noise, profile=a.profile)
    out = env.write(a.out)
    print(f"Wrote {len(env.incidents)} incidents, {len(env.changes)} changes, {len(env.logs)} log lines to {out}/env")
    for pr in env.ground_truth["problems"]:
        print(f"  hidden problem {pr['id']}: {pr['incident_count']} incidents, cause {pr['causal_change'] or 'none in the data'}")
    print(f"Ground truth is in {out}/eval (do not expose it to agents).")


if __name__ == "__main__":
    main()
