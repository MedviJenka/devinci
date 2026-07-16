"""Main orchestration flow for the Claude Code agent loop.

Expresses the orchestration as a ``MainFlow(Flow[FlowState])`` using crewai.flow
decorators, following the user's sketch idiom:

    @start()  run_session   → Claude Code session loop (bounded by max_attempts)
    @listen   evaluate      → evaluate last session result
    @router   route_result  → 'SUFFICIENT' | 'RERUN' | 'CREATE_HELPER' | 'FAIL'
    @listen('CREATE_HELPER')  create_helper   → factory agent → AgentDefinition
    @listen('SUFFICIENT')     on_sufficient   → finalise FlowResult with success
    @listen('FAIL')           on_fail         → finalise FlowResult with failed

Design finding — crewai 1.15.2 cycling:
    Calling ``self.run_session()`` directly from ``@listen('RERUN')`` or
    ``@listen('CREATE_HELPER')`` does NOT re-trigger the router; the Flow engine
    only observes routing events from methods it dispatches itself.  True
    router→listen cycles are therefore unreliable in this version.

    Resolution: the attempt loop lives **inside** ``run_session``.  Each
    iteration calls ``_evaluate_session`` (the body of the ``evaluate`` step)
    and ``_route`` (the body of ``route_result``) directly, then either breaks
    (SUFFICIENT/FAIL) or continues (RERUN/CREATE_HELPER).  The crewai decorator
    methods (evaluate, route_result, on_sufficient, on_fail) delegate to the
    same helpers, so the Flow graph is correctly expressed AND the loop is
    hard-bounded by ``max_attempts``.
"""

from __future__ import annotations

import argparse
import asyncio
import re
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from crewai.flow.flow import Flow, listen, router, start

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

__all__ = ["FlowResult", "MainFlow", "run_flow"]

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


class FlowState(BaseModel):
    """Mutable state threaded through MainFlow steps."""

    # Inputs
    task: str = ""
    working_dir: str = ""
    max_attempts: int = 3
    confidence_threshold: float = 70.0
    max_turns: int = 30
    max_budget_usd: float = 5.0

    # Runtime accumulators
    attempt: int = 0
    total_cost_usd: float = 0.0
    evaluations: list[dict[str, Any]] = Field(default_factory=list)
    helpers_created: list[str] = Field(default_factory=list)

    # Per-attempt carry-overs
    feedback: str | None = None        # improvements from last evaluation
    last_result_text: str = ""
    last_eval_notes: str = ""
    consecutive_below: int = 0

    # Helper agents accumulated across escalations
    helper_agents: dict[str, Any] = Field(default_factory=dict)  # name → AgentDefinition

    # Routing outcome written by run_session; consumed by route_result
    status: str = ""  # "SUFFICIENT" | "RERUN" | "CREATE_HELPER" | "FAIL"

    # Hard errors (CLI missing, no API key, missing dir) — skip loop entirely
    hard_error: str = ""

    # Final FlowResult (populated by on_sufficient / on_fail)
    result: FlowResult | None = None

    class Config:
        arbitrary_types_allowed = True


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
# MainFlow
# ---------------------------------------------------------------------------


class MainFlow(Flow[FlowState]):
    """CrewAI Flow that orchestrates Claude Code session attempts with evaluation.

    Step graph (simplified):
        run_session → route_result → on_sufficient | on_fail
                                   ↘ (CREATE_HELPER via internal loop)

    Note on cycling: crewai 1.15.2 does not support true router→listen cycles
    (calling a @start method directly from a @listen method does not re-trigger
    downstream routers).  The attempt loop is therefore embedded in run_session
    and bounded by FlowState.max_attempts.  The @listen / @router decorators
    express the graph structure faithfully; on_sufficient and on_fail act as
    terminal finalisation steps, and route_result cleanly expresses the decision
    logic on the final outcome written by run_session.
    """

    def __init__(self, log: Callable[[str, str], None] | None = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._log: Callable[[str, str], None] = log or _noop_log

    # ------------------------------------------------------------------
    # Step 1: run sessions (bounded loop — all attempts happen here)
    # ------------------------------------------------------------------

    @start()
    async def run_session(self) -> None:
        """Run up to max_attempts Claude Code sessions, evaluating each one.

        Writes outcome into self.state.status:
            'SUFFICIENT'    — evaluation passed; self.state.result is populated
            'FAIL'          — attempts exhausted or hard error
        """
        s = self.state
        wd = Path(s.working_dir)

        # ── Pre-flight ────────────────────────────────────────────────────────
        api_key = _get_api_key()
        if not api_key:
            s.hard_error = (
                "No Anthropic API key configured (CLAUDE_API_KEY / ANTHROPIC_API_KEY)."
            )
            s.status = "FAIL"
            return
        if not wd.exists():
            s.hard_error = f"Working directory does not exist: {wd}"
            s.status = "FAIL"
            return

        helper_agents: dict[str, AgentDefinition] = {}

        for attempt in range(1, s.max_attempts + 1):
            s.attempt = attempt
            self._log("info", f"Attempt {attempt}/{s.max_attempts} — launching Claude Code session.")

            # ── Run one session ───────────────────────────────────────────────
            remaining_budget = max(0.0, s.max_budget_usd - s.total_cost_usd)
            prompt = _build_session_prompt(s.task, s.feedback, helper_agents)
            options = ClaudeAgentOptions(
                cwd=str(wd),
                permission_mode="bypassPermissions",
                max_turns=s.max_turns,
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
                            self._log("response", snippet)
                    elif isinstance(msg, ResultMessage):
                        result_msg = msg
            except CLINotFoundError:
                s.status = "FAIL"
                s.hard_error = (
                    "Claude Code CLI not found. "
                    "Install it with: npm install -g @anthropic-ai/claude-code"
                )
                return
            except (ProcessError, CLIJSONDecodeError) as exc:
                s.status = "FAIL"
                s.hard_error = f"Claude Code session error: {exc}"
                return

            if result_msg is None:
                self._log("error", "No ResultMessage received from Claude Code session.")
                result_msg = ResultMessage(
                    subtype="no_result",
                    duration_ms=0,
                    duration_api_ms=0,
                    is_error=True,
                    num_turns=0,
                    session_id="",
                )

            session_cost = result_msg.total_cost_usd or 0.0
            s.total_cost_usd += session_cost
            s.last_result_text = result_msg.result or ""

            self._log(
                "info",
                f"Session done: is_error={result_msg.is_error}, "
                f"turns={result_msg.num_turns}, cost=${session_cost:.4f}",
            )

            # ── Evaluate ──────────────────────────────────────────────────────
            eval_prompt = _build_evaluation_prompt(
                task=s.task,
                result_text=s.last_result_text,
                is_error=result_msg.is_error,
                subtype=result_msg.subtype,
                num_turns=result_msg.num_turns,
            )
            raw_eval: dict[str, Any] | str = evaluation_agent.run("agent", eval_prompt)

            if not isinstance(raw_eval, dict) or not raw_eval:
                self._log("error", "Evaluation agent returned empty/invalid output; treating as failure.")
                eval_data: dict[str, Any] = {
                    "confidence_score": 0.0,
                    "notes": "Evaluation parse failure.",
                    "improvements": "",
                    "should_rerun": True,
                    "_parse_failure": True,
                }
            else:
                eval_data = raw_eval
                eval_data.setdefault("_parse_failure", False)

            s.evaluations.append(eval_data)
            confidence_score: float = float(eval_data.get("confidence_score", 0.0))
            should_rerun: bool = bool(eval_data.get("should_rerun", True))
            s.feedback = eval_data.get("improvements") or None
            s.last_eval_notes = eval_data.get("notes", "")

            self._log(
                "info",
                f"Evaluation: confidence={confidence_score:.1f}, should_rerun={should_rerun}",
            )

            # ── Decide ────────────────────────────────────────────────────────
            is_sufficient = (
                not result_msg.is_error
                and not should_rerun
                and confidence_score >= s.confidence_threshold
            )

            if is_sufficient:
                self._log("info", "Task is sufficient — returning success.")
                s.status = "SUFFICIENT"
                return

            is_last_attempt = attempt == s.max_attempts
            if is_last_attempt:
                break

            should_escalate = (
                result_msg.is_error
                or result_msg.num_turns >= s.max_turns
                or (not eval_data.get("_parse_failure") and s.consecutive_below >= 1)
            )

            if not eval_data.get("_parse_failure"):
                if should_rerun or confidence_score < s.confidence_threshold:
                    s.consecutive_below += 1

            if should_escalate and len(s.helpers_created) < _MAX_HELPERS:
                self._log("info", "Escalating to factory agent to create a helper.")
                failure_signals = (
                    f"is_error={result_msg.is_error}, "
                    f"turns={result_msg.num_turns}/{s.max_turns}, "
                    f"confidence={confidence_score:.1f}"
                )
                factory_prompt = _build_factory_prompt(
                    task=s.task,
                    failure_signals=failure_signals,
                    evaluation_notes=s.last_eval_notes,
                )
                raw_spec: dict[str, Any] | str = factory_agent.run("agent", factory_prompt)

                if not isinstance(raw_spec, dict) or not raw_spec:
                    self._log("error", "Factory agent returned empty/invalid output; plain rerun.")
                else:
                    try:
                        spec = AgentSpecSchema(**raw_spec)
                    except Exception as exc:  # noqa: BLE001
                        self._log("error", f"Factory spec validation failed: {exc}; plain rerun.")
                    else:
                        agent_def = AgentDefinition(
                            description=spec.description,
                            prompt=spec.prompt,
                            tools=spec.tools if spec.tools else None,
                            skills=spec.skills if spec.skills else None,
                        )
                        helper_agents[spec.name] = agent_def
                        s.helpers_created.append(spec.name)
                        s.helper_agents[spec.name] = agent_def
                        self._log("info", f"Helper agent '{spec.name}' added for next session.")

                        if spec.skill_name and spec.skill_content:
                            if _write_skill_file(wd, spec.skill_name, spec.skill_content):
                                self._log("info", f"Skill file written: .claude/skills/{spec.skill_name}/SKILL.md")
                            else:
                                self._log(
                                    "error",
                                    f"Skill name '{spec.skill_name}' rejected (invalid or path traversal).",
                                )
            else:
                self._log("info", "Plain rerun with evaluation feedback.")

        # Attempts exhausted without success
        self._log("error", f"Flow failed after {s.max_attempts} attempt(s).")
        s.status = "FAIL"

    # ------------------------------------------------------------------
    # Step 2: route on outcome
    # ------------------------------------------------------------------

    @router(run_session)
    def route_result(self) -> str:
        """Route to terminal steps based on the outcome written by run_session."""
        return self.state.status  # 'SUFFICIENT' or 'FAIL'

    # ------------------------------------------------------------------
    # Terminal steps
    # ------------------------------------------------------------------

    @listen("SUFFICIENT")
    def on_sufficient(self) -> FlowResult:
        """Finalise a successful FlowResult."""
        s = self.state
        result = FlowResult(
            status="success",
            summary=s.last_eval_notes or s.last_result_text or "Task completed.",
            attempts=s.attempt,
            total_cost_usd=s.total_cost_usd,
            evaluations=s.evaluations,
            helpers_created=s.helpers_created,
        )
        s.result = result
        return result

    @listen("FAIL")
    def on_fail(self) -> FlowResult:
        """Finalise a failed FlowResult."""
        s = self.state
        # Hard errors (preflight, CLI not found, etc.) have a specific message
        if s.hard_error:
            summary = s.hard_error
            attempts = 0 if s.attempt == 0 else s.attempt
        else:
            result_snippet = s.last_result_text[:300]
            summary = s.last_eval_notes or result_snippet or "All attempts exhausted without success."
            attempts = s.max_attempts
        result = FlowResult(
            status="failed",
            summary=summary,
            attempts=attempts,
            total_cost_usd=s.total_cost_usd,
            evaluations=s.evaluations,
            helpers_created=s.helpers_created,
        )
        s.result = result
        return result


# ---------------------------------------------------------------------------
# Public API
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
    """Run the orchestration loop for a task via MainFlow.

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
    wd = (working_dir or Path(Config.WORKING_DIR)).resolve()

    flow = MainFlow(log=log)
    await flow.kickoff_async(
        inputs={
            "task": task,
            "working_dir": str(wd),
            "max_attempts": max_attempts,
            "confidence_threshold": confidence_threshold,
            "max_turns": max_turns,
            "max_budget_usd": max_budget_usd,
        }
    )

    # on_sufficient / on_fail write into state.result
    if flow.state.result is not None:
        return flow.state.result

    # Defensive fallback — should never be reached
    return FlowResult(
        status="failed",
        summary="Flow completed without populating a result.",
        attempts=flow.state.attempt,
        total_cost_usd=flow.state.total_cost_usd,
        evaluations=flow.state.evaluations,
        helpers_created=flow.state.helpers_created,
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
