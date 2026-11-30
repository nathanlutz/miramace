"""
The simulated outside world. EVERYTHING IN THIS FILE IS A MOCK.

These personas stand in for the real people our system would phone. Each one
has scripted behaviour, including the failure modes from the take-home, so the
demo exercises them on purpose. Claude plays each persona (see phone.py); our
side of the call never sees these instructions.
"""

from phone import Persona


def pcp_front_desk(attempt: int) -> Persona:
    """Dr. Chen's front desk. The first request falls in a hole; it's signed by the next call."""
    if attempt == 1:
        behaviour = """\
The caller is asking about a written order for Eleanor Martinez's wheelchair.
Dr. Chen saw her recently and noted it in the chart, but nobody ever drafted the
written order: as far as you can tell, no request reached your office. Say you
don't see anything. Then be helpful: take down what's needed (patient name, the
equipment and its billing code) and say you'll put it in Dr. Chen's inbox to sign.
Signing usually takes a couple of business days. Don't promise a specific day."""
    else:
        behaviour = """\
The caller is following up on a written order for Eleanor Martinez's wheelchair.
Good news: Dr. Chen signed it yesterday. It's a standard written order for a
standard manual wheelchair, K0001. You can fax it to whichever equipment supplier
they're using. Ask which supplier and their fax number; if they don't have one
yet, say to call back with it and you'll send it the same day."""

    return Persona(
        name="Maria, front desk at Sunrise Family Medicine (Dr. Sarah Chen's office)",
        instructions=(
            "You're busy but friendly. You can pull up Eleanor's chart by her name alone, "
            f"so don't ask for her date of birth or address.\n\n{behaviour}"
        ),
    )
