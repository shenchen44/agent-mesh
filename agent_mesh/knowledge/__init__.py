"""Semantic embeddings for knowledge entries."""

import hashlib
import json
import struct
from pathlib import Path

import numpy as np


class EmbeddingEngine:
    """Computes and stores vector embeddings for semantic search.

    Supports two modes:
    1. OpenAI embeddings (requires API key, higher quality)
    2. TF-IDF fallback (no API key needed, works offline)
    """

    def __init__(self, mode: str = "auto", openai_api_key: str = "", base_url: str | None = None, embedding_model: str = "text-embedding-3-small", embedding_api_key: str = "", embedding_base_url: str | None = None):
        self.mode = mode
        self._openai_client = None
        self._tfidf_vocab: dict[str, int] = {}
        self._tfidf_idf: dict[str, float] = {}
        self._dimension = 384  # Fixed dimension for TF-IDF fallback
        self._embedding_model = embedding_model

        if mode == "auto":
            self.mode = "openai" if (embedding_api_key or openai_api_key) else "tfidf"

        if self.mode == "openai":
            try:
                from openai import OpenAI
                # Use dedicated embedding credentials if provided, otherwise fall back to main API
                api_key = embedding_api_key or openai_api_key
                url = embedding_base_url or base_url
                client_kwargs = {"api_key": api_key, "timeout": 10.0}
                if url:
                    client_kwargs["base_url"] = url
                self._openai_client = OpenAI(**client_kwargs)
                # Will be updated on first successful embed; bge-m3=1024, OpenAI=1536
                self._dimension = 1536
            except ImportError:
                self.mode = "tfidf"

    @property
    def dimension(self) -> int:
        return self._dimension

    def embed(self, text: str) -> np.ndarray:
        """Compute embedding for a text string."""
        if self.mode == "openai" and self._openai_client:
            return self._embed_openai(text)
        return self._embed_tfidf(text)

    def embed_batch(self, texts: list[str]) -> list[np.ndarray]:
        """Compute embeddings for multiple texts."""
        if self.mode == "openai" and self._openai_client:
            return self._embed_openai_batch(texts)
        return [self._embed_tfidf(t) for t in texts]

    def serialize(self, embedding: np.ndarray) -> bytes:
        """Serialize an embedding to bytes for storage."""
        return embedding.astype(np.float32).tobytes()

    def deserialize(self, data: bytes) -> np.ndarray:
        """Deserialize bytes back to an embedding."""
        return np.frombuffer(data, dtype=np.float32)

    def cosine_similarity(self, a: np.ndarray, b: np.ndarray) -> float:
        """Compute cosine similarity between two embeddings."""
        if a.shape != b.shape:
            return 0.0
        dot = np.dot(a, b)
        norm_a = np.linalg.norm(a)
        norm_b = np.linalg.norm(b)
        if norm_a == 0 or norm_b == 0:
            return 0.0
        return float(dot / (norm_a * norm_b))

    # ------------------------------------------------------------------
    # OpenAI embeddings
    # ------------------------------------------------------------------

    def _embed_openai(self, text: str) -> np.ndarray:
        try:
            response = self._openai_client.embeddings.create(
                model=self._embedding_model,
                input=text[:8000],
            )
            vec = np.array(response.data[0].embedding, dtype=np.float32)
            # Auto-detect dimension from first response
            if self._dimension != len(vec):
                self._dimension = len(vec)
            return vec
        except Exception:
            self.mode = "tfidf"
            self._dimension = 384
            return self._embed_tfidf(text)

    def _embed_openai_batch(self, texts: list[str]) -> list[np.ndarray]:
        try:
            response = self._openai_client.embeddings.create(
                model=self._embedding_model,
                input=[t[:8000] for t in texts],
            )
            return [np.array(d.embedding, dtype=np.float32) for d in response.data]
        except Exception:
            self.mode = "tfidf"
            self._dimension = 384
            return [self._embed_tfidf(t) for t in texts]

    # ------------------------------------------------------------------
    # TF-IDF fallback (no API required)
    # ------------------------------------------------------------------

    def _tokenize(self, text: str) -> list[str]:
        """Simple tokenizer: lowercase, split on non-alphanumeric, remove stopwords."""
        import re
        words = re.findall(r"[a-z_][a-z0-9_]{2,}", text.lower())
        stopwords = {
            "the", "is", "at", "which", "on", "a", "an", "and", "or", "but",
            "in", "to", "for", "of", "with", "by", "from", "as", "it", "this",
            "that", "was", "are", "been", "be", "have", "has", "had", "do",
            "does", "did", "will", "would", "could", "should", "may", "might",
        }
        return [w for w in words if w not in stopwords]

    def _build_vocab(self, texts: list[str]):
        """Build TF-IDF vocabulary from a corpus."""
        doc_count: dict[str, int] = {}
        n_docs = len(texts)

        for text in texts:
            tokens = set(self._tokenize(text))
            for token in tokens:
                doc_count[token] = doc_count.get(token, 0) + 1

        # Build vocabulary (top N terms by document frequency)
        sorted_terms = sorted(doc_count.items(), key=lambda x: x[1], reverse=True)[:self._dimension * 2]
        self._tfidf_vocab = {term: idx for idx, (term, _) in enumerate(sorted_terms)}
        self._tfidf_idf = {
            term: np.log((n_docs + 1) / (count + 1)) + 1
            for term, count in doc_count.items()
            if term in self._tfidf_vocab
        }

    def _embed_tfidf(self, text: str) -> np.ndarray:
        """Compute a TF-IDF embedding using consistent hashing for OOV terms."""
        tokens = self._tokenize(text)
        vec = np.zeros(self._dimension, dtype=np.float32)

        for token in tokens:
            # Use hash to map to a consistent dimension
            idx = int(hashlib.md5(token.encode()).hexdigest(), 16) % self._dimension
            idf = self._tfidf_idf.get(token, 1.0)
            vec[idx] += idf

        # Normalize
        norm = np.linalg.norm(vec)
        if norm > 0:
            vec = vec / norm

        return vec
