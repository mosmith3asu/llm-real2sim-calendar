# Model x effort grid: extract_v2 on 2026-12-18

Boards: test_case_1 (1 read(s) per cell). Escalation: `model` strategy to Opus 5.5 at `high` effort when more than 20% of events are tagged or the dates do not align.

### Accuracy (event F1; correct / labelled events in brackets)

| Model \ effort | low | medium | high |
|---|---|---|---|
| Haiku 5.5 | 0.966 (28/29) | 0.966 (28/29) | 0.966 (28/29) |
| Sonnet 5.5 | 0.966 (28/29) | 0.966 (28/29) | 0.966 (28/29) |
| Opus 5.5 | 0.966 (28/29) | 0.966 (28/29) | 0.966 (28/29) |

### Cost per board (USD, standard prices, escalations included)

| Model \ effort | low | medium | high |
|---|---|---|---|
| Haiku 5.5 | $0.2451 | $0.2467 | $0.2501 |
| Sonnet 5.5 | $0.3915 | $0.3318 | $0.3467 |
| Opus 5.5 | $0.4286 | $0.4400 | $0.4785 |

### Details

| Model | Effort | F1 | Precision | Recall | First-read F1 | Time accuracy | Escalated | Cost per board | Latency per board |
|---|---|---|---|---|---|---|---|---|---|
| Haiku 5.5 | low | 0.966 | 0.966 | 0.966 | 0.815 | 80% | 1/1 | $0.2451 | 102.6 s |
| Haiku 5.5 | medium | 0.966 | 0.966 | 0.966 | 0.947 | 80% | 1/1 | $0.2467 | 119.3 s |
| Haiku 5.5 | high | 0.966 | 0.966 | 0.966 | 0.947 | 80% | 1/1 | $0.2501 | 144.9 s |
| Sonnet 5.5 | low | 0.966 | 0.966 | 0.966 | 0.983 | 80% | 1/1 | $0.3915 | 135.0 s |
| Sonnet 5.5 | medium | 0.966 | 0.966 | 0.966 | 0.909 | 80% | 1/1 | $0.3318 | 114.8 s |
| Sonnet 5.5 | high | 0.966 | 0.966 | 0.966 | 0.983 | 80% | 1/1 | $0.3467 | 127.9 s |
| Opus 5.5 | low | 0.966 | 0.966 | 0.966 | 0.983 | 80% | 1/1 | $0.4286 | 120.9 s |
| Opus 5.5 | medium | 0.966 | 0.966 | 0.966 | 0.983 | 80% | 1/1 | $0.4400 | 134.7 s |
| Opus 5.5 | high | 0.966 | 0.966 | 0.966 | 0.966 | 80% | 1/1 | $0.4785 | 140.7 s |

An event is correct when its start date matches and its title is close enough (case, punctuation and small spelling differences ignored). Holiday labels are skipped on both sides (rule R8).

Paid for this run: $1.0055.
