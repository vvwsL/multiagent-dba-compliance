"""Эмбеддинги для RAG.

По умолчанию — :class:`HashingEmbedder`: детерминированный хеширующий эмбеддинг
без сети и без моделей (демо работает из коробки). Для продакшн-качества можно
включить ``EMBEDDER=fastembed`` (ONNX-модель, локально) через ту же фабрику —
код RAG-агента при этом не меняется.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
from typing import Protocol


class Embedder(Protocol):
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


_TOKEN_RE = re.compile(r"\w+", re.UNICODE)


class HashingEmbedder:
    """Bag-of-words hashing trick → L2-нормированный вектор. Без зависимостей."""

    def __init__(self, dim: int = 384):
        self.dim = dim

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._one(t) for t in texts]

    def _one(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        for tok in _TOKEN_RE.findall(text.lower()):
            h = int(hashlib.md5(tok.encode("utf-8")).hexdigest(), 16)
            idx = h % self.dim
            sign = 1.0 if (h >> 8) & 1 else -1.0
            vec[idx] += sign
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]


class FastEmbedEmbedder:
    """Опциональный качественный эмбеддер на fastembed (ONNX, локально)."""

    def __init__(self, model: str = "BAAI/bge-small-en-v1.5"):
        from fastembed import TextEmbedding  # ленивый импорт

        self._model = TextEmbedding(model_name=model)
        self.dim = 384

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [list(map(float, v)) for v in self._model.embed(texts)]


def make_embedder() -> Embedder:
    kind = os.environ.get("EMBEDDER", "hashing")
    if kind == "fastembed":
        return FastEmbedEmbedder()
    return HashingEmbedder(dim=int(os.environ.get("EMBED_DIM", "384")))
