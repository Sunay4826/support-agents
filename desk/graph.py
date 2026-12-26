"""The team of agents as a LangGraph graph.

recall -> supervisor <-> specialist -> guard -> (approval) -> tools -> specialist ...
              |
              +-> reply -> memorize -> end
              +-> handover -> end

Each box is a node. LangGraph saves the state after every node, so work can stop and continue.
"""

from typing import Any, Literal, TypedDict

from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    SystemMessage,
    ToolCall,
    ToolMessage,
)
from langchain_core.tools import BaseTool, tool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, interrupt

from desk import db, knowledge, prompts
from desk.models import model_with
from desk.settings import settings
from desk.tools import (
    Context,
    get_order,
    list_orders,
    refund_order,
    run_tool,
    search_policies,
    why_approval,
)

TOOLS: dict[str, list[BaseTool]] = {
    "policy": [search_policies],
    "orders": [list_orders, get_order, refund_order],
}


class State(TypedDict):
    """Everything known while answering one customer message. Saved after each node."""

    ticket_id: int
    customer_id: str
    message_id: int
    conversation: list[dict[str, str]]
    memories: list[str]
    notes: list[str]  # what specialists reported back to the supervisor
    agent: str  # the specialist working now
    work: list[AnyMessage]  # that specialist's own conversation with its tools
    risky: list[str | None]  # for each tool call: why a person must approve it, if so
    decision: dict[str, Any]  # what the person said
    llm_calls: int
    outcome: str  # the final answer, or the reason for handing over


def new_state(ticket: db.Row, message_id: int, conversation: list[dict[str, str]]) -> State:
    return {
        "ticket_id": ticket["id"],
        "customer_id": ticket["customer_id"],
        "message_id": message_id,
        "conversation": conversation,
        "memories": [],
        "notes": [],
        "agent": "",
        "work": [],
        "risky": [],
        "decision": {},
        "llm_calls": 0,
        "outcome": "",
    }


@tool
def delegate(agent: Literal["policy", "orders"], task: str) -> None:
    """Give one task to a member of your team. You get a note back."""


@tool
def escalate(reason: str) -> None:
    """Hand the ticket to a person."""


@tool
def save_facts(facts: list[str]) -> None:
    """Remember these facts about the customer."""


def recall(state: State) -> dict[str, Any]:
    newest = state["conversation"][-1]["body"]
    try:
        memories = knowledge.recall(state["customer_id"], newest)
    except Exception as error:  # an answer without memories is better than no answer
        db.log_event(state["ticket_id"], "memory", "failed", repr(error))
        memories = []
    if memories:
        db.log_event(state["ticket_id"], "memory", "recalled", "; ".join(memories))
    return {"memories": memories}


def supervisor(state: State) -> Command[Literal["specialist", "reply", "handover", "supervisor"]]:
    if state["llm_calls"] >= settings.max_llm_calls:
        return Command(goto="handover", update={"outcome": "The agents used too many steps."})

    situation = prompts.situation(state["conversation"], state["memories"], state["notes"])
    messages: list[AnyMessage] = [HumanMessage(situation)]
    answer = _ask("supervisor", [delegate, escalate], prompts.SUPERVISOR, messages, state)
    calls = {"llm_calls": state["llm_calls"] + 1}

    if not answer.tool_calls:
        text = answer.text.strip()
        if not text:
            return Command(goto="handover", update={"outcome": "The supervisor had no answer."})
        return Command(goto="reply", update={**calls, "outcome": text})

    call = answer.tool_calls[0]  # one step at a time; the next one can use its result
    if call["name"] == "escalate":
        reason = str(call["args"].get("reason", "No reason given."))
        return Command(goto="handover", update={**calls, "outcome": reason})

    agent, task = str(call["args"].get("agent")), str(call["args"].get("task", ""))
    if agent not in TOOLS or not task.strip():
        notes = [*state["notes"], "[desk] Name an agent, policy or orders, and give it a task."]
        return Command(goto="supervisor", update={**calls, "notes": notes})
    db.log_event(state["ticket_id"], "supervisor", "delegated", f"To {agent}: {task}")
    return Command(
        goto="specialist", update={**calls, "agent": agent, "work": [HumanMessage(task)]}
    )


def specialist(state: State) -> Command[Literal["guard", "supervisor"]]:
    agent = state["agent"]
    calls = {"llm_calls": state["llm_calls"] + 1}
    if state["llm_calls"] >= settings.max_llm_calls:
        return Command(goto="supervisor")  # which hands over, because the limit is reached

    answer = _ask(agent, TOOLS[agent], prompts.SPECIALISTS[agent], state["work"], state)
    if answer.tool_calls:
        return Command(goto="guard", update={**calls, "work": [*state["work"], answer]})
    report = answer.text.strip() or "I have nothing to report."
    db.log_event(state["ticket_id"], agent, "reported", report)
    notes = [*state["notes"], f"[{agent}] {report}"]
    return Command(goto="supervisor", update={**calls, "notes": notes})


def guard(state: State) -> Command[Literal["approval", "tools"]]:
    """Find tool calls a person must approve. It has its own node so the result is saved."""
    context = Context(state["customer_id"])
    risky = [why_approval(call, context) for call in _tool_calls(state)]
    for why in filter(None, risky):
        db.log_event(state["ticket_id"], state["agent"], "asked for approval", why)
    goto: Literal["approval", "tools"] = "approval" if any(risky) else "tools"
    return Command(goto=goto, update={"risky": risky, "decision": {}})


def approval(state: State) -> dict[str, Any]:
    """Stop here until a person decides. interrupt() saves everything and ends the run.

    When the run continues, this node starts again from its first line, and interrupt() then
    returns the decision. So nothing before it may have side effects or depend on new data.
    """
    requests = [
        {"tool": call["name"], "arguments": call["args"], "why": why}
        for call, why in zip(_tool_calls(state), state["risky"], strict=True)
        if why
    ]
    return {"decision": interrupt(requests)}


def tools(state: State) -> dict[str, Any]:
    results: list[AnyMessage] = []
    decision = state["decision"]
    for number, call in enumerate(_tool_calls(state)):
        risky = state["risky"][number] is not None
        if risky and not decision.get("approved"):
            note = decision.get("note") or "no reason given"
            result = ToolMessage(f"A manager refused this: {note}", tool_call_id=str(call["id"]))
        else:
            # The key names this exact step. It is made from saved numbers, so it is the same if
            # the step runs again. The model's own call ids are not safe: a model can reuse one.
            step = (state["message_id"], state["llm_calls"], number)
            context = Context(
                customer_id=state["customer_id"],
                key="/".join(map(str, step)),
                approved_by=decision["by"] if risky else None,
            )
            result = run_tool(call, TOOLS[state["agent"]], context)
        arguments = ", ".join(f"{k}={v}" for k, v in call["args"].items())
        detail = f"{call['name']}({arguments}) -> {result.text}"
        db.log_event(state["ticket_id"], state["agent"], "used a tool", detail)
        results.append(result)
    return {"work": [*state["work"], *results], "risky": [], "decision": {}}


def reply(state: State) -> None:
    db.save_reply(state["ticket_id"], state["message_id"], state["outcome"], "answered")
    db.log_event(state["ticket_id"], "supervisor", "answered", state["outcome"])


def memorize(state: State) -> None:
    """Save lasting facts. The customer already has an answer, so a failure here is only logged."""
    try:
        prompt = prompts.situation(state["conversation"], state["memories"], [])
        answer = _ask("memory", [save_facts], prompts.MEMORY, [HumanMessage(prompt)], state)
        for call in answer.tool_calls:
            facts = call["args"].get("facts", [])
            for fact in [facts] if isinstance(facts, str) else facts:
                knowledge.remember(state["customer_id"], str(fact))
                db.log_event(state["ticket_id"], "memory", "remembered", str(fact))
    except Exception as error:
        db.log_event(state["ticket_id"], "memory", "failed", repr(error))


def handover(state: State) -> None:
    db.save_reply(state["ticket_id"], state["message_id"], prompts.HANDOVER, "needs_human")
    db.log_event(state["ticket_id"], "supervisor", "handed over", state["outcome"])


def _ask(
    agent: str, tools: list[BaseTool], system: str, messages: list[AnyMessage], state: State
) -> AIMessage:
    answer = model_with(tools).invoke([SystemMessage(system), *messages])
    used = answer.usage_metadata["total_tokens"] if answer.usage_metadata else 0
    if used:
        db.log_event(state["ticket_id"], agent, "thought", "", tokens=used)
    return answer


def _tool_calls(state: State) -> list[ToolCall]:
    last = state["work"][-1]
    return last.tool_calls if isinstance(last, AIMessage) else []


def build_graph(checkpointer: BaseCheckpointSaver[Any]) -> CompiledStateGraph[State]:
    graph = StateGraph(State)
    graph.add_node("recall", recall)
    graph.add_node("supervisor", supervisor)
    graph.add_node("specialist", specialist)
    graph.add_node("guard", guard)
    graph.add_node("approval", approval)
    graph.add_node("tools", tools)
    graph.add_node("reply", reply)
    graph.add_node("memorize", memorize)
    graph.add_node("handover", handover)
    graph.add_edge(START, "recall")
    graph.add_edge("recall", "supervisor")
    graph.add_edge("approval", "tools")
    graph.add_edge("tools", "specialist")
    graph.add_edge("reply", "memorize")
    graph.add_edge("memorize", END)
    graph.add_edge("handover", END)
    return graph.compile(checkpointer=checkpointer)
