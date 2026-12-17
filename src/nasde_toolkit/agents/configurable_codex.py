"""Configurable Codex agent for Harbor evaluations.

Harbor's built-in Codex agent handles CLI installation, command construction,
and token/trajectory parsing. It can authenticate via either ``OPENAI_API_KEY``
or a ChatGPT OAuth ``auth.json``.

Auth note (harbor 0.13): the Codex agent now **defaults to OPENAI_API_KEY** and
only uploads a ChatGPT OAuth ``auth.json`` when ``CODEX_AUTH_JSON_PATH`` or
``CODEX_FORCE_AUTH_JSON`` is set. Without an API key it would otherwise write an
empty key into the sandbox (``Incorrect API key provided: ''``). The runner's
``_ensure_auth`` opts into OAuth by setting ``CODEX_FORCE_AUTH_JSON=true`` when no
API key is present but ``~/.codex/auth.json`` exists, so subscription auth works
out of the box. ``OPENAI_API_KEY``/``CODEX_API_KEY`` always take priority.

``ConfigurableCodex`` fills two remaining gaps:

1. A ``sandbox_files`` mapping (via ``AgentConfig.kwargs``) that uploads
   arbitrary files (e.g. ``AGENTS.md``) into the container during ``setup()``.
2. A DNS-resolver fallback for cloud sandboxes whose default resolver cannot
   reach ``api.openai.com``.

Everything else (auth, model selection, reasoning effort) stays in Harbor.

Usage in harbor_config.json::

    {
      "agents": [{
        "import_path": "nasde_toolkit.agents.configurable_codex:ConfigurableCodex",
        "model_name": "gpt-6.1-sol",
        "kwargs": {
          "sandbox_files": {
            "/app/AGENTS.md": "path/to/AGENTS.md"
          }
        }
      }]
    }
"""

from __future__ import annotations

from typing import Any

from harbor.agents.installed.codex import Codex, CodexOptions
from harbor.environments.base import BaseEnvironment
from pydantic import Field

from nasde_toolkit.agents.sandbox_setup import ensure_dns_resolution, upload_sandbox_files

_DNS_FIX_COMMAND = (
    "timeout 5 getent hosts api.openai.com >/dev/null 2>&1"
    " || printf 'nameserver 8.8.8.8\\nnameserver 1.1.1.1\\n' > /etc/resolv.conf"
)


class ConfigurableCodexOptions(CodexOptions):
    """CodexOptions plus nasde's ``sandbox_files`` kwarg.

    Harbor's preflight validates raw kwargs against ``options_model`` with
    ``extra="forbid"`` before the agent is constructed, so every nasde kwarg
    must be declared here. The field has no ``Cli``/``Env`` annotation and is
    therefore never rendered into the agent command or environment.
    """

    sandbox_files: dict[str, str] | None = Field(
        default=None,
        description="Container path -> host file path, uploaded into the sandbox during setup().",
    )


class ConfigurableCodex(Codex):
    """Codex with declarative file injection into the sandbox.

    Args:
        sandbox_files: Mapping of container paths to host-relative file paths.
            Each entry is uploaded into the sandbox during setup() before
            the agent starts. Paths are resolved relative to CWD.
    """

    options_model = ConfigurableCodexOptions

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
        return "configurable-codex"

    async def setup(self, environment: BaseEnvironment) -> None:
        """Fix cloud DNS, run base setup, then upload configured files."""
        await ensure_dns_resolution(environment, _DNS_FIX_COMMAND)
        await super().setup(environment)
        await upload_sandbox_files(environment, self._sandbox_files.items())
