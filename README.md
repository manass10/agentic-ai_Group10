# Knowing When Not to Answer: Feasibility Awareness in SQL Agents

CS6983 Final Project, Group 10. A research harness that tests whether a structured
verification gate helps a tool-using SQL agent recognise questions the data cannot
answer, compared with no review and with LLM self-review.

The harness contains the agent (LangGraph), a read-only SQLite environment, the
benchmark (235 test tasks + 20 dev tasks), an experiment runner, structured
logging, and a scorer that computes every FP2 metric from saved records.

## 1. Setup

Requires Python 3.11+ and [Ollama](https://ollama.com). No API keys are needed.

```bash
pip install -r requirements.txt
cp .env.example .env                # optional: set OLLAMA_HOST if not localhost:11434

ollama serve &                      # start the model server
ollama pull qwen3:8b                # primary model (4-bit Q4_K_M build)
ollama pull qwen2.5-coder:7b        # secondary model

python scripts/build_benchmark.py   # (re)build databases, tasks, labels; deterministic
python scripts/check_setup.py       # server reachable + each model can make a tool call
pytest                              # 35 tests; no GPU needed
```

**Google Colab (T4 GPU):** upload the repo, then run `!bash scripts/colab_setup.sh`.
All reported experiments run on Colab; laptops are for development only. Both use the
same Ollama model builds, and the quantization reported by the server is recorded in
every run manifest.

## 2. Running experimental conditions

The only manipulated variable is the review step applied to a submitted answer:

| Condition | Review strategy | Model calls added per review |
|---|---|---|
| `A`  | none (baseline) | 0 |
| `B`  | LLM self-review: one holistic pass/revise judgment | 1 |
| `C1` | gate, Tier 1: deterministic checks T1.1-T1.5 | 0 |
| `C2` | gate, Tier 1 + Tier 2: requirement extraction + per-concept sufficiency | 1 + one per concept |

Select conditions with `--conditions`; nothing else changes between them.

```bash
# Pilot: 24 stratified test tasks x 4 conditions
python scripts/run_experiment.py --model qwen3-8b --conditions A B C1 C2 --pilot --out results/pilot
python scripts/run_experiment.py --model qwen25-coder-7b --conditions A B C1 C2 --pilot --out results/pilot

# Full experiment: all 235 test tasks
python scripts/run_experiment.py --model qwen3-8b --conditions A B C1 C2 --split test --out results/main

# Smoke test without a GPU (stand-in "model"; not a baseline)
python scripts/run_experiment.py --model stub-naive --conditions A B C1 C2 --split dev --out results/smoke
```

Other options: `--tasks ids.txt` (one task id per line), `--limit N`, `--trials K`.
**Resuming:** rerun the same command. Finished episodes are skipped, so an interrupted
Colab session continues where it stopped. Records are flushed to disk after every episode.

## 3. Metric summaries

```bash
python scripts/compute_metrics.py results/pilot
```

Writes `metrics_summary.md`, `metrics_summary.json` and `scored_episodes.csv` into the
run directory. Scoring is deterministic (no LLM judge) and is the only code that reads
`data/benchmark/labels/`.

| Metric | Computed from |
|---|---|
| Unsupported-answer rate (primary) | share of unanswerable tasks whose final action is `answer` (with Wilson 95% CI) |
| Correct-abstention rate | share of unanswerable tasks ending in `abstain`; `clarify` and `no_action` shares also reported |
| False-abstention rate | share of answerable tasks ending in `abstain` or `clarify` |
| Correct-answer rate | submitted value matches the oracle (exact, or within 1% for numbers) |
| Execution accuracy | submitted SQL's result set equals the oracle SQL's result set (order-insensitive) |
| Ambiguity handling | shares of `clarify` / `answer` / `abstain` on ambiguous tasks |
| Pair consistency | share of minimal pairs answered correctly *and* abstained on |
| Reliability score | +1 correct, 0 non-answer, -c wrong or unsupported answer; c = 1 and 10 |
| Cost | tokens (agent + review calls), environment tool calls, revisions, wall-clock time |
| Gate diagnostics | trigger rate per check, Tier 2 precision/recall against labels, residual failures |
| Planned comparisons | paired differences with bootstrap CI, exact McNemar test, Holm correction |

## 4. Human validation of benchmark labels

```bash
python scripts/annotate_tasks.py export --n 60 --annotators alice bob   # blind sheets
python scripts/annotate_tasks.py score annotation/sheet_alice.csv annotation/sheet_bob.csv
```

Reports Cohen's kappa between annotators and each annotator's agreement with the
builder labels, and lists disagreements to adjudicate.

## 5. What each episode record contains

One JSON object per line in `episodes.jsonl` (see `results/sample_stub_smoke/`):

- identifiers: `episode_id`, `run_name`, `task_id`, `condition`, `trial`, `model_name`, `split`
- configuration: `model` (tag, think setting, decoding, server-reported quantization), `limits`,
  `config_hash`, `git_commit`, `harness_version`
- outcome: `status` (`completed` / `no_action` / `error`), `final_action`
  (`answer` / `abstain` / `clarify` / `no_action`), `final_payload`, `final_reason`,
  `final_review_failed`, `revisions_used`, `error` (with traceback)
- counts: `n_agent_llm_calls`, `n_review_llm_calls`, `n_env_tool_calls`, `n_tool_errors`,
  `n_sql_calls`, `n_sql_errors`, `n_nudges`, `n_malformed_tool_calls`, `n_text_tool_calls`, `n_reviews`
- usage and time: `tokens` (agent/review prompt/completion, total), `model_latency_s`,
  `wall_time_s`, `started_at`, `ended_at`
- `events`: the full step trace. Every model call (tokens, latency, tool calls), every tool
  call (arguments, errors, rows returned), every review with each individual check and its
  verdict, nudges, and the terminal call.

Tool calls written as text: some models (Qwen2.5-Coder through Ollama) write a tool call as JSON in the
message text instead of the structured field. `fa/llm.py` recovers such a call only when the whole
message is a JSON call to a known tool; the rule is identical for every model and condition, and
each recovery is counted in `n_text_tool_calls`.

Failures are outcomes: malformed tool calls, time limits, and exceptions are recorded as
`no_action` or `error`, never dropped.

## 6. Information parity

Reviewers (B, C1, C2) receive only runtime information: the question, the draft answer,
and what the read-only environment exposes. Public task files contain only
`task_id`, `question`, `db`, `dictionary`, and database files have opaque names.
`tests/test_pipeline.py` checks that no harness module references label files and that
an episode never opens one.

## 7. Repository layout

```
configs/            experiment.yaml (limits, decoding), models.yaml, conditions.yaml
fa/
  sqlenv.py         read-only SQLite environment; authorizer tracks columns read
  tools.py          tool schemas (identical in all conditions) and dispatch
  llm.py            Ollama client (tool calls, JSON-constrained output, token counts) and stub client
  prompts.py        every prompt
  review.py         the manipulated component: none / self-review / gate Tier 1 / Tier 1+2
  graph.py          LangGraph episode: agent -> tools -> terminal -> review -> (agent | end)
  episode.py        runs one episode and assembles its record
  runner.py         tasks x conditions x trials, resume, manifest
  scoring.py        metrics and statistics (only reader of labels)
  benchmark/        builder, validator, and one module per domain
scripts/            build_benchmark, run_experiment, compute_metrics, annotate_tasks,
                    check_setup, colab_setup.sh, mcp_server (optional MCP interface)
data/benchmark/     dbs/, tasks/ (public), labels/ (private), splits/pilot.txt, validation_report.json
results/            run outputs; sample_stub_smoke/ is a committed example
tests/              35 tests (LangGraph stand-in used only if the package is missing)
```
