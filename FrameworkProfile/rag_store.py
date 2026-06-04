"""Semantic RAG over framework chunks — embeddings when configured, TF-IDF fallback."""

import json
import math
import re
from collections import Counter
from pathlib import Path

from FrameworkProfile.embeddings_provider import embed_texts, embed_query


def _tokenize(text: str) -> list[str]:
    """Lowercase word tokens (min length 3)."""
    return re.findall(r"[a-zA-Z]{3,}", text.lower())


def _cosine_sparse(vec_a: dict[str, float], vec_b: dict[str, float]) -> float:
    if not vec_a or not vec_b:
        return 0.0
    common = set(vec_a) & set(vec_b)
    dot = sum(vec_a[t] * vec_b[t] for t in common)
    norm_a = math.sqrt(sum(v * v for v in vec_a.values()))
    norm_b = math.sqrt(sum(v * v for v in vec_b.values()))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def _cosine_dense(vec_a: list[float], vec_b: list[float]) -> float:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


class RAGStore:
    """Local vector store: embedding search when available, else TF-IDF."""

    CHUNK_FILE = "rag_chunks.json"
    INDEX_FILE = "rag_index.json"
    EMBEDDINGS_FILE = "rag_embeddings.json"

    def __init__(self, index_dir: Path):
        self.index_dir = Path(index_dir)
        self.chunks: list[dict] = []
        self.idf: dict[str, float] = {}
        self.vectors: list[dict[str, float]] = []
        self.embedding_vectors: list[list[float]] = []
        self.embedding_model: str = ""
        self.search_mode: str = "tfidf"

    @property
    def chunk_count(self) -> int:
        return len(self.chunks)

    @property
    def has_embeddings(self) -> bool:
        return bool(self.embedding_vectors) and len(self.embedding_vectors) == len(self.chunks)

    def build_from_framework_index(
        self, framework_index: dict, project_settings: dict | None = None
    ) -> int:
        """Create searchable chunks; build embeddings when project settings allow."""
        self.chunks = []

        for feat in framework_index.get("features", []):
            scenario_text = " ".join(
                f"{s.get('type', '')} {s.get('name', '')}" for s in feat.get("scenarios", [])
            )
            step_text = " ".join(
                f"{s.get('keyword', '')} {s.get('text', '')}" for s in feat.get("steps", [])
            )
            text = f"feature {feat.get('file', '')} {scenario_text} {step_text} {feat.get('preview', '')[:800]}"
            self.chunks.append({
                "id": f"feature:{feat.get('file', '')}",
                "type": "feature",
                "file": feat.get("file", ""),
                "className": "",
                "text": text,
                "preview": feat.get("preview", "")[:600],
            })

        for sd in framework_index.get("stepDefinitions", []):
            steps_text = " ".join(s.get("pattern", "") for s in sd.get("steps", []))
            text = (
                f"step definition {sd.get('file', '')} class {sd.get('className', '')} "
                f"{steps_text} {sd.get('preview', '')[:800]}"
            )
            self.chunks.append({
                "id": f"stepDef:{sd.get('file', '')}",
                "type": "stepDef",
                "file": sd.get("file", ""),
                "className": sd.get("className", ""),
                "text": text,
                "preview": sd.get("preview", "")[:600],
                "steps": sd.get("steps", [])[:20],
            })

        for po in framework_index.get("pageObjects", []):
            methods_text = " ".join(po.get("methods", []))
            text = (
                f"page object {po.get('file', '')} class {po.get('className', '')} "
                f"methods {methods_text} {po.get('preview', '')[:800]}"
            )
            self.chunks.append({
                "id": f"pageObject:{po.get('file', '')}",
                "type": "pageObject",
                "file": po.get("file", ""),
                "className": po.get("className", ""),
                "text": text,
                "preview": po.get("preview", "")[:600],
                "methods": po.get("methods", [])[:30],
            })

        for step in framework_index.get("astRegistry", {}).get("steps", []):
            text = (
                f"cucumber step {step.get('annotation', '')} {step.get('pattern', '')} "
                f"class {step.get('className', '')} method {step.get('methodName', '')} "
                f"file {step.get('file', '')}"
            )
            self.chunks.append({
                "id": f"astStep:{step.get('file', '')}:{step.get('methodName', '')}:{step.get('pattern', '')}",
                "type": "astStep",
                "file": step.get("file", ""),
                "className": step.get("className", ""),
                "text": text,
                "preview": step.get("signature", ""),
                "pattern": step.get("pattern", ""),
                "methodName": step.get("methodName", ""),
            })

        self._build_tfidf_vectors()
        if project_settings:
            self._build_embeddings(project_settings)
        else:
            self.search_mode = "embeddings" if self.has_embeddings else "tfidf"
        return len(self.chunks)

    def _build_tfidf_vectors(self):
        """Compute TF-IDF vectors for all chunks (fallback search)."""
        doc_tokens = [_tokenize(c["text"]) for c in self.chunks]
        df: Counter[str] = Counter()
        for tokens in doc_tokens:
            for term in set(tokens):
                df[term] += 1

        n_docs = max(len(self.chunks), 1)
        self.idf = {term: math.log((1 + n_docs) / (1 + count)) + 1 for term, count in df.items()}

        self.vectors = []
        for tokens in doc_tokens:
            tf = Counter(tokens)
            total = len(tokens) or 1
            vec = {}
            for term, count in tf.items():
                if term in self.idf:
                    vec[term] = (count / total) * self.idf[term]
            self.vectors.append(vec)

    def _build_embeddings(self, project_settings: dict):
        """Build dense embeddings via Azure/OpenAI; keep TF-IDF as fallback."""
        texts = [c.get("text", "") for c in self.chunks]
        vectors, model_label = embed_texts(texts, project_settings)
        if vectors and len(vectors) == len(self.chunks):
            self.embedding_vectors = vectors
            self.embedding_model = model_label
            self.search_mode = "embeddings"
        else:
            self.embedding_vectors = []
            self.embedding_model = model_label or "tfidf-fallback"
            self.search_mode = "tfidf"

    def search(
        self,
        query: str,
        top_k: int = 8,
        min_score: float = 0.01,
        project_settings: dict | None = None,
    ) -> list[dict]:
        """Return top-k chunks ranked by semantic similarity."""
        if not self.chunks:
            return []

        if self.has_embeddings:
            return self._search_embeddings(query, top_k, min_score, project_settings)

        return self._search_tfidf(query, top_k, min_score)

    def _search_embeddings(
        self,
        query: str,
        top_k: int,
        min_score: float,
        project_settings: dict | None,
    ) -> list[dict]:
        query_vec = None
        if project_settings:
            query_vec, _ = embed_query(query, project_settings)

        if not query_vec:
            return self._search_tfidf(query, top_k, min_score)

        scored = []
        for idx, doc_vec in enumerate(self.embedding_vectors):
            score = _cosine_dense(query_vec, doc_vec)
            if score >= min_score:
                result = dict(self.chunks[idx])
                result["score"] = round(score, 4)
                result["searchBackend"] = "embeddings"
                scored.append(result)

        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:top_k]

    def _search_tfidf(self, query: str, top_k: int, min_score: float) -> list[dict]:
        if not self.vectors:
            return []

        query_tokens = _tokenize(query)
        if not query_tokens:
            return []

        tf = Counter(query_tokens)
        total = len(query_tokens)
        query_vec = {}
        for term, count in tf.items():
            if term in self.idf:
                query_vec[term] = (count / total) * self.idf[term]

        scored = []
        for idx, doc_vec in enumerate(self.vectors):
            score = _cosine_sparse(query_vec, doc_vec)
            if score >= min_score:
                result = dict(self.chunks[idx])
                result["score"] = round(score, 4)
                result["searchBackend"] = "tfidf"
                scored.append(result)

        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:top_k]

    def save(self):
        """Persist chunks, TF-IDF index, and optional embeddings."""
        self.index_dir.mkdir(parents=True, exist_ok=True)
        with open(self.index_dir / self.CHUNK_FILE, "w", encoding="utf-8") as f:
            json.dump(self.chunks, f, indent=2, ensure_ascii=False)
        with open(self.index_dir / self.INDEX_FILE, "w", encoding="utf-8") as f:
            json.dump({
                "idf": self.idf,
                "vectors": self.vectors,
                "searchMode": self.search_mode,
                "embeddingModel": self.embedding_model,
            }, f)
        if self.has_embeddings:
            with open(self.index_dir / self.EMBEDDINGS_FILE, "w", encoding="utf-8") as f:
                json.dump({
                    "model": self.embedding_model,
                    "vectors": self.embedding_vectors,
                }, f)
        elif (self.index_dir / self.EMBEDDINGS_FILE).exists():
            (self.index_dir / self.EMBEDDINGS_FILE).unlink()

    def load(self) -> bool:
        """Load persisted RAG data; returns False if chunks are missing."""
        chunk_path = self.index_dir / self.CHUNK_FILE
        index_path = self.index_dir / self.INDEX_FILE
        if not chunk_path.exists():
            return False

        with open(chunk_path, "r", encoding="utf-8") as f:
            self.chunks = json.load(f)

        self.idf = {}
        self.vectors = []
        self.embedding_vectors = []
        self.embedding_model = ""
        self.search_mode = "tfidf"

        if index_path.exists():
            with open(index_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                self.idf = data.get("idf", {})
                self.vectors = data.get("vectors", [])
                self.search_mode = data.get("searchMode", "tfidf")
                self.embedding_model = data.get("embeddingModel", "")

        emb_path = self.index_dir / self.EMBEDDINGS_FILE
        if emb_path.exists():
            with open(emb_path, "r", encoding="utf-8") as f:
                emb_data = json.load(f)
                self.embedding_vectors = emb_data.get("vectors", [])
                self.embedding_model = emb_data.get("model", self.embedding_model)
                if self.has_embeddings:
                    self.search_mode = "embeddings"

        if not self.vectors and self.chunks:
            self._build_tfidf_vectors()

        return bool(self.chunks)

    def ensure_embeddings(self, project_settings: dict) -> bool:
        """Build embeddings for an already-loaded chunk set if missing."""
        if self.has_embeddings or not self.chunks:
            return self.has_embeddings
        self._build_embeddings(project_settings)
        if self.has_embeddings:
            self.save()
        return self.has_embeddings

    def rebuild_from_framework_index(
        self, framework_index: dict, project_settings: dict | None = None
    ) -> int:
        """Replace all chunks from framework index (used after incremental file patch)."""
        return self.build_from_framework_index(framework_index, project_settings)

    def stats(self) -> dict:
        """Summary for UI / sync status."""
        return {
            "chunkCount": len(self.chunks),
            "searchMode": self.search_mode,
            "embeddingModel": self.embedding_model,
            "hasEmbeddings": self.has_embeddings,
        }
