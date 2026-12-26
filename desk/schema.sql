CREATE TABLE IF NOT EXISTS customers (
    id   TEXT PRIMARY KEY,
    name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    id           TEXT PRIMARY KEY,
    customer_id  TEXT NOT NULL REFERENCES customers,
    item         TEXT NOT NULL,
    total_paise  INTEGER NOT NULL CHECK (total_paise > 0),
    status       TEXT NOT NULL CHECK (status IN ('packed', 'shipped', 'delivered')),
    delivered_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS refunds (
    id              SERIAL PRIMARY KEY,
    order_id        TEXT NOT NULL REFERENCES orders,
    amount_paise    INTEGER NOT NULL CHECK (amount_paise > 0),
    reason          TEXT NOT NULL,
    approved_by     TEXT,                  -- empty when it was small enough to be automatic
    idempotency_key TEXT NOT NULL UNIQUE,  -- the same tool call can never pay twice
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS tickets (
    id          SERIAL PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers,
    status      TEXT NOT NULL DEFAULT 'working'
                CHECK (status IN ('working', 'waiting_for_approval', 'answered', 'needs_human')),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS messages (
    id          SERIAL PRIMARY KEY,
    ticket_id   INTEGER NOT NULL REFERENCES tickets,
    author      TEXT NOT NULL CHECK (author IN ('customer', 'agent', 'staff')),
    body        TEXT NOT NULL,
    in_reply_to INTEGER UNIQUE REFERENCES messages,  -- one agent answer per customer message
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS approvals (
    id           SERIAL PRIMARY KEY,
    ticket_id    INTEGER NOT NULL REFERENCES tickets,
    interrupt_id TEXT NOT NULL UNIQUE,  -- LangGraph's id for this pause
    requests     JSONB NOT NULL,        -- exactly what will run if approved
    approved     BOOLEAN,               -- empty until someone decides
    decided_by   TEXT,
    note         TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_at   TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS events (
    id         SERIAL PRIMARY KEY,
    ticket_id  INTEGER NOT NULL REFERENCES tickets,
    agent      TEXT NOT NULL,
    kind       TEXT NOT NULL,
    detail     TEXT NOT NULL,
    tokens     INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS memories (
    id          SERIAL PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers,
    fact        TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (customer_id, fact)
);

CREATE INDEX IF NOT EXISTS messages_by_ticket ON messages (ticket_id);
CREATE INDEX IF NOT EXISTS events_by_ticket ON events (ticket_id);
CREATE INDEX IF NOT EXISTS orders_by_customer ON orders (customer_id);
