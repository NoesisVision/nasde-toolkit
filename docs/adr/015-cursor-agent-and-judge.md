# ADR-015: Cursor agent and judge backend

**Status:** Accepted
**Date:** 2026-11-23
**Revised:** 2026-12-02 (Cursor rebranded as Grok Build; see Decision 10)

## Context

nasde supports Claude Code, Codex and Gemini CLI as agents, and Claude/Codex
as judges. Cursor's `cursor-agent` CLI is the fourth family users want to
benchmark. Harbor 0.27 ships a `CursorCli` installed agent (install,
stream-json → ATIF trajectory, MCP via `~/.cursor/mcp.json`, native skills via
`~/.cursor/skills`, `reasoning_effort` folded into `model[effort=X]`, which
nasde overrides; see Decision 4). It was
first checked against Harbor 0.24 and re-checked against 0.27 on 2026-12-02;
the parts this ADR relies on are unchanged.

On 2026-11-30 Cursor was rebranded as Grok Build
(grok.com/news/cursor-is-now-grok-build). Cursor the desktop app became the
Grok Build desktop app, and the Cursor CLI's successor is the Grok Build TUI
(xAI's `grok` CLI). Checked on 2026-12-02:

- `curl https://cursor.com/install | bash` still installs the "Cursor Agent"
  CLI (2026.12.02), as `agent` (primary) plus a `cursor-agent` symlink
  (labelled legacy). It still talks to `api2.cursor.sh` and authenticates with
  `CURSOR_API_KEY` or the new `GROK_BUILD_API_KEY`. The announcement says
  automations calling `agent` keep working.
- Harbor 0.27 has a separate `GrokBuild` agent for the `grok` CLI. It
  authenticates with `XAI_API_KEY` (the Grok API, billed separately from Grok
  Build plans) and keeps its state in `~/.grok`.
- `cursor.com/docs/...` now redirects to `docs.grok.com/build`, which documents
  the `grok` CLI rather than `cursor-agent`.
- The `grok` CLI does not work with a Cursor enterprise account (observed by
  the ADR author), while `cursor-agent` does.

The guiding requirement: Cursor behavior and decisions stay as close as
possible to Claude support. Where the Cursor CLI has no public equivalent of a
Claude mechanism, nasde says so explicitly instead of relying on internal
flags.

## Decision

1. **Agent.** `ConfigurableCursor` subclasses Harbor's `CursorCli`, adding
   `sandbox_files` and the cloud DNS fix (same role as `ConfigurableClaude` /
   `ConfigurableGemini`). Variants declare `agent = "cursor"` and a
   Harbor-style prefixed model (`cursor/composer-2.5`).
2. **Instructions.** `AGENTS.md` → `/app/AGENTS.md`, Cursor's always-loaded
   project file. Like Claude (`CLAUDE.md` only), no rules directory support.
3. **Skills.** `cursor_skills/<name>/` routes through Harbor-native
   `config.agent.skills` → `~/.cursor/skills` (ADR-012), so `[[skill]]` and
   `[nasde.plugin]` skills reuse the Codex/Gemini channel. Harbor uploads
   injected skills before `agent.setup()`, and `CursorCli.install()` copies
   them, so timing is correct. Cursor support costs one
   `_AGENT_SKILLS_SUBDIR` entry, and Harbor owns the copy command.

   Alternatives considered (the Claude-style route, `sandbox_files` into a
   cwd skills dir). `cursor-agent` 2026.11.22 always loads the project
   roots `.cursor/skills` and `.agents/skills`; it loads `.claude/skills` and
   `.codex/skills` only when its third-party extensibility setting is on.
   That no longer holds on 2026.12.14: it loads the workspace `.claude/skills`
   under the default config. A live trial (2026-12-16) listed a `[[skill]]`
   `refactor` twice, from `/root/.cursor/skills/refactor/SKILL.md` and from
   `/app/.claude/skills/refactor/SKILL.md`; a host repro gave two entries with
   both copies and one with only `~/.cursor/skills`. So for a Cursor agent
   nasde no longer stages `[[skill]]`/plugin skills into `/app/.claude/skills/`
   and keeps only the native route (`runner._derived_sandbox_files_for_agent`;
   copies from an older `harbor_config.json` are on `_nasde_derived_keys` and
   drop on the next run).
   - `cursor_skills/` → `sandbox_files` → `/app/.cursor/skills/`: workable,
     but needs a Cursor target in `stage_skill_dir` (hard-wired to
     `/app/.claude/skills`), a second `[[skill]]`/plugin staging pass and a
     third skill-routing style. Rejected: more code than one dict entry.
   - Reuse Claude's `skills/` → `/app/.claude/skills/`: no new code, but
     discovery depended on Cursor's third-party setting (2026.11.22) and is a
     CLI default that may change again. Rejected.
4. **Effort.** Variants declare the base model slug + `reasoning_effort`, as
   for every other family, so `config.json` `model_name`, the per-`(agent,
   model, effort)` grouping and exact-match pricing all keep the base slug.
   `ConfigurableCursor._model_arg` renders the `--model` value as
   `<slug>-<effort>` (`cursor/claude-opus-5-5` + `high` →
   `claude-opus-5-5-high`). A model already written in bracket form
   (`base[...]`) keeps Harbor's `[effort=X]` merge, since the CLI documents
   brackets for parameterized models. A model with no suffixed variants
   (`composer-2.5`) rejects effort at run time with the CLI's own "Cannot use
   this model" error; there is no local allow-list. The levels differ per
   model (`cursor-agent models` lists `claude-opus-5-5` only as
   `-low`/`-medium`/`-high`, `claude-sonnet-5-5` up to `-max`), so any level a
   model does not list fails the same way. Verified 2026-12-14 with
   cursor-agent 2026.12.10: the CLI rejects `[effort=X]` for these models and
   lists effort as suffixed slugs.
5. **Auth.** `CURSOR_API_KEY` (Harbor's only mechanism), required by
   `_ensure_auth`. `cursor-agent` also accepts `GROK_BUILD_API_KEY` since the
   rebrand, but Harbor's `CursorCli` checks only `CURSOR_API_KEY`. So, as it
   does with `CODEX_API_KEY` → `OPENAI_API_KEY`, `_ensure_auth` copies
   `GROK_BUILD_API_KEY` into `CURSOR_API_KEY` when only the former is set; a
   set `CURSOR_API_KEY` always wins. Before that check nasde reads one `.env`: the project dir's
   if it exists, else its parent's (never both; shell values win). A key in
   the parent `.env` is therefore ignored when the project dir has its own
   `.env`. The key can come from the shell, from that `.env`, or from
   `scripts/export_cursor_api_key.sh`, which mirrors the Claude token
   export script. The `_ensure_auth` error and the script's error name both
   routes and both variable names. A Cursor agent run with the default Claude
   judge needs the Cursor key as well as Claude auth: `_ensure_auth` checks
   only the agent's family. The judge needs no copy: `cursor-agent` on the
   host reads either variable itself.
6. **Judge.** `backend = "cursor"` runs `cursor-agent -p --output-format json
   --trust --mode ask`. `--mode ask` is the public read-only mode and stands in
   for Claude's `--allowedTools Read,Glob,Grep`; a custom `allowed_tools` is
   warned about and ignored. `max_turns` has no equivalent and is ignored.
   `skills_dir`, `mcp_config` (`.cursor/mcp.json`, each server approved with
   `cursor-agent mcp enable <name>` in the temp cwd and its tool calls allowed
   by a `.cursor/cli.json` rule `Mcp(<name>:*)`) and
   `append_system_prompt` (always-apply `.cursor/rules/nasde-judge.mdc`) share
   one temp cwd with `--add-dir <workspace>` — the pattern Claude already uses
   for `skills_dir` — so the trial workspace is never written to. Hidden
   internal flags (`--allowed-tools`, `--system-prompt`) are not used. The
   temp dir is created before staging and removed in the same `finally` as
   after the run, so a staging failure (e.g. a missing `mcp_config` file)
   leaves nothing behind.

   In the temp cwd the judge cannot reach the workspace or the trajectory
   through the prompt's relative hints. Whenever the Cursor judge uses the
   temp cwd (any of the three options set), the shared prompt builder names
   both by absolute path. The Cursor backend owns that test
   (`uses_context_dir`); it is false for every other backend, so the Claude
   and Codex prompts stay byte-identical in every configuration.

   The judge invokes `cursor-agent`, the same binary Harbor runs in the
   sandbox, so agent and judge stay on one CLI. Since the rebrand the
   installer names `agent` as the primary binary and `cursor-agent` as a
   legacy symlink; a release gate checks the symlink still exists.

   `append_system_prompt` uses a rule because `cursor-agent` loads
   `.cursor/rules` from its cwd (observed on 2026.11.22; see the first known
   limitation below). The Cursor docs page that described this ("The CLI agent
   supports the same rules system as the editor", cursor.com/docs/cli/using)
   now redirects to the Grok Build TUI docs, which describe the `grok` CLI. The
   route therefore rests on that observation and the marker check below, not
   on documentation. Release gates, run against a real `cursor-agent` before
   release (not before merge):
   - an e2e marker check that headless `-p --mode ask` loads an always-apply
     rule from the temp cwd. If it fails, switch to a prompt prefix (a
     user-turn instruction rather than a system-level one) and update this
     section;
   - the real-CLI flags (`--trust`, `--mode ask`, `--add-dir`,
     `--approve-mcps`) are accepted (all four are listed in `--help` of
     2026.12.02; a real run confirms them);
   - `cursor.com/install` still creates `cursor-agent`. If it does not, both
     Harbor's `CursorCli` and the judge break; switch the judge to `agent` and
     check whether Harbor has followed;
   - native `~/.cursor/skills` discovery works (Decision 3). If it fails,
     stop and decide; do not switch to a cwd route silently;
   - the hooks check below.

   Results (2026-12-14, `cursor-agent` 2026.12.10):
   - The always-apply rule loads from the temp cwd (the marker check returned
     `RULE LOADED`), so the rule route stays.
   - `cursor-agent` still exists under that name, and `--help` lists
     `--trust`, `--mode`, `--add-dir`, `--approve-mcps` and `--output-format`.
   - Native skill discovery works: the agent read
     `/root/.cursor/skills/refactor/SKILL.md`.
   - Hooks: a workspace `.cursor/hooks.json` `beforeSubmitPrompt` hook did not
     fire, neither with cwd = workspace nor from an `--add-dir` root.
     Inconclusive: the hook schema was not checked against `cursor-agent`
     docs, so the file may simply have been ignored. This does not show that
     hooks never run; the limitation below stands.
   - Agent e2e: reward 1.0, and nasde's `cost_usd` equals Harbor's
     `total_cost_usd`.

   Alternative considered: a `sessionStart` hook returning
   `additional_context`, which the docs describe as added to the initial
   system context. Rejected:
   - The hook is fire-and-forget (the agent loop does not wait for it), so in
     a one-shot `-p` run the context may arrive after the first model call.
   - It still needs the temp cwd (`.cursor/hooks.json`). The only other
     location, `~/.cursor/hooks.json`, is the user's global config and would
     collide across concurrent evaluations.
   - It adds a script that must print JSON on every OS, and a failing hook is
     silent in headless mode.
   - Hook responses from all sources are merged, and only `user_message` /
     `agent_message` are concatenated, so a user's own `sessionStart` hook
     may replace nasde's text.
   - The docs do not say `sessionStart` fires in the CLI.

   Known limitation, accepted: with no context options the judge runs in the
   trial workspace, which holds the variant's injected `/app/AGENTS.md`.
   `cursor-agent` 2026.11.22 loads `AGENTS.md` and `.cursor/rules` as rules
   from cwd and every parent up to `/` (plus nested `**/AGENTS.md`;
   `CLAUDE.md` too behind the third-party setting), so the agent's
   instructions reach the judge. The existing judges share this: the Codex
   judge always runs in the workspace and loads its `AGENTS.md`; the Claude
   judge does the same for `CLAUDE.md` (and parent folders) unless
   `skills_dir` is set. The Cursor judge matches them; isolating all judges
   from variant instruction files is out of scope for this ADR. Whether
   `--add-dir` roots also load rules is not verified, so the temp cwd is not
   claimed to avoid this.

   Known limitation, accepted: the agent can write `.cursor/hooks.json` or
   `.cursor/mcp.json` into its workspace, and the judge then runs there (or
   adds it with `--add-dir`) with `--trust`. If `cursor-agent` runs project
   hooks in `-p --mode ask`, that code runs on the host. The Claude judge
   shares this: in `-p` mode it also runs hooks from the workspace's
   settings. The Codex judge loads the workspace's `AGENTS.md` the same way.
   Keeping cwd = workspace when no context option is set matches both.
   Always using an empty temp cwd was considered and rejected: it narrows
   only the cwd path (the `--add-dir` root may load hooks too), and it would
   change every Cursor judge prompt for an unmeasured risk. A release-gate
   check plants a `hooks.json` in a workspace and records whether it fires
   from cwd and from an `--add-dir` root; either outcome ships, and this
   section and the runner skill state the result (inconclusive, see Results
   above). With `mcp_config` set, the judge never passes `--approve-mcps`:
   if `cursor-agent` reads `.cursor/mcp.json` from `--add-dir` roots
   (unverified), that flag would also auto-approve an agent-written MCP server
   and run it on the host. nasde instead runs `cursor-agent mcp enable
   <name>` in the temp cwd for each staged server before the judge starts. A
   failed approval fails that evaluation. Observed offline on 2026.12.14
   (`mcp list`/`mcp enable`, no model call): the approval is stored per cwd
   in `~/.cursor/projects/<cwd-slug>/mcp-approvals.json` as `<name>-<hash>`,
   so a workspace server is not approved even when it reuses a judge server's
   name with another config. The hash seems to cover the project path too, not
   only the server config: the same `mcp.json` gave different hashes in two
   cwds. Checked live on 2026-12-16 (`cursor-agent` 2026.12.14,
   `composer-2.5`) with a stdio probe server: after `mcp enable` a real `-p
   --mode ask` judge starts the server and lists its tools, but headless
   `cursor-agent` rejects every MCP tool call no permission rule allows
   ("User rejected MCP: <server>-<tool>"), also in the default mode and with
   a fresh CLI config. So nasde also writes `.cursor/cli.json` in the temp cwd
   with `permissions.allow = ["Mcp(<name>:*)"]` per staged server (`deny: []`
   is required by the schema); with it the judge calls the tool. Both steps
   are needed: an allow rule without `mcp enable` gives "MCP server does not
   exist". The file lives only in the temp cwd, never in the user's global
   config or the trial workspace, and names only the staged servers.
7. **Pricing.** Bundled `cursor/*` entries at the published list rates
   (docs.grok.com/build/agents-window/models-and-pricing, formerly
   cursor.com/docs/models-and-pricing; re-checked 2026-12-02, unchanged). No
   Teams/Enterprise Grok Build Token Rate (formerly the Cursor Token Rate) — a
   plan property, documented as an ADR-013 override. As for Claude, nasde
   computes `cost_usd` from the catalog and passes no rates into Harbor.
   Harbor's trajectory cost comes from a dollar cost the CLI reports, if any
   (`cost_source = "cursor_cli"`, new in Harbor 0.27's parser; not seen in
   `cursor-agent` 2026.11.22 output), else from Harbor's own resolution (its
   built-in Cursor table, then LiteLLM). The Opik per-step costs always come
   from that resolution. With the bundled entries both sides use the same
   rates today. They differ only when a project or `~/.nasde` override changes
   a rate, or when one table drifts — the same as for Claude, Codex and
   Gemini. When a `cursor/*` model is not in the catalog, nasde falls back to
   the trajectory's `final_metrics.total_cost_usd` and records `cost_source`
   so the figure is traceable. The fallback applies to Cursor agents only.
   The `nasde run` summary marks such a figure with `*` and a footnote, so a
   Harbor estimate is never mistaken for a catalog price (Codex and Gemini
   never show a cost that is not from the catalog, so they need no marker).

   Alternative considered: pass the resolved catalog rates into `CursorCli`'s
   `pricing` kwarg, so Harbor, Opik and nasde share one rate source. Rejected:
   - With the bundled catalog it changes no number.
   - Cursor would be the only family whose Harbor-side cost nasde sets.
   - It ties the runner to Harbor's `pricing` schema, which Harbor validates
     strictly when it constructs the agent, so a schema change would fail the
     run.
   - Harbor's figure would no longer be an independent check on stale
     catalog entries.

   If Opik should show nasde's cost, that belongs in one place for all agents.
8. **Opik.** Harbor's Cursor trajectory has no per-step `metrics`, so nasde's
   deferred-span patch (ADR-006) never emitted Cursor agent spans.
   `ConfigurableCursor` attaches step `metrics` (tokens + cost) on one of two
   paths. When the stream has per-call `usage` events (`subtype:
   model_call`), each lands on its matching step, giving Cursor the same
   per-step Opik spans Claude has. Otherwise every agent step gets zero
   metrics and the last agent step gets the run totals from
   `final_metrics`, so all agent steps appear in Opik and the trace total
   equals the run total; the per-step split is then not real (the whole run
   sits on the last agent step). If `final_metrics` has no token totals,
   steps are left without metrics. Verified 2026-12-14 with `cursor-agent`
   2026.12.10: no per-call `usage` events are emitted; only the final
   `result` event carries usage. Per-call events, if the CLI adds them, take
   precedence automatically. If a future CLI sends per-call usage for only
   some model calls, the per-call path is used: steps without usage get no
   metrics (so no Opik span), and the trace total falls short of the run
   total. Release-gate result (2026-12-14): a real `--with-opik` trial showed
   all 7 agent spans, and the trace total (119,703 prompt tokens, $0.034551)
   equals the run total.
9. **Deliberately unchanged (reviewed, not done).**
   - *Model-name normalization.* `cursor/<slug>` is validated by Harbor only
     as `provider/model`. A bare slug (`composer-2.5`) fails in every trial,
     after the image build, with Harbor's `ValueError`; nasde adds no
     preflight and does not rewrite the model. This matches Gemini, whose
     agent has the same `provider/model` rule and no nasde check, and keeps one
     rule per family instead of a Cursor-only exception. Considered: reject
     unless `cursor/`, prepend `cursor/` to bare slugs, always normalize to
     `cursor/<slug>`, normalizing the slug inside the `_model_arg` override
     (which renders only effort, Decision 4), and a per-family normalizer
     (which would also change Codex and Gemini). The cost of
     leaving it: a late failure for a bare slug, and a null `cost_usd` (not an
     error) for a wrong provider such as `anthropic/claude-opus-5-5`, because
     pricing and the Harbor fallback key on `cursor/`. Revisit with the
     per-family normalizer if it bites.
   - *Judge-model stamp.* The judge's `evaluator_model` stamp is the raw
     `[evaluation] model`, so a Cursor judge serving `claude-opus-5-5` is
     stamped like the Claude judge and their evaluations can share a cluster
     in `assessment_summary.json`. A `cursor/` stamp or a backend-aware
     grouping key was considered and rejected: judge execution is moving to
     Harbor, which will own judge identity and model naming, so a nasde-side
     fix would be thrown away. Until then, do not mix judge backends within one
     job when comparing scores.
10. **Cursor Agent CLI, not the Grok Build TUI (2026-12-02).** After the
    rebrand nasde keeps targeting Harbor's `CursorCli` and `cursor-agent`, and
    keeps the `cursor` name everywhere: `agent = "cursor"`, the `cursor/`
    model prefix, `cursor_skills/`, `backend = "cursor"`,
    `ConfigurableCursor`, `CURSOR_API_KEY`. User-facing prose calls it "the
    Cursor Agent CLI (part of Grok Build)". The identifiers match what the
    binary, the API key and Harbor still use. A `grok` name would also be
    confused with Harbor's `GrokBuild` agent, which is a different CLI.

    Alternatives considered:
    - *Rename nasde's identifiers to `grok-build`.* The `cursor/` model
      prefix, the `cursor-agent` binary and `CURSOR_API_KEY` would have to stay
      (Harbor requires them), giving mixed naming and a likely mix-up with
      Harbor's `GrokBuild`. Rejected.
    - *Build on Harbor's `GrokBuild` (`grok` CLI) instead, or add it as a
      second family now.* It authenticates with `XAI_API_KEY` against the
      Grok API, which does not accept a Cursor enterprise account. It is also
      a different harness with its own session store and trajectory format,
      so nothing in this ADR carries over. Rejected for now. A `grok` agent
      family would get its own ADR, with an account that can run it.

    Revisit if `cursor.com/install` stops shipping `cursor-agent`, or if
    Harbor folds `CursorCli` into `GrokBuild`.
11. **Isolation from the Cursor account (2026-12-16).** A Claude trial never
    sees the user's personal setup: Harbor gives it a fresh
    `CLAUDE_CONFIG_DIR`, and Claude Code plugins are installed only locally.
    A Cursor trial did: `cursor-agent` downloads every plugin enabled on the
    account behind `CURSOR_API_KEY` at agent session start. A live trial
    listed about 90 skills: about 15 Cursor built-ins
    (`~/.cursor/skills-cursor/`), nasde's `refactor`, and about 70 from
    account plugins (Notion, Slack, superpowers, Atlassian, Grafana, miro,
    ...). Those plugins also bring MCP servers and hooks: a host probe in a
    fresh `HOME` ran an account plugin's hook, which wrote
    `~/.config/incident-io-plugin/`.

    `cursor-agent` 2026.12.15 has no switch for this. Its plugin loader
    (`LocalPluginsService`) takes its flags from a hard-coded local agent
    profile (`enableMarketplacePlugins`, `enableFirstPartyPlugins` are on for
    every authenticated profile), not from `cli-config.json` or an env var;
    the only plugin env var is `CURSOR_DISABLE_SPARSE_PLUGIN_CLONES`. The
    two plugin download targets are `~/.cursor/plugins/cache`
    (`cursor-marketplace.js`) and `~/.cursor/plugins/marketplaces`
    (`marketplace-cache.js`), and a failed download only marks that plugin
    as failed. The same dir also holds `plugins/local/` (user-local
    plugins), `installed_plugins.json` and `local-marketplaces.json`, which
    are not account downloads.

    So `ConfigurableCursor.run()` first creates an empty regular file at
    each of the two download targets, then starts `cursor-agent`. A regular
    file where the CLI expects a dir makes the download `mkdir` fail with
    ENOTDIR, also for root (the container runs as root, so a read-only dir
    would not stop it). The step never deletes data: an empty dir at a
    target is replaced, an empty file is kept, and a target that holds data
    or is a symlink (e.g. a mounted host `~/.cursor`) stops the trial with
    an error naming the path. Everything else under `~/.cursor/plugins`
    stays. The block runs in `run()`, not `configure()`, because Harbor runs
    `configure()` once as the task's agent user, while a multi-step trial
    can run a step as a different user (`MultiStepTrial._step_agent_user`)
    with its own home; `run()` executes as the user that launches
    `cursor-agent`. `resume()` goes through `run()` as well.

    A first version replaced the whole `~/.cursor/plugins` with a file
    (`rm -rf`) in `configure()`. Rejected in review: it deleted a mounted
    host plugin dir, a `[nasde.plugin] install_root` under
    `~/.cursor/plugins` and `plugins/local/`, and it left a step run as
    another user unblocked.

    Evidence: host probe, fresh `HOME`, `composer-2.5`, "list your skills":
    84 skills without the block, 15 (the built-ins) with the whole
    `~/.cursor/plugins` as a file, and 15 again with the current block (files
    at `cache` and `marketplaces` only; 2026-12-17, `cursor-agent`
    2026.12.15). After that run both files were still empty and no
    `~/.config/incident-io-plugin/` appeared. `~/.cursor/mcp.json` servers are still
    listed (`cursor-agent mcp list`). Confirming trials (`refactoring-skill`,
    `python-theatrical-players-extract-method`, container `cursor-agent`
    2026.12.15, `refactor` injected via `[[skill]]`, the agent told to write
    every skill in its context with its path): with the first version, 15
    built-ins plus `refactor` once from `/root/.cursor/skills`, reward 1;
    with the current block (2026-12-17), 24 skills all under
    `/root/.cursor/skills-cursor/` plus `refactor` once, `~/.cursor/plugins`
    holding only the two empty files after the run, no account plugin named
    anywhere in the agent log, reward 1, $0.050. The model's own listing is
    not exhaustive (`skills-cursor/` ships 24 skills; one run listed 15), so
    the check is where each listed skill comes from, not the count.

    What remains is not a skill-free baseline. Account plugins are
    excluded, but Cursor's built-in skills (`~/.cursor/skills-cursor/`,
    re-synced at start) stay, as Claude has its own built-ins, and
    `cursor-agent` still loads skills from the task workspace
    (`.cursor/skills`, `.claude/skills`, `.agents/skills`, ...; see
    Decision 3). A vanilla Cursor variant on a repository that ships skills
    sees them.

    The block depends on undocumented CLI internals (the two download
    paths); if a future `cursor-agent` moves them, account plugins come back
    silently. Harbor's `CursorCli.install()` runs
    `curl https://cursor.com/install | bash` in every fresh sandbox and
    ignores the `version` option, so by default each trial gets the latest
    CLI release: two runs of an unchanged benchmark can use different CLI
    builds, and a build whose isolation was never checked can enter results
    without any change in the repository. For reproducible runs, build the
    task image with a tested `cursor-agent` on `PATH` and set
    `"skip_install": true` in the variant's `harbor_config.json` agent
    `kwargs`; Harbor then uses the CLI in the image and records its
    version. Re-run a skill-list probe whenever that pinned version
    changes.

    Alternatives considered:
    - *A fresh `CURSOR_CONFIG_DIR`/`HOME`.* The plugin list comes from the
      account at session start, so a fresh dir is repopulated. Rejected.
    - *The authless local agent profile*
      (`CURSOR_AGENT_CLI_AUTHLESS_MODE`), which turns plugins off. It also
      turns off Cursor's backend, so `composer-2.5` and the other Cursor
      models do not run. Rejected.
    - *A warning instead of a block.* Benchmarks would still depend on the
      key owner's account. Rejected.

## Consequences

- Cursor trials get tokens, cost, Opik spans and native skills on par with
  Claude, except that Opik's per-step token/cost split is not real while
  `cursor-agent` sends no per-call usage (the trace total is correct; see
  Decision 8).
- Judge differences from Claude are explicit: fixed read-only tool set, no
  turn cap, system prompt delivered as a rule file (a release gate checks
  that the rule loads; a prompt prefix replaces it if not), chats persisted
  locally, and absolute workspace/trajectory paths in the prompt when the
  judge runs in its temp cwd.
- Agent-written hooks or MCP config in the trial workspace may run on the
  host when the Cursor judge loads that workspace, as with the Claude judge.
  Measured by a release-gate check; see Decision 6.
- Opik and the trajectory show Harbor's cost; nasde's summaries show the
  catalog cost. A `pricing.toml` override (e.g. the Teams Grok Build Token
  Rate) changes only nasde's figure — the same as for every other agent.
- The family stays named `cursor` after the Grok Build rebrand, and targets
  `cursor-agent` rather than the `grok` CLI (Decision 10). A Grok API key
  (`XAI_API_KEY`) does not run Cursor variants; they need `CURSOR_API_KEY` or
  `GROK_BUILD_API_KEY`.
- A Cursor model without the `cursor/` prefix fails per trial (as for Gemini);
  a wrong provider silently loses the catalog price. See Decision 9.
- Mixing judge backends that serve the same model name in one job averages
  them together. See Decision 9.
- `cost_source` is a new economics field (all agents; `"pricing.toml"` for
  catalog-priced trials).
- `[[skill]]`/`[nasde.plugin]` skills also reach Claude, Codex and Gemini
  agents' `/app/.claude/skills/` through `sandbox_files` (ADR-009); Codex and
  Gemini never read that dir. Cursor 2026.12.14 does, by default, and
  de-duplicates by real file path, not skill name, so a skill there and in
  `~/.cursor/skills` was listed twice (observed 2026-12-16). nasde therefore
  skips the `/app/.claude/skills/` staging for Cursor agents (Decision 3).
- A Cursor agent no longer loads the plugins (skills, MCP servers, hooks) of
  the account behind `CURSOR_API_KEY`. Cursor's built-in skills and the
  skills in the task workspace still load, so a vanilla Cursor variant is
  not a skill-free baseline. The block relies on the CLI's undocumented
  plugin download paths, and the default install follows the latest CLI
  release; reproducible runs pin the CLI in the image with `skip_install`,
  and a version change needs a skill-list probe (Decision 11). A trial whose
  `~/.cursor/plugins/cache` or `marketplaces` already holds data fails
  instead of having it deleted. The Cursor judge runs on the host with the
  user's real `~/.cursor`, as the Claude judge uses the real `~/.claude`.
- Cursor's prices change often; the three bundled entries need re-verification
  like every other catalog entry. Pricing keys on the base slug
  (`cursor/claude-opus-5-5`), never on the rendered `-high` slug. A `cursor/*`
  model missing from the catalog falls back to Harbor's estimate, flagged by
  `cost_source`.
