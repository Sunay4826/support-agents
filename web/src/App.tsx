import { useState } from "react";
import { type Customer, type Status, type TicketSummary, usePolling } from "./api";
import { NewTicket } from "./NewTicket";
import { TicketView } from "./TicketView";

export const STATUS: Record<Status, string> = {
  working: "Agents working",
  waiting_for_approval: "Needs your approval",
  answered: "Answered",
  needs_human: "Needs your reply",
};

export function App() {
  const [open, setOpen] = useState<number | null>(null);
  const tickets = usePolling<TicketSummary[]>("/tickets");
  const customers = usePolling<Customer[]>("/customers");

  return (
    <div className={open === null ? "app" : "app has-open"}>
      <aside>
        <header>
          <h1>Support desk</h1>
          <button className="primary" onClick={() => setOpen(null)}>
            New ticket
          </button>
        </header>
        {tickets.error && <p className="error">{tickets.error}</p>}
        <ul>
          {tickets.data?.map((ticket) => (
            <li key={ticket.id}>
              <button aria-current={ticket.id === open} onClick={() => setOpen(ticket.id)}>
                <span className="who">
                  {ticket.customer} <span>#{ticket.id}</span>
                </span>
                <span className="subject">{ticket.subject}</span>
                <span className={`status ${ticket.status}`}>{STATUS[ticket.status]}</span>
              </button>
            </li>
          ))}
        </ul>
        {tickets.data?.length === 0 && <p className="quiet">No tickets yet. Write the first one.</p>}
      </aside>
      {open === null ? (
        <NewTicket customers={customers.data ?? []} onCreated={setOpen} />
      ) : (
        <TicketView key={open} id={open} onBack={() => setOpen(null)} />
      )}
    </div>
  );
}
