"""Cursor CLI (`cursor-agent -p`) subprocess evaluator backend."""

from __future__ import annotations

import asyncio
import errno
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from rich.console import Console

from nasde_toolkit.config import EvaluationConfig
from nasde_toolkit.evaluator_backends.claude_subprocess import _extract_result_text, _resolve_path
from nasde_toolkit.evaluator_backends.protocol import AGENT_DIFF_FILENAME
from nasde_toolkit.token_metrics import CURSOR_MODEL_PREFIX

console = Console()

_WINDOWS_COMMAND_LINE_LIMIT = 32767

_PROMPT_SIZE_HINT = (
    "cursor-agent accepts the prompt only as an argument. "
    "Use a smaller assessment rubric or another judge backend (\\[evaluation] backend)."
)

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
    `--add-dir`, so the workspace is never written to. Staged MCP servers are
    approved one by one with `cursor-agent mcp enable` in that temp dir (the
    approval is keyed on server name and config), never with `--approve-mcps`,
    so an agent-written workspace server is not approved; their tool calls are
    allowed by a temp-dir `.cursor/cli.json` rule `Mcp(<name>:*)` per staged
    server, since headless `cursor-agent` rejects any MCP call no permission
    rule allows. `max_turns` has no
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
            full_command = [*cmd, "--", prompt]
            _ensure_command_fits_windows_limit(full_command)
            if temp_dir:
                await self._approve_staged_mcp_servers(temp_dir)
            return await self._run_subprocess(full_command, temp_dir or workspace_path, dict(os.environ))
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
        if eval_config.allowed_tools is None:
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
        _stage_mcp_config(eval_config, project_root, cursor_dir)
        _stage_system_prompt_rule(eval_config, cursor_dir)
        cmd.extend(["--add-dir", str(workspace_path.resolve())])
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
            eval_config.model.removeprefix(CURSOR_MODEL_PREFIX),
        ]
        if trial_dir is not None and (eval_config.include_trajectory or (trial_dir / AGENT_DIFF_FILENAME).exists()):
            cmd.extend(["--add-dir", str(trial_dir.resolve())])
        return cmd

    async def _approve_staged_mcp_servers(self, context_dir: Path) -> None:
        staged_mcp = context_dir / ".cursor" / "mcp.json"
        if not staged_mcp.exists():
            return
        for server_name in json.loads(staged_mcp.read_text(encoding="utf-8")).get("mcpServers", {}):
            await self._enable_mcp_server(server_name, context_dir)

    async def _enable_mcp_server(self, server_name: str, context_dir: Path) -> None:
        process = await asyncio.create_subprocess_exec(
            "cursor-agent",
            "mcp",
            "enable",
            server_name,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(context_dir),
        )
        stdout_bytes, stderr_bytes = await process.communicate()
        if process.returncode != 0:
            output = (stderr_bytes or stdout_bytes).decode(errors="replace").strip()
            raise RuntimeError(
                f"`cursor-agent mcp enable {server_name}` failed (exit code {process.returncode}), so the judge "
                f"would run without the \\[evaluation] mcp_config tools: {output}"
            )

    async def _run_subprocess(self, cmd: list[str], cwd: Path, env: dict[str, str]) -> str:
        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(cwd),
                env=env,
            )
        except OSError as error:
            if error.errno != errno.E2BIG:
                raise
            raise RuntimeError(
                f"cursor-agent prompt is too large for one argument (E2BIG). {_PROMPT_SIZE_HINT}"
            ) from error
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


def _ensure_command_fits_windows_limit(cmd: list[str]) -> None:
    if os.name != "nt":
        return
    command_length = len(subprocess.list2cmdline(cmd)) + 1
    if command_length > _WINDOWS_COMMAND_LINE_LIMIT:
        raise RuntimeError(
            f"cursor-agent command line is {command_length} characters, over the Windows limit of "
            f"{_WINDOWS_COMMAND_LINE_LIMIT}. {_PROMPT_SIZE_HINT}"
        )


def _has_context_options(eval_config: EvaluationConfig) -> bool:
    return bool(eval_config.skills_dir or eval_config.mcp_config or eval_config.append_system_prompt)


def _stage_skills(eval_config: EvaluationConfig, project_root: Path, cursor_dir: Path) -> None:
    if not eval_config.skills_dir:
        return
    skills_source = _resolve_path(eval_config.skills_dir, project_root)
    if skills_source.is_dir():
        shutil.copytree(skills_source, cursor_dir / "skills")


def _stage_mcp_config(eval_config: EvaluationConfig, project_root: Path, cursor_dir: Path) -> None:
    if not eval_config.mcp_config:
        return
    shutil.copyfile(_resolve_path(eval_config.mcp_config, project_root), cursor_dir / "mcp.json")
    _write_mcp_permissions(cursor_dir)


def _write_mcp_permissions(cursor_dir: Path) -> None:
    server_names = json.loads((cursor_dir / "mcp.json").read_text(encoding="utf-8")).get("mcpServers", {})
    permissions = {"allow": [f"Mcp({name}:*)" for name in server_names], "deny": []}
    (cursor_dir / "cli.json").write_text(json.dumps({"permissions": permissions}, indent=2), encoding="utf-8")


def _stage_system_prompt_rule(eval_config: EvaluationConfig, cursor_dir: Path) -> None:
    if not eval_config.append_system_prompt:
        return
    rules_dir = cursor_dir / "rules"
    rules_dir.mkdir()
    (rules_dir / "nasde-judge.mdc").write_text(
        _JUDGE_RULE_TEMPLATE.format(prompt=eval_config.append_system_prompt), encoding="utf-8"
    )
