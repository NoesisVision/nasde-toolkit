"""Post-hoc assessment evaluation via pluggable subprocess backends.

Analyzes AI-generated artifacts from Harbor trials against assessment criteria
and optional ground truth. Scores are written locally and optionally uploaded
to Opik as feedback scores on existing traces.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import statistics
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from rich.console import Console

from nasde_toolkit.config import EvaluationConfig
from nasde_toolkit.evaluator_backends import create_backend
from nasde_toolkit.evaluator_backends.cursor_subprocess import uses_context_dir
from nasde_toolkit.evaluator_backends.protocol import AGENT_DIFF_FILENAME
from nasde_toolkit.pricing import ModelPrice, load_pricing_layered
from nasde_toolkit.token_metrics import build_trial_economics
from nasde_toolkit.workspace_diff import capture_diffstat, capture_patch

console = Console()


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class DimensionScore:
    """Score for a single evaluation dimension."""

    name: str
    score: int
    max_score: int
    reasoning: str = ""


@dataclass
class EvaluationResult:
    """Complete evaluation result for a single trial."""

    task_name: str
    trial_name: str
    agent_name: str
    evaluator_model: str
    timestamp: str
    dimensions: list[DimensionScore] = field(default_factory=list)
    total_score: int = 0
    normalized_score: float = 0.0
    summary: str = ""
    harbor_reward: float = 0.0
    duration_sec: float = 0.0
    dimensions_fingerprint: str = ""
    precheck: dict | None = None


@dataclass
class DimensionStats:
    """Aggregate statistics for one dimension across repeated evaluations."""

    name: str
    max_score: int
    mean: float
    std: float
    min: float
    max: float


@dataclass
class EvaluatorGroupSummary:
    """Mean aggregate over evaluations sharing one (evaluator model, rubric).

    Averages are computed only within a single (evaluator_model,
    dimensions_fingerprint) cluster — a different judge model OR a changed
    assessment_dimensions.json rubric is a different benchmark, never mixed.
    """

    evaluator_model: str
    dimensions_fingerprint: str
    n: int
    dominant: bool
    dimensions: list[DimensionStats] = field(default_factory=list)
    normalized_score_mean: float = 0.0
    normalized_score_std: float = 0.0
    normalized_score_min: float = 0.0
    normalized_score_max: float = 0.0
    total_score_mean: float = 0.0
    harbor_reward: float = 0.0
    duration_sec_mean: float = 0.0


@dataclass
class AssessmentSummary:
    """Representative result of a trial: per-evaluator-cluster mean aggregates.

    Token/cost economics live here (per-trial, one agent run) rather than in
    EvaluatorGroupSummary, which averages over repeated judge evaluations.
    model_name is the agent's model and reasoning_effort the agent's effort
    override — together the grouping key for cross-config analysis, since
    agent_name (the variant name) distinguishes neither. reasoning_effort is the
    empty string when the run set no explicit override (it then ran at Harbor's
    family default); we record only what was explicitly set, never a synthesized
    default.
    """

    task_name: str
    trial_name: str
    agent_name: str
    groups: list[EvaluatorGroupSummary] = field(default_factory=list)
    model_name: str = ""
    reasoning_effort: str = ""
    token_usage: dict | None = None
    cost_usd: float | None = None
    pricing_as_of: str | None = None
    cost_source: str | None = None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def evaluate_job(
    job_dir: Path,
    project_root: Path,
    project_name: str,
    with_opik: bool = False,
    max_concurrent: int = 10,
    eval_config: EvaluationConfig | None = None,
) -> list[EvaluationResult]:
    """Evaluate all trials in a job directory (concurrently)."""
    eval_config = eval_config or EvaluationConfig()
    trial_dirs = _collect_trial_dirs(job_dir)

    if not trial_dirs:
        console.print("[yellow]No trial directories found.[/yellow]")
        return []

    _warn_if_throttled(trial_dirs, max_concurrent, eval_config.eval_repetitions)
    semaphore = asyncio.Semaphore(max_concurrent)
    pricing = load_pricing_layered(project_root)
    coros = [
        _evaluate_and_record_trial(
            td,
            project_root,
            project_name,
            with_opik,
            semaphore,
            eval_config,
            pricing,
        )
        for td in trial_dirs
    ]
    all_results = await asyncio.gather(*coros)
    return [r for r in all_results if r is not None]


async def evaluate_and_record_trial(
    trial_dir: Path,
    project_root: Path,
    project_name: str,
    with_opik: bool,
    semaphore: asyncio.Semaphore,
    eval_config: EvaluationConfig | None = None,
    pricing: dict[str, ModelPrice] | None = None,
) -> EvaluationResult | None:
    """Evaluate a single trial with semaphore-based concurrency control.

    Public wrapper used by runner.py for streaming (Level 2) assessment.
    """
    eval_config = eval_config or EvaluationConfig()
    pricing = pricing if pricing is not None else load_pricing_layered(project_root)
    return await _evaluate_and_record_trial(
        trial_dir,
        project_root,
        project_name,
        with_opik,
        semaphore,
        eval_config,
        pricing,
    )


async def _evaluate_and_record_trial(
    trial_dir: Path,
    project_root: Path,
    project_name: str,
    with_opik: bool,
    semaphore: asyncio.Semaphore,
    eval_config: EvaluationConfig | None,
    pricing: dict[str, ModelPrice],
) -> EvaluationResult | None:
    eval_config = eval_config or EvaluationConfig()
    console.print(f"\n[bold]Evaluating: {trial_dir.name} (x{eval_config.eval_repetitions})[/bold]")
    try:
        evaluations = await _run_trial_evaluations(trial_dir, project_root, semaphore, eval_config)
        if not evaluations:
            return None
        for evaluation in evaluations:
            _write_evaluation_result(trial_dir, evaluation)
        summary = _write_assessment_summary(trial_dir, pricing)
        if with_opik and summary is not None:
            await asyncio.to_thread(_upload_to_opik, summary, project_name)
        return evaluations[-1]
    except Exception as exc:
        console.print(f"[red]Assessment failed for {trial_dir.name}: {exc}[/red]")
        return None


async def _run_trial_evaluations(
    trial_dir: Path,
    project_root: Path,
    semaphore: asyncio.Semaphore,
    eval_config: EvaluationConfig,
) -> list[EvaluationResult]:
    async def _one_evaluation() -> EvaluationResult | None:
        async with semaphore:
            return await evaluate_trial(trial_dir, project_root, eval_config)

    results = await asyncio.gather(
        *[_one_evaluation() for _ in range(eval_config.eval_repetitions)],
        return_exceptions=True,
    )
    return _keep_successful_evaluations(trial_dir, results)


def _keep_successful_evaluations(
    trial_dir: Path, results: list[EvaluationResult | None | BaseException]
) -> list[EvaluationResult]:
    successful: list[EvaluationResult] = []
    for result in results:
        if isinstance(result, BaseException):
            console.print(f"  [yellow]Evaluation rep failed for {trial_dir.name}: {result}[/yellow]")
        elif isinstance(result, EvaluationResult):
            successful.append(result)
    return successful


def _warn_if_throttled(trial_dirs: list[Path], max_concurrent: int, eval_repetitions: int) -> None:
    total_evaluations = len(trial_dirs) * eval_repetitions
    if total_evaluations <= max_concurrent:
        return
    unique_tasks = {td.name.rsplit("__", 1)[0] for td in trial_dirs}
    n_tasks = len(unique_tasks)
    n_attempts = len(trial_dirs) // max(n_tasks, 1)
    attempts_part = f"{n_tasks} tasks x {n_attempts} attempts" if n_attempts > 1 else f"{n_tasks} tasks"
    breakdown = f"{attempts_part} x {eval_repetitions} repetitions" if eval_repetitions > 1 else attempts_part
    console.print(
        f"[yellow]Warning: {total_evaluations} evaluations to run ({breakdown}), "
        f"but max concurrent evals is {max_concurrent}. "
        f"Evaluations will be throttled. Use --max-concurrent-eval to adjust.[/yellow]"
    )


async def evaluate_trial(
    trial_dir: Path,
    project_root: Path,
    eval_config: EvaluationConfig | None = None,
) -> EvaluationResult | None:
    """Orchestrate assessment evaluation for a single trial."""
    eval_config = eval_config or EvaluationConfig()
    workspace_path = trial_dir / "artifacts" / "workspace"
    if not workspace_path.exists():
        console.print(f"  [dim]SKIP: No artifacts/workspace/ in {trial_dir.name}[/dim]")
        return None

    result_json = _load_json(trial_dir / "result.json")

    if result_json.get("exception_info"):
        console.print(f"  [dim]SKIP: Trial {trial_dir.name} failed with exception (agent never ran)[/dim]")
        return None

    task_name = _resolve_task_name(result_json)
    task_dir = _resolve_task_dir(result_json, project_root)
    trial_name = result_json.get("trial_name", trial_dir.name)
    agent_name = _resolve_agent_name(trial_dir)
    harbor_reward = (result_json.get("verifier_result") or {}).get("rewards", {}).get("reward", 0.0)
    duration_sec = _compute_duration_sec(result_json)

    dimensions_path = resolve_dimensions_path(task_dir)
    expected_dimensions = _load_expected_dimensions(dimensions_path)

    criteria_path = task_dir / "assessment_criteria.md"
    if not criteria_path.exists():
        console.print(f"  [dim]SKIP: No assessment_criteria.md for task '{task_name}'[/dim]")
        return None

    instruction_path = task_dir / "instruction.md"
    criteria = criteria_path.read_text()
    instruction = instruction_path.read_text() if instruction_path.exists() else ""

    ground_truth_path = task_dir / "ground_truth_decisions.json"
    ground_truth = ground_truth_path.read_text() if ground_truth_path.exists() else ""

    precheck_raw = _run_precheck(task_dir, workspace_path)
    agent_diff_path, agent_diffstat = _materialize_agent_diff(workspace_path, trial_dir)

    trajectory_path = _resolve_trajectory_path(trial_dir, eval_config)
    artifacts_dir = _resolve_artifacts_dir(workspace_path, eval_config)
    prompt = _build_evaluator_prompt(
        instruction,
        criteria,
        expected_dimensions,
        ground_truth,
        artifacts_dir,
        trajectory_path,
        precheck_raw,
        agent_diff_path,
        agent_diffstat,
    )
    console.print(f"  Task: {task_name}")
    console.print(f"  Workspace: {workspace_path}")
    console.print(f"  Running {eval_config.backend} evaluation...")

    backend = create_backend(eval_config)
    raw_response = await backend.run_evaluation(
        prompt=prompt,
        workspace_path=workspace_path,
        eval_config=eval_config,
        project_root=project_root,
        trial_dir=trial_dir,
    )
    evaluation = _parse_evaluation_response(raw_response, expected_dimensions)

    if not evaluation:
        console.print("  [red]ERROR: Failed to parse evaluation response[/red]")
        return None

    evaluation.task_name = task_name
    evaluation.trial_name = trial_name
    evaluation.agent_name = agent_name
    evaluation.harbor_reward = harbor_reward
    evaluation.duration_sec = duration_sec
    evaluation.evaluator_model = eval_config.model
    evaluation.timestamp = datetime.now(UTC).isoformat()
    evaluation.dimensions_fingerprint = _dimensions_fingerprint(dimensions_path)
    _apply_precheck(evaluation, precheck_raw)

    total_max = sum(dim.max_score for dim in evaluation.dimensions)
    console.print(f"  Score: {evaluation.total_score}/{total_max} ({evaluation.normalized_score:.2f})")
    for dim in evaluation.dimensions:
        console.print(f"    {dim.name}: {dim.score}/{dim.max_score}")

    return evaluation


# ---------------------------------------------------------------------------
# Resolution helpers
# ---------------------------------------------------------------------------


def _collect_trial_dirs(job_dir: Path) -> list[Path]:
    if not job_dir.exists():
        return []
    return sorted(
        [d for d in job_dir.iterdir() if d.is_dir() and (d / "result.json").exists()],
        key=lambda p: p.name,
    )


def _compute_duration_sec(result: dict) -> float:
    started = result.get("started_at", "")
    finished = result.get("finished_at", "")
    if not started or not finished:
        return 0.0
    start_dt = datetime.fromisoformat(started)
    end_dt = datetime.fromisoformat(finished)
    return (end_dt - start_dt).total_seconds()


def resolve_dimensions_path(task_dir: Path) -> Path:
    """Resolve the dimensions file for a task: task-level wins over challenge-level.

    A task whose rubric was calibrated to its own dimension set ships
    ``assessment_dimensions.json`` next to its ``assessment_criteria.md``; every
    other task keeps using the shared challenge-level file two levels up.
    Different dimension files yield different fingerprints, so per-task and
    challenge-level evaluations are never mixed in one summary group.
    """
    task_level = task_dir / "assessment_dimensions.json"
    if task_level.exists():
        return task_level
    return task_dir.parent.parent / "assessment_dimensions.json"


def _materialize_agent_diff(workspace_path: Path, trial_dir: Path) -> tuple[str | None, str]:
    """Write the agent's full diff next to the trial results and return (path, diffstat).

    This is the judge's universal "what did the agent actually change" input —
    the same reference point a human reviewer gets. The judge cannot run git
    (Read/Glob/Grep only) and cannot see removals or out-of-feature edits in a
    final-state snapshot, so the evaluator computes the diff on the host once
    and hands it over as a file the judge can Read (paginated) and Grep. The
    inline diffstat orients the judge; the file is the evidence source.
    Returns (None, "") when the workspace has no git repo or nothing changed.
    """
    patch = capture_patch(workspace_path)
    if not patch.strip():
        return None, ""
    diff_path = trial_dir / AGENT_DIFF_FILENAME
    diff_path.write_text(patch, encoding="utf-8")
    return str(diff_path), capture_diffstat(workspace_path)


PRECHECK_TIMEOUT_SEC = 60


def _run_precheck(task_dir: Path, workspace_path: Path) -> str:
    """Run the task's optional deterministic pre-check and return its JSON output.

    A task may ship an executable ``precheck.sh`` next to its rubric. It receives
    the trial workspace path as ``$1`` (POSIX-style, so scripts may embed it in
    JSON on any platform) and must print a single JSON object to
    stdout: signals computed mechanically (typically git-level restraint checks)
    that the LLM judge cannot compute itself, since it only has Read/Glob/Grep.
    The output is injected verbatim into the judge prompt and recorded in the
    evaluation result. Any failure degrades to "no precheck" with a warning —
    it must never sink the evaluation.
    """
    script = task_dir / "precheck.sh"
    if not script.exists():
        return ""
    try:
        proc = subprocess.run(
            [_bash_executable(), str(script), workspace_path.as_posix()],
            capture_output=True,
            text=True,
            timeout=PRECHECK_TIMEOUT_SEC,
        )
    except (OSError, subprocess.TimeoutExpired) as err:
        console.print(f"  [yellow]precheck.sh did not run: {err}[/yellow]")
        return ""
    if proc.returncode != 0:
        console.print(f"  [yellow]precheck.sh exited {proc.returncode}: {proc.stderr.strip()[:200]}[/yellow]")
        return ""
    output = proc.stdout.strip()
    try:
        json.loads(output)
    except json.JSONDecodeError as err:
        console.print(f"  [yellow]precheck.sh output is not valid JSON: {err}[/yellow]")
        return ""
    return output


def _bash_executable() -> str:
    """Locate bash, preferring Git Bash on Windows over the System32 WSL stub."""
    if sys.platform != "win32":
        return "bash"
    program_files = os.environ.get("PROGRAMFILES", r"C:\Program Files")
    git_bash = Path(program_files) / "Git" / "bin" / "bash.exe"
    if git_bash.exists():
        return str(git_bash)
    return "bash"


def _apply_precheck(evaluation: EvaluationResult, precheck_raw: str) -> None:
    """Attach precheck signals to the result and enforce its score cap, if any.

    The precheck JSON may carry ``normalized_score_cap`` (float 0..1) — a hard
    ceiling for trials that mechanically disqualify themselves (e.g. rewriting
    unrelated pre-existing code). The cap and its application are recorded in
    the result, so a capped score is always explainable.
    """
    if not precheck_raw:
        return
    precheck = json.loads(precheck_raw)
    evaluation.precheck = precheck
    cap = precheck.get("normalized_score_cap")
    if cap is None:
        return
    if not isinstance(cap, int | float) or not 0.0 <= float(cap) <= 1.0:
        console.print(f"  [yellow]precheck normalized_score_cap ignored (not a 0..1 number): {cap!r}[/yellow]")
        return
    if evaluation.normalized_score > float(cap):
        precheck["normalized_score_cap_applied"] = {
            "uncapped_normalized_score": evaluation.normalized_score,
            "capped_to": float(cap),
        }
        evaluation.normalized_score = float(cap)


def _load_expected_dimensions(dimensions_path: Path) -> list[dict] | None:
    if not dimensions_path.exists():
        return None
    data = _load_json(dimensions_path)
    dims: list[dict] | None = data.get("dimensions", [])
    _validate_expected_dimensions(dims, dimensions_path)
    return dims


def _dimensions_fingerprint(dimensions_path: Path) -> str:
    if not dimensions_path.exists():
        return ""
    normalized = json.dumps(_load_json(dimensions_path), sort_keys=True)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]


def _validate_expected_dimensions(dims: list[dict] | None, source: Path) -> None:
    if not dims:
        return
    for index, dim in enumerate(dims):
        name = dim.get("name") or f"<dimension #{index}>"
        if "max_score" not in dim:
            raise ValueError(
                f"{source}: dimension '{name}' is missing required field 'max_score'. "
                "Each dimension must declare its own scale (any positive integer)."
            )
        max_score = dim["max_score"]
        if not isinstance(max_score, int) or max_score <= 0:
            raise ValueError(
                f"{source}: dimension '{name}' has invalid max_score={max_score!r}. "
                "max_score must be a positive integer."
            )


def _resolve_agent_name(trial_dir: Path) -> str:
    config_path = trial_dir / "config.json"
    if config_path.exists():
        config = _load_json(config_path)
        name: str = config.get("agent", {}).get("name", "")
        return name
    return ""


def _resolve_task_dir(result: dict, project_root: Path) -> Path:
    task_path: str = result.get("task_id", {}).get("path", "")
    if task_path:
        return project_root / task_path
    task_name: str = result.get("task_name", "")
    source: str = result.get("source", "")
    if source and task_name:
        return project_root / "evals" / source / "tasks" / task_name
    return Path()


def _resolve_task_name(result: dict) -> str:
    name: str = result.get("task_name", "")
    return name


def _resolve_artifacts_dir(workspace_path: Path, eval_config: EvaluationConfig) -> str | None:
    if uses_context_dir(eval_config):
        return str(workspace_path.resolve())
    if eval_config.skills_dir:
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


# ---------------------------------------------------------------------------
# Prompt construction
# ---------------------------------------------------------------------------


def _build_evaluator_prompt(
    instruction: str,
    criteria: str,
    expected_dimensions: list[dict] | None,
    ground_truth: str = "",
    artifacts_dir: str | None = None,
    trajectory_path: str | None = None,
    precheck: str = "",
    agent_diff_path: str | None = None,
    agent_diffstat: str = "",
) -> str:
    """Build the evaluation prompt with optional dimension constraints and ground truth."""
    scoring_guidance = _format_scoring_guidance(expected_dimensions)
    dimension_constraint = _format_dimension_constraint(expected_dimensions)
    output_schema = _format_output_schema(expected_dimensions)
    dimension_count_rule = _format_dimension_count_rule(expected_dimensions)
    ground_truth_section = _format_ground_truth_section(ground_truth)
    agent_diff_section = _format_agent_diff_section(agent_diff_path, agent_diffstat)
    precheck_section = _format_precheck_section(precheck)
    trajectory_section = _format_trajectory_section(trajectory_path)
    how_to_evaluate = _format_how_to_evaluate(has_agent_diff=agent_diff_path is not None)

    location_hint = (
        f"Analyze the artifacts in `{artifacts_dir}`."
        if artifacts_dir
        else "Analyze the artifacts in the current working directory."
    )

    return f"""You are an expert evaluator assessing AI-generated artifacts against defined criteria.

## Your task

{location_hint} These were generated by an AI agent that was given the following task instruction:

<task_instruction>
{instruction}
</task_instruction>

## Evaluation criteria

Score the output on the dimensions defined below. Each dimension has its own
independent scale — use the exact range listed for each one, do NOT assume a
shared scale across dimensions. Follow the rubric EXACTLY — assign the score
that matches the description, not higher.

{scoring_guidance}
<criteria>
{criteria}
</criteria>
{agent_diff_section}{ground_truth_section}{precheck_section}{trajectory_section}{how_to_evaluate}
## Output format

After your analysis, output a single JSON block with your evaluation.
The JSON MUST be the last code block in your response:

```json
{output_schema}
```

IMPORTANT:
- Be precise — reference specific files and content you found.
- Do NOT inflate scores. If evidence is missing, score lower.
- Each dimension's `score` must be between 0 and that dimension's `max_score`.
{dimension_constraint}{dimension_count_rule}"""


def _format_scoring_guidance(expected_dimensions: list[dict] | None) -> str:
    if not expected_dimensions:
        return ""
    lines = [f"- `{d['name']}`: 0–{d['max_score']} points" for d in expected_dimensions]
    return "Score ranges per dimension:\n" + "\n".join(lines) + "\n"


def _format_dimension_constraint(expected_dimensions: list[dict] | None) -> str:
    if not expected_dimensions:
        return "- The dimension names must be snake_case and match the criteria headings.\n"
    names = [d["name"] for d in expected_dimensions]
    names_list = ", ".join(f"`{n}`" for n in names)
    return f"- Output EXACTLY these dimension names in this order: {names_list}.\n"


def _format_dimension_count_rule(expected_dimensions: list[dict] | None) -> str:
    if not expected_dimensions:
        return ""
    return f"- Output exactly {len(expected_dimensions)} dimensions.\n"


def _format_output_schema(expected_dimensions: list[dict] | None) -> str:
    if not expected_dimensions:
        return (
            "{\n"
            '  "dimensions": [\n'
            '    {"name": "<dimension_snake_case>", "score": <int>, "max_score": <int>,\n'
            '      "reasoning": "<1-3 sentences with specific evidence references>"}\n'
            "  ],\n"
            '  "total_score": <sum of all dimension scores>,\n'
            '  "normalized_score": <total_score / sum of all max_score values>,\n'
            '  "summary": "<2-3 sentence overall assessment>"\n'
            "}"
        )
    dim_lines = ",\n".join(
        f'    {{"name": "{d["name"]}", "score": <0-{d["max_score"]}>, "max_score": {d["max_score"]},\n'
        f'      "reasoning": "<1-3 sentences with specific evidence references>"}}'
        for d in expected_dimensions
    )
    total_max = sum(d["max_score"] for d in expected_dimensions)
    return (
        "{\n"
        '  "dimensions": [\n'
        f"{dim_lines}\n"
        "  ],\n"
        f'  "total_score": <sum of all dimension scores, max {total_max}>,\n'
        f'  "normalized_score": <total_score / {total_max}>,\n'
        '  "summary": "<2-3 sentence overall assessment>"\n'
        "}"
    )


def _format_ground_truth_section(ground_truth: str) -> str:
    if not ground_truth:
        return ""
    return f"""
## Ground truth reference

Use the following ground truth to evaluate completeness and accuracy.
The agent's output should capture these decisions — missing or incorrect
decisions should lower the score.

<ground_truth>
{ground_truth}
</ground_truth>
"""


def _format_how_to_evaluate(has_agent_diff: bool) -> str:
    """Evaluation procedure; diff-first whenever the agent diff is available.

    The diff step is part of the base procedure — independent of whatever the
    task's assessment criteria say — so every rubric benefits from the
    what-actually-changed reference point, not only rubrics that mention it.
    """
    if has_agent_diff:
        return """## How to evaluate

1. Start from the agent diff (see "Agent diff" above): review the change summary,
   then Read/Grep the diff file — establish WHAT the agent changed, removed and
   added before judging how well it did so.
2. Use `Glob` to discover all output files in the workspace.
3. Use `Read` to examine the changed files in their full workspace context — the
   diff shows the change, the file shows how it fits its surroundings.
4. Use `Grep` to search for specific patterns or keywords.
5. For each dimension, find concrete evidence before assigning a score. Evidence
   about what the agent changed comes from the diff; evidence about how it fits
   comes from the workspace.
"""
    return """## How to evaluate

1. Use `Glob` to discover all output files in the workspace.
2. Use `Read` to examine the content of each output file.
3. Use `Grep` to search for specific patterns or keywords.
4. For each dimension, find concrete evidence before assigning a score.
"""


def _format_agent_diff_section(agent_diff_path: str | None, agent_diffstat: str) -> str:
    if not agent_diff_path:
        return ""
    return f"""
## Agent diff — the authoritative record of what changed

The workspace shows only the FINAL state; you cannot see what the agent
modified, removed or added by reading files alone. The complete unified diff of
the agent's work (start state → final workspace, including new files) is at:

`{agent_diff_path}`

Read it (use offset/limit pagination if large) and Grep it — e.g. lines
starting with `-` show removed code, diff headers show every touched file.
Any check about the agent's changes (modified pre-existing files, removed
annotations, changed signatures, added artifacts) MUST be answered from this
diff, not from impressions of the final state.

Change summary (diffstat):

```
{agent_diffstat}
```
"""


def _format_precheck_section(precheck: str) -> str:
    if not precheck:
        return ""
    return f"""
## Deterministic pre-check signals

The following signals were computed mechanically by tooling (git-level analysis
you cannot perform yourself). Treat them as established facts. Where a rubric
check overlaps with a signal below, your verdict MUST be consistent with the
signal — use Read on the flagged files to write the evidence for your reasoning,
not to re-litigate the fact.

<precheck>
{precheck}
</precheck>
"""


def _format_trajectory_section(trajectory_path: str | None) -> str:
    if not trajectory_path:
        return ""
    return f"""
## Agent trajectory

The agent's full ATIF execution trajectory is available at `{trajectory_path}`.
It contains the complete step-by-step record of the agent's work: messages, tool calls
with arguments and results, token usage per step, timestamps, and errors.

Use the Read tool to examine it when your assessment criteria require evaluating
the agent's process, efficiency, or decision-making — not just the final output.

"""


# ---------------------------------------------------------------------------
# Response parsing
# ---------------------------------------------------------------------------


def _parse_evaluation_response(
    raw: str,
    expected_dimensions: list[dict] | None,
) -> EvaluationResult | None:
    """Parse Claude's JSON response and validate dimension names."""
    json_blocks = re.findall(r"```json\s*\n(.*?)\n```", raw, re.DOTALL)
    if not json_blocks:
        return None

    try:
        data = json.loads(json_blocks[-1])
    except json.JSONDecodeError:
        return None

    expected_by_name = {d["name"]: d for d in (expected_dimensions or [])}
    dimensions = [_build_dimension_score(d, expected_by_name) for d in data.get("dimensions", [])]

    _validate_dimensions(dimensions, expected_dimensions)

    total = sum(d.score for d in dimensions)
    total_max = sum(d.max_score for d in dimensions)
    normalized = round(total / total_max, 4) if total_max > 0 else 0.0

    return EvaluationResult(
        task_name="",
        trial_name="",
        agent_name="",
        evaluator_model="",
        timestamp="",
        dimensions=dimensions,
        total_score=total,
        normalized_score=normalized,
        summary=data.get("summary", ""),
    )


def _build_dimension_score(raw: dict, expected_by_name: dict[str, dict]) -> DimensionScore:
    name = raw["name"]
    expected = expected_by_name.get(name, {})
    max_score = int(raw.get("max_score") or expected.get("max_score") or 0)
    if max_score <= 0:
        raise ValueError(
            f"Dimension '{name}' has no usable max_score (evaluator response did not include one "
            "and assessment_dimensions.json did not provide it either)."
        )
    score = max(0, min(max_score, int(raw["score"])))
    return DimensionScore(
        name=name,
        score=score,
        max_score=max_score,
        reasoning=raw.get("reasoning", ""),
    )


def _validate_dimensions(
    actual: list[DimensionScore],
    expected: list[dict] | None,
) -> None:
    if not expected:
        return
    expected_names = [d["name"] for d in expected]
    actual_names = [d.name for d in actual]
    if actual_names != expected_names:
        console.print(f"  [yellow]WARN: Dimension mismatch — expected {expected_names}, got {actual_names}[/yellow]")


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


def _write_evaluation_result(trial_dir: Path, evaluation: EvaluationResult) -> Path:
    output_path = trial_dir / f"assessment_eval_{_next_eval_index(trial_dir)}.json"
    with open(output_path, "w") as f:
        json.dump(asdict(evaluation), f, indent=2)
    console.print(f"  Written: {output_path}")
    return output_path


def _next_eval_index(trial_dir: Path) -> int:
    pattern = re.compile(r"assessment_eval_(\d+)\.json$")
    indices = [
        int(match.group(1)) for path in trial_dir.glob("assessment_eval_*.json") if (match := pattern.search(path.name))
    ]
    return max(indices, default=0) + 1


def _write_assessment_summary(trial_dir: Path, pricing: dict[str, ModelPrice]) -> AssessmentSummary | None:
    evaluations = _load_raw_evaluations(trial_dir)
    if not evaluations:
        return None
    summary = _aggregate_evaluations(evaluations)
    _enrich_with_economics(summary, trial_dir, pricing)
    output_path = trial_dir / "assessment_summary.json"
    with open(output_path, "w") as f:
        json.dump(asdict(summary), f, indent=2)
    console.print(f"  Written: {output_path}")
    return summary


def _enrich_with_economics(summary: AssessmentSummary, trial_dir: Path, pricing: dict[str, ModelPrice]) -> None:
    model = _resolve_model_name(trial_dir)
    economics = build_trial_economics(trial_dir, model, pricing)
    summary.model_name = economics["model_name"]
    summary.reasoning_effort = resolve_reasoning_effort(trial_dir)
    summary.token_usage = economics["token_usage"]
    summary.cost_usd = economics["cost_usd"]
    summary.pricing_as_of = economics["pricing_as_of"]
    summary.cost_source = economics["cost_source"]


def _resolve_model_name(trial_dir: Path) -> str:
    config_path = trial_dir / "config.json"
    if config_path.exists():
        config = _load_json(config_path)
        model: str = config.get("agent", {}).get("model_name") or ""
        return model
    return ""


def resolve_reasoning_effort(trial_dir: Path) -> str:
    """Read the agent's reasoning-effort override from the trial's Harbor config.

    Harbor serializes the resolved agent config — including ``kwargs`` — into
    each trial's ``config.json``; nasde writes the effort override into
    ``agent.kwargs.reasoning_effort`` at run time. The empty string means the
    run set no explicit override (Harbor's family default applied); we never
    synthesize a default the run did not request. Shared with the export path
    (results_exporter) so the run and export stamps agree.
    """
    config_path = trial_dir / "config.json"
    if config_path.exists():
        config = _load_json(config_path)
        effort: str = config.get("agent", {}).get("kwargs", {}).get("reasoning_effort", "")
        return effort
    return ""


def _load_raw_evaluations(trial_dir: Path) -> list[EvaluationResult]:
    pattern = re.compile(r"assessment_eval_(\d+)\.json$")
    numbered = sorted(
        (
            (int(match.group(1)), path)
            for path in trial_dir.glob("assessment_eval_*.json")
            if (match := pattern.search(path.name))
        ),
        key=lambda pair: pair[0],
    )
    return [_evaluation_from_dict(_load_json(path)) for _, path in numbered]


def _evaluation_from_dict(data: dict) -> EvaluationResult:
    dimensions = [DimensionScore(**dim) for dim in data.get("dimensions", [])]
    return EvaluationResult(
        task_name=data.get("task_name", ""),
        trial_name=data.get("trial_name", ""),
        agent_name=data.get("agent_name", ""),
        evaluator_model=data.get("evaluator_model", ""),
        timestamp=data.get("timestamp", ""),
        dimensions=dimensions,
        total_score=data.get("total_score", 0),
        normalized_score=data.get("normalized_score", 0.0),
        summary=data.get("summary", ""),
        harbor_reward=data.get("harbor_reward", 0.0),
        duration_sec=data.get("duration_sec", 0.0),
        dimensions_fingerprint=data.get("dimensions_fingerprint", ""),
    )


def _aggregate_evaluations(evaluations: list[EvaluationResult]) -> AssessmentSummary:
    clusters: dict[tuple[str, str], list[EvaluationResult]] = {}
    for evaluation in evaluations:
        key = (evaluation.evaluator_model, evaluation.dimensions_fingerprint)
        clusters.setdefault(key, []).append(evaluation)
    dominant_key = _dominant_cluster_key(clusters)
    groups = [
        _aggregate_one_group(key[0], key[1], members, dominant=key == dominant_key) for key, members in clusters.items()
    ]
    return AssessmentSummary(
        task_name=_first_stable([e.task_name for e in evaluations], "task_name"),
        trial_name=_first_stable([e.trial_name for e in evaluations], "trial_name"),
        agent_name=_first_stable([e.agent_name for e in evaluations], "agent_name"),
        groups=groups,
    )


def _dominant_cluster_key(clusters: dict[tuple[str, str], list[EvaluationResult]]) -> tuple[str, str]:
    def cluster_key(item: tuple[tuple[str, str], list[EvaluationResult]]) -> tuple[int, str]:
        _, members = item
        latest_timestamp = max(e.timestamp for e in members)
        return len(members), latest_timestamp

    return max(clusters.items(), key=cluster_key)[0]


def _aggregate_one_group(
    evaluator_model: str, dimensions_fingerprint: str, members: list[EvaluationResult], dominant: bool
) -> EvaluatorGroupSummary:
    normalized = [e.normalized_score for e in members]
    return EvaluatorGroupSummary(
        evaluator_model=evaluator_model,
        dimensions_fingerprint=dimensions_fingerprint,
        n=len(members),
        dominant=dominant,
        dimensions=_aggregate_dimensions(members),
        normalized_score_mean=round(statistics.mean(normalized), 4),
        normalized_score_std=_sample_std(normalized),
        normalized_score_min=round(min(normalized), 4),
        normalized_score_max=round(max(normalized), 4),
        total_score_mean=round(statistics.mean([e.total_score for e in members]), 4),
        harbor_reward=_first_stable([e.harbor_reward for e in members], "harbor_reward"),
        duration_sec_mean=round(statistics.mean([e.duration_sec for e in members]), 4),
    )


def _aggregate_dimensions(members: list[EvaluationResult]) -> list[DimensionStats]:
    ordered_names = [dim.name for dim in members[0].dimensions]
    stats: list[DimensionStats] = []
    for name in ordered_names:
        scores = [float(dim.score) for e in members for dim in e.dimensions if dim.name == name]
        max_score = next(dim.max_score for dim in members[0].dimensions if dim.name == name)
        stats.append(
            DimensionStats(
                name=name,
                max_score=max_score,
                mean=round(statistics.mean(scores), 4),
                std=_sample_std(scores),
                min=round(min(scores), 4),
                max=round(max(scores), 4),
            )
        )
    return stats


def _sample_std(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    return round(statistics.stdev(values), 4)


def _first_stable[T](values: list[T], field_name: str) -> T:
    distinct = {repr(v) for v in values}
    if len(distinct) > 1:
        console.print(
            f"  [yellow]Warning: divergent '{field_name}' across evaluations "
            f"({sorted(distinct)}); keeping the first.[/yellow]"
        )
    return values[0]


# ---------------------------------------------------------------------------
# Opik integration
# ---------------------------------------------------------------------------


def _upload_to_opik(summary: AssessmentSummary, project_name: str) -> None:
    try:
        import opik
    except ImportError:
        console.print("  [yellow]WARN: opik not installed, skipping upload[/yellow]")
        return

    group = _dominant_group(summary)
    client = opik.Opik()
    trace_id = _find_opik_trace(client, summary.trial_name, summary.agent_name, project_name)

    if not trace_id:
        console.print(f"  Creating new trace for {summary.trial_name}")
        new_trace = client.trace(
            name=f"{summary.trial_name}__assessment-eval",
            project_name=project_name,
            input={"task_name": summary.task_name},
            output={"summary": f"mean over n={group.n} ({group.evaluator_model})"},
        )
        trace_id = new_trace.id

    scores = _build_opik_scores(trace_id, group)
    client.log_traces_feedback_scores(scores, project_name=project_name)  # type: ignore[arg-type]
    client.flush()
    console.print(f"  Uploaded {len(scores)} feedback scores to Opik (trace {trace_id})")


def _dominant_group(summary: AssessmentSummary) -> EvaluatorGroupSummary:
    return next((g for g in summary.groups if g.dominant), summary.groups[0])


def _build_opik_scores(trace_id: str, group: EvaluatorGroupSummary) -> list[dict[str, object]]:
    scores: list[dict[str, object]] = []
    for dim in group.dimensions:
        scores.append(
            {
                "id": trace_id,
                "name": f"arch_{dim.name}",
                "value": round(dim.mean / dim.max_score, 4),
                "reason": f"mean {dim.mean} ± {dim.std} over n={group.n} ({group.evaluator_model})",
            }
        )
        scores.append(
            {
                "id": trace_id,
                "name": f"arch_{dim.name}_std",
                "value": round(dim.std / dim.max_score, 4),
                "reason": f"normalized std over n={group.n} ({group.evaluator_model})",
            }
        )
    scores.append(
        {
            "id": trace_id,
            "name": "arch_total",
            "value": group.normalized_score_mean,
            "reason": f"mean normalized over n={group.n} ({group.evaluator_model})",
        }
    )
    scores.append(
        {
            "id": trace_id,
            "name": "arch_total_std",
            "value": group.normalized_score_std,
            "reason": f"normalized-score std over n={group.n} ({group.evaluator_model})",
        }
    )
    scores.append(
        {
            "id": trace_id,
            "name": "eval_n",
            "value": float(group.n),
            "reason": f"number of {group.evaluator_model} evaluations aggregated",
        }
    )
    scores.append(
        {
            "id": trace_id,
            "name": "reward",
            "value": group.harbor_reward,
        }
    )
    scores.append(
        {
            "id": trace_id,
            "name": "duration_sec",
            "value": group.duration_sec_mean,
        }
    )
    return scores


def _find_opik_trace(
    client: object,
    trial_name: str,
    agent_name: str,
    project_name: str,
) -> str | None:
    search_name = f"{agent_name}/{trial_name}" if agent_name else trial_name

    try:
        traces = client.search_traces(  # type: ignore[attr-defined]
            project_name=project_name,
            filter_string=f'name = "{search_name}"',
            max_results=1,
            wait_for_at_least=1,
            wait_for_timeout=30,
        )
        if traces:
            trace_id: str = traces[0].id
            console.print(f"  Found Opik trace: {search_name} ({trace_id})")
            return trace_id
    except Exception as exc:
        console.print(f"  [yellow]WARN: Opik search timed out for '{search_name}': {exc}[/yellow]")

    return None


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------


def _load_json(path: Path) -> dict:
    with open(path) as f:
        data: dict = json.load(f)
    return data
