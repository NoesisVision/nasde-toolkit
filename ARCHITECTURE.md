# NASDE Toolkit Architecture

## Overview

NASDE evaluates AI coding agents (e.g. Claude Code, OpenAI Codex, Gemini CLI) on programming tasks. It uses **Harbor** as the execution engine running agents in isolated sandbox environments and **Opik** as the observability platform for tracking results.

Key design: evaluation is **two-stage** — Harbor assesses functional correctness (tests pass/fail), then a separate reviewer agent (the `claude` or `codex` CLI, spawned as a subprocess) assesses architectural quality of the generated code.

---

## End-to-end flow

```mermaid
flowchart TB
    subgraph LAUNCH ["1. Launch"]
        CLI["nasde run\n--variant vanilla --harbor-env daytona"]
        CLI --> MERGE["Merge configuration\n(variant config + task registry + CLI params)"]
        MERGE --> JOB{{"Harbor Job via Python API\n(JobConfig.model_validate)"}}
    end

    subgraph HARBOR ["2. Harbor — trial execution (isolated sandbox)"]
        JOB --> SANDBOX["Sandbox environment\n(Docker, Daytona, Modal, E2B, etc.)"]
        SANDBOX --> SETUP["Configurable{Claude,Codex,Gemini}.setup()\n→ upload instruction files, skills, config"]
        SETUP --> AGENT["AI coding agent\nworks on the task"]
        AGENT --> TEST["test.sh — functional verification"]
        TEST --> REWARD["reward: 0.0 or 1.0"]
        REWARD --> ARTIFACTS["Artifacts copied to host\n→ jobs/ts/trial/artifacts/"]
    end

    subgraph OPIK_TRACE ["  Opik (tracing)"]
        JOB -.->|"track_harbor()\nautomatic tracing"| TRACE["Trace: agent_name/trial_name\n+ spans, tokens, duration"]
    end

    subgraph ASSESSMENT ["3. Assessment evaluation (host machine, always local)"]
        ARTIFACTS -->|"Harbor done,\nsandboxes torn down"| EVAL["evaluator.evaluate_job()"]
        EVAL --> SDK["Pluggable backend:\nClaudeSubprocessBackend ('claude -p')\nor CodexSubprocessBackend ('codex exec')\n(local subprocess, opus by default)\ntools: Read/Glob/Grep + MCP\ncwd = artifacts/workspace/\n+ optional skills & system prompt"]
        SDK --> SCORE["Score across N dimensions\n0-25 pts each"]
        SCORE --> JSON_OUT["assessment_eval.json"]
        SCORE --> OPIK_FB["Opik feedback scores\narch_*, reward, duration"]
    end

    TRACE -.-> OPIK_FB

    style LAUNCH fill:#e8f4fd,stroke:#2196F3
    style HARBOR fill:#fff3e0,stroke:#FF9800
    style OPIK_TRACE fill:#f3e5f5,stroke:#9C27B0
    style ASSESSMENT fill:#e8f5e9,stroke:#4CAF50
```

---

## What happens inside Harbor

Harbor is a framework for evaluating AI agents. You provide an agent, a dataset, and run a job. NASDE adds minimal but important customizations on top.

### Trial lifecycle

```mermaid
sequenceDiagram
    participant H as Harbor
    participant S as Sandbox Environment
    participant A as ConfigurableClaude
    participant CC as Claude Code
    participant T as test.sh

    H->>S: Create sandbox (Docker/Daytona/Modal/...)
    H->>A: setup(environment)
    A->>A: super().setup() — standard init
    A->>S: upload CLAUDE.md → /app/CLAUDE.md
    A->>S: upload .claude.json → /logs/agent/sessions/
    H->>A: solve(task) with instruction.md
    A->>CC: Launch Claude Code in sandbox
    CC->>CC: Reads CLAUDE.md, configures MCP
    CC->>CC: Analyzes codebase, implements solution
    CC-->>A: Done (artifacts in /app/)
    H->>T: Run test.sh in sandbox
    T->>T: Execute functional tests
    T-->>H: exit code → reward 0.0 or 1.0
    H->>H: Save trajectory.json, result.json, artifacts
```

### Inside the sandbox

```mermaid
flowchart LR
    subgraph Sandbox["Sandbox Environment (Docker / Cloud)"]
        direction TB
        APP["/app/ — source code"]
        CLAUDE_MD["/app/CLAUDE.md\n(injected)"]
        CLAUDE_JSON["/logs/agent/sessions/.claude.json\n(MCP config, injected)"]
        AGENT["Claude Code\nworks on the task"]
        TESTS["test.sh → functional tests"]

        CLAUDE_MD --> AGENT
        CLAUDE_JSON -.->|"MCP servers"| AGENT
        APP --> AGENT
        AGENT -->|"modifies code"| APP
        APP --> TESTS
    end

    TESTS -->|"exit code"| REWARD{"reward:\n0.0 / 1.0"}
```

Harbor only measures **functional correctness** — tests pass or fail, yielding a binary reward. Whether the agent wrote the code *well* is not something Harbor measures. That's where assessment evaluation comes in.

### Docker environment auto-generation

When a task has no `environment/Dockerfile`, the runner calls `docker.py:ensure_task_environment()` to auto-generate one from `source.git` + `[docker]` config. For local paths (not starting with `http`/`https`/`git`/`file`), it also generates `environment/docker-compose.yaml` with a `build.context` override pointing to the repo root, so Harbor's `DockerEnvironment` uses the correct build context for `COPY`-based Dockerfiles.

---

## Cloud sandbox providers

Harbor supports multiple execution environments. The provider is set at the **job level** — all trials in a job use the same environment.

| Provider | `--harbor-env` value | Use case |
|----------|---------------------|----------|
| Docker | `docker` (default) | Local development, small runs |
| Daytona | `daytona` | Horizontal scaling, recommended for production |
| Modal | `modal` | Serverless execution |
| E2B | `e2b` | Sandboxed environments |
| Runloop | `runloop` | Runloop platform |
| GKE | `gke` | Google Kubernetes Engine |

### How it works

NASDE passes the environment choice to Harbor's `JobConfig`:

```python
# In runner.py _build_merged_config()
if harbor_env:
    merged["environment"] = {"type": harbor_env}
```

Harbor's `EnvironmentFactory` creates the appropriate environment class based on `EnvironmentConfig.type`. All environments implement the same `BaseEnvironment` interface (`start`, `stop`, `upload_file`, `download_file`, `exec`), so agent code works identically regardless of the provider.

### What runs where

| Component | Where it runs |
|-----------|--------------|
| Harbor trial (agent + test.sh) | Sandbox (Docker or cloud) |
| Assessment evaluation (reviewer agent) | Host machine (always local) |
| Opik tracing | Host machine (API calls to Opik cloud) |

The assessment evaluator reads artifacts that Harbor already copied from the sandbox to `jobs/<ts>/<trial>/artifacts/workspace/` on the host filesystem. It does not need access to the sandbox.

---

## Assessment evaluation — LLM-as-a-Judge

This is NASDE's key extension beyond default Harbor. It runs **entirely on the host machine**, outside of Harbor. After Harbor finishes all trials and sandboxes are torn down, NASDE invokes `evaluator.evaluate_job()` as a separate step.

```mermaid
flowchart TB
    subgraph Inputs["Inputs (per task)"]
        ARTIFACTS["artifacts/workspace/\n(agent-generated output)"]
        CRITERIA["assessment_criteria.md\n(scoring rubric)"]
        DIMS["assessment_dimensions.json\n(dimension definitions)"]
        INSTRUCTION["instruction.md\n(original task prompt)"]
    end

    subgraph Evaluator["CLI subprocess as evaluator (pluggable backend)"]
        PROMPT["Composite prompt:\ninstruction + rubric +\ndimension constraints"]
        SDK_RUN["Backend subprocess call:\n  claude -p --output-format json (default)\n  codex exec --json --quiet --full-auto\nConfigurable:\nmodel (default: opus for claude)\ntools (default: Read/Glob/Grep)\nMCP servers (optional)\nskills (optional, via --add-dir + cwd)\nsystem prompt (optional)\nmax_turns (default: 30)"]
        PARSE["Parse JSON from\nlast json code block"]
    end

    subgraph Output["Output"]
        SCORE["N dimensions × 0-25 pts each"]
        FILE["assessment_eval.json"]
        OPIK["Opik feedback scores"]
    end

    ARTIFACTS --> SDK_RUN
    CRITERIA --> PROMPT
    DIMS --> PROMPT
    INSTRUCTION --> PROMPT
    PROMPT --> SDK_RUN
    SDK_RUN --> PARSE
    PARSE --> SCORE
    SCORE --> FILE
    SCORE --> OPIK
```

---

### Agent diff — universal judge input

For every trial, the evaluator materializes the agent's full diff (start state → final
workspace: `git diff HEAD` + untracked files, via `workspace_diff.capture_patch` — the
same capture used for `changes.patch` in exports) into `<trial>/agent_changes.diff`,
and injects an "Agent diff" prompt section: the diffstat inline plus the file path for
Read/Grep (the `ClaudeSubprocessBackend` grants `--add-dir` on the trial dir when the
file is present). Rationale: the judge sees only the final state and — like a human
reviewer without a diff — cannot see removals or out-of-feature edits; the diff is the
universal, task-agnostic reference point for every "what did the agent change" check.
Skipped gracefully when the workspace has no git repo or nothing changed.

### Per-task rubric inputs

Three optional files next to a task's `assessment_criteria.md` refine its evaluation:

- `assessment_dimensions.json` — overrides the benchmark-wide dimensions file **for that task only**
  (`resolve_dimensions_path`). A different dimensions file yields a different fingerprint, so
  evaluations under old and new dimensions are never mixed in one summary group.
- `ground_truth_decisions.json` — reference decisions injected verbatim into the judge prompt.
- `precheck.sh` — an optional deterministic policy layer on top of the agent diff: the evaluator
  runs it on the host before judging (`bash precheck.sh <workspace-path>`). Its stdout must be one
  JSON object; it is injected into the judge prompt as "Deterministic pre-check signals" (facts the
  judge must stay consistent with), recorded in `assessment_eval_*.json` under `precheck`, and its
  optional `normalized_score_cap` (0..1) is enforced on the trial's normalized score (cap
  application is recorded, so a capped score is always explainable). Use it when a task wants hard,
  mechanical enforcement (e.g. a disqualification cap) rather than judge interpretation of the diff.
  Any precheck failure degrades to "no precheck" with a warning. All three are also bundled into
  `.calibration/` by `nasde calibrate publish`.

## Evaluator configuration

The evaluator agent is configurable via `[evaluation]` in `nasde.toml`. All options are optional — defaults provide a working evaluator out of the box.

| Setting | Default | Purpose |
|---------|---------|---------|
| `backend` | `claude` | Subprocess backend: `claude` (`ClaudeSubprocessBackend`) or `codex` (`CodexSubprocessBackend`) |
| `model` | `claude-opus-5-5` | Evaluator model (Opus recommended for review quality) |
| `dimensions_file` | `assessment_dimensions.json` | Path to scoring dimensions |
| `max_turns` | `30` | Max conversation turns for evaluator |
| `allowed_tools` | `["Read", "Glob", "Grep"]` | Tool whitelist for evaluator |
| `mcp_config` | — | Path to MCP server config JSON (same format as Claude Code MCP config) |
| `skills_dir` | — | Path to skills directory (copied into evaluator's `.claude/skills/`) |
| `append_system_prompt` | — | Extra text appended to evaluator's system prompt |
| `include_trajectory` | `false` | Include ATIF trajectory data in evaluation (opt-in) |

Backends are pluggable via the `EvaluatorBackend` Protocol in `src/nasde_toolkit/evaluator_backends/protocol.py`. Both current backends spawn a CLI subprocess — not a Python SDK call — so the evaluator inherits the user's existing CLI authentication (OAuth subscription or API key). This avoids Anthropic's SDK-billing restrictions on subscription accounts: running `claude -p` under your shell is billed the same as interactive use.

- `ClaudeSubprocessBackend` invokes `claude -p --output-format json --model <model> --allowed-tools ... [--append-system-prompt ...] [--mcp-config ...] [--add-dir ...]`. The `--bare` flag is deliberately omitted so the CLI reads OAuth tokens from the keychain and auto-discovers skills.
- `CodexSubprocessBackend` invokes `codex exec --json --quiet --full-auto --model <model> [--sandbox ...]` and parses the JSONL event stream emitted to stdout.

When `include_trajectory` is set to `true`, the evaluator prompt includes a reference to the agent's ATIF trajectory file (`agent/trajectory.json`), and the trial directory is added to the backend's `--add-dir` set so the evaluator can read it. This enables assessment dimensions that evaluate the agent's process (tool usage, efficiency, decision-making) alongside the final output. The trajectory file is not preprocessed — the evaluator reads it directly via the Read tool.

When `skills_dir` is set, the `ClaudeSubprocessBackend` stages a temp-dir workspace with the skills copied under `.claude/skills/`, runs `claude` with `cwd` pointing there, and passes the artifact path via `--add-dir` so Claude's native skill auto-discovery picks up the skills.

When `mcp_config` is set, its path is passed through to the backend CLI (`--mcp-config` for Claude). MCP tool names follow the `mcp__<server>__<tool>` convention and must be included in `allowed_tools` if that field is overridden.

### Token & cost economics ([ADR-011](docs/adr/011-token-cost-metrics.md))

Independently of the LLM judge, each trial's **token usage and cost** are read from the agent's `agent/trajectory.json` `final_metrics` (which Harbor writes for both Claude and Codex). A single extractor (`token_metrics.py`) computes `input = total_prompt_tokens` (full, cache included), `output = total_completion_tokens + reasoning_output_tokens`, the cache read/write volumes, and a **cache-aware USD cost** (ADR-014): fresh input at the full rate, cache writes at the cache-write rate, cache reads at the cached rate — what the API would bill for the run. The raw volumes stay in `token_usage`, so the cache-free ceiling is derivable offline; the scalar efficiency ratios were removed (ADR-011) — models are compared as a quality-vs-cost Pareto front. The same extractor feeds both the run path (`evaluator.py` → `assessment_summary.json`) and the export path (`results_exporter.py` → `metrics.json`), so they cannot diverge. Prices come from a bundled, versioned `pricing.toml`; an unpriced model leaves cost null (token metrics still computed). `nasde run` prints a per-`(agent, model)` cost table after assessment completes.

---

## Custom agent classes

```mermaid
classDiagram
    class ClaudeCode {
        <<Harbor built-in>>
        +setup(environment)
        +solve(task)
    }
    class Codex {
        <<Harbor built-in>>
        +setup(environment)
        +solve(task)
    }
    class GeminiCli {
        <<Harbor built-in>>
        +setup(environment)
        +solve(task)
    }
    class ConfigurableClaude {
        -_sandbox_files: dict~str, str~
        +setup(environment)
        -_upload_sandbox_files(environment)
        +name() str
    }
    class ConfigurableCodex {
        -_sandbox_files: dict~str, str~
        +setup(environment)
        -_upload_sandbox_files(environment)
        +name() str
    }
    class ConfigurableGemini {
        -_sandbox_files: dict~str, str~
        +setup(environment)
        -_upload_sandbox_files(environment)
        +create_run_agent_commands(instruction) list
        +name() str
    }
    ClaudeCode <|-- ConfigurableClaude
    Codex <|-- ConfigurableCodex
    GeminiCli <|-- ConfigurableGemini

    note for ConfigurableClaude "Injects CLAUDE.md, .claude/skills/ into sandbox"
    note for ConfigurableCodex "Injects AGENTS.md, .agents/skills/ into sandbox"
    note for ConfigurableGemini "Injects GEMINI.md, .gemini/skills/ into sandbox\nAuto-injects OAuth creds from ~/.gemini/oauth_creds.json"
```

Harbor natively handles auth, MCP servers, model selection, and timeout for all agents. `ConfigurableClaude`, `ConfigurableCodex`, and `ConfigurableGemini` each add **one thing**: declarative file mapping from host to the sandbox via `sandbox_files` in `harbor_config.json`. `ConfigurableGemini` additionally handles OAuth credential injection and DNS resolution for cloud sandboxes. The agent type is auto-detected from the variant's instruction file (`CLAUDE.md` → Claude, `AGENTS.md` → Codex, `GEMINI.md` → Gemini).

---

## Agent variants

Each benchmark defines its **own set of variants** — there are no globally shared variants. A variant represents a specific agent configuration to be compared against other variants on the same set of tasks.

Each variant is a directory under `variants/<variant-name>/` containing:
- `variant.toml` — **required**, declares the agent type (`agent = "claude"`, `agent = "codex"`, or `agent = "gemini"`)
- `CLAUDE.md` — Claude Code instructions injected into `/app/CLAUDE.md` (for Claude variants)
- `AGENTS.md` — Codex instructions injected into `/app/AGENTS.md` (for Codex variants)
- `GEMINI.md` — Gemini CLI instructions injected into `/app/GEMINI.md` (for Gemini variants)
- `skills/` — Claude skill snapshots, each `skills/<name>/SKILL.md` injected into `/app/.claude/skills/<name>/SKILL.md` (optional)
- `agents_skills/` — Codex skill snapshots, each `agents_skills/<name>/` injected recursively into `/app/.agents/skills/<name>/` (optional)
- `gemini_skills/` — Gemini skill snapshots, each `gemini_skills/<name>/` injected recursively into `/app/.gemini/skills/<name>/` and `~/.gemini/skills/<name>/` (optional)
- `harbor_config.json` — agent import path + `sandbox_files` mapping (auto-generated from `variant.toml` if absent)
- `claude_config.json` — MCP server configuration, Claude only (optional)

Variants can differ along many axes: agent type, instruction specificity, skill combinations, tool access, constraints, prompting techniques. Cross-agent comparison (e.g. Claude vs Codex vs Gemini on the same tasks) is a key use case.

---

## Opik integration

```mermaid
flowchart LR
    subgraph Harbor_Run["During Harbor job"]
        OPIK_WRAP["track_harbor()\n(monkey-patches Harbor)"]
        TRACE["Automatic trace\nname: agent/trial\n+ spans per step\n+ token usage"]
    end

    subgraph Assessment_Upload["After assessment eval"]
        EVAL["evaluator.evaluate_job()"]
        SEARCH["search_traces()\nby name agent/trial"]
        FB["log_traces_feedback_scores()"]
    end

    OPIK_WRAP --> TRACE
    TRACE -.->|"trace_id"| SEARCH
    EVAL --> SEARCH
    SEARCH --> FB

    FB --> SCORES["Feedback scores:\narch_<dimension>\narch_total\nreward\nduration_sec"]
```

Two integration points:
1. **`track_harbor()`** — Opik's monkey-patch over Harbor. Automatically creates traces with agent steps, token usage, and duration
2. **`evaluate_job() --with-opik`** — finds the existing trace by name `agent_name/trial_name`, attaches feedback scores

---

## Orchestration — `nasde run`

```mermaid
sequenceDiagram
    participant User
    participant CLI as cli.py
    participant Runner as runner.py
    participant Harbor as Harbor Job (Python API)
    participant Eval as evaluator.py

    User->>CLI: nasde run --variant vanilla --harbor-env daytona
    CLI->>CLI: Load project config (nasde.toml)
    CLI->>Runner: run_benchmark(config, harbor_env="daytona")
    Runner->>Runner: Merge variant config + registry + CLI params
    Runner->>Runner: Set environment = {"type": "daytona"}

    Runner->>Harbor: JobConfig.model_validate(merged) → Job.run()
    Harbor-->>Runner: Results in jobs/timestamp/

    Runner->>Runner: unset CLAUDECODE
    Runner->>Eval: evaluate_job(job_dir, with_opik)
    Eval->>Eval: For each trial in job_dir
    Eval-->>Runner: assessment_eval.json + Opik feedback
```

The runner builds a **merged config** by combining:
- `variants/<name>/harbor_config.json` — agent definition (import path, sandbox_files)
- Task registry — discovered from `tasks/` directory
- CLI parameters — model, timeout, harbor_env, task filter

---

## Rubric calibration (`nasde calibrate`, ADR-010)

An LLM judge is an imperfect grader: how it reads the rubric
(`assessment_criteria.md`, `assessment_dimensions.json`) can diverge from human judgment. Calibration
closes the loop: publish trial diffs + scores as Pull/Merge Requests, let a human comment on the diff,
pull those comments back, and tune the rubric — then re-measure.

```mermaid
flowchart LR
    TRIAL["trial artifacts<br/>(workspace .git + assessment_eval_*.json)"]
    PUB["nasde calibrate publish"]
    SINK["sink repo (private)<br/>base/&lt;repo&gt;-&lt;sha&gt; (orphan, start state)<br/>calib/&lt;repo&gt;-&lt;sha&gt;/&lt;trial&gt; → PR"]
    HUMAN["human reviews diff<br/>comments inline"]
    PULL["nasde calibrate pull-comments"]
    SKILL["nasde-benchmark-calibration skill<br/>diagnose divergence → propose rubric edit"]
    RUBRIC["assessment_criteria.md"]

    TRIAL --> PUB --> SINK --> HUMAN --> PULL --> SKILL --> RUBRIC
    RUBRIC -.re-eval & re-publish.-> PUB
```

Two layers are deliberately separated (`git_platform_backends/`):

- **GIT** (`git_ops.py`) — `git push` / `ls-remote` via subprocess, platform-agnostic, not behind a
  Protocol. Seeds the orphan base branch (`git archive HEAD` from the trial workspace) once per
  `(repo, commit)`, and pushes each trial's feature branch (base + the agent's `changes.patch` applied
  as a real commit + a `.calibration/` directory). `.calibration/` bundles the reviewer's context:
  the task's `instruction.md` + `assessment_criteria.md` + `assessment_dimensions.json` (so the
  reviewer sees what was asked and the rubric the judge used), plus `assessment_eval_<N>.json`,
  `assessment_summary.json`, and `metrics.json`.
- **PLATFORM** (`GitPlatformBackend` Protocol, `github_cli.py` / `gitlab_cli.py`) — `repo_exists` /
  `find_open_pr_for_branch` / `create_pr` / `fetch_pr_comments` via the platform CLI (`gh` / `glab`),
  which holds the user's auth. The backend is auto-detected from the sink repo URL host
  (`detect.py`); `calibration_publisher.py` orchestrates publish/pull and renders the PR body from the
  dominant `AssessmentSummary` cluster. Idempotency is open-only (a closed round can be re-published).
  Repo creation is out of scope — the sink repo must exist.

## Artifacts, statistics and discriminators

Which file is written at which stage, which statistics it carries, and by which
**discriminators** (grouping keys) values are aggregated. A discriminator is a field
stamped on an artifact that decides which values may be averaged together: two values
with different discriminators are different measurements and are never mixed.

```mermaid
flowchart TB
    subgraph S1["1. Harbor trial: one agent run in the sandbox"]
        direction LR
        CFG["config.json<br/>agent.name (variant)<br/>agent.model_name<br/>agent.kwargs.reasoning_effort"]
        RES["result.json<br/>task_name, trial_name<br/>verifier reward, start and finish time"]
        TRAJ["agent/trajectory.json<br/>final_metrics: prompt, completion,<br/>cached and cache-write tokens"]
        WS["artifacts/workspace/<br/>final state of /app"]
        VER["verifier/reward.txt<br/>verifier/test-stdout.txt"]
    end

    subgraph S2["2. Judge evaluation: eval_repetitions times per trial, append-only"]
        direction LR
        DIFF["agent_changes.diff<br/>git diff HEAD + untracked files"]
        EVAL["assessment_eval_N.json, one per judge call<br/>score per dimension, total_score,<br/>normalized_score, precheck<br/>stamped: evaluator_model,<br/>dimensions_fingerprint, timestamp"]
    end

    subgraph S3["3. Trial summary: rebuilt from all evaluations after each round"]
        direction LR
        CLUSTER["groups, one per cluster<br/>n, dominant<br/>per dimension: mean, std, min, max<br/>normalized_score: mean, std, min, max"]
        ECON["economics, once per trial<br/>token_usage, cost_usd, pricing_as_of"]
        SUM["assessment_summary.json<br/>task_name, trial_name, agent_name,<br/>model_name, reasoning_effort,<br/>groups + economics"]
    end

    subgraph S4["4. Job views: after assessment"]
        direction LR
        TABLE["nasde run results table, console only<br/>trials, score mean and std across trials,<br/>tokens mean and std, cost mean and std"]
        OPIK["Opik trace of the trial, with --with-opik<br/>feedback scores: arch_DIM, arch_DIM_std,<br/>arch_total, arch_total_std, eval_n, reward"]
    end

    subgraph S5["5. On demand"]
        direction LR
        EXPORT["nasde results-export, DIR/JOB__TRIAL/<br/>metrics.json, assessment_eval_N.json,<br/>assessment_summary.json, trajectory.json,<br/>changes.patch, verifier_stdout.txt, reward.txt"]
        PRICES["DIR/pricing_used.json<br/>rate, as_of and layer per model"]
        CALIB["nasde calibrate publish<br/>one PR per trial: agent patch +<br/>.calibration/ with rubric and assessments"]
    end

    PRICING[("pricing.toml<br/>project, user, bundled layers")]

    WS --> DIFF
    WS --> EVAL
    DIFF --> EVAL
    RES -->|"task_name, trial_name, reward"| EVAL
    CFG -->|"agent_name"| EVAL
    EVAL ==>|"cluster by<br/>(evaluator_model, dimensions_fingerprint)"| CLUSTER
    CLUSTER --> SUM
    TRAJ --> ECON
    PRICING -->|"rate looked up by model_name"| ECON
    CFG -->|"model_name, reasoning_effort"| SUM
    ECON --> SUM
    SUM ==>|"group by<br/>(agent_name, model_name, reasoning_effort)<br/>score = dominant cluster mean"| TABLE
    SUM -->|"dominant cluster only"| OPIK
    SUM -->|"one directory per (job, trial)"| EXPORT
    PRICING -->|"per model_name used"| PRICES
    SUM -->|"base branch per (repo, commit)<br/>feature branch per trial"| CALIB
```

Thick arrows are the two places where values are averaged.

| Level | One unit is | Discriminator | Where it comes from | Statistics at this level |
|---|---|---|---|---|
| Evaluation | one judge call | `evaluator_model`, `dimensions_fingerprint`, `timestamp` | `[evaluation] model` as written; first 12 hex chars of the sha256 of the normalized dimensions JSON | raw scores, no aggregation |
| Cluster | evaluations of one trial that share a judge and a rubric | `(evaluator_model, dimensions_fingerprint)` | the stamps on `assessment_eval_N.json` | `n`, mean, sample std, min, max per dimension and for `normalized_score`; `dominant` = largest cluster, newest on a tie |
| Trial | one agent run | `task_name`, `trial_name`, `agent_name`, `model_name`, `reasoning_effort` | `result.json` and `config.json`; `reasoning_effort` is `""` when the run set no override | token usage and cost, computed once per trial, not per evaluation |
| Run summary | all trials of one job with the same configuration | `(agent_name, model_name, reasoning_effort)` | `assessment_summary.json` of every trial in the job | trial count; mean and sample std across trials of score, tokens and cost |
| Export | one trial | `(job, trial)` directory; `model_name` in `pricing_used.json` | job and trial directory names | `metrics.json`: dominant cluster score, its std and `n`, economics |
| Calibration | one trial | base branch `(repo, commit)`, feature branch per trial | the trial workspace's git repo | none, the PR body shows the dominant cluster |

What is **not** a discriminator, and so gets pooled:

- `task_name` in the run summary: the table averages a configuration over every task in the job.
- The judge backend (`[evaluation] backend`): only the judge model name is stamped, so two
  backends serving the same model name land in one cluster. Do not mix judge backends
  within one job.
- The job: clusters are per trial directory, so re-running `nasde eval` on a job adds
  evaluations to the existing clusters when the judge model and rubric are unchanged.

Quality-versus-cost comparison across configurations (the Pareto front in the
`nasde-benchmark-runner` skill) uses the same `(agent_name, model_name, reasoning_effort)`
key as the run summary.

### Trial result structure

```
jobs/<job-name>/
└── <trial-name>/
    ├── result.json                  # Harbor: task, reward, timings
    ├── config.json                  # Harbor: agent config used for this trial
    ├── agent/
    │   └── trajectory.json          # ATIF: agent steps, tool calls, tokens
    ├── artifacts/
    │   └── workspace/               # Modified files from /app/
    ├── verifier/
    │   ├── reward.txt               # 0 or 1 from tests/test.sh
    │   └── test-stdout.txt
    ├── agent_changes.diff           # nasde: agent diff given to the judge
    ├── assessment_eval_1.json       # nasde: one file per judge call, never overwritten
    ├── assessment_eval_2.json
    ├── assessment_eval_3.json
    └── assessment_summary.json      # nasde: per-cluster aggregates + economics
```

---

## Package structure

```
src/nasde_toolkit/
  cli.py                   # Typer CLI (init, run, eval + harbor/opik pass-through)
  config.py                # nasde.toml + task.toml parsing into dataclasses
  runner.py                # Harbor Python API — variant resolution, config merging, Job execution
  evaluator.py             # Post-hoc assessment — builds the prompt, delegates to a pluggable subprocess backend
  evaluator_backends/
    protocol.py            # EvaluatorBackend Protocol + factory
    claude_subprocess.py   # `claude -p --output-format json` backend (default)
    codex_subprocess.py    # `codex exec --json --quiet --full-auto` backend
  docker.py                # Docker environment helpers
  scaffold/                # Project scaffolding templates
  agents/
    configurable_claude.py # Harbor-compatible Claude Code agent with sandbox file injection
    configurable_codex.py  # Harbor-compatible Codex agent with sandbox file injection
    configurable_gemini.py # Harbor-compatible Gemini CLI agent with sandbox file injection + OAuth
```
