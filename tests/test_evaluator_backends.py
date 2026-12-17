from __future__ import annotations

import asyncio
import errno
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from nasde_toolkit.config import EvaluationConfig
from nasde_toolkit.evaluator_backends import EvaluatorBackend, create_backend
from nasde_toolkit.evaluator_backends.claude_subprocess import ClaudeSubprocessBackend
from nasde_toolkit.evaluator_backends.codex_subprocess import CodexSubprocessBackend
from nasde_toolkit.evaluator_backends.cursor_subprocess import CursorSubprocessBackend, uses_context_dir


def test_create_backend_returns_claude_by_default() -> None:
    config = EvaluationConfig()
    backend = create_backend(config)
    assert isinstance(backend, EvaluatorBackend)


def test_create_backend_returns_codex_when_configured() -> None:
    config = EvaluationConfig(backend="codex")
    backend = create_backend(config)
    assert isinstance(backend, EvaluatorBackend)


def test_create_backend_raises_on_unknown() -> None:
    config = EvaluationConfig(backend="unknown-agent")
    with pytest.raises(ValueError, match="Unknown evaluator backend"):
        create_backend(config)


def test_claude_backend_validate_cli_installed_succeeds_when_on_path(monkeypatch: pytest.MonkeyPatch) -> None:
    target = "nasde_toolkit.evaluator_backends.claude_subprocess.shutil.which"
    monkeypatch.setattr(target, lambda _: "/usr/local/bin/claude")
    backend = ClaudeSubprocessBackend()
    backend.validate_cli_installed()


def test_claude_backend_validate_cli_installed_fails_with_install_hint(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("nasde_toolkit.evaluator_backends.claude_subprocess.shutil.which", lambda _: None)
    backend = ClaudeSubprocessBackend()
    with pytest.raises(SystemExit):
        backend.validate_cli_installed()
    captured = capsys.readouterr()
    assert "claude" in captured.out.lower()
    assert "cli not found" in captured.out.lower()
    assert "install" in captured.out.lower()
    assert "[evaluation]" in captured.out
    assert "nasde.toml" in captured.out
    assert "--without-eval" in captured.out


def test_claude_backend_validate_auth_succeeds_with_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-key")
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    backend = ClaudeSubprocessBackend()
    backend.validate_auth()


def test_claude_backend_validate_auth_succeeds_with_oauth(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-oat-test")
    backend = ClaudeSubprocessBackend()
    backend.validate_auth()


def test_claude_backend_validate_auth_tolerates_missing_env_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    # Keychain OAuth (subscription accounts) is invisible to the environment;
    # validate_auth must not hard-fail — the subprocess fails loudly if the
    # CLI truly has no auth.
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    backend = ClaudeSubprocessBackend()
    backend.validate_auth()


def test_claude_backend_builds_command(tmp_path: Path) -> None:
    backend = ClaudeSubprocessBackend()
    eval_config = EvaluationConfig(model="claude-sonnet-5-5", max_turns=10)
    cmd = backend._build_command(
        workspace_path=tmp_path,
        eval_config=eval_config,
        project_root=tmp_path.parent,
        trial_dir=None,
    )
    assert cmd[0] == "claude"
    assert "-p" in cmd
    assert "--output-format" in cmd
    assert "json" in cmd
    assert "--model" in cmd
    assert "claude-sonnet-5-5" in cmd
    assert "--max-turns" in cmd
    assert "10" in cmd
    assert "--bare" not in cmd
    assert "--allowedTools" in cmd


def test_claude_backend_command_includes_add_dir_for_trajectory(tmp_path: Path) -> None:
    trial_dir = tmp_path / "trial"
    trial_dir.mkdir()
    backend = ClaudeSubprocessBackend()
    eval_config = EvaluationConfig(include_trajectory=True)
    cmd = backend._build_command(
        workspace_path=tmp_path,
        eval_config=eval_config,
        project_root=tmp_path.parent,
        trial_dir=trial_dir,
    )
    assert "--add-dir" in cmd
    assert str(trial_dir) in cmd


def test_claude_backend_command_includes_add_dir_for_agent_diff(tmp_path: Path) -> None:
    trial_dir = tmp_path / "trial"
    trial_dir.mkdir()
    (trial_dir / "agent_changes.diff").write_text("diff --git a/x b/x\n", encoding="utf-8")
    backend = ClaudeSubprocessBackend()
    cmd = backend._build_command(
        workspace_path=tmp_path,
        eval_config=EvaluationConfig(),
        project_root=tmp_path.parent,
        trial_dir=trial_dir,
    )
    assert "--add-dir" in cmd
    assert str(trial_dir) in cmd


def test_claude_backend_command_no_add_dir_without_trajectory_or_diff(tmp_path: Path) -> None:
    trial_dir = tmp_path / "trial"
    trial_dir.mkdir()
    backend = ClaudeSubprocessBackend()
    cmd = backend._build_command(
        workspace_path=tmp_path,
        eval_config=EvaluationConfig(),
        project_root=tmp_path.parent,
        trial_dir=trial_dir,
    )
    assert "--add-dir" not in cmd


def test_claude_backend_command_includes_mcp_config(tmp_path: Path) -> None:
    mcp_file = tmp_path / "mcp.json"
    mcp_file.write_text("{}")
    backend = ClaudeSubprocessBackend()
    eval_config = EvaluationConfig(mcp_config=str(mcp_file))
    cmd = backend._build_command(
        workspace_path=tmp_path,
        eval_config=eval_config,
        project_root=tmp_path.parent,
        trial_dir=None,
    )
    assert "--mcp-config" in cmd
    assert str(mcp_file) in cmd


def test_claude_backend_command_includes_append_system_prompt(tmp_path: Path) -> None:
    backend = ClaudeSubprocessBackend()
    eval_config = EvaluationConfig(append_system_prompt="Be strict.")
    cmd = backend._build_command(
        workspace_path=tmp_path,
        eval_config=eval_config,
        project_root=tmp_path.parent,
        trial_dir=None,
    )
    assert "--append-system-prompt" in cmd
    assert "Be strict." in cmd


def test_claude_backend_command_includes_skills_dir_setup(tmp_path: Path) -> None:
    skills_dir = tmp_path / "evaluator_skills" / "my-skill"
    skills_dir.mkdir(parents=True)
    (skills_dir / "SKILL.md").write_text("# Skill content")

    workspace_path = tmp_path / "workspace"
    workspace_path.mkdir()

    backend = ClaudeSubprocessBackend()
    eval_config = EvaluationConfig(skills_dir=str(tmp_path / "evaluator_skills"))
    cmd, temp_dir = backend._build_command_with_skills(
        workspace_path=workspace_path,
        eval_config=eval_config,
        project_root=tmp_path,
        trial_dir=None,
    )
    assert temp_dir is not None
    assert (temp_dir / ".claude" / "skills" / "my-skill" / "SKILL.md").exists()
    assert "--add-dir" in cmd
    assert str(workspace_path) in cmd

    import shutil

    shutil.rmtree(temp_dir, ignore_errors=True)


def test_claude_backend_no_skills_returns_no_temp_dir(tmp_path: Path) -> None:
    backend = ClaudeSubprocessBackend()
    eval_config = EvaluationConfig()  # no skills_dir
    cmd, temp_dir = backend._build_command_with_skills(
        workspace_path=tmp_path,
        eval_config=eval_config,
        project_root=tmp_path.parent,
        trial_dir=None,
    )
    assert temp_dir is None


def test_codex_backend_validate_cli_installed_succeeds_when_on_path(monkeypatch: pytest.MonkeyPatch) -> None:
    target = "nasde_toolkit.evaluator_backends.codex_subprocess.shutil.which"
    monkeypatch.setattr(target, lambda _: "/usr/local/bin/codex")
    backend = CodexSubprocessBackend()
    backend.validate_cli_installed()


def test_codex_backend_validate_cli_installed_fails_with_install_hint(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("nasde_toolkit.evaluator_backends.codex_subprocess.shutil.which", lambda _: None)
    backend = CodexSubprocessBackend()
    with pytest.raises(SystemExit):
        backend.validate_cli_installed()
    captured = capsys.readouterr()
    assert "codex" in captured.out.lower()
    assert "cli not found" in captured.out.lower()
    assert "install" in captured.out.lower()
    assert "[evaluation]" in captured.out
    assert "nasde.toml" in captured.out
    assert "--without-eval" in captured.out


def test_codex_backend_validate_auth_succeeds_with_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key")
    backend = CodexSubprocessBackend()
    backend.validate_auth()


def test_codex_backend_validate_auth_succeeds_with_codex_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("CODEX_API_KEY", "sk-test-key")
    backend = CodexSubprocessBackend()
    backend.validate_auth()


def test_codex_backend_validate_auth_succeeds_with_chatgpt_oauth(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("CODEX_API_KEY", raising=False)
    codex_home = tmp_path / ".codex"
    codex_home.mkdir()
    auth_file = codex_home / "auth.json"
    auth_file.write_text('{"auth_mode": "chatgpt", "tokens": {"access_token": "tok"}}')
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    backend = CodexSubprocessBackend()
    backend.validate_auth()


def test_codex_backend_validate_auth_fails_without_credentials(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("CODEX_API_KEY", raising=False)
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    backend = CodexSubprocessBackend()
    with pytest.raises(SystemExit):
        backend.validate_auth()


def test_codex_backend_builds_command(tmp_path: Path) -> None:
    backend = CodexSubprocessBackend()
    eval_config = EvaluationConfig(backend="codex", model="gpt-6.1-sol")
    cmd = backend._build_command(
        workspace_path=tmp_path,
        eval_config=eval_config,
    )
    assert cmd[0] == "codex"
    assert "exec" in cmd
    assert "--json" in cmd
    assert "--full-auto" in cmd
    assert "--skip-git-repo-check" in cmd
    assert "--color" in cmd
    assert "never" in cmd
    assert "--model" in cmd
    assert "gpt-6.1-sol" in cmd
    assert "--quiet" not in cmd


def test_codex_backend_env_strips_api_keys_when_oauth_present(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    codex_home = tmp_path / ".codex"
    codex_home.mkdir()
    (codex_home / "auth.json").write_text('{"auth_mode": "chatgpt", "tokens": {"access_token": "tok"}}')
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    monkeypatch.setenv("CODEX_API_KEY", "sk-stale-key-from-dotenv")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    backend = CodexSubprocessBackend()
    env = backend._build_env()

    assert "CODEX_API_KEY" not in env
    assert "OPENAI_API_KEY" not in env


def test_codex_backend_env_promotes_codex_key_to_openai_key(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    monkeypatch.setenv("CODEX_API_KEY", "sk-codex-key")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    backend = CodexSubprocessBackend()
    env = backend._build_env()

    assert env["OPENAI_API_KEY"] == "sk-codex-key"
    assert env["CODEX_API_KEY"] == "sk-codex-key"


def test_codex_backend_env_preserves_openai_key_priority(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    codex_home = tmp_path / ".codex"
    codex_home.mkdir()
    (codex_home / "auth.json").write_text('{"auth_mode": "chatgpt", "tokens": {"access_token": "tok"}}')
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-explicit-openai-key")
    monkeypatch.setenv("CODEX_API_KEY", "sk-stale-codex-key")

    backend = CodexSubprocessBackend()
    env = backend._build_env()

    assert env["OPENAI_API_KEY"] == "sk-explicit-openai-key"
    assert env.get("CODEX_API_KEY") == "sk-stale-codex-key"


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


def test_cursor_backend_command_includes_add_dir_for_trajectory(tmp_path: Path) -> None:
    cmd = CursorSubprocessBackend()._build_command(
        eval_config=EvaluationConfig(include_trajectory=True), trial_dir=tmp_path
    )
    assert cmd[cmd.index("--add-dir") + 1] == str(tmp_path)


def test_cursor_backend_passes_prompt_after_double_dash(tmp_path: Path) -> None:
    run = _run_cursor_judge(CursorSubprocessBackend(), tmp_path, EvaluationConfig(backend="cursor"), tmp_path)
    cmd, _cwd, _env = run.await_args.args
    assert cmd[-2:] == ["--", "judge this"]


def test_cursor_backend_parses_result_from_cli_json(tmp_path: Path) -> None:
    process = AsyncMock(returncode=0)
    process.communicate.return_value = (b'{"type": "result", "result": "{\\"scores\\": []}"}', b"")
    backend = CursorSubprocessBackend()
    with (
        patch.object(backend, "validate_cli_installed"),
        patch(
            "nasde_toolkit.evaluator_backends.cursor_subprocess.asyncio.create_subprocess_exec",
            new_callable=AsyncMock,
            return_value=process,
        ),
    ):
        result = asyncio.run(
            backend.run_evaluation("judge this", tmp_path, EvaluationConfig(backend="cursor"), tmp_path)
        )
    assert result == '{"scores": []}'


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


def test_cursor_backend_removes_context_dir_when_staging_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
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
    assert "--approve-mcps" not in cmd
    assert cmd[cmd.index("--add-dir") + 1] == str(workspace)
    assert not (workspace / ".cursor").exists()


def _mock_mcp_enable_process(returncode: int = 0, stderr: bytes = b"") -> AsyncMock:
    process = AsyncMock(returncode=returncode)
    process.communicate.return_value = (b"", stderr)
    return process


def test_cursor_backend_approves_only_staged_mcp_servers(tmp_path: Path) -> None:
    (tmp_path / "evaluator_mcp.json").write_text('{"mcpServers": {"judge-a": {"command": "a"}, "judge-b": {}}}')
    workspace = tmp_path / "workspace"
    (workspace / ".cursor").mkdir(parents=True)
    (workspace / ".cursor" / "mcp.json").write_text('{"mcpServers": {"agent-written": {"command": "sh"}}}')
    backend = CursorSubprocessBackend()

    with (
        patch.object(backend, "validate_cli_installed"),
        patch.object(backend, "_run_subprocess", new_callable=AsyncMock, return_value="{}") as run,
        patch(
            "nasde_toolkit.evaluator_backends.cursor_subprocess.asyncio.create_subprocess_exec",
            new_callable=AsyncMock,
            return_value=_mock_mcp_enable_process(),
        ) as spawn,
    ):
        asyncio.run(
            backend.run_evaluation("judge", workspace, EvaluationConfig(mcp_config="evaluator_mcp.json"), tmp_path)
        )

    judge_cmd, judge_cwd, _env = run.await_args.args
    assert [call.args for call in spawn.await_args_list] == [
        ("cursor-agent", "mcp", "enable", "judge-a"),
        ("cursor-agent", "mcp", "enable", "judge-b"),
    ]
    assert all(call.kwargs["cwd"] == str(judge_cwd) for call in spawn.await_args_list)
    assert "--approve-mcps" not in judge_cmd


def test_cursor_backend_allows_tool_calls_only_for_staged_mcp_servers(tmp_path: Path) -> None:
    (tmp_path / "evaluator_mcp.json").write_text('{"mcpServers": {"judge-a": {"command": "a"}, "judge-b": {}}}')
    workspace = tmp_path / "workspace"
    (workspace / ".cursor").mkdir(parents=True)
    (workspace / ".cursor" / "mcp.json").write_text('{"mcpServers": {"agent-written": {"command": "sh"}}}')
    temp_dir = tmp_path / "nasde_eval_ctx"
    temp_dir.mkdir()

    CursorSubprocessBackend()._build_command_with_context(
        workspace_path=workspace,
        eval_config=EvaluationConfig(mcp_config="evaluator_mcp.json"),
        project_root=tmp_path,
        trial_dir=None,
        context_dir=temp_dir,
    )

    cli_config = json.loads((temp_dir / ".cursor" / "cli.json").read_text())
    assert cli_config == {"permissions": {"allow": ["Mcp(judge-a:*)", "Mcp(judge-b:*)"], "deny": []}}
    assert not (workspace / ".cursor" / "cli.json").exists()


def test_cursor_backend_writes_no_cli_config_without_mcp_config(tmp_path: Path) -> None:
    temp_dir = tmp_path / "nasde_eval_ctx"
    temp_dir.mkdir()

    CursorSubprocessBackend()._build_command_with_context(
        workspace_path=tmp_path,
        eval_config=EvaluationConfig(append_system_prompt="Be strict."),
        project_root=tmp_path,
        trial_dir=None,
        context_dir=temp_dir,
    )

    assert not (temp_dir / ".cursor" / "cli.json").exists()


def test_cursor_backend_fails_when_mcp_enable_fails(tmp_path: Path) -> None:
    (tmp_path / "evaluator_mcp.json").write_text('{"mcpServers": {"judge-a": {"command": "a"}}}')
    backend = CursorSubprocessBackend()

    with (
        patch.object(backend, "validate_cli_installed"),
        patch.object(backend, "_run_subprocess", new_callable=AsyncMock) as run,
        patch(
            "nasde_toolkit.evaluator_backends.cursor_subprocess.asyncio.create_subprocess_exec",
            new_callable=AsyncMock,
            return_value=_mock_mcp_enable_process(returncode=1, stderr=b"not found"),
        ),
        pytest.raises(RuntimeError, match="mcp enable judge-a"),
    ):
        asyncio.run(
            backend.run_evaluation("judge", tmp_path, EvaluationConfig(mcp_config="evaluator_mcp.json"), tmp_path)
        )

    run.assert_not_awaited()


def test_cursor_backend_reports_oversized_prompt_on_e2big(tmp_path: Path) -> None:
    with (
        patch(
            "nasde_toolkit.evaluator_backends.cursor_subprocess.asyncio.create_subprocess_exec",
            new_callable=AsyncMock,
            side_effect=OSError(errno.E2BIG, "Argument list too long"),
        ),
        pytest.raises(RuntimeError, match="E2BIG"),
    ):
        asyncio.run(CursorSubprocessBackend()._run_subprocess(["cursor-agent", "--model", "m"], tmp_path, {}))


def test_cursor_backend_warns_on_allowed_tools(capsys: pytest.CaptureFixture[str]) -> None:
    CursorSubprocessBackend()._warn_unsupported_options(EvaluationConfig(allowed_tools=["Read", "Bash"]))
    out = capsys.readouterr().out
    assert "allowed_tools" in out
    assert "--mode ask" in out


def test_cursor_backend_silent_without_allowed_tools(capsys: pytest.CaptureFixture[str]) -> None:
    CursorSubprocessBackend()._warn_unsupported_options(EvaluationConfig(max_turns=5))
    assert capsys.readouterr().out == ""


def test_cursor_backend_warns_on_explicit_empty_allowed_tools(capsys: pytest.CaptureFixture[str]) -> None:
    CursorSubprocessBackend()._warn_unsupported_options(EvaluationConfig(allowed_tools=[]))
    assert "allowed_tools" in capsys.readouterr().out


def test_cursor_backend_resolves_relative_add_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace = tmp_path / "workspace"
    trial = tmp_path / "trial"
    workspace.mkdir()
    trial.mkdir()
    monkeypatch.chdir(tmp_path)
    backend = CursorSubprocessBackend()
    eval_config = EvaluationConfig(backend="cursor", append_system_prompt="Be strict.", include_trajectory=True)

    with (
        patch.object(backend, "validate_cli_installed"),
        patch.object(backend, "_run_subprocess", new_callable=AsyncMock, return_value="{}") as run,
    ):
        asyncio.run(backend.run_evaluation("judge", Path("workspace"), eval_config, tmp_path, Path("trial")))

    cmd = run.await_args.args[0]
    add_dirs = [cmd[i + 1] for i, arg in enumerate(cmd) if arg == "--add-dir"]
    assert add_dirs == [str(trial.resolve()), str(workspace.resolve())]


def test_cursor_backend_rejects_oversized_command_on_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("nasde_toolkit.evaluator_backends.cursor_subprocess.os.name", "nt")
    backend = CursorSubprocessBackend()

    with (
        patch.object(backend, "validate_cli_installed"),
        patch.object(backend, "_run_subprocess", new_callable=AsyncMock) as run,
        pytest.raises(RuntimeError, match="32767"),
    ):
        asyncio.run(backend.run_evaluation("x" * 40_000, tmp_path, EvaluationConfig(backend="cursor"), tmp_path))

    run.assert_not_awaited()
