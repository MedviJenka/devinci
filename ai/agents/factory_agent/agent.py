"""Factory agent instance wired to its YAML config."""

from __future__ import annotations

from pathlib import Path

from ai.agents.config import SingleAgent
from ai.agents.factory_agent.schemas import AgentSpecSchema

_CONFIG_DIR = Path(__file__).parent / "config"

factory_agent = SingleAgent(config_dir=_CONFIG_DIR, schema=AgentSpecSchema)
