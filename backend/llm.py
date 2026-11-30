"""
The only file that talks to Claude.

Every Claude call in the system goes through here, so it's easy to see (and to
show) exactly where AI sits, and everywhere else stays plain code.
"""

import anthropic

# The models the frontend can choose between, cheapest first.
MODELS = {
    "claude-haiku-5-5": "Haiku 5.5",
    "claude-sonnet-5-5": "Sonnet 5.5",
    "claude-opus-5-5": "Opus 5.5",
}
DEFAULT_MODEL = "claude-haiku-5-5"

# Credentials come from the environment: ANTHROPIC_API_KEY if set,
# otherwise the profile from `ant auth login`.
client = anthropic.Anthropic()


def reply(messages: list[dict], system: str = "", model: str = DEFAULT_MODEL) -> str:
    """Send a conversation to Claude and return its text reply."""
    response = client.messages.create(
        model=model,
        max_tokens=4000,
        output_config={"effort": "low"},
        system=system,
        messages=messages,
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("Claude declined to respond")
    return "".join(block.text for block in response.content if block.type == "text")
