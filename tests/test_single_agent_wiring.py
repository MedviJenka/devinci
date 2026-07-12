"""Behavior-focused tests for SingleAgent wiring.

All tests are hermetic: no network calls, no real API keys.
LLM and Agent boundaries are stubbed via pytest-mock.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import yaml
from pydantic import BaseModel

from ai.agents.config import SingleAgent, _load_agent_yaml


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def tmp_config_dir(tmp_path: Path) -> Path:
    """Write a minimal agent.yaml into a temp config dir and return the dir."""
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    yaml_data = {
        "agent": {
            "role": "Test Agent",
            "goal": "test",
            "backstory": "test backstory",
        }
    }
    (config_dir / "agent.yaml").write_text(yaml.dump(yaml_data), encoding="utf-8")
    return config_dir


@pytest.fixture()
def fake_output_raw() -> MagicMock:
    """LiteAgentOutput-like object with raw text and pydantic=None."""
    out = MagicMock()
    out.raw = "hello from agent"
    out.pydantic = None
    return out


class _SampleSchema(BaseModel):
    result: str


@pytest.fixture()
def fake_output_pydantic() -> MagicMock:
    """LiteAgentOutput-like object with a parsed pydantic field."""
    out = MagicMock()
    out.raw = ""
    out.pydantic = _SampleSchema(result="structured answer")
    return out


# ---------------------------------------------------------------------------
# _load_agent_yaml
# ---------------------------------------------------------------------------

class TestLoadAgentYaml:

    def test_loads_existing_yaml(self, tmp_config_dir: Path) -> None:
        data = _load_agent_yaml(tmp_config_dir)
        assert data["agent"]["role"] == "Test Agent"

    def test_raises_when_file_missing(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            _load_agent_yaml(tmp_path / "nonexistent")


# ---------------------------------------------------------------------------
# SingleAgent construction
# ---------------------------------------------------------------------------

class TestSingleAgentConstruction:

    def test_raises_without_config_or_dir(self) -> None:
        with pytest.raises(ValueError, match="config_dir.*config"):
            SingleAgent()

    def test_accepts_config_dict(self) -> None:
        agent = SingleAgent(config={"agent": {"role": "r", "goal": "g", "backstory": "b"}})
        assert agent._config["agent"]["role"] == "r"

    def test_accepts_config_dir(self, tmp_config_dir: Path) -> None:
        agent = SingleAgent(config_dir=tmp_config_dir)
        assert agent._config["agent"]["role"] == "Test Agent"

    def test_config_dict_takes_precedence_over_dir(self, tmp_config_dir: Path) -> None:
        explicit = {"agent": {"role": "explicit", "goal": "g", "backstory": "b"}}
        agent = SingleAgent(config_dir=tmp_config_dir, config=explicit)
        assert agent._config["agent"]["role"] == "explicit"

    def test_schema_stored(self, tmp_config_dir: Path) -> None:
        agent = SingleAgent(config_dir=tmp_config_dir, schema=_SampleSchema)
        assert agent.schema is _SampleSchema


# ---------------------------------------------------------------------------
# SingleAgent.run — no schema (raw output)
# ---------------------------------------------------------------------------

class TestSingleAgentRunRaw:

    def test_returns_raw_string_when_no_schema(
        self, tmp_config_dir: Path, fake_output_raw: MagicMock
    ) -> None:
        agent = SingleAgent(config_dir=tmp_config_dir)
        with (
            patch("ai.agents.config.LLMConfig.llm", new_callable=lambda: property(lambda self: MagicMock())),
            patch("ai.agents.config.Agent") as mock_agent_cls,
        ):
            mock_instance = mock_agent_cls.return_value
            mock_instance.kickoff.return_value = fake_output_raw

            result = agent.run("agent", "hello")

        assert result == "hello from agent"
        mock_instance.kickoff.assert_called_once_with(
            messages="hello",
            response_format=None,
        )

    def test_run_passes_agent_name_as_config_key(
        self, tmp_config_dir: Path, fake_output_raw: MagicMock
    ) -> None:
        agent = SingleAgent(config_dir=tmp_config_dir)
        with (
            patch("ai.agents.config.LLMConfig.llm", new_callable=lambda: property(lambda self: MagicMock())),
            patch("ai.agents.config.Agent") as mock_agent_cls,
        ):
            mock_agent_cls.return_value.kickoff.return_value = fake_output_raw
            agent.run("agent", "task")

        # Agent() should have been constructed with config=_config["agent"]
        call_kwargs = mock_agent_cls.call_args.kwargs
        assert call_kwargs["config"]["role"] == "Test Agent"


# ---------------------------------------------------------------------------
# SingleAgent.run — with schema (structured output)
# ---------------------------------------------------------------------------

class TestSingleAgentRunStructured:

    def test_returns_model_dump_when_pydantic_set(
        self, tmp_config_dir: Path, fake_output_pydantic: MagicMock
    ) -> None:
        agent = SingleAgent(config_dir=tmp_config_dir, schema=_SampleSchema)
        with (
            patch("ai.agents.config.LLMConfig.llm", new_callable=lambda: property(lambda self: MagicMock())),
            patch("ai.agents.config.Agent") as mock_agent_cls,
        ):
            mock_agent_cls.return_value.kickoff.return_value = fake_output_pydantic

            result = agent.run("agent", "structure this")

        assert result == {"result": "structured answer"}

    def test_returns_empty_dict_when_pydantic_is_none(
        self, tmp_config_dir: Path, fake_output_raw: MagicMock
    ) -> None:
        """If kickoff cannot produce structured output, return {} rather than raise."""
        agent = SingleAgent(config_dir=tmp_config_dir, schema=_SampleSchema)
        fake_output_raw.pydantic = None  # explicitly None
        with (
            patch("ai.agents.config.LLMConfig.llm", new_callable=lambda: property(lambda self: MagicMock())),
            patch("ai.agents.config.Agent") as mock_agent_cls,
        ):
            mock_agent_cls.return_value.kickoff.return_value = fake_output_raw

            result = agent.run("agent", "structure this")

        assert result == {}

    def test_response_format_passed_to_kickoff(
        self, tmp_config_dir: Path, fake_output_pydantic: MagicMock
    ) -> None:
        agent = SingleAgent(config_dir=tmp_config_dir, schema=_SampleSchema)
        with (
            patch("ai.agents.config.LLMConfig.llm", new_callable=lambda: property(lambda self: MagicMock())),
            patch("ai.agents.config.Agent") as mock_agent_cls,
        ):
            mock_agent_cls.return_value.kickoff.return_value = fake_output_pydantic
            agent.run("agent", "x")

        call_kwargs = mock_agent_cls.return_value.kickoff.call_args.kwargs
        assert call_kwargs["response_format"] is _SampleSchema


# ---------------------------------------------------------------------------
# YAML config actually loads into agent fields
# ---------------------------------------------------------------------------

class TestYamlConfigLoadsIntoAgent:

    def test_evaluation_agent_yaml_has_expected_keys(self) -> None:
        yaml_path = (
            Path(__file__).parent.parent
            / "ai/agents/evaluation_agent/config/agent.yaml"
        )
        data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        assert "agent" in data
        assert "role" in data["agent"]
        assert "goal" in data["agent"]

    def test_factory_agent_yaml_has_expected_keys(self) -> None:
        yaml_path = (
            Path(__file__).parent.parent
            / "ai/agents/factory_agent/config/agent.yaml"
        )
        data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        assert "agent" in data
        assert "role" in data["agent"]
        assert "goal" in data["agent"]

    def test_evaluation_agent_config_dir_resolves(self) -> None:
        from ai.agents.evaluation_agent.agent import evaluation_agent
        assert evaluation_agent._config["agent"]["role"] == "Evaluation"

    def test_factory_agent_config_dir_resolves(self) -> None:
        from ai.agents.factory_agent.agent import factory_agent
        assert factory_agent._config["agent"]["role"] == "Factory Agent"


# ---------------------------------------------------------------------------
# Voice agent wiring (import path fixed)
# ---------------------------------------------------------------------------

class TestVoiceAgentWiring:

    def test_voice_agent_imports_from_config_not_hub(self) -> None:
        """Ensure voice_agent no longer imports SingleAgent from the empty hub module."""
        import importlib, ast, textwrap

        src = Path(
            "/Users/medvijenia/dev/devinci/ai/agents/voice_agent/voice_agent.py"
        ).read_text(encoding="utf-8")
        tree = ast.parse(src)
        imports = [
            node for node in ast.walk(tree)
            if isinstance(node, (ast.Import, ast.ImportFrom))
        ]
        bad = [
            n for n in imports
            if isinstance(n, ast.ImportFrom) and "hub" in (n.module or "")
        ]
        assert bad == [], (
            "voice_agent.py must not import from ai.agents.hub (empty module); "
            f"found: {bad}"
        )

    def test_voice_agent_imports_single_agent_from_config(self) -> None:
        src = Path(
            "/Users/medvijenia/dev/devinci/ai/agents/voice_agent/voice_agent.py"
        ).read_text(encoding="utf-8")
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.ImportFrom)
                and node.module == "ai.agents.config"
                and any(alias.name == "SingleAgent" for alias in node.names)
            ):
                return  # found correct import
        pytest.fail("voice_agent.py must import SingleAgent from ai.agents.config")
