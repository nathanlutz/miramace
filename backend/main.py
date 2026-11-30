"""
Backend for the DME coordination prototype.

This file is just the HTTP layer. The real pieces live in their own files:

    case.py   -> the Case: everything we know about a patient's request,
                 its timeline of what has happened, and its simulated clock
    engine.py -> runs a case's tasks as they come due; this is what moves
                 a case forward on its own
    readers.py -> what Claude fills in after each call (schemas + instructions)
    phone.py  -> places a phone call and returns the transcript
    world.py  -> MOCK: the people on the other end of the phone
    llm.py    -> the only file that talks to Claude

Endpoints:

    GET  /api/health             -> is the server up?
    GET  /api/models             -> the Claude models to pick from, and which one is in use
    PUT  /api/model              -> switch the model every Claude call uses
    GET  /api/cases/{id}         -> the current state of a case
    POST /api/cases/{id}/reset   -> put a case back to its starting state (optionally: which demo scenario)
    POST /api/cases/{id}/notes   -> a care advocate adds a note to the case's timeline
    POST /api/cases/{id}/advance -> move the case's clock forward, running any tasks that come due
    POST /api/cases/{id}/step    -> skip ahead to the next task and run it (the UI's "Run until done")
    POST /api/cases/{id}/escalations/{n}/resolve -> a care advocate resolves an escalation

Run it with:  uv run fastapi dev main.py
"""

import threading
from datetime import timedelta

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

import engine
import llm
from case import Case, Scenario, eleanor_case, load_case, save_case

app = FastAPI(title="DME Coordinator")


# ---------------------------------------------------------------------------
# HTTP endpoints
# ---------------------------------------------------------------------------


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


@app.get("/api/models")
def models() -> dict:
    return {
        "current": llm.current_model,
        "models": [{"id": id, "name": name} for id, name in llm.MODELS.items()],
    }


class ModelRequest(BaseModel):
    model: str


@app.put("/api/model")
def set_model(request: ModelRequest) -> dict:
    try:
        llm.set_model(request.model)
    except ValueError as error:
        raise HTTPException(400, str(error))
    return {"current": llm.current_model}


# Endpoints that change a case can take several seconds (they make phone calls).
# This lock makes them take turns, so two requests never edit a case at once and
# overwrite each other's work. One lock for everything is plenty for a prototype.
case_lock = threading.Lock()


def open_eleanor_case(scenario: Scenario = "as_written") -> Case:
    """Start Eleanor's case from intake. Nothing runs until time moves forward."""
    case = eleanor_case(scenario)
    save_case(case)
    return case


def find_case(case_id: str) -> Case:
    """Load a case, or 404. Eleanor's case is created from intake on first use."""
    case = load_case(case_id)
    if case is None:
        if case_id != "eleanor":
            raise HTTPException(404, f"No case named {case_id}")
        case = open_eleanor_case()
    return case


class NoteRequest(BaseModel):
    text: str


@app.get("/api/cases/{case_id}")
def get_case(case_id: str) -> Case:
    with case_lock:
        return find_case(case_id)


class ResetRequest(BaseModel):
    scenario: Scenario = "as_written"


@app.post("/api/cases/{case_id}/reset")
def reset_case(case_id: str, request: ResetRequest | None = None) -> Case:
    if case_id != "eleanor":
        raise HTTPException(404, f"No case named {case_id}")
    with case_lock:
        return open_eleanor_case(request.scenario if request else "as_written")


@app.post("/api/cases/{case_id}/notes")
def add_note(case_id: str, request: NoteRequest) -> Case:
    text = request.text.strip()
    if not text:
        raise HTTPException(400, "Note is empty")
    with case_lock:
        case = find_case(case_id)
        case.log("advocate", text)
        save_case(case)
        return case


class AdvanceRequest(BaseModel):
    hours: int = Field(gt=0, le=24 * 14)  # up to two weeks at a time


@app.post("/api/cases/{case_id}/advance")
def advance(case_id: str, request: AdvanceRequest) -> Case:
    with case_lock:
        case = find_case(case_id)
        engine.run_until(case, case.now + timedelta(hours=request.hours))
        save_case(case)
        return case


class ResolveRequest(BaseModel):
    note: str


@app.post("/api/cases/{case_id}/escalations/{index}/resolve")
def resolve_escalation(case_id: str, index: int, request: ResolveRequest) -> Case:
    note = request.note.strip()
    if not note:
        raise HTTPException(400, "Add a note saying what you did")
    with case_lock:
        case = find_case(case_id)
        if not 0 <= index < len(case.escalations):
            raise HTTPException(404, f"No escalation #{index}")
        try:
            case.resolve_escalation(index, note)
        except ValueError as error:
            raise HTTPException(400, str(error))
        save_case(case)
        return case


@app.post("/api/cases/{case_id}/step")
def step(case_id: str) -> Case:
    with case_lock:
        case = find_case(case_id)
        engine.step(case)
        save_case(case)
        return case
