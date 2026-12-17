"""Configurable Claude Code agent for Harbor evaluations.

Harbor's built-in ClaudeCode agent handles MCP servers declared in the JSON
config and reads authentication credentials from the environment natively.
However, it has no mechanism to inject arbitrary files (e.g. CLAUDE.md) into
the sandbox before the agent starts.

ConfigurableClaude fills that single gap: it accepts a sandbox_files mapping
via AgentConfig.kwargs and uploads each file into the container during setup().
Everything else (auth, MCP servers, model selection) stays in the JSON config.

Usage in harbor_config.json::

    {
      "agents": [{
        "import_path": "nasde_toolkit.agents.configurable_claude:ConfigurableClaude",
        "model_name": "claude-sonnet-5-5",
        "kwargs": {
          "sandbox_files": {
            "/app/CLAUDE.md": "path/to/CLAUDE.md"
          }
        }
      }]
    }
"""

from __future__ import annotations

from typing import Any

from harbor.agents.installed.claude_code import ClaudeCode, ClaudeCodeOptions
from harbor.environments.base import BaseEnvironment
from pydantic import Field

from nasde_toolkit.agents.sandbox_setup import ensure_dns_resolution, upload_sandbox_files

_DNS_FIX_COMMAND = (
    "timeout 5 getent hosts claude.ai >/dev/null 2>&1"
    " || printf 'nameserver 8.8.8.8\\nnameserver 1.1.1.1\\n' > /etc/resolv.conf"
)


class ConfigurableClaudeOptions(ClaudeCodeOptions):
    """ClaudeCodeOptions plus nasde's ``sandbox_files`` kwarg.

    Harbor's preflight validates raw kwargs against ``options_model`` with
    ``extra="forbid"`` before the agent is constructed, so every nasde kwarg
    must be declared here. The field has no ``Cli``/``Env`` annotation and is
    therefore never rendered into the agent command or environment.
    """

    sandbox_files: dict[str, str] | None = Field(
        default=None,
        description="Container path -> host file path, uploaded into the sandbox during setup().",
    )


class ConfigurableClaude(ClaudeCode):
    """ClaudeCode with declarative file injection into the sandbox.

    Args:
        sandbox_files: Mapping of container paths to host-relative file paths.
            Each entry is uploaded into the sandbox during setup() before
            the agent starts. Paths are resolved relative to CWD.
    """

    options_model = ConfigurableClaudeOptions

    def __init__(
        self,
        sandbox_files: dict[str, str] | None = None,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._sandbox_files = sandbox_files or {}

    @staticmethod
    def name() -> str:
        return "configurable-claude-code"

    async def setup(self, environment: BaseEnvironment) -> None:
        """Fix cloud DNS, upload files, then run base setup.

        Files must be uploaded BEFORE super().setup() because Harbor's
        ClaudeCode.setup() copies skills from ~/.claude/skills/ into
        the Claude config directory. Our sandbox_files that target
        ~/.claude/skills/ need to be in place before that copy happens.
        """
        await ensure_dns_resolution(environment, _DNS_FIX_COMMAND)
        await self._upload_sandbox_files(environment)
        await super().setup(environment)

    async def _upload_sandbox_files(self, environment: BaseEnvironment) -> None:
        uploads = [
            (upload_path, source_path)
            for target_path, source_path in self._sandbox_files.items()
            for upload_path in _expand_skill_targets(target_path)
        ]
        await upload_sandbox_files(environment, uploads)


def _expand_skill_targets(target_path: str) -> list[str]:
    """Expand a skill target path to include both /app/ and ~/.claude/ locations.

    Harbor's ClaudeCode.setup() copies skills from ~/.claude/skills/ into
    its internal config directory. Skills placed only under /app/.claude/
    won't be discovered. This ensures skills are available in both locations.
    """
    app_skills_prefix = "/app/.claude/skills/"
    if target_path.startswith(app_skills_prefix):
        relative = target_path[len(app_skills_prefix) :]
        home_path = f"/root/.claude/skills/{relative}"
        return [target_path, home_path]
    return [target_path]
