"""Main orchestration flow for the Claude Code agent loop.

Runs a bounded retry loop where:
  1. A Claude Code session executes the task.
  2. A CrewAI evaluation_agent scores the output.
  3. If insufficient, a factory_agent may create helper agents for the next attempt.
  4. The loop terminates on success, exhausted attempts, or a hard SDK error.

Design choice: plain bounded ``async for`` loop rather than crewai.flow.Flow.
The Flow DSL targets declarative YAML-driven pipelines; our loop is deeply
stateful (accumulating cost, helpers, evaluation history) and must call the
``query`` async generator on every attempt. A plain async loop is simpler,
more testable, and avoids crewai's async kickoff ceremony.
"""

from __future__ import annotations

import argparse
import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    AgentDefinition,
    AssistantMessage,
    CLIJSONDecodeError,
    CLINotFoundError,
    ClaudeAgentOptions,
    ProcessError,
    ResultMessage,
    TextBlock,
    query,
)

from ai.agents.evaluation_agent.agent import evaluation_agent
from ai.agents.factory_agent.agent import factory_agent
from ai.agents.factory_agent.schemas import AgentSpecSchema
from settings import Config

# Regex for valid skill names: lowercase letters, digits, hyphens, no leading hyphen
_SKILL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")

# Maximum helper agents per flow run
_MAX_HELPERS = 2


# ---------------------------------------------------------------------------
# Public data structures
# ---------------------------------------------------------------------------


@dataclass
class FlowResult:
    """Result of a completed orchestration flow run."""

    status: str  # "success" | "failed"
    summary: str
    attempts: int
    total_cost_usd: float
    evaluations: list[dict[str, Any]]
    helpers_created: list[str]


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _get_api_key() -> str:
    """Return the Anthropic API key using the same priority as desktop/crew_agent.py."""
    key = Config.CLAUDE_API_KEY
    if key not in ("", "."):
        return key
    return Config.ANTHROPIC_API_KEY


def _noop_log(level: str, text: str) -> None:  # noqa: ARG001
    """Default no-op log callback."""


def _extract_text(msg: AssistantMessage) -> str:
    """Return concatenated text blocks from an AssistantMessage (max 200 chars)."""
    parts = [
        block.text
        for block in msg.content
        if isinstance(block, TextBlock) and block.text
    ]
    snippet = " ".join(parts)[:200]
    return snippet


def _write_skill_file(working_dir: Path, skill_name: str, content: str) -> bool:
    """Write a skill file under {working_dir}/.claude/skills/{skill_name}/SKILL.md.

    Returns True on success, False on rejected/failed (path traversal, bad name).
    Refuses path traversal: skill_name must match ^[a-z0-9][a-z0-9-]*$.
    """
    if not _SKILL_NAME_RE.match(skill_name):
        return False
    skill_dir = working_dir / ".claude" / "skills" / skill_name
    skill_file = skill_dir / "SKILL.md"
    try:
        skill_dir.mkdir(parents=True, exist_ok=True)
        skill_file.write_text(content, encoding="utf-8")
    except OSError:
        return False
    return True


def _build_session_prompt(
    task: str,
    improvements: str | None,
    helper_agents: dict[str, AgentDefinition],
) -> str:
    """Build the prompt for a Claude Code session."""
    parts: list[str] = [task]
    if improvements:
        parts.append(
            f"\n\nFeedback from previous attempt — please address these improvements:\n{improvements}"
        )
    if helper_agents:
        names = ", ".join(helper_agents.keys())
        parts.append(
            f"\n\nAvailable helper agents for this session: {names}. "
            "Use the Agent tool to delegate sub-tasks to them when appropriate."
        )
    return "".join(parts)


def _build_evaluation_prompt(
    task: str,
    result_text: str | None,
    is_error: bool,
    subtype: str,
    num_turns: int,
) -> str:
    """Build the prompt for the evaluation agent."""
    status_note = (
        f"Session ended with error (subtype={subtype!r}, turns={num_turns})."
        if is_error
        else f"Session completed successfully (subtype={subtype!r}, turns={num_turns})."
    )
    output_section = result_text or "(no output)"
    return (
        f"Task description:\n{task}\n\n"
        f"Session status: {status_note}\n\n"
        f"Agent output:\n{output_section}\n\n"
        "Evaluate whether the output satisfactorily completes the task. "
        "Provide confidence_score (0-100), notes, improvements, and should_rerun."
    )


def _build_factory_prompt(
    task: str,
    failure_signals: str,
    evaluation_notes: str,
) -> str:
    """Build the prompt for the factory agent."""
    return (
        f"Task that the current agent lineup failed to complete:\n{task}\n\n"
        f"Failure signals: {failure_signals}\n\n"
        f"Evaluation notes: {evaluation_notes}\n\n"
        "Design a specialist helper agent that would address the identified gaps. "
        "Return a machine-readable agent specification."
    )


# ---------------------------------------------------------------------------
# Main orchestration entry point
# ---------------------------------------------------------------------------


async def run_flow(
    task: str,
    working_dir: Path | None = None,
    log: Callable[[str, str], None] | None = None,
    max_attempts: int = 3,
    confidence_threshold: float = 70.0,
    max_turns: int = 30,
    max_budget_usd: float = 5.0,
) -> FlowResult:
    """Run the orchestration loop for a task.

    Args:
        task: The task description to pass to Claude Code.
        working_dir: Working directory for Claude Code sessions.
            Defaults to ``Path(Config.WORKING_DIR).resolve()``.
        log: Callback for progress messages; receives ``(level, text)`` where
            level is ``"info"``, ``"error"``, or ``"response"``.
        max_attempts: Hard upper bound on session attempts.
        confidence_threshold: Minimum confidence_score to accept as success.
        max_turns: Maximum turns per Claude Code session.
        max_budget_usd: Total budget across all attempts.

    Returns:
        A :class:`FlowResult` describing the outcome.
    """
    _log = log or _noop_log
    wd = (working_dir or Path(Config.WORKING_DIR)).resolve()

    # Pre-flight checks — return failed FlowResult, never raise
    api_key = _get_api_key()
    if not api_key:
        return FlowResult(
            status="failed",
            summary="No Anthropic API key configured (CLAUDE_API_KEY / ANTHROPIC_API_KEY).",
            attempts=0,
            total_cost_usd=0.0,
            evaluations=[],
            helpers_created=[],
        )
    if not wd.exists():
        return FlowResult(
            status="failed",
            summary=f"Working directory does not exist: {wd}",
            attempts=0,
            total_cost_usd=0.0,
            evaluations=[],
            helpers_created=[],
        )

    total_cost_usd: float = 0.0
    evaluations: list[dict[str, Any]] = []
    helpers_created: list[str] = []
    helper_agents: dict[str, AgentDefinition] = {}

    last_improvements: str | None = None
    last_result_text: str | None = None
    last_eval_notes: str = ""

    # Track consecutive below-threshold evaluations (not counting {} failures)
    consecutive_below: int = 0

    for attempt in range(1, max_attempts + 1):
        _log("info", f"Attempt {attempt}/{max_attempts} — launching Claude Code session.")

        # ── Step 1: Claude Code session ────────────────────────────────────────
        remaining_budget = max(0.0, max_budget_usd - total_cost_usd)
        prompt = _build_session_prompt(task, last_improvements, helper_agents)
        options = ClaudeAgentOptions(
            cwd=str(wd),
            permission_mode="bypassPermissions",
            max_turns=max_turns,
            max_budget_usd=remaining_budget,
            env={"ANTHROPIC_API_KEY": api_key},
            agents=helper_agents if helper_agents else None,
        )

        result_msg: ResultMessage | None = None
        try:
            async for msg in query(prompt=prompt, options=options):
                if isinstance(msg, AssistantMessage):
                    snippet = _extract_text(msg)
                    if snippet:
                        _log("response", snippet)
                elif isinstance(msg, ResultMessage):
                    result_msg = msg
        except CLINotFoundError:
            return FlowResult(
                status="failed",
                summary=(
                    "Claude Code CLI not found. "
                    "Install it with: npm install -g @anthropic-ai/claude-code"
                ),
                attempts=attempt,
                total_cost_usd=total_cost_usd,
                evaluations=evaluations,
                helpers_created=helpers_created,
            )
        except (ProcessError, CLIJSONDecodeError) as exc:
            return FlowResult(
                status="failed",
                summary=f"Claude Code session error: {exc}",
                attempts=attempt,
                total_cost_usd=total_cost_usd,
                evaluations=evaluations,
                helpers_created=helpers_created,
            )

        if result_msg is None:
            # Should not happen; treat as a failed session
            _log("error", "No ResultMessage received from Claude Code session.")
            result_msg = ResultMessage(
                subtype="no_result",
                duration_ms=0,
                duration_api_ms=0,
                is_error=True,
                num_turns=0,
                session_id="",
            )

        session_cost = result_msg.total_cost_usd or 0.0
        total_cost_usd += session_cost
        last_result_text = result_msg.result or ""

        _log(
            "info",
            f"Session done: is_error={result_msg.is_error}, "
            f"turns={result_msg.num_turns}, cost=${session_cost:.4f}",
        )

        # ── Step 2: Evaluate with CrewAI evaluation_agent ─────────────────────
        eval_prompt = _build_evaluation_prompt(
            task=task,
            result_text=last_result_text,
            is_error=result_msg.is_error,
            subtype=result_msg.subtype,
            num_turns=result_msg.num_turns,
        )
        raw_eval: dict[str, Any] | str = evaluation_agent.run("agent", eval_prompt)

        if not isinstance(raw_eval, dict) or not raw_eval:
            # Parse failure — treat as should_rerun with confidence 0
            _log("error", "Evaluation agent returned empty/invalid output; treating as failure.")
            eval_data: dict[str, Any] = {
                "confidence_score": 0.0,
                "notes": "Evaluation parse failure.",
                "improvements": "",
                "should_rerun": True,
                "_parse_failure": True,
            }
            # Do NOT increment consecutive_below for parse failures; plain rerun
        else:
            eval_data = raw_eval
            eval_data.setdefault("_parse_failure", False)

        evaluations.append(eval_data)
        confidence_score: float = float(eval_data.get("confidence_score", 0.0))
        should_rerun: bool = bool(eval_data.get("should_rerun", True))
        last_improvements = eval_data.get("improvements") or None
        last_eval_notes = eval_data.get("notes", "")

        _log(
            "info",
            f"Evaluation: confidence={confidence_score:.1f}, should_rerun={should_rerun}",
        )

        # ── Step 3: Decide ─────────────────────────────────────────────────────
        is_sufficient = (
            not result_msg.is_error
            and not should_rerun
            and confidence_score >= confidence_threshold
        )

        if is_sufficient:
            _log("info", "Task is sufficient — returning success.")
            return FlowResult(
                status="success",
                summary=last_eval_notes or last_result_text or "Task completed.",
                attempts=attempt,
                total_cost_usd=total_cost_usd,
                evaluations=evaluations,
                helpers_created=helpers_created,
            )

        # Determine if we should escalate to factory agent
        is_last_attempt = attempt == max_attempts
        if is_last_attempt:
            # No point creating helpers if there are no more attempts
            break

        should_escalate = (
            result_msg.is_error
            or result_msg.num_turns >= max_turns
            or (not eval_data.get("_parse_failure") and consecutive_below >= 1)
        )

        if not eval_data.get("_parse_failure"):
            # Only increment for real low-confidence evaluations, not parse failures
            if should_rerun or confidence_score < confidence_threshold:
                consecutive_below += 1

        if should_escalate and len(helpers_created) < _MAX_HELPERS:
            _log("info", "Escalating to factory agent to create a helper.")
            failure_signals = (
                f"is_error={result_msg.is_error}, "
                f"turns={result_msg.num_turns}/{max_turns}, "
                f"confidence={confidence_score:.1f}"
            )
            factory_prompt = _build_factory_prompt(
                task=task,
                failure_signals=failure_signals,
                evaluation_notes=last_eval_notes,
            )
            raw_spec: dict[str, Any] | str = factory_agent.run("agent", factory_prompt)

            if not isinstance(raw_spec, dict) or not raw_spec:
                _log("error", "Factory agent returned empty/invalid output; plain rerun.")
            else:
                try:
                    spec = AgentSpecSchema(**raw_spec)
                except Exception as exc:  # noqa: BLE001
                    _log("error", f"Factory spec validation failed: {exc}; plain rerun.")
                else:
                    agent_def = AgentDefinition(
                        description=spec.description,
                        prompt=spec.prompt,
                        tools=spec.tools if spec.tools else None,
                        skills=spec.skills if spec.skills else None,
                    )
                    helper_agents[spec.name] = agent_def
                    helpers_created.append(spec.name)
                    _log("info", f"Helper agent '{spec.name}' added for next session.")

                    # Optionally write a new skill file
                    if spec.skill_name and spec.skill_content:
                        if _write_skill_file(wd, spec.skill_name, spec.skill_content):
                            _log("info", f"Skill file written: .claude/skills/{spec.skill_name}/SKILL.md")
                        else:
                            _log(
                                "error",
                                f"Skill name '{spec.skill_name}' rejected (invalid or path traversal).",
                            )
        else:
            _log("info", "Plain rerun with evaluation feedback.")

    # Attempts exhausted
    result_snippet = (last_result_text or "")[:300]
    summary = last_eval_notes or result_snippet or "All attempts exhausted without success."
    _log("error", f"Flow failed after {max_attempts} attempt(s).")
    return FlowResult(
        status="failed",
        summary=summary,
        attempts=max_attempts,
        total_cost_usd=total_cost_usd,
        evaluations=evaluations,
        helpers_created=helpers_created,
    )


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Run the CrewAI orchestration flow for a task.",
        prog="python -m ai.flows.main",
    )
    parser.add_argument("task", help="Task description to pass to Claude Code.")
    parser.add_argument(
        "--dir",
        metavar="WORKING_DIR",
        default=None,
        help="Working directory for Claude Code sessions.",
    )
    parser.add_argument(
        "--max-attempts",
        type=int,
        default=3,
        metavar="N",
        help="Maximum number of session attempts (default: 3).",
    )
    args = parser.parse_args()

    wd = Path(args.dir).resolve() if args.dir else None

    result = asyncio.run(run_flow(task=args.task, working_dir=wd, max_attempts=args.max_attempts))
    print(f"Status:   {result.status}")
    print(f"Attempts: {result.attempts}")
    print(f"Cost:     ${result.total_cost_usd:.4f}")
    print(f"Helpers:  {result.helpers_created or 'none'}")
    print(f"Summary:  {result.summary}")
