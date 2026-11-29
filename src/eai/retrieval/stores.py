"""Index storage: the passage file, the BM25 index and the Qdrant vector index."""

from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path

from rank_bm25 import BM25Okapi

from eai.models import Passage
from eai.retrieval.embed import Embedder
from eai.retrieval.tokenize import tokenize

EMBED_TEXT_CHARS = 2000


class PassageStore:
    FILE = "passages.jsonl"

    def __init__(self, passages: list[Passage]):
        self.passages = passages
        self.by_id = {p.id: p for p in passages}

    @classmethod
    def load(cls, index_dir: Path) -> PassageStore:
        path = index_dir / cls.FILE
        if not path.exists():
            return cls([])
        with path.open(encoding="utf-8") as f:
            return cls([Passage.model_validate_json(line) for line in f if line.strip()])

    def save(self, index_dir: Path) -> None:
        index_dir.mkdir(parents=True, exist_ok=True)
        with (index_dir / self.FILE).open("w", encoding="utf-8") as f:
            for p in self.passages:
                f.write(p.model_dump_json() + "\n")

    def __len__(self) -> int:
        return len(self.passages)


class BM25Index:
    """Rebuilt from the passage file at start-up (fast at our scale, nothing extra to keep in sync)."""

    def __init__(self, passages: list[Passage]):
        self.ids = [p.id for p in passages]
        self.sources = [p.source for p in passages]
        corpus = [tokenize(p.text) for p in passages]
        self._bm25 = BM25Okapi(corpus) if corpus else None

    def search(self, query: str, k: int, sources: set[str] | None = None) -> list[tuple[str, float]]:
        """Top k by BM25; with sources, only passages from those sources (term statistics stay global)."""
        if self._bm25 is None:
            return []
        tokens = tokenize(query)
        if not tokens:
            return []
        scores = self._bm25.get_scores(tokens)
        idx = range(len(scores)) if sources is None else [i for i in range(len(scores)) if self.sources[i] in sources]
        order = sorted(idx, key=lambda i: scores[i], reverse=True)[:k]
        return [(self.ids[i], float(scores[i])) for i in order if scores[i] > 0]


def _point_id(pid: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, pid))


class VectorIndex:
    """Qdrant collection keyed by passage ID. Local (embedded) mode needs no server."""

    def __init__(self, collection: str, location: str, url: str | None = None, path: Path | None = None):
        from qdrant_client import QdrantClient

        if location == "url":
            self.client = QdrantClient(url=url)
        elif location == "memory":
            self.client = QdrantClient(location=":memory:")
        else:
            assert path is not None
            path.mkdir(parents=True, exist_ok=True)
            self.client = QdrantClient(path=str(path))
        self.collection = collection

    def rebuild(self, passages: list[Passage], embedder: Embedder, batch: int = 64) -> None:
        from qdrant_client.models import Distance, PointStruct, VectorParams

        if self.client.collection_exists(self.collection):
            self.client.delete_collection(self.collection)
        self.client.create_collection(self.collection,
                                      vectors_config=VectorParams(size=embedder.dim, distance=Distance.COSINE))
        for i in range(0, len(passages), batch):
            chunk = passages[i:i + batch]
            vectors = embedder.embed_documents([p.text[:EMBED_TEXT_CHARS] for p in chunk])
            self.client.upsert(self.collection, points=[
                PointStruct(id=_point_id(p.id), vector=v,
                            payload={"pid": p.id, "layer": p.layer, "source": p.source, "kind": p.kind})
                for p, v in zip(chunk, vectors, strict=True)
            ])

    def sync(self, passages: list[Passage], embedder: Embedder, batch: int = 64) -> dict[str, int]:
        """Make the collection hold exactly these passages, embedding only the new or changed ones. A point keeps
        a hash of the embedder and the text it embedded; a passage whose hash matches keeps its vector. A different
        embedder or vector size rebuilds everything."""
        from qdrant_client.models import Distance, PointIdsList, PointStruct, VectorParams

        def text_hash(p: Passage) -> str:
            return hashlib.sha256(f"{embedder.name}\x00{p.text[:EMBED_TEXT_CHARS]}".encode()).hexdigest()[:32]

        existing: dict[str, tuple[str, str | None]] = {}  # passage id -> (point id, text hash)
        if self.client.collection_exists(self.collection):
            size = self.client.get_collection(self.collection).config.params.vectors.size
            if size != embedder.dim:
                self.client.delete_collection(self.collection)
        if not self.client.collection_exists(self.collection):
            self.client.create_collection(self.collection,
                                          vectors_config=VectorParams(size=embedder.dim, distance=Distance.COSINE))
        else:
            offset = None
            while True:
                points, offset = self.client.scroll(self.collection, limit=1024, offset=offset, with_payload=True,
                                                    with_vectors=False)
                for pt in points:
                    existing[pt.payload["pid"]] = (pt.id, pt.payload.get("h"))
                if offset is None:
                    break
        want = {p.id for p in passages}
        stale = [pt for pid, (pt, _h) in existing.items() if pid not in want]
        if stale:
            self.client.delete(self.collection, points_selector=PointIdsList(points=stale))
        todo = [p for p in passages if existing.get(p.id, (None, None))[1] != text_hash(p)]
        for i in range(0, len(todo), batch):
            chunk = todo[i:i + batch]
            vectors = embedder.embed_documents([p.text[:EMBED_TEXT_CHARS] for p in chunk])
            self.client.upsert(self.collection, points=[
                PointStruct(id=_point_id(p.id), vector=v,
                            payload={"pid": p.id, "layer": p.layer, "source": p.source, "kind": p.kind,
                                     "h": text_hash(p)})
                for p, v in zip(chunk, vectors, strict=True)
            ])
        return {"embedded": len(todo), "kept": len(passages) - len(todo), "removed": len(stale)}

    def count(self) -> int:
        if not self.client.collection_exists(self.collection):
            return 0
        return self.client.count(self.collection).count

    def search(self, vector: list[float], k: int, layer: str | None = None,
               sources: set[str] | None = None) -> list[tuple[str, float]]:
        from qdrant_client.models import FieldCondition, Filter, MatchAny, MatchValue

        if not self.client.collection_exists(self.collection):
            return []
        must = []
        if layer:
            must.append(FieldCondition(key="layer", match=MatchValue(value=layer)))
        if sources is not None:
            must.append(FieldCondition(key="source", match=MatchAny(any=sorted(sources))))
        flt = Filter(must=must) if must else None
        res = self.client.query_points(self.collection, query=vector, limit=k, query_filter=flt)
        return [(pt.payload["pid"], float(pt.score)) for pt in res.points]

    def close(self) -> None:
        try:
            self.client.close()
        except Exception:
            pass


def write_manifest(index_dir: Path, data: dict) -> None:
    (index_dir / "manifest.json").write_text(json.dumps(data, indent=2), encoding="utf-8")


def read_manifest(index_dir: Path) -> dict:
    path = index_dir / "manifest.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
