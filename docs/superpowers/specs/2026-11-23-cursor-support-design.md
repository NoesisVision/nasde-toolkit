# Cursor support — design

**Date:** 2026-11-23
**Status:** Approved (design), pending spec review
**Revised:** 2026-12-02 — Cursor rebranded as Grok Build; §8, auth, pricing source, Harbor 0.27
**ADR:** [ADR-015](../../adr/015-cursor-agent-and-judge.md)

## Goal

Add Cursor (the Cursor Agent CLI, `cursor-agent`, now part of Grok Build) as a
fourth agent family and a third judge backend, with behavior and decisions as
close as possible to Claude support. Scope: agent, judge backend, pricing,
Opik cost, auth helper script, examples, docs, tests.

## Context (verified 2026-11-23, re-verified 2026-12-02)

Grok Build rebrand (2026-11-30, grok.com/news/cursor-is-now-grok-build),
checked 2026-12-02:

- Cursor the desktop app became the Grok Build desktop app. The Cursor CLI's
  successor is the Grok Build TUI (xAI's `grok` CLI); the announcement says
  automations calling `agent` keep working.
- `curl https://cursor.com/install | bash` still installs "Cursor Agent"
  2026.12.02 as `agent` (primary) plus a `cursor-agent` symlink (labelled
  legacy). It still uses `api2.cursor.sh` and accepts `CURSOR_API_KEY` or the
  new `GROK_BUILD_API_KEY`. `--help` still lists `--trust`, `--mode ask`,
  `--add-dir` and `--approve-mcps`.
- Harbor 0.27 has two agents: `CursorCli` (`cursor-agent`, `CURSOR_API_KEY`)
  and a new `GrokBuild` (`grok` CLI, `XAI_API_KEY` against the Grok API,
  `~/.grok`). The `grok` CLI does not work with a Cursor enterprise account;
  `cursor-agent` does.
- `cursor.com/docs/...` redirects to `docs.grok.com/build`, which documents
  the `grok` CLI, not `cursor-agent`.

Cursor Agent CLI and Harbor:

- Harbor 0.27 ships `harbor.agents.installed.cursor_cli.CursorCli` (first
  checked against 0.24; unchanged in the parts used here): installs
  `cursor-agent`, runs `cursor-agent --yolo --print --output-format=stream-json`,
  converts stream-json to an ATIF trajectory (`final_metrics` only — no per-step
  `metrics`), writes task MCP servers to `~/.cursor/mcp.json`, copies native
  skills (`config.agent.skills`) into `~/.cursor/skills` in `install()`, and
  folds `reasoning_effort` (`low|medium|high|xhigh|max`) into the model arg as
  `model[effort=X]` (overridden by nasde, see the Effort row below). Requires `CURSOR_API_KEY` and a `provider/model` name.
- Harbor uploads injected skills before `agent.setup()`, so Cursor's
  `install()`-time skill copy has correct timing.
- `--yolo` implies MCP auto-approval in `cursor-agent` (`force || approveMcps`).
- `cursor-agent` loads `AGENTS.md` and `.cursor/rules` from cwd and every
  parent up to `/`, plus nested `**/AGENTS.md`, unconditionally; `CLAUDE.md`
  only behind a third-party setting.
- `cursor-agent` 2026.11.22 skill roots: project `.cursor/skills`,
  `.agents/skills` and home `~/.cursor/skills`, `~/.agents/skills` always;
  `.claude/skills`, `.codex/skills` (project and home) only with third-party
  extensibility on. Skills are de-duplicated by real file path, not by name.
  On 2026.12.14 the workspace `.claude/skills` loads by default (observed
  2026-12-16, ADR-015 §3).
- `cursor-agent`'s stream-json `result.usage` carries tokens only
  (`inputTokens`, `outputTokens`, `cacheReadTokens`, `cacheWriteTokens`,
  `reasoningTokens`) — **no dollar cost**. It also emits per-model-call
  `{"type":"usage","subtype":"model_call","model_call_id":...}` events, which
  Harbor currently drops. (2026-12-14: `cursor-agent` 2026.12.10 emits no such
  events; see §5.)
- Hidden flags `--allowed-tools` ("internal only") and `--system-prompt`
  ("Anysphere/OpenAI team only") exist; not used.
- The old CLI docs (cursor.com/docs/cli/using) said the CLI "supports the same
  rules system as the editor" (`.cursor/rules`). That page now redirects to
  the Grok Build TUI docs, so the claim rests on the observed rule loading
  above and the release-gate marker check. Hooks: a `sessionStart` hook
  can return `additional_context`, but it is fire-and-forget, and the docs do
  not say it fires in the CLI.
- Harbor's trajectory cost: a dollar cost reported on the CLI's `usage`
  (`totalCost`/`cost`), if present (`cost_source = "cursor_cli"`, new in 0.27;
  not seen in 2026.11.22 output). Otherwise Harbor's own resolution, used when
  no `pricing` kwarg is set: built-in table (`composer-*`, `auto`,
  `grok-4.5`), then LiteLLM (tries `cursor/<slug>`, then `<slug>`). For the
  three bundled models it yields the same rates as the bundled `cursor/*`
  entries below.

## Decisions

### 1. Agent — `agents/configurable_cursor.py`

`ConfigurableCursor(CursorCli)`, mirroring `ConfigurableGemini`:

- `ConfigurableCursorOptions(CursorCliOptions)` adds `sandbox_files`.
- `setup()`: DNS fix (probe `api2.cursor.sh`), upload `sandbox_files`, then
  `super().setup()`.
- Per-step metrics for Opik (see §5).
- `name()` → `"configurable-cursor-cli"`.

Variant contract:

| Item | Cursor variant |
|---|---|
| `variant.toml` | `agent = "cursor"`, `model = "cursor/<base-slug>"` (e.g. `cursor/composer-2.5`) |
| Instructions | `AGENTS.md` → `/app/AGENTS.md` (existing collection, no new code). No rules support — Claude has none either. |
| Skills | `cursor_skills/<name>/` → Harbor-native `config.agent.skills` → `~/.cursor/skills` (ADR-012 machinery). `[[skill]]` and `[nasde.plugin]` skills follow automatically. The Claude-style `sandbox_files` route was considered and rejected (ADR-015 §3). `[[skill]]`/plugin skills also land in `/app/.claude/skills` for Claude/Codex/Gemini agents, but not for Cursor: `cursor-agent` 2026.12.14 reads that dir by default and listed such a skill twice (ADR-015 §3). |
| Effort | `reasoning_effort` / `--effort`, no local validation. Variants keep the base slug (`cursor/claude-opus-5-5`), so `config.json` `model_name`, pricing and the `reasoning_effort` stamp stay separate — same as Claude/Codex/Gemini. `ConfigurableCursor._model_arg` renders `--model <slug>-<effort>` (`claude-opus-5-5-high`); bracket-form models (`base[...]`) keep Harbor's `[effort=X]` merge; a model with no suffixed variants (`composer-2.5`) rejects effort at run time with the CLI's own error. Verified 2026-12-14 with cursor-agent 2026.12.10: the CLI rejects `[effort=X]` for these models and lists effort as suffixed slugs. |
| MCP | Task-level `mcp_servers` work via Harbor (`~/.cursor/mcp.json` + `--yolo`). No Cursor equivalent of `claude_config.json` (unused in examples). |

### 2. Runner / CLI wiring

Add `cursor` to: `_VALID_AGENT_TYPES`, `_agent_import_path`, new
`_is_cursor_agent`, `_agent_type_from_import_path`, `_AGENT_SKILLS_SUBDIR`
(`"cursor": "cursor_skills"`), job-summary short-name prefix strip, `--effort`
help text, agent label map in `cli.py`, `--eval-backend` validation.

`_ensure_auth`: Cursor agent requires `CURSOR_API_KEY`. When only
`GROK_BUILD_API_KEY` is set, it is copied into `CURSOR_API_KEY` first (Harbor
checks only that name), mirroring `CODEX_API_KEY` → `OPENAI_API_KEY`; a set
`CURSOR_API_KEY` wins. `run_benchmark` first
reads one `.env` (the project dir's if present, else its parent's; never both;
shell values win), so a key in that file passes. Otherwise SystemExit, with a
hint naming both variables, `.env` and `source scripts/export_cursor_api_key.sh`.

### 3. Judge — `evaluator_backends/cursor_subprocess.py`

`CursorSubprocessBackend`, selected by `[evaluation] backend = "cursor"`.

Command: `cursor-agent -p --output-format json --trust --mode ask --model <m>`
with the prompt as a positional argument after `--` (how Harbor invokes
`cursor-agent`; stdin support is unverified); `<m>` is `eval_config.model`
with a leading `cursor/` stripped. Result text parsed from the JSON `result` field.
The binary is `cursor-agent`, as in Harbor's sandbox command, although the
installer now calls it a legacy name next to `agent` (release gate: E2E
item 7).

| Claude judge option | Cursor judge |
|---|---|
| `allowed_tools` (default Read/Glob/Grep) | Always `--mode ask` (read-only). If `allowed_tools` is set: yellow warning, ignored. |
| `max_turns` | Ignored silently (always set via default 60); documented. |
| `skills_dir` | Temp cwd `.cursor/skills/` + `--add-dir <workspace>` (same as Claude's temp-dir trick). |
| `mcp_config` | Copied to temp cwd `.cursor/mcp.json`, each server approved with `cursor-agent mcp enable <name>` in that cwd (never `--approve-mcps`, ADR-015 §6) and its tool calls allowed by a temp-cwd `.cursor/cli.json` (`permissions.allow = ["Mcp(<name>:*)"]`, `deny: []`) + `--add-dir <workspace>`. |
| `append_system_prompt` | Always-apply rule `.cursor/rules/nasde-judge.mdc` in temp cwd. Release gate: an e2e marker check that `-p --mode ask` loads it (E2E item 3); if it fails, switch to a prompt prefix. Hooks rejected (ADR-015 §6). |
| trial dir (`include_trajectory` / diff) | `--add-dir <trial_dir>` |
| `--no-session-persistence` | No equivalent; Cursor keeps the chat locally. Accepted. |
| Auth | Non-fatal like Claude: dim note when neither `CURSOR_API_KEY` nor `GROK_BUILD_API_KEY` is set (relies on `cursor-agent login`). `cursor-agent` reads either variable itself. |

The temp cwd is created only when `skills_dir`, `mcp_config` or
`append_system_prompt` is set; otherwise cwd = workspace, as for Claude. The
trial workspace is never written to. With cwd = workspace the judge loads the
variant's injected `AGENTS.md` as a rule, as the Codex judge does (Claude:
`CLAUDE.md`); accepted as a known limitation (ADR-015 §6).

The temp cwd is created before staging and removed in the same `finally` as
after the run, so a staging failure leaves no `nasde_eval_*` dir behind.

Prompt hints: in the temp cwd the relative workspace and trajectory hints do
not resolve. When the Cursor judge uses the temp cwd (any of the three options
set), the shared prompt builder names the workspace and
`agent/trajectory.json` by absolute path. `cursor_subprocess.uses_context_dir`
decides; it is false for every other backend, so Claude and Codex prompts are
byte-identical to today in every configuration.

Hooks: the agent can write `.cursor/hooks.json` / `.cursor/mcp.json` into its
workspace, which the judge then loads with `--trust` (as cwd, or as an
`--add-dir` root). If `cursor-agent` runs project hooks in `-p --mode ask`,
that code runs on the host. Accepted, as for the Claude judge, which also runs
workspace settings hooks in `-p` mode (ADR-015 §6). E2E item 6 measures it.

### 4. Pricing

- Bundle 3 entries in `pricing.toml` at the published list rates
  (no Teams/Enterprise Grok Build Token Rate, formerly the Cursor Token Rate;
  documented as a project / `~/.nasde` override), `as_of = "2026-12-02"`,
  `source = "https://docs.grok.com/build/agents-window/models-and-pricing"`
  (the old cursor.com page redirects there; rates unchanged since 2026-11-23):

  | Key | input | cache write | cache read | output |
  |---|---|---|---|---|
  | `cursor/composer-2.5` | 0.5 | — (falls back to input) | 0.2 | 2.5 |
  | `cursor/claude-opus-5-5` | 4.0 | 5.0 | 0.20 | 20.0 |
  | `cursor/claude-sonnet-5-5` | 2.0 | 2.5 | 0.10 | 10.0 |

- **Same as Claude:** nasde's `cost_usd` comes from the layered catalog, and
  the runner passes no `pricing` kwarg to Harbor. Harbor's `total_cost_usd`
  and the per-step Opik costs come from Harbor's own resolution. With the
  bundled entries the two match; a `pricing.toml` override changes only
  nasde's figure (ADR-015 §7).
- **Fallback (Cursor agents only):** model not in the catalog → nasde's
  `cost_usd` uses trajectory `final_metrics.total_cost_usd` (Harbor: CLI-reported
  cost if any, else built-in table, then LiteLLM). Claude/Codex/Gemini behavior unchanged.
- **Provenance:** economics gain `cost_source`: `"pricing.toml"`,
  `"harbor:<extra.cost_source>"` (e.g. `harbor:cursor_cli`,
  `harbor:cursor_pricing`, `harbor:litellm`), or `null`. Yellow warning on fallback.
- **Run summary:** the `nasde run` economics table marks a row whose trials
  used the Harbor estimate (`cost_source` starting `harbor:`) with `*` after the
  cost, plus a footnote. Catalog-priced rows and other agents are unchanged.
  Model names and `cost_source` in the "No pricing for model" warning are
  Rich-escaped, so a `[...]` in a name prints literally.
  `pricing_used.json` and the "Pricing used" table stay catalog-only; per-trial
  provenance is in `assessment_summary.json` / `metrics.json`.
- **Token fix:** `extract_token_usage` reads cache writes from
  `extra.total_cache_creation_input_tokens`, falling back to
  `extra.usage_totals.cacheWriteTokens` (Cursor).

### 5. Opik cost for Cursor agents

`ConfigurableCursor` overrides trajectory conversion: collect
`usage/model_call` events by `model_call_id`, and after Harbor builds the
steps, assign `step.metrics = Metrics(prompt_tokens=input+cacheRead+cacheWrite,
completion_tokens=output, cached_tokens=cacheRead, cost_usd=<rates>)` to the
step mapped to that `model_call_id`. When one model call streams several
assistant messages, the mapping points at the **last** of them, the step where
Harbor attaches that call's tool calls (Harbor overwrites its
`call_id_map[model_call_id]` per message). Rates = Harbor's own resolution
(`_resolve_pricing_rates`: a hand-set `pricing` kwarg if present, else the
built-in table, else LiteLLM); nasde never sets the kwarg. Assigning
`metrics` after construction triggers nasde's deferred-span patch (ADR-006),
so Cursor agent steps appear in Opik with tokens and cost and roll up into
the trace total — same path as Claude.

Fallback when the stream has no per-call usage: every agent step gets zero
metrics (`cost_usd = 0.0` when the run cost is known, else `None`) and the
last agent step gets the run totals from `final_metrics`
(`total_prompt_tokens`, `total_completion_tokens`, `total_cached_tokens`,
`total_cost_usd`). All agent steps then appear in Opik and the trace total
equals the run total, but the per-step split is not real (the whole run sits
on the last agent step). If `final_metrics` has no token totals, steps are
left without metrics. Per-call events, when present, take precedence.
Verified 2026-12-14 with cursor-agent 2026.12.10: no per-call `usage` events
are emitted; only the final `result` event carries usage.

### 6. Auth helper

`scripts/export_cursor_api_key.sh` (+ `.ps1`), mirroring
`export_oauth_token.sh`: keep an existing `CURSOR_API_KEY`; else copy
`GROK_BUILD_API_KEY` if set; else read the macOS keychain entry
`cursor-api-key`; export `CURSOR_API_KEY`. The keychain entry name was not
found in the 2026.12.02 CLI bundle, so the keychain read is kept only if the
user-approved check below succeeds; otherwise it is dropped and the env and
`.env` routes remain. The error message names both variables, points to the
Grok Build dashboard (formerly the Cursor dashboard) for creating a key, and
points to `.env` in the benchmark project dir (or its parent if
the project dir has none), which `nasde run` reads itself. Like every other
export script, both files also ship byte-identical in
`.claude/skills/nasde-benchmark-runner/scripts/` (listed in
`BUNDLED_AUTH_SCRIPTS`, which `tests/test_skills_installer.py` checks), and
skill docs use `source $SKILL_SCRIPTS/export_cursor_api_key.sh`. The keychain
read is verified with user approval during implementation.

### 7. Examples, docs

- `cursor-vanilla` variant in all three examples (`agent = "cursor"`,
  `model = "cursor/composer-2.5"`, `AGENTS.md` copied from the matching codex
  variant or a neutral one where none exists).
- `CHANGELOG.md` (Unreleased → Added), `README.md`, `CLAUDE.md`,
  `ARCHITECTURE.md`, skills (`nasde-benchmark-runner`,
  `nasde-benchmark-creator`, `nasde-dev`), scaffold template comment,
  ADR-015. User-facing prose names it "the Cursor Agent CLI (part of Grok
  Build)" on first mention, and says that the `grok` CLI is not used.

### 8. Grok Build rebrand (2026-12-02)

ADR-015 §10. nasde keeps targeting Harbor's `CursorCli` and `cursor-agent`,
and keeps every `cursor` identifier (`agent = "cursor"`, `cursor/` model
prefix, `cursor_skills/`, `backend = "cursor"`, `ConfigurableCursor`,
`CURSOR_API_KEY`). The changes the rebrand brings:

- `GROK_BUILD_API_KEY` is accepted as an alias of `CURSOR_API_KEY` (§2, §3,
  §6).
- Doc and pricing URLs point to `docs.grok.com/build`; the surcharge is the
  Grok Build Token Rate (§4).
- The rule-based `append_system_prompt` no longer has a documentation source;
  the release-gate marker check decides (E2E item 3).
- A release gate checks that `cursor.com/install` still creates
  `cursor-agent` (E2E item 7).

Not adopted: renaming identifiers to `grok-build`, or building on Harbor's
`GrokBuild` agent (`grok` CLI, `XAI_API_KEY`), which does not work with a
Cursor enterprise account.

## Testing

Unit tests (no LLM calls), mirroring existing Gemini/Codex tests:

- `ConfigurableCursor`: options accept `sandbox_files`; upload + DNS; per-step
  metrics attached from usage events; cost from rates; usage of a model call
  with several assistant messages lands on the last one; without per-call
  usage, run totals land on the last agent step and the others are zero.
- Runner: variant validation, import path, auth error (names both variables,
  `.env` and the script), `GROK_BUILD_API_KEY` copied into `CURSOR_API_KEY`
  only when the latter is unset, `cursor_skills` native routing, no `pricing` kwarg in the merged
  config for Cursor; `*` marker and footnote for Harbor-estimated rows only.
- Judge: command building per option, temp-cwd contents, warning on
  `allowed_tools`, model prefix strip, result parsing, no auth note when
  `GROK_BUILD_API_KEY` alone is set; runs in a temp cwd and
  removes it when a context option is set, runs in the workspace when none
  is; removes the temp dir when staging fails.
- Prompt hints: absolute workspace and trajectory paths for the Cursor judge
  with `skills_dir` only, `mcp_config` only and `append_system_prompt` only;
  unchanged for Claude, Codex, and the Cursor judge without context options.
- Token metrics: Cursor cache-write fallback; `cost_source` and Harbor
  fallback; a bracketed model name prints literally in the warning.
- Skills installer: the bundled Cursor export scripts equal `scripts/`.

Quality gates: `ruff check`, `ruff format --check`, `mypy`, `pytest`.

E2E (each run individually authorized — spends tokens):

1. `cursor-vanilla` on one small task with the default Claude judge,
   `--with-opik`, after sourcing both `scripts/export_oauth_token.sh` (judge)
   and `scripts/export_cursor_api_key.sh` (agent; or a key in `.env`). Check
   reward, economics, `cost_source`, Opik spans/cost. Harbor's
   `total_cost_usd` and nasde's `cost_usd` use separate rate sources; with no
   override they should be close, and a large gap is reported, not forced away.
2. `nasde eval <job> --eval-backend cursor` (no auth script: key if set, else
   the `cursor-agent login` session).
3. Judge rule loading: run the Cursor judge backend with an
   `append_system_prompt` that asks for a marker at the start of the reply,
   and confirm the reply starts with it. If not, switch
   `append_system_prompt` to a prompt prefix.
   Done 2026-12-14 (rule loads); results in ADR-015 §6.
4. Verify `cursor-agent` accepts a bare base slug (`claude-opus-5-5` with and
   without `[effort=...]`); if not, revisit pricing keys with the user. Same
   auth as item 1.
5. Skill discovery (`--without-eval`, so only the Cursor key is needed): a
   throwaway variant with a `cursor_skills/` skill; confirm
   in headless `--yolo --print` mode that the agent reads it from
   `~/.cursor/skills/`. ADR-012 exists because a cwd route silently failed.
   Done 2026-12-14 (skill discovered); results in ADR-015 §6.
6. Judge hooks: plant a `.cursor/hooks.json` that touches a sentinel file in a
   workspace; run the Cursor judge once with cwd = workspace and once with a
   context option (`--add-dir` workspace). Record whether the hook fires in
   each case in ADR-015 §6 and the runner skill. Either result ships.
   Done 2026-12-14 (inconclusive); results in ADR-015 §6.
7. CLI name (no tokens): after `curl https://cursor.com/install -fsS | bash`,
   `cursor-agent --version` works and `cursor-agent --help` still lists
   `--trust`, `--mode`, `--add-dir` and `--approve-mcps`. If `cursor-agent`
   is gone, stop: switch the judge to `agent` and check whether Harbor's
   `CursorCli` has followed (ADR-015 §6).
   Done 2026-12-14 (name and flags present); results in ADR-015 §6.

Items 3–7 are release gates, run before release, not before merge.

## Deliberately not done

Decided at design time; recorded in ADR-015 §9.

- **No model-name preflight or normalization.** A Cursor model must be written
  `cursor/<slug>`. A bare slug fails per trial in Harbor (`provider/model`
  rule), exactly like Gemini, and nasde adds no check or rewrite so the
  families stay consistent. A wrong provider (`anthropic/...`) runs but gets a
  null `cost_usd`. Revisit together with a per-family normalizer
  (Codex strips the prefix, Gemini needs `google/`) if it bites.
- **No judge-model stamp change.** `evaluator_model` stays the raw
  `[evaluation] model`. A Cursor judge and the Claude judge serving the same
  model name can share a cluster; do not mix judge backends in one job. Judge
  execution is moving to Harbor, which will own judge identity, so a nasde-side
  stamp or grouping change is not worth building.

## Out of scope

Rules support (`.claude/rules`, `.cursor/rules`) for any agent (the judge's
internal `nasde-judge.mdc` is not user-facing rules support); Cursor OAuth
token injection; Cursor equivalent of `claude_config.json`; Teams surcharge in
bundled prices; Cost fallback for non-Cursor agents; feeding nasde's catalog
cost into Opik (a possible later change for all agents, not Cursor alone);
a `grok` agent family on Harbor's `GrokBuild` (`grok` CLI, `XAI_API_KEY`),
which would need its own ADR (ADR-015 §10).
