"""What agents can do. The model chooses a tool and its arguments; our code decides the rest."""

from dataclasses import dataclass
from typing import Annotated

from langchain_core.messages import ToolCall, ToolMessage
from langchain_core.tools import BaseTool, InjectedToolArg, tool
from psycopg import DataError
from pydantic import FiniteFloat, ValidationError

from desk import db, knowledge
from desk.refunds import RefundError, approval_reason, refund, rupees


@dataclass
class Context:
    """Facts a tool needs that the model must not choose, such as whose orders to look at."""

    customer_id: str
    key: str = ""
    approved_by: str | None = None


Hidden = Annotated[Context, InjectedToolArg]  # left out of the description the model sees


@tool
def list_orders(context: Hidden) -> str:
    """List all orders of the customer you are helping."""
    orders = db.rows("SELECT * FROM orders WHERE customer_id = %s ORDER BY id", context.customer_id)
    return "\n".join(_describe(o) for o in orders) or "This customer has no orders."


@tool
def get_order(order_id: str, context: Hidden) -> str:
    """Look up one order of the customer you are helping."""
    order = db.row(
        "SELECT * FROM orders WHERE id = %s AND customer_id = %s", order_id, context.customer_id
    )
    return _describe(order) if order else f"This customer has no order {order_id}."


@tool
def refund_order(order_id: str, amount_rupees: FiniteFloat, reason: str, context: Hidden) -> str:
    """Pay money back for a delivered order. Large refunds wait for a manager automatically."""
    return refund(
        context.customer_id,
        order_id,
        round(amount_rupees * 100),
        reason,
        context.key,
        context.approved_by,
    )


@tool
def search_policies(query: str) -> str:
    """Search company policies: refunds, delivery, warranty."""
    return "\n\n".join(knowledge.search_policies(query)) or "Nothing found."


def _describe(order: db.Row) -> str:
    when = f" on {order['delivered_at']:%d %b %Y}" if order["delivered_at"] else ""
    price = rupees(order["total_paise"])
    return f"Order {order['id']}: {order['item']}, {price}, {order['status']}{when}."


def why_approval(call: ToolCall, context: Context) -> str | None:
    """The reason a person must approve this call first, or None if it may run."""
    if call["name"] != "refund_order":
        return None
    try:
        amount = round(float(call["args"]["amount_rupees"]) * 100)
        return approval_reason(context.customer_id, str(call["args"]["order_id"]), amount)
    except (KeyError, TypeError, ValueError, OverflowError, DataError):
        return None  # broken arguments: running the tool will explain the problem to the agent


def run_tool(call: ToolCall, allowed: list[BaseTool], context: Context) -> ToolMessage:
    """Run one tool call. A mistake by the model becomes text it can read and correct."""
    chosen = next((t for t in allowed if t.name == call["name"]), None)
    if chosen is None:
        text = f"Error: you have no tool called {call['name']}."
        return ToolMessage(text, tool_call_id=str(call["id"]), status="error")
    try:
        arguments = {**call["args"], "context": context}  # ours comes last, so it always wins
        return ToolMessage(str(chosen.invoke(arguments)), tool_call_id=str(call["id"]))
    except (RefundError, ValidationError, OverflowError, DataError) as error:
        return ToolMessage(f"Error: {error}", tool_call_id=str(call["id"]), status="error")
