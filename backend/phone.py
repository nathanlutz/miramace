"""
The phone: how our system talks to people outside it.

There's no API for a doctor's office or a supplier, only a phone line. A real
version would sit on a voice provider. In this prototype both ends of the call
are Claude:

    our caller  -> knows the goal and the facts it's allowed to share
    their side  -> a Persona from world.py, with behaviour our caller can't see

They take turns speaking until one of them ends the call, and we keep the
transcript. Swapping in real calls later only means replacing `call()`.
"""

from dataclasses import dataclass

import llm
from case import Turn

END_CALL = "[END CALL]"
MAX_TURNS = 16  # a safety net so a call can't go on forever

# Who our caller is. It always says up front that it's an automated assistant:
# people should know when they're talking to an AI, especially in healthcare.
CALLER_NAME = "Mira"
CALLER_INTRO = (
    f"{CALLER_NAME}, an automated assistant with the patient's care team. The care team is an "
    "independent care-coordination service: not her doctor's office, not a supplier, not Medicare"
)

SPEAKING_RULES = f"""\
This is a live phone call. Reply with only the words you say out loud: one short
turn, usually one to three sentences. No stage directions, no narration.
When the conversation is over, say goodbye and end that turn with {END_CALL}"""


@dataclass
class Persona:
    """Whoever picks up the phone. `instructions` is hidden from our caller."""

    name: str
    instructions: str
    answers: bool = True  # False: the phone rings out and nobody picks up


def call(persona: Persona, goal: str, facts: str, today: str = "") -> list[Turn]:
    """Place a call and return the transcript (empty if nobody picked up).

    `today` (e.g. "Wednesday, December 2") is told to both sides, so dates they
    mention make sense.
    """
    if not persona.answers:
        return []

    our_prompt = (
        f"You are {CALLER_INTRO}, calling to help arrange medical equipment. "
        "In your first turn, introduce yourself by name and say plainly that you're "
        "an automated assistant calling on the patient's behalf. Be warm, brief and "
        "specific. Never invent details you weren't given; if asked for something you "
        "don't have, say so.\n\n"
        f"Goal of this call: {goal}\n\nWhat you know:\n{facts}\n\n{SPEAKING_RULES}"
    )
    their_prompt = f"You are {persona.name}, answering the phone.\n\n{persona.instructions}\n\n{SPEAKING_RULES}"
    if today:
        our_prompt += f"\n\nToday is {today}."
        their_prompt += f"\n\nToday is {today}."

    transcript: list[Turn] = []
    speaker = "them"  # they pick up and speak first

    while len(transcript) < MAX_TURNS:
        prompt = our_prompt if speaker == "us" else their_prompt
        line = llm.reply(as_messages(transcript, speaker), system=prompt)
        ended = END_CALL in line
        transcript.append(Turn(speaker=speaker, text=line.replace(END_CALL, "").strip()))
        if ended:
            break
        speaker = "us" if speaker == "them" else "them"

    return transcript


def send_fax(number: str, text: str) -> None:
    """Send a fax from our side. MOCK: there's no fax line, so nothing is sent.

    A real version would go through an e-fax service and keep the delivery
    receipt. For now, the case timeline is the only record that we sent it.
    """


def as_messages(transcript: list[Turn], me: str) -> list[dict]:
    """The call so far, from one side's point of view: their lines are 'assistant'."""
    messages = [{"role": "user", "content": "(The phone rings and you pick up.)"}] if me == "them" else []
    for turn in transcript:
        role = "assistant" if turn.speaker == me else "user"
        messages.append({"role": role, "content": turn.text})
    return messages


def as_text(transcript: list[Turn]) -> str:
    """The transcript as plain text, for Claude to read afterwards."""
    return "\n".join(f"{'Us' if t.speaker == 'us' else 'Them'}: {t.text}" for t in transcript)
