import { type FormEvent, useEffect, useRef, useState } from "react";
import { STATUS } from "./App";
import { type AgentEvent, type Approval, call, type Message, type Ticket, usePolling } from "./api";

const AUTHOR = { agent: "Support agents", staff: "Support team" };

export function TicketView({ id, onBack }: { id: number; onBack: () => void }) {
  const { data: ticket, error } = usePolling<Ticket>(`/tickets/${id}`);
  if (!ticket) return <main className="quiet">{error ?? "Loading"}</main>;

  const waiting = ticket.approvals.find((a) => a.approved === null);
  return (
    <>
      <main className="ticket">
        <header>
          <button className="back" onClick={onBack}>
            Back
          </button>
          <h2>{ticket.customer}</h2>
          <span className={`status ${ticket.status}`}>{STATUS[ticket.status]}</span>
        </header>
        <Conversation messages={ticket.messages} customer={ticket.customer} />
        {waiting && <ApprovalCard key={waiting.id} approval={waiting} />}
        <ReplyBox key={ticket.status === "needs_human" ? "staff" : "customer"} ticket={ticket} />
      </main>
      <Steps events={ticket.events} working={ticket.status === "working"} />
    </>
  );
}

function Conversation({ messages, customer }: { messages: Message[]; customer: string }) {
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    end.current?.scrollIntoView({ block: "nearest" });
  }, [messages.length]);

  return (
    <div className="conversation">
      {messages.map((m) => (
        <article key={m.id} className={m.author}>
          <b>{m.author === "customer" ? customer : AUTHOR[m.author]}</b>
          <p>{m.body}</p>
        </article>
      ))}
      <div ref={end} />
    </div>
  );
}

function ApprovalCard({ approval }: { approval: Approval }) {
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [sent, setSent] = useState(false);

  async function decide(approved: boolean) {
    setSent(true);
    try {
      await call(`/approvals/${approval.id}`, { approved, by: "Meera (manager)", note });
    } catch (problem) {
      setError((problem as Error).message);
      setSent(false);
    }
  }

  return (
    <section className="approval" aria-label="Approval">
      {approval.requests.map((request, index) => (
        <div key={index}>
          <h3>
            Refund ₹{Number(request.arguments.amount_rupees).toLocaleString("en-IN")} for order{" "}
            {request.arguments.order_id}?
          </h3>
          <p>{request.why}</p>
          <p>The agent's reason: {request.arguments.reason}</p>
        </div>
      ))}
      <label>
        Reason, if you refuse
        <input value={note} onChange={(e) => setNote(e.target.value)} />
      </label>
      {error && <p className="error">{error}</p>}
      <div className="buttons">
        <button className="primary" disabled={sent} onClick={() => decide(true)}>
          Approve refund
        </button>
        <button disabled={sent} onClick={() => decide(false)}>
          Refuse
        </button>
      </div>
    </section>
  );
}

function ReplyBox({ ticket }: { ticket: Ticket }) {
  const [body, setBody] = useState("");
  const [error, setError] = useState("");
  const asStaff = ticket.status === "needs_human";
  const label = asStaff ? "Reply as the support team" : `Reply as ${ticket.customer}`;

  async function send(event: FormEvent) {
    event.preventDefault();
    try {
      await call(`/tickets/${ticket.id}/${asStaff ? "staff-reply" : "messages"}`, { body });
      setBody("");
      setError("");
    } catch (problem) {
      setError((problem as Error).message);
    }
  }

  return (
    <form className="reply" onSubmit={send}>
      <label>
        {label}
        <textarea required rows={2} value={body} onChange={(e) => setBody(e.target.value)} />
      </label>
      {error && <p className="error">{error}</p>}
      <button className={asStaff ? "primary" : ""}>Send</button>
    </form>
  );
}

function Steps({ events, working }: { events: AgentEvent[]; working: boolean }) {
  const tokens = events.reduce((sum, event) => sum + event.tokens, 0);
  return (
    <section className="steps" aria-label="What the agents did">
      <h2>What the agents did</h2>
      <ol>
        {events
          .filter((event) => event.kind !== "thought")
          .map((event) => (
            <li key={event.id} className={event.kind.replaceAll(" ", "-")}>
              <b>{event.agent}</b> {event.kind}
              {event.detail && <p>{event.detail}</p>}
            </li>
          ))}
        {working && <li className="now">Working</li>}
      </ol>
      {tokens > 0 && <p className="quiet">{tokens.toLocaleString("en-IN")} tokens used</p>}
    </section>
  );
}
