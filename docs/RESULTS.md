# Benchmark results

"Found" means a candidate with at least 70% of the problem's incidents and at least 80% precision.
All environments are regenerated exactly from profile and seed.

## Detection and root cause

| Profile, seeds | Problems found | Root cause correct | No-cause cases handled | Note |
|---|---|---|---|---|
| easy, 42 | 3 of 3 | not run | none | first run |
| hard, 1-3 (first attempt) | 14 of 15 | not run | none | mean recall 94% |
| hard, 1-3 (with `find_siblings`) | 15 of 15 | not run | none | tool was added after seeing the misses, so these seeds are tuned on |
| hard, 4-8 (held out) | 25 of 25 | 25 of 25 | none | |
| hard2, 11-13 | 18 of 18 | 15 of 15 | 3 of 3 | |
| hard3, 31 | 10 of 10 | 8 of 8 | 2 of 2 | decoy changes explain themselves |
| hard4, 41 | 12 of 12 | 10 of 10 | 2 of 2 | vague decoys, missing CMDB link |

No run picked a decoy change as a cause.

## Critic (hard4, seed 41)

| Input | Approved | Revise | Reject |
|---|---|---|---|
| 12 correct RCAs | 8 | 4 | 0 |
| 8 deliberately wrong RCAs | 0 | 0 | 8 |

The four "revise" verdicts point at real gaps. Two were checked against the logs:

- **ERP order saving:** the RCA said lock waits came before pool exhaustion on one day. They did on 8 of 10.
- **Month end:** the first errors are logged before the blamed job's "started" line on all three days. This is a flaw
  in the data generator: the planted cause and its log timing disagree. The Investigator missed it and the Critic did
  not. It is not fixed yet.

The other two say the link between the change and the symptom is assumed rather than shown (file share, VPN DNS).

## How much to trust this

- Synthetic data, with the generator, scorer and agents written by the same person. Scores near 100% mostly mean the
  benchmark is not hard enough to separate good from very good.
- The hardest profiles have one to three seeds.
- The wrong RCAs are easier to spot than a real mistake: each has a single hypothesis, a one-line "five whys" and no
  open questions.
- The real cause usually has a descriptive change record while decoys may be vague.
- The hard4 investigations ran before two later changes: a note to the Investigator about its tools, and a verifier
  fix. The verifier had wrongly marked one true CMDB quote as unverified.
