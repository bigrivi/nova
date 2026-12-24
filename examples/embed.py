"""Embed novakit in a script, without the Nova app layer.

In-memory session is lost on exit. Real model:
``Agent.from_model("ollama:llama3.1", tools=[add])``; no network here.
"""

import asyncio

from novakit import Agent, tool
from novakit.llm import FakerLLMProvider


@tool()
def add(a: int, b: int) -> int:
    """Add two integers.

    Args:
        a: First addend.
        b: Second addend.

    Returns:
        The sum of ``a`` and ``b``.
    """
    return a + b


async def main() -> None:
    """Run one offline request and print the reply and tool result."""
    # Faker defaults to never calling tools, hence probability 1.0.
    fake = FakerLLMProvider(seed=1, tool_call_probability=1.0)
    agent = Agent.from_model("fake", llm=fake, tools=[add])
    result = await agent.run("What is 2 + 3? Use the add tool.")
    assert result.tool_calls and result.tool_calls[0].success
    print(result.text)
    for call in result.tool_calls:
        print(f"tool {call.name}({call.arguments}) -> {call.content}")


if __name__ == "__main__":
    asyncio.run(main())
