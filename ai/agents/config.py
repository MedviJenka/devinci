"""Canonical SingleAgent definition and LLM configuration.

All agent packages (evaluation_agent, factory_agent, etc.) import from here.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Generic, Optional, Type, TypeVar

import yaml

from crewai import Agent, LLM
from crewai.lite_agent_output import LiteAgentOutput
from pydantic import BaseModel

from settings import Config


T = TypeVar("T", bound=BaseModel)


class LLMConfig:
    """Mixin that provides a configured LLM instance."""

    @property
    def llm(self) -> LLM:
        return LLM(model="gpt-5.2", api_key=Config.OPENAI_API_KEY)


def _load_agent_yaml(config_dir: Path) -> dict[str, Any]:
    """Load agent.yaml from *config_dir*/agent.yaml.

    Args:
        config_dir: Directory that contains agent.yaml.

    Returns:
        Parsed YAML contents as a dict.

    Raises:
        FileNotFoundError: If the yaml file does not exist.
    """
    yaml_path = config_dir / "agent.yaml"
    return yaml.safe_load(yaml_path.read_text(encoding="utf-8"))


class SingleAgent(Generic[T], LLMConfig):
    """Standalone agent runner backed by a per-package YAML config.

    Args:
        config_dir: Directory that contains ``config/agent.yaml`` for this
            agent.  Defaults to ``<caller_package_directory>/config``.
        config: Pre-parsed YAML dict.  When provided, *config_dir* is ignored.
        schema: Optional Pydantic model class for structured output.
    """

    def __init__(
        self,
        config_dir: Optional[Path] = None,
        config: Optional[dict[str, Any]] = None,
        schema: Optional[Type[T]] = None,
    ) -> None:
        if config is not None:
            self._config = config
        elif config_dir is not None:
            self._config = _load_agent_yaml(config_dir)
        else:
            raise ValueError(
                "Provide either 'config_dir' or 'config' when constructing SingleAgent."
            )
        self.schema = schema

    def _agent(self, name: str) -> Agent:
        return Agent(config=self._config[name], llm=self.llm, verbose=True)

    def run(self, agent_name: str, prompt: str) -> dict[str, Any] | str:
        """Run the named agent with *prompt*.

        Args:
            agent_name: Key in the YAML config (e.g. ``"agent"``).
            prompt: User message to pass to the agent.

        Returns:
            Pydantic model dict when *schema* is set, else raw string output.
            Returns an empty dict on structured-output parse failure.
        """
        output: LiteAgentOutput = self._agent(name=agent_name).kickoff(
            messages=prompt,
            response_format=self.schema,
        )
        if self.schema:
            if output.pydantic is None:
                return {}
            return output.pydantic.model_dump()
        return output.raw
