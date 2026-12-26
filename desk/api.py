"""The web API. It saves what people send, puts work on the queue, and answers at once."""

import logging
import secrets
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from kombu.exceptions import OperationalError
from pydantic import AfterValidator, BaseModel, Field, StringConstraints

from desk import db, knowledge
from desk.settings import settings
from desk.worker import handle

log = logging.getLogger(__name__)
bearer = HTTPBearer()
WEBSITE = Path(__file__).parent.parent / "web" / "dist"


def check_token(given: Annotated[HTTPAuthorizationCredentials, Depends(bearer)]) -> None:
    if not secrets.compare_digest(given.credentials.encode(), settings.api_token.encode()):
        raise HTTPException(401, "Wrong token.")


app = FastAPI(title="Support agents")
api = FastAPI(title="Support agents API", dependencies=[Depends(check_token)])
app.mount("/api", api)


def _no_nul(text: str) -> str:
    if "\0" in text:
        raise ValueError("PostgreSQL cannot store the NUL character.")
    return text


Clean = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1), AfterValidator(_no_nul)
]
Text = Annotated[Clean, Field(max_length=4000)]
Name = Annotated[Clean, Field(max_length=100)]


class NewTicket(BaseModel):
    customer_id: Name
    body: Text


class NewMessage(BaseModel):
    body: Text


class Decision(BaseModel):
    approved: bool
    by: Name
    note: Annotated[str, Field(max_length=1000)] = ""


@api.exception_handler(RequestValidationError)
async def on_invalid_input(_: Request, error: RequestValidationError) -> JSONResponse:
    """One readable sentence. The default also repeats the input, which fails for broken text."""
    first = error.errors()[0]
    return JSONResponse({"detail": f"{first['loc'][-1]}: {first['msg']}"}, 422)


def start_work(ticket_id: int) -> None:
    """If the queue is down, the message is still saved and the rescue job picks it up later."""
    try:
        handle.apply_async((ticket_id,), retry=False)
    except OperationalError as error:
        log.error("queue is down, ticket %s waits for rescue: %r", ticket_id, error)


def find_ticket(ticket_id: int) -> db.Row:
    ticket = db.row(
        "SELECT t.*, c.name AS customer FROM tickets t JOIN customers c ON c.id = t.customer_id "
        "WHERE t.id = %s",
        ticket_id,
    )
    if ticket is None:
        raise HTTPException(404, "No such ticket.")
    return ticket


@api.get("/customers")
def customers() -> list[db.Row]:
    return db.rows("SELECT * FROM customers ORDER BY name")


@api.get("/tickets")
def tickets() -> list[db.Row]:
    return db.rows(
        "SELECT t.id, t.status, t.updated_at, c.name AS customer, "
        "(SELECT body FROM messages WHERE ticket_id = t.id ORDER BY id LIMIT 1) AS subject "
        "FROM tickets t JOIN customers c ON c.id = t.customer_id ORDER BY t.id DESC LIMIT 100"
    )


@api.post("/tickets", status_code=202)
def create_ticket(new: NewTicket) -> dict[str, int]:
    if db.row("SELECT 1 FROM customers WHERE id = %s", new.customer_id) is None:
        raise HTTPException(404, "No such customer.")
    ticket_id = db.create_ticket(new.customer_id, new.body)
    start_work(ticket_id)
    return {"id": ticket_id}


@api.get("/tickets/{ticket_id}")
def ticket(ticket_id: int) -> dict[str, Any]:
    return find_ticket(ticket_id) | {
        "messages": db.rows("SELECT * FROM messages WHERE ticket_id = %s ORDER BY id", ticket_id),
        "events": db.rows("SELECT * FROM events WHERE ticket_id = %s ORDER BY id", ticket_id),
        "approvals": db.rows("SELECT * FROM approvals WHERE ticket_id = %s ORDER BY id", ticket_id),
    }


@api.post("/tickets/{ticket_id}/messages", status_code=202)
def customer_message(ticket_id: int, new: NewMessage) -> None:
    find_ticket(ticket_id)
    db.add_customer_message(ticket_id, new.body)
    start_work(ticket_id)


@api.post("/tickets/{ticket_id}/staff-reply", status_code=201)
def staff_reply(ticket_id: int, new: NewMessage) -> None:
    find_ticket(ticket_id)
    if not db.add_staff_message(ticket_id, new.body):
        raise HTTPException(409, "This ticket is not waiting for a person.")


@api.post("/approvals/{approval_id}", status_code=202)
def decide(approval_id: int, decision: Decision) -> None:
    ticket_id = db.decide_approval(approval_id, decision.approved, decision.by, decision.note)
    if ticket_id is None:
        raise HTTPException(409, "This was already decided, or does not exist.")
    kind = "approved" if decision.approved else "refused"
    db.log_event(ticket_id, decision.by, kind, decision.note)
    start_work(ticket_id)


@api.get("/customers/{customer_id}/memories")
def memories(customer_id: Name) -> list[db.Row]:
    return db.rows("SELECT * FROM memories WHERE customer_id = %s ORDER BY id", customer_id)


@api.delete("/customers/{customer_id}/memories", status_code=204)
def forget(customer_id: Name) -> None:
    knowledge.forget(customer_id)


@app.get("/healthz")
def alive() -> dict[str, str]:
    return {"status": "ok"}


if WEBSITE.exists():
    app.mount("/", StaticFiles(directory=WEBSITE, html=True))
