"""Create tables, demo data and the search indexes. Safe to run again: python -m desk.setup"""

from pathlib import Path

from langgraph.checkpoint.postgres import PostgresSaver

from desk import db, knowledge

DEMO = """
INSERT INTO customers VALUES ('asha', 'Asha Patel'), ('rohan', 'Rohan Mehta')
ON CONFLICT DO NOTHING;

INSERT INTO orders VALUES
    ('1001', 'asha', 'Steel water bottle', 64900, 'shipped', NULL),
    ('1002', 'asha', 'Desk lamp', 129900, 'delivered', now() - interval '5 days'),
    ('1003', 'asha', 'Noise-cancelling headphones', 899900, 'delivered', now() - interval '9 days'),
    ('2001', 'rohan', 'Yoga mat', 149900, 'delivered', now() - interval '60 days'),
    ('2002', 'rohan', 'Coffee grinder', 189900, 'packed', NULL)
ON CONFLICT DO NOTHING;
"""


def main() -> None:
    with db.pool():
        create()
    print("ready")


def create() -> None:
    db.run((Path(__file__).parent / "schema.sql").read_text())
    db.run(DEMO)
    PostgresSaver(db.pool()).setup()  # LangGraph's own tables, where it saves the graph's state
    knowledge.load_policies()
    knowledge.index_memories()


if __name__ == "__main__":
    main()
