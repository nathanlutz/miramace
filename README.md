# DME Coordinator

A prototype that works a Medicare wheelchair case (Eleanor Martinez, K0001) **on its own**:
it chases the doctor's written order, works the supplier list by phone, keeps the patient
informed, hands the order to a supplier, and confirms delivery. It comes back to a care
advocate only when it genuinely has to.

The writeup (sequencing, architecture, cut list, what's next) is in [`WRITEUP.md`](WRITEUP.md).
Every change has a readable diff page in [`changes/`](changes/index.html).

## Run it

You need [uv](https://docs.astral.sh/uv/), Node 20+, and Anthropic credentials
(`ANTHROPIC_API_KEY`, or `ant auth login`).

```bash
cd backend  && uv run fastapi dev main.py     # http://localhost:8000
cd frontend && npm install && npm run dev    # http://localhost:5173
```

Open http://localhost:5173.

## The demo

1. **Reset case** with the scenario **As written**, then press **Run until done**.
   The system works the case one step at a time; the timeline fills in live (about 3 minutes
   on Haiku 5.5). Along the way it hits every failure mode in the take-home and recovers
   from each one itself:

   | Failure mode | What happens |
   |---|---|
   | The request falls in a hole | Dr. Chen's office has nothing on file. It takes the request; we follow up in 2 days |
   | The order is wrong | The signed order says **K0003**. A code check catches it; the office corrects it |
   | The supplier can't serve her | Not taking new patients, out of stock, no answer: move to the next supplier |
   | The patient goes quiet | Eleanor misses the first call; we try again 3 hours later |
   | Confused about what she owes | Mira gives her a real estimate ($125.60) and how it's made up, using only figures the code worked out |
   | Says yes, then goes silent | Northside agrees, then stops answering: dropped after 2 missed calls, backup booked |

   It ends with **Case complete. No care advocate was needed.**

2. **Reset case** with **Eleanor is hard to reach**, then **Run until done**. She misses three
   calls, so the system **escalates** and stops working that part of the case. Resolve it in the
   amber panel ("Reached her through her daughter"), press **Run until done** again, and the
   system calls her back and carries on to delivery.

Things to click while it runs:
- **View transcript** on any call: both sides of the conversation.
- The timeline filters: **System** shows only the decisions (all plain code), **AI** only the calls.
- The model picker (top right) switches every Claude call between Haiku, Sonnet and Opus.
- **+1 hour / +1 day / +1 week** step through time by hand instead.

## How it's built

```
backend/
  main.py      HTTP layer only (FastAPI)
  case.py      the Case: everything we know, its timeline, tasks, clock and escalations; saved as JSON
  engine.py    what happens next: runs tasks as they come due; every decision is plain code
  phone.py     places a call: Claude ("Mira") talks to whoever picks up, returns the transcript
  readers.py   what Claude fills in after each call (schemas + instructions; structured outputs)
  llm.py       the only file that talks to Claude
  world.py     MOCK: the doctor's office, the 12 suppliers and Eleanor, each played by Claude
  tests/       34 tests of the decisions, with Claude and the phone stubbed out
frontend/      React + TypeScript + Vite + Tailwind (one page)
```

**Where AI sits:** Claude *talks* (`phone.py`) and *reads* (`readers.py`), and nothing else.
Everything that decides what happens (what's due, retries, the billing-code check, which
supplier, when to escalate) is ordinary code in `engine.py`, covered by tests that run offline:

```bash
cd backend && uv run pytest
```

## What's mocked, and what's real

| Real | Mocked |
|---|---|
| Every Claude call (our caller, the people it calls, the reading of each call) | The phone line: both sides are text, played by Claude |
| The decisions, retries and escalations | Everyone outside our system: personas with scripted behaviour (`world.py`) |
| The supplier directory from the take-home | Faxing: the office *says* it faxed; the supplier confirms receipt on a later call |
| The cost arithmetic (deductible first, then 20%) | Medicare's numbers: the approved amount for K0001 (fee schedule) and how much of her deductible is left (eligibility check). Made-up values in `world.py` |
| | Time: a simulated clock per case, so days pass in seconds |
| | Intake details the take-home didn't list but any real intake captures: date of birth, phone, address, Medicare number, and a signed release letting the care team act for her. They're marked `ASSUMED` in `case.py`; the values are made up (the Medicare number is CMS's published example) |

Storage is one JSON file per case under `backend/data/` (git-ignored). There's no auth.
