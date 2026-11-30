"""
Backend for the DME coordination prototype.

This file is just the HTTP layer. The real pieces live in their own files:

    case.py   -> the Case: everything we know about a patient's request,
                 its timeline of what has happened, and its simulated clock
    engine.py -> runs a case's tasks as they come due; this is what moves
                 a case forward on its own
    phone.py  -> places a phone call and returns the transcript
    world.py  -> MOCK: the people on the other end of the phone
    llm.py    -> the only file that talks to Claude

Endpoints:

    GET  /api/health             -> is the server up?
    GET  /api/models             -> which Claude models can the frontend pick from?
    POST /api/ask                -> send a prompt to Claude, get the reply back
    GET  /api/cases/{id}         -> the current state of a case
    POST /api/cases/{id}/reset   -> put a case back to its starting state
    POST /api/cases/{id}/notes   -> a care advocate adds a note to the case's timeline
    POST /api/cases/{id}/advance -> move the case's clock forward, running any tasks that come due

Run it with:  uv run fastapi dev main.py
"""

from datetime import timedelta

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

import engine
import llm
from case import Case, eleanor_case, load_case, save_case

app = FastAPI(title="DME Coordinator")


# ---------------------------------------------------------------------------
# HTTP endpoints
# ---------------------------------------------------------------------------


class AskRequest(BaseModel):
    prompt: str
    model: str = llm.DEFAULT_MODEL


class AskResponse(BaseModel):
    reply: str
    model: str


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


@app.get("/api/models")
def models() -> dict:
    return {
        "default": llm.DEFAULT_MODEL,
        "models": [{"id": id, "name": name} for id, name in llm.MODELS.items()],
    }


@app.post("/api/ask")
def ask(request: AskRequest) -> AskResponse:
    if request.model not in llm.MODELS:
        raise HTTPException(400, f"Unknown model: {request.model}")
    try:
        reply = llm.reply([{"role": "user", "content": request.prompt}], model=request.model)
    except RuntimeError as error:
        reply = f"({error}.)"
    return AskResponse(reply=reply, model=request.model)


def open_eleanor_case() -> Case:
    """Start Eleanor's case from intake and do whatever is due right away."""
    case = eleanor_case()
    engine.run_until(case, case.now)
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
    return find_case(case_id)


@app.post("/api/cases/{case_id}/reset")
def reset_case(case_id: str) -> Case:
    if case_id != "eleanor":
        raise HTTPException(404, f"No case named {case_id}")
    return open_eleanor_case()


@app.post("/api/cases/{case_id}/notes")
def add_note(case_id: str, request: NoteRequest) -> Case:
    text = request.text.strip()
    if not text:
        raise HTTPException(400, "Note is empty")
    case = find_case(case_id)
    case.log("advocate", text)
    save_case(case)
    return case


class AdvanceRequest(BaseModel):
    hours: int = Field(gt=0, le=24 * 14)  # up to two weeks at a time


@app.post("/api/cases/{case_id}/advance")
def advance(case_id: str, request: AdvanceRequest) -> Case:
    case = find_case(case_id)
    engine.run_until(case, case.now + timedelta(hours=request.hours))
    save_case(case)
    return case
