"""Incremental framework index updates after apply (patch only changed files)."""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from FrameworkProfile.indexer import FrameworkIndexer
from FrameworkProfile.knowledge_graph import build_and_save_knowledge_graph
from FrameworkProfile.rag_store import RAGStore


def patch_index_after_apply(
    project_name: str,
    profile: dict,
    changed_paths: list[str],
    project_settings: dict | None = None,
    rebuild_graph: bool = False,
) -> dict:
    """
    Update index, RAG chunks, and optionally knowledge graph for specific files only.
    Returns stats dict.
    """
    changed_paths = [p.replace("\\", "/") for p in (changed_paths or []) if p]
    if not changed_paths:
        return {"patchedFiles": 0, "message": "No files to patch"}

    indexer = FrameworkIndexer(project_name, profile)
    index = indexer.load_index()
    if not index:
        result = indexer.sync(quick=True, project_settings=project_settings)
        return {**result.get("stats", {}), "patchedFiles": len(changed_paths), "mode": "full_sync"}

    repo_path = profile.get("repoPath", "").strip()
    stats = indexer.patch_files(index, changed_paths, repo_path, project_settings)

    index["syncedAt"] = datetime.now(timezone.utc).isoformat()
    index["lastPatchAt"] = index["syncedAt"]
    index["lastPatchedFiles"] = changed_paths[:20]

    indexer.index_dir.mkdir(parents=True, exist_ok=True)
    with open(indexer.index_file, "w", encoding="utf-8") as f:
        json.dump(index, f, indent=2, ensure_ascii=False)

    if rebuild_graph:
        build_and_save_knowledge_graph(indexer.index_dir, index, repo_path)
    else:
        index["knowledgeGraphStale"] = True

    stats["patchedFiles"] = len(changed_paths)
    stats["mode"] = "incremental"
    return stats


def patch_index_background(
    project_name: str,
    profile: dict,
    changed_paths: list[str],
    project_settings: dict | None = None,
    clear_runtime=None,
):
    """Run incremental patch in a daemon thread; optional runtime cache clear callback."""

    def _run():
        try:
            patch_index_after_apply(
                project_name, profile, changed_paths, project_settings, rebuild_graph=False
            )
            if clear_runtime:
                clear_runtime(project_name)
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()
