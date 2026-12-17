---
title: Reading Your Results
description: What a run produces — the summary table, the jobs/ directory, assessment_summary.json — and how to interpret the numbers.
---

Your first `nasde run` finishes and prints a table, then writes a pile of files. Here's how to read both.

## What a run looks like

When you start a run, Nasde echoes the configuration so you know exactly what's about to execute — agent, variant, model, attempts, whether Opik and assessment are on:

![The nasde run startup banner showing agent, variant, model, attempts, and tracking configuration](../../../assets/benchmark/nasde-run-summary.png)

As trials complete, progress streams in; at the end Nasde prints a **per-configuration summary table** — one row per `(agent, model, reasoning effort)` group. Each row is labelled `<agent family>: <variant> / <model>` (for example `cursor: vanilla / claude-opus-5-5`), so the same model run through Claude Code and through Cursor shows up as two clearly different rows. Read it like this:

- **Trials** — how many times that configuration ran (set by `--attempts` / `-n`). The sample size behind the mean.
- **Score** — the normalized quality (0–1) as `mean ±std`. The `±std` is the spread *between attempts* (the agent writes different code each run). A single attempt shows `mean (n=1)` rather than a fake `±0.00`.
- **Tokens / Cost** — total tokens and USD cost (see [Token & Cost](/nasde-toolkit/concepts/token-cost/)), with an inter-trial `±std` once a group has 2+ trials.

The headline question — *is configuration A better than B?* — is answered by comparing rows **and** their spreads: a 0.05 gap means little if each row wobbles by ±0.08.

## The `jobs/` directory

Every run writes a timestamped **job** folder under `jobs/` (gitignored). Inside, one folder per **trial** (`<task>__<id>/`), each containing:

| File | What it holds |
|---|---|
| `assessment_summary.json` | The representative result — per-dimension mean / std / range, plus economics |
| `assessment_eval_<N>.json` | Each individual reviewer pass (one per repetition) with full reasoning |
| `result.json` / `config.json` | The trial's reward, model, variant, and config |
| `agent/trajectory.json` | The agent's full tool-call trace |
| `verifier/` | The rough-test output — `reward.txt` (0/1) and `test-stdout.txt` |

Laid out on disk, one trial looks like this:

```
jobs/<job-name>/
└── <trial-name>/
    ├── result.json                  # task, reward, timings
    ├── config.json                  # agent config used for this trial
    ├── agent/
    │   └── trajectory.json          # agent steps, tool calls, token counts
    ├── artifacts/
    │   └── workspace/               # the code the agent left behind
    ├── verifier/
    │   ├── reward.txt               # 0 or 1 from tests/test.sh
    │   └── test-stdout.txt
    ├── agent_changes.diff           # the agent's diff, as handed to the reviewer
    ├── assessment_eval_1.json       # one file per reviewer pass, never overwritten
    ├── assessment_eval_2.json
    ├── assessment_eval_3.json
    └── assessment_summary.json      # averages over the passes + token/cost economics
```

## Interpreting `assessment_summary.json`

This is the file you'll open most. It carries, per dimension, the `mean`, `std` (between repeated reviews of the *same* code — judge noise), `min`, and `max`, plus the normalized total and the token/cost economics. Two distinct noise sources live in different places, and keeping them apart is the point:

- **Agent noise** (the agent writes different code each run) → the `±std` in the run summary table, across trials.
- **Judge noise** (the reviewer scores the same code differently) → the per-trial `std` inside `assessment_summary.json`.

A gap you can trust is one that's larger than both.

## What gets averaged with what

The score in the summary table is an average of averages. Nasde averages in exactly two places, and each one has a **grouping key**: only values that share the key are averaged together. Anything with a different key is treated as a different measurement and kept apart.

```mermaid
flowchart LR
    E["assessment_eval_N.json<br/>one reviewer pass"]
    S["assessment_summary.json<br/>one trial"]
    T["Run summary table<br/>one row per configuration"]
    E ==>|"averaged per<br/>(evaluator_model, dimensions_fingerprint)"| S
    S ==>|"averaged per<br/>(agent_name, model_name, reasoning_effort)"| T
```

| Level | One unit is | Grouping key | What you get |
|---|---|---|---|
| Evaluation | one reviewer pass | none — raw | per-dimension scores, stamped with `evaluator_model` and `dimensions_fingerprint` |
| Cluster | the passes of one trial that share a reviewer model and a rubric | `(evaluator_model, dimensions_fingerprint)` | `n`, mean, std, min, max per dimension and for the normalized score |
| Trial | one agent run | — | every cluster, plus token usage and cost (counted once per trial, not per pass) |
| Run summary | all trials of one job with the same configuration | `(agent_name, model_name, reasoning_effort)` | trial count; mean and `±std` across trials of score, tokens and cost |

`agent_name` is the variant name. `dimensions_fingerprint` is a short hash of your `assessment_dimensions.json`, so editing the rubric starts a new cluster instead of blending old and new scores.

A trial usually has a single cluster. When it has several (you re-evaluated with a different reviewer model, or after changing the rubric), `assessment_summary.json` lists them all under `groups` and marks one as `dominant`: the largest, or the newest on a tie. The summary table and the Opik upload use the dominant cluster's mean.

Three things are **not** part of any key, so they get pooled. Worth knowing before you compare rows:

- **The task.** The summary table averages a configuration over every task in the job. Two tasks of different difficulty in one job blend into one score; run them as separate jobs (`--tasks`) or read the per-trial files when you need a per-task number.
- **The reviewer backend.** Only the reviewer's model name is stamped on an evaluation, not whether it ran through `claude`, `codex` or `cursor`. Keep one backend per model name.
- **The job run.** Clusters belong to the trial directory. Re-running `nasde eval` on a job adds passes to the existing cluster when the reviewer model and rubric are unchanged, so `n` grows rather than starting over.

Cost and pricing have their own page: [Token & Cost](/nasde-toolkit/concepts/token-cost/). To check the reviewer's scores against a human's, see [Calibrating the Rubric](/nasde-toolkit/concepts/calibration/).

## Beyond the local files

- **Opik dashboard** — run with `--with-opik` and the scores flow to an experiment tracker for browsing and cross-run comparison. See [Authentication & Opik](/nasde-toolkit/reference/authentication/#verifying-opik-results).
- **Export the essence** — `jobs/` is heavy and gitignored. [`nasde results-export`](/nasde-toolkit/guides/running-benchmarks/#exporting-results) copies just the scores, metrics, patch, and trajectory into any plain directory you want to keep.
- **Compare models visually** — the quality-vs-cost [Pareto frontier](/nasde-toolkit/concepts/token-cost/#quality-vs-cost-the-pareto-frontier) and per-dimension radars in [Benchmark Results](/nasde-toolkit/guides/benchmark-results/).
