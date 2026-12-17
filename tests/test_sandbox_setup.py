"""Tests for the shared sandbox_files upload helper."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest

from nasde_toolkit.agents.sandbox_setup import upload_sandbox_files


def test_upload_quotes_posix_parent_dir_in_mkdir() -> None:
    env = AsyncMock()

    asyncio.run(upload_sandbox_files(env, [("/app/my dir; touch pwned/AGENTS.md", __file__)]))

    env.exec.assert_awaited_once_with(command="mkdir -p '/app/my dir; touch pwned'")
    assert env.upload_file.await_count == 1


def test_upload_raises_on_missing_source() -> None:
    env = AsyncMock()

    with pytest.raises(FileNotFoundError, match="does not exist"):
        asyncio.run(upload_sandbox_files(env, [("/app/AGENTS.md", "/nonexistent/path.md")]))
