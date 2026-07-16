"""Manual smoke-test script for SingleAgent wiring.

Run with: uv run python -m ai.agents.test_agent.test_agent
"""

from __future__ import annotations

from pathlib import Path

from ai.agents.config import SingleAgent

_CONFIG_DIR = Path(__file__).parent / "config"


if __name__ == "__main__":
    result = SingleAgent(config_dir=_CONFIG_DIR).run("agent", "devops")
    print(result)
