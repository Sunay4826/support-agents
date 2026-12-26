import { type FormEvent, useState } from "react";
import { call, type Customer } from "./api";

const EXAMPLES = [
  { customer: "asha", title: "A simple question", body: "Where is my order 1001?" },
  {
    customer: "asha",
    title: "A small refund, done automatically",
    body: "The lamp from order 1002 arrived broken. I would like a refund.",
  },
  {
    customer: "asha",
    title: "A large refund, needs your approval",
    body: "The headphones from order 1003 are faulty. Please refund them. I prefer email over phone calls.",
  },
  {
    customer: "rohan",
    title: "Something for a person",
    body: "This is the third time I am writing. I want to talk to a manager.",
  },
];

export function NewTicket(props: { customers: Customer[]; onCreated: (id: number) => void }) {
  const [customer, setCustomer] = useState("asha");
  const [body, setBody] = useState("");
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);

  async function send(event: FormEvent) {
    event.preventDefault();
    setSending(true);
    try {
      const ticket = await call<{ id: number }>("/tickets", { customer_id: customer, body });
      props.onCreated(ticket.id);
    } catch (problem) {
      setError((problem as Error).message);
      setSending(false);
    }
  }

  return (
    <main className="new">
      <h2>Write as a customer</h2>
      <p className="quiet">Pick an example or write your own message, then watch the agents work.</p>
      <div className="examples">
        {EXAMPLES.map((example) => (
          <button
            key={example.title}
            onClick={() => {
              setCustomer(example.customer);
              setBody(example.body);
            }}
          >
            <b>{example.title}</b>
            {example.body}
          </button>
        ))}
      </div>
      <form onSubmit={send}>
        <label>
          Customer
          <select value={customer} onChange={(e) => setCustomer(e.target.value)}>
            {props.customers.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Message
          <textarea required rows={4} value={body} onChange={(e) => setBody(e.target.value)} />
        </label>
        {error && <p className="error">{error}</p>}
        <button className="primary" disabled={sending}>
          Send
        </button>
      </form>
    </main>
  );
}
