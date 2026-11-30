# DME Back-End Coordination: Writeup

## What I built

The whole loop, end to end. The system chases Dr. Chen's office for the written order (and
catches a wrong billing code on it), calls suppliers until two can serve Eleanor, explains the
plan and her cost to her, books a supplier, gets the order faxed and confirmed, switches to the
backup when that supplier goes silent, updates Eleanor, and confirms delivery. On the take-home's
case it reaches **"Case complete"** in 8 simulated days: 12 steps, 20 calls, about 3.5 minutes on
Haiku 5.5, **with no human involved**. All five failure modes from the take-home happen on
purpose, and the system recovers from each. A second scenario (Eleanor misses three calls) shows
the other path: it escalates, an advocate resolves it, and the system picks back up.

## Sequencing

First I built what everything else would stand on, one small, readable piece at a time:
- **the Case**: everything we know, one JSON-backed object;
- **an append-only timeline**: every entry tagged `system`, `ai` or `advocate`;
- **a simulated clock**: every failure mode is about time passing, so it had to come before any
  timers;
- **the engine**: tasks with due times, where running one can schedule the next.

Then the critical path set the order. Medicare pays nothing without a signed order, so **the
order chase** came first (the first real calls, then Claude reading them into a fixed schema).
Next came **suppliers** (where most failure modes live), then **the patient call** (once there's a
plan to tell her). After that: the **billing-code check**, the **escalation inbox**, the
**handoff**, **delivery**, then **tests** and **demo tooling**. Before each step I asked: what is
the case stuck on right now, and which failure mode does this step cover?

## Technology and architecture

**Python, FastAPI and the Anthropic SDK** on the backend: what I'd use in production, and it keeps
the interesting code small. **React, Vite and Tailwind** for one page. **One JSON file per case.**

The pipeline is a loop over tasks. `engine.run_until(case, time)` takes the earliest task due,
moves the case's clock to its due time, and runs its handler. Every handler has the same shape:

1. **Talk.** `phone.call(persona, goal, facts)`: Claude plays **Mira**, our caller, who always
   says she's an automated assistant with an independent care team. Claude also plays whoever
   answers, using a persona from `world.py` with behaviour Mira can't see.
2. **Read.** `llm.extract(Schema, instructions, transcript)`: structured outputs fill in a Pydantic
   schema, e.g. `order: signed | waiting_for_signature | nothing_on_file | refused | unclear`,
   plus the billing code read back. The summary field comes first, so labels follow from the
   facts, and "unclear" is always allowed.
3. **Decide.** Plain `if/elif`: update the case, schedule the next task, or escalate.

**Where AI sits, and where I kept it out.** Claude talks and reads, only through `llm.py`. It never
decides what happens next or when. It never judges the billing code: that's a string comparison,
and it runs even if Claude's label disagrees. It never decides whether a supplier qualifies (all
four answers must be "yes") or whether to escalate. It never does the money: code works out
Eleanor's share from Medicare's approved amount and her remaining deductible, and Mira may quote
only those figures. Those are the decisions where a wrong answer costs Eleanor money or time, so
they're plain code, covered by **47 tests that stub Claude out and run offline in under a second**.

**And code checks Claude's work** (`checks.py`). A billing code, fax number or date Claude reads
off a call is used only if it was actually said on that call; otherwise it's treated as not given,
and the usual retry or escalation takes over. The fax check matters most: her order and Medicare
number go to that number. After every call, any dollar figure Mira said that isn't in her facts
goes to an advocate, because a wrong amount is how "confused about what she owes" starts.

**Escalation is explicit and rare.** Each trigger is one named `case.escalate(...)` line, for
example: the order is refused or unreadable, five office calls without a usable order, no
supplier can serve her even after calling back the ones that didn't answer, three missed calls
to Eleanor, or she's unsure about cost. Most triggers
carry a retry the system runs once the advocate resolves the item. Recoverable problems never
escalate: out of stock, "we never got it", a wrong code, a supplier going silent (which also gets
a cancellation, by phone or in writing, so she isn't sent or billed for two chairs).

**Privacy:** each party gets the minimum it needs. Suppliers being screened hear only her ZIP
code; her address, date of birth and Medicare number go only to the supplier she chose.

**What running it taught me:** most of the real bugs were found by *reading transcripts*, not by
errors:
- Mira claimed to be calling from Eleanor's doctor's office.
- She told Eleanor to call the supplier herself to reschedule. Now the system does it for her.
- The office and suppliers wanted her date of birth and proof she'd authorized us. Those became
  labelled intake assumptions.
- Claude-played counterparties also improvise obstacles when their scripts are vague. Each time,
  the system escalated rather than guessed.
- The mock itself can cheat. At first it was scripted by call number, so the office "corrected"
  the order whether or not we'd asked. Now each persona answers from what was said on earlier
  calls, so a mistake our side misses stays in the world. Otherwise a green demo proves nothing.

## The cut list

- **Real voice.** Calls are text between two Claude conversations. The boundary is one function
  (`phone.call`), but phone menus, voicemail and inbound callbacks aren't modelled.
- **Real fax and data.** "Faxing" is the office saying so, and receipt is verified on the next
  supplier call. Our cancellation fax is a stub with no delivery receipt. Medicare's approved amount for K0001 and Eleanor's remaining deductible are
  made-up numbers standing in for the fee schedule and Medicare's eligibility check, though the
  arithmetic on them is real. There's no supplier-enrollment check: the directory is taken as given.
- **Rental vs. purchase.** Manual wheelchairs can be rented month by month (capped rental). I
  treat delivery as a single event.
- **Production plumbing.** No auth, no database, one process-wide lock, one case, no business
  hours, and no measurement of cost per case.

## What's next

**With one more day: measure it.** An evaluation harness that runs many cases per scenario and
reports how often cases complete, how often escalations were warranted, how accurately calls are
read (against hand-labelled transcripts), and the cost per case. I'd also add scenarios: the doctor
refuses, the wrong chair arrives, no supplier is in range. This comes first because I checked
every prompt change on a handful of runs. Without a harness, the next change is a guess.

**With two weeks:**
1. **Real calls**: a telephony and voice-agent layer behind `phone.call`, including phone menus,
   voicemail and inbound calls.
2. **Real data and integrations**: the real fee schedule and eligibility check behind the cost
   estimate, an enrollment check, and e-fax with delivery receipts.
3. **Many patients**: Postgres with a lock per case, a worker queue, and an advocate console
   across cases.
4. **Compliance groundwork**: agreements with each vendor that handles patient data, an audit
   log (the timeline is most of one already), and rules for handling patient data.

**Why that order:** measure before building more; voice is the biggest gap from reality;
integrations replace what I had to mock; scale only matters once the loop works for one patient.
