"""Everything we read from and write to PostgreSQL."""

from collections.abc import Iterator
from contextlib import contextmanager
from functools import cache
from typing import Any

from psycopg import Connection
from psycopg.rows import DictRow, dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from desk.settings import settings

Row = dict[str, Any]
Pool = ConnectionPool[Connection[DictRow]]


@cache
def pool() -> Pool:
    """One pool per process, opened on first use. Celery's worker processes must not share one."""
    return ConnectionPool(
        settings.database_url,
        min_size=1,
        max_size=10,
        open=True,
        check=ConnectionPool.check_connection,
        kwargs={"autocommit": True, "row_factory": dict_row},
    )


def rows(sql: str, *args: Any) -> list[Row]:
    with pool().connection() as conn:
        return conn.execute(sql, args).fetchall()


def row(sql: str, *args: Any) -> Row | None:
    with pool().connection() as conn:
        return conn.execute(sql, args).fetchone()


def run(sql: str, *args: Any) -> None:
    with pool().connection() as conn:
        conn.execute(sql, args)


@contextmanager
def ticket_lock(ticket_id: int) -> Iterator[bool]:
    """Let only one worker handle a ticket. PostgreSQL drops the lock if the worker dies."""
    with pool().connection() as conn:
        result = conn.execute("SELECT pg_try_advisory_lock(%s) AS locked", (ticket_id,)).fetchone()
        locked = bool(result and result["locked"])
        try:
            yield locked
        finally:
            if locked:
                conn.execute("SELECT pg_advisory_unlock(%s)", (ticket_id,))


def _lock_ticket(conn: Connection[DictRow], ticket_id: int) -> None:
    """Until this transaction ends, others who want to change this ticket have to wait."""
    conn.execute("SELECT 1 FROM tickets WHERE id = %s FOR UPDATE", (ticket_id,))


def create_ticket(customer_id: str, body: str) -> int:
    with pool().connection() as conn, conn.transaction():
        ticket = conn.execute(
            "INSERT INTO tickets (customer_id) VALUES (%s) RETURNING id", (customer_id,)
        ).fetchone()
        assert ticket
        conn.execute(
            "INSERT INTO messages (ticket_id, author, body) VALUES (%s, 'customer', %s)",
            (ticket["id"], body),
        )
        return int(ticket["id"])


def add_customer_message(ticket_id: int, body: str) -> None:
    """A ticket waiting for an approval or a person keeps waiting. Otherwise agents start work."""
    with pool().connection() as conn, conn.transaction():
        _lock_ticket(conn, ticket_id)
        conn.execute(
            "INSERT INTO messages (ticket_id, author, body) VALUES (%s, 'customer', %s)",
            (ticket_id, body),
        )
        conn.execute(
            "UPDATE tickets SET status = 'working', updated_at = now() "
            "WHERE id = %s AND status = 'answered'",
            (ticket_id,),
        )


def add_staff_message(ticket_id: int, body: str) -> bool:
    """A person answers a ticket that needs one, which hands it back to the agents."""
    with pool().connection() as conn, conn.transaction():
        updated = conn.execute(
            "UPDATE tickets SET status = 'answered', updated_at = now() "
            "WHERE id = %s AND status = 'needs_human'",
            (ticket_id,),
        )
        if updated.rowcount == 0:
            return False
        conn.execute(
            "INSERT INTO messages (ticket_id, author, body) VALUES (%s, 'staff', %s)",
            (ticket_id, body),
        )
        return True


def save_reply(ticket_id: int, message_id: int, body: str, status: str) -> None:
    """Answer one customer message. Running this twice writes one answer."""
    with pool().connection() as conn, conn.transaction():
        _lock_ticket(conn, ticket_id)
        conn.execute(
            "INSERT INTO messages (ticket_id, author, body, in_reply_to) "
            "VALUES (%s, 'agent', %s, %s) ON CONFLICT (in_reply_to) DO NOTHING",
            (ticket_id, body, message_id),
        )
        newer = conn.execute(
            "SELECT 1 FROM messages WHERE ticket_id = %s AND author = 'customer' AND id > %s",
            (ticket_id, message_id),
        ).fetchone()
        if status == "answered" and newer:
            status = "working"  # another message is waiting, so rescue must still find this ticket
        set_status(ticket_id, status, conn)


def hand_over(ticket_id: int, body: str) -> None:
    """The agents failed. Tell the customer that a person will answer the newest message."""
    newest = row(
        "SELECT max(id) AS id FROM messages WHERE ticket_id = %s AND author = 'customer'", ticket_id
    )
    assert newest
    save_reply(ticket_id, newest["id"], body, "needs_human")


def set_status(ticket_id: int, status: str, conn: Connection[DictRow] | None = None) -> None:
    sql = "UPDATE tickets SET status = %s, updated_at = now() WHERE id = %s"
    if conn:
        conn.execute(sql, (status, ticket_id))
    else:
        run(sql, status, ticket_id)


def save_approval(ticket_id: int, interrupt_id: str, requests: list[Row]) -> Row:
    """Store a pause that needs a decision, or return the one we stored before."""
    with pool().connection() as conn, conn.transaction():
        conn.execute(
            "INSERT INTO approvals (ticket_id, interrupt_id, requests) VALUES (%s, %s, %s) "
            "ON CONFLICT (interrupt_id) DO NOTHING",
            (ticket_id, interrupt_id, Jsonb(requests)),
        )
        saved = conn.execute(
            "SELECT * FROM approvals WHERE interrupt_id = %s FOR UPDATE", (interrupt_id,)
        ).fetchone()
        assert saved
        if saved["approved"] is None:
            set_status(ticket_id, "waiting_for_approval", conn)
        return saved


def decide_approval(approval_id: int, approved: bool, by: str, note: str) -> int | None:
    """Record a decision. Returns the ticket id, or None if someone already decided."""
    with pool().connection() as conn, conn.transaction():
        decided = conn.execute(
            "UPDATE approvals SET approved = %s, decided_by = %s, note = %s, decided_at = now() "
            "WHERE id = %s AND approved IS NULL RETURNING ticket_id",
            (approved, by, note, approval_id),
        ).fetchone()
        if decided is None:
            return None
        set_status(decided["ticket_id"], "working", conn)
        return int(decided["ticket_id"])


def log_event(ticket_id: int, agent: str, kind: str, detail: str, tokens: int = 0) -> None:
    run(
        "INSERT INTO events (ticket_id, agent, kind, detail, tokens) VALUES (%s, %s, %s, %s, %s)",
        *(ticket_id, agent, kind, detail, tokens),
    )
