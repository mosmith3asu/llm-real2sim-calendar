# Model x effort grid: extract_v2 on 2026-12-19

Boards: test_case_1 (3 read(s) per cell). Each cell is one model at one effort on its own: no escalation, no second tier.

### Accuracy (event F1 over all reads, ± SD between reads; correct / labelled events in brackets)

| Model \ effort | low | medium | high |
|---|---|---|---|
| Haiku 5.5 | 0.893 ± 0.056 (75/87) | 0.930 ± 0.065 (80/87) | 0.941 ± 0.029 (80/87) |
| Sonnet 5.5 | 0.941 ± 0.038 (80/87) | 0.966 ± 0.031 (84/87) | 0.966 ± 0.000 (84/87) |
| Opus 5.5 | 0.966 ± 0.031 (84/87) | 0.971 ± 0.010 (85/87) | 0.966 ± 0.000 (84/87) |

### Cost per board (USD, standard prices, one read)

| Model \ effort | low | medium | high |
|---|---|---|---|
| Haiku 5.5 | $0.0079 | $0.0084 | $0.0114 |
| Sonnet 5.5 | $0.0938 | $0.0995 | $0.1121 |
| Opus 5.5 | $0.1708 | $0.2028 | $0.2110 |

### Details

| Model | Effort | F1 | Precision | Recall | Worst / best read | First-read F1 | Time accuracy | Escalated | Cost per board | Latency per board |
|---|---|---|---|---|---|---|---|---|---|---|
| Haiku 5.5 | low | 0.893 | 0.926 | 0.862 | 0.836 / 0.947 | 0.893 | 83% | 0/3 | $0.0079 | 48.5 s |
| Haiku 5.5 | medium | 0.930 | 0.941 | 0.920 | 0.857 / 0.983 | 0.930 | 85% | 0/3 | $0.0084 | 55.9 s |
| Haiku 5.5 | high | 0.941 | 0.964 | 0.920 | 0.909 / 0.966 | 0.941 | 79% | 0/3 | $0.0114 | 79.1 s |
| Sonnet 5.5 | low | 0.941 | 0.964 | 0.920 | 0.909 / 0.983 | 0.941 | 77% | 0/3 | $0.0938 | 42.8 s |
| Sonnet 5.5 | medium | 0.966 | 0.966 | 0.966 | 0.929 / 0.983 | 0.966 | 79% | 0/3 | $0.0995 | 48.8 s |
| Sonnet 5.5 | high | 0.966 | 0.966 | 0.966 | 0.966 / 0.966 | 0.966 | 80% | 0/3 | $0.1121 | 57.1 s |
| Opus 5.5 | low | 0.966 | 0.966 | 0.966 | 0.929 / 0.983 | 0.966 | 79% | 0/3 | $0.1708 | 51.3 s |
| Opus 5.5 | medium | 0.971 | 0.966 | 0.977 | 0.966 / 0.983 | 0.971 | 80% | 0/3 | $0.2028 | 66.1 s |
| Opus 5.5 | high | 0.966 | 0.966 | 0.966 | 0.966 / 0.966 | 0.966 | 80% | 0/3 | $0.2110 | 69.4 s |

An event is correct when its start date matches and its title is close enough (case, punctuation and small spelling differences ignored). Holiday labels are skipped on both sides (rule R8).

Paid for this run: $2.7528.
