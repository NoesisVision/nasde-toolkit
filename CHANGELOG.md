# Changelog

All notable changes to **nasde-toolkit** are documented in this file.

The format is based on [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning 2.0.0](https://semver.org/spec/v2.0.0.html).

See [docs/RELEASING.md](docs/RELEASING.md) for the release procedure.

## [Unreleased]

### Added
- **Cursor support (agent + judge).** Variants can run the Cursor Agent CLI
  (`cursor-agent`, now part of Grok Build; the `grok` CLI is not used) with
  `agent = "cursor"` and a prefixed model (`model = "cursor/composer-2.5"`);
  instructions come from `AGENTS.md`, skills from `cursor_skills/` (native
  `~/.cursor/skills`), effort from `reasoning_effort` (keep `model` as the
  base slug; nasde passes `cursor-agent` the suffixed slug it lists, e.g.
  `claude-opus-5-5-high`; `composer-2.5` has no effort variants and rejects
  effort at run time). Auth is `CURSOR_API_KEY` or `GROK_BUILD_API_KEY`
  (`source scripts/export_cursor_api_key.sh`). `[evaluation] backend =
  "cursor"` (or `--eval-backend cursor`) runs the judge read-only via
  `cursor-agent -p --mode ask`. Cursor agent steps reach Opik with a correct
  trace token/cost total: `cursor-agent` 2026.12.10 sends no per-call usage,
  so the run totals sit on the last agent step (others zero); per-call
  usage, if the CLI adds it, is used instead. Bundled prices for
  `cursor/composer-2.5`, `cursor/claude-opus-5-5` and
  `cursor/claude-sonnet-5-5` (list rates, no Teams/Enterprise Grok Build
  Token Rate); other `cursor/*` models fall back to Harbor's estimate. Every
  trial's economics gain `cost_source`. The run summary marks
  Harbor-estimated costs with `*`. See ADR-015. ([#18-krz])
- Bundled prices for `claude-fable-5-2` ($8/$40 per 1M tokens; cache read
  $0.20 = 0.025x input), `gpt-6.2-astra` ($8/$40), `gpt-6.2-sol` ($2/$10),
  `gpt-6.1-terra` ($1/$5) and `gpt-5.4-nano` ($0.20/$1.25). Every existing
  entry was re-verified against the official pricing pages on 2026-11-27
  (rates unchanged, `as_of` moved to that date). ([#97])
- Docs site: [Reading Your Results](https://noesisvision.github.io/nasde-toolkit/getting-started/reading-results/)
  shows the trial directory layout and which scores are averaged together at
  each level (reviewer pass, trial, run summary), including what is pooled
  across tasks. ([#102])

### Changed
- **Harbor 0.24 → 0.27.** No change to `nasde.toml`, `variant.toml`, the
  benchmark layout or trial artifacts; native skill injection (ADR-012),
  `reasoning_effort` and the agent kwargs nasde passes keep working. ([#97])
- **Bundled Codex examples run on `gpt-6.1-sol`.** Every Codex variant in the
  examples moves from `gpt-5.4` (no longer offered to ChatGPT-plan accounts) to
  OpenAI's current coding workhorse; the authoring skills list the current
  model line-up and point to `~/.codex/models_cache.json` for what your account
  can run. ([#90])
- **Bundled examples run on Claude 5.5.** Every Claude variant in
  `examples/ddd-architectural-challenges`, `examples/refactoring-skill` and
  `examples/nasde-dev-skill` uses `claude-sonnet-5-5`, and their reviewer is
  `claude-opus-5-5`, matching the toolkit defaults. The dogfooding workflow
  default, the `nasde-benchmark-runner` skill and the pricing-override docs
  follow suit. Published experiment results keep the models they were run on
  (recorded per trial); tag `v0.7.0` holds the previous example setup. ([#89])
- **Harbor 0.19 → 0.24 and Opik 2.0 → 2.2.** No change to `nasde.toml`,
  `variant.toml`, the benchmark layout or trial artifacts. Harbor 0.20–0.24
  rework the installed-agent internals (options model, ACP mode) but keep every
  contract nasde relies on: `config.agent.skills` native skill injection
  (ADR-012), Codex `CODEX_FORCE_AUTH_JSON` OAuth opt-in, task `mcp_servers`,
  trajectory `final_metrics`, and the `reasoning_effort` agent kwarg. Opik's
  Harbor integration is unchanged apart from a once-per-process usage event
  sent when `--with-opik` calls `track_harbor`; the ADR-006 token-usage patch
  is still required. The Claude/Codex/Gemini agents declare their
  `sandbox_files` kwarg on Harbor's `options_model`, which the 0.20+ job
  preflight validates with unknown kwargs forbidden. ([#88])
- The `nasde run` cost table labels each row with the agent family
  (`claude: vanilla / opus-5-5`, `cursor: vanilla / claude-opus-5-5`), read
  from the trial's agent import path, so the same model run through two
  agent CLIs is easy to tell apart. Grouping is unchanged. ([#18-krz])

### Fixed
- `--with-opik` records one span per agent step. Each step was emitted twice,
  which doubled the token totals Opik shows for Codex runs; nasde's own
  `assessment_summary.json` / `metrics.json` economics were not affected.
  ([#88])
- Claude, Codex and Gemini agents create the parent dir of each
  `sandbox_files` target with a POSIX path and a quoted `mkdir`, so a
  Windows host no longer creates `\app\...` in the Linux container and a
  target path with spaces lands in the right dir. ([#18-krz])
- `nasde eval` loads the project's `.env` (project dir or its parent), as
  `nasde run` already does, so a judge key (e.g. `CURSOR_API_KEY`) or Opik
  credentials kept there also work for a standalone re-evaluation.
  ([#18-krz])
- The Cursor judge can call the tools of its `[evaluation] mcp_config`
  servers. Headless `cursor-agent` rejected every MCP tool call no permission
  rule allowed, so the evaluation ran without them; nasde now also writes a
  `.cursor/cli.json` allow rule (`Mcp(<name>:*)`) per staged server in the
  judge's temp dir. ([#18-krz])
- A Cursor agent no longer lists each `[[skill]]` / `[nasde.plugin]` skill
  twice. `cursor-agent` 2026.12.14 reads the workspace `.claude/skills` by
  default, so for Cursor these skills now go only to `~/.cursor/skills`, not
  also to `/app/.claude/skills/`. ([#18-krz])
- A Cursor agent trial no longer sees the plugins of the account behind
  `CURSOR_API_KEY` (their skills, MCP servers and hooks; a live trial listed
  about 70 such skills, e.g. Notion, Slack, superpowers). `cursor-agent` has
  no switch for this, so before starting `cursor-agent` nasde puts an empty
  file at its two plugin download paths (`~/.cursor/plugins/cache` and
  `marketplaces`), as the user that runs the agent. Nothing is deleted: if
  either path already holds data the trial stops with an error. Account
  plugins are excluded; workspace skills still load (Cursor's built-ins, the
  variant's skills and skills checked into the task repository). The default
  install follows the latest `cursor-agent` release; for reproducible runs,
  pin the CLI in the image and set `skip_install`. ([#18-krz])

### Security
- Pinned `aiohttp>=3.14.4`, `certifi>=2026.10.18`, `filelock>=4.2.1`,
  `opentelemetry-api>=1.45.1`, `oauthlib>=4.0.1` and `wcmatch>=11.2`
  (all transitive) for the November-2026 advisory batch, incl.
  CVE-2026-111063..111066, CVE-2026-112907..112940, CVE-2026-114603,
  CVE-2026-49272 and CVE-2026-132276. ([#91], [#97])
- Raised the `filelock` floor to `>=4.3.0` and pinned `semver>=3.1.3` (both
  transitive via Harbor) for the December-2026 advisory batch:
  CVE-2026-144333..144405 (filelock <4.3.0) and CVE-2026-140095
  (semver <3.1.3). ([#101])
- `pip-audit` temporarily ignores four orjson advisories (PYSEC-2026-4403..4406 /
  CVE-2026-111182, CVE-2026-111186, CVE-2026-111189, CVE-2026-120506). They are
  real, but orjson 3.13.0 is the latest release and no fix exists yet; orjson
  enters only transitively via `opik`, which serializes trace data nasde builds
  itself. Remove the ignores and raise the floor once orjson ships a fix.
  ([#20-krz])

## [0.7.0] — 2026-10-15

### Added
- Bundled prices for `claude-opus-5-5` ($4/$20 per 1M tokens) and
  `claude-sonnet-5-5` ($2/$10), verified against the Anthropic pricing page on
  2026-10-14. **Both bill cache reads at 0.05x base input** ($0.20 and $0.10),
  a second published exception after Fable 5.1's 0.025x — guarded by a test so
  a later "consistency fix" to 0.1x cannot land silently. Every pre-existing
  rate re-verified and unchanged; `as_of` refreshed across the Claude entries.
  ([#85])
- Bundled prices for the still-available Claude legacy models
  `claude-opus-4-7` (the judge default before this release), `claude-opus-4-6`,
  `claude-opus-4-5`, `claude-sonnet-4-5` and `claude-haiku-4-5`, and for the
  OpenAI `gpt-5.6-sol` / `-terra` / `-luna`, `gpt-6-astra`, `gpt-6.1-sol`,
  `gpt-6-sol`, `gpt-6-luna`, `gpt-5.4-mini` and `gpt-5.3-codex` — so a trial on
  any of them gets a `cost_usd` instead of `null`. The GPT-5.6 / GPT-6 families
  bill cache writes (1.25x input), which is now a live cost input for them.
  OpenAI rates are the ≤272K-context tier. ([#85])

### Changed
- **Default models moved to the current Claude generation.** The reviewer
  (judge) default is now `claude-opus-5-5` (was `claude-opus-4-7`), and
  `nasde init` scaffolds `[evaluation] model = "claude-opus-5-5"` and a
  `claude-sonnet-5-5` vanilla variant (was `claude-sonnet-4-6` for both).
  Projects that set `[evaluation] model` explicitly are unaffected. If yours
  relies on the default, new evaluations land in a separate
  `(evaluator_model, dimensions_fingerprint)` cluster and are never averaged
  with older `claude-opus-4-7` scores — pin `model = "claude-opus-4-7"` to keep
  comparing against them. A test now guards that every scaffolded default has a
  bundled price. ([#86])
- README shows a real cost-vs-quality result from the bundled DDD example and
  states what data leaves your machine. ([#86])
- `claude-haiku-5-5` is explicitly **unsupported**: it is the only current
  Claude model with tiered pricing (≤100K vs >100K prompts), which `ModelPrice`
  cannot express, so a trial on it reports `cost_usd = null` with a warning
  instead of a figure that would understate cost ~5x at our prompt sizes.
  ([#85])

### Security
- **Pinned `pyjwt>=2.15.0`, `urllib3>=2.8.0`, `anyio>=4.14.2`, `multidict>=6.9.1`,
  `fsspec>=2026.6.0`, `litellm>=1.88.6` and `oauthlib>=4.0.0`** (all transitive)
  to address 23 advisories, chiefly the October-2026 pyjwt batch
  (PYSEC-2026-4140..4152, PYSEC-2026-4183) and PYSEC-2026-4175..4177 (urllib3).
  Resolution also pulls `boto3`/`botocore` into the tree via litellm 1.105. ([#84])

## [0.6.0] — 2026-09-11

### Added
- Bundled prices for `claude-fable-5-1` ($10/$50 per 1M tokens; cache read
  $0.25 = 0.025x input, unlike the 0.1x of other Claude models),
  `claude-sonnet-5` ($2/$10) and `claude-opus-5` ($5/$25), verified against the
  Anthropic pricing page on 2026-09-04. Trials on these models get `cost_usd`
  out of the box. ([#77], [#78], [#80])
- The judge now reviews the agent's actual diff first: the evaluator writes it
  to `<trial>/agent_changes.diff` and hands it to the judge, so scores are
  grounded in what changed rather than in the agent's own narrative. ([#75])
- Per-task `assessment_dimensions.json`: a task can override the benchmark-wide
  dimensions. Different rubrics get different fingerprints and are never
  averaged together. ([#75])
- Optional task-level `precheck.sh`: deterministic host-side checks whose JSON
  output is given to the judge as ground facts and recorded in every
  evaluation. A `normalized_score_cap` in that output enforces a hard ceiling
  for mechanically disqualified trials; the uncapped score is kept alongside.
  ([#75])
- `nasde eval --eval-model` / `--eval-backend` swap the judge for one run
  without editing `nasde.toml`, for judge-model comparison matrices.
  `nasde calibrate publish` now bundles the per-task dimensions and
  `ground_truth_decisions.json` for reviewers. ([#75])

### Changed
- Cost is now cache-aware ([ADR-014](docs/adr/014-cache-aware-cost.md)):
  `cost_usd` bills cache reads and writes at their per-model rates, matching the
  real API bill instead of a ~4x overestimate. `token_usage` gains
  `cache_write_tokens`; a model without cache rates falls back to the full input
  rate, never a silent discount. Historical exports need a one-shot backfill to
  reprice.
- Harbor bumped from 0.13 to 0.19 ([#76]): unlocks ~10 new built-in Harbor
  agents and git-referenced agent skills (`org/name@ref`), with a smaller
  dependency tree. Nothing changes in nasde's config or CLI.
- NASDE branding applied to the README and the documentation website. ([#73])

### Fixed
- Fresh installs (`uv tool install`, `pip install`) could fail with
  `ModuleNotFoundError: No module named 'typer._click'`; the `typer` floor is
  raised to `>=0.26`. ([#82])
- Quality Gate no longer shows a spurious red ✗ on `main` after a release.
  ([#74])

### Security
- Pinned `aiohttp>=3.14.3`, `cryptography>=50.0.0` and `h2>=4.4.1` (transitive)
  for PYSEC-2026-3545/3546/3547, PYSEC-2026-3552 and PYSEC-2026-3628. ([#81])

## [0.5.0] — 2026-06-24

### Added
- **Convention-based layered price overrides ([ADR-013](docs/adr/013-layered-pricing-override.md)).** Model prices
  are now overridable after install without touching the wheel: drop a
  `pricing.toml` in your project root or at `~/.nasde/pricing.toml` and it is
  auto-detected — no config key, mirroring `assessment_dimensions.json`. The three
  layers merge **project > user > bundled**, per-model whole-entry (an override
  lists only the models it changes/adds; omitted fields take their defaults, never
  inherited from a lower layer — so `as_of`/`source` can't leak onto a new rate).
  Both write paths thread `project_dir`, so a trial reports the same `cost_usd` in
  the run summary and a later export. New `nasde pricing show [--show-source]`
  prints the effective merged catalog with the layer each rate came from; the
  `nasde run` summary prints a "Pricing used" table for the models in the run; and
  `nasde results-export` writes a `pricing_used.json` (effective rate + layer per
  priced model) for self-contained cost audit. `ModelPrice` is now frozen
  (immutable rate, safe to share via the bundled cache). Malformed override files
  fail fast with a clear message naming the file and cause (e.g. a decimal comma);
  a model-name typo is caught via `--show-source` (the real model shows `bundled`,
  not `project`). `nasde init` scaffolds a commented `pricing.toml.example`. ([#71])
- **Token & cost metrics ([ADR-011](docs/adr/011-token-cost-metrics.md)).** Every trial now carries token usage
  and USD cost, derived from the agent's `agent/trajectory.json`
  `final_metrics` and a versioned price catalog (`pricing.toml`). **Cost is computed
  "as if every run were the first"** — the full prompt volume (cache included) at the
  full input rate, no cache discount, with Codex reasoning tokens folded into output —
  so cost is deterministic and independent of run order / cache TTL. A single extractor
  (`token_metrics.py`) feeds both write paths: `assessment_summary.json` (run) and
  `metrics.json` (export). The `nasde run` summary prints a per-`(agent, model, effort)`
  table (trials, score, tokens, $cost) plus the job path and an export hint; raw
  cost/token columns carry an inter-trial `±std` when the group has 2+ trials (n=1 →
  bare value). Model comparison is a **Pareto front** (quality vs cost, quality vs
  tokens), not a single ratio — that methodology lives in the `nasde-benchmark-runner`
  skill. Unpriced models keep token metrics with `cost_usd = null` + a warning;
  missing/legacy trajectories leave economics null — never a crash. Prices live in a
  bundled, versioned `pricing.toml` (each model stamped with `as_of` + `source`);
  confirm rates before quoting dollar figures. The summary never reports a mean bare:
  the `nasde run` table shows `Score` as `mean ±std` across trials (agent noise, sample
  n−1; single trial reads `mean (n=1)`), and `metrics.json` carries the per-trial
  judge-noise stats (`score`, `score_eval_std`, `score_eval_n`, `single_eval`). Two
  noise sources kept separate — between-trial (table) vs between-eval (metrics).
  Bootstrap/Bayesian significance stays an offline step.
- **Reasoning-effort control + per-trial stamping ([ADR-011](docs/adr/011-token-cost-metrics.md)).** New optional
  `variant.toml` field `reasoning_effort` and `nasde run --effort` flag set how hard
  the model thinks — previously nasde inherited Harbor's per-family default, and those
  defaults are *unequal* (Codex `high` is its max of 3 levels; Claude `high` is 3/5,
  with `xhigh`/`max` above), so default-vs-default compared different thinking budgets.
  Priority: `--effort` > `variant.toml reasoning_effort` > unset (Harbor family
  default). The value is **not** validated locally — it is passed straight to Harbor
  (the source of truth; Claude/Gemini reject unknown levels themselves, Codex is
  free-form), so a stale built-in scale list can't wrongly block a newly-valid level.
  The effort is threaded to Harbor via the agent's `reasoning_effort` kwarg and
  **stamped onto each trial** (`reasoning_effort` in `assessment_summary.json` and
  `metrics.json`, read back from the trial's Harbor `config.json`; `""` when no override
  was set — only explicit overrides are recorded). Run-summary economics now group by
  `(agent, model, reasoning_effort)` — a different effort is a different configuration,
  never averaged together.
- **Rubric calibration via PR/MR review (`nasde calibrate`, [ADR-010](docs/adr/010-git-platform-integration.md)).** Close the
  loop between the LLM-as-a-Judge and a human reviewer. `nasde calibrate publish`
  pushes each trial as a Pull/Merge Request to a private sink repo: an orphan base
  branch `base/<repo>-<sha>` holds the agent's start-state codebase (seeded once
  per `(repo, commit)`; git deduplicates shared blobs across bases), the feature
  branch carries the agent's diff applied as a real commit (so the PR diff is
  exactly the agent's work), and the description renders the dominant evaluator
  cluster's per-dimension `mean ± std`. A `.calibration/` directory on the branch
  ships the reviewer's context — the task's `instruction.md`, the
  `assessment_criteria.md` + `assessment_dimensions.json` the judge scored against,
  every `assessment_eval_<N>.json`, and `metrics.json` — so a reviewer can judge
  whether a score is fair without leaving the PR. `nasde calibrate pull-comments
  [--json]` fetches the human's review comments (issue-level + inline) back,
  normalized across platforms. Idempotent on **open** PRs/MRs (a closed calibration
  round can be re-published as a fresh round) and throttled.
  Platform (GitHub `gh` / GitLab `glab`) is **auto-detected from the sink repo URL**
  via pluggable CLI backends behind a `GitPlatformBackend` Protocol; repo creation
  is out of scope (the sink repo must already exist). Configured via `[calibration]`
  in `nasde.toml`. Ships the `nasde-benchmark-calibration` authoring skill that
  orchestrates the publish → review → pull-comments → propose-rubric-edit loop. ([#59])
- **Variant task-scoping: `tasks` array in `variant.toml`.** A variant may declare
  `tasks = [...]` to restrict it to specific tasks — use it for a repo-specific
  variant (e.g. a skill tuned to one repo's conventions) so it never runs against
  the wrong codebase. With `--all-variants` a scoped variant runs only against its
  declared tasks (others SKIPPED); with a single `--variant`, requesting a task
  outside its scope aborts with a clear error. The scope wins over an explicit
  `--tasks` filter. Absent/empty → unscoped (the default). ([#54])
- **`nasde results-export` + repeated-evaluation accumulation.** `nasde
  results-export PATHS... --to DIR` copies the analytic essence of trial artifacts
  (metrics, all `assessment_eval_*.json`, summary, trajectory, code patch, verifier
  output) out of the gitignored `jobs/` tree into a flat per-trial layout on any
  plain path (iCloud/Dropbox/a git repo — no cloud SDK); re-export merges in newly
  added evals. Because the judge is non-deterministic, each trial is now evaluated
  `eval_repetitions` times (default 3; `[evaluation] eval_repetitions`, or
  `--eval-repetitions`), written **append-only** as `assessment_eval_<N>.json`
  (never clobbered), with a derived `assessment_summary.json` holding per-cluster
  mean/std aggregates — averaged only within one `(evaluator_model,
  dimensions_fingerprint)` cluster, so a different judge model or a changed rubric
  is never mixed in. Legacy single-eval jobs are normalized by the hidden
  `nasde migrate-evals`. ([#57])

### Removed
- **Scalar efficiency metrics `token_efficiency` / `cost_efficiency` ([ADR-011](docs/adr/011-token-cost-metrics.md)).**
  Dropped from `assessment_summary.json`, `metrics.json`, and the `nasde run` console
  table (the `score/$` / `score/MTok` columns). A `normalized_score / denominator`
  ratio has an arbitrary zero (score 0 = an empty, unreachable rubric), so the model
  ranking is not invariant to a baseline shift — the same data re-orders the "winner"
  depending on where the zero sits. Replaced by a **Pareto-front** comparison (quality
  vs cost, quality vs tokens) in the `nasde-benchmark-runner` skill, which is
  shift-invariant and keeps the full 2D picture. The raw signals (`token_usage`,
  `cost_usd`, `pricing_as_of`, score) stay and are the source of truth.

### Changed
- **Docs migrated to a Starlight site + rebranded `NASDE` → `Nasde`.** The README
  long-form docs now live in an Astro/Starlight site under `website/`, deployed to
  GitHub Pages; the README is a landing page. Prose uses the word-form **Nasde**
  rather than the all-caps acronym. ([#64], [#69])
- **Bump Harbor `0.6` → `0.13`.** Pulls 6 minor releases of upstream fixes and
  features (incl. network-policy config). A full API audit (diffing the 0.13.0
  wheel against 0.6.4 for every symbol nasde uses — `Job`/`JobConfig`,
  `ClaudeCode`/`Codex`/`GeminiCli`, `BaseEnvironment.exec/upload_file`,
  `MCPServerConfig`, the `Step` trajectory model) found **no breaking changes**
  to our surface. The dependency is now declared as
  `harbor[daytona,modal,e2b,runloop,gke]` rather than `harbor[cloud]`: since 0.8
  the `[cloud]` extra pulls the `novita` provider, which pins the pre-release
  `novita-sandbox==2.0.0a3` (no stable 2.x) and makes `uv lock` unsolvable. We
  declare only the providers nasde documents. Floors raised to match Harbor 0.13:
  `typer>=0.16`, `litellm>=1.83.14`; `rich` capped `<16`. The Opik deferred-metrics
  monkeypatch (ADR-006) is retained — opik 2.0.55 still reads `Step.metrics` only
  at construction, so the token-usage bug persists. ([#56])
- **Evaluator default `max_turns` raised 30 → 60.** Avoids `error_max_turns` on
  large/complex workspaces (e.g. DDD refactors). Override via `[evaluation]
  max_turns` in `nasde.toml`. ([#54])

### Fixed
- **`nasde run` cost table resolves its own job dir from config, not the
  globally-newest one.** With parallel runs, the summary previously picked the
  newest `jobs/` directory by name — which could be a *different, concurrent*
  run — and so showed the wrong (or an empty) cost table. The job dir is now
  resolved from the run's own merged config. ([#62])
- **`[[skill]]` by-reference and `[nasde.plugin]` skills now register natively for Codex/Gemini ([ADR-012](docs/adr/012-native-codex-gemini-skill-injection.md)).**
  PR #65 fixed the *snapshot* path (`agents_skills/`, `gemini_skills/`) but left
  the two other ways a skill reaches an agent — `[[skill]]` by-reference in
  `variant.toml` and a `[nasde.plugin]`'s own `skills/` — still hardcoding
  `/app/.claude/skills/` via `stage_skill_dir`. Correct for Claude (cwd discovery
  root), but for a **Codex/Gemini** variant the skill landed where the CLI never
  scans, so it was never natively registered (the same silent "skill-as-document"
  failure). Both paths now resolve to skill *directories*
  (`collect_referenced_skill_dirs` / `collect_plugin_skill_dirs`) routed through
  Harbor's native `config.agent.skills` for Codex/Gemini, unioned with the
  snapshot dirs under one `_nasde_derived_skills` marker (stale-drop +
  hand-authored preservation work across both sources); Claude keeps its
  unchanged `sandbox_files` path. The frontmatter warning now also fires on this
  path, and a new warning flags two derived skill dirs sharing a basename (Harbor
  registers only the last). New example variants `codex-nasde-dev-with-arch` and
  `gemini-nasde-dev-with-arch` exercise `[[skill]]` by-reference on a non-Claude
  agent. ([#67])
- **Codex/Gemini skills are now natively registered ([ADR-012](docs/adr/012-native-codex-gemini-skill-injection.md)).**
  Codex and Gemini auto-discover skills only from a HOME-scoped directory
  (`$HOME/.agents/skills`, `~/.gemini/skills`), never from a `.agents/skills` /
  `.gemini/skills` dir in the agent's `/app` cwd. nasde used to upload
  `agents_skills/<name>/` and `gemini_skills/<name>/` into the cwd path via
  `sandbox_files`, so the CLI **never registered the skill as a native
  mechanism** — the agent only found the file by reading it by hand, silently
  turning a "skill (native)" benchmark treatment into "skill-as-a-document".
  Skills now route through **Harbor's native `config.agent.skills`** list, which
  uploads each skill dir to the container's `skills_dir` and lets the agent's own
  `_build_register_skills_command` copy it into the correct HOME-scoped location
  *inside* `run()` (the only point with the right timing). The harbor_config
  `skills` list is regenerated each run (tracked via `_nasde_derived_skills`) and
  preserves hand-authored entries. Claude's skill path is unchanged (its cwd
  `.claude/skills/` **is** a discovery root). nasde now also warns when a
  `SKILL.md` does not open with a `---` frontmatter line — Codex's loader rejects
  it (`missing YAML frontmatter delimited by ---`) and silently skips the skill;
  a leading provenance comment is the usual culprit. Skill×model results for
  Codex/Gemini collected before this fix are invalid and must be re-run. ([#65])
- **Codex ChatGPT OAuth in the sandbox (harbor 0.13 regression).** Harbor 0.13's
  Codex agent changed auth to *default to `OPENAI_API_KEY`*, uploading the OAuth
  `~/.codex/auth.json` only when `CODEX_AUTH_JSON_PATH` or `CODEX_FORCE_AUTH_JSON`
  is set. Without an API key it wrote an **empty** key into the sandbox, failing
  every Codex run with `Incorrect API key provided: ''` on
  `wss://api.openai.com/v1/responses`. `_ensure_auth` now opts into OAuth
  automatically: when no `OPENAI_API_KEY`/`CODEX_API_KEY` is set but
  `~/.codex/auth.json` exists, it sets `CODEX_FORCE_AUTH_JSON=true` (respecting a
  user-set `CODEX_AUTH_JSON_PATH`/`CODEX_FORCE_AUTH_JSON`). Subscription auth for
  Codex agents works out of the box again. ([#61])
- **Bump `starlette` 1.0.0 → 1.1.0** (PYSEC-2026-161; transitive via
  harbor/fastapi/mcp). ([#54])

### Security
- **Pin transitive deps for the June-2026 CVE batch.** `pip-audit` flagged 13
  advisories across 5 transitive packages (published after the last green main
  run): `aiohttp>=3.14.1` (CVE-2026-54273..54280), `cryptography>=48.0.1`
  (GHSA-537c-gmf6-5ccf), `python-multipart>=0.0.31` (CVE-2026-53540),
  `pydantic-settings>=2.14.2` (GHSA-4xgf-cpjx-pc3j), and `starlette>=1.3.1`
  (CVE-2026-54282 / CVE-2026-54283). Floors added in `pyproject.toml`; the CVE
  audit gate is green again. ([#70])

## [0.4.0] — 2026-05-21

### Added
- **`[nasde.plugin]` in `task.toml` — ship a local Claude Code plugin into the
  sandbox with one declaration.** Mirrors `[nasde.source]`: stages the plugin
  directory (at an optional `ref`, via a temporary git worktree) into the Docker
  build context, generates/augments the Dockerfile to `COPY` it to `install_root`
  and run an optional build command, registers the plugin's own `skills/` for the
  agent (whole skill dir, including `references/`), and auto-wires the plugin's
  MCP server (from its `.mcp.json`) into the task — with the env a
  baked-not-installed plugin needs. Composes with `[nasde.source]` and with a
  hand-written `environment/Dockerfile`. Removes the frozen-plugin-snapshot
  workaround. See [ADR-009](docs/adr/009-plugin-and-skill-by-reference.md). ([#51])
- **Skill-by-reference: `[[skill]]` array in `variant.toml`.** Reference a skill
  from a source path (optional `ref`) instead of copying it into
  `variants/<v>/skills/`. The whole skill directory (including `references/`) is
  staged into the sandbox. Shares the plugin's skill-registration machinery.
  See [ADR-009](docs/adr/009-plugin-and-skill-by-reference.md). ([#51])

### Fixed
- **`variants/<v>/skills/<name>/` now carries `references/` and sibling files**,
  not just `SKILL.md`. Previously only `SKILL.md` was injected, silently breaking
  skills that read `references/*.md` at runtime. Backward compatible — the
  copy-into-`variants/` path keeps working, now correctly.
  See [ADR-009](docs/adr/009-plugin-and-skill-by-reference.md). ([#51])

### Security
- **Pinned `idna>=3.15` and `urllib3>=2.7.0`** (transitive via harbor/opik/supabase)
  to address CVE-2026-45409 (idna) and CVE-2026-44431 / CVE-2026-44432 (urllib3). ([#51])

### CI
- **`pip-audit` now ignores the disputed pyjwt advisory PYSEC-2025-183 / CVE-2025-45768.**
  Upstream rejects the classification — alleged weak-key behavior is the calling
  application's responsibility, and pyjwt 2.12.1 has no fix release. pyjwt enters
  our tree only transitively via `harbor → supabase-auth / mcp`, so we cannot
  upgrade past it. `pip-audit --strict` still hard-fails on every other CVE. ([#52])

### Post-review hardening (ADR-009)

Following multi-agent code review, nine refinements:

- **`_strip_mcp_block` / `_strip_existing_plugin_stage`**: refuse to rewrite when only the BEGIN sentinel is present (END hand-deleted). Previously `str.partition` would silently truncate every section below BEGIN — `task.toml`'s `[verifier]`/`[agent]`/etc., or Dockerfile instructions after the plugin stage. Now raises with an actionable message.
- **`_resolve_plugin_source`**: the `.claude-plugin/plugin.json` manifest check now runs against the *resolved* path (worktree-at-ref when `ref` is set), not the working tree. This restores the documented `ref` semantics — pin to a historical commit even when the working tree is mid-refactor.
- **`[nasde.plugin]` + remote `[nasde.source]`**: previously crashed with `FileNotFoundError` because remote source generates no `docker-compose.yaml`. Now `_plugin_build_context_dir` falls back to `environment/` when no compose exists.
- **`_build_mcp_servers` (renamed)**: wires *all* servers declared in `.mcp.json`, not just the first. Also honors per-server `env` field from `.mcp.json`. Precedence: nasde defaults → plugin's `.mcp.json` env → `[nasde.plugin].env` overrides.
- **Shell quoting for `install_root`**: `shlex.quote` in the `RUN cd … && build` line and the MCP wrapper; JSON-array form for `COPY`. Safe for install_roots with whitespace or shell-special characters.
- **`stage_skill_dir` filters junk**: `.DS_Store`, `Thumbs.db`, `.git/`, `__pycache__/`, `.venv/`, `*.pyc`, vim/emacs swap and backup files (`*.swp`, `*~`, `*.bak`) skipped. Mirrors the ignore list `docker._stage_plugin_tree` already uses for plugin staging. Live developer skill dirs referenced via `[[skill]]` no longer leak workstation state.
- **`_refresh_sandbox_files`**: rebuilds `sandbox_files` from scratch every run, using a tracked `_nasde_derived_keys` list on each agent so hand-written entries are preserved and only previously-derived entries are subject to drop/refresh. Stale entries from removed `[[skill]]`/`[nasde.plugin]` disappear; hand-written `harbor_config.json` (a supported use case per CLAUDE.md) keeps working. Three collision types surface as `WARNING` (hand-written wins on user-vs-derived and user-vs-authored; `variants/<v>/skills/` wins on derived-vs-authored) so duplication is never silent. Pydantic's `AgentConfig` (Harbor) ignores the extra `_nasde_derived_keys` key, so it stays nasde-local. Replaces the previous bug-006 fix that overwrote hand-written entries.
- **Heterogeneous `[nasde.plugin]` fail-fast**: if multiple tasks in one project declare different plugins, `nasde run` exits with an explicit error pointing at the conflict. Plugin skills register into a variant-wide sandbox; silently merging different plugins would contaminate trials.
- **Polish→English comments** in the `nasde-dev-skill` migration examples.

### Validated end-to-end
- **`[[skill]]` on `examples/nasde-dev-skill`**: three variants migrated from
  drifted-copy `variants/<v>/skills/nasde-dev/` to `[[skill]]` referencing the
  live `.claude/skills/nasde-dev/`. Full pipeline run (Docker + Sonnet 4.6 agent
  + Opus 4.7 evaluator + Opik) on `claude-nasde-dev-full-stack`: verifier
  reward=1, evaluator score 100/125 (0.80), drift eliminated (sandbox SHA matches
  live source).
- **`[nasde.plugin]` on SDLC `analyze-conversation`**: the motivating downstream
  benchmark was migrated in the SDLC repo — vendored `_plugin-staging/` snapshot
  deleted, hand-wired `[[environment.mcp_servers]]` removed,
  `variants/with-skill/skills/analyze-conversation/` copy removed. Full run
  against this nasde branch (Sonnet 4.6 agent invoking the baked noesis plugin's
  MCP server): verifier reward=1, same outcome as the pre-migration baseline.
  Confirms the feature replaces the documented snapshot-refresh workaround on
  its real motivating case.

## [0.3.3] — 2026-05-09

### Added
- **Windows PowerShell OAuth exporter for Claude Code.** `scripts/export_oauth_token.ps1`
  reads `%USERPROFILE%\.claude\.credentials.json` and exports `$env:CLAUDE_CODE_OAUTH_TOKEN`
  for users running nasde from PowerShell on Windows. ([#42])
- **PowerShell OAuth exporters for Codex and Gemini.** `scripts/export_codex_oauth_token.ps1`
  validates `%USERPROFILE%\.codex\auth.json` (ChatGPT subscription) and
  `scripts/export_gemini_oauth_token.ps1` exports `$env:GEMINI_OAUTH_CREDS` from
  `%USERPROFILE%\.gemini\oauth_creds.json`. Mirrors the existing `.sh` scripts.
- **OAuth scripts now ship inside the `nasde-benchmark-runner` skill.** `nasde install-skills`
  copies them to `~/.claude/skills/nasde-benchmark-runner/scripts/`, so users who installed
  nasde via `pip install nasde-toolkit` no longer need a repo checkout to authenticate.
  Repo `scripts/` stays as the public-facing copy (for existing external links). ([#45])

### Changed
- **Cloud sandbox extras shipped by default.** `pyproject.toml` now depends on
  `harbor[cloud]` instead of bare `harbor`, so `--harbor-env daytona|modal|e2b|runloop|gke`
  works out-of-the-box after `uv tool install nasde-toolkit`. Previously these flags
  raised Harbor's `MissingExtraError` at runtime and required users to know the
  `uv tool install --reinstall --with 'harbor[daytona]' nasde-toolkit` workaround.
  Trade-off: ~113 MB extra in the tool venv (daytona-sdk, e2b, modal, runloop,
  kubernetes, tensorlake, islo and their transitive deps). Local-Docker users pay
  the disk cost too, but the alternative — surfacing a setup wall to every cloud
  user — was worse. ([#48])
- **`scripts/export_oauth_token.sh` works on Linux.** Falls back to reading
  `~/.claude/.credentials.json` (plain JSON, same as Windows) when the macOS Keychain
  is unavailable. macOS path unchanged.
- **`nasde-benchmark-runner` skill: rewritten "Authentication setup".** Per-agent
  (Claude/Codex/Gemini) and per-OS (macOS, Linux, Windows PowerShell, Windows WSL) tables,
  explicit OAuth-vs-API-key user prompt, and references to bundled-script paths instead
  of repo-relative paths. cmd.exe documented as "use PowerShell or WSL". ([#45])
- **`nasde init` writes shell scripts and `Dockerfile` with explicit LF line endings.**
  `Path.write_text(..., encoding="utf-8", newline="")` keeps freshly-scaffolded
  `tests/test.sh` LF-only on Windows (Python's default text mode would translate
  `\n` → `\r\n`). Scaffold also drops a `.gitattributes` so future edits stay LF. ([#47])
- **Benchmark-authoring skills (`nasde-benchmark-creator`,
  `nasde-benchmark-from-history`, `nasde-benchmark-from-public-repos`) gained a
  "Critical: line endings on Windows" section** so AI agents authoring benchmarks
  in user repos enforce the same LF policy. ([#47])
- **`nasde-benchmark-runner` skill: clarified parallel-runs guidance.** Explicit
  warning that `--all-variants` runs variants sequentially in a single process —
  to run two or more variants in parallel, launch separate `nasde run` processes
  with `&` and `wait`. Prevents agents from picking `--all-variants` when they
  actually want concurrency. ([#50])

### Fixed
- **Windows `core.autocrlf=true` no longer breaks Linux benchmark trials.** Repo-wide
  `.gitattributes` locks `*.sh`, `Dockerfile`, and other Linux-bound files to LF;
  PowerShell/batch keep CRLF. Previously, Windows users checking out the repo got
  `test.sh` with CRLF, and the Linux sandbox read `#!/bin/bash\r` as the shebang —
  producing `bash: required file not found` and `RewardFileNotFoundError` on every
  trial. ([#47])
- **Windows path bug in skill bundle resolver.** `_bundled_skills_root()` now resolves
  correctly on Windows (was failing on installed wheels with backslash path components). ([#43])
- **Pin `requires-python<3.14`.** Some transitive dependencies don't yet ship Python 3.14
  wheels — capping the supported range avoids install failures on the bleeding edge. ([#43])

### Internal
- **Quality-gate CI extended to Windows.** `quality-gate.yml` matrix now runs on
  ubuntu-latest + windows-latest with Python 3.12 and 3.13. ([#44])
- **Windows smoke matrix in `publish.yml`.** Fresh-install smoke tests on TestPyPI and
  PyPI now also run on windows-latest. ([#43])
- **Codex backend test isolation fix.** Test suite no longer leaks state between
  `configurable_codex` test cases on Windows runners. ([#44])
- **Drift guard.** `tests/test_skills_installer.py` now asserts that the six OAuth
  scripts under `scripts/` and `.claude/skills/nasde-benchmark-runner/scripts/` stay
  byte-identical, with an actionable error message pointing at the fix. ([#45])

## [0.3.2] — 2026-05-07

### Added
- **PyPI publishing.** `nasde-toolkit` now ships to [PyPI](https://pypi.org/project/nasde-toolkit/);
  install with `uv tool install nasde-toolkit` (or `pipx`/`pip`). Tag pushes
  trigger an automated `publish.yml` workflow that builds, runs a fresh-install
  smoke test on TestPyPI, gates the production publish on the smoke test
  passing, then publishes to PyPI and creates a GitHub Release. ([#36], [#38])
- **In-CLI update notifier.** `nasde` checks PyPI for newer releases on
  startup and prints a one-line notice on stderr when one is available
  (severity-tinted: patch / minor / major). Notify-only — never auto-applies,
  never prompts. Skips on no-TTY, `NASDE_NO_UPDATE_CHECK=1`, `CI=true`, and
  dev/pre-release builds. Cached for 24h via `platformdirs`. ([#36])
- **Weekly TestPyPI canary.** Monday 09:00 UTC cron re-publishes a fresh dev
  build to TestPyPI and runs the smoke test against it — catches transitive
  dependency breakage (e.g. an upstream wheel going bad) in the window
  between releases. ([#38])

### Changed
- **Bump `harbor` to `>=0.6,<0.7`** (latest 0.6.4). Adapter additions,
  Modal/Windows support, gemini-cli v0.40+ session improvements, plus a
  field rename in `JobStats` (`n_trials` → `n_completed_trials`) that the
  runner now handles. No user-facing CLI or config changes. ([#38])
- **Refresh `opik` to 2.0.22** within the existing `>=2,<3` range. ([#38])
- Enriched `pyproject.toml` with project URLs, classifiers, and keywords
  for a proper PyPI project page. ([#36])

### Fixed
- Strip the local-version segment (`+gHASH`) from `hatch-vcs` output so dev
  builds are PyPI-acceptable as pre-releases (`0.3.2.devN` instead of
  `0.3.2.devN+gabcdef`). PEP 440 forbids local versions on the public index. ([#37])
- Pin `supabase>=2.29.0,<3` to skip broken upstream wheels. `supabase 2.28.3`
  and `3.0.0a1` ship wheels missing the `_async/` and `_sync/` subpackages,
  which made `nasde --version` crash at import in fresh installs. ([#38])
- Adapt `_print_job_summary` in the runner to harbor 0.6's `JobStats` field
  rename; previously crashed with `AttributeError` after a successful trial. ([#38])

### Docs
- Rewrote `docs/RELEASING.md` and `docs/ci-setup.md` for the automated
  publish flow. Includes a recovery table for failure modes encountered
  during pipeline verification. ([#38])

### Internal
- `publish.yml` workflow with PyPI Trusted Publishing (OIDC) — no long-lived
  tokens or secrets. Reuses `quality-gate.yml` via `workflow_call`. ([#36])
- `pyproject.toml`: explicit `packaging>=25,<26` dependency (used by the
  update notifier; was previously transitive). ([#36])
- TestPyPI uploads use `skip-existing: true` so re-runs of `workflow_dispatch`
  with the same `devN` filename are no-ops instead of `400 File already exists`. ([#38])

## [0.3.0] — 2026-05-05

### Changed
- **Breaking: per-task config consolidated into a single `task.toml`.** The
  previous split between `task.json` (nasde-only) and `task.toml` (Harbor) is
  gone — Harbor sections (`[task]`, `[agent]`, `[environment]`, `[verifier]`,
  `[metadata]`) and nasde-specific fields (`[nasde.source]`) now live side by
  side in one file. All bundled examples migrated. ([#29])
- **Breaking: `model` is now required in every `variant.toml`.** There is no
  project-level model default in `nasde.toml` anymore — different agent
  families need different models, so each variant declares its own. Missing
  model fails fast with a clear error. CLI `--model` still overrides. ([#29])

### Added
- **Independent per-dimension scoring scales (ADR-008).** Each dimension in
  `assessment_dimensions.json` declares its own `max_score` (any positive
  integer). `normalized_score` is computed from the actual sum of per-dimension
  maxima — pick the granularity that matches what you can distinguish, instead
  of forcing every benchmark into a fixed total. ([#34])

### Fixed
- Evaluator now prints a clear, actionable error when the underlying `claude`
  or `codex` CLI is missing, instead of failing with a confusing subprocess
  trace. ([#30])
- The "missing CLI" hint now prints `[evaluation]` correctly instead of
  hiding it as Rich markup.

### Security
- Pin `litellm>=1.83.7` to address [GHSA-xqmj-j6mv-4862][gh-litellm-2026-04]. ([#31])

### Docs
- README: clarified how NASDE is meant to be used end-to-end.
- README: Harbor links now point at `harborframework.com` instead of the GitHub
  repo, matching Harbor's primary site.

### Internal
- `CODEOWNERS` added so PRs auto-request review from the right people.

## [0.2.1] — 2026-04-22

### Changed
- Modernized dependencies: `harbor` 0.1.45 → 0.4.0, `opik` 1.10.39 → 2.0.9.
  Brings upstream bugfixes and removes a long-standing Opik monkey-patch that
  is no longer needed. `ConfigurableCodex` simplified by ~80 LOC thanks to
  Harbor 0.4 adding first-class support for files-to-inject. ([#25])
- Default reviewer model bumped to `claude-opus-4-7` across README, ARCHITECTURE,
  bundled `nasde-benchmark-runner` skill, and example benchmarks
  (`ddd-architectural-challenges`, `refactoring-skill`). `nasde-dev-skill`
  stays on Sonnet 4.6 as documented in [benchmark results](docs/benchmark-results.md).

### Security
- Added `pip-audit` as a CI gate. Fixes 20 known CVEs across the transitive
  dependency tree, including 1 CRITICAL and 3 HIGH in `litellm` / `cbor2`.
  New vulnerabilities will now fail the quality gate instead of shipping
  silently. ([#25])

### Added
- `CHANGELOG.md`, `SECURITY.md`, `docs/RELEASING.md`. ([#26])

### Docs
- README: unified "what NASDE does" opener around four steps, mentioning the
  rough `test.sh` pass/fail gate that precedes LLM-as-a-judge scoring.
- README: scoring section now calls out that criteria can cover the agent's
  run-time signals — tool-call trajectory, token usage, wall-clock duration —
  alongside the produced artifacts.

## [0.2.0] — 2026-04-22

### Added
- **Subprocess evaluator backends.** The LLM-as-a-judge reviewer now runs as
  a subprocess against the installed `claude` or `codex` CLI instead of going
  through the Anthropic Agent SDK. Select with `[evaluation] backend` in
  `nasde.toml` (`"claude"` default, `"codex"` available). This unlocks
  subscription billing (Claude Max, ChatGPT Plus) for local evaluation, and
  picks up the user's existing OAuth/keychain auth without extra config. ([#24])
- **Bundled authoring skills.** `nasde install-skills` copies the
  `nasde-benchmark-*` skills into `~/.claude/skills/` so they're available in
  every Claude Code session. `--scope project` and `--force` flags supported.
- **Trajectory-aware evaluation.** Set `[evaluation] include_trajectory = true`
  to give the reviewer access to the agent's ATIF trajectory
  (`agent/trajectory.json`) alongside the final workspace — lets criteria
  reward *how* the agent arrived at the result, not just the result itself. ([#22])
- **MCP server configuration per variant.** Drop a `claude_config.json` into
  a variant directory to wire up MCP servers for that variant's agent runs.

### Changed
- README rewritten for a developer audience: problem-first framing, explicit
  "why NASDE" section, reference point for how the rubric concept maps to
  familiar engineering practice.
- `nasde eval` now forwards the full `[evaluation]` config from `nasde.toml`
  to the post-hoc evaluator (previously some keys were dropped). ([#23])

### Fixed
- Evaluator now captures a real stderr file descriptor, surfacing actual
  error output when the subprocess fails.
- Clearer diagnostics when the evaluator's Claude Code process exits non-zero.
- `scripts/export_*_oauth_token.sh` no longer use `set -e`, so sourcing them
  into a shell that hits an error no longer kills the terminal.

## [0.1.1] — 2026-03-26

### Added
- Noesis Vision, CI status, and License badges in the README header.
- Stable-vs-HEAD installation instructions: `@v0.1.1` for pinned installs,
  `@main` for bleeding edge.

### Changed
- Version is now derived from git tags via `hatch-vcs` — no more hand-edited
  `version = "…"` in `pyproject.toml`. `_version.py` is auto-generated and
  gitignored. See [ADR-007](docs/adr/).

### Fixed
- `_version.py` correctly excluded from ruff and mypy (no more noisy lint
  output on generated code).
- Removed auto-generated `harbor_config.json` from shipped examples — it was
  leaking per-machine absolute paths into the repo.

## [0.1.0] — 2026-03-26

Initial release under the **nasde-toolkit** name (rebrand from
`sdlc-eval-kit`). This is the first version intended for outside use.

### Added
- **`nasde` CLI** with `init`, `run`, `eval`, `install-skills`, plus
  pass-throughs for `nasde harbor …` and `nasde opik …`.
- **Harbor Python API integration.** The runner builds `JobConfig` directly
  and calls `await job.run()`, replacing the earlier subprocess dance. Trial
  lifecycle, variant resolution, and sandbox execution all go through
  Harbor.
- **Cloud sandbox providers.** `--harbor-env` selects `docker` (default),
  `daytona`, `modal`, `e2b`, `runloop`, or `gke` for where the agent trial
  runs. Same benchmark, any backend.
- **Assessment evaluation on by default** — LLM-as-a-judge reviewer runs
  after every trial unless `--without-eval` is passed. Results land in
  `assessment_eval.json` per trial and upload to Opik when `--with-opik`
  is set.
- **Three agent types:** Claude Code, Codex (OpenAI), and Gemini CLI. Each
  with its own sandbox file-injection path (`CLAUDE.md` / `AGENTS.md` /
  `GEMINI.md`) and OAuth support (ChatGPT subscription for Codex, Google
  account for Gemini).
- **Auto-generated Dockerfile.** When a task has no
  `environment/Dockerfile`, `nasde` generates one from `source.git` and
  `[docker]` config in `nasde.toml`. Local paths get a
  `docker-compose.yaml` override for the build context.
- **Skill snapshots per variant.** `variants/<name>/skills/`,
  `agents_skills/`, and `gemini_skills/` directories are injected into the
  agent's sandbox so benchmarks stay deterministic across runs.
- **Benchmark-authoring skills.** `nasde-benchmark-creator`,
  `nasde-benchmark-from-history`, `nasde-benchmark-from-public-repos`, and
  `nasde-benchmark-runner` for building and running benchmark suites from
  inside Claude Code.
- **Docs.** `ARCHITECTURE.md` (end-to-end flow with diagrams),
  `docs/use-cases.md` (worked examples), `docs/benchmark-results.md`
  (reference numbers), ADRs for key decisions, MIT license,
  Noesis-branded ASCII banner.
- **CI pipeline.** GitHub Actions for quality gate (lint, typecheck,
  tests), example validation, and dogfooding.
- **Parallel runs and retries.** `--all-variants` for Cartesian product
  runs, `--attempts/-n` for multi-attempt per task, per-trial streaming
  hooks for Opik.

### Notes
- `v0.1.0` represents the first public-oriented baseline; earlier commits
  on the `sdlc-eval-kit` history are not cataloged here.

[Unreleased]: https://github.com/NoesisVision/nasde-toolkit/compare/v0.7.0...HEAD
[0.7.0]: https://github.com/NoesisVision/nasde-toolkit/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/NoesisVision/nasde-toolkit/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/NoesisVision/nasde-toolkit/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/NoesisVision/nasde-toolkit/compare/v0.3.3...v0.4.0
[0.3.3]: https://github.com/NoesisVision/nasde-toolkit/compare/v0.3.2...v0.3.3
[0.3.2]: https://github.com/NoesisVision/nasde-toolkit/compare/v0.3.0...v0.3.2
[0.3.0]: https://github.com/NoesisVision/nasde-toolkit/compare/v0.2.1...v0.3.0
[0.2.1]: https://github.com/NoesisVision/nasde-toolkit/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/NoesisVision/nasde-toolkit/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/NoesisVision/nasde-toolkit/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/NoesisVision/nasde-toolkit/releases/tag/v0.1.0
[#22]: https://github.com/NoesisVision/nasde-toolkit/pull/22
[#23]: https://github.com/NoesisVision/nasde-toolkit/pull/23
[#24]: https://github.com/NoesisVision/nasde-toolkit/pull/24
[#25]: https://github.com/NoesisVision/nasde-toolkit/pull/25
[#26]: https://github.com/NoesisVision/nasde-toolkit/pull/26
[#29]: https://github.com/NoesisVision/nasde-toolkit/pull/29
[#30]: https://github.com/NoesisVision/nasde-toolkit/pull/30
[#31]: https://github.com/NoesisVision/nasde-toolkit/pull/31
[#34]: https://github.com/NoesisVision/nasde-toolkit/pull/34
[#36]: https://github.com/NoesisVision/nasde-toolkit/pull/36
[#37]: https://github.com/NoesisVision/nasde-toolkit/pull/37
[#38]: https://github.com/NoesisVision/nasde-toolkit/pull/38
[#42]: https://github.com/NoesisVision/nasde-toolkit/pull/42
[#43]: https://github.com/NoesisVision/nasde-toolkit/pull/43
[#44]: https://github.com/NoesisVision/nasde-toolkit/pull/44
[#45]: https://github.com/NoesisVision/nasde-toolkit/pull/45
[#47]: https://github.com/NoesisVision/nasde-toolkit/pull/47
[#48]: https://github.com/NoesisVision/nasde-toolkit/pull/48
[#50]: https://github.com/NoesisVision/nasde-toolkit/pull/50
[#51]: https://github.com/NoesisVision/nasde-toolkit/pull/51
[#52]: https://github.com/NoesisVision/nasde-toolkit/pull/52
[#54]: https://github.com/NoesisVision/nasde-toolkit/pull/54
[#56]: https://github.com/NoesisVision/nasde-toolkit/pull/56
[#59]: https://github.com/NoesisVision/nasde-toolkit/pull/59
[#61]: https://github.com/NoesisVision/nasde-toolkit/pull/61
[#65]: https://github.com/NoesisVision/nasde-toolkit/pull/65
[#67]: https://github.com/NoesisVision/nasde-toolkit/pull/67
[#57]: https://github.com/NoesisVision/nasde-toolkit/pull/57
[#62]: https://github.com/NoesisVision/nasde-toolkit/pull/62
[#64]: https://github.com/NoesisVision/nasde-toolkit/pull/64
[#69]: https://github.com/NoesisVision/nasde-toolkit/pull/69
[#70]: https://github.com/NoesisVision/nasde-toolkit/pull/70
[#71]: https://github.com/NoesisVision/nasde-toolkit/pull/71
[#73]: https://github.com/NoesisVision/nasde-toolkit/pull/73
[#74]: https://github.com/NoesisVision/nasde-toolkit/pull/74
[#75]: https://github.com/NoesisVision/nasde-toolkit/pull/75
[#76]: https://github.com/NoesisVision/nasde-toolkit/pull/76
[#77]: https://github.com/NoesisVision/nasde-toolkit/pull/77
[#78]: https://github.com/NoesisVision/nasde-toolkit/pull/78
[#80]: https://github.com/NoesisVision/nasde-toolkit/pull/80
[#81]: https://github.com/NoesisVision/nasde-toolkit/pull/81
[#82]: https://github.com/NoesisVision/nasde-toolkit/pull/82
[#84]: https://github.com/NoesisVision/nasde-toolkit/pull/84
[#85]: https://github.com/NoesisVision/nasde-toolkit/pull/85
[#86]: https://github.com/NoesisVision/nasde-toolkit/pull/86
[#88]: https://github.com/NoesisVision/nasde-toolkit/pull/88
[#89]: https://github.com/NoesisVision/nasde-toolkit/pull/89
[#90]: https://github.com/NoesisVision/nasde-toolkit/pull/90
[#91]: https://github.com/NoesisVision/nasde-toolkit/pull/91
[#97]: https://github.com/NoesisVision/nasde-toolkit/pull/97
[#101]: https://github.com/NoesisVision/nasde-toolkit/pull/101
[gh-litellm-2026-04]: https://github.com/BerriAI/litellm/security/advisories/GHSA-xqmj-j6mv-4862
[#102]: https://github.com/NoesisVision/nasde-toolkit/pull/102
[#20-krz]: https://github.com/krzykrucz/nasde-toolkit/pull/20
[#18-krz]: https://github.com/krzykrucz/nasde-toolkit/pull/18
