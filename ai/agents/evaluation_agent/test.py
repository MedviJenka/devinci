from claude_agent_sdk import query


async def run_claude_agent() -> list:
    async for message in query(prompt="/devflow:implement"):
        return message
