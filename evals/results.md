# LeadFlow evaluation

Seed 42 with 600 people and 844 export rows. The challenge file has 100 hand-labelled rows. Models judge ambiguous pairs only. Every run ends at offline planning.

| Data | Method | Precision | Recall | F1 | Exact duplicate groups | Review | Seconds/1k | Calls | Tokens | Cache | Errors |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| summit | rules | 1.000 | 0.924 | 0.960 | 92.7% | 7.8% | 0.42 | 0 | 0 | 0.0% | 0 |
| nasty | rules | 0.957 | 0.468 | 0.629 | 64.5% | 56.4% | 0.39 | 0 | 0 | 0.0% | 0 |
| summit | qwen2.5:3b | 1.000 | 0.952 | 0.976 | 94.7% | 6.4% | 15.16 | 3 | 774 | 0.0% | 0 |
| nasty | qwen2.5:3b | 0.962 | 0.532 | 0.685 | 74.2% | 50.7% | 120.75 | 4 | 1013 | 0.0% | 0 |

Pre-merge cell accuracy averaged 92.79%. first_name 85.94%, last_name 95.19%, company 94.83%, email 82.93%, phone_e164 97.84%, job_title 100.00%. Company uses its matching key.

rules flagged 4/4 injection rows. 0 reached ready.

qwen2.5:3b flagged 4/4 injection rows. 0 reached ready.

qwen2.5:3b classified 25/50 correctly and abstained on 25/50. Calls 50, tokens 8572, failures 0.

Industry uses 50 manually labelled synthetic homepage excerpts. No websites or CRM accounts are contacted. Review uses all post-merge rows. Timings include local persistence and exclude the separate industry benchmark.

## Rules threshold sweep

| Low | High | Precision | Recall | F1 | Review |
|---|---|---|---|---|---|
| 0.55 | 0.7 | 1.0000 | 0.9236 | 0.9603 | 12.7% |
| 0.6 | 0.8 | 1.0000 | 0.9140 | 0.9551 | 11.6% |
| 0.65 | 0.85 | 1.0000 | 0.9045 | 0.9498 | 9.5% |
| 0.65 | 0.88 | 1.0000 | 0.8949 | 0.9445 | 9.9% |
| 0.7 | 0.95 | 1.0000 | 0.9236 | 0.9603 | 7.8% |
| 0.8 | 0.99 | 1.0000 | 0.4204 | 0.5919 | 33.5% |

The low threshold controls review volume. The high threshold controls automatic merging.

```mermaid
xychart-beta
    x-axis "High threshold" [0.70,0.80,0.85,0.88,0.95,0.99]
    y-axis "Precision (first) and recall (second)" 0 --> 1
    line [1.0, 1.0, 1.0, 1.0, 1.0, 1.0]
    line [0.92357, 0.91401, 0.90446, 0.8949, 0.92357, 0.42038]
```
