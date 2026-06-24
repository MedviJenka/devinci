import yaml
from pathlib import Path
from crewai import Agent, LLM
from typing import Optional, Type, Generic, TypeVar, Any, Literal
from pydantic import BaseModel, Field
from dataclasses import dataclass, field
from settings import Config


T = TypeVar('T', bound=BaseModel)


@dataclass
class SingleAgent(Generic[T]):

    config: dict = field(default_factory=lambda: yaml.safe_load(Path('config/agent.yaml').read_text()))
    llm: LLM = field(default_factory=lambda: LLM(model='gpt-5.2', api_key=Config.OPENAI_API_KEY))
    schema: Optional[Type[BaseModel]] = None

    def _agent(self) -> Agent:
        return Agent(config=self.config, llm=self.llm, verbose=True)

    def run(self, prompt: str) -> Any:
        if self.schema:
            return self._agent().kickoff(messages=prompt, response_format=self.schema).pydantic.model_dump()
        return self._agent().kickoff(messages=prompt).raw


type MoodType = Literal['PRODUCTIVE', 'NEUTRAL', 'FRUSTRATED', 'ANGRY', 'SATISFIED']


class VoiceSchema(BaseModel):
    user_prompt: str      = Field(...,               description='user prompt')
    users_mood:  MoodType = Field(default='NEUTRAL', description='Users mood.')
    use_tools:   bool     = Field(default=False,     description='should the agent use tools')
    actions:     str      = Field(..., description='what actions should i take based on the prompt')


def voice_agent(prompt: str) -> dict:
    return SingleAgent(schema=VoiceSchema).run(prompt=prompt)


if __name__ == '__main__':
    import json
    a = voice_agent('fuck why its not working claude')
    print(json.dumps(a, indent=2))
