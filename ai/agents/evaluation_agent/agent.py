"""Evaluation agent instance wired to its YAML config."""

from __future__ import annotations

from pathlib import Path

from ai.agents.config import SingleAgent
from ai.agents.evaluation_agent.schemas import EvaluationSchema

_CONFIG_DIR = Path(__file__).parent / "config"

evaluation_agent = SingleAgent(config_dir=_CONFIG_DIR, schema=EvaluationSchema)
