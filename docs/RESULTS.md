# Benchmark results

## Current results: one run on the fixed data

`hard4`, seed 41, model claude-sonnet-5-5, about $4.65 of estimated usage.
Full output: [results/hard4-seed41.json](results/hard4-seed41.json).

| Measure | Result |
|---|---|
| Recurring problems found | 12 of 12, no false ones, full recall and precision |
| Priority matching the business-impact rule | 12 of 12 |
| Root cause correct, where one exists | 10 of 10, no decoy picked |
| Cases with no findable cause, handled honestly | 2 of 2 |
| Cited quotes found in the data | all |
| Correct RCAs the Critic approved | 11 of 12 (1 sent back for revision) |

**Read this as a ceiling, not an achievement.** One seed, and a perfect score cannot separate a good design from a
very good one. A likely reason it is still easy: the 700 noise tickets come from only 24 fixed templates, so noise
repeats word for word and is simple to recognise. The priority match mostly shows that the agent copied the tool.
The Critic was not tested against wrong reports in this run.

Evidence ownership, supplier write-ups, first-observed times, monitoring data and evidence on each why were added
after this run. The agents' prompts
changed with them and have not been re-run, and no benchmark scenario has a supplier in it yet.

## Earlier audit: a data leak, now fixed

An audit of this repository found that the synthetic data gave away which tickets belonged to planted problems:

- every planted ticket had `resolution_code = "Workaround"` and no noise ticket did;
- affected-user count separated the two just as cleanly;
- only planted tickets were ever P2.

The agents could see these fields, and the saved runs show the Pattern Detective citing priority and affected users.
The month-end scenario also logged errors before the job that causes them had started (the Critic agent caught this).

Both are fixed in the generator, and `tests/test_no_leaks.py` guards against their return. Priority also changed, to
include business impact. Scores from before the fix are listed at the end.

## What a simple rule scores on the fixed data

Grouping tickets by CI or wording, filtered by affected users or resolution code, now finds 0 of the planted
problems on every profile tried (easy, hard, hard2, hard3, hard4). Detection therefore needs reading the tickets.
A rule that reads the wording well has not been built, and is the next baseline to beat.

## Earlier results, on the leaked data (do not quote)

| Profile, seeds | Problems found | Root cause correct | No-cause cases handled |
|---|---|---|---|
| hard, 4-8 | 25 of 25 | 25 of 25 | none |
| hard2, 11-13 | 18 of 18 | 15 of 15 | 3 of 3 |
| hard3, 31 | 10 of 10 | 8 of 8 | 2 of 2 |
| hard4, 41 | 12 of 12 | 10 of 10 | 2 of 2 |

On hard4 the Critic approved 8 of 12 correct root cause reports, asked for revision on 4, and rejected 8 of 8
deliberately wrong ones. The model used was not recorded in these runs; it is now.

Root cause is less exposed to the leak than detection: picking the newest change before the first incident was right
in only 2 of 5 to 8 of 10 cases, which the Investigator beat. It could still see the leaked fields.

## Limits that remain

- The generator, scorer and agents have one author.
- The wrong reports used to test the Critic are easier to spot than real mistakes.
- The real cause usually has a descriptive change record while decoys may be vague.
