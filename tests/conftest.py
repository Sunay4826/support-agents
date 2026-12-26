"""Tests use a real PostgreSQL. ChromaDB runs in memory and the scripted model plays the agents."""

import os

os.environ.update(
    DATABASE_URL=os.environ.get("TEST_DATABASE_URL", "postgresql://desk:desk@localhost/desk_test"),
    EMBEDDINGS="words",
    DEMO_DELAY_SECONDS="0",
    OPENAI_API_KEY="",
    ANTHROPIC_API_KEY="",
)

import chromadb
import pytest

from desk import db, knowledge, setup, worker

TABLES = "customers, orders, refunds, tickets, messages, approvals, events, memories"
CHECKPOINTS = "checkpoints, checkpoint_blobs, checkpoint_writes"


@pytest.fixture(autouse=True)
def fresh_desk(monkeypatch):
    memory = chromadb.EphemeralClient()
    monkeypatch.setattr(knowledge, "client", lambda: memory)
    setup.create()
    db.run(f"TRUNCATE {TABLES}, {CHECKPOINTS} RESTART IDENTITY CASCADE")
    for collection in memory.list_collections():
        memory.delete_collection(collection.name)
    setup.create()


class Ticket:
    """A ticket and short ways to act on it, without the queue in between."""

    def __init__(self, customer: str, body: str, start: bool = True):
        self.id = db.create_ticket(customer, body)
        if start:
            self.work()

    def work(self) -> bool:
        return worker.work_on(self.id)

    def say(self, body: str) -> None:
        db.add_customer_message(self.id, body)
        self.work()

    def decide(self, approved: bool, note: str = "") -> None:
        assert self.approval
        assert db.decide_approval(self.approval["id"], approved, "Meera", note)
        self.work()

    @property
    def approval(self) -> db.Row | None:
        return db.row(
            "SELECT * FROM approvals WHERE ticket_id = %s ORDER BY id DESC LIMIT 1", self.id
        )

    @property
    def status(self) -> str:
        found = db.row("SELECT status FROM tickets WHERE id = %s", self.id)
        assert found
        return str(found["status"])

    @property
    def replies(self) -> list[str]:
        found = db.rows(
            "SELECT body FROM messages WHERE ticket_id = %s AND author = 'agent' ORDER BY id",
            self.id,
        )
        return [m["body"] for m in found]

    def events(self, kind: str) -> list[str]:
        found = db.rows(
            "SELECT detail FROM events WHERE ticket_id = %s AND kind = %s ORDER BY id",
            *(self.id, kind),
        )
        return [e["detail"] for e in found]


def refunds() -> list[db.Row]:
    return db.rows("SELECT order_id, amount_paise, approved_by FROM refunds ORDER BY id")
