"""The rules for giving money back. They live in code, because a prompt is only a suggestion."""

from datetime import UTC, datetime

from psycopg import Connection
from psycopg.rows import DictRow

from desk.db import Row, pool
from desk.settings import settings


class RefundError(Exception):
    """The refund is not possible. The message is written for the agent to read."""


def rupees(paise: int) -> str:
    return f"₹{paise / 100:,.2f}"


def approval_reason(customer_id: str, order_id: str, amount_paise: int) -> str | None:
    """Why a person must approve this refund, or None if it may go through."""
    with pool().connection() as conn:
        order = _find_order(conn, customer_id, order_id)
        if order is None or _problem(order, amount_paise):
            return None  # do not bother a manager; refund() will tell the agent what is wrong
        return _approval_reason(conn, order, amount_paise)


def refund(
    customer_id: str,
    order_id: str,
    amount_paise: int,
    reason: str,
    key: str,
    approved_by: str | None,
) -> str:
    with pool().connection() as conn, conn.transaction():
        # Lock the customer, so two refunds at the same time cannot both fit under the limit.
        conn.execute("SELECT 1 FROM customers WHERE id = %s FOR UPDATE", (customer_id,))
        if conn.execute("SELECT 1 FROM refunds WHERE idempotency_key = %s", (key,)).fetchone():
            return f"{rupees(amount_paise)} was refunded for order {order_id}."

        order = _find_order(conn, customer_id, order_id)
        if order is None:
            raise RefundError(f"This customer has no order {order_id}.")
        if problem := _problem(order, amount_paise):
            raise RefundError(problem)
        if approved_by is None and (why := _approval_reason(conn, order, amount_paise)):
            raise RefundError(f"This needs a manager's approval. {why}")

        conn.execute(
            "INSERT INTO refunds (order_id, amount_paise, reason, approved_by, idempotency_key) "
            "VALUES (%s, %s, %s, %s, %s)",
            (order_id, amount_paise, reason, approved_by, key),
        )
    return f"{rupees(amount_paise)} was refunded for order {order_id}."


def _find_order(conn: Connection[DictRow], customer_id: str, order_id: str) -> Row | None:
    return conn.execute(
        "SELECT o.*, COALESCE(SUM(r.amount_paise), 0)::int AS refunded_paise "
        "FROM orders o LEFT JOIN refunds r ON r.order_id = o.id "
        "WHERE o.id = %s AND o.customer_id = %s GROUP BY o.id",
        (order_id, customer_id),
    ).fetchone()


def _problem(order: Row, amount_paise: int) -> str | None:
    """Why this refund is impossible, whoever approves it."""
    if order["status"] != "delivered":
        return f"Order {order['id']} is not delivered yet, so it cannot be refunded."
    left = order["total_paise"] - order["refunded_paise"]
    if not 0 < amount_paise <= left:
        return f"Order {order['id']} has {rupees(left)} left to refund."
    return None


def _approval_reason(conn: Connection[DictRow], order: Row, amount_paise: int) -> str | None:
    recent = conn.execute(
        "SELECT COALESCE(SUM(r.amount_paise), 0)::int AS total "
        "FROM refunds r JOIN orders o ON o.id = r.order_id "
        "WHERE o.customer_id = %s AND r.created_at > now() - interval '30 days'",
        (order["customer_id"],),
    ).fetchone()
    assert recent
    total = recent["total"] + amount_paise
    if total > settings.auto_refund_limit_paise:
        limit = rupees(settings.auto_refund_limit_paise)
        return f"Refunds to this customer in 30 days would reach {rupees(total)}. Limit: {limit}."
    if order["delivered_at"]:
        days = (datetime.now(UTC) - order["delivered_at"]).days
        if days > settings.refund_window_days:
            return f"The order arrived {days} days ago. Limit: {settings.refund_window_days} days."
    return None
