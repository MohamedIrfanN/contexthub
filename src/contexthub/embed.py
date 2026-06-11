"""Local embeddings via fastembed (ONNX, CPU, fully offline after first
model download). One vector per user/assistant message; tool output is
skipped — it's noisy and FTS already covers exact strings.

bge-small asymmetric retrieval: documents are embedded as-is, queries get
the model's query prefix (fastembed's query_embed handles this).
"""

from __future__ import annotations

EMBED_MODEL = "BAAI/bge-small-en-v1.5"
EMBED_DIM = 384
MAX_EMBED_CHARS = 2_000  # bge-small truncates at 512 tokens anyway

EMBEDDABLE_ROLES = ("user", "assistant")
MIN_CONTENT_CHARS = 40


class Embedder:
    """Lazy wrapper so importing this module stays cheap — the model only
    loads (and downloads, first time) when actually embedding."""

    def __init__(self) -> None:
        self._model = None

    def _get_model(self):
        if self._model is None:
            from fastembed import TextEmbedding
            self._model = TextEmbedding(EMBED_MODEL)
        return self._model

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        clipped = [t[:MAX_EMBED_CHARS] for t in texts]
        return [v.tolist() for v in self._get_model().embed(clipped)]

    def embed_query(self, text: str) -> list[float]:
        return next(self._get_model().query_embed(text[:MAX_EMBED_CHARS])).tolist()


def embeddable(role: str, content: str) -> bool:
    return role in EMBEDDABLE_ROLES and len(content) >= MIN_CONTENT_CHARS


def embed_pending(store, embedder: Embedder | None = None, batch_size: int = 256,
                  on_progress=None) -> int:
    """Embed every message that doesn't have a vector yet. Returns count.
    Safe to re-run any time; only new messages cost anything."""
    embedder = embedder or Embedder()
    pending = store.unembedded()
    done = 0
    for i in range(0, len(pending), batch_size):
        batch = pending[i:i + batch_size]
        vectors = embedder.embed_documents([content for _, content in batch])
        store.insert_vectors([(rowid, v) for (rowid, _), v in zip(batch, vectors)])
        done += len(batch)
        if on_progress:
            on_progress(done, len(pending))
        if done % 2048 < batch_size:
            print(f"embedded {done}/{len(pending)}", flush=True)
    return done
