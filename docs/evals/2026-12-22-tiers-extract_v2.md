# Eval: extract_v2 on 2026-12-22

- Prompt: `extract_v2` (digest `2ab4781d820c`)
- Fast tier: `claude-haiku-5-5`, effort `medium`
- Strong tier: `claude-opus-5-6`, effort `medium`
- Escalation threshold: more than 20% of events tagged
- Escalation strategy of `tiered`: `model`; effort escalation re-reads with `claude-haiku-5-5` at effort `high`; region escalation uses prompt `region_v1` (digest `9fe97322ffbd`)
- Boards: 2 real, 50 synthetic; repeats: 1
- Responses: live calls, recorded
- Paid in this run: $1.7337 (replayed calls are free)

## Summary

Events are compared after the item rules (what would land in the calendar). Cost per board is at standard prices from the recorded `usage`, so modes compare fairly even when calls were replayed or batched. Score = (TP - FP - FN) / N, where N is the number of events on the boards.

| Mode | Boards read | F1 | Score | Precision | Recall | Date accuracy | All dates anchored | Title similarity | Time accuracy | Tag precision / recall | Escalated | Cost per board | Latency per board |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Fast only | 52/52 | 0.966 | 0.881 | 0.984 | 0.948 | 99.7% | 52/52 | 99.0 | 87.8% | 0.62 / 0.67 | - | $0.0025 | 0.0 s |
| Strong only | 52/52 | 0.985 | 0.948 | 0.992 | 0.978 | 100.0% | 52/52 | 99.7 | 100.0% | 0.66 / 0.95 | - | $0.0604 | 0.0 s |
| Two-tier, model escalation | 52/52 | 0.972 | 0.903 | 0.987 | 0.958 | 100.0% | 52/52 | 99.3 | 91.1% | 0.56 / 0.65 | 9.6% | $0.0094 | 0.0 s |
| Two-tier, effort escalation | 52/52 | 0.964 | 0.876 | 0.984 | 0.945 | 100.0% | 52/52 | 99.0 | 88.8% | 0.68 / 0.70 | 9.6% | $0.0029 | 2.5 s |
| Two-tier, region escalation | 52/52 | 0.966 | 0.881 | 0.984 | 0.948 | 99.7% | 52/52 | 99.2 | 91.1% | 0.58 / 0.61 | 9.6% | $0.0054 | 0.5 s |

## Escalations

- Two-tier, model escalation, `board_014`: 22% of events tagged [?] or [!] (threshold 20%)
- Two-tier, model escalation, `board_020`: 33% of events tagged [?] or [!] (threshold 20%)
- Two-tier, model escalation, `board_026`: 33% of events tagged [?] or [!] (threshold 20%)
- Two-tier, model escalation, `board_045`: 25% of events tagged [?] or [!] (threshold 20%)
- Two-tier, model escalation, `test_case_1`: 41% of events tagged [?] or [!] (threshold 20%)
- Two-tier, effort escalation, `board_014`: 22% of events tagged [?] or [!] (threshold 20%)
- Two-tier, effort escalation, `board_020`: 33% of events tagged [?] or [!] (threshold 20%)
- Two-tier, effort escalation, `board_026`: 33% of events tagged [?] or [!] (threshold 20%)
- Two-tier, effort escalation, `board_045`: 25% of events tagged [?] or [!] (threshold 20%)
- Two-tier, effort escalation, `test_case_1`: 41% of events tagged [?] or [!] (threshold 20%)
- Two-tier, region escalation, `board_014`: 22% of events tagged [?] or [!] (threshold 20%)
- Two-tier, region escalation, `board_020`: 33% of events tagged [?] or [!] (threshold 20%)
- Two-tier, region escalation, `board_026`: 33% of events tagged [?] or [!] (threshold 20%)
- Two-tier, region escalation, `board_045`: 25% of events tagged [?] or [!] (threshold 20%)
- Two-tier, region escalation, `test_case_1`: 41% of events tagged [?] or [!] (threshold 20%)

## Escalation strategies

Boards that escalated in each tiered mode, scored before (fast reading) and after (the escalated reading). Better / same / worse counts boards by false positives plus false negatives. The extra cost is every call after the fast read, at standard prices.

| Mode | Boards escalated (tier used) | F1 before -> after | Better / same / worse | Events (truth) | Extra cost per escalation | Extra cost, total |
|---|---|---|---|---|---|---|
| Two-tier, model escalation | 5 (strong 5) | 0.939 -> 0.990 | 4 / 1 / 0 | 50 | $0.0722 | $0.3608 |
| Two-tier, effort escalation | 5 (boosted 5) | 0.939 -> 0.928 | 1 / 3 / 1 | 50 | $0.0040 | $0.0200 |
| Two-tier, region escalation | 5 (region 5) | 0.939 -> 0.939 | 0 / 5 / 0 | 50 | $0.0299 | $0.1495 |

## Per board

| Board | Mode | Events (truth) | TP | FP | FN | Wrong date | All dates anchored | Tier used | Cost |
|---|---|---|---|---|---|---|---|---|---|
| sample_board_2026-11 | Fast only | 25 | 25 | 1 | 0 | 0 | yes | fast | $0.0084 |
| board_000 | Fast only | 6 | 6 | 1 | 0 | 0 | yes | fast | $0.0020 |
| board_001 | Fast only | 5 | 4 | 1 | 1 | 0 | yes | fast | $0.0019 |
| board_002 | Fast only | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0012 |
| board_003 | Fast only | 6 | 6 | 0 | 0 | 0 | yes | fast | $0.0017 |
| board_004 | Fast only | 7 | 7 | 0 | 0 | 0 | yes | fast | $0.0018 |
| board_005 | Fast only | 6 | 6 | 0 | 0 | 0 | yes | fast | $0.0024 |
| board_006 | Fast only | 8 | 8 | 0 | 0 | 0 | yes | fast | $0.0015 |
| board_007 | Fast only | 4 | 3 | 0 | 1 | 0 | yes | fast | $0.0016 |
| board_008 | Fast only | 11 | 10 | 0 | 1 | 0 | yes | fast | $0.0024 |
| board_009 | Fast only | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0016 |
| board_010 | Fast only | 4 | 4 | 0 | 0 | 0 | yes | fast | $0.0023 |
| board_011 | Fast only | 11 | 11 | 0 | 0 | 0 | yes | fast | $0.0032 |
| board_012 | Fast only | 13 | 12 | 0 | 1 | 0 | yes | fast | $0.0034 |
| board_013 | Fast only | 5 | 4 | 0 | 1 | 0 | yes | fast | $0.0018 |
| board_014 | Fast only | 9 | 9 | 0 | 0 | 0 | yes | fast | $0.0028 |
| board_015 | Fast only | 7 | 6 | 1 | 1 | 0 | yes | fast | $0.0017 |
| board_016 | Fast only | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0016 |
| board_017 | Fast only | 8 | 7 | 0 | 1 | 0 | yes | fast | $0.0027 |
| board_018 | Fast only | 7 | 7 | 0 | 0 | 0 | yes | fast | $0.0020 |
| board_019 | Fast only | 9 | 9 | 0 | 0 | 0 | yes | fast | $0.0028 |
| board_020 | Fast only | 4 | 3 | 0 | 1 | 0 | yes | fast | $0.0014 |
| board_021 | Fast only | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0014 |
| board_022 | Fast only | 8 | 8 | 0 | 0 | 0 | yes | fast | $0.0018 |
| board_023 | Fast only | 5 | 4 | 0 | 1 | 0 | yes | fast | $0.0016 |
| board_024 | Fast only | 7 | 7 | 0 | 0 | 0 | yes | fast | $0.0013 |
| board_025 | Fast only | 9 | 9 | 0 | 0 | 0 | yes | fast | $0.0021 |
| board_026 | Fast only | 4 | 3 | 0 | 1 | 0 | yes | fast | $0.0013 |
| board_027 | Fast only | 5 | 4 | 0 | 1 | 0 | yes | fast | $0.0022 |
| board_028 | Fast only | 9 | 7 | 0 | 2 | 0 | yes | fast | $0.0030 |
| board_029 | Fast only | 16 | 15 | 0 | 1 | 0 | yes | fast | $0.0040 |
| board_030 | Fast only | 11 | 10 | 0 | 1 | 0 | yes | fast | $0.0034 |
| board_031 | Fast only | 5 | 5 | 0 | 0 | 0 | yes | fast | $0.0018 |
| board_032 | Fast only | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0014 |
| board_033 | Fast only | 4 | 4 | 0 | 0 | 0 | yes | fast | $0.0021 |
| board_034 | Fast only | 16 | 15 | 0 | 1 | 0 | yes | fast | $0.0053 |
| board_035 | Fast only | 15 | 15 | 0 | 0 | 0 | yes | fast | $0.0041 |
| board_036 | Fast only | 8 | 8 | 0 | 0 | 0 | yes | fast | $0.0022 |
| board_037 | Fast only | 15 | 14 | 0 | 1 | 0 | yes | fast | $0.0032 |
| board_038 | Fast only | 7 | 5 | 0 | 2 | 0 | yes | fast | $0.0025 |
| board_039 | Fast only | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0016 |
| board_040 | Fast only | 16 | 16 | 0 | 0 | 0 | yes | fast | $0.0043 |
| board_041 | Fast only | 2 | 2 | 0 | 0 | 0 | yes | fast | $0.0015 |
| board_042 | Fast only | 6 | 6 | 0 | 0 | 0 | yes | fast | $0.0031 |
| board_043 | Fast only | 9 | 9 | 0 | 0 | 0 | yes | fast | $0.0023 |
| board_044 | Fast only | 5 | 5 | 0 | 0 | 0 | yes | fast | $0.0029 |
| board_045 | Fast only | 4 | 3 | 1 | 1 | 1 | yes | fast | $0.0020 |
| board_046 | Fast only | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0012 |
| board_047 | Fast only | 4 | 4 | 0 | 0 | 0 | yes | fast | $0.0020 |
| board_048 | Fast only | 4 | 4 | 0 | 0 | 0 | yes | fast | $0.0023 |
| board_049 | Fast only | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0023 |
| test_case_1 | Fast only | 29 | 28 | 1 | 1 | 0 | yes | fast | $0.0076 |
| sample_board_2026-11 | Strong only | 25 | 25 | 1 | 0 | 0 | yes | strong | $0.1793 |
| board_000 | Strong only | 6 | 6 | 0 | 0 | 0 | yes | strong | $0.0344 |
| board_001 | Strong only | 5 | 5 | 0 | 0 | 0 | yes | strong | $0.0521 |
| board_002 | Strong only | 3 | 3 | 0 | 0 | 0 | yes | strong | $0.0273 |
| board_003 | Strong only | 6 | 6 | 0 | 0 | 0 | yes | strong | $0.0461 |
| board_004 | Strong only | 7 | 7 | 0 | 0 | 0 | yes | strong | $0.0489 |
| board_005 | Strong only | 6 | 6 | 0 | 0 | 0 | yes | strong | $0.0663 |
| board_006 | Strong only | 8 | 8 | 0 | 0 | 0 | yes | strong | $0.0388 |
| board_007 | Strong only | 4 | 3 | 0 | 1 | 0 | yes | strong | $0.0363 |
| board_008 | Strong only | 11 | 10 | 0 | 1 | 0 | yes | strong | $0.0630 |
| board_009 | Strong only | 3 | 3 | 0 | 0 | 0 | yes | strong | $0.0439 |
| board_010 | Strong only | 4 | 4 | 0 | 0 | 0 | yes | strong | $0.0886 |
| board_011 | Strong only | 11 | 11 | 0 | 0 | 0 | yes | strong | $0.0765 |
| board_012 | Strong only | 13 | 12 | 0 | 1 | 0 | yes | strong | $0.0848 |
| board_013 | Strong only | 5 | 5 | 0 | 0 | 0 | yes | strong | $0.0473 |
| board_014 | Strong only | 9 | 9 | 0 | 0 | 0 | yes | strong | $0.0728 |
| board_015 | Strong only | 7 | 6 | 1 | 1 | 0 | yes | strong | $0.0426 |
| board_016 | Strong only | 3 | 3 | 0 | 0 | 0 | yes | strong | $0.0360 |
| board_017 | Strong only | 8 | 8 | 0 | 0 | 0 | yes | strong | $0.0688 |
| board_018 | Strong only | 7 | 7 | 0 | 0 | 0 | yes | strong | $0.0523 |
| board_019 | Strong only | 9 | 9 | 0 | 0 | 0 | yes | strong | $0.0687 |
| board_020 | Strong only | 4 | 4 | 0 | 0 | 0 | yes | strong | $0.0318 |
| board_021 | Strong only | 3 | 3 | 0 | 0 | 0 | yes | strong | $0.0401 |
| board_022 | Strong only | 8 | 8 | 0 | 0 | 0 | yes | strong | $0.0446 |
| board_023 | Strong only | 5 | 5 | 0 | 0 | 0 | yes | strong | $0.0417 |
| board_024 | Strong only | 7 | 7 | 0 | 0 | 0 | yes | strong | $0.0366 |
| board_025 | Strong only | 9 | 9 | 0 | 0 | 0 | yes | strong | $0.0572 |
| board_026 | Strong only | 4 | 4 | 0 | 0 | 0 | yes | strong | $0.0304 |
| board_027 | Strong only | 5 | 4 | 0 | 1 | 0 | yes | strong | $0.0520 |
| board_028 | Strong only | 9 | 9 | 0 | 0 | 0 | yes | strong | $0.0698 |
| board_029 | Strong only | 16 | 15 | 0 | 1 | 0 | yes | strong | $0.0848 |
| board_030 | Strong only | 11 | 10 | 0 | 1 | 0 | yes | strong | $0.0758 |
| board_031 | Strong only | 5 | 5 | 0 | 0 | 0 | yes | strong | $0.0478 |
| board_032 | Strong only | 3 | 3 | 0 | 0 | 0 | yes | strong | $0.0365 |
| board_033 | Strong only | 4 | 4 | 0 | 0 | 0 | yes | strong | $0.0555 |
| board_034 | Strong only | 16 | 15 | 0 | 1 | 0 | yes | strong | $0.0991 |
| board_035 | Strong only | 15 | 15 | 0 | 0 | 0 | yes | strong | $0.1025 |
| board_036 | Strong only | 8 | 8 | 0 | 0 | 0 | yes | strong | $0.0541 |
| board_037 | Strong only | 15 | 14 | 0 | 1 | 0 | yes | strong | $0.0921 |
| board_038 | Strong only | 7 | 7 | 0 | 0 | 0 | yes | strong | $0.0606 |
| board_039 | Strong only | 3 | 3 | 0 | 0 | 0 | yes | strong | $0.0375 |
| board_040 | Strong only | 16 | 16 | 0 | 0 | 0 | yes | strong | $0.1046 |
| board_041 | Strong only | 2 | 2 | 0 | 0 | 0 | yes | strong | $0.0349 |
| board_042 | Strong only | 6 | 6 | 0 | 0 | 0 | yes | strong | $0.0589 |
| board_043 | Strong only | 9 | 9 | 0 | 0 | 0 | yes | strong | $0.0616 |
| board_044 | Strong only | 5 | 5 | 0 | 0 | 0 | yes | strong | $0.0650 |
| board_045 | Strong only | 4 | 4 | 0 | 0 | 0 | yes | strong | $0.0403 |
| board_046 | Strong only | 3 | 3 | 0 | 0 | 0 | yes | strong | $0.0239 |
| board_047 | Strong only | 4 | 4 | 0 | 0 | 0 | yes | strong | $0.0503 |
| board_048 | Strong only | 4 | 4 | 0 | 0 | 0 | yes | strong | $0.0532 |
| board_049 | Strong only | 3 | 3 | 0 | 0 | 0 | yes | strong | $0.0368 |
| test_case_1 | Strong only | 29 | 29 | 1 | 0 | 0 | yes | strong | $0.1854 |
| sample_board_2026-11 | Two-tier, model escalation | 25 | 25 | 1 | 0 | 0 | yes | fast | $0.0084 |
| board_000 | Two-tier, model escalation | 6 | 6 | 1 | 0 | 0 | yes | fast | $0.0020 |
| board_001 | Two-tier, model escalation | 5 | 4 | 1 | 1 | 0 | yes | fast | $0.0019 |
| board_002 | Two-tier, model escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0012 |
| board_003 | Two-tier, model escalation | 6 | 6 | 0 | 0 | 0 | yes | fast | $0.0017 |
| board_004 | Two-tier, model escalation | 7 | 7 | 0 | 0 | 0 | yes | fast | $0.0018 |
| board_005 | Two-tier, model escalation | 6 | 6 | 0 | 0 | 0 | yes | fast | $0.0024 |
| board_006 | Two-tier, model escalation | 8 | 8 | 0 | 0 | 0 | yes | fast | $0.0015 |
| board_007 | Two-tier, model escalation | 4 | 3 | 0 | 1 | 0 | yes | fast | $0.0016 |
| board_008 | Two-tier, model escalation | 11 | 10 | 0 | 1 | 0 | yes | fast | $0.0024 |
| board_009 | Two-tier, model escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0016 |
| board_010 | Two-tier, model escalation | 4 | 4 | 0 | 0 | 0 | yes | fast | $0.0023 |
| board_011 | Two-tier, model escalation | 11 | 11 | 0 | 0 | 0 | yes | fast | $0.0032 |
| board_012 | Two-tier, model escalation | 13 | 12 | 0 | 1 | 0 | yes | fast | $0.0034 |
| board_013 | Two-tier, model escalation | 5 | 4 | 0 | 1 | 0 | yes | fast | $0.0018 |
| board_014 | Two-tier, model escalation | 9 | 9 | 0 | 0 | 0 | yes | strong | $0.0756 |
| board_015 | Two-tier, model escalation | 7 | 6 | 1 | 1 | 0 | yes | fast | $0.0017 |
| board_016 | Two-tier, model escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0016 |
| board_017 | Two-tier, model escalation | 8 | 7 | 0 | 1 | 0 | yes | fast | $0.0027 |
| board_018 | Two-tier, model escalation | 7 | 7 | 0 | 0 | 0 | yes | fast | $0.0020 |
| board_019 | Two-tier, model escalation | 9 | 9 | 0 | 0 | 0 | yes | fast | $0.0028 |
| board_020 | Two-tier, model escalation | 4 | 4 | 0 | 0 | 0 | yes | strong | $0.0332 |
| board_021 | Two-tier, model escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0014 |
| board_022 | Two-tier, model escalation | 8 | 8 | 0 | 0 | 0 | yes | fast | $0.0018 |
| board_023 | Two-tier, model escalation | 5 | 4 | 0 | 1 | 0 | yes | fast | $0.0016 |
| board_024 | Two-tier, model escalation | 7 | 7 | 0 | 0 | 0 | yes | fast | $0.0013 |
| board_025 | Two-tier, model escalation | 9 | 9 | 0 | 0 | 0 | yes | fast | $0.0021 |
| board_026 | Two-tier, model escalation | 4 | 4 | 0 | 0 | 0 | yes | strong | $0.0317 |
| board_027 | Two-tier, model escalation | 5 | 4 | 0 | 1 | 0 | yes | fast | $0.0022 |
| board_028 | Two-tier, model escalation | 9 | 7 | 0 | 2 | 0 | yes | fast | $0.0030 |
| board_029 | Two-tier, model escalation | 16 | 15 | 0 | 1 | 0 | yes | fast | $0.0040 |
| board_030 | Two-tier, model escalation | 11 | 10 | 0 | 1 | 0 | yes | fast | $0.0034 |
| board_031 | Two-tier, model escalation | 5 | 5 | 0 | 0 | 0 | yes | fast | $0.0018 |
| board_032 | Two-tier, model escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0014 |
| board_033 | Two-tier, model escalation | 4 | 4 | 0 | 0 | 0 | yes | fast | $0.0021 |
| board_034 | Two-tier, model escalation | 16 | 15 | 0 | 1 | 0 | yes | fast | $0.0053 |
| board_035 | Two-tier, model escalation | 15 | 15 | 0 | 0 | 0 | yes | fast | $0.0041 |
| board_036 | Two-tier, model escalation | 8 | 8 | 0 | 0 | 0 | yes | fast | $0.0022 |
| board_037 | Two-tier, model escalation | 15 | 14 | 0 | 1 | 0 | yes | fast | $0.0032 |
| board_038 | Two-tier, model escalation | 7 | 5 | 0 | 2 | 0 | yes | fast | $0.0025 |
| board_039 | Two-tier, model escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0016 |
| board_040 | Two-tier, model escalation | 16 | 16 | 0 | 0 | 0 | yes | fast | $0.0043 |
| board_041 | Two-tier, model escalation | 2 | 2 | 0 | 0 | 0 | yes | fast | $0.0015 |
| board_042 | Two-tier, model escalation | 6 | 6 | 0 | 0 | 0 | yes | fast | $0.0031 |
| board_043 | Two-tier, model escalation | 9 | 9 | 0 | 0 | 0 | yes | fast | $0.0023 |
| board_044 | Two-tier, model escalation | 5 | 5 | 0 | 0 | 0 | yes | fast | $0.0029 |
| board_045 | Two-tier, model escalation | 4 | 4 | 0 | 0 | 0 | yes | strong | $0.0423 |
| board_046 | Two-tier, model escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0012 |
| board_047 | Two-tier, model escalation | 4 | 4 | 0 | 0 | 0 | yes | fast | $0.0020 |
| board_048 | Two-tier, model escalation | 4 | 4 | 0 | 0 | 0 | yes | fast | $0.0023 |
| board_049 | Two-tier, model escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0023 |
| test_case_1 | Two-tier, model escalation | 29 | 29 | 1 | 0 | 0 | yes | strong | $0.1931 |
| sample_board_2026-11 | Two-tier, effort escalation | 25 | 25 | 1 | 0 | 0 | yes | fast | $0.0084 |
| board_000 | Two-tier, effort escalation | 6 | 6 | 1 | 0 | 0 | yes | fast | $0.0020 |
| board_001 | Two-tier, effort escalation | 5 | 4 | 1 | 1 | 0 | yes | fast | $0.0019 |
| board_002 | Two-tier, effort escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0012 |
| board_003 | Two-tier, effort escalation | 6 | 6 | 0 | 0 | 0 | yes | fast | $0.0017 |
| board_004 | Two-tier, effort escalation | 7 | 7 | 0 | 0 | 0 | yes | fast | $0.0018 |
| board_005 | Two-tier, effort escalation | 6 | 6 | 0 | 0 | 0 | yes | fast | $0.0024 |
| board_006 | Two-tier, effort escalation | 8 | 8 | 0 | 0 | 0 | yes | fast | $0.0015 |
| board_007 | Two-tier, effort escalation | 4 | 3 | 0 | 1 | 0 | yes | fast | $0.0016 |
| board_008 | Two-tier, effort escalation | 11 | 10 | 0 | 1 | 0 | yes | fast | $0.0024 |
| board_009 | Two-tier, effort escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0016 |
| board_010 | Two-tier, effort escalation | 4 | 4 | 0 | 0 | 0 | yes | fast | $0.0023 |
| board_011 | Two-tier, effort escalation | 11 | 11 | 0 | 0 | 0 | yes | fast | $0.0032 |
| board_012 | Two-tier, effort escalation | 13 | 12 | 0 | 1 | 0 | yes | fast | $0.0034 |
| board_013 | Two-tier, effort escalation | 5 | 4 | 0 | 1 | 0 | yes | fast | $0.0018 |
| board_014 | Two-tier, effort escalation | 9 | 9 | 0 | 0 | 0 | yes | boosted | $0.0071 |
| board_015 | Two-tier, effort escalation | 7 | 6 | 1 | 1 | 0 | yes | fast | $0.0017 |
| board_016 | Two-tier, effort escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0016 |
| board_017 | Two-tier, effort escalation | 8 | 7 | 0 | 1 | 0 | yes | fast | $0.0027 |
| board_018 | Two-tier, effort escalation | 7 | 7 | 0 | 0 | 0 | yes | fast | $0.0020 |
| board_019 | Two-tier, effort escalation | 9 | 9 | 0 | 0 | 0 | yes | fast | $0.0028 |
| board_020 | Two-tier, effort escalation | 4 | 3 | 0 | 1 | 0 | yes | boosted | $0.0030 |
| board_021 | Two-tier, effort escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0014 |
| board_022 | Two-tier, effort escalation | 8 | 8 | 0 | 0 | 0 | yes | fast | $0.0018 |
| board_023 | Two-tier, effort escalation | 5 | 4 | 0 | 1 | 0 | yes | fast | $0.0016 |
| board_024 | Two-tier, effort escalation | 7 | 7 | 0 | 0 | 0 | yes | fast | $0.0013 |
| board_025 | Two-tier, effort escalation | 9 | 9 | 0 | 0 | 0 | yes | fast | $0.0021 |
| board_026 | Two-tier, effort escalation | 4 | 3 | 0 | 1 | 0 | yes | boosted | $0.0031 |
| board_027 | Two-tier, effort escalation | 5 | 4 | 0 | 1 | 0 | yes | fast | $0.0022 |
| board_028 | Two-tier, effort escalation | 9 | 7 | 0 | 2 | 0 | yes | fast | $0.0030 |
| board_029 | Two-tier, effort escalation | 16 | 15 | 0 | 1 | 0 | yes | fast | $0.0040 |
| board_030 | Two-tier, effort escalation | 11 | 10 | 0 | 1 | 0 | yes | fast | $0.0034 |
| board_031 | Two-tier, effort escalation | 5 | 5 | 0 | 0 | 0 | yes | fast | $0.0018 |
| board_032 | Two-tier, effort escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0014 |
| board_033 | Two-tier, effort escalation | 4 | 4 | 0 | 0 | 0 | yes | fast | $0.0021 |
| board_034 | Two-tier, effort escalation | 16 | 15 | 0 | 1 | 0 | yes | fast | $0.0053 |
| board_035 | Two-tier, effort escalation | 15 | 15 | 0 | 0 | 0 | yes | fast | $0.0041 |
| board_036 | Two-tier, effort escalation | 8 | 8 | 0 | 0 | 0 | yes | fast | $0.0022 |
| board_037 | Two-tier, effort escalation | 15 | 14 | 0 | 1 | 0 | yes | fast | $0.0032 |
| board_038 | Two-tier, effort escalation | 7 | 5 | 0 | 2 | 0 | yes | fast | $0.0025 |
| board_039 | Two-tier, effort escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0016 |
| board_040 | Two-tier, effort escalation | 16 | 16 | 0 | 0 | 0 | yes | fast | $0.0043 |
| board_041 | Two-tier, effort escalation | 2 | 2 | 0 | 0 | 0 | yes | fast | $0.0015 |
| board_042 | Two-tier, effort escalation | 6 | 6 | 0 | 0 | 0 | yes | fast | $0.0031 |
| board_043 | Two-tier, effort escalation | 9 | 9 | 0 | 0 | 0 | yes | fast | $0.0023 |
| board_044 | Two-tier, effort escalation | 5 | 5 | 0 | 0 | 0 | yes | fast | $0.0029 |
| board_045 | Two-tier, effort escalation | 4 | 4 | 0 | 0 | 0 | yes | boosted | $0.0041 |
| board_046 | Two-tier, effort escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0012 |
| board_047 | Two-tier, effort escalation | 4 | 4 | 0 | 0 | 0 | yes | fast | $0.0020 |
| board_048 | Two-tier, effort escalation | 4 | 4 | 0 | 0 | 0 | yes | fast | $0.0023 |
| board_049 | Two-tier, effort escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0023 |
| test_case_1 | Two-tier, effort escalation | 29 | 26 | 2 | 3 | 0 | yes | boosted | $0.0178 |
| sample_board_2026-11 | Two-tier, region escalation | 25 | 25 | 1 | 0 | 0 | yes | fast | $0.0084 |
| board_000 | Two-tier, region escalation | 6 | 6 | 1 | 0 | 0 | yes | fast | $0.0020 |
| board_001 | Two-tier, region escalation | 5 | 4 | 1 | 1 | 0 | yes | fast | $0.0019 |
| board_002 | Two-tier, region escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0012 |
| board_003 | Two-tier, region escalation | 6 | 6 | 0 | 0 | 0 | yes | fast | $0.0017 |
| board_004 | Two-tier, region escalation | 7 | 7 | 0 | 0 | 0 | yes | fast | $0.0018 |
| board_005 | Two-tier, region escalation | 6 | 6 | 0 | 0 | 0 | yes | fast | $0.0024 |
| board_006 | Two-tier, region escalation | 8 | 8 | 0 | 0 | 0 | yes | fast | $0.0015 |
| board_007 | Two-tier, region escalation | 4 | 3 | 0 | 1 | 0 | yes | fast | $0.0016 |
| board_008 | Two-tier, region escalation | 11 | 10 | 0 | 1 | 0 | yes | fast | $0.0024 |
| board_009 | Two-tier, region escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0016 |
| board_010 | Two-tier, region escalation | 4 | 4 | 0 | 0 | 0 | yes | fast | $0.0023 |
| board_011 | Two-tier, region escalation | 11 | 11 | 0 | 0 | 0 | yes | fast | $0.0032 |
| board_012 | Two-tier, region escalation | 13 | 12 | 0 | 1 | 0 | yes | fast | $0.0034 |
| board_013 | Two-tier, region escalation | 5 | 4 | 0 | 1 | 0 | yes | fast | $0.0018 |
| board_014 | Two-tier, region escalation | 9 | 9 | 0 | 0 | 0 | yes | region | $0.0338 |
| board_015 | Two-tier, region escalation | 7 | 6 | 1 | 1 | 0 | yes | fast | $0.0017 |
| board_016 | Two-tier, region escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0016 |
| board_017 | Two-tier, region escalation | 8 | 7 | 0 | 1 | 0 | yes | fast | $0.0027 |
| board_018 | Two-tier, region escalation | 7 | 7 | 0 | 0 | 0 | yes | fast | $0.0020 |
| board_019 | Two-tier, region escalation | 9 | 9 | 0 | 0 | 0 | yes | fast | $0.0028 |
| board_020 | Two-tier, region escalation | 4 | 3 | 0 | 1 | 0 | yes | region | $0.0200 |
| board_021 | Two-tier, region escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0014 |
| board_022 | Two-tier, region escalation | 8 | 8 | 0 | 0 | 0 | yes | fast | $0.0018 |
| board_023 | Two-tier, region escalation | 5 | 4 | 0 | 1 | 0 | yes | fast | $0.0016 |
| board_024 | Two-tier, region escalation | 7 | 7 | 0 | 0 | 0 | yes | fast | $0.0013 |
| board_025 | Two-tier, region escalation | 9 | 9 | 0 | 0 | 0 | yes | fast | $0.0021 |
| board_026 | Two-tier, region escalation | 4 | 3 | 0 | 1 | 0 | yes | region | $0.0236 |
| board_027 | Two-tier, region escalation | 5 | 4 | 0 | 1 | 0 | yes | fast | $0.0022 |
| board_028 | Two-tier, region escalation | 9 | 7 | 0 | 2 | 0 | yes | fast | $0.0030 |
| board_029 | Two-tier, region escalation | 16 | 15 | 0 | 1 | 0 | yes | fast | $0.0040 |
| board_030 | Two-tier, region escalation | 11 | 10 | 0 | 1 | 0 | yes | fast | $0.0034 |
| board_031 | Two-tier, region escalation | 5 | 5 | 0 | 0 | 0 | yes | fast | $0.0018 |
| board_032 | Two-tier, region escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0014 |
| board_033 | Two-tier, region escalation | 4 | 4 | 0 | 0 | 0 | yes | fast | $0.0021 |
| board_034 | Two-tier, region escalation | 16 | 15 | 0 | 1 | 0 | yes | fast | $0.0053 |
| board_035 | Two-tier, region escalation | 15 | 15 | 0 | 0 | 0 | yes | fast | $0.0041 |
| board_036 | Two-tier, region escalation | 8 | 8 | 0 | 0 | 0 | yes | fast | $0.0022 |
| board_037 | Two-tier, region escalation | 15 | 14 | 0 | 1 | 0 | yes | fast | $0.0032 |
| board_038 | Two-tier, region escalation | 7 | 5 | 0 | 2 | 0 | yes | fast | $0.0025 |
| board_039 | Two-tier, region escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0016 |
| board_040 | Two-tier, region escalation | 16 | 16 | 0 | 0 | 0 | yes | fast | $0.0043 |
| board_041 | Two-tier, region escalation | 2 | 2 | 0 | 0 | 0 | yes | fast | $0.0015 |
| board_042 | Two-tier, region escalation | 6 | 6 | 0 | 0 | 0 | yes | fast | $0.0031 |
| board_043 | Two-tier, region escalation | 9 | 9 | 0 | 0 | 0 | yes | fast | $0.0023 |
| board_044 | Two-tier, region escalation | 5 | 5 | 0 | 0 | 0 | yes | fast | $0.0029 |
| board_045 | Two-tier, region escalation | 4 | 3 | 1 | 1 | 1 | yes | region | $0.0180 |
| board_046 | Two-tier, region escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0012 |
| board_047 | Two-tier, region escalation | 4 | 4 | 0 | 0 | 0 | yes | fast | $0.0020 |
| board_048 | Two-tier, region escalation | 4 | 4 | 0 | 0 | 0 | yes | fast | $0.0023 |
| board_049 | Two-tier, region escalation | 3 | 3 | 0 | 0 | 0 | yes | fast | $0.0023 |
| test_case_1 | Two-tier, region escalation | 29 | 28 | 1 | 1 | 0 | yes | region | $0.0692 |

## Item details: Fast only

### sample_board_2026-11

- over-tagged `[?] Zoolights Preview` on 2026-11-04: model's legibility or confidence; read `Zoolights Preview` (uncertain, confidence 0.70, time text None-None, am/pm written False)
- span of `In San Diego`: ends 2026-12-26, want 2026-12-27; read `In San Diego` (clear, confidence 0.80, time text None-None, am/pm written False)
- time of `unreadable` on 2026-12-25: got 09:25:00-20:45:00, want 05:25:00-08:45:00; read `9:25 AM - 8:45 PM` (unreadable, confidence 0.50, time text '9:25 AM'-'8:45 PM', am/pm written True)
- extra `[?] Rehearsal` on 2026-11-14 (raw `* Rehearsal`, pink marker)

### board_000

- time of `Payday` on 2026-03-29: got all day, want 18:45:00-19:00:00; read `Payday` (clear, confidence 0.90, time text None-None, am/pm written False)
- extra `[!] Unreadable Event` on 2026-03-29 (raw `645-7`, brown marker)

### board_001

- extra `Taxes due` on 2027-06-09 (raw `Taxec due`, red marker)
- missed `unreadable item` on 2027-06-17

### board_004

- time of `Plumber` on 2028-09-14: got 09:00:00-10:00:00, want 01:00:00-02:00:00; read `9am Plumber` (clear, confidence 0.85, time text '9am'-None, am/pm written True)

### board_007

- missed `unreadable item` on 2026-04-03

### board_008

- missed `unreadable item` on 2027-01-12

### board_011

- span of `Beach trip`: ends 2028-08-15, want 2028-08-14; read `Beach trip` (clear, confidence 0.90, time text None-None, am/pm written False)

### board_012

- span of `Camping trip`: ends 2028-01-09, want 2028-01-08; read `Camping trip` (clear, confidence 0.90, time text None-None, am/pm written False)
- missed `unreadable item` on 2027-12-20

### board_013

- missed `unreadable item` on 2027-01-28

### board_015

- extra `Dinner w/ Sam` on 2026-03-26 (raw `Dinner w/ Sam`, orange marker)
- missed `unreadable item` on 2026-03-23

### board_017

- missed `unreadable item` on 2027-09-10

### board_020

- missed `unreadable item` on 2027-06-17

### board_023

- missed `unreadable item` on 2026-02-02

### board_026

- over-tagged `[?] Field trip` on 2028-06-05: model's legibility or confidence; read `10PM Field ... r p` (uncertain, confidence 0.60, time text '10PM'-None, am/pm written True)
- missed `unreadable item` on 2028-06-10

### board_027

- missed `unreadable item` on 2027-03-14

### board_028

- missed `unreadable item` on 2026-12-20
- missed `unreadable item` on 2026-12-22

### board_029

- missed `unreadable item` on 2027-08-27

### board_030

- over-tagged `[?] Team offsite` on 2027-04-01: model's legibility or confidence; read `Team offsite` (uncertain, confidence 0.70, time text None-None, am/pm written False)
- missed `unreadable item` on 2027-04-06

### board_034

- time of `Water plants` on 2026-03-18: got all day, want 08:45:00-09:00:00; read `Water plants` (uncertain, confidence 0.60, time text None-None, am/pm written False)
- time of `Dinner w/ Sam` on 2026-04-17: got all day, want 13:30:00-14:00:00; read `Go-2 Dinner w/ Sam` (uncertain, confidence 0.60, time text None-None, am/pm written False)
- time of `Garage sale` on 2026-04-15: got all day, want 02:45:00-03:45:00; read `Sam garage sale` (uncertain, confidence 0.60, time text None-None, am/pm written False)
- missed `unreadable item` on 2026-04-10

### board_037

- time of `Family photos` on 2028-12-13: got all day, want 13:00:00-14:00:00; read `1-2 Family photos` (clear, confidence 0.95, time text None-None, am/pm written False)
- time of `Mom's bday` on 2028-12-03: got all day, want 12:00:00-13:00:00; read `12-1 Mom's bday` (clear, confidence 0.90, time text None-None, am/pm written False)
- missed `unreadable item` on 2028-11-20

### board_038

- over-tagged `[?] Doctor` on 2026-08-11: model's legibility or confidence; read `945 Doctor` (uncertain, confidence 0.70, time text '945'-None, am/pm written False)
- missed `unreadable item` on 2026-08-28
- missed `unreadable item` on 2026-09-04

### board_040

- over-tagged `[?] Car inspection` on 2027-05-30: model's legibility or confidence; read `2am Car inspection` (uncertain, confidence 0.60, time text '2am'-None, am/pm written True)

### board_045

- time of `Water plants` on 2027-09-28: got all day, want 17:00:00-18:00:00; read `Soo water plants` (uncertain, confidence 0.50, time text None-None, am/pm written False)
- extra `Yoga` on 2027-09-24 (raw `Yoga`, purple marker, boxed)
- missed `Yoga` on 2027-09-25

### test_case_1

- time of `Scott Bday` on 2026-11-06: got 07:00:00-08:00:00, want 19:00:00-20:00:00; read `Scott BDAY 7:00PM` (uncertain, confidence 0.60, time text '7:00'-None, am/pm written True)
- span of `Josh Wedding`: ends 2026-11-14, want 2026-11-15; read `Josh Wedding` (clear, confidence 0.90, time text None-None, am/pm written False)
- over-tagged `[?] Dissertation due` on 2026-11-18: model's legibility or confidence; read `Dissertation due` (uncertain, confidence 0.60, time text None-None, am/pm written False)
- span of `Prescott Tree Lighting`: ends 2026-12-05, want 2026-12-06; read `Prescott Tree Lighting` (clear, confidence 0.85, time text None-None, am/pm written False)
- over-tagged `[?] in San Diego` on 2026-12-25: model's legibility or confidence; read `in San Diego` (uncertain, confidence 0.60, time text None-None, am/pm written False)
- span of `In San Diego`: ends 2026-12-26, want 2026-12-27; read `in San Diego` (uncertain, confidence 0.60, time text None-None, am/pm written False)
- over-tagged `[?] EOY Party?` on 2027-01-02: model's legibility or confidence; read `EOY Party?` (uncertain, confidence 0.60, time text None-None, am/pm written False)
- over-tagged `[?] Bedroom headboard & tables` on 2027-01-09: model's legibility or confidence; read `Bedroom headboard & tables` (uncertain, confidence 0.60, time text None-None, am/pm written False)
- over-tagged `[?] Brent Party` on 2026-12-12: model's legibility or confidence; read `Brent Party` (uncertain, confidence 0.60, time text None-None, am/pm written False)
- over-tagged `[?] Get snuggy costumes for BDAY` on 2026-11-02: model's legibility or confidence; read `Get snuggy costumes for BDAY` (uncertain, confidence 0.60, time text None-None, am/pm written False)
- time of `Indy Vet` on 2026-11-20: got all day, want 13:30:00-14:30:00; read `Indy Vet Rec` (uncertain, confidence 0.40, time text None-None, am/pm written False)
- extra `Actual wedding` on 2026-11-15 (raw `Actual wedding`, red marker with red bar)
- missed `Thanks Giving` on 2026-11-26

## Item details: Strong only

### sample_board_2026-11

- span of `Prescott Tree Lighting`: ends 2026-12-06, want 2026-12-05; read `Prescott Tree Lighting` (clear, confidence 0.80, time text None-None, am/pm written False)
- span of `Josh Wedding & Rehearsal`: ends 2026-11-15, want 2026-11-14; read `Josh Wedding` (clear, confidence 0.90, time text None-None, am/pm written False)
- extra `Rehearsal` on 2026-11-14 (raw `*Rehersal`, pink marker)

### board_007

- missed `unreadable item` on 2026-04-03

### board_008

- missed `unreadable item` on 2027-01-12

### board_012

- missed `unreadable item` on 2027-12-20

### board_015

- extra `Dinner w/ Sam` on 2026-03-26 (raw `Dinner w/ Sam`, orange marker)
- missed `unreadable item` on 2026-03-23

### board_026

- over-tagged `[?] Field trip` on 2028-06-05: model's legibility or confidence; read `10PM Field tr p` (uncertain, confidence 0.80, time text '10PM'-None, am/pm written True)

### board_027

- missed `unreadable item` on 2027-03-14

### board_029

- missed `unreadable item` on 2027-08-27

### board_030

- missed `unreadable item` on 2027-04-06

### board_034

- over-tagged `[?] Water plants` on 2026-03-18: model's legibility or confidence; read `8:45-9 Water plants` (uncertain, confidence 0.75, time text '8:45'-'9', am/pm written False)
- over-tagged `[?] Visit Aunt Lil` on 2026-03-30: model's legibility or confidence; read `Visit Aunt Lil` (uncertain, confidence 0.70, time text None-None, am/pm written False)
- missed `unreadable item` on 2026-04-10

### board_037

- missed `unreadable item` on 2028-11-20

### test_case_1

- over-tagged `[?] Get swaggy costumes for BDAY` on 2026-11-02: model's legibility or confidence; read `Get swaggy costumes for BDAY` (uncertain, confidence 0.65, time text None-None, am/pm written False)
- over-tagged `[?] Indy Vet` on 2026-11-20: model's legibility or confidence; read `Indy Vet 1:30` (uncertain, confidence 0.55, time text '1:30'-None, am/pm written False)
- span of `Prescott Tree Lighting`: ends 2026-12-05, want 2026-12-06; read `Prescott Tree Lighting` (clear, confidence 0.88, time text None-None, am/pm written False)
- over-tagged `[?] Host the gals` on 2026-12-13: model's legibility or confidence; read `Host the gals` (uncertain, confidence 0.70, time text None-None, am/pm written False)
- over-tagged `[?] Imp. Family Dinner` on 2026-12-29: model's legibility or confidence; read `*Imp. Family Dinner` (uncertain, confidence 0.65, time text None-None, am/pm written False)
- over-tagged `[?] Bedroom Headboard + tables` on 2027-01-09: model's legibility or confidence; read `Bedroom Headboard + tables` (uncertain, confidence 0.70, time text None-None, am/pm written False)
- over-tagged `[?] Bedroom slat panels` on 2026-11-21: model's legibility or confidence; read `Bedroom slat pannels` (uncertain, confidence 0.65, time text None-None, am/pm written False)
- over-tagged `[?] Brent Party` on 2026-12-12: model's legibility or confidence; read `Bren* Party` (uncertain, confidence 0.55, time text None-None, am/pm written False)
- extra `Actual Wedding` on 2026-11-15 (raw `Actual Wedding`, pink marker)

## Item details: Two-tier, model escalation

### sample_board_2026-11

- over-tagged `[?] Zoolights Preview` on 2026-11-04: model's legibility or confidence; read `Zoolights Preview` (uncertain, confidence 0.70, time text None-None, am/pm written False)
- span of `In San Diego`: ends 2026-12-26, want 2026-12-27; read `In San Diego` (clear, confidence 0.80, time text None-None, am/pm written False)
- time of `unreadable` on 2026-12-25: got 09:25:00-20:45:00, want 05:25:00-08:45:00; read `9:25 AM - 8:45 PM` (unreadable, confidence 0.50, time text '9:25 AM'-'8:45 PM', am/pm written True)
- extra `[?] Rehearsal` on 2026-11-14 (raw `* Rehearsal`, pink marker)

### board_000

- time of `Payday` on 2026-03-29: got all day, want 18:45:00-19:00:00; read `Payday` (clear, confidence 0.90, time text None-None, am/pm written False)
- extra `[!] Unreadable Event` on 2026-03-29 (raw `645-7`, brown marker)

### board_001

- extra `Taxes due` on 2027-06-09 (raw `Taxec due`, red marker)
- missed `unreadable item` on 2027-06-17

### board_004

- time of `Plumber` on 2028-09-14: got 09:00:00-10:00:00, want 01:00:00-02:00:00; read `9am Plumber` (clear, confidence 0.85, time text '9am'-None, am/pm written True)

### board_007

- missed `unreadable item` on 2026-04-03

### board_008

- missed `unreadable item` on 2027-01-12

### board_011

- span of `Beach trip`: ends 2028-08-15, want 2028-08-14; read `Beach trip` (clear, confidence 0.90, time text None-None, am/pm written False)

### board_012

- span of `Camping trip`: ends 2028-01-09, want 2028-01-08; read `Camping trip` (clear, confidence 0.90, time text None-None, am/pm written False)
- missed `unreadable item` on 2027-12-20

### board_013

- missed `unreadable item` on 2027-01-28

### board_015

- extra `Dinner w/ Sam` on 2026-03-26 (raw `Dinner w/ Sam`, orange marker)
- missed `unreadable item` on 2026-03-23

### board_017

- missed `unreadable item` on 2027-09-10

### board_023

- missed `unreadable item` on 2026-02-02

### board_026

- over-tagged `[?] Field trip` on 2028-06-05: model's legibility or confidence; read `10PM Field tr p` (uncertain, confidence 0.80, time text '10PM'-None, am/pm written True)

### board_027

- missed `unreadable item` on 2027-03-14

### board_028

- missed `unreadable item` on 2026-12-20
- missed `unreadable item` on 2026-12-22

### board_029

- missed `unreadable item` on 2027-08-27

### board_030

- over-tagged `[?] Team offsite` on 2027-04-01: model's legibility or confidence; read `Team offsite` (uncertain, confidence 0.70, time text None-None, am/pm written False)
- missed `unreadable item` on 2027-04-06

### board_034

- time of `Water plants` on 2026-03-18: got all day, want 08:45:00-09:00:00; read `Water plants` (uncertain, confidence 0.60, time text None-None, am/pm written False)
- time of `Dinner w/ Sam` on 2026-04-17: got all day, want 13:30:00-14:00:00; read `Go-2 Dinner w/ Sam` (uncertain, confidence 0.60, time text None-None, am/pm written False)
- time of `Garage sale` on 2026-04-15: got all day, want 02:45:00-03:45:00; read `Sam garage sale` (uncertain, confidence 0.60, time text None-None, am/pm written False)
- missed `unreadable item` on 2026-04-10

### board_037

- time of `Family photos` on 2028-12-13: got all day, want 13:00:00-14:00:00; read `1-2 Family photos` (clear, confidence 0.95, time text None-None, am/pm written False)
- time of `Mom's bday` on 2028-12-03: got all day, want 12:00:00-13:00:00; read `12-1 Mom's bday` (clear, confidence 0.90, time text None-None, am/pm written False)
- missed `unreadable item` on 2028-11-20

### board_038

- over-tagged `[?] Doctor` on 2026-08-11: model's legibility or confidence; read `945 Doctor` (uncertain, confidence 0.70, time text '945'-None, am/pm written False)
- missed `unreadable item` on 2026-08-28
- missed `unreadable item` on 2026-09-04

### board_040

- over-tagged `[?] Car inspection` on 2027-05-30: model's legibility or confidence; read `2am Car inspection` (uncertain, confidence 0.60, time text '2am'-None, am/pm written True)

### test_case_1

- over-tagged `[?] Get swaggy costumes for BDAY` on 2026-11-02: model's legibility or confidence; read `Get swaggy costumes for BDAY` (uncertain, confidence 0.65, time text None-None, am/pm written False)
- over-tagged `[?] Indy Vet` on 2026-11-20: model's legibility or confidence; read `Indy Vet 1:30` (uncertain, confidence 0.55, time text '1:30'-None, am/pm written False)
- span of `Prescott Tree Lighting`: ends 2026-12-05, want 2026-12-06; read `Prescott Tree Lighting` (clear, confidence 0.88, time text None-None, am/pm written False)
- over-tagged `[?] Host the gals` on 2026-12-13: model's legibility or confidence; read `Host the gals` (uncertain, confidence 0.70, time text None-None, am/pm written False)
- over-tagged `[?] Imp. Family Dinner` on 2026-12-29: model's legibility or confidence; read `*Imp. Family Dinner` (uncertain, confidence 0.65, time text None-None, am/pm written False)
- over-tagged `[?] Bedroom Headboard + tables` on 2027-01-09: model's legibility or confidence; read `Bedroom Headboard + tables` (uncertain, confidence 0.70, time text None-None, am/pm written False)
- over-tagged `[?] Bedroom slat panels` on 2026-11-21: model's legibility or confidence; read `Bedroom slat pannels` (uncertain, confidence 0.65, time text None-None, am/pm written False)
- over-tagged `[?] Brent Party` on 2026-12-12: model's legibility or confidence; read `Bren* Party` (uncertain, confidence 0.55, time text None-None, am/pm written False)
- extra `Actual Wedding` on 2026-11-15 (raw `Actual Wedding`, pink marker)

## Item details: Two-tier, effort escalation

### sample_board_2026-11

- over-tagged `[?] Zoolights Preview` on 2026-11-04: model's legibility or confidence; read `Zoolights Preview` (uncertain, confidence 0.70, time text None-None, am/pm written False)
- span of `In San Diego`: ends 2026-12-26, want 2026-12-27; read `In San Diego` (clear, confidence 0.80, time text None-None, am/pm written False)
- time of `unreadable` on 2026-12-25: got 09:25:00-20:45:00, want 05:25:00-08:45:00; read `9:25 AM - 8:45 PM` (unreadable, confidence 0.50, time text '9:25 AM'-'8:45 PM', am/pm written True)
- extra `[?] Rehearsal` on 2026-11-14 (raw `* Rehearsal`, pink marker)

### board_000

- time of `Payday` on 2026-03-29: got all day, want 18:45:00-19:00:00; read `Payday` (clear, confidence 0.90, time text None-None, am/pm written False)
- extra `[!] Unreadable Event` on 2026-03-29 (raw `645-7`, brown marker)

### board_001

- extra `Taxes due` on 2027-06-09 (raw `Taxec due`, red marker)
- missed `unreadable item` on 2027-06-17

### board_004

- time of `Plumber` on 2028-09-14: got 09:00:00-10:00:00, want 01:00:00-02:00:00; read `9am Plumber` (clear, confidence 0.85, time text '9am'-None, am/pm written True)

### board_007

- missed `unreadable item` on 2026-04-03

### board_008

- missed `unreadable item` on 2027-01-12

### board_011

- span of `Beach trip`: ends 2028-08-15, want 2028-08-14; read `Beach trip` (clear, confidence 0.90, time text None-None, am/pm written False)

### board_012

- span of `Camping trip`: ends 2028-01-09, want 2028-01-08; read `Camping trip` (clear, confidence 0.90, time text None-None, am/pm written False)
- missed `unreadable item` on 2027-12-20

### board_013

- missed `unreadable item` on 2027-01-28

### board_014

- time of `Yoga` on 2028-12-22: got 17:00:00-18:00:00, want 18:00:00-19:00:00; read `5-7am Yoga` (clear, confidence 0.85, time text '5'-'7am', am/pm written True)

### board_015

- extra `Dinner w/ Sam` on 2026-03-26 (raw `Dinner w/ Sam`, orange marker)
- missed `unreadable item` on 2026-03-23

### board_017

- missed `unreadable item` on 2027-09-10

### board_020

- over-tagged `[?] Concert` on 2027-06-27: model's legibility or confidence; read `Concer+` (uncertain, confidence 0.60, time text None-None, am/pm written False)
- missed `unreadable item` on 2027-06-17

### board_023

- missed `unreadable item` on 2026-02-02

### board_026

- over-tagged `[?] Field trip` on 2028-06-05: model's legibility or confidence; read `10PM Field t?r p` (uncertain, confidence 0.60, time text '10PM'-None, am/pm written True)
- missed `unreadable item` on 2028-06-10

### board_027

- missed `unreadable item` on 2027-03-14

### board_028

- missed `unreadable item` on 2026-12-20
- missed `unreadable item` on 2026-12-22

### board_029

- missed `unreadable item` on 2027-08-27

### board_030

- over-tagged `[?] Team offsite` on 2027-04-01: model's legibility or confidence; read `Team offsite` (uncertain, confidence 0.70, time text None-None, am/pm written False)
- missed `unreadable item` on 2027-04-06

### board_034

- time of `Water plants` on 2026-03-18: got all day, want 08:45:00-09:00:00; read `Water plants` (uncertain, confidence 0.60, time text None-None, am/pm written False)
- time of `Dinner w/ Sam` on 2026-04-17: got all day, want 13:30:00-14:00:00; read `Go-2 Dinner w/ Sam` (uncertain, confidence 0.60, time text None-None, am/pm written False)
- time of `Garage sale` on 2026-04-15: got all day, want 02:45:00-03:45:00; read `Sam garage sale` (uncertain, confidence 0.60, time text None-None, am/pm written False)
- missed `unreadable item` on 2026-04-10

### board_037

- time of `Family photos` on 2028-12-13: got all day, want 13:00:00-14:00:00; read `1-2 Family photos` (clear, confidence 0.95, time text None-None, am/pm written False)
- time of `Mom's bday` on 2028-12-03: got all day, want 12:00:00-13:00:00; read `12-1 Mom's bday` (clear, confidence 0.90, time text None-None, am/pm written False)
- missed `unreadable item` on 2028-11-20

### board_038

- over-tagged `[?] Doctor` on 2026-08-11: model's legibility or confidence; read `945 Doctor` (uncertain, confidence 0.70, time text '945'-None, am/pm written False)
- missed `unreadable item` on 2026-08-28
- missed `unreadable item` on 2026-09-04

### board_040

- over-tagged `[?] Car inspection` on 2027-05-30: model's legibility or confidence; read `2am Car inspection` (uncertain, confidence 0.60, time text '2am'-None, am/pm written True)

### board_045

- time of `Water plants` on 2027-09-28: got all day, want 17:00:00-18:00:00; read `Soo water plants` (uncertain, confidence 0.50, time text None-None, am/pm written False)

### test_case_1

- over-tagged `[?] Dissertation due` on 2026-11-18: model's legibility or confidence; read `Dissert ation due` (uncertain, confidence 0.60, time text None-None, am/pm written False)
- span of `Prescott Tree Lighting`: ends 2026-12-05, want 2026-12-06; read `Prescott Tree Lighting` (clear, confidence 0.80, time text None-None, am/pm written False)
- over-tagged `[?] Thanksgiving` on 2026-11-26: model's legibility or confidence; read `Thanksgiving` (uncertain, confidence 0.60, time text None-None, am/pm written False)
- over-tagged `[?] Brent Party` on 2026-12-12: model's legibility or confidence; read `Brent Party` (uncertain, confidence 0.50, time text None-None, am/pm written False)
- span of `In San Diego`: ends 2026-12-26, want 2026-12-27; read `3a San Diego` (uncertain, confidence 0.50, time text None-None, am/pm written False)
- span of `Josh Wedding`: ends 2026-11-14, want 2026-11-15; read `Josh Wedding & rehearsal` (clear, confidence 0.80, time text None-None, am/pm written False)
- extra `Actual wedding` on 2026-11-15 (raw `Actual wedding`, red marker with red bar)
- extra `Indy Ren Fair` on 2026-11-20 (raw `Indy Ren Fair`, black marker)
- missed `Backpacking` on 2026-11-01
- missed `Rehersal` on 2026-11-14
- missed `Indy Vet` on 2026-11-20

## Item details: Two-tier, region escalation

### sample_board_2026-11

- over-tagged `[?] Zoolights Preview` on 2026-11-04: model's legibility or confidence; read `Zoolights Preview` (uncertain, confidence 0.70, time text None-None, am/pm written False)
- span of `In San Diego`: ends 2026-12-26, want 2026-12-27; read `In San Diego` (clear, confidence 0.80, time text None-None, am/pm written False)
- time of `unreadable` on 2026-12-25: got 09:25:00-20:45:00, want 05:25:00-08:45:00; read `9:25 AM - 8:45 PM` (unreadable, confidence 0.50, time text '9:25 AM'-'8:45 PM', am/pm written True)
- extra `[?] Rehearsal` on 2026-11-14 (raw `* Rehearsal`, pink marker)

### board_000

- time of `Payday` on 2026-03-29: got all day, want 18:45:00-19:00:00; read `Payday` (clear, confidence 0.90, time text None-None, am/pm written False)
- extra `[!] Unreadable Event` on 2026-03-29 (raw `645-7`, brown marker)

### board_001

- extra `Taxes due` on 2027-06-09 (raw `Taxec due`, red marker)
- missed `unreadable item` on 2027-06-17

### board_004

- time of `Plumber` on 2028-09-14: got 09:00:00-10:00:00, want 01:00:00-02:00:00; read `9am Plumber` (clear, confidence 0.85, time text '9am'-None, am/pm written True)

### board_007

- missed `unreadable item` on 2026-04-03

### board_008

- missed `unreadable item` on 2027-01-12

### board_011

- span of `Beach trip`: ends 2028-08-15, want 2028-08-14; read `Beach trip` (clear, confidence 0.90, time text None-None, am/pm written False)

### board_012

- span of `Camping trip`: ends 2028-01-09, want 2028-01-08; read `Camping trip` (clear, confidence 0.90, time text None-None, am/pm written False)
- missed `unreadable item` on 2027-12-20

### board_013

- missed `unreadable item` on 2027-01-28

### board_015

- extra `Dinner w/ Sam` on 2026-03-26 (raw `Dinner w/ Sam`, orange marker)
- missed `unreadable item` on 2026-03-23

### board_017

- missed `unreadable item` on 2027-09-10

### board_020

- missed `unreadable item` on 2027-06-17

### board_023

- missed `unreadable item` on 2026-02-02

### board_026

- over-tagged `[?] Field trip` on 2028-06-05: model's legibility or confidence; read `10PM Field trip` (uncertain, confidence 0.85, time text '10PM'-None, am/pm written True)
- missed `unreadable item` on 2028-06-10

### board_027

- missed `unreadable item` on 2027-03-14

### board_028

- missed `unreadable item` on 2026-12-20
- missed `unreadable item` on 2026-12-22

### board_029

- missed `unreadable item` on 2027-08-27

### board_030

- over-tagged `[?] Team offsite` on 2027-04-01: model's legibility or confidence; read `Team offsite` (uncertain, confidence 0.70, time text None-None, am/pm written False)
- missed `unreadable item` on 2027-04-06

### board_034

- time of `Water plants` on 2026-03-18: got all day, want 08:45:00-09:00:00; read `Water plants` (uncertain, confidence 0.60, time text None-None, am/pm written False)
- time of `Dinner w/ Sam` on 2026-04-17: got all day, want 13:30:00-14:00:00; read `Go-2 Dinner w/ Sam` (uncertain, confidence 0.60, time text None-None, am/pm written False)
- time of `Garage sale` on 2026-04-15: got all day, want 02:45:00-03:45:00; read `Sam garage sale` (uncertain, confidence 0.60, time text None-None, am/pm written False)
- missed `unreadable item` on 2026-04-10

### board_037

- time of `Family photos` on 2028-12-13: got all day, want 13:00:00-14:00:00; read `1-2 Family photos` (clear, confidence 0.95, time text None-None, am/pm written False)
- time of `Mom's bday` on 2028-12-03: got all day, want 12:00:00-13:00:00; read `12-1 Mom's bday` (clear, confidence 0.90, time text None-None, am/pm written False)
- missed `unreadable item` on 2028-11-20

### board_038

- over-tagged `[?] Doctor` on 2026-08-11: model's legibility or confidence; read `945 Doctor` (uncertain, confidence 0.70, time text '945'-None, am/pm written False)
- missed `unreadable item` on 2026-08-28
- missed `unreadable item` on 2026-09-04

### board_040

- over-tagged `[?] Car inspection` on 2027-05-30: model's legibility or confidence; read `2am Car inspection` (uncertain, confidence 0.60, time text '2am'-None, am/pm written True)

### board_045

- extra `Yoga` on 2027-09-24 (raw `Yoga`, purple marker, boxed)
- missed `Yoga` on 2027-09-25

### test_case_1

- span of `Josh Wedding`: ends 2026-11-14, want 2026-11-15; read `Josh Wedding` (clear, confidence 0.90, time text None-None, am/pm written False)
- span of `Prescott Tree Lighting`: ends 2026-12-05, want 2026-12-06; read `Prescott Tree Lighting` (clear, confidence 0.85, time text None-None, am/pm written False)
- over-tagged `[?] Get swaggy costumes for BDAY` on 2026-11-02: model's legibility or confidence; read `Get swaggy costumes for BDAY` (uncertain, confidence 0.65, time text None-None, am/pm written False)
- over-tagged `[?] Bren Party` on 2026-12-12: model's legibility or confidence; read `Bren* Party` (uncertain, confidence 0.55, time text None-None, am/pm written False)
- over-tagged `[?] Imp. Family Dinner` on 2026-12-29: model's legibility or confidence; read `*Imp. Family Dinner` (uncertain, confidence 0.70, time text None-None, am/pm written False)
- over-tagged `[?] Bedroom Headboard + tables` on 2027-01-09: model's legibility or confidence; read `Bedroom Headbound + tables` (uncertain, confidence 0.65, time text None-None, am/pm written False)
- over-tagged `[?] Bedroom slat panels` on 2026-11-21: model's legibility or confidence; read `Bedroom slat pannels` (uncertain, confidence 0.65, time text None-None, am/pm written False)
- extra `Actual wedding` on 2026-11-15 (raw `Actual wedding`, red marker with red bar)
- missed `Thanks Giving` on 2026-11-26

## Findings

Run [50983787319](https://github.com/mosmith3asu/llm-real2sim-calendar/actions/runs/50983787319)
of the `eval-live` workflow, paid $1.7337 (first reads batched). It replaces the
[2026-12-08 run](2026-12-08-tiers-extract_v2.md) as the current comparison: `test_case_1` is new,
the strong tier is Opus 5.6 at medium effort instead of Opus 5.5 at high, strong-only reads all
52 boards instead of 11, and Score is reported.

- **Opus on every read is the most accurate** (Score 0.948), at about 24 times the cost of Haiku
  alone.
- **Model escalation is the best middle ground.** Score 0.903 at $0.0094 per board. It improved 4
  of the 5 escalated boards and made none worse.
- **Effort escalation did not beat Haiku alone** (0.876 against 0.881, one event out of 402). On
  `test_case_1` the high-effort re-read was worse than the first read (26 correct, 2 extra and 3
  missed, against 28, 1 and 1). This reverses the 2026-12-12 result, which rested on one fixed
  board out of four.
- **Region escalation changed no scores** on the 5 escalated boards.
- **Small sample.** Five boards escalated, 50 of the 52 boards are synthetic, and each was read
  once. The gaps between the escalation strategies are a few events.
- **Defaults are unchanged.** `model` stays the default strategy, which this run supports. It ran
  with Opus 5.6 at medium effort, so it says nothing about replacing Opus 5.5 at high as the
  default strong tier: the two were not run on the same set.

The raw responses are in the run's artifact, not in `tests/data/recorded/`, so CI does not replay
this report.
