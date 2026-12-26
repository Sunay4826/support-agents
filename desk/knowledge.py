"""Search by meaning, using ChromaDB: company policies, and what we remember about customers."""

import re
import zlib
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import chromadb
import numpy as np
from chromadb.api import ClientAPI
from chromadb.api.types import Documents, EmbeddingFunction, Embeddings
from chromadb.utils.embedding_functions import DefaultEmbeddingFunction

from desk import db
from desk.settings import settings

POLICIES = Path(__file__).parent.parent / "policies"


@cache
def client() -> ClientAPI:
    url = urlparse(settings.chroma_url)
    return chromadb.HttpClient(host=url.hostname or "localhost", port=url.port or 8000)


class WordEmbedder(EmbeddingFunction[Documents]):
    """Compares texts by the words they share. Needs no download, so tests and CI use it."""

    def __init__(self) -> None: ...

    @staticmethod
    def name() -> str:
        return "words"

    def get_config(self) -> dict[str, Any]:
        return {}

    @staticmethod
    def build_from_config(config: dict[str, Any]) -> "WordEmbedder":
        return WordEmbedder()

    def __call__(self, input: Documents) -> Embeddings:
        vectors = np.zeros((len(input), 512), dtype=np.float32)
        for vector, text in zip(vectors, input, strict=True):
            for word in re.findall(r"\w+", text.lower()):
                vector[zlib.crc32(word[:5].encode()) % 512] += 1  # "refunds" matches "refund"
        return list(vectors)


@cache
def embedder() -> EmbeddingFunction:  # type: ignore[type-arg]
    """Turns text into numbers. "local" is a small AI model that runs on our own machine."""
    if settings.embeddings == "words":
        return WordEmbedder()
    return DefaultEmbeddingFunction()


def _collection(name: str) -> chromadb.Collection:
    return client().get_or_create_collection(
        name, embedding_function=embedder(), configuration={"hnsw": {"space": "cosine"}}
    )


def load_policies() -> None:
    """Store each '# Heading' section on its own, so a search returns only the part that matters."""
    ids, texts = [], []
    for file in sorted(POLICIES.glob("*.md")):
        for section in file.read_text().split("# ")[1:]:
            title, _, body = section.partition("\n")
            ids.append(f"{file.stem}/{title.strip()}")
            texts.append(f"{title.strip()}: {body.strip()}")
    _collection("policies").upsert(ids=ids, documents=texts)


def search_policies(query: str, limit: int = 2) -> list[str]:
    found = _collection("policies").query(query_texts=[query], n_results=limit)
    return (found["documents"] or [[]])[0]


def remember(customer_id: str, fact: str) -> None:
    """Save a fact. PostgreSQL keeps it; ChromaDB is an index that index_memories() can rebuild."""
    saved = db.row(
        "INSERT INTO memories (customer_id, fact) VALUES (%s, %s) "
        "ON CONFLICT (customer_id, fact) DO UPDATE SET fact = excluded.fact RETURNING id",
        *(customer_id, fact),
    )
    assert saved
    _collection("memories").upsert(
        ids=[str(saved["id"])], documents=[fact], metadatas=[{"customer_id": customer_id}]
    )


def index_memories() -> None:
    """Fill ChromaDB again from PostgreSQL, for example after its data was lost."""
    for m in db.rows("SELECT * FROM memories"):
        _collection("memories").upsert(
            ids=[str(m["id"])],
            documents=[m["fact"]],
            metadatas=[{"customer_id": m["customer_id"]}],
        )


def recall(customer_id: str, about: str, limit: int = 5) -> list[str]:
    """The saved facts closest in meaning to this message. Only ever this customer's own."""
    found = _collection("memories").query(
        query_texts=[about], n_results=limit, where={"customer_id": customer_id}
    )
    return (found["documents"] or [[]])[0]


def forget(customer_id: str) -> None:
    """Delete the saved facts about a customer. Their old tickets are kept."""
    _collection("memories").delete(where={"customer_id": customer_id})
    db.run("DELETE FROM memories WHERE customer_id = %s", customer_id)
