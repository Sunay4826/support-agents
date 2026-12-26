"""Background work. The API puts a ticket number on a queue; a worker here moves it forward.

A job says only "look at ticket 7". What to do comes from the database, so a job that arrives
twice, late, or after a crash is harmless.
"""

import logging
from functools import cache
from typing import Any

from celery import Celery, Task
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command

from desk import db, prompts
from desk.graph import State, build_graph, new_state
from desk.settings import settings

log = logging.getLogger(__name__)

app = Celery("desk", broker=settings.redis_url)
app.conf.update(
    task_acks_late=True,  # remove a job from the queue only after it is finished
    task_reject_on_worker_lost=True,  # and put it back if the process doing it is killed
    worker_prefetch_multiplier=1,  # take one job at a time, because each may take a minute
    task_ignore_result=True,
    broker_connection_retry_on_startup=True,
    beat_schedule={"rescue": {"task": "desk.rescue", "schedule": 30}},
)

MAX_FAILURES = 3  # with waits of 10 and 20 seconds between them


@app.task(name="desk.handle", bind=True, max_retries=None)
def handle(self: "Task[Any, Any]", ticket_id: int, failures: int = 0) -> None:
    try:
        finished = work_on(ticket_id)
    except Exception as error:
        log.exception("ticket %s failed", ticket_id)
        if failures + 1 >= MAX_FAILURES:
            db.log_event(ticket_id, "desk", "failed", repr(error))
            db.hand_over(ticket_id, prompts.HANDOVER)
            return
        # Everything up to the failed step is saved, so the next try continues from there.
        raise self.retry(args=(ticket_id, failures + 1), countdown=10 * 2**failures) from error
    if not finished:
        # Another worker has this ticket. It may miss what we were called for, so look again.
        raise self.retry(args=(ticket_id, failures), countdown=2)


@app.task(name="desk.rescue")
def rescue() -> None:
    """Find tickets that stopped moving, because a whole machine died or Redis lost a job."""
    stuck = db.rows(
        "UPDATE tickets SET updated_at = now() WHERE status = 'working' "
        "AND updated_at < now() - interval '1 minute' RETURNING id"
    )
    for ticket in stuck:
        handle.delay(ticket["id"])


def work_on(ticket_id: int) -> bool:
    """Do everything that can be done now. False means another worker is busy with this ticket."""
    with db.ticket_lock(ticket_id) as locked:
        if not locked:
            return False
        while _next_step(ticket_id):
            pass
        return True


def _next_step(ticket_id: int) -> bool:
    """Look at where the ticket stands and do one thing. False when there is nothing to do."""
    ticket = db.row("SELECT * FROM tickets WHERE id = %s", ticket_id)
    if ticket is None or ticket["status"] == "needs_human":
        return False

    graph = agents()
    config: RunnableConfig = {
        "configurable": {"thread_id": str(ticket_id)},  # one saved state per ticket
        "recursion_limit": 100,  # nodes per run; 12 AI calls need at most about 40
    }
    saved = graph.get_state(config)
    messages = db.rows("SELECT * FROM messages WHERE ticket_id = %s ORDER BY id", ticket_id)
    current = saved.values.get("message_id", 0)
    staff_answered = max((m["id"] for m in messages if m["author"] == "staff"), default=0)

    # 1. Unfinished work, unless a person has answered in the meantime.
    if saved.next and staff_answered < current:
        if not saved.interrupts:
            graph.invoke(None, config, durability="sync")  # continue after a crash
            return True
        pause = saved.interrupts[0]
        approval = db.save_approval(ticket_id, pause.id, pause.value)
        if approval["approved"] is None:
            return False
        decision = {
            "approved": approval["approved"],
            "by": approval["decided_by"],
            "note": approval["note"],
        }
        graph.invoke(Command(resume=decision), config, durability="sync")
        return True

    # 2. New messages from the customer.
    done = max(current, staff_answered)
    new = [m for m in messages if m["author"] == "customer" and m["id"] > done]
    if not new:
        return False
    # Everything not answered yet is one question. "Refund order 1002" and "hello?" belong together.
    conversation = [{"author": m["author"], "body": m["body"]} for m in messages if m not in new]
    conversation.append({"author": "customer", "body": "\n".join(m["body"] for m in new)})
    graph.invoke(new_state(ticket, new[-1]["id"], conversation), config, durability="sync")
    return True


@cache
def agents() -> CompiledStateGraph[State]:
    return build_graph(PostgresSaver(db.pool()))
