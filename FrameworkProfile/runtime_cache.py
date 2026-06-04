"""Per-project cached framework index and RAG store for faster parallel generation."""

import threading

from FrameworkProfile.context_builder import FrameworkContextBuilder
from FrameworkProfile.indexer import FrameworkIndexer
from FrameworkProfile.knowledge_graph import KnowledgeGraphStore


class FrameworkRuntime:
    """Loaded index + RAG vectors for one project (reuse across stories)."""

    def __init__(self, project_name: str, profile: dict, project_settings: dict | None = None):
        self.project_name = project_name
        self.profile = profile
        self.project_settings = project_settings or {}
        self.builder = FrameworkContextBuilder(project_name, profile, project_settings)
        indexer = FrameworkIndexer(project_name, profile)
        self.index = indexer.load_index()
        self.rag = indexer.get_rag_store(self.project_settings)
        self.knowledge_graph = indexer.get_knowledge_graph()

    def build_context(
        self, user_story_text: str, story_key: str = "", target_overrides: dict | None = None
    ) -> str:
        """Build LLM context using cached index/RAG (story-specific retrieval only)."""
        catalog = {}
        try:
            catalog = FrameworkIndexer(self.project_name, self.profile).get_file_catalog()
        except Exception:
            pass
        return self.builder.build_context_with_assets(
            user_story_text,
            self.index,
            self.rag,
            catalog=catalog,
            story_key=story_key,
            knowledge_graph=self.knowledge_graph,
            target_overrides=target_overrides,
        )


_runtime_by_project: dict[str, FrameworkRuntime] = {}
_runtime_lock = threading.Lock()


def get_framework_runtime(
    project_name: str, profile: dict, project_settings: dict | None = None
) -> FrameworkRuntime:
    """Return cached runtime for a project, loading index/RAG once per process."""
    with _runtime_lock:
        cached = _runtime_by_project.get(project_name)
        if cached is None:
            cached = FrameworkRuntime(project_name, profile, project_settings)
            _runtime_by_project[project_name] = cached
        return cached


def clear_framework_runtime(project_name: str | None = None):
    """Drop cached runtime after framework sync."""
    with _runtime_lock:
        if project_name:
            _runtime_by_project.pop(project_name, None)
        else:
            _runtime_by_project.clear()
