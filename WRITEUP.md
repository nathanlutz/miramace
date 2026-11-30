# DME Back-End Coordination: Writeup

## What I built

The whole loop, end to end. The system works Eleanor's case on its own: it chases Dr. Chen's
office for the written order (and catches a wrong billing code on it), calls suppliers one at a
time until two can serve her, calls Eleanor to explain the plan and what she'll owe, books the
supplier, gets the order faxed to them, confirms they have it, survives that supplier going
silent by switching to the backup, updates Eleanor, and confirms delivery. On the take-home's
case it reaches **"Case complete"** in 9 simulated days: 12 engine steps, 19 phone calls,
about 3 minutes of real time on Haiku 5.5, **with no human involved**. Every one of the
take-home's five failure modes happens along the way, on purpose, and the system recovers
from each. A second scenario (Eleanor misses three calls) shows the other path: the system
escalates to a care advocate, the advocate resolves it, and the system picks back up.

## Sequencing: what I built, and how I decided

I built the parts everything else would stand on first, each small enough to read in one sitting:
**the Case** (all we know, as one JSON-backed object), **an append-only timeline** that tags
every entry `system`, `ai` or `advocate`, **a simulated clock** (every failure mode is about
time passing, so this had to exist before any timers), and **the engine** (tasks with due
times; running one can schedule the next).

After that, the critical path set the order. Medicare pays nothing without a signed order, so
**the order chase** came first: the first real calls, then Claude reading each call into a
fixed schema. Next came **suppliers**, where most of the failure modes live. Then **the
patient call**, which only makes sense once there's a plan to tell her. Then the **wrong-code
check**, the **escalation inbox** (with a cap that ended an infinite follow-up loop), the
**handoff**, **delivery and close-out**, and finally **tests** and **demo tooling**.

Before each step I checked it against the take-home: what is the case stuck on right now, and
which failure mode does this step cover?

## Technology and architecture

**Python + FastAPI + the Anthropic SDK** for the backend, because that's what I'd reach for in
production, and it keeps the interesting code small and readable. **React + Vite + Tailwind**
for a single-page UI. **One JSON file per case** for storage, as the brief allows.

The pipeline is a loop over tasks. `engine.run_until(case, time)` repeatedly takes the earliest
task due by `time`, moves the case's clock to that task's due time, and runs its handler. A
handler makes a call, has Claude read it, and then decides in plain `if/elif` what to do: update
the case, schedule the next task, or escalate. Every call has the same three steps:

1. `phone.call(persona, goal, facts)`: Claude plays **Mira**, our caller. She always says she's
   an automated assistant with an independent care-coordination team. Claude also plays
   whoever answers, using a persona from `world.py` with hidden behaviour.
2. `llm.extract(Schema, instructions, transcript)`: **structured outputs** fill in a Pydantic
   schema (for example `order: signed | waiting_for_signature | nothing_on_file | refused |
   unclear`, plus the billing code read back). Every schema puts the summary first, so the labels
   follow from what was said. Anything uncertain is allowed to be "unclear".
3. Code decides.

**Where AI sits, and where I kept it out.** Claude talks and reads, and that's all. It is
reached only through `llm.py`. It never decides what happens next, never schedules anything,
and never compares the billing code. (The code check is a string comparison after tidying, and
it runs even if Claude's label disagrees.) It never decides whether a supplier qualifies (all
four answers must be "yes"), and never chooses to escalate. Mira is never allowed to quote a
dollar figure, range or ballpark. Those
are the parts where a wrong answer costs Eleanor money or time, and they're plain code covered
by **29 tests that stub Claude out and run offline in under a second**.

**Escalation is explicit and rare.** Every trigger is one named `case.escalate(...)` line in
`engine.py`. The main ones: the order is refused or unreadable, 5 office calls without a usable
order, no supplier can serve her, she misses 3 calls, she declines or is unsure about cost, or
something goes wrong at the handoff or delivery. Most carry a retry the system runs once the
advocate resolves it. Recoverable problems never escalate: out
of stock, "we never got it", a wrong code, no answer, a supplier going silent.

**Privacy:** each party gets the minimum it needs. Suppliers being screened hear only her ZIP
code. Her full address, date of birth and Medicare number go only to the supplier she chose.

## What running it taught me

Most of the real bugs were found by **reading transcripts**, not by errors:
- Mira claimed to be calling from Eleanor's doctor's office.
- The office and suppliers needed her date of birth and proof she'd authorized us. Those became
  assumed intake data.
- Mira told Eleanor to call the supplier herself to reschedule, which is exactly the "patient
  chasing everyone" this exists to remove. The system now reschedules for her.
- "Wouldn't discuss it" was being read as "didn't receive the order", which triggered a
  pointless re-fax.

Claude-played counterparties also turned out to be noisy. Left vague, they invent obstacles. I
made the mock world's scripts explicit where I wanted predictability, and every time it got an
unexpected answer, the system escalated rather than guessed.

## The cut list

- **Real voice.** Calls are text between two Claude conversations. I kept the boundary to one
  function (`phone.call`) so it can be swapped for a voice provider, but IVRs, hold music,
  voicemail and inbound callbacks aren't modelled.
- **Real fax and real data.** The office "faxes" by saying so; receipt is verified on the next
  supplier call. I don't look up Medicare's published price for K0001 (the DMEPOS fee schedule),
  so Mira can't give Eleanor an estimate. That's the single change that would help her most. I
  don't check supplier enrollment (PECOS) either; the directory is taken as given.
- **Rental vs. purchase.** Manual wheelchairs can be capped-rental items. I treat delivery as
  one event and don't track monthly assignment.
- **Production plumbing.** No auth, no database, one process-wide lock, one case. No business
  hours, which was deliberate. No measurement of cost per case.
- **Retries I chose not to add.** Suppliers who don't answer during screening aren't called
  back, because others are left. "Unclear" supplier answers move on rather than escalate.

## What's next

**With one more day: measure it.** Build an evaluation harness that runs many cases per
scenario and reports how often a case completes, how often escalations were warranted, how
accurately calls are read (against a hand-labelled set of transcripts), and the token cost per
case. Add more scenarios (the doctor refuses, the wrong chair is delivered, no supplier in
range). This comes first because every prompt change I made was checked against a handful of
runs; without a harness, the next change is a guess.

**With two weeks:**
1. **Real calls.** A telephony and voice-agent layer behind `phone.call`, with IVR handling,
   voicemail, and inbound calls, since suppliers will call back.
2. **Real data and integrations.** The DMEPOS fee schedule for cost estimates, a PECOS
   enrollment check, and e-fax with delivery receipts.
3. **Run it for many patients.** Postgres with a lock per case, a worker queue instead of an
   in-process loop, and an advocate console across cases with ages and service-level targets.
4. **The compliance groundwork.** A BAA with each vendor, an audit log, and PHI handling. The
   timeline is already a natural audit trail.

Why that order: measure before building more. Voice is the biggest gap between this and
reality. Integrations replace the places where I had to assume or mock. Scale only matters once
the loop is right for one patient.
