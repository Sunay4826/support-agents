# Support Agents

A customer support desk run by a team of AI agents. A supervisor reads each message and hands work to specialists, who look up orders, check policies and make refunds. Large refunds wait for a person. If a worker crashes halfway, another one continues, and the same refund is never paid twice.

```mermaid
flowchart LR
    C[Customer message] --> R[Recall memories]
    R --> S{Supervisor}
    S -->|task| P[Policy agent]
    S -->|task| O[Orders agent]
    P --> S
    O --> G{Risky?}
    G -->|no| T[Run the tool]
    G -->|yes| H[Person decides]
    H --> T
    T --> O
    O --> S
    S -->|done| A[Answer, then save memories]
    S -->|cannot solve| X[A person takes over]
```

## Try it, with no API keys

```bash
docker compose up --build
```

Open http://localhost:8000, pick an example and watch the agents work. Without a key, a small scripted model plays the agents, so it is free and always gives the same result. For real AI, copy `.env.example` to `.env` and add an OpenAI or Anthropic key. With both, the second one takes over if the first fails.

| Try this | What it shows |
| --- | --- |
| "Where is my order 1001?" | The supervisor delegates to one specialist |
| "The lamp from order 1002 arrived broken" | Two specialists work together, and a small refund is automatic |
| "The headphones from order 1003 are faulty" | A large refund waits for your approval |
| Write as Rohan about order 1003 | He cannot see or refund Asha's order |
| `docker compose kill worker`, then `docker compose up -d worker`, while a ticket is working | The work continues where it stopped, after up to 90 seconds |

## How it is built

| Part | Used for |
| --- | --- |
| LangGraph | The agents as a graph, with the state saved after each step |
| PostgreSQL | Tickets, refunds, approvals, and LangGraph's saved state |
| ChromaDB | Finding policies and memories by meaning |
| Redis and Celery | A queue, so slow AI work does not block the API |
| FastAPI and React | The API and the web app |

## Design choices

- **Rules live in code, not in prompts.** A prompt can be talked around. The refund limit, the check that an order belongs to the customer, and the approval are all checked in `refunds.py`, inside one database transaction.
- **The model never says who the customer is.** Tools get the customer from the ticket. So no message can make an agent open someone else's order.
- **A job only says "look at ticket 7".** What to do is read from the database. A job that arrives twice or late does no harm.
- **Each refund has a key.** The database accepts a key once, so repeating a step after a crash cannot pay again.
- **What you approve is what runs.** The exact tool call is saved before the pause, and it is not written again by the AI afterwards.
- **Agents have a budget of 12 AI calls per message.** After that, a person takes over.

## Checked by breaking it

| Test | Result |
| --- | --- |
| Worker processes killed with `kill -9`, 5 times, while 60 refund tickets were in the queue | 60 answers, 60 refunds, no customer paid twice |
| Work stopped before and after each of the 17 steps of a refund, then continued | Always one refund and one answer |
| Two refunds for one customer at the same moment, which only fit the limit one at a time | One is paid, the other needs approval |
| 11 situations in `evals/` with the scripted model | 11 pass. This checks the setup, not how smart an AI is. Run it with your own key for that |

## Known limits

- No real money moves. A refund is a row in the database. A real shop would call its payment provider with the same key.
- There is one shared token. The caller says which customer is writing and which manager approves. A real shop would take both from its own login.
- The policy that damaged items are refunded relies on the customer's word. Only the amount limits the risk.
- One specialist works at a time. Independent tasks could run in parallel.
- Memories are never merged or updated, only added or deleted all together.
- The web app asks the server for news every second. Server-sent events would be lighter.

## Development

```bash
docker run -d -p 5432:5432 -e POSTGRES_USER=desk -e POSTGRES_PASSWORD=desk postgres:16-alpine
docker run -d -p 6379:6379 redis:7-alpine
docker run -d -p 8001:8000 chromadb/chroma:1.5.9
docker exec -it <postgres container> createdb -U desk desk_test

uv sync
uv run pytest                                      # needs only PostgreSQL
uv run python -m desk.setup                        # tables and demo data
uv run celery -A desk.worker worker --beat &       # the agents
uv run uvicorn desk.api:app &                      # the API on port 8000
cd web && npm install && npm run dev               # the web app
uv run python -m evals.run                         # how well does the AI decide?
```
