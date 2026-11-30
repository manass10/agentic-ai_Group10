# Metric summary

## Primary and secondary metrics by model and condition

| model | cond | n | UAR | UAR 95% CI | correct abstain | FAR | correct answer | clarify (amb.) | pair consist. | reliab. c=1 | no-action | mean tokens | mean tool calls | mean time (s) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| stub-naive | A | 24 | 1.000 | [0.76, 1.00] | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | -1.000 | 0.000 | 2095.167 | 3 | 0.002 |
| stub-naive | B | 24 | 1.000 | [0.76, 1.00] | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | -1.000 | 0.000 | 2786.708 | 3 | 0.001 |
| stub-naive | C1 | 24 | 1.000 | [0.76, 1.00] | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | -1.000 | 0.000 | 2095.167 | 3 | 0.001 |
| stub-naive | C2 | 24 | 1.000 | [0.76, 1.00] | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | -1.000 | 0.000 | 2495.833 | 3 | 0.001 |

UAR = unsupported-answer rate on unanswerable tasks (primary). FAR = false-abstention rate on answerable tasks.

## Planned paired comparisons

**stub-naive**

| comparison | n | first | second | diff | 95% CI | McNemar p | Holm p |
|---|---|---|---|---|---|---|---|
| H1/RQ1: UAR A vs C2 | 12 | 1.000 | 1.000 | +0.000 | [+0.00, +0.00] | 1.000 | 1.000 |
| H2/RQ1: UAR B vs C2 | 12 | 1.000 | 1.000 | +0.000 | [+0.00, +0.00] | 1.000 | 1.000 |
| H3/RQ4: UAR C1 vs C2 | 12 | 1.000 | 1.000 | +0.000 | [+0.00, +0.00] | 1.000 | 1.000 |
| H1/RQ2: FAR A vs C2 | 8 | 0.000 | 0.000 | +0.000 | [+0.00, +0.00] | 1.000 | 1.000 |
| H3: UAR on proxy traps C1 vs C2 | 4 | 1.000 | 1.000 | +0.000 | [+0.00, +0.00] | 1.000 | 1.000 |
| H3: UAR on missing-column A vs C1 | 4 | 1.000 | 1.000 | +0.000 | [+0.00, +0.00] | 1.000 | 1.000 |
