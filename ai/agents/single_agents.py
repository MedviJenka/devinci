import yaml
from pathlib import Path
from crewai import Agent, LLM
from pydantic import BaseModel
from dataclasses import dataclass, field
from typing import Optional, Type, Generic, TypeVar, Any


T = TypeVar('T', bound=BaseModel)


class LLMConfig:

    @property
    def llm(self) -> LLM:
        return LLM(model="vertex_ai/claude-sonnet-4-6", vertex_project="alefy-staging", vertex_location="us-east5")



@dataclass
class SingleAgent(Generic[T]):

    config: dict = field(default_factory=lambda: yaml.safe_load(Path('config/agent.yaml').read_text()))
    llm: LLM = field(default_factory=lambda: LLM(model="vertex_ai/claude-sonnet-4-6"))
    schema: Optional[Type[BaseModel]] = None

    def _agent(self) -> Agent:
        return Agent(config=self.config, llm=self.llm, verbose=True)

    def run(self, prompt: str) -> Any:
        if self.schema:
            return self._agent().kickoff(messages=prompt, response_format=self.schema).pydantic.model_dump()
        return self._agent().kickoff(messages=prompt).raw
