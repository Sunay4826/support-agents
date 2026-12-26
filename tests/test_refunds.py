from concurrent.futures import ThreadPoolExecutor

import pytest

from desk import db
from desk.refunds import RefundError, approval_reason, refund
from desk.tools import Context, get_order, list_orders, refund_order, run_tool, why_approval
from tests.conftest import refunds


def call(**arguments):
    return {"name": "refund_order", "args": arguments, "id": "1", "type": "tool_call"}


def test_same_key_pays_once():
    for _ in range(3):
        refund("asha", "1002", 50000, "broken", "key", None)
    assert len(refunds()) == 1


def test_two_refunds_at_the_same_time_cannot_pass_the_limit_together():
    db.run("INSERT INTO orders VALUES ('1004', 'asha', 'Mug', 150000, 'delivered', now())")

    def pay(order: str) -> str:
        try:
            return refund("asha", order, 120000, "broken", order, None)
        except RefundError as error:
            return str(error)

    with ThreadPoolExecutor() as threads:
        results = list(threads.map(pay, ["1002", "1004"]))
    assert len(refunds()) == 1
    assert any("needs a manager's approval" in r for r in results)


@pytest.mark.parametrize(
    ("order", "amount", "message"),
    [
        ("1001", 100, "not delivered"),
        ("1002", 129901, "left to refund"),
        ("1002", 0, "left to refund"),
        ("1002", -5, "left to refund"),
        ("2001", 100, "no order"),
    ],
)
def test_impossible_refunds(order, amount, message):
    with pytest.raises(RefundError, match=message):
        refund("asha", order, amount, "x", "key", "Meera")


def test_old_orders_need_approval():
    why = why_approval(call(order_id="2001", amount_rupees=100, reason="x"), Context("rohan"))
    assert why and "60 days ago" in why


@pytest.mark.parametrize("amount", ["lots", None, float("nan"), float("inf"), 1e307])
def test_broken_arguments_become_text_for_the_agent(amount):
    request = call(order_id="1002", amount_rupees=amount, reason="x")
    assert why_approval(request, Context("asha")) is None
    assert run_tool(request, [refund_order], Context("asha", key="k")).status == "error"
    assert refunds() == []


def test_model_cannot_choose_the_customer():
    request = {"name": "get_order", "id": "1", "type": "tool_call"}
    request["args"] = {"order_id": "1003", "context": {"customer_id": "asha"}}
    assert "no order" in run_tool(request, [get_order], Context("rohan")).text
    assert "context" not in list_orders.tool_call_schema.model_json_schema()["properties"]


def test_exact_edges_of_the_rules():
    db.run("INSERT INTO orders VALUES ('1005', 'asha', 'Bag', 900000, 'delivered', now())")
    assert approval_reason("asha", "1005", 200000) is None
    assert approval_reason("asha", "1005", 200001)

    for days, needs_person in ((30, False), (31, True)):
        db.run("UPDATE orders SET delivered_at = now() - make_interval(days => %s)", days)
        assert bool(approval_reason("asha", "1005", 100)) is needs_person


def test_refunds_older_than_30_days_do_not_count():
    refund("asha", "1003", 899900, "x", "key", "Meera")
    assert approval_reason("asha", "1002", 100)
    db.run("UPDATE refunds SET created_at = now() - interval '31 days'")
    assert approval_reason("asha", "1002", 100) is None


def test_text_the_database_cannot_store():
    request = call(order_id="10\0", amount_rupees=5, reason="x")
    assert why_approval(request, Context("asha")) is None
    assert run_tool(request, [refund_order], Context("asha", key="k")).status == "error"
