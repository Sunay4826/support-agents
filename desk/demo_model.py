"""A pretend AI model that follows simple rules, so everything runs with no key and no cost.

It speaks the same language as a real model (text or tool calls), so the agents cannot tell the
difference. It is not smart. It exists for demos and for tests that must give the same result.
"""

import re
import time
from collections.abc import Sequence
from typing import Any
from uuid import uuid4

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable

from desk.settings import settings

REFUND = r"refund|money back|broken|damaged|faulty|wrong item"
POLICY = r"policy|warranty|deliver to|ship to|how long|delivery fee"
ORDERS = r"order|where is|arrive"
PERSON = r"lawyer|legal|human|real person|manager"
PERSONAL = r"[^.!?]*\b(?:i prefer|i always|i am allergic|call me|my office)\b[^.!?]*"


class DemoModel(BaseChatModel):
    tools: tuple[str, ...] = ()

    @property
    def _llm_type(self) -> str:
        return "demo"

    def bind_tools(self, tools: Sequence[Any], **_: Any) -> Runnable[Any, AIMessage]:
        return DemoModel(tools=tuple(t.name for t in tools))

    def _generate(self, messages: list[BaseMessage], *_: Any, **__: Any) -> ChatResult:
        time.sleep(settings.demo_delay_seconds)
        # Each agent has different tools, so the tools tell us which role to play.
        if "delegate" in self.tools:
            answer = _supervisor(messages[-1].text)
        elif "refund_order" in self.tools:
            answer = _orders(messages)
        elif "search_policies" in self.tools:
            answer = _policies(messages)
        else:
            answer = _memory(messages[-1].text)
        return ChatResult(generations=[ChatGeneration(message=answer)])


def _call(name: str, **arguments: Any) -> AIMessage:
    call = {"name": name, "args": arguments, "id": f"call_{uuid4().hex}"}
    return AIMessage("", tool_calls=[call])


def _section(prompt: str, title: str) -> str:
    match = re.search(rf"## {title}\n(.*?)(?=\n## |\Z)", prompt, re.DOTALL)
    text = match[1].strip() if match else ""
    return "" if text == "(nothing)" else text


def _supervisor(prompt: str) -> AIMessage:
    message = _section(prompt, "New message").lower()
    notes = _section(prompt, "Notes from your team")
    history = _section(prompt, "Conversation so far")
    numbers = re.findall(r"\b\d{4}\b", message) or re.findall(r"\b\d{4}\b", history)
    order = numbers[-1] if numbers else None

    if re.search(PERSON, message):
        return _call("escalate", reason="The customer wants a person or mentioned legal action.")
    if re.search(REFUND, message):
        if "[policy]" not in notes:
            return _call("delegate", agent="policy", task="What are the rules for a refund?")
        if "[orders]" not in notes:
            task = f"Refund order {order} in full." if order else "List the customer's orders."
            return _call("delegate", agent="orders", task=f"{task} Customer said: {message}")
    elif re.search(POLICY, message) and "[policy]" not in notes:
        return _call("delegate", agent="policy", task=message)
    elif re.search(ORDERS, message) and "[orders]" not in notes:
        task = f"Look up order {order}." if order else "List the customer's orders."
        return _call("delegate", agent="orders", task=task)

    if not notes:
        return AIMessage("Hello! I can help with orders, refunds, delivery and warranty.")
    last = notes.split("\n- ")[-1].split("] ", 1)[-1]
    if re.search(REFUND, message) and not order:
        return AIMessage(f"Which order is this about? {last}")
    return AIMessage(f"Thanks for writing to us. {last}")


def _orders(messages: list[BaseMessage]) -> AIMessage:
    task = messages[1].text
    results = [m.text for m in messages if isinstance(m, ToolMessage)]
    order = re.search(r"order (\d+)", task)
    if not results:
        return _call("get_order", order_id=order[1]) if order else _call("list_orders")
    price = re.search(r"₹([\d,.]+\d)", results[0])
    if "Refund" in task and order and price and len(results) == 1:
        amount = float(price[1].replace(",", ""))
        reason = task.split("Customer said: ")[-1]
        return _call("refund_order", order_id=order[1], amount_rupees=amount, reason=reason)
    return AIMessage(results[-1].removeprefix("Error: "))


def _policies(messages: list[BaseMessage]) -> AIMessage:
    results = [m.text for m in messages if isinstance(m, ToolMessage)]
    if not results:
        return _call("search_policies", query=messages[1].text)
    return AIMessage(results[0].split("\n\n")[0])


def _memory(prompt: str) -> AIMessage:
    facts = re.findall(PERSONAL, _section(prompt, "New message"), re.IGNORECASE)
    if not facts:
        return AIMessage("Nothing to save.")
    return _call("save_facts", facts=[fact.strip() for fact in facts])
