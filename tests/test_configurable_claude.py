"""Tests for ConfigurableClaude agent."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, call

from nasde_toolkit.agents.configurable_claude import ConfigurableClaude


def test_upload_quotes_posix_parent_dir_in_mkdir() -> None:
    agent = ConfigurableClaude(
        sandbox_files={"/app/.claude/skills/my skill/SKILL.md": __file__},
        logs_dir=Path("/tmp/logs"),
        model_name="claude-sonnet-5-5",
    )
    env = AsyncMock()

    asyncio.run(agent._upload_sandbox_files(env))

    assert env.exec.await_args_list == [
        call(command="mkdir -p '/app/.claude/skills/my skill'"),
        call(command="mkdir -p '/root/.claude/skills/my skill'"),
    ]
