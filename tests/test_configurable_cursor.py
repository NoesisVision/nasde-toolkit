"""Tests for ConfigurableCursor agent."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from nasde_toolkit.agents.configurable_cursor import _BLOCK_ACCOUNT_PLUGINS_COMMAND, ConfigurableCursor

MODEL = "cursor/composer-2.5"

EVENTS = [
    {
        "type": "system",
        "subtype": "init",
        "apiKeySource": "env",
        "cwd": "/app",
        "session_id": "s1",
        "model": "composer-2.5",
        "permissionMode": "default",
    },
    {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "do it"}]}, "session_id": "s1"},
    {
        "type": "assistant",
        "message": {"role": "assistant", "content": [{"type": "text", "text": "ok"}]},
        "session_id": "s1",
        "model_call_id": "m1",
        "timestamp_ms": 1_700_000_000_000,
    },
    {
        "type": "usage",
        "subtype": "model_call",
        "model_call_id": "m1",
        "session_id": "s1",
        "usage": {"inputTokens": 100, "outputTokens": 50, "cacheReadTokens": 1_000, "cacheWriteTokens": 200},
    },
    {
        "type": "tool_call",
        "subtype": "completed",
        "call_id": "c1",
        "tool_call": {"readToolCall": {"args": {}}},
        "session_id": "s1",
        "model_call_id": "m2",
        "timestamp_ms": 1_700_000_001_000,
    },
    {
        "type": "usage",
        "subtype": "model_call",
        "model_call_id": "m2",
        "session_id": "s1",
        "usage": {"inputTokens": 10, "outputTokens": 5, "cacheReadTokens": 2_000, "cacheWriteTokens": 0},
    },
    {
        "type": "result",
        "subtype": "success",
        "duration_ms": 10,
        "duration_api_ms": 10,
        "is_error": False,
        "result": "done",
        "session_id": "s1",
        "usage": {"inputTokens": 110, "outputTokens": 55, "cacheReadTokens": 3_000, "cacheWriteTokens": 200},
    },
]


def _agent(model_name: str = MODEL, **kwargs: object) -> ConfigurableCursor:
    return ConfigurableCursor(logs_dir=Path("/tmp/logs"), model_name=model_name, **kwargs)


def test_name_returns_configurable_cursor_cli() -> None:
    assert ConfigurableCursor.name() == "configurable-cursor-cli"


def test_constructor_stores_sandbox_files() -> None:
    files = {"/app/AGENTS.md": "/tmp/AGENTS.md"}
    assert _agent(sandbox_files=files)._sandbox_files == files


def test_constructor_defaults_to_empty_sandbox_files() -> None:
    assert _agent()._sandbox_files == {}


def test_model_arg_without_effort_is_bare_slug() -> None:
    assert _agent()._model_arg() == "composer-2.5"


def test_model_arg_renders_effort_as_suffixed_slug() -> None:
    agent = _agent(model_name="cursor/claude-opus-5-5", reasoning_effort="high")
    assert agent._model_arg() == "claude-opus-5-5-high"


def test_model_arg_keeps_harbor_bracket_form_for_parameterized_model() -> None:
    agent = _agent(model_name="cursor/m[context=1m]", reasoning_effort="high")
    assert agent._model_arg() == "m[context=1m,effort=high]"


def test_model_arg_rejects_effort_when_bracket_model_already_sets_effort() -> None:
    agent = _agent(model_name="cursor/m[effort=low]", reasoning_effort="high")
    with pytest.raises(ValueError, match="already sets effort"):
        agent._model_arg()


def test_model_arg_passes_effort_through_for_model_without_effort_variants() -> None:
    assert _agent(reasoning_effort="high")._model_arg() == "composer-2.5-high"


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


def test_run_blocks_account_plugins_as_the_run_user_before_parent_run() -> None:
    agent = _agent()
    env = AsyncMock()
    context = MagicMock()
    calls: list[str] = []

    async def record_parent_run(_self: object, instruction: str, _env: object, _context: object) -> None:
        calls.append(f"parent:{instruction}")

    async def record_exec_as_agent(_env: object, command: str, **_kwargs: object) -> None:
        calls.append(command)

    with (
        patch.object(ConfigurableCursor.__bases__[0], "run", record_parent_run),
        patch.object(agent, "exec_as_agent", side_effect=record_exec_as_agent),
    ):
        asyncio.run(agent.run("do it", env, context))

    assert calls == [_BLOCK_ACCOUNT_PLUGINS_COMMAND, "parent:do it"]


def test_configure_does_not_touch_the_plugin_dir() -> None:
    assert "configure" not in ConfigurableCursor.__dict__


needs_posix_shell = pytest.mark.skipif(
    sys.platform == "win32",
    reason="the block runs in a Linux container; on Windows PATH `bash` may be the WSL stub",
)


def _run_block(home: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "-c", _BLOCK_ACCOUNT_PLUGINS_COMMAND],
        env={"HOME": str(home), "PATH": os.environ["PATH"]},
        capture_output=True,
        text=True,
        check=False,
    )


@needs_posix_shell
def test_block_turns_both_download_targets_into_empty_files_in_a_fresh_home(tmp_path: Path) -> None:
    result = _run_block(tmp_path)

    assert result.returncode == 0, result.stderr
    plugins = tmp_path / ".cursor" / "plugins"
    assert plugins.is_dir()
    for target in ("cache", "marketplaces"):
        assert (plugins / target).is_file()
        assert (plugins / target).stat().st_size == 0


@needs_posix_shell
def test_block_keeps_registered_skills_and_other_plugin_files(tmp_path: Path) -> None:
    skill = tmp_path / ".cursor" / "skills" / "refactor" / "SKILL.md"
    local_plugin = tmp_path / ".cursor" / "plugins" / "local" / "my-tool" / "run.sh"
    for path in (skill, local_plugin):
        path.parent.mkdir(parents=True)
        path.write_text("keep")

    result = _run_block(tmp_path)

    assert result.returncode == 0, result.stderr
    assert skill.read_text() == "keep"
    assert local_plugin.read_text() == "keep"


@needs_posix_shell
def test_block_replaces_an_empty_download_dir(tmp_path: Path) -> None:
    cache = tmp_path / ".cursor" / "plugins" / "cache"
    cache.mkdir(parents=True)

    result = _run_block(tmp_path)

    assert result.returncode == 0, result.stderr
    assert cache.is_file()


@needs_posix_shell
def test_block_is_idempotent(tmp_path: Path) -> None:
    assert _run_block(tmp_path).returncode == 0
    result = _run_block(tmp_path)

    assert result.returncode == 0, result.stderr
    assert (tmp_path / ".cursor" / "plugins" / "cache").is_file()


@needs_posix_shell
@pytest.mark.parametrize("target", ["cache", "marketplaces"])
def test_block_fails_and_leaves_a_populated_download_dir_intact(tmp_path: Path, target: str) -> None:
    plugin_file = tmp_path / ".cursor" / "plugins" / target / "notion" / "plugin.json"
    plugin_file.parent.mkdir(parents=True)
    plugin_file.write_text("{}")

    result = _run_block(tmp_path)

    assert result.returncode != 0
    assert f".cursor/plugins/{target}" in result.stderr
    assert plugin_file.read_text() == "{}"


@needs_posix_shell
def test_block_fails_on_a_symlinked_download_target(tmp_path: Path) -> None:
    outside = tmp_path / "host-cache"
    outside.mkdir()
    plugins = tmp_path / "home" / ".cursor" / "plugins"
    plugins.mkdir(parents=True)
    (plugins / "cache").symlink_to(outside)

    result = _run_block(tmp_path / "home")

    assert result.returncode != 0
    assert (plugins / "cache").is_symlink()
    assert outside.is_dir()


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


EVENTS_WITHOUT_PER_CALL_USAGE = [event for event in EVENTS if event["type"] != "usage"]


def test_without_per_call_usage_last_agent_step_carries_run_totals() -> None:
    agent = _agent(pricing={"input": 0.5, "output": 2.5, "cache_read": 0.2})
    trajectory = agent._convert_events_to_trajectory(EVENTS_WITHOUT_PER_CALL_USAGE)
    final_metrics = trajectory.final_metrics
    assert final_metrics is not None
    assert final_metrics.total_cost_usd is not None
    *earlier_steps, last_step = [s for s in trajectory.steps if s.source == "agent"]

    assert last_step.metrics is not None
    assert last_step.metrics.prompt_tokens == final_metrics.total_prompt_tokens == 110 + 3_000 + 200
    assert last_step.metrics.completion_tokens == final_metrics.total_completion_tokens == 55
    assert last_step.metrics.cached_tokens == final_metrics.total_cached_tokens == 3_000
    assert last_step.metrics.cost_usd == pytest.approx(final_metrics.total_cost_usd)

    assert earlier_steps
    for step in earlier_steps:
        assert step.metrics is not None
        assert step.metrics.prompt_tokens == 0
        assert step.metrics.completion_tokens == 0
        assert step.metrics.cached_tokens == 0
        assert step.metrics.cost_usd == 0.0


def test_without_per_call_usage_or_known_cost_zero_steps_have_no_cost() -> None:
    agent = _agent()
    with patch.object(ConfigurableCursor, "_resolve_pricing_rates", return_value=None):
        trajectory = agent._convert_events_to_trajectory(EVENTS_WITHOUT_PER_CALL_USAGE)
    first, last = [s for s in trajectory.steps if s.source == "agent"]
    assert first.metrics is not None
    assert first.metrics.cost_usd is None
    assert last.metrics is not None
    assert last.metrics.prompt_tokens == 3_310
    assert last.metrics.cost_usd is None


def test_without_per_call_usage_single_agent_step_carries_run_totals() -> None:
    events = [event for event in EVENTS_WITHOUT_PER_CALL_USAGE if event["type"] != "tool_call"]
    trajectory = _agent()._convert_events_to_trajectory(events)
    (only_step,) = [s for s in trajectory.steps if s.source == "agent"]
    assert only_step.metrics is not None
    assert only_step.metrics.prompt_tokens == 110 + 3_000 + 200
    assert only_step.metrics.completion_tokens == 55


def test_without_per_call_usage_and_no_agent_steps_assigns_nothing() -> None:
    events = [event for event in EVENTS_WITHOUT_PER_CALL_USAGE if event["type"] not in ("assistant", "tool_call")]
    trajectory = _agent()._convert_events_to_trajectory(events)
    assert trajectory.final_metrics is not None
    assert trajectory.final_metrics.total_prompt_tokens == 110 + 3_000 + 200
    assert not [s for s in trajectory.steps if s.source == "agent"]
    assert all(s.metrics is None for s in trajectory.steps)


def test_without_per_call_usage_user_steps_get_no_metrics() -> None:
    trajectory = _agent()._convert_events_to_trajectory(EVENTS_WITHOUT_PER_CALL_USAGE)
    assert all(s.metrics is None for s in trajectory.steps if s.source == "user")


def test_without_any_usage_steps_are_left_without_metrics() -> None:
    events = [{k: v for k, v in event.items() if k != "usage"} for event in EVENTS_WITHOUT_PER_CALL_USAGE]
    trajectory = _agent()._convert_events_to_trajectory(events)
    assert all(s.metrics is None for s in trajectory.steps)
