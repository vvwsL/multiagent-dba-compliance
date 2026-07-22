"""Векторное хранилище на Qdrant для RAG-агента."""
from __future__ import annotations

import os
import uuid

from ..observability import get_logger
from .embeddings import Embedder, make_embedder

log = get_logger(component="qdrant")


class QdrantStore:
    def __init__(self, url: str | None = None, collection: str = "artel_kb",
                 embedder: Embedder | None = None):
        from qdrant_client import AsyncQdrantClient  # ленивый импорт

        self.url = url or os.environ.get("QDRANT_URL", "http://qdrant:6333")
        self.collection = collection
        self.embedder = embedder or make_embedder()
        self._client = AsyncQdrantClient(url=self.url)

    async def ensure_collection(self) -> None:
        from qdrant_client.models import Distance, VectorParams

        exists = await self._client.collection_exists(self.collection)
        if not exists:
            await self._client.create_collection(
                self.collection,
                vectors_config=VectorParams(
                    size=self.embedder.dim, distance=Distance.COSINE
                ),
            )
            log.info("collection_created", name=self.collection)

    async def upsert(self, docs: list[dict]) -> int:
        """docs: [{id?, text, source, ...meta}]. Возвращает число точек."""
        from qdrant_client.models import PointStruct

        vectors = self.embedder.embed([d["text"] for d in docs])
        points = [
            PointStruct(
                id=d.get("id") or str(uuid.uuid4()),
                vector=v,
                payload={k: val for k, val in d.items() if k != "id"},
            )
            for d, v in zip(docs, vectors)
        ]
        await self._client.upsert(self.collection, points=points)
        return len(points)

    async def search(self, query: str, top_k: int = 5) -> list[dict]:
        vec = self.embedder.embed([query])[0]
        # qdrant-client >=1.12: search() удалён, используем query_points()
        res = await self._client.query_points(self.collection, query=vec, limit=top_k)
        return [{"score": p.score, **(p.payload or {})} for p in res.points]
