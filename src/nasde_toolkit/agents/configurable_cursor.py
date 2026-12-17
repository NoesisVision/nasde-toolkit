"""Configurable Cursor CLI agent for Harbor evaluations.

Harbor's built-in CursorCli handles installing ``cursor-agent``, command
construction (``--yolo`` also auto-approves MCP servers), stream-json →
trajectory conversion, MCP registration (``~/.cursor/mcp.json``), native skill
injection (``config.agent.skills`` → ``~/.cursor/skills``) and cost estimation
(its ``pricing`` kwarg, then a built-in table, then LiteLLM). What CursorCli
lacks or gets wrong:

1. A mechanism to inject arbitrary files (e.g. AGENTS.md) into the sandbox
   before the agent starts — ``sandbox_files``, as for ConfigurableClaude.
2. Reasoning effort as ``cursor-agent`` accepts it. CursorCli renders
   ``model[effort=X]``, which the CLI rejects for plain models; it lists effort
   as suffixed slugs (``claude-opus-5-5-high``). This class renders
   ``<slug>-<effort>`` and keeps Harbor's bracket form only for models already
   written as ``base[...]``.
3. Per-step token/cost ``metrics``. CursorCli fills only ``final_metrics``, so
   nasde's deferred Opik span patch (ADR-006) never emitted Cursor agent spans.
   When the stream has per-call usage events (``type: usage``,
   ``subtype: model_call``), this class attaches each to its matching step.
   ``cursor-agent`` 2026.12.10 sends none (only the final ``result`` event
   carries usage), so otherwise every agent step gets zero metrics and the last
   one gets the run totals from ``final_metrics``: all agent steps reach Opik
   and the trace total is correct, but the per-step split is not real (ADR-015).
4. Isolation from the Cursor account. ``cursor-agent`` loads every plugin
   enabled on the account behind ``CURSOR_API_KEY`` (skills, MCP servers,
   hooks); ``run()`` blocks the two plugin download targets first, so account
   plugins are excluded. Cursor's built-in skills, nasde's skills and skills
   in the task workspace (e.g. ``/app/.claude/skills``) still load (ADR-015).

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

from typing import Any

from harbor.agents.installed.cursor_cli import (
    _MODEL_BRACKET_RE,
    CursorAssistantMessage,
    CursorCli,
    CursorCliOptions,
    CursorThinkingBlock,
    CursorToolCall,
)
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext
from harbor.models.trajectories import Metrics, Step, Trajectory
from pydantic import Field

from nasde_toolkit.agents.sandbox_setup import ensure_dns_resolution, upload_sandbox_files

_DNS_FIX_COMMAND = (
    "timeout 5 getent hosts api2.cursor.sh >/dev/null 2>&1"
    " || printf 'nameserver 8.8.8.8\\nnameserver 1.1.1.1\\n' > /etc/resolv.conf"
)

_BLOCK_ACCOUNT_PLUGINS_COMMAND = (
    'set -e; plugins="$HOME/.cursor/plugins"; mkdir -p "$plugins"; '
    "for target in cache marketplaces; do "
    'path="$plugins/$target"; '
    'if [ -f "$path" ] && [ ! -L "$path" ] && [ ! -s "$path" ]; then continue; fi; '
    'if [ -d "$path" ] && [ ! -L "$path" ] && [ -z "$(ls -A "$path")" ]; then rmdir "$path"; fi; '
    'if [ -e "$path" ] || [ -L "$path" ]; then '
    'echo "nasde: $path already holds data; refusing to block Cursor account plugins over it'
    ' (start the trial with a fresh HOME, without a mounted ~/.cursor/plugins)" >&2; exit 1; fi; '
    ': > "$path"; '
    "done"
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
        await ensure_dns_resolution(environment, _DNS_FIX_COMMAND)
        await upload_sandbox_files(environment, self._sandbox_files.items())
        await super().setup(environment)

    async def run(self, instruction: str, environment: BaseEnvironment, context: AgentContext) -> None:
        """Block the plugins of the account behind CURSOR_API_KEY, then run cursor-agent.

        ``cursor-agent`` downloads the account's plugins (skills, MCP servers,
        hooks) into ``~/.cursor/plugins/{cache,marketplaces}`` at session start,
        with no flag, env var or config key to turn it off. A regular file at
        each of those two paths makes the downloads fail (ENOTDIR, also for
        root). The block runs here, as the user that launches ``cursor-agent``
        (a multi-step trial may run a step as a different user than setup), and
        never deletes data: a download target that already holds data stops the
        trial instead (ADR-015).
        """
        await self.exec_as_agent(environment, command=_BLOCK_ACCOUNT_PLUGINS_COMMAND)
        await super().run(instruction, environment, context)

    def _model_arg(self) -> str:
        harbor_model_arg: str = super()._model_arg()
        effort = self.options.reasoning_effort
        model_slug: str = self._parse_model_name(self.model_name or "")[1]
        if effort is None or _MODEL_BRACKET_RE.fullmatch(model_slug):
            return harbor_model_arg
        return f"{model_slug}-{effort}"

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
        if not usage_by_step:
            _attach_run_totals_to_last_agent_step(trajectory)
            return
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


def _attach_run_totals_to_last_agent_step(trajectory: Trajectory) -> None:
    final_metrics = trajectory.final_metrics
    if final_metrics is None or (
        final_metrics.total_prompt_tokens is None and final_metrics.total_completion_tokens is None
    ):
        return
    agent_steps = [step for step in trajectory.steps if step.source == "agent"]
    if not agent_steps:
        return
    zero_cost = 0.0 if final_metrics.total_cost_usd is not None else None
    for step in agent_steps[:-1]:
        step.metrics = Metrics(prompt_tokens=0, completion_tokens=0, cached_tokens=0, cost_usd=zero_cost)
    agent_steps[-1].metrics = Metrics(
        prompt_tokens=final_metrics.total_prompt_tokens or 0,
        completion_tokens=final_metrics.total_completion_tokens or 0,
        cached_tokens=final_metrics.total_cached_tokens or 0,
        cost_usd=final_metrics.total_cost_usd,
    )
