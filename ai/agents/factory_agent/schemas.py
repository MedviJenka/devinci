"""Schema for factory agent structured output."""

from __future__ import annotations

from pydantic import BaseModel, Field


class AgentSpecSchema(BaseModel):
    """Specification for a new helper agent produced by the factory agent."""

    name: str = Field(
        ...,
        description="Kebab-case identifier for the helper agent (e.g. 'test-writer').",
    )
    description: str = Field(
        ...,
        description="When the orchestrator should delegate to this agent.",
    )
    prompt: str = Field(
        ...,
        description="Full system prompt for the helper agent.",
    )
    tools: list[str] = Field(
        default_factory=list,
        description="Claude Code tool names the helper may use.",
    )
    skills: list[str] = Field(
        default_factory=list,
        description="Names of skills to enable (may be empty).",
    )
    skill_name: str | None = Field(
        default=None,
        description="Optional name of a NEW project skill to write.",
    )
    skill_content: str | None = Field(
        default=None,
        description="Optional markdown body for .claude/skills/{skill_name}/SKILL.md.",
    )
