"""Framework Hub chatbot: RAG + index context + LLM answers about the automation framework."""

from __future__ import annotations

from typing import Any

from FrameworkProfile.indexer import FrameworkIndexer
from FrameworkProfile.ast_parser import match_steps_to_story
from FrameworkProfile.knowledge_graph import KnowledgeGraphStore, format_knowledge_graph_for_llm


MAX_RAG_HITS = 10
MAX_HISTORY_TURNS = 6
MAX_CONTEXT_CHARS = 28000

SYSTEM_PROMPT = """You are a helpful automation framework assistant for a BDD/Cucumber test project.

You answer questions using ONLY the framework context provided below (indexed features, step definitions, page objects, RAG retrieval).

Rules:
- Answer the user's question directly in clear prose (lists or short paragraphs as needed).
- Mention specific file paths, scenario names, or step patterns inline when they support your answer.
- Do not append a separate "Sources" section or raw file listing at the end.
- If the context does not contain enough information, say what is missing and suggest syncing Framework Hub or rephrasing.
- Be concise and practical for QA engineers.
- Do not invent files or steps that are not in the context.
- For "how to automate X" questions, point to existing reusable steps and page objects first.
"""


def _format_index_summary(index: dict | None) -> str:
    if not index:
        return "Framework index: not synced yet."
    return (
        f"Framework index summary:\n"
        f"- Features: {len(index.get('features', []))}\n"
        f"- Step definition files: {len(index.get('stepDefinitions', []))}\n"
        f"- Page object files: {len(index.get('pageObjects', []))}\n"
        f"- AST steps: {len((index.get('astRegistry') or {}).get('steps', []))}\n"
        f"- Synced at: {index.get('syncedAt', 'unknown')}\n"
        f"- Repo path (resolved): {index.get('repoPath', 'n/a')}"
    )


def _format_rag_hits(hits: list[dict]) -> str:
    if not hits:
        return ""
    parts = ["=== RAG matches ==="]
    for hit in hits:
        parts.append(
            f"[{hit.get('type', '?')}] score={hit.get('score', 0):.3f} | "
            f"{hit.get('file', '')} | {hit.get('preview', '')[:400]}"
        )
    return "\n".join(parts)


def _format_ast_hits(index: dict, question: str) -> str:
    registry = (index.get("astRegistry") or {}).get("steps") or []
    if not registry:
        return ""
    matched = match_steps_to_story(question, registry, top_k=8)
    if not matched:
        return ""
    lines = ["=== Matching Cucumber step definitions (AST) ==="]
    for step in matched:
        lines.append(
            f"@{step.get('annotation', '')}(\"{step.get('pattern', '')}\") "
            f"→ {step.get('className', '')}.{step.get('methodName', '')} "
            f"({step.get('file', '')})"
        )
    return "\n".join(lines)


def _format_feature_keyword_hits(index: dict, question: str, limit: int = 8) -> str:
    words = {w.lower() for w in question.split() if len(w) > 3}
    if not words:
        return ""
    hits = []
    for feat in index.get("features", []):
        file_path = feat.get("file", "")
        blob = file_path + " " + " ".join(
            sc.get("name", "") for sc in feat.get("scenarios", [])[:20]
        )
        blob_lower = blob.lower()
        score = sum(1 for w in words if w in blob_lower)
        if score > 0:
            scenarios = [sc.get("name", "") for sc in feat.get("scenarios", [])[:6]]
            hits.append((score, file_path, scenarios))
    hits.sort(key=lambda x: -x[0])
    if not hits:
        return ""
    lines = ["=== Feature files (keyword match) ==="]
    for _, path, scenarios in hits[:limit]:
        sc = ", ".join(scenarios[:4]) or "(see file)"
        lines.append(f"{path}: {sc}")
    return "\n".join(lines)


def build_framework_chat_context(
    question: str,
    project_name: str,
    profile: dict,
    settings: dict,
    indexer: FrameworkIndexer,
) -> tuple[str, list[dict]]:
    """Assemble retrieval context and source list for the chatbot."""
    index = indexer.load_index()
    sources: list[dict] = []

    sections = [
        f"Project: {project_name}",
        f"Framework type: {profile.get('frameworkType', 'unknown')}",
        _format_index_summary(index),
    ]

    if profile.get("featurePath"):
        sections.append(
            f"Framework paths: features={profile.get('featurePath')}, "
            f"steps={profile.get('stepDefPath')}, pages={profile.get('pageObjectPath')}"
        )

    if not index:
        sections.append(
            "No framework index on this server. User should run Framework Hub → Sync first."
        )
        return "\n\n".join(sections), sources

    rag = indexer.get_rag_store(settings)
    if rag and rag.chunk_count > 0:
        hits = rag.search(question, top_k=MAX_RAG_HITS, project_settings=settings)
        rag_text = _format_rag_hits(hits)
        if rag_text:
            sections.append(rag_text)
        for hit in hits:
            sources.append({
                "type": hit.get("type", ""),
                "file": hit.get("file", ""),
                "score": hit.get("score", 0),
                "preview": (hit.get("preview") or "")[:200],
            })

    ast_text = _format_ast_hits(index, question)
    if ast_text:
        sections.append(ast_text)

    kw_text = _format_feature_keyword_hits(index, question)
    if kw_text:
        sections.append(kw_text)

    try:
        kg_store = indexer.get_knowledge_graph()
        if kg_store and kg_store.graph:
            kg_blob = format_knowledge_graph_for_llm(kg_store.graph, question)
            if kg_blob:
                sections.append(kg_blob)
    except Exception:
        pass

    context = "\n\n".join(sections)
    if len(context) > MAX_CONTEXT_CHARS:
        context = context[:MAX_CONTEXT_CHARS] + "\n...(truncated)"
    return context, sources


def format_chat_history(history: list[dict] | None) -> str:
    """Format prior turns for the LLM prompt."""
    if not history:
        return ""
    lines = ["=== Conversation history ==="]
    for turn in history[-MAX_HISTORY_TURNS:]:
        role = turn.get("role", "user")
        content = (turn.get("content") or "").strip()
        if content:
            lines.append(f"{role.upper()}: {content}")
    return "\n".join(lines)


def build_chat_prompt(
    question: str,
    context: str,
    history: list[dict] | None = None,
) -> tuple[str, str]:
    """Return (system_prompt, human_prompt) for LLM invocation."""
    history_block = format_chat_history(history)
    human_parts = [
        "Use the framework context below to answer the user's question.",
        "",
        context,
    ]
    if history_block:
        human_parts.extend(["", history_block])
    human_parts.extend(["", f"USER QUESTION: {question}", "", "ASSISTANT:"])
    return SYSTEM_PROMPT, "\n".join(human_parts)
