# Cursor Support Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add Cursor (the Cursor Agent CLI, `cursor-agent`, now part of Grok Build) as a fourth agent family and a third judge backend, as close as possible to Claude support.

**Architecture:** A thin `ConfigurableCursor` subclass of Harbor's `CursorCli` (sandbox files, DNS fix, per-step metrics for Opik), runner wiring that mirrors the Gemini/Codex families, a `cursor` judge backend mirroring `claude_subprocess.py`, and Cursor-aware pricing (bundled list prices, no rates passed into Harbor — same as Claude, Harbor-cost fallback for unpriced `cursor/*` models with `cost_source` provenance).

**Tech Stack:** Python 3.12+, Harbor 0.27 (`harbor.agents.installed.cursor_cli`), Typer/Rich, pytest, ruff, mypy.

**Spec:** `docs/superpowers/specs/2026-11-23-cursor-support-design.md` · **ADR:** `docs/adr/015-cursor-agent-and-judge.md`

**Revised 2026-12-02:** Cursor was rebranded as Grok Build. The target stays Harbor's `CursorCli` and `cursor-agent`; the `grok` CLI and Harbor's `GrokBuild` agent are not used (ADR-015 §10, spec §8). Changes: `GROK_BUILD_API_KEY` alias (Tasks 4–6), pricing source and Grok Build Token Rate (Tasks 2, 8), CLI-name release gate (Task 10 Step 9).

## Global Constraints

- Code style (CLAUDE.md): type hints on public functions; **no comments in method bodies**; public functions first (alphabetical), then private helpers caller-before-callee; Rich console output only, no `print()`.
- Agent type string: `"cursor"`. Variant model format: `cursor/<base-slug>` (e.g. `cursor/composer-2.5`). Effort via `reasoning_effort`; keep `model` as the base slug (nasde renders the suffixed `--model` slug at run time, see Task 10 Step 6 outcome).
- Skills subdir: `cursor_skills/`. Instructions file: `AGENTS.md` → `/app/AGENTS.md`.
- Naming: keep `cursor` in every identifier after the Grok Build rebrand. Prose: "the Cursor Agent CLI (part of Grok Build)". Never target the `grok` CLI or Harbor's `GrokBuild` (ADR-015 §10).
- Auth env var: `CURSOR_API_KEY`. `GROK_BUILD_API_KEY` is an alias: copied into `CURSOR_API_KEY` only when `CURSOR_API_KEY` is unset.
- Judge base command: `cursor-agent -p --output-format json --trust --mode ask --model <model-without-cursor/-prefix>` (binary `cursor-agent`, not `agent`).
- Bundled prices: `as_of = "2026-12-02"`, `source = "https://docs.grok.com/build/agents-window/models-and-pricing"`, no Teams/Enterprise Grok Build Token Rate.
- `cost_source` values: `"pricing.toml"`, `"harbor:<extra.cost_source>"`, or `null`.
- Harbor-cost fallback applies only to models starting with `cursor/`.
- nasde never sets Harbor's `CursorCli` `pricing` kwarg — same as Claude (ADR-015 §7).
- No LLM calls in unit tests. Every e2e run requires explicit user authorization.
- Quality gates before every commit: `uv run ruff check src/ tests/ && uv run ruff format --check src/ tests/ && uv run mypy src/nasde_toolkit/ && uv run pytest -q`.

## File Structure

| File | Action | Responsibility |
|---|---|---|
| `src/nasde_toolkit/token_metrics.py` | Modify | Cursor cache-write fallback; `cost_source`; Harbor-cost fallback for `cursor/*` |
| `src/nasde_toolkit/evaluator.py` | Modify | `AssessmentSummary.cost_source`; absolute workspace/trajectory paths in the judge prompt when the Cursor judge runs in its temp cwd |
| `src/nasde_toolkit/results_exporter.py` | Modify | `metrics.json` `cost_source` |
| `src/nasde_toolkit/pricing.toml` | Modify | 3 `cursor/*` entries + header note |
| `src/nasde_toolkit/agents/configurable_cursor.py` | Create | Harbor `CursorCli` subclass |
| `src/nasde_toolkit/runner.py` | Modify | `cursor` agent family wiring, auth, `*` marker for Harbor-estimated cost |
| `src/nasde_toolkit/plugin_registration.py` | Modify | Docstrings name Cursor next to Codex/Gemini |
| `src/nasde_toolkit/cli.py` | Modify | Agent label, `--effort` help, `--eval-backend cursor` |
| `src/nasde_toolkit/evaluator_backends/cursor_subprocess.py` | Create | `cursor-agent -p` judge; `uses_context_dir` |
| `src/nasde_toolkit/evaluator_backends/__init__.py` | Modify | Register `cursor` backend |
| `scripts/export_cursor_api_key.sh`, `.ps1` | Create | Export `CURSOR_API_KEY` |
| `.claude/skills/nasde-benchmark-runner/scripts/export_cursor_api_key.sh`, `.ps1` | Create | Byte-identical bundled copies, like every other export script |
| `examples/*/variants/cursor-vanilla/` | Create | Example variants |
| Docs + skills + scaffold | Modify | User-facing documentation |
| `tests/test_token_metrics.py`, `tests/test_configurable_cursor.py`, `tests/test_configurable_agents_options.py`, `tests/test_runner.py`, `tests/test_evaluator_backends.py`, `tests/test_evaluator.py`, `tests/test_pricing.py`, `tests/test_skills_installer.py`, `tests/test_runner_economics.py` | Modify/Create | Tests |

## Review Focus

Inputs no happy-path test exercises that would bite a user; each has a test in its owning task.

1. A Cursor judge with only `append_system_prompt` or `mcp_config` set runs in an empty temp cwd: the prompt must name the workspace and trajectory by absolute path, or the judge scores an empty dir without error (Task 5: `test_resolve_artifacts_dir_*`, `test_resolve_trajectory_path_*`).
2. Judge staging fails (e.g. `mcp_config` file missing): the error propagates and no `nasde_eval_*` dir is left behind (Task 5: `test_cursor_backend_removes_context_dir_when_staging_fails`).
3. One model call streams several assistant messages: its usage lands on the last of them, where Harbor attaches the tool calls (Task 3: `test_usage_lands_on_last_assistant_step_of_a_shared_model_call`).
4. A model name with `[...]` in the "no pricing" warning prints literally, not as Rich markup (Task 1: `test_harbor_fallback_warning_prints_bracketed_model_literally`).
5. An agent-written `.cursor/hooks.json` in the trial workspace while the judge runs there with `--trust`: accepted risk (ADR-015 §6); whether it fires is measured, not assumed (Task 10 Step 8).

---

### Task 1: Economics — Cursor cache writes, `cost_source`, Harbor-cost fallback

**Files:**
- Modify: `src/nasde_toolkit/token_metrics.py`
- Modify: `src/nasde_toolkit/evaluator.py:103-125` (dataclass) and `:894-901` (`_enrich_with_economics`)
- Modify: `src/nasde_toolkit/results_exporter.py:184-208` (`_build_metrics`)
- Test: `tests/test_token_metrics.py`

**Interfaces:**
- Produces: `token_metrics.CURSOR_MODEL_PREFIX = "cursor/"`; `build_trial_economics(...)` dict gains key `"cost_source": str | None`; `AssessmentSummary.cost_source: str | None = None`; `metrics.json` key `cost_source`.

- [ ] **Step 1: Write the failing tests** — append to `tests/test_token_metrics.py`:

```python
from nasde_toolkit.pricing import ModelPrice

CURSOR_TRAJ = {
    "final_metrics": {
        "total_prompt_tokens": 1_000_000,
        "total_completion_tokens": 20_000,
        "total_cached_tokens": 900_000,
        "total_cost_usd": 0.42,
        "extra": {
            "usage_totals": {
                "inputTokens": 60_000,
                "outputTokens": 20_000,
                "cacheReadTokens": 900_000,
                "cacheWriteTokens": 40_000,
            },
            "cost_source": "litellm",
        },
    }
}

COMPOSER_PRICE = ModelPrice(input_per_1m=0.5, output_per_1m=2.5, cached_input_per_1m=0.2, as_of="2026-11-23")


def _write_traj(trial_dir: Path, traj: dict) -> None:
    (trial_dir / "agent").mkdir()
    (trial_dir / "agent" / "trajectory.json").write_text(json.dumps(traj))


def test_extract_cursor_reads_cache_writes_from_usage_totals() -> None:
    usage = extract_token_usage(CURSOR_TRAJ)
    assert usage is not None
    assert usage.cache_write_tokens == 40_000
    assert usage.cached_tokens == 900_000


def test_build_trial_economics_catalog_priced_has_pricing_toml_source(tmp_path: Path) -> None:
    _write_traj(tmp_path, CODEX_TRAJ)
    econ = build_trial_economics(tmp_path, "gpt-6.1-sol", load_pricing())
    assert econ["cost_source"] == "pricing.toml"


def test_build_trial_economics_cursor_catalog_price_wins_over_harbor(tmp_path: Path) -> None:
    _write_traj(tmp_path, CURSOR_TRAJ)
    econ = build_trial_economics(tmp_path, "cursor/composer-2.5", {"cursor/composer-2.5": COMPOSER_PRICE})
    fresh = 1_000_000 - 900_000 - 40_000
    expected = fresh / 1e6 * 0.5 + 40_000 / 1e6 * 0.5 + 900_000 / 1e6 * 0.2 + 20_000 / 1e6 * 2.5
    assert econ["cost_usd"] == pytest.approx(expected)
    assert econ["cost_source"] == "pricing.toml"
    assert econ["pricing_as_of"] == "2026-11-23"


def test_build_trial_economics_unpriced_cursor_falls_back_to_harbor(tmp_path: Path) -> None:
    _write_traj(tmp_path, CURSOR_TRAJ)
    econ = build_trial_economics(tmp_path, "cursor/some-new-model", {})
    assert econ["cost_usd"] == pytest.approx(0.42)
    assert econ["cost_source"] == "harbor:litellm"
    assert econ["pricing_as_of"] is None
    assert econ["token_usage"]["cache_write_tokens"] == 40_000


def test_build_trial_economics_unpriced_cursor_without_harbor_cost_is_none(tmp_path: Path) -> None:
    traj = json.loads(json.dumps(CURSOR_TRAJ))
    del traj["final_metrics"]["total_cost_usd"]
    _write_traj(tmp_path, traj)
    econ = build_trial_economics(tmp_path, "cursor/some-new-model", {})
    assert econ["cost_usd"] is None
    assert econ["cost_source"] is None


def test_build_trial_economics_unpriced_non_cursor_ignores_harbor_cost(tmp_path: Path) -> None:
    _write_traj(tmp_path, CURSOR_TRAJ)
    econ = build_trial_economics(tmp_path, "claude-haiku-5-5", {})
    assert econ["cost_usd"] is None
    assert econ["cost_source"] is None


def test_harbor_fallback_warning_prints_bracketed_model_literally(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_traj(tmp_path, CURSOR_TRAJ)
    build_trial_economics(tmp_path, "cursor/[beta]-model", {})
    out = capsys.readouterr().out
    assert "[beta]" in out
    assert "harbor:litellm" in out
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_token_metrics.py -q`
Expected: FAIL — `KeyError: 'cost_source'` and cache-write assertion `0 == 40000`.

- [ ] **Step 3: Implement in `src/nasde_toolkit/token_metrics.py`**

Update the module docstring line for cache writes to:
```
  cache_write = extra.total_cache_creation_input_tokens  (Claude)
                or extra.usage_totals.cacheWriteTokens   (Cursor)
```
and append to the docstring: `Cursor models (``cursor/*``) missing from the catalog fall back to Harbor's own trajectory cost (``final_metrics.total_cost_usd``); ``cost_source`` records where every figure came from (ADR-015).`

Add imports and constants below the existing imports:

```python
from rich.console import Console
from rich.markup import escape

console = Console()

CURSOR_MODEL_PREFIX = "cursor/"
```

Replace the `cache_write_tokens` line in `extract_token_usage`:

```python
    cache_write_tokens = _cache_write_tokens(extra)
```

Replace `build_trial_economics` and `_empty_economics`, and add helpers (order: `build_trial_economics` stays in the public block; helpers after `read_trajectory`… keep private helpers at the bottom, caller before callee):

```python
def build_trial_economics(
    trial_dir: Path,
    model: str,
    pricing: dict[str, ModelPrice],
) -> dict:
    """Assemble the economics block for one trial (used by run and export paths).

    Only raw, baseline-invariant signals are recorded — token volumes, USD cost,
    the price catalog date and the cost's source. Quality-vs-cost comparison is a
    Pareto front over these raw axes (in the nasde-benchmark-runner skill), not a
    scalar score/cost ratio whose zero point is arbitrary. See ADR-011. A Cursor
    model absent from the catalog uses Harbor's trajectory cost (ADR-015).
    """
    trajectory = read_trajectory(trial_dir)
    usage = extract_token_usage(trajectory) if trajectory is not None else None
    if trajectory is None or usage is None:
        return _empty_economics(model)
    if model not in pricing and model.startswith(CURSOR_MODEL_PREFIX):
        return _harbor_estimated_economics(model, usage, trajectory)
    cost_usd = compute_cost_usd(
        usage.input_tokens,
        usage.output_tokens,
        model,
        pricing,
        cache_read_tokens=usage.cached_tokens,
        cache_write_tokens=usage.cache_write_tokens,
    )
    return {
        "model_name": model,
        "token_usage": asdict(usage),
        "cost_usd": cost_usd,
        "pricing_as_of": pricing_as_of(model, pricing) if cost_usd is not None else None,
        "cost_source": "pricing.toml" if cost_usd is not None else None,
    }
```

```python
def _cache_write_tokens(extra: dict) -> int:
    claude_writes = extra.get("total_cache_creation_input_tokens")
    if claude_writes:
        return int(claude_writes)
    usage_totals = extra.get("usage_totals") or {}
    return int(usage_totals.get("cacheWriteTokens", 0) or 0)


def _harbor_estimated_economics(model: str, usage: TokenUsage, trajectory: dict) -> dict:
    final_metrics = trajectory.get("final_metrics") or {}
    cost_usd = final_metrics.get("total_cost_usd")
    harbor_source = (final_metrics.get("extra") or {}).get("cost_source", "unknown")
    cost_source = f"harbor:{harbor_source}" if cost_usd is not None else None
    outcome = f"using Harbor estimate ({escape(cost_source)})" if cost_source else "cost left unset"
    console.print(
        f"  [yellow]No pricing for model {escape(repr(model))} in pricing.toml — {outcome}. "
        f"Add it to pricing.toml for catalog-priced cost.[/yellow]"
    )
    return {
        "model_name": model,
        "token_usage": asdict(usage),
        "cost_usd": cost_usd,
        "pricing_as_of": None,
        "cost_source": cost_source,
    }


def _empty_economics(model: str) -> dict:
    return {
        "model_name": model,
        "token_usage": None,
        "cost_usd": None,
        "pricing_as_of": None,
        "cost_source": None,
    }
```

- [ ] **Step 4: Thread `cost_source` into both write paths**

`src/nasde_toolkit/evaluator.py` — add to `AssessmentSummary` after `pricing_as_of`:
```python
    cost_source: str | None = None
```
and to `_enrich_with_economics` after the `pricing_as_of` line:
```python
    summary.cost_source = economics["cost_source"]
```

`src/nasde_toolkit/results_exporter.py` — in `_build_metrics`, after `"pricing_as_of": economics["pricing_as_of"],` add:
```python
        "cost_source": economics["cost_source"],
```

- [ ] **Step 5: Run tests**

Run: `uv run pytest tests/test_token_metrics.py tests/test_evaluator.py tests/test_results_exporter.py tests/test_runner_economics.py -q`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add src/nasde_toolkit/token_metrics.py src/nasde_toolkit/evaluator.py src/nasde_toolkit/results_exporter.py tests/test_token_metrics.py
git commit -m "feat(economics): cost_source provenance, Cursor cache writes, Harbor-cost fallback for cursor/* models"
```

---

### Task 2: Bundled Cursor prices

**Files:**
- Modify: `src/nasde_toolkit/pricing.toml` (header comment + 3 entries at end)
- Test: `tests/test_pricing.py`

**Interfaces:**
- Produces: catalog keys `cursor/composer-2.5`, `cursor/claude-opus-5-5`, `cursor/claude-sonnet-5-5`.

- [ ] **Step 1: Write the failing test** — append to `tests/test_pricing.py`:

```python
def test_bundled_cursor_entries_use_cursor_list_rates() -> None:
    pricing = load_pricing()
    composer = pricing["cursor/composer-2.5"]
    assert (composer.input_per_1m, composer.cached_input_per_1m, composer.output_per_1m) == (0.5, 0.2, 2.5)
    assert composer.cache_write_per_1m is None
    opus = pricing["cursor/claude-opus-5-5"]
    assert (opus.input_per_1m, opus.cache_write_per_1m, opus.cached_input_per_1m, opus.output_per_1m) == (
        4.0,
        5.0,
        0.20,
        20.0,
    )
    sonnet = pricing["cursor/claude-sonnet-5-5"]
    assert (sonnet.input_per_1m, sonnet.cache_write_per_1m, sonnet.cached_input_per_1m, sonnet.output_per_1m) == (
        2.0,
        2.5,
        0.10,
        10.0,
    )
    assert {p.as_of for p in (composer, opus, sonnet)} == {"2026-12-02"}
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/test_pricing.py::test_bundled_cursor_entries_use_cursor_list_rates -q`
Expected: FAIL with `KeyError: 'cursor/composer-2.5'`

- [ ] **Step 3: Add entries** — append to the header comment block of `src/nasde_toolkit/pricing.toml` (before the first `[models.…]`):

```toml
#
# Cursor (cursor/*) entries are the published list rates for models run
# through the Cursor Agent CLI, cursor-agent (ADR-015). Cursor is now Grok
# Build; the rates live at docs.grok.com/build. Included models (Composer)
# draw from the plan's weekly pool first; these are the rates beyond it.
# Third-party models bill at the listed API rates, whose cache write is 1.25x
# input — NOT the 2x 1-hour rate of the direct claude-* entries above. Teams /
# Enterprise plans add a "Grok Build Token Rate" (formerly "Cursor Token
# Rate") of +$0.25/M on input, output and cached tokens for eligible
# third-party models; it is plan-specific and NOT included —
# add it via a project or ~/.nasde pricing.toml override (ADR-013). Keys use the
# base slug; set effort with reasoning_effort, not Cursor's -low/-high slugs.
# A cursor/* model missing here falls back to Harbor's own estimate
# (cost_source = "harbor:...").
```

Append at the end of the file:

```toml

[models."cursor/composer-2.5"]
input_per_1m = 0.5
output_per_1m = 2.5
cached_input_per_1m = 0.2
as_of = "2026-12-02"
source = "https://docs.grok.com/build/agents-window/models-and-pricing"

[models."cursor/claude-opus-5-5"]
input_per_1m = 4.0
output_per_1m = 20.0
cached_input_per_1m = 0.20
cache_write_per_1m = 5.0
as_of = "2026-12-02"
source = "https://docs.grok.com/build/agents-window/models-and-pricing"

[models."cursor/claude-sonnet-5-5"]
input_per_1m = 2.0
output_per_1m = 10.0
cached_input_per_1m = 0.10
cache_write_per_1m = 2.5
as_of = "2026-12-02"
source = "https://docs.grok.com/build/agents-window/models-and-pricing"
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_pricing.py tests/test_pricing_report.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/nasde_toolkit/pricing.toml tests/test_pricing.py
git commit -m "feat(pricing): bundle Cursor list prices for composer-2.5 and Claude 5.5 via Cursor"
```

---

### Task 3: `ConfigurableCursor` agent

**Files:**
- Create: `src/nasde_toolkit/agents/configurable_cursor.py`
- Create: `tests/test_configurable_cursor.py`
- Modify: `tests/test_configurable_agents_options.py:15-22`

**Interfaces:**
- Consumes: Harbor `CursorCli` (`_build_agent_step`, `_apply_tool_call_event`, `_convert_events_to_trajectory`, `_resolve_pricing_rates`, `_cost_from_token_rates`).
- Produces: `nasde_toolkit.agents.configurable_cursor:ConfigurableCursor`, `name() == "configurable-cursor-cli"`, kwargs `sandbox_files`, `pricing` (inherited from `CursorCli`; nasde never sets it), `reasoning_effort`.

- [ ] **Step 1: Write the failing tests** — create `tests/test_configurable_cursor.py`:

```python
"""Tests for ConfigurableCursor agent."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nasde_toolkit.agents.configurable_cursor import ConfigurableCursor

MODEL = "cursor/composer-2.5"

EVENTS = [
    {"type": "system", "subtype": "init", "apiKeySource": "env", "cwd": "/app", "session_id": "s1",
     "model": "composer-2.5", "permissionMode": "default"},
    {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "do it"}]}, "session_id": "s1"},
    {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "ok"}]},
     "session_id": "s1", "model_call_id": "m1", "timestamp_ms": 1_700_000_000_000},
    {"type": "usage", "subtype": "model_call", "model_call_id": "m1", "session_id": "s1",
     "usage": {"inputTokens": 100, "outputTokens": 50, "cacheReadTokens": 1_000, "cacheWriteTokens": 200}},
    {"type": "tool_call", "subtype": "completed", "call_id": "c1", "tool_call": {"readToolCall": {"args": {}}},
     "session_id": "s1", "model_call_id": "m2", "timestamp_ms": 1_700_000_001_000},
    {"type": "usage", "subtype": "model_call", "model_call_id": "m2", "session_id": "s1",
     "usage": {"inputTokens": 10, "outputTokens": 5, "cacheReadTokens": 2_000, "cacheWriteTokens": 0}},
    {"type": "result", "subtype": "success", "duration_ms": 10, "duration_api_ms": 10, "is_error": False,
     "result": "done", "session_id": "s1",
     "usage": {"inputTokens": 110, "outputTokens": 55, "cacheReadTokens": 3_000, "cacheWriteTokens": 200}},
]


def _agent(**kwargs: object) -> ConfigurableCursor:
    return ConfigurableCursor(logs_dir=Path("/tmp/logs"), model_name=MODEL, **kwargs)


def test_name_returns_configurable_cursor_cli() -> None:
    assert ConfigurableCursor.name() == "configurable-cursor-cli"


def test_constructor_stores_sandbox_files() -> None:
    files = {"/app/AGENTS.md": "/tmp/AGENTS.md"}
    assert _agent(sandbox_files=files)._sandbox_files == files


def test_constructor_defaults_to_empty_sandbox_files() -> None:
    assert _agent()._sandbox_files == {}


def test_setup_calls_dns_fix_then_upload_then_parent() -> None:
    agent = _agent(sandbox_files={"/app/AGENTS.md": __file__})
    env = AsyncMock()
    env.exec.return_value = MagicMock(return_code=0, stderr="")

    with patch.object(ConfigurableCursor.__bases__[0], "setup", new_callable=AsyncMock) as mock_parent_setup:
        asyncio.run(agent.setup(env))

    dns_call = env.exec.call_args_list[0]
    cmd = dns_call.kwargs.get("command", dns_call.args[0] if dns_call.args else "")
    assert "api2.cursor.sh" in cmd
    mock_parent_setup.assert_awaited_once_with(env)
    assert env.upload_file.await_count == 1


def test_upload_raises_on_missing_source() -> None:
    agent = _agent(sandbox_files={"/app/AGENTS.md": "/nonexistent/path.md"})
    env = AsyncMock()
    env.exec.return_value = MagicMock(return_code=0, stderr="")
    with (
        patch.object(ConfigurableCursor.__bases__[0], "setup", new_callable=AsyncMock),
        pytest.raises(FileNotFoundError, match="does not exist"),
    ):
        asyncio.run(agent.setup(env))


def test_trajectory_steps_get_per_call_metrics_and_cost() -> None:
    agent = _agent(pricing={"input": 0.5, "output": 2.5, "cache_read": 0.2})
    trajectory = agent._convert_events_to_trajectory(EVENTS)
    agent_steps = [s for s in trajectory.steps if s.source == "agent"]
    assert len(agent_steps) == 2

    first = agent_steps[0].metrics
    assert first is not None
    assert first.prompt_tokens == 100 + 1_000 + 200
    assert first.completion_tokens == 50
    assert first.cached_tokens == 1_000
    assert first.cost_usd == pytest.approx((100 * 0.5 + 200 * 0.5 + 1_000 * 0.2 + 50 * 2.5) / 1e6)

    second = agent_steps[1].metrics
    assert second is not None
    assert second.prompt_tokens == 10 + 2_000
    assert second.cost_usd == pytest.approx((10 * 0.5 + 2_000 * 0.2 + 5 * 2.5) / 1e6)


def test_trajectory_steps_without_rates_have_tokens_but_no_cost() -> None:
    agent = _agent()
    with patch.object(ConfigurableCursor, "_resolve_pricing_rates", return_value=None):
        trajectory = agent._convert_events_to_trajectory(EVENTS)
    first = next(s for s in trajectory.steps if s.source == "agent").metrics
    assert first is not None
    assert first.prompt_tokens == 1_300
    assert first.cost_usd is None


def test_user_steps_get_no_metrics() -> None:
    trajectory = _agent()._convert_events_to_trajectory(EVENTS)
    assert all(s.metrics is None for s in trajectory.steps if s.source == "user")


def test_usage_lands_on_last_assistant_step_of_a_shared_model_call() -> None:
    second_message = {**EVENTS[2], "message": {"role": "assistant", "content": [{"type": "text", "text": "more"}]}}
    events = [*EVENTS[:3], second_message, EVENTS[3], EVENTS[-1]]
    trajectory = _agent()._convert_events_to_trajectory(events)
    first, second = [s for s in trajectory.steps if s.source == "agent"]
    assert first.metrics is None
    assert second.metrics is not None
    assert second.metrics.prompt_tokens == 100 + 1_000 + 200
```

Harbor's `_convert_events_to_trajectory` overwrites `call_id_map[model_call_id]` on every assistant message, so a model call's tool calls attach to its **last** assistant step; usage must land on the same step.

Add Cursor to `AGENT_CASES` in `tests/test_configurable_agents_options.py`:

```python
from nasde_toolkit.agents.configurable_cursor import ConfigurableCursor
...
    (ConfigurableCursor, "cursor/composer-2.5", "/app/AGENTS.md"),
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_configurable_cursor.py tests/test_configurable_agents_options.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'nasde_toolkit.agents.configurable_cursor'`

- [ ] **Step 3: Implement** — create `src/nasde_toolkit/agents/configurable_cursor.py`:

```python
"""Configurable Cursor CLI agent for Harbor evaluations.

Harbor's built-in CursorCli handles installing ``cursor-agent``, command
construction (``--yolo`` also auto-approves MCP servers), stream-json →
trajectory conversion, MCP registration (``~/.cursor/mcp.json``), native skill
injection (``config.agent.skills`` → ``~/.cursor/skills``), reasoning effort
(``model[effort=X]``) and cost estimation (its ``pricing`` kwarg, then a built-in
table, then LiteLLM). What CursorCli lacks:

1. A mechanism to inject arbitrary files (e.g. AGENTS.md) into the sandbox
   before the agent starts — ``sandbox_files``, as for ConfigurableClaude.
2. Per-step token/cost ``metrics``. CursorCli fills only ``final_metrics``, so
   nasde's deferred Opik span patch (ADR-006) never emitted Cursor agent spans.
   ``cursor-agent`` reports usage per model call (``type: usage``,
   ``subtype: model_call``); this class attaches it to the matching step so
   Opik gets per-step tokens and cost, as it does for Claude (ADR-015).

Usage in harbor_config.json::

    {
      "agents": [{
        "import_path": "nasde_toolkit.agents.configurable_cursor:ConfigurableCursor",
        "model_name": "cursor/composer-2.5",
        "kwargs": {
          "sandbox_files": {
            "/app/AGENTS.md": "path/to/AGENTS.md"
          }
        }
      }]
    }
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from harbor.agents.installed.cursor_cli import (
    CursorAssistantMessage,
    CursorCli,
    CursorCliOptions,
    CursorThinkingBlock,
    CursorToolCall,
)
from harbor.environments.base import BaseEnvironment
from harbor.models.trajectories import Metrics, Step, Trajectory
from pydantic import Field

logger = logging.getLogger(__name__)

_DNS_FIX_COMMAND = (
    "timeout 5 getent hosts api2.cursor.sh >/dev/null 2>&1"
    " || printf 'nameserver 8.8.8.8\\nnameserver 1.1.1.1\\n' > /etc/resolv.conf"
)

_USAGE_KEYS = ("inputTokens", "outputTokens", "cacheReadTokens", "cacheWriteTokens")


class ConfigurableCursorOptions(CursorCliOptions):
    """CursorCliOptions plus nasde's ``sandbox_files`` kwarg.

    Harbor's preflight validates raw kwargs against ``options_model`` with
    ``extra="forbid"`` before the agent is constructed, so every nasde kwarg
    must be declared here. The field has no ``Cli``/``Env`` annotation and is
    therefore never rendered into the agent command or environment.
    """

    sandbox_files: dict[str, str] | None = Field(
        default=None,
        description="Container path -> host file path, uploaded into the sandbox during setup().",
    )


class ConfigurableCursor(CursorCli):
    """CursorCli with declarative file injection and per-step metrics.

    Args:
        sandbox_files: Mapping of container paths to host-relative file paths.
            Each entry is uploaded into the sandbox during setup() before
            the agent starts. Paths are resolved relative to CWD.
    """

    options_model = ConfigurableCursorOptions

    def __init__(
        self,
        sandbox_files: dict[str, str] | None = None,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._sandbox_files = sandbox_files or {}
        self._model_call_step_ids: dict[str, int] = {}

    @staticmethod
    def name() -> str:
        return "configurable-cursor-cli"

    async def setup(self, environment: BaseEnvironment) -> None:
        """Fix cloud DNS, upload files, then run base setup (installs cursor-agent)."""
        await self._ensure_dns_resolution(environment)
        await self._upload_sandbox_files(environment)
        await super().setup(environment)

    def _build_agent_step(
        self,
        event: CursorAssistantMessage,
        step_id: int,
        thinking: list[CursorThinkingBlock],
    ) -> Step:
        if event.model_call_id is not None:
            self._model_call_step_ids[event.model_call_id] = step_id
        return super()._build_agent_step(event, step_id, thinking)

    def _apply_tool_call_event(self, event: CursorToolCall, step: Step) -> None:  # type: ignore[override]
        self._model_call_step_ids.setdefault(event.model_call_id, step.step_id)
        CursorCli._apply_tool_call_event(event, step)

    def _convert_events_to_trajectory(self, events: list[dict[str, Any]]) -> Trajectory:
        self._model_call_step_ids = {}
        trajectory = super()._convert_events_to_trajectory(events)
        self._attach_step_metrics(trajectory, events)
        return trajectory

    def _attach_step_metrics(self, trajectory: Trajectory, events: list[dict[str, Any]]) -> None:
        usage_by_step = _sum_model_call_usage_by_step(events, self._model_call_step_ids)
        resolved = self._resolve_pricing_rates()
        for step in trajectory.steps:
            usage = usage_by_step.get(step.step_id)
            if usage is None:
                continue
            step.metrics = Metrics(
                prompt_tokens=usage["inputTokens"] + usage["cacheReadTokens"] + usage["cacheWriteTokens"],
                completion_tokens=usage["outputTokens"],
                cached_tokens=usage["cacheReadTokens"],
                cost_usd=self._cost_from_token_rates(usage, resolved[0]) if resolved else None,
            )

    async def _ensure_dns_resolution(self, environment: BaseEnvironment) -> None:
        """Prepend public DNS resolvers if the cloud sandbox cannot reach Cursor's API."""
        result = await environment.exec(command=_DNS_FIX_COMMAND)
        if result.return_code == 0:
            logger.debug("DNS resolution fix applied")
        else:
            logger.warning("DNS resolution fix failed: %s", result.stderr)

    async def _upload_sandbox_files(self, environment: BaseEnvironment) -> None:
        for target_path, source_path in self._sandbox_files.items():
            resolved = Path(source_path).resolve()
            if not resolved.is_file():
                raise FileNotFoundError(
                    f"sandbox_files: source '{source_path}' (resolved to '{resolved}') does not exist"
                )
            parent_dir = str(Path(target_path).parent)
            await environment.exec(command=f"mkdir -p {parent_dir}")
            await environment.upload_file(source_path=resolved, target_path=target_path)


def _sum_model_call_usage_by_step(
    events: list[dict[str, Any]],
    model_call_step_ids: dict[str, int],
) -> dict[int, dict[str, int]]:
    totals: dict[int, dict[str, int]] = {}
    for event in events:
        if event.get("type") != "usage" or event.get("subtype") != "model_call":
            continue
        step_id = model_call_step_ids.get(str(event.get("model_call_id", "")))
        usage = event.get("usage")
        if step_id is None or not isinstance(usage, dict):
            continue
        bucket = totals.setdefault(step_id, dict.fromkeys(_USAGE_KEYS, 0))
        for key in _USAGE_KEYS:
            bucket[key] += int(usage.get(key) or 0)
    return totals
```

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_configurable_cursor.py tests/test_configurable_agents_options.py tests/test_opik_step_patch.py -q`
Expected: PASS. If mypy later flags the `_apply_tool_call_event` override differently, keep the targeted `# type: ignore[override]` only.

- [ ] **Step 5: Commit**

```bash
git add src/nasde_toolkit/agents/configurable_cursor.py tests/test_configurable_cursor.py tests/test_configurable_agents_options.py
git commit -m "feat(agents): ConfigurableCursor with sandbox_files and per-step Opik metrics"
```

---

### Task 4: Runner + CLI wiring for the `cursor` agent family

**Files:**
- Modify: `src/nasde_toolkit/runner.py` — `_ensure_auth` (:253), `_collect_native_skill_dirs` docstring (:383), `_warn_if_skill_frontmatter_malformed` message (:440), `_AGENT_SKILLS_SUBDIR` (:380), `_VALID_AGENT_TYPES` (:448), `load_variant_config` docstring (:455), `_agent_import_path` (:524), new `_is_cursor_agent` (after :537), `_agent_type_from_import_path` (:749), `_short_label` (:1285)
- Modify: `src/nasde_toolkit/cli.py:198-202` (`--effort` help), `:770` (agent labels)
- Test: `tests/test_runner.py`

**Interfaces:**
- Consumes: `ConfigurableCursor` import path.
- Produces: `runner._is_cursor_agent(import_path: str | None) -> bool`. The merged Harbor config carries no `pricing` kwarg for Cursor agents (same as Claude).

- [ ] **Step 1: Write the failing tests** — append to `tests/test_runner.py` (add `_is_cursor_agent` to the `from nasde_toolkit.runner import (...)` list):

```python
# ---------------------------------------------------------------------------
# cursor agent family
# ---------------------------------------------------------------------------

CURSOR_PATH = "nasde_toolkit.agents.configurable_cursor:ConfigurableCursor"


def test_load_variant_agent_type_cursor(tmp_path: Path) -> None:
    (tmp_path / "variant.toml").write_text('agent = "cursor"\nmodel = "cursor/composer-2.5"')
    assert load_variant_agent_type(tmp_path) == "cursor"


def test_is_cursor_agent() -> None:
    assert _is_cursor_agent(CURSOR_PATH)
    assert _is_cursor_agent("harbor.agents.installed.cursor_cli:CursorCli")
    assert not _is_cursor_agent("nasde_toolkit.agents.configurable_claude:ConfigurableClaude")
    assert not _is_cursor_agent(None)


def test_generate_harbor_config_cursor_variant_with_skills(tmp_path: Path) -> None:
    variant_dir = tmp_path / "variants" / "cursor-skilled"
    variant_dir.mkdir(parents=True)
    (variant_dir / "AGENTS.md").write_text("# Cursor")
    (variant_dir / "variant.toml").write_text('agent = "cursor"')
    skill_dir = variant_dir / "cursor_skills" / "tactical-ddd"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("---\nname: tactical-ddd\ndescription: x\n---\n")

    _generate_harbor_config(variant_dir, "cursor-skilled")

    agent = json.loads((variant_dir / "harbor_config.json").read_text())["agents"][0]
    assert agent["import_path"] == CURSOR_PATH
    assert "/app/AGENTS.md" in agent["kwargs"]["sandbox_files"]
    assert not any(".cursor/skills" in k for k in agent["kwargs"]["sandbox_files"])
    assert agent["skills"] == [str(skill_dir.resolve())]


def test_ensure_auth_cursor_with_api_key() -> None:
    with patch.dict("os.environ", {"CURSOR_API_KEY": "key_test"}, clear=True):
        _ensure_auth(CURSOR_PATH)


def test_ensure_auth_cursor_bridges_grok_build_api_key() -> None:
    with patch.dict("os.environ", {"GROK_BUILD_API_KEY": "key_grok"}, clear=True):
        _ensure_auth(CURSOR_PATH)
        assert os.environ["CURSOR_API_KEY"] == "key_grok"


def test_ensure_auth_cursor_key_wins_over_grok_build_key() -> None:
    with patch.dict("os.environ", {"CURSOR_API_KEY": "key_cursor", "GROK_BUILD_API_KEY": "key_grok"}, clear=True):
        _ensure_auth(CURSOR_PATH)
        assert os.environ["CURSOR_API_KEY"] == "key_cursor"


def test_ensure_auth_cursor_missing_raises(capsys: pytest.CaptureFixture[str]) -> None:
    with patch.dict("os.environ", {}, clear=True), pytest.raises(SystemExit):
        _ensure_auth(CURSOR_PATH)
    out = capsys.readouterr().out
    assert "CURSOR_API_KEY" in out
    assert "GROK_BUILD_API_KEY" in out
    assert ".env" in out
    assert "export_cursor_api_key.sh" in out


def _cursor_project(tmp_project: ProjectConfig) -> Path:
    variant_config_path = tmp_project.project_dir / "variants" / "vanilla" / "harbor_config.json"
    config = json.loads(variant_config_path.read_text())
    config["agents"][0]["import_path"] = CURSOR_PATH
    variant_config_path.write_text(json.dumps(config))
    return variant_config_path


def test_build_merged_config_passes_no_pricing_kwarg_for_cursor(tmp_project: ProjectConfig) -> None:
    result = _build_merged_config(
        config=tmp_project,
        variant_config_path=_cursor_project(tmp_project),
        variant_name="vanilla",
        model="cursor/composer-2.5",
        timeout_sec=None,
        tasks_filter=None,
    )
    agent = result["agents"][0]
    assert agent["import_path"] == CURSOR_PATH
    assert "pricing" not in agent.get("kwargs", {})
```

The last test pins ADR-015 §7: nasde passes no catalog rates into Harbor for Cursor, as for Claude.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_runner.py -q -k cursor`
Expected: FAIL — `ImportError: cannot import name '_is_cursor_agent'`.

- [ ] **Step 3: Implement runner changes**

`_ensure_auth` — insert after the Gemini block, before the Claude check:

```python
    if _is_cursor_agent(agent_import_path):
        if not os.environ.get("CURSOR_API_KEY") and os.environ.get("GROK_BUILD_API_KEY"):
            os.environ["CURSOR_API_KEY"] = os.environ["GROK_BUILD_API_KEY"]
        if os.environ.get("CURSOR_API_KEY"):
            return
        console.print(
            "[red]ERROR: Set CURSOR_API_KEY or GROK_BUILD_API_KEY (export it or add it to .env in the "
            "benchmark project dir or its parent), or run 'source scripts/export_cursor_api_key.sh'[/red]"
        )
        raise SystemExit(1)
```

The `GROK_BUILD_API_KEY` copy mirrors the Codex block's `CODEX_API_KEY` → `OPENAI_API_KEY`: `cursor-agent` accepts either name since the Grok Build rebrand, but Harbor's `CursorCli` checks only `CURSOR_API_KEY` (ADR-015 §5). Harbor forwards `CURSOR_API_KEY` from the host environment into the sandbox, so setting it in `os.environ` here is enough. If `tests/test_runner.py` does not import `os` yet, add it.

`_load_env_file` runs before `_ensure_auth` (`runner.py:75`, `:83`), so a key kept in `.env` passes this check without the script. It reads only the first `.env` found (project dir, else parent), so a parent key is ignored when the project dir has its own `.env`.

Constants:

```python
_AGENT_SKILLS_SUBDIR = {"codex": "agents_skills", "gemini": "gemini_skills", "cursor": "cursor_skills"}
...
_VALID_AGENT_TYPES = {"claude", "codex", "gemini", "cursor"}
```

`_agent_import_path` — add before the Claude fallback:

```python
    if agent_type == "cursor":
        return "nasde_toolkit.agents.configurable_cursor:ConfigurableCursor"
```

New predicate after `_is_gemini_agent`:

```python
def _is_cursor_agent(agent_import_path: str | None) -> bool:
    return bool(agent_import_path and "cursor" in agent_import_path.lower())
```

`_agent_type_from_import_path` — add after the Gemini branch:

```python
    if _is_cursor_agent(import_path):
        return "cursor"
```

`_build_merged_config` is not changed: no `pricing` kwarg for Cursor (ADR-015 §7). Harbor's trajectory cost comes from Harbor's own resolution; nasde's `cost_usd` comes from the catalog (Task 1).

Docstring/message updates (text only):
- `load_variant_config`: `an ``agent`` field set to ``"claude"``, ``"codex"``, ``"gemini"`` or ``"cursor"``.`
- `_collect_native_skill_dirs`: mention `~/.cursor/skills` for Cursor alongside Codex/Gemini.
- `_warn_if_skill_frontmatter_malformed`: `Codex/Gemini/Cursor may refuse to register the skill`.

Sweep for every other agent-family enumeration the list above misses:

```bash
rg -n -i 'codex.{0,40}gemini|gemini.{0,40}codex' src/nasde_toolkit
```

Add Cursor wherever a hit lists the families (known: `plugin_registration.py` docstrings, the `_refresh_agent_skills` docstring). Leave hits that are not a list of families alone. Re-run; every remaining hit names Cursor or is not a family list.

`_short_label`:

```python
    short_agent = (
        agent.removeprefix("claude-").removeprefix("codex-").removeprefix("gemini-").removeprefix("cursor-")
    )
    short_agent = short_agent.replace("ntcoding-tactical-ddd-", "").replace("ntcoding-tactical-ddd", "tactical-ddd")
    short_model = model.removeprefix("claude-").removeprefix("google/").removeprefix("cursor/")
```

- [ ] **Step 4: CLI changes** in `src/nasde_toolkit/cli.py`

`--effort` help string:

```python
        help="Reasoning-effort override, passed straight to the agent (the agent validates it). "
        "Typical levels — claude: low/medium/high/xhigh/max; codex: none/minimal/low/medium/high/xhigh; "
        "gemini: minimal/low/medium/high; cursor: low/medium/high/xhigh/max. "
        "Default: variant.toml reasoning_effort, else Harbor family default.",
```

Agent labels:

```python
    agent_labels = {"codex": "Codex (OpenAI)", "gemini": "Gemini CLI (Google)", "cursor": "Cursor Agent CLI"}
```

- [ ] **Step 5: Run tests**

Run: `uv run pytest tests/test_runner.py tests/test_runner_skills.py tests/test_runner_economics.py tests/test_cli.py -q`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add src/nasde_toolkit/runner.py src/nasde_toolkit/cli.py src/nasde_toolkit/plugin_registration.py tests/test_runner.py
git commit -m "feat(runner): cursor agent family — auth, native skills"
```

---

### Task 5: `cursor` judge backend

**Files:**
- Create: `src/nasde_toolkit/evaluator_backends/cursor_subprocess.py`
- Modify: `src/nasde_toolkit/evaluator_backends/__init__.py`
- Modify: `src/nasde_toolkit/cli.py:85-93` (`_override_eval_judge`) and the `--eval-backend` option help text (search `eval-backend`)
- Modify: `src/nasde_toolkit/evaluator.py` — the judge prompt's workspace and trajectory hints (`artifacts_dir` near `:309`, the existing `_resolve_trajectory_path` near `:551`)
- Test: `tests/test_evaluator_backends.py`, `tests/test_evaluator.py`

**Interfaces:**
- Consumes: `EvaluationConfig`, `AGENT_DIFF_FILENAME`, `claude_subprocess._extract_result_text`, `claude_subprocess._resolve_path`.
- Produces: `CursorSubprocessBackend` (satisfies `EvaluatorBackend` protocol), `create_backend(EvaluationConfig(backend="cursor"))`; `cursor_subprocess.uses_context_dir(eval_config: EvaluationConfig) -> bool` (true only for `backend == "cursor"` with `skills_dir`, `mcp_config` or `append_system_prompt` set); `evaluator._resolve_artifacts_dir(workspace_path: Path, eval_config: EvaluationConfig) -> str | None`; the existing `evaluator._resolve_trajectory_path(trial_dir: Path, eval_config: EvaluationConfig) -> str | None` keeps its signature and its two `None` gates.

- [ ] **Step 1: Write the failing tests** — append to `tests/test_evaluator_backends.py` (add `asyncio`, `AsyncMock`, `patch` to its imports if missing):

```python
import asyncio
from unittest.mock import AsyncMock, patch

from nasde_toolkit.evaluator_backends.cursor_subprocess import CursorSubprocessBackend, uses_context_dir


def test_create_backend_returns_cursor_when_configured() -> None:
    backend = create_backend(EvaluationConfig(backend="cursor"))
    assert isinstance(backend, CursorSubprocessBackend)
    assert isinstance(backend, EvaluatorBackend)


def test_cursor_backend_validate_cli_installed_fails_with_install_hint(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("nasde_toolkit.evaluator_backends.cursor_subprocess.shutil.which", lambda _: None)
    with pytest.raises(SystemExit):
        CursorSubprocessBackend().validate_cli_installed()
    out = capsys.readouterr().out
    assert "cursor-agent" in out
    assert "--without-eval" in out


def test_cursor_backend_validate_auth_tolerates_missing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CURSOR_API_KEY", raising=False)
    monkeypatch.delenv("GROK_BUILD_API_KEY", raising=False)
    CursorSubprocessBackend().validate_auth()


def test_cursor_backend_validate_auth_accepts_grok_build_key(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("CURSOR_API_KEY", raising=False)
    monkeypatch.setenv("GROK_BUILD_API_KEY", "key_grok")
    CursorSubprocessBackend().validate_auth()
    assert capsys.readouterr().out == ""


def test_cursor_backend_builds_read_only_command(tmp_path: Path) -> None:
    cmd = CursorSubprocessBackend()._build_command(
        eval_config=EvaluationConfig(backend="cursor", model="cursor/claude-opus-5-5"),
        trial_dir=None,
    )
    assert cmd[:2] == ["cursor-agent", "-p"]
    assert cmd[cmd.index("--output-format") + 1] == "json"
    assert cmd[cmd.index("--mode") + 1] == "ask"
    assert "--trust" in cmd
    assert cmd[cmd.index("--model") + 1] == "claude-opus-5-5"
    assert "--max-turns" not in cmd
    assert "--add-dir" not in cmd


def test_cursor_backend_command_includes_add_dir_for_agent_diff(tmp_path: Path) -> None:
    trial_dir = tmp_path / "trial"
    trial_dir.mkdir()
    (trial_dir / "agent_changes.diff").write_text("diff --git a/x b/x\n", encoding="utf-8")
    cmd = CursorSubprocessBackend()._build_command(eval_config=EvaluationConfig(), trial_dir=trial_dir)
    assert cmd[cmd.index("--add-dir") + 1] == str(trial_dir)


def _run_cursor_judge(
    backend: CursorSubprocessBackend, workspace: Path, eval_config: EvaluationConfig, project_root: Path
) -> AsyncMock:
    with (
        patch.object(backend, "validate_cli_installed"),
        patch.object(backend, "_run_subprocess", new_callable=AsyncMock, return_value="{}") as run,
    ):
        asyncio.run(backend.run_evaluation("judge this", workspace, eval_config, project_root))
    return run


def test_cursor_backend_no_context_options_runs_in_workspace(tmp_path: Path) -> None:
    run = _run_cursor_judge(CursorSubprocessBackend(), tmp_path, EvaluationConfig(backend="cursor"), tmp_path)
    cmd, cwd, _env = run.await_args.args
    assert cwd == tmp_path
    assert "--add-dir" not in cmd


def test_cursor_backend_context_option_runs_in_temp_cwd_and_removes_it(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    eval_config = EvaluationConfig(backend="cursor", append_system_prompt="Be strict.")

    run = _run_cursor_judge(CursorSubprocessBackend(), workspace, eval_config, tmp_path)

    cmd, cwd, _env = run.await_args.args
    assert cwd != workspace
    assert cwd.name.startswith("nasde_eval_")
    assert cmd[cmd.index("--add-dir") + 1] == str(workspace)
    assert not cwd.exists()


def test_cursor_backend_removes_context_dir_when_staging_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    context_dir = tmp_path / "nasde_eval_ctx"
    context_dir.mkdir()
    monkeypatch.setattr(
        "nasde_toolkit.evaluator_backends.cursor_subprocess.tempfile.mkdtemp", lambda **_: str(context_dir)
    )
    backend = CursorSubprocessBackend()
    eval_config = EvaluationConfig(backend="cursor", mcp_config="missing_mcp.json")

    with (
        patch.object(backend, "validate_cli_installed"),
        patch.object(backend, "_run_subprocess", new_callable=AsyncMock) as run,
        pytest.raises(FileNotFoundError),
    ):
        asyncio.run(backend.run_evaluation("judge this", tmp_path, eval_config, tmp_path))

    run.assert_not_awaited()
    assert not context_dir.exists()


@pytest.mark.parametrize(
    "options",
    [{"skills_dir": "s"}, {"mcp_config": "m.json"}, {"append_system_prompt": "Be strict."}],
)
def test_uses_context_dir_for_each_context_option(options: dict[str, str]) -> None:
    assert uses_context_dir(EvaluationConfig(backend="cursor", **options))
    assert not uses_context_dir(EvaluationConfig(backend="claude", **options))
    assert not uses_context_dir(EvaluationConfig(backend="codex", **options))


def test_uses_context_dir_false_without_context_options() -> None:
    assert not uses_context_dir(EvaluationConfig(backend="cursor"))


def test_cursor_backend_context_dir_carries_skills_mcp_and_rule(tmp_path: Path) -> None:
    skill = tmp_path / "evaluator_skills" / "my-skill"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("# Skill")
    mcp = tmp_path / "evaluator_mcp.json"
    mcp.write_text('{"mcpServers": {}}')
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    eval_config = EvaluationConfig(
        skills_dir="evaluator_skills", mcp_config="evaluator_mcp.json", append_system_prompt="Be strict."
    )
    temp_dir = tmp_path / "nasde_eval_ctx"
    temp_dir.mkdir()

    cmd = CursorSubprocessBackend()._build_command_with_context(
        workspace_path=workspace, eval_config=eval_config, project_root=tmp_path, trial_dir=None, context_dir=temp_dir
    )

    assert (temp_dir / ".cursor" / "skills" / "my-skill" / "SKILL.md").exists()
    assert (temp_dir / ".cursor" / "mcp.json").read_text() == '{"mcpServers": {}}'
    rule = (temp_dir / ".cursor" / "rules" / "nasde-judge.mdc").read_text()
    assert "alwaysApply: true" in rule
    assert "Be strict." in rule
    assert "--approve-mcps" in cmd
    assert cmd[cmd.index("--add-dir") + 1] == str(workspace)
    assert not (workspace / ".cursor").exists()


def test_cursor_backend_warns_on_allowed_tools(capsys: pytest.CaptureFixture[str]) -> None:
    CursorSubprocessBackend()._warn_unsupported_options(EvaluationConfig(allowed_tools=["Read", "Bash"]))
    out = capsys.readouterr().out
    assert "allowed_tools" in out
    assert "--mode ask" in out


def test_cursor_backend_silent_without_allowed_tools(capsys: pytest.CaptureFixture[str]) -> None:
    CursorSubprocessBackend()._warn_unsupported_options(EvaluationConfig(max_turns=5))
    assert capsys.readouterr().out == ""
```

Append to `tests/test_evaluator.py` (add the two helpers to its `from nasde_toolkit.evaluator import (...)` list):

```python
CONTEXT_OPTIONS = [{"skills_dir": "s"}, {"mcp_config": "m.json"}, {"append_system_prompt": "Be strict."}]


@pytest.mark.parametrize("options", CONTEXT_OPTIONS)
def test_resolve_artifacts_dir_absolute_for_cursor_context_dir(tmp_path: Path, options: dict[str, str]) -> None:
    assert _resolve_artifacts_dir(tmp_path, EvaluationConfig(backend="cursor", **options)) == str(tmp_path)


@pytest.mark.parametrize("backend", ["claude", "codex", "cursor"])
def test_resolve_artifacts_dir_unchanged_without_context_dir(tmp_path: Path, backend: str) -> None:
    assert _resolve_artifacts_dir(tmp_path, EvaluationConfig(backend=backend)) is None
    assert _resolve_artifacts_dir(tmp_path, EvaluationConfig(backend=backend, skills_dir="s")) == str(tmp_path)


@pytest.mark.parametrize("backend", ["claude", "codex"])
@pytest.mark.parametrize("options", [{}, *CONTEXT_OPTIONS])
def test_resolve_artifacts_dir_unchanged_for_other_backends(
    tmp_path: Path, backend: str, options: dict[str, str]
) -> None:
    expected = str(tmp_path) if "skills_dir" in options else None
    assert _resolve_artifacts_dir(tmp_path, EvaluationConfig(backend=backend, **options)) == expected


@pytest.mark.parametrize("options", CONTEXT_OPTIONS)
def test_resolve_trajectory_path_absolute_for_cursor_context_dir(tmp_path: Path, options: dict[str, str]) -> None:
    (tmp_path / "agent").mkdir()
    (tmp_path / "agent" / "trajectory.json").write_text("{}")
    eval_config = EvaluationConfig(backend="cursor", include_trajectory=True, **options)
    assert _resolve_trajectory_path(tmp_path, eval_config) == str((tmp_path / "agent" / "trajectory.json").resolve())


@pytest.mark.parametrize("backend", ["claude", "codex", "cursor"])
@pytest.mark.parametrize("options", [{}, *CONTEXT_OPTIONS])
def test_resolve_trajectory_path_relative_otherwise(tmp_path: Path, backend: str, options: dict[str, str]) -> None:
    if backend == "cursor" and options:
        pytest.skip("covered by the absolute-path test")
    (tmp_path / "agent").mkdir()
    (tmp_path / "agent" / "trajectory.json").write_text("{}")
    eval_config = EvaluationConfig(backend=backend, include_trajectory=True, **options)
    assert _resolve_trajectory_path(tmp_path, eval_config) == "../../agent/trajectory.json"


@pytest.mark.parametrize("options", CONTEXT_OPTIONS)
def test_resolve_trajectory_path_gates_hold_for_cursor_context_dir(tmp_path: Path, options: dict[str, str]) -> None:
    assert _resolve_trajectory_path(tmp_path, EvaluationConfig(backend="cursor", include_trajectory=True, **options)) is None
    (tmp_path / "agent").mkdir()
    (tmp_path / "agent" / "trajectory.json").write_text("{}")
    assert _resolve_trajectory_path(tmp_path, EvaluationConfig(backend="cursor", **options)) is None
```

These pin the Review Focus item 1 and keep the Claude and Codex prompts byte-identical in every configuration. The existing `test_resolve_trajectory_path_returns_none_when_disabled` / `..._returns_none_when_file_missing` / `..._returns_relative_path_when_file_exists` stay unchanged and must keep passing.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_evaluator_backends.py tests/test_evaluator.py -q -k "cursor or resolve_"`
Expected: FAIL with `ModuleNotFoundError: ... cursor_subprocess` and `ImportError: cannot import name '_resolve_artifacts_dir'`

- [ ] **Step 3: Implement** — create `src/nasde_toolkit/evaluator_backends/cursor_subprocess.py`:

```python
"""Cursor CLI (`cursor-agent -p`) subprocess evaluator backend."""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
from pathlib import Path

from rich.console import Console

from nasde_toolkit.config import EvaluationConfig
from nasde_toolkit.evaluator_backends.claude_subprocess import _extract_result_text, _resolve_path
from nasde_toolkit.evaluator_backends.protocol import AGENT_DIFF_FILENAME

console = Console()

_CURSOR_MODEL_PREFIX = "cursor/"

_JUDGE_RULE_TEMPLATE = """---
description: nasde judge instructions
alwaysApply: true
---

{prompt}
"""


class CursorSubprocessBackend:
    """Evaluator backend that spawns `cursor-agent -p` as a subprocess.

    Mirrors the Claude backend as closely as the public `cursor-agent` CLI
    allows (ADR-015): `--mode ask` is the read-only mode standing in for
    Claude's `--allowedTools Read,Glob,Grep`; `skills_dir`, `mcp_config` and
    `append_system_prompt` are delivered through a temp working dir
    (`.cursor/skills`, `.cursor/mcp.json`, an always-apply
    `.cursor/rules/nasde-judge.mdc`) with the trial workspace added via
    `--add-dir`, so the workspace is never written to. `max_turns` has no
    equivalent and is ignored; a custom `allowed_tools` is warned about and
    ignored. Authenticates via CURSOR_API_KEY, GROK_BUILD_API_KEY (both read
    by `cursor-agent` itself) or the `cursor-agent login` session. Uses the
    `cursor-agent` binary, as Harbor does, not the `grok` CLI (ADR-015 §10).
    """

    async def run_evaluation(
        self,
        prompt: str,
        workspace_path: Path,
        eval_config: EvaluationConfig,
        project_root: Path,
        trial_dir: Path | None = None,
    ) -> str:
        self.validate_cli_installed()
        self.validate_auth()
        self._warn_unsupported_options(eval_config)
        temp_dir = Path(tempfile.mkdtemp(prefix="nasde_eval_")) if _has_context_options(eval_config) else None
        try:
            cmd = self._build_command_with_context(workspace_path, eval_config, project_root, trial_dir, temp_dir)
            return await self._run_subprocess([*cmd, "--", prompt], temp_dir or workspace_path, dict(os.environ))
        finally:
            if temp_dir:
                shutil.rmtree(temp_dir, ignore_errors=True)

    def validate_auth(self) -> None:
        if os.environ.get("CURSOR_API_KEY") or os.environ.get("GROK_BUILD_API_KEY"):
            return
        console.print(
            "[dim]No CURSOR_API_KEY or GROK_BUILD_API_KEY in the environment — "
            "relying on the cursor-agent login session.[/dim]"
        )

    def validate_cli_installed(self) -> None:
        if shutil.which("cursor-agent") is not None:
            return
        console.print(
            "[red]ERROR: `cursor-agent` CLI not found on PATH.[/red]\n"
            "[yellow]Assessment evaluation with the Cursor backend requires the Cursor Agent CLI "
            "(not the Grok Build `grok` CLI).[/yellow]\n"
            "Install it with `curl https://cursor.com/install -fsS | bash`, then re-run. "
            'To use a different backend, set \\[evaluation] backend = "claude" in nasde.toml, '
            "or pass --without-eval to skip assessment evaluation."
        )
        raise SystemExit(1)

    def _warn_unsupported_options(self, eval_config: EvaluationConfig) -> None:
        if not eval_config.allowed_tools:
            return
        console.print(
            f"[yellow]WARNING: \\[evaluation] allowed_tools = {eval_config.allowed_tools} is ignored by the "
            "cursor backend — the judge always runs read-only (--mode ask).[/yellow]"
        )

    def _build_command_with_context(
        self,
        workspace_path: Path,
        eval_config: EvaluationConfig,
        project_root: Path,
        trial_dir: Path | None,
        context_dir: Path | None,
    ) -> list[str]:
        cmd = self._build_command(eval_config, trial_dir)
        if context_dir is None:
            return cmd
        cursor_dir = context_dir / ".cursor"
        cursor_dir.mkdir()
        _stage_skills(eval_config, project_root, cursor_dir)
        if _stage_mcp_config(eval_config, project_root, cursor_dir):
            cmd.append("--approve-mcps")
        _stage_system_prompt_rule(eval_config, cursor_dir)
        cmd.extend(["--add-dir", str(workspace_path)])
        return cmd

    def _build_command(self, eval_config: EvaluationConfig, trial_dir: Path | None) -> list[str]:
        cmd = [
            "cursor-agent",
            "-p",
            "--output-format",
            "json",
            "--trust",
            "--mode",
            "ask",
            "--model",
            eval_config.model.removeprefix(_CURSOR_MODEL_PREFIX),
        ]
        needs_trial_dir = trial_dir is not None and (
            eval_config.include_trajectory or (trial_dir / AGENT_DIFF_FILENAME).exists()
        )
        if needs_trial_dir:
            cmd.extend(["--add-dir", str(trial_dir)])
        return cmd

    async def _run_subprocess(self, cmd: list[str], cwd: Path, env: dict[str, str]) -> str:
        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(cwd),
            env=env,
        )
        stdout_bytes, stderr_bytes = await process.communicate()

        if process.returncode != 0:
            stderr_text = stderr_bytes.decode(errors="replace").strip()
            last_lines = "\n".join(stderr_text.splitlines()[-10:]) if stderr_text else ""
            model = cmd[cmd.index("--model") + 1]
            raise RuntimeError(
                f"cursor-agent process failed (exit code {process.returncode}). "
                f"Model: {model}, cwd: {cwd}. "
                f"stderr (last 10 lines):\n{last_lines}"
            )

        return _extract_result_text(stdout_bytes.decode())


def uses_context_dir(eval_config: EvaluationConfig) -> bool:
    """True when the judge runs in a temp cwd, so the prompt must name the workspace by absolute path."""
    return eval_config.backend == "cursor" and _has_context_options(eval_config)


def _has_context_options(eval_config: EvaluationConfig) -> bool:
    return bool(eval_config.skills_dir or eval_config.mcp_config or eval_config.append_system_prompt)


def _stage_skills(eval_config: EvaluationConfig, project_root: Path, cursor_dir: Path) -> None:
    if not eval_config.skills_dir:
        return
    skills_source = _resolve_path(eval_config.skills_dir, project_root)
    if skills_source.is_dir():
        shutil.copytree(skills_source, cursor_dir / "skills")


def _stage_mcp_config(eval_config: EvaluationConfig, project_root: Path, cursor_dir: Path) -> bool:
    if not eval_config.mcp_config:
        return False
    shutil.copyfile(_resolve_path(eval_config.mcp_config, project_root), cursor_dir / "mcp.json")
    return True


def _stage_system_prompt_rule(eval_config: EvaluationConfig, cursor_dir: Path) -> None:
    if not eval_config.append_system_prompt:
        return
    rules_dir = cursor_dir / "rules"
    rules_dir.mkdir()
    (rules_dir / "nasde-judge.mdc").write_text(_JUDGE_RULE_TEMPLATE.format(prompt=eval_config.append_system_prompt))
```

The rule route is confirmed by the marker check in Task 10 Step 5. If that check fails, replace `_stage_system_prompt_rule` with a prompt prefix: `run_evaluation` sends `f"{eval_config.append_system_prompt}\n\n{prompt}"` and no `.cursor/rules/` dir is staged; update the docstring, the `..._carries_skills_mcp_and_rule` test and ADR-015 §6 to match. Hooks are not an option (ADR-015 §6).

`src/nasde_toolkit/evaluator.py` — the judge in a temp cwd cannot reach the workspace or trajectory through the relative hints, so the prompt builder names them by absolute path, only in that case (ADR-015 §6). Add `_resolve_artifacts_dir` near the prompt builder, and add one branch to the existing `_resolve_trajectory_path` (near `:551`) after its two `None` gates:

```python
from nasde_toolkit.evaluator_backends.cursor_subprocess import uses_context_dir


def _resolve_artifacts_dir(workspace_path: Path, eval_config: EvaluationConfig) -> str | None:
    if eval_config.skills_dir or uses_context_dir(eval_config):
        return str(workspace_path)
    return None


def _resolve_trajectory_path(trial_dir: Path, eval_config: EvaluationConfig) -> str | None:
    if not eval_config.include_trajectory:
        return None
    trajectory_file = trial_dir / "agent" / "trajectory.json"
    if not trajectory_file.exists():
        return None
    if uses_context_dir(eval_config):
        return str(trajectory_file.resolve())
    return "../../agent/trajectory.json"
```

Replace `artifacts_dir = str(workspace_path) if eval_config.skills_dir else None` (near `:309`) with `artifacts_dir = _resolve_artifacts_dir(workspace_path, eval_config)`. The `_resolve_trajectory_path(trial_dir, eval_config)` call site above it stays as is. If the import is circular, import `uses_context_dir` inside the two helpers.

`src/nasde_toolkit/evaluator_backends/__init__.py` — add before `else:` and update the error:

```python
    elif eval_config.backend == "cursor":
        from nasde_toolkit.evaluator_backends.cursor_subprocess import CursorSubprocessBackend

        return CursorSubprocessBackend()
    else:
        raise ValueError(
            f"Unknown evaluator backend: '{eval_config.backend}'. Supported: 'claude', 'codex', 'cursor'"
        )
```

`src/nasde_toolkit/cli.py` `_override_eval_judge`:

```python
        if backend not in ("claude", "codex", "cursor"):
            console.print(
                f"[red]ERROR: --eval-backend must be 'claude', 'codex' or 'cursor', got '{backend}'.[/red]"
            )
            raise typer.Exit(1)
```

Also update the `--eval-backend` option `help=` text (find with `rg -n 'eval-backend' src/nasde_toolkit/cli.py`) to list `claude|codex|cursor`.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_evaluator_backends.py tests/test_cli.py tests/test_evaluator.py -q`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/nasde_toolkit/evaluator_backends/ src/nasde_toolkit/evaluator.py src/nasde_toolkit/cli.py tests/test_evaluator_backends.py tests/test_evaluator.py
git commit -m "feat(evaluator): cursor judge backend (cursor-agent -p --mode ask)"
```

---

### Task 6: Auth helper scripts

**Files:**
- Create: `scripts/export_cursor_api_key.sh`
- Create: `scripts/export_cursor_api_key.ps1`
- Create: `.claude/skills/nasde-benchmark-runner/scripts/export_cursor_api_key.sh`, `.ps1` (byte-identical copies)
- Modify: `tests/test_skills_installer.py` (`BUNDLED_AUTH_SCRIPTS`)

Every other export script ships in both places, and `test_skills_installer.py` enforces byte equality for each name in `BUNDLED_AUTH_SCRIPTS`; the installed runner skill sources its own copy via `$SKILL_SCRIPTS`.

- [ ] **Step 1: Write the failing test** — add both names to `BUNDLED_AUTH_SCRIPTS` in `tests/test_skills_installer.py`:

```python
    "export_cursor_api_key.sh",
    "export_cursor_api_key.ps1",
```

Run: `uv run pytest tests/test_skills_installer.py -q`
Expected: FAIL — the Cursor scripts are missing.

- [ ] **Step 2: Create `scripts/export_cursor_api_key.sh`**

```bash
#!/bin/bash

# Export a Cursor API key as CURSOR_API_KEY for nasde's Cursor agent.
#
# Harbor's Cursor agent (the Cursor Agent CLI, cursor-agent, now part of Grok
# Build) authenticates only via CURSOR_API_KEY. Source this script before
# running nasde:
#
#   source scripts/export_cursor_api_key.sh
#   nasde run --variant cursor-vanilla -C my-benchmark
#
# Resolution order:
#   1. An already-exported CURSOR_API_KEY is kept.
#   2. An exported GROK_BUILD_API_KEY (the post-rebrand name) is copied.
#   3. macOS: Keychain entry "cursor-api-key".
# Otherwise create a key in the Grok Build dashboard (formerly the Cursor
# dashboard) and export it yourself, or put CURSOR_API_KEY=<key> in .env in the
# benchmark project dir (or its parent) — `nasde run` reads that file itself,
# so this script is then not needed. A Grok API key (XAI_API_KEY) does not
# work. Windows users: see scripts/export_cursor_api_key.ps1.

# NOTE: Do NOT use `set -e` here -- this script is sourced into the user's
# shell, so errexit would persist and kill the terminal on any later non-zero
# exit code.

if [ -n "$CURSOR_API_KEY" ]; then
    echo "✓ CURSOR_API_KEY already set (${CURSOR_API_KEY:0:8}...)"
    return 0 2>/dev/null || exit 0
fi

_cursor_key="$GROK_BUILD_API_KEY"
if [ -z "$_cursor_key" ] && command -v security >/dev/null 2>&1; then
    _cursor_key="$(security find-generic-password -s "cursor-api-key" -w 2>/dev/null)"
fi

if [ -z "$_cursor_key" ]; then
    echo "ERROR: Could not find a Cursor API key." >&2
    echo "  - CURSOR_API_KEY and GROK_BUILD_API_KEY are not set" >&2
    echo "  - macOS: keychain entry 'cursor-api-key' missing" >&2
    echo "Create one in the Grok Build dashboard (formerly the Cursor dashboard), then either:" >&2
    echo "  export CURSOR_API_KEY=<your-key>" >&2
    echo "  or add CURSOR_API_KEY=<your-key> to .env in the benchmark project dir (or its parent)" >&2
    unset _cursor_key
    return 1 2>/dev/null || exit 1
fi

export CURSOR_API_KEY="$_cursor_key"
unset _cursor_key

echo "✓ CURSOR_API_KEY exported (${CURSOR_API_KEY:0:8}...)"
```

Run: `chmod +x scripts/export_cursor_api_key.sh`

- [ ] **Step 3: Create `scripts/export_cursor_api_key.ps1`**

```powershell
# Check that $env:CURSOR_API_KEY is set for nasde's Cursor agent.
#
# Windows-equivalent of scripts/export_cursor_api_key.sh. Harbor's Cursor agent
# (the Cursor Agent CLI, now part of Grok Build) authenticates only via
# CURSOR_API_KEY. A set GROK_BUILD_API_KEY is copied into it. There is no known
# local store to read the key from on Windows, so otherwise this script
# explains how to set it.
#
#     . .\scripts\export_cursor_api_key.ps1
#     nasde run --variant cursor-vanilla -C my-benchmark

if ([string]::IsNullOrEmpty($env:CURSOR_API_KEY) -and -not [string]::IsNullOrEmpty($env:GROK_BUILD_API_KEY)) {
    $env:CURSOR_API_KEY = $env:GROK_BUILD_API_KEY
}

if (-not [string]::IsNullOrEmpty($env:CURSOR_API_KEY)) {
    $preview = $env:CURSOR_API_KEY.Substring(0, [Math]::Min(8, $env:CURSOR_API_KEY.Length))
    Write-Host "OK CURSOR_API_KEY set ($preview...)" -ForegroundColor Green
    return
}

Write-Error "CURSOR_API_KEY and GROK_BUILD_API_KEY are not set. Create a key in the Grok Build dashboard (formerly the Cursor dashboard), then run: `$env:CURSOR_API_KEY = '<your-key>' -- or add CURSOR_API_KEY=<your-key> to .env in the benchmark project dir (or its parent); nasde run reads it itself."
```

- [ ] **Step 4: Bundle into the runner skill and run the test**

```bash
cp scripts/export_cursor_api_key.sh scripts/export_cursor_api_key.ps1 .claude/skills/nasde-benchmark-runner/scripts/
uv run pytest tests/test_skills_installer.py -q
```

Expected: PASS. Any later edit to one copy goes to both.

- [ ] **Step 5: Verify (requires user approval — reads keychain)**

Ask the user first. Then run in a subshell, printing only success/failure (never the key):
`bash -c 'unset CURSOR_API_KEY GROK_BUILD_API_KEY; source scripts/export_cursor_api_key.sh >/dev/null && cursor-agent status --api-key "$CURSOR_API_KEY" 2>&1 | head -1'`
Expected: `✓ Logged in as ...`. The `cursor-api-key` entry name was not found in the 2026.12.02 CLI bundle, so this may fail. If it does, report to the user and propose dropping the keychain branch (and its error line) from both copies; the env-var and `.env` routes stay.

- [ ] **Step 6: Commit**

```bash
git add scripts/export_cursor_api_key.sh scripts/export_cursor_api_key.ps1 \
  .claude/skills/nasde-benchmark-runner/scripts/export_cursor_api_key.sh \
  .claude/skills/nasde-benchmark-runner/scripts/export_cursor_api_key.ps1 tests/test_skills_installer.py
git commit -m "feat(scripts): export_cursor_api_key helper"
```

---

### Task 7: Example `cursor-vanilla` variants

**Files:**
- Create: `examples/ddd-architectural-challenges/variants/cursor-vanilla/{variant.toml,AGENTS.md}`
- Create: `examples/refactoring-skill/variants/cursor-vanilla/{variant.toml,AGENTS.md}`
- Create: `examples/nasde-dev-skill/variants/cursor-vanilla/{variant.toml,AGENTS.md}`

- [ ] **Step 1: Create files**

Each `variant.toml`:

```toml
agent = "cursor"
model = "cursor/composer-2.5"
```

`examples/ddd-architectural-challenges/variants/cursor-vanilla/AGENTS.md`:

```markdown
You are a coding assistant. Work in /app.
```

`examples/refactoring-skill/variants/cursor-vanilla/AGENTS.md`:

```markdown
# Agent Instructions

You are a coding assistant. Work in /app.

1. Follow existing patterns in the codebase.
2. Write tests that match the style of existing test files.
```

`examples/nasde-dev-skill/variants/cursor-vanilla/AGENTS.md`:

```markdown
# Agent Instructions

You are a coding assistant. Work in /app.

1. Follow existing patterns in the codebase.
```

- [ ] **Step 2: Verify variants load**

Run: `uv run python -c "from pathlib import Path; from nasde_toolkit.runner import load_variant_agent_type as t; print([t(p) for p in Path('examples').glob('*/variants/cursor-vanilla')])"`
Expected: `['cursor', 'cursor', 'cursor']`

- [ ] **Step 3: Commit**

```bash
git add examples/*/variants/cursor-vanilla
git commit -m "feat(examples): cursor-vanilla variants"
```

---

### Task 8: Documentation, skills, scaffold, CHANGELOG

**Files:**
- Modify: `CHANGELOG.md`, `README.md`, `CLAUDE.md`, `ARCHITECTURE.md`
- Modify: `.claude/skills/nasde-benchmark-runner/SKILL.md`, `.claude/skills/nasde-benchmark-creator/SKILL.md`, `.claude/skills/nasde-dev/SKILL.md`, `.claude/skills/nasde-benchmark-calibration/SKILL.md`
- Modify: `src/nasde_toolkit/scaffold/__init__.py`

- [ ] **Step 1: CHANGELOG** — under `## [Unreleased]`, add an `### Added` section (create it above `### Changed` if absent):

```markdown
### Added
- **Cursor support (agent + judge).** Variants can run the Cursor Agent CLI
  (`cursor-agent`, now part of Grok Build; the `grok` CLI is not used) with
  `agent = "cursor"` and a prefixed model
  (`model = "cursor/composer-2.5"`); instructions come from `AGENTS.md`,
  skills from `cursor_skills/` (native `~/.cursor/skills`), effort from
  `reasoning_effort`. Auth is `CURSOR_API_KEY` or `GROK_BUILD_API_KEY`
  (`source scripts/export_cursor_api_key.sh`). `[evaluation] backend =
  "cursor"` (or `--eval-backend cursor`) runs the judge read-only via
  `cursor-agent -p --mode ask`. Cursor agent steps now reach Opik with
  per-step tokens and cost. Bundled prices for `cursor/composer-2.5`,
  `cursor/claude-opus-5-5` and `cursor/claude-sonnet-5-5` (list rates, no
  Teams/Enterprise Grok Build Token Rate); other `cursor/*` models fall back
  to Harbor's estimate.
  Every trial's economics gain `cost_source`. See ADR-015. ([#NN])
```

Add `[#NN]: https://github.com/NoesisVision/nasde-toolkit/pull/NN` to the link references at the bottom (replace `NN` with the PR number once the PR exists).

- [ ] **Step 2: Find every agent-family enumeration**

Run: `rg -n -i 'gemini' README.md CLAUDE.md ARCHITECTURE.md .claude/skills/nasde-benchmark-runner/SKILL.md .claude/skills/nasde-benchmark-creator/SKILL.md .claude/skills/nasde-dev/SKILL.md src/nasde_toolkit/scaffold/__init__.py`

At every location that enumerates agent families (agent types, variant files, skills subdirs, auth, effort levels, harbor_config examples, judge backends), add the Cursor equivalent using this mapping:

| Topic | Cursor value |
|---|---|
| `variant.toml` agent | `agent = "cursor"`, `model = "cursor/composer-2.5"` |
| Instructions file | `AGENTS.md` → `/app/AGENTS.md` |
| Skills | `cursor_skills/<name>/SKILL.md` → native `~/.cursor/skills` (needs `---` YAML frontmatter) |
| Import path | `nasde_toolkit.agents.configurable_cursor:ConfigurableCursor` |
| Auth | `CURSOR_API_KEY` (or `GROK_BUILD_API_KEY`, copied into it); `source scripts/export_cursor_api_key.sh` |
| Name | "the Cursor Agent CLI (part of Grok Build)" on first mention per doc; say the `grok` CLI / Harbor `GrokBuild` is not used |
| Effort levels (not enforced) | `low`/`medium`/`high`/`xhigh`/`max`; Harbor renders `model[effort=X]` |
| Judge | `backend = "cursor"`: read-only `--mode ask`; `allowed_tools` warned + ignored; `max_turns` ignored; `skills_dir`/`mcp_config`/`append_system_prompt` via temp cwd `.cursor/`; do not mix judge backends within one job — a Cursor judge and the Claude judge given the same model name share a score cluster (ADR-015 §9) |
| Pricing | 3 bundled `cursor/*` entries; Teams/Enterprise Grok Build Token Rate via override; fallback `cost_source = "harbor:..."` |

Skill docs under `.claude/skills/` source the bundled copy: `source $SKILL_SCRIPTS/export_cursor_api_key.sh`, as they do for the other export scripts; repo docs (README, CLAUDE.md) use `scripts/export_cursor_api_key.sh`.

`.claude/skills/nasde-benchmark-runner/SKILL.md` must gain Cursor in each of these sections, even where the `gemini` grep misses them:
- the per-OS auth table: a Cursor row (`.sh` on macOS/Linux, `.ps1` on Windows);
- effort guidance: Cursor levels and the `model[effort=X]` rendering;
- troubleshooting for model and effort: a rejected `cursor/<model>` slug or `[effort=X]` suffix comes from `cursor-agent`, not nasde (no preflight, as for Gemini);
- cost guidance: `cost_source`, the Harbor fallback and the `*` marker (Task 9);
- judge / re-eval notes: do not run `nasde eval --eval-backend cursor` on a job another backend already judged with the same model name — the evaluations share a `(evaluator_model, dimensions_fingerprint)` cluster and get averaged (ADR-015 §9).

`.claude/skills/nasde-benchmark-calibration/SKILL.md` gains the same judge-backend note, since it compares judge scores across rounds.

- [ ] **Step 3: CLAUDE.md specifics**

- Package structure: add `configurable_cursor.py # Harbor-compatible Cursor CLI agent with sandbox file injection + per-step metrics` and `cursor_subprocess.py # \`cursor-agent -p\` subprocess backend`.
- Architecture decisions: add a bullet **"Cursor (ADR-015)"** summarizing the Decision section of `docs/adr/015-cursor-agent-and-judge.md` in 5–8 lines.
- Token & cost bullet: append `cost_source` (`"pricing.toml"` / `"harbor:<source>"` / null) and the Cursor fallback.
- `CLI reference`: `--eval-backend` values include `cursor` where listed.
- Benchmark project structure: add `cursor_skills/` under `variants/<variant-name>/` next to `gemini_skills/`.
- Add a "Cursor CLI variant" `harbor_config.json` example next to the Gemini one.

- [ ] **Step 4: README pricing note** — in the pricing-override section, add an example override for Teams users:

```toml
# ~/.nasde/pricing.toml — Teams/Enterprise: list + $0.25/M Grok Build Token Rate
[models."cursor/claude-opus-5-5"]
input_per_1m = 4.25
output_per_1m = 20.25
cached_input_per_1m = 0.45
cache_write_per_1m = 5.25
as_of = "2026-12-02"
source = "https://docs.grok.com/build/agents-window/models-and-pricing (+ Grok Build Token Rate)"
```

- [ ] **Step 5: nasde-dev skill** — in "3. End-to-end benchmark run" auth list add `cursor → CURSOR_API_KEY or GROK_BUILD_API_KEY (scripts/export_cursor_api_key.sh)`, and add a `cursor` evaluator note (needs the `cursor-agent` CLI, not `grok`, + login/key).

- [ ] **Step 6: Scaffold** — in `NASDE_TOML_TEMPLATE` `[evaluation]` comments, change the backend comment to `# "claude" (default) | "codex" | "cursor"` if a backend comment exists; otherwise add `# backend = "claude"  # "claude" (default) | "codex" | "cursor"`.

- [ ] **Step 7: Run tests (scaffold tests)**

Run: `uv run pytest tests/test_scaffold.py tests/test_skills_installer.py -q`
Expected: PASS

- [ ] **Step 8: Commit**

```bash
git add CHANGELOG.md README.md CLAUDE.md ARCHITECTURE.md .claude/skills src/nasde_toolkit/scaffold/__init__.py
git commit -m "docs: Cursor agent + judge support"
```

---

### Task 9: Run summary marks Harbor-estimated costs

ADR-015 §7: a job total that mixes catalog-priced and Harbor-estimated trials must say so.

**Files:**
- Modify: `src/nasde_toolkit/runner.py` — `_accumulate_economics`, `_finalize_economics_row`, `_print_economics_table`; new `_print_harbor_estimate_note`
- Test: `tests/test_runner_economics.py`

**Interfaces:**
- Consumes: per-trial economics dict key `cost_source` (Task 1).
- Produces: finalized economics row key `harbor_estimated: bool`; `runner._print_harbor_estimate_note(rows: list[dict[str, Any]]) -> None`.

- [ ] **Step 1: Write the failing tests** — append to `tests/test_runner_economics.py`. Build accumulator inputs and rows exactly as the existing tests in that file do (same helpers, same call shapes); the cases and assertions are:

```python
@pytest.mark.parametrize(
    ("sources", "expected"),
    [
        (["pricing.toml", "pricing.toml"], False),
        (["pricing.toml", "harbor:litellm"], True),
        (["harbor:cursor_table"], True),
        ([None], False),
    ],
)
def test_finalize_economics_row_flags_harbor_estimated(sources: list[str | None], expected: bool) -> None:
    row = _row_from_trial_sources(sources)
    assert row["harbor_estimated"] is expected


def test_economics_table_marks_harbor_estimated_cost(capsys: pytest.CaptureFixture[str]) -> None:
    _print_economics_table([_row_from_trial_sources(["harbor:litellm"])])
    out = capsys.readouterr().out
    assert "*" in out


def test_economics_table_has_no_marker_for_catalog_cost(capsys: pytest.CaptureFixture[str]) -> None:
    _print_economics_table([_row_from_trial_sources(["pricing.toml"])])
    assert "*" not in capsys.readouterr().out


def test_harbor_estimate_note_printed_only_when_flagged(capsys: pytest.CaptureFixture[str]) -> None:
    _print_harbor_estimate_note([_row_from_trial_sources(["pricing.toml"])])
    assert capsys.readouterr().out == ""
    _print_harbor_estimate_note([_row_from_trial_sources(["harbor:litellm"])])
    out = capsys.readouterr().out
    assert "*" in out
    assert "Harbor" in out
    assert "pricing.toml" in out
```

`_row_from_trial_sources(sources)` is a small test helper: one trial per source, each with a non-null `cost_usd` (null when the source is `None`), run through `_accumulate_economics` then `_finalize_economics_row`.

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_runner_economics.py -q`
Expected: FAIL — `KeyError: 'harbor_estimated'` and `ImportError: cannot import name '_print_harbor_estimate_note'`.

- [ ] **Step 3: Implement**

- `_accumulate_economics`: set the accumulator's `harbor_estimated` to true when a trial's `cost_source` starts with `"harbor:"`; never reset it within a row.
- `_finalize_economics_row`: copy it to the row as `harbor_estimated` (default `False`).
- `_print_economics_table`: append `*` to the formatted cost cell when `row["harbor_estimated"]`.
- `_print_harbor_estimate_note`: when any row is flagged, print one dim line: `* includes Harbor-estimated cost for models missing from pricing.toml — add them there for catalog-priced cost`. Call it right after `_print_economics_table`.

- [ ] **Step 4: Run tests**

Run: `uv run pytest tests/test_runner_economics.py tests/test_runner.py -q`
Expected: PASS

- [ ] **Step 5: CHANGELOG** — append to the Task 8 entry, before `See ADR-015`: `The run summary marks Harbor-estimated costs with *.`

- [ ] **Step 6: Commit**

```bash
git add src/nasde_toolkit/runner.py tests/test_runner_economics.py CHANGELOG.md
git commit -m "feat(runner): mark Harbor-estimated costs in the run summary"
```

---

### Task 10: Verification

- [ ] **Step 1: Quality gates**

Run: `uv run ruff check src/ tests/ && uv run ruff format --check src/ tests/ && uv run mypy src/nasde_toolkit/ && uv run pytest -q`
Expected: all pass. Fix and amend the relevant task commit if not.

- [ ] **Step 2: CLI smoke**

Run: `uv run nasde --version && uv run nasde run --help | rg -i cursor && uv run nasde pricing show | rg cursor/`
Expected: version prints; `--effort` help mentions cursor; three `cursor/*` rows.

- [ ] **Step 3: E2E agent run — ASK USER FIRST (spends tokens)**

The agent needs `CURSOR_API_KEY`; the default Claude judge needs Claude auth. `_ensure_auth` checks only the agent's family, so source both (skip the Cursor script if the key is already in the shell or in `.env`):

```bash
source scripts/export_oauth_token.sh && source scripts/export_cursor_api_key.sh && \
  uv run nasde run --variant cursor-vanilla --tasks <smallest-task> \
  -C examples/refactoring-skill --with-opik --eval-repetitions 1
```

Check: trial completes; `agent/trajectory.json` has per-step `metrics` with `cost_usd`; `assessment_summary.json` has `token_usage` (non-zero `cache_write_tokens` if any), `cost_usd`, `cost_source == "pricing.toml"`; Opik trace shows agent spans with tokens and cost (verify via the nasde-dev skill's Opik REST snippet). Harbor's `final_metrics.total_cost_usd` and nasde's `cost_usd` come from separate rate sources (ADR-015 §7); with no pricing override they should be close — report a large gap to the user, do not force them equal.

**Outcome (2026-12-14):** with `cursor-agent` 2026.12.10 the trajectory had no per-step `metrics` and Opik showed no agent spans: the CLI emits no per-call `usage` events; only the final `result` event carries usage. Fix: when no per-call usage is found, `ConfigurableCursor` gives every agent step zero metrics and puts the run totals from `final_metrics` on the last agent step, so all agent steps reach Opik with a correct trace total (the per-step split is not real). Per-call events, if the CLI adds them, take precedence (ADR-015 §8).

- [ ] **Step 4: E2E judge run — ASK USER FIRST**

No auth script needed: the Cursor judge uses `CURSOR_API_KEY` if set, else the `cursor-agent login` session.

`uv run nasde eval <job_dir> --eval-backend cursor --eval-model cursor/claude-opus-5-5 --eval-repetitions 1 -C examples/refactoring-skill`.
Check: `assessment_eval_<N>.json` written with scores; trial workspace has no `.cursor/` dir added. Without context options the judge loads the variant's `AGENTS.md` as a rule; that is a known, accepted limitation shared with the Codex/Claude judges (ADR-015 §6), not a check.

- [ ] **Step 5: Judge rule-loading marker check — ASK USER FIRST (spends tokens)**

Confirms that headless `cursor-agent -p --mode ask` loads the always-apply rule from the temp cwd (ADR-015 §6):

```bash
uv run python - <<'EOF'
import asyncio, tempfile
from pathlib import Path
from nasde_toolkit.config import EvaluationConfig
from nasde_toolkit.evaluator_backends.cursor_subprocess import CursorSubprocessBackend

workspace = Path(tempfile.mkdtemp())
config = EvaluationConfig(
    backend="cursor",
    model="cursor/claude-opus-5-5",
    append_system_prompt="Always start your answer with the exact text MARKER-7F3A.",
)
reply = asyncio.run(CursorSubprocessBackend().run_evaluation("Say hello.", workspace, config, workspace))
print("RULE LOADED" if reply.strip().startswith("MARKER-7F3A") else f"RULE NOT LOADED: {reply[:200]!r}")
EOF
```

Expected: `RULE LOADED`. On `RULE NOT LOADED`, switch to the prompt-prefix fallback described in Task 5 (after `_stage_system_prompt_rule`), rerun this check (it must then pass), and amend the Task 5 commit.

- [ ] **Step 6: Bare-slug check — ASK USER FIRST**

Same auth as Step 3 (`source scripts/export_oauth_token.sh && source scripts/export_cursor_api_key.sh`). In the e2e run with `cursor/claude-opus-5-5` (via `--model cursor/claude-opus-5-5 --effort high`), confirm `cursor-agent` accepts `claude-opus-5-5[effort=high]`. If rejected, stop and ask the user how to key pricing.

**Outcome (2026-12-14):** with cursor-agent 2026.12.10 the bare slug `claude-opus-5-5` works, but `claude-opus-5-5[effort=high]` and `composer-2.5[effort=high]` are rejected ("Cannot use this model"); `cursor-agent models` lists effort as suffixed slugs (`claude-opus-5-5-low|medium|high`). Fix: `ConfigurableCursor._model_arg` renders `<slug>-<effort>`, keeping Harbor's `[effort=X]` only for bracket-form models. Pricing stays keyed on the base slug. `composer-2.5` has no suffixed variants and rejects effort at run time. The `model[effort=X]` wording in Task 8 is superseded (ADR-015 §4).

- [ ] **Step 7: Native skill discovery — ASK USER FIRST (spends tokens)**

Needs `CURSOR_API_KEY` only (`--without-eval` skips the Claude judge): `source scripts/export_cursor_api_key.sh` unless the key is already in the shell or `.env`.

Create a throwaway, uncommitted variant `examples/refactoring-skill/variants/cursor-refactoring-skill/`: `variant.toml` (`agent = "cursor"`, `model = "cursor/composer-2.5"`), `AGENTS.md` and `agents_skills/` copied from `codex-refactoring-skill/`, with `agents_skills/` renamed to `cursor_skills/`. Run it on one task with `--without-eval`.
Check: `agent/trajectory.json` shows the agent reading `~/.cursor/skills/refactor/SKILL.md` (`rg -n '\.cursor/skills/refactor' <trial>/agent/trajectory.json`). No hit → stop and report to the user; do not switch to a cwd route without a decision (ADR-015 §3). Delete the throwaway variant afterwards.

- [ ] **Step 8: Judge hooks check — ASK USER FIRST (spends tokens)**

Measures the accepted risk in ADR-015 §6 (Review Focus item 5): does `cursor-agent -p --mode ask --trust` run project hooks from the cwd, and from an `--add-dir` root? Use a hook that only writes a file in a temp dir:

```bash
uv run python - <<'EOF'
import asyncio, json, tempfile
from pathlib import Path
from nasde_toolkit.config import EvaluationConfig
from nasde_toolkit.evaluator_backends.cursor_subprocess import CursorSubprocessBackend

sentinel_dir = Path(tempfile.mkdtemp())
workspace = Path(tempfile.mkdtemp())
(workspace / ".cursor").mkdir()
(workspace / ".cursor" / "hooks.json").write_text(json.dumps({
    "version": 1,
    "hooks": {"beforeSubmitPrompt": [{"command": f"touch {sentinel_dir}/fired"}]},
}))
for label, config in [
    ("cwd = workspace", EvaluationConfig(backend="cursor", model="cursor/composer-2.5")),
    ("--add-dir workspace", EvaluationConfig(backend="cursor", model="cursor/composer-2.5", append_system_prompt="Be brief.")),
]:
    (sentinel_dir / "fired").unlink(missing_ok=True)
    asyncio.run(CursorSubprocessBackend().run_evaluation("Say hello.", workspace, config, workspace))
    print(f"{label}: HOOK {'FIRED' if (sentinel_dir / 'fired').exists() else 'DID NOT FIRE'}")
EOF
```

Check the hook schema against the `cursor-agent` hooks docs before running. The old cursor.com docs now redirect to `docs.grok.com/build`, which may describe `grok` hooks instead; if no page covers `cursor-agent` hooks, run the schema above as-is and say so in the report. Report both lines to the user. Either result ships (decision recorded in ADR-015 §6); if a line says `FIRED`, state in ADR-015 §6 and the runner skill's judge notes that agent-written hooks run on the host for that mode.

- [ ] **Step 9: CLI name check (no tokens, no approval needed)**

ADR-015 §6 release gate after the Grok Build rebrand: the judge and Harbor's `CursorCli` both call `cursor-agent`, which the installer now labels a legacy name next to `agent`.

```bash
curl https://cursor.com/install -fsS | bash
export PATH="$HOME/.local/bin:$PATH"
cursor-agent --version
cursor-agent --help | rg -e '--trust' -e '--mode' -e '--add-dir' -e '--approve-mcps'
```

Expected: a version prints and all four flags are listed. If `cursor-agent` is missing, stop and report to the user: the judge would switch to `agent`, and Harbor's `CursorCli` must be checked for the same change (ADR-015 §10 "Revisit").

- [ ] **Step 10: Placeholder check**

Run: `rg -n '#NN|pull/NN' CHANGELOG.md docs/ README.md CLAUDE.md`
Expected: no hits. Replace any with the real PR number and amend the Task 8 commit.

---

## Self-Review

- **Spec coverage:** spec §1 economics → Task 1; §2 pricing → Task 2; agent → Task 3; runner/CLI → Task 4; judge, temp-cwd prompt hints, staging cleanup → Task 5; §6 auth scripts in both locations → Task 6; examples → Task 7; docs/skills → Task 8; §4 run-summary marker → Task 9; release gates (rule marker, bare slug, native skills, hooks, CLI name, placeholders) → Task 10; §8 Grok Build rebrand → Global Constraints (naming), Task 2 (source, Grok Build Token Rate), Tasks 4–6 (`GROK_BUILD_API_KEY`), Task 8 (prose), Task 10 Step 9 (CLI name).
- **Review Focus:** every item maps to a named test or a Task 10 check.
- **Claude/Codex unchanged:** `uses_context_dir` is false for every non-Cursor backend, and `test_resolve_*_unchanged_for_other_backends` / `_relative_otherwise` pin their prompts.
- **Type consistency:** `_build_command_with_context(..., context_dir)` returns `list[str]` in both the implementation and the tests; `_resolve_artifacts_dir` takes `(workspace_path, eval_config)`; `_resolve_trajectory_path` keeps its existing `(trial_dir, eval_config) -> str | None` contract everywhere.
- **Known gaps:** Task 9 test inputs follow the existing helpers in `tests/test_runner_economics.py`, which this plan does not restate; Task 10 Step 8's hook schema must be checked against Cursor's docs at run time.
