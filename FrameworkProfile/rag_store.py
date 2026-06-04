"""TF-IDF vector store for semantic retrieval of framework artifacts."""

import json
import math
import re
from collections import Counter
from pathlib import Path


def _tokenize(text: str) -> list[str]:
    """Lowercase word tokens (min length 3)."""
    return re.findall(r"[a-zA-Z]{3,}", text.lower())


class RAGStore:
    """Local TF-IDF index over framework chunks — no external API required."""

    CHUNK_FILE = "rag_chunks.json"
    INDEX_FILE = "rag_index.json"

    def __init__(self, index_dir: Path):
        self.index_dir = Path(index_dir)
        self.chunks: list[dict] = []
        self.idf: dict[str, float] = {}
        self.vectors: list[dict[str, float]] = []

    def build_from_framework_index(self, framework_index: dict) -> int:
        """Create searchable chunks from a framework index dict."""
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

        self._build_vectors()
        return len(self.chunks)

    def _build_vectors(self):
        """Compute TF-IDF vectors for all chunks."""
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

    def search(self, query: str, top_k: int = 8, min_score: float = 0.01) -> list[dict]:
        """Return top-k chunks ranked by cosine similarity to the query."""
        if not self.chunks or not self.vectors:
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
            score = _cosine_similarity(query_vec, doc_vec)
            if score >= min_score:
                result = dict(self.chunks[idx])
                result["score"] = round(score, 4)
                scored.append(result)

        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:top_k]

    def save(self):
        """Persist chunks and TF-IDF index to disk."""
        self.index_dir.mkdir(parents=True, exist_ok=True)
        with open(self.index_dir / self.CHUNK_FILE, "w", encoding="utf-8") as f:
            json.dump(self.chunks, f, indent=2, ensure_ascii=False)
        with open(self.index_dir / self.INDEX_FILE, "w", encoding="utf-8") as f:
            json.dump({"idf": self.idf, "vectors": self.vectors}, f)

    def load(self) -> bool:
        """Load persisted RAG index; returns False if missing."""
        chunk_path = self.index_dir / self.CHUNK_FILE
        index_path = self.index_dir / self.INDEX_FILE
        if not chunk_path.exists() or not index_path.exists():
            return False
        with open(chunk_path, "r", encoding="utf-8") as f:
            self.chunks = json.load(f)
        with open(index_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            self.idf = data.get("idf", {})
            self.vectors = data.get("vectors", [])
        return bool(self.chunks)

    @property
    def chunk_count(self) -> int:
        return len(self.chunks)


def _cosine_similarity(vec_a: dict[str, float], vec_b: dict[str, float]) -> float:
    if not vec_a or not vec_b:
        return 0.0
    common = set(vec_a) & set(vec_b)
    dot = sum(vec_a[t] * vec_b[t] for t in common)
    norm_a = math.sqrt(sum(v * v for v in vec_a.values()))
    norm_b = math.sqrt(sum(v * v for v in vec_b.values()))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)
