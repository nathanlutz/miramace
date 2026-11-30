"""
The only file that talks to Claude.

Every Claude call in the system goes through here, so it's easy to see (and to
show) exactly where AI sits, and everywhere else stays plain code.
"""

from functools import cache
from typing import TypeVar

import anthropic
from pydantic import BaseModel

# The models the frontend can choose between, cheapest first.
MODELS = {
    "claude-haiku-5-5": "Haiku 5.5",
    "claude-sonnet-5-5": "Sonnet 5.5",
    "claude-opus-5-5": "Opus 5.5",
}
DEFAULT_MODEL = "claude-haiku-5-5"

# The model every Claude call uses. The model picker in the UI changes it.
current_model = DEFAULT_MODEL



@cache
def client() -> anthropic.Anthropic:
    """The Claude client, created on first use (so code that never calls Claude needs no credentials).

    Credentials come from the environment: ANTHROPIC_API_KEY if set, otherwise
    the profile from `ant auth login`.
    """
    return anthropic.Anthropic()


def set_model(model: str) -> None:
    global current_model
    if model not in MODELS:
        raise ValueError(f"Unknown model: {model}")
    current_model = model


Schema = TypeVar("Schema", bound=BaseModel)


def reply(messages: list[dict], system: str = "") -> str:
    """Send a conversation to Claude and return its text reply."""
    response = client().messages.create(
        model=current_model,
        max_tokens=4000,
        output_config={"effort": "low"},
        system=system,
        messages=messages,
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("Claude declined to respond")
    return "".join(block.text for block in response.content if block.type == "text")


def extract(schema: type[Schema], instructions: str, text: str) -> Schema:
    """Have Claude read `text` and fill in `schema`.

    The API constrains Claude's answer to the schema, so what comes back is
    always a valid instance: code can branch on its fields safely.
    """
    response = client().messages.parse(
        model=current_model,
        max_tokens=4000,
        output_config={"effort": "low"},
        system=instructions,
        messages=[{"role": "user", "content": text}],
        output_format=schema,
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("Claude declined to respond")
    return response.parsed_output
