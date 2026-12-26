import { useEffect, useState } from "react";

export type Status = "working" | "waiting_for_approval" | "answered" | "needs_human";

export type Customer = { id: string; name: string };
export type TicketSummary = { id: number; status: Status; customer: string; subject: string };

export type Message = {
  id: number;
  author: "customer" | "agent" | "staff";
  body: string;
  created_at: string;
};

export type AgentEvent = {
  id: number;
  agent: string;
  kind: string;
  detail: string;
  tokens: number;
};

export type Approval = {
  id: number;
  requests: { tool: string; arguments: Record<string, string | number>; why: string }[];
  approved: boolean | null;
};

export type Ticket = TicketSummary & {
  messages: Message[];
  events: AgentEvent[];
  approvals: Approval[];
};

// The demo uses one shared token. A real product would have a login page here.
const TOKEN = localStorage.getItem("token") ?? "demo-token";

export async function call<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(`/api${path}`, {
    method: body === undefined ? "GET" : "POST",
    headers: { Authorization: `Bearer ${TOKEN}`, "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(typeof error.detail === "string" ? error.detail : "Something went wrong.");
  }
  return response.json();
}

/** Load a path now and again every second, so the page follows the agents as they work. */
export function usePolling<T>(path: string): { data?: T; error?: string } {
  const [result, setResult] = useState<{ data?: T; error?: string }>({});

  useEffect(() => {
    let stopped = false;
    let timer: number;

    async function load() {
      try {
        const data = await call<T>(path);
        if (!stopped) setResult({ data });
      } catch (error) {
        const message = error instanceof Error ? error.message : "No connection.";
        if (!stopped) setResult((old) => ({ ...old, error: message }));
      }
      if (!stopped) timer = window.setTimeout(load, 1000);
    }

    load();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [path]);

  return result;
}
