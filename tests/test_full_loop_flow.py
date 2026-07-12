"""Hermetic behavior-focused tests for ai.flows.main.run_flow.

No network calls, no API keys, no Claude Code CLI.
All external boundaries (query, SingleAgent.run) are monkeypatched.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock
from ai.flows.main import FlowResult, MainFlow, _SKILL_NAME_RE, _write_skill_file, run_flow


# ---------------------------------------------------------------------------
# Helpers for building fake SDK messages
# ---------------------------------------------------------------------------


def _make_result_message(
    *,
    is_error: bool = False,
    subtype: str = "success",
    num_turns: int = 5,
    result: str = "Task done.",
    total_cost_usd: float = 0.01,
) -> ResultMessage:
    return ResultMessage(
        subtype=subtype,
        duration_ms=100,
        duration_api_ms=80,
        is_error=is_error,
        num_turns=num_turns,
        session_id="test-session",
        result=result,
        total_cost_usd=total_cost_usd,
    )


def _make_assistant_message(text: str) -> AssistantMessage:
    return AssistantMessage(
        content=[TextBlock(text=text)],
        model="claude-test",
    )


def _async_gen_factory(*messages: Any):
    """Return a factory for async generators that yield the given messages."""
    async def _gen(**kwargs) -> AsyncIterator[Any]:  # noqa: ANN001
        for msg in messages:
            yield msg
    return _gen


# ---------------------------------------------------------------------------
# Good evaluation data
# ---------------------------------------------------------------------------


def _good_eval() -> dict[str, Any]:
    return {
        "confidence_score": 85.0,
        "notes": "Output is complete.",
        "improvements": "",
        "should_rerun": False,
    }


def _bad_eval(improvements: str = "Try harder.") -> dict[str, Any]:
    return {
        "confidence_score": 40.0,
        "notes": "Output is incomplete.",
        "improvements": improvements,
        "should_rerun": True,
    }


# ---------------------------------------------------------------------------
# Fixture: real working_dir
# ---------------------------------------------------------------------------


@pytest.fixture()
def tmp_wd(tmp_path: Path) -> Path:
    """A real temporary directory that satisfies the working_dir pre-flight check."""
    return tmp_path


# ---------------------------------------------------------------------------
# Test: success on first attempt
# ---------------------------------------------------------------------------


class TestSuccessFirstAttempt:
    def test_returns_success(self, tmp_wd: Path) -> None:
        result_msg = _make_result_message()
        fake_query = _async_gen_factory(
            _make_assistant_message("Working on it…"),
            result_msg,
        )

        with (
            patch("ai.flows.main.query", fake_query),
            patch("ai.flows.main.evaluation_agent") as mock_eval_agent,
            patch("ai.flows.main.factory_agent"),
            patch("ai.flows.main._get_api_key", return_value="test-key"),
        ):
            mock_eval_agent.run.return_value = _good_eval()
            result: FlowResult = asyncio.run(
                run_flow(task="Do something", working_dir=tmp_wd)
            )

        assert result.status == "success"
        assert result.attempts == 1
        assert result.total_cost_usd == pytest.approx(0.01)
        assert result.evaluations[0]["confidence_score"] == 85.0
        assert result.helpers_created == []


# ---------------------------------------------------------------------------
# Test: rerun with feedback then success
# ---------------------------------------------------------------------------


class TestRerunThenSuccess:
    def test_improvements_forwarded_to_second_session(self, tmp_wd: Path) -> None:
        """Evaluation improvements must appear in the second session's prompt."""
        result_msg_1 = _make_result_message(result="Partial output.")
        result_msg_2 = _make_result_message(result="Full output.")

        call_count = 0
        captured_prompts: list[str] = []

        async def fake_query(*, prompt: str, options: Any) -> AsyncIterator[Any]:  # noqa: ANN001
            nonlocal call_count
            call_count += 1
            captured_prompts.append(prompt)
            if call_count == 1:
                yield result_msg_1
            else:
                yield result_msg_2

        with (
            patch("ai.flows.main.query", fake_query),
            patch("ai.flows.main.evaluation_agent") as mock_eval,
            patch("ai.flows.main.factory_agent"),
            patch("ai.flows.main._get_api_key", return_value="test-key"),
        ):
            mock_eval.run.side_effect = [
                _bad_eval("Use a different approach."),
                _good_eval(),
            ]
            result: FlowResult = asyncio.run(
                run_flow(task="Do something", working_dir=tmp_wd, max_attempts=3)
            )

        assert result.status == "success"
        assert result.attempts == 2
        assert "Use a different approach." in captured_prompts[1]


# ---------------------------------------------------------------------------
# Test: escalation on is_error → factory called → AgentDefinition present
# ---------------------------------------------------------------------------


class TestEscalationOnError:
    def test_factory_called_and_helper_added_to_next_session(self, tmp_wd: Path) -> None:
        error_result = _make_result_message(is_error=True, subtype="error", result="Failed.")
        success_result = _make_result_message()

        call_count = 0
        captured_options: list[Any] = []

        async def fake_query(*, prompt: str, options: Any) -> AsyncIterator[Any]:  # noqa: ANN001
            nonlocal call_count
            call_count += 1
            captured_options.append(options)
            if call_count == 1:
                yield error_result
            else:
                yield success_result

        factory_spec = {
            "name": "debug-helper",
            "description": "Helps debug issues.",
            "prompt": "You are a debug specialist.",
            "tools": ["Bash"],
            "skills": [],
            "skill_name": None,
            "skill_content": None,
        }

        with (
            patch("ai.flows.main.query", fake_query),
            patch("ai.flows.main.evaluation_agent") as mock_eval,
            patch("ai.flows.main.factory_agent") as mock_factory,
            patch("ai.flows.main._get_api_key", return_value="test-key"),
        ):
            mock_eval.run.side_effect = [
                _bad_eval("Fix the error."),
                _good_eval(),
            ]
            mock_factory.run.return_value = factory_spec

            result: FlowResult = asyncio.run(
                run_flow(task="Fix a bug", working_dir=tmp_wd, max_attempts=3)
            )

        assert result.status == "success"
        assert "debug-helper" in result.helpers_created
        # Second session must have the helper agent registered
        second_options = captured_options[1]
        assert second_options.agents is not None
        assert "debug-helper" in second_options.agents


# ---------------------------------------------------------------------------
# Test: livelock guard — always should_rerun → terminates with "failed"
# ---------------------------------------------------------------------------


class TestLivelockGuard:
    def test_terminates_after_max_attempts(self, tmp_wd: Path) -> None:
        result_msg = _make_result_message()

        async def fake_query(*, prompt: str, options: Any) -> AsyncIterator[Any]:  # noqa: ANN001
            yield result_msg

        with (
            patch("ai.flows.main.query", fake_query),
            patch("ai.flows.main.evaluation_agent") as mock_eval,
            patch("ai.flows.main.factory_agent"),
            patch("ai.flows.main._get_api_key", return_value="test-key"),
        ):
            # Always say should_rerun=True
            mock_eval.run.return_value = _bad_eval("Never good enough.")
            result: FlowResult = asyncio.run(
                run_flow(task="Infinite task", working_dir=tmp_wd, max_attempts=3)
            )

        assert result.status == "failed"
        assert result.attempts == 3
        assert mock_eval.run.call_count == 3


# ---------------------------------------------------------------------------
# Test: evaluation {} parse failure → treated as rerun, never success
# ---------------------------------------------------------------------------


class TestEvalParseFailure:
    def test_empty_eval_never_counts_as_success(self, tmp_wd: Path) -> None:
        result_msg = _make_result_message()

        async def fake_query(*, prompt: str, options: Any) -> AsyncIterator[Any]:  # noqa: ANN001
            yield result_msg

        with (
            patch("ai.flows.main.query", fake_query),
            patch("ai.flows.main.evaluation_agent") as mock_eval,
            patch("ai.flows.main.factory_agent"),
            patch("ai.flows.main._get_api_key", return_value="test-key"),
        ):
            # Return {} (parse failure) every time
            mock_eval.run.return_value = {}
            result: FlowResult = asyncio.run(
                run_flow(task="Some task", working_dir=tmp_wd, max_attempts=2)
            )

        assert result.status == "failed"
        # evaluations should record the parse-failure entries
        assert len(result.evaluations) == 2
        for ev in result.evaluations:
            assert ev["confidence_score"] == 0.0
            assert ev.get("_parse_failure") is True

    def test_string_eval_never_counts_as_success(self, tmp_wd: Path) -> None:
        """SingleAgent.run returning a str instead of dict is also a parse failure."""
        result_msg = _make_result_message()

        async def fake_query(*, prompt: str, options: Any) -> AsyncIterator[Any]:  # noqa: ANN001
            yield result_msg

        with (
            patch("ai.flows.main.query", fake_query),
            patch("ai.flows.main.evaluation_agent") as mock_eval,
            patch("ai.flows.main.factory_agent"),
            patch("ai.flows.main._get_api_key", return_value="test-key"),
        ):
            mock_eval.run.return_value = "some raw string"
            result: FlowResult = asyncio.run(
                run_flow(task="Some task", working_dir=tmp_wd, max_attempts=2)
            )

        assert result.status == "failed"


# ---------------------------------------------------------------------------
# Test: skill file written for valid skill_name
# ---------------------------------------------------------------------------


class TestSkillFileWriting:
    def test_valid_skill_name_writes_file(self, tmp_wd: Path) -> None:
        ok = _write_skill_file(tmp_wd, "my-helper", "# My Skill\n\nContent here.")
        skill_path = tmp_wd / ".claude" / "skills" / "my-helper" / "SKILL.md"
        assert ok is True
        assert skill_path.exists()
        assert "My Skill" in skill_path.read_text(encoding="utf-8")

    def test_valid_skill_name_alphanumeric_start(self, tmp_wd: Path) -> None:
        ok = _write_skill_file(tmp_wd, "helper2", "content")
        assert ok is True
        assert (tmp_wd / ".claude" / "skills" / "helper2" / "SKILL.md").exists()

    def test_path_traversal_rejected(self, tmp_wd: Path) -> None:
        ok = _write_skill_file(tmp_wd, "../evil", "malicious content")
        assert ok is False
        # No file should have been created
        assert not (tmp_wd / ".claude" / "skills" / "..").exists()

    def test_skill_name_with_leading_hyphen_rejected(self, tmp_wd: Path) -> None:
        ok = _write_skill_file(tmp_wd, "-bad-name", "content")
        assert ok is False

    def test_skill_name_with_slash_rejected(self, tmp_wd: Path) -> None:
        ok = _write_skill_file(tmp_wd, "nested/path", "content")
        assert ok is False

    def test_empty_skill_name_rejected(self, tmp_wd: Path) -> None:
        ok = _write_skill_file(tmp_wd, "", "content")
        assert ok is False

    def test_skill_written_via_factory_in_flow(self, tmp_wd: Path) -> None:
        """End-to-end: factory produces skill_name+skill_content → file written."""
        error_result = _make_result_message(is_error=True, subtype="error")
        success_result = _make_result_message()

        call_count = 0

        async def fake_query(*, prompt: str, options: Any) -> AsyncIterator[Any]:  # noqa: ANN001
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                yield error_result
            else:
                yield success_result

        factory_spec = {
            "name": "code-checker",
            "description": "Checks code quality.",
            "prompt": "You check code.",
            "tools": [],
            "skills": [],
            "skill_name": "code-checker",
            "skill_content": "# Code Checker Skill\n\nRules here.",
        }

        with (
            patch("ai.flows.main.query", fake_query),
            patch("ai.flows.main.evaluation_agent") as mock_eval,
            patch("ai.flows.main.factory_agent") as mock_factory,
            patch("ai.flows.main._get_api_key", return_value="test-key"),
        ):
            mock_eval.run.side_effect = [_bad_eval(), _good_eval()]
            mock_factory.run.return_value = factory_spec

            asyncio.run(run_flow(task="Check code", working_dir=tmp_wd, max_attempts=3))

        skill_path = tmp_wd / ".claude" / "skills" / "code-checker" / "SKILL.md"
        assert skill_path.exists()
        assert "Code Checker Skill" in skill_path.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Test: CLINotFoundError → failed FlowResult, no raise
# ---------------------------------------------------------------------------


class TestCLINotFoundError:
    def test_returns_failed_no_raise(self, tmp_wd: Path) -> None:
        from claude_agent_sdk import CLINotFoundError as _CLINotFoundError

        async def fake_query(*, prompt: str, options: Any) -> AsyncIterator[Any]:  # noqa: ANN001
            raise _CLINotFoundError("CLI not found")
            yield  # make it an async generator

        with (
            patch("ai.flows.main.query", fake_query),
            patch("ai.flows.main.evaluation_agent"),
            patch("ai.flows.main.factory_agent"),
            patch("ai.flows.main._get_api_key", return_value="test-key"),
        ):
            result: FlowResult = asyncio.run(
                run_flow(task="anything", working_dir=tmp_wd)
            )

        assert result.status == "failed"
        assert "CLI" in result.summary or "claude" in result.summary.lower()
        # Must not raise — if we get here, test passes


# ---------------------------------------------------------------------------
# Test: pre-flight checks
# ---------------------------------------------------------------------------


class TestPreflightChecks:
    def test_missing_api_key_returns_failed(self, tmp_wd: Path) -> None:
        with patch("ai.flows.main._get_api_key", return_value=""):
            result: FlowResult = asyncio.run(
                run_flow(task="anything", working_dir=tmp_wd)
            )
        assert result.status == "failed"
        assert result.attempts == 0

    def test_missing_working_dir_returns_failed(self, tmp_path: Path) -> None:
        nonexistent = tmp_path / "does_not_exist"
        with patch("ai.flows.main._get_api_key", return_value="test-key"):
            result: FlowResult = asyncio.run(
                run_flow(task="anything", working_dir=nonexistent)
            )
        assert result.status == "failed"
        assert result.attempts == 0


# ---------------------------------------------------------------------------
# Test: helper cap at _MAX_HELPERS
# ---------------------------------------------------------------------------


class TestHelperCap:
    def test_at_most_two_helpers_created(self, tmp_wd: Path) -> None:
        """Even with many failing attempts, only _MAX_HELPERS helpers are created."""
        result_msg = _make_result_message(is_error=True, subtype="error")
        call_count = 0

        async def fake_query(*, prompt: str, options: Any) -> AsyncIterator[Any]:  # noqa: ANN001
            nonlocal call_count
            call_count += 1
            yield result_msg

        factory_specs = [
            {
                "name": f"helper-{i}",
                "description": f"Helper {i}",
                "prompt": f"You are helper {i}.",
                "tools": [],
                "skills": [],
                "skill_name": None,
                "skill_content": None,
            }
            for i in range(10)
        ]

        with (
            patch("ai.flows.main.query", fake_query),
            patch("ai.flows.main.evaluation_agent") as mock_eval,
            patch("ai.flows.main.factory_agent") as mock_factory,
            patch("ai.flows.main._get_api_key", return_value="test-key"),
        ):
            mock_eval.run.return_value = _bad_eval()
            mock_factory.run.side_effect = factory_specs

            result: FlowResult = asyncio.run(
                run_flow(task="Hard task", working_dir=tmp_wd, max_attempts=5)
            )

        assert result.status == "failed"
        assert len(result.helpers_created) <= 2


# ---------------------------------------------------------------------------
# Test: MainFlow class routes 'SUFFICIENT' on a high-confidence first attempt
# ---------------------------------------------------------------------------


class TestMainFlowSufficientRoute:
    def test_routes_sufficient_on_high_confidence_first_attempt(self, tmp_wd: Path) -> None:
        """Flow-level smoke: MainFlow.kickoff_async resolves to 'SUFFICIENT' when
        the first session produces a high-confidence evaluation."""
        result_msg = _make_result_message()
        fake_query = _async_gen_factory(
            _make_assistant_message("Done!"),
            result_msg,
        )

        with (
            patch("ai.flows.main.query", fake_query),
            patch("ai.flows.main.evaluation_agent") as mock_eval_agent,
            patch("ai.flows.main.factory_agent"),
            patch("ai.flows.main._get_api_key", return_value="test-key"),
        ):
            mock_eval_agent.run.return_value = _good_eval()

            flow = MainFlow()
            asyncio.run(
                flow.kickoff_async(
                    inputs={
                        "task": "Do something",
                        "working_dir": str(tmp_wd),
                        "max_attempts": 3,
                        "confidence_threshold": 70.0,
                        "max_turns": 30,
                        "max_budget_usd": 5.0,
                    }
                )
            )

        assert flow.state.status == "SUFFICIENT"
        assert flow.state.result is not None
        assert flow.state.result.status == "success"
        assert flow.state.result.attempts == 1
        assert flow.state.result.evaluations[0]["confidence_score"] == 85.0
