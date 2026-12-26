"""Stop the work at every step, start it again, and check for a second refund or a second reply."""

import pytest

from desk import db, graph, prompts, worker
from tests.conftest import Ticket, refunds


class Crash(BaseException):
    """Like a power cut: normal error handling must not catch it."""


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("crash_at", range(1, 18))  # this refund takes 17 steps
def test_crash_at_any_node(monkeypatch, crash_at, when):
    ran = 0

    def crashing(node):
        def run(state):
            nonlocal ran
            ran += 1
            if ran == crash_at and when == "before":
                raise Crash
            result = node(state)
            if ran == crash_at and when == "after":  # the work is done, but not saved
                raise Crash
            return result

        run.__annotations__ = node.__annotations__
        return run

    names = ["recall", "supervisor", "specialist", "guard", "tools", "reply", "memorize"]
    for name in names:
        monkeypatch.setattr(graph, name, crashing(getattr(graph, name)))
    worker.agents.cache_clear()

    ticket = Ticket("asha", "Order 1002 arrived broken, refund please", start=False)
    with pytest.raises(Crash):
        ticket.work()
    worker.agents.cache_clear()  # a new worker process
    ticket.work()

    assert refunds() == [{"order_id": "1002", "amount_paise": 129900, "approved_by": None}]
    assert len(ticket.replies) == 1
    assert ticket.status == "answered"


def test_crash_while_a_decision_is_carried_out(monkeypatch):
    ticket = Ticket("asha", "Order 1003 is faulty, refund please")
    assert ticket.approval
    db.decide_approval(ticket.approval["id"], True, "Meera", "")
    original = graph.tools

    def pay_then_crash(state):
        original(state)
        raise Crash

    monkeypatch.setattr(graph, "tools", pay_then_crash)
    worker.agents.cache_clear()
    with pytest.raises(Crash):
        ticket.work()
    monkeypatch.setattr(graph, "tools", original)
    worker.agents.cache_clear()
    ticket.work()
    assert refunds() == [{"order_id": "1003", "amount_paise": 899900, "approved_by": "Meera"}]
    assert ticket.status == "answered"


def test_gives_up_after_three_failures(monkeypatch):
    def broken(_):
        raise RuntimeError("model is down")

    monkeypatch.setattr(graph, "model_with", broken)
    ticket = Ticket("asha", "hello", start=False)
    for failures in range(3):
        try:
            worker.handle.run(ticket.id, failures)
        except Exception as error:
            assert failures < 2, error
    assert ticket.status == "needs_human"
    assert ticket.replies == [prompts.HANDOVER]


def test_old_work_is_dropped_after_a_person_answered(monkeypatch):
    def broken(_):
        raise RuntimeError("model is down")

    with monkeypatch.context() as patch:
        patch.setattr(graph, "model_with", broken)
        ticket = Ticket("asha", "Refund order 1002, broken", start=False)
        with pytest.raises(RuntimeError):
            ticket.work()
    db.set_status(ticket.id, "needs_human")
    db.add_staff_message(ticket.id, "I have sorted this out for you.")
    ticket.say("Do you deliver to Nepal?")
    assert refunds() == []
    assert "Nepal" in ticket.replies[0]


def test_rescue_finds_forgotten_tickets(monkeypatch):
    ticket = Ticket("asha", "hello", start=False)
    called = []
    monkeypatch.setattr(worker.handle, "delay", called.append)
    worker.rescue()
    assert called == []  # too new, a worker may be busy with it
    db.run("UPDATE tickets SET updated_at = now() - interval '5 minutes'")
    worker.rescue()
    assert called == [ticket.id]


def test_waiting_message_survives_a_crash_after_the_first_answer(monkeypatch):
    ticket = Ticket("asha", "Where is order 1001?", start=False)
    # The second message arrives before the first answer is saved, then the worker dies.
    save = db.save_reply

    def save_late(*args):
        db.add_customer_message(ticket.id, "Do you deliver to Nepal?")
        save(*args)
        raise Crash

    monkeypatch.setattr(db, "save_reply", save_late)
    with pytest.raises(Crash):
        ticket.work()
    assert ticket.status == "working"  # so rescue will find it


def test_answer_is_never_replaced():
    ticket = Ticket("asha", "hello", start=False)
    message = db.row("SELECT id FROM messages")["id"]
    db.save_reply(ticket.id, message, "first", "answered")
    db.save_reply(ticket.id, message, "second", "answered")
    assert ticket.replies == ["first"]


def test_decision_sets_the_ticket_moving():
    ticket = Ticket("asha", "Order 1003 is faulty, refund please")
    db.decide_approval(ticket.approval["id"], True, "Meera", "")
    assert ticket.status == "working"


def test_job_comes_back_when_the_ticket_is_busy(monkeypatch):
    class Again(Exception):
        pass

    ticket = Ticket("asha", "hello", start=False)
    monkeypatch.setattr(worker.handle, "retry", lambda **_: Again())
    with db.ticket_lock(ticket.id), pytest.raises(Again):
        worker.handle.run(ticket.id)
