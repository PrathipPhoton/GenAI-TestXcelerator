"""Project-scoped text embeddings for semantic RAG (Azure OpenAI / OpenAI)."""

import os
import re
from typing import Any

import httpx

EMBEDDING_BATCH_SIZE = 32
MAX_EMBED_CHARS = 6000
DEFAULT_AZURE_EMBEDDING_DEPLOYMENT = "text-embedding-ada-002"
DEFAULT_OPENAI_EMBEDDING_MODEL = "text-embedding-3-small"


def _truncate(text: str, limit: int = MAX_EMBED_CHARS) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit]


def _azure_embedding_settings(settings: dict) -> dict | None:
    endpoint = (settings.get("azureEndpoint") or "").strip().rstrip("/")
    api_key = (settings.get("azureApiKey") or "").strip()
    if not endpoint or not api_key:
        return None
    return {
        "endpoint": endpoint,
        "api_key": api_key,
        "api_version": (settings.get("azureVersion") or "2024-02-01").strip(),
        "deployment": (
            settings.get("azureEmbeddingDeployment")
            or settings.get("azureEmbeddingModel")
            or DEFAULT_AZURE_EMBEDDING_DEPLOYMENT
        ).strip(),
    }


def _openai_embedding_settings(settings: dict) -> dict | None:
    api_key = (settings.get("openAIApiKey") or "").strip()
    if not api_key:
        return None
    endpoint = (settings.get("openAIEndpoint") or "https://api.openai.com/v1").strip().rstrip("/")
    return {
        "endpoint": endpoint,
        "api_key": api_key,
        "model": (settings.get("openAIEmbeddingModel") or DEFAULT_OPENAI_EMBEDDING_MODEL).strip(),
    }


def embedding_provider_label(settings: dict) -> str:
    """Human-readable label for which embedding backend is configured."""
    if _azure_embedding_settings(settings):
        cfg = _azure_embedding_settings(settings)
        return f"azure:{cfg['deployment']}"
    if _openai_embedding_settings(settings):
        cfg = _openai_embedding_settings(settings)
        return f"openai:{cfg['model']}"
    return "tfidf-only"


def embed_texts(texts: list[str], settings: dict) -> tuple[list[list[float]] | None, str]:
    """
    Embed a list of texts using project LLM settings.

    Returns (vectors, model_label). vectors is None if embeddings are unavailable.
    """
    cleaned = [_truncate(t) for t in texts if (t or "").strip()]
    if not cleaned:
        return [], "none"

    azure = _azure_embedding_settings(settings)
    if azure:
        try:
            vectors = _embed_azure_openai(cleaned, azure)
            return vectors, f"azure:{azure['deployment']}"
        except Exception:
            pass

    openai_cfg = _openai_embedding_settings(settings)
    if openai_cfg:
        try:
            vectors = _embed_openai_compatible(cleaned, openai_cfg)
            return vectors, f"openai:{openai_cfg['model']}"
        except Exception:
            pass

    return None, "tfidf-fallback"


def _embed_azure_openai(texts: list[str], cfg: dict) -> list[list[float]]:
    url = (
        f"{cfg['endpoint']}/openai/deployments/{cfg['deployment']}/embeddings"
        f"?api-version={cfg['api_version']}"
    )
    return _post_embeddings(url, cfg["api_key"], texts, use_azure=True)


def _embed_openai_compatible(texts: list[str], cfg: dict) -> list[list[float]]:
    url = f"{cfg['endpoint']}/embeddings"
    return _post_embeddings(url, cfg["api_key"], texts, model=cfg["model"], use_azure=False)


def _post_embeddings(
    url: str,
    api_key: str,
    texts: list[str],
    model: str | None = None,
    use_azure: bool = False,
) -> list[list[float]]:
    headers = {
        "api-key" if use_azure else "Authorization": (
            api_key if use_azure else f"Bearer {api_key}"
        ),
        "Content-Type": "application/json",
    }

    all_vectors: list[list[float]] = []
    client = httpx.Client(verify=False, timeout=120.0)
    try:
        for i in range(0, len(texts), EMBEDDING_BATCH_SIZE):
            batch = texts[i : i + EMBEDDING_BATCH_SIZE]
            body: dict[str, Any] = {"input": batch}
            if model and not use_azure:
                body["model"] = model

            resp = client.post(url, headers=headers, json=body)
            resp.raise_for_status()
            data = resp.json()
            items = sorted(data.get("data", []), key=lambda x: x.get("index", 0))
            for item in items:
                vec = item.get("embedding")
                if not vec:
                    raise ValueError("Empty embedding in API response")
                all_vectors.append([float(v) for v in vec])
    finally:
        client.close()

    if len(all_vectors) != len(texts):
        raise ValueError(f"Expected {len(texts)} embeddings, got {len(all_vectors)}")
    return all_vectors


def embed_query(query: str, settings: dict) -> tuple[list[float] | None, str]:
    """Embed a single query string."""
    vectors, label = embed_texts([query], settings)
    if not vectors:
        return None, label
    return vectors[0], label
