"""Index client automation framework repos for LLM context and change planning."""

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from FrameworkProfile.templates import get_template
from FrameworkProfile.history_store import HistoryStore
from FrameworkProfile.ast_parser import (
    parse_java_files_from_index,
    build_step_registry,
    build_page_object_registry,
)
from FrameworkProfile.rag_store import RAGStore
from FrameworkProfile.knowledge_graph import build_and_save_knowledge_graph, KnowledgeGraphStore


STEP_PATTERN = re.compile(
    r'@(Given|When|Then|And|But)\s*\(\s*"([^"]+)"\s*\)',
    re.MULTILINE,
)
CLASS_PATTERN = re.compile(r'class\s+(\w+)')
METHOD_PATTERN = re.compile(
    r'(?:public|private|protected)\s+(?:static\s+)?[\w<>\[\],\s]+\s+(\w+)\s*\([^)]*\)',
    re.MULTILINE,
)
GHERKIN_STEP_PATTERN = re.compile(
    r'^\s*(Given|When|Then|And|But)\s+(.+)$',
    re.MULTILINE | re.IGNORECASE,
)
SCENARIO_PATTERN = re.compile(
    r'^\s*(Scenario(?: Outline)?|Background):\s*(.+)$',
    re.MULTILINE | re.IGNORECASE,
)
INDEXABLE_EXTENSIONS = {
    ".feature", ".java", ".ts", ".js", ".py", ".robot", ".spec.ts",
    ".jsx", ".tsx", ".kt", ".groovy", ".xml", ".properties", ".yaml", ".yml",
}
SKIP_DIRS = {".git", "node_modules", "target", "build", ".idea", "__pycache__", "bin", "out"}


class FrameworkIndexer:
    """Walks a local repo and builds a searchable index of features, steps, and page objects."""
    INDEX_ROOT = "FrameworkIndex"

    def __init__(self, project_name: str, framework_profile: dict):
        """Initialize indexer for a project using its framework profile."""
        self.project_name = project_name
        self.profile = framework_profile
        self.template = get_template(framework_profile.get("frameworkType", "custom"))
        self.index_dir = Path(self.INDEX_ROOT) / self._safe_name(project_name)
        self.index_file = self.index_dir / "index.json"

    @staticmethod
    def _safe_name(name: str) -> str:
        """Sanitize project name for use as a filesystem directory."""
        return re.sub(r'[^\w\-]', '_', name)

    def _repo_available(self) -> bool:
        repo_path = self.profile.get("repoPath", "").strip()
        return bool(repo_path) and os.path.isdir(repo_path)

    def sync(self, quick: bool = False, project_settings: dict | None = None) -> dict:
        """Scan the repo and persist a JSON index; quick mode limits the walk to framework roots."""
        repo_path = self.profile.get("repoPath", "").strip()
        if not repo_path and not self.profile.get("indexOnly"):
            raise ValueError("Framework repo path is not configured.")
        if not self._repo_available():
            existing = self.load_index()
            if self.profile.get("indexOnly") and existing:
                from FrameworkProfile.profile_loader import index_only_sync_message
                stats = self.get_stats()
                stats["indexOnly"] = True
                stats["indexSource"] = "deployed"
                stats["message"] = index_only_sync_message(self.project_name)
                return {"index": existing, "stats": stats}
            from FrameworkProfile.profile_loader import framework_sync_blocked_message
            raise ValueError(framework_sync_blocked_message(self.profile, self.project_name))

        index = {
            "project": self.project_name,
            "frameworkType": self.profile.get("frameworkType"),
            "repoPath": repo_path,
            "syncedAt": datetime.now(timezone.utc).isoformat(),
            "features": [],
            "stepDefinitions": [],
            "pageObjects": [],
            "supportFiles": [],
            "fileCatalog": {},
            "quickSync": quick,
        }

        ext_feature = self.profile.get("extensions", {}).get("feature", ".feature")
        ext_step = self.profile.get("extensions", {}).get("stepDef", ".java")
        ext_page = self.profile.get("extensions", {}).get("pageObject", ".java")

        feature_root = self._resolve_path(repo_path, self.profile.get("featurePath"))
        step_root = self._resolve_path(repo_path, self.profile.get("stepDefPath"))
        page_root = self._resolve_path(repo_path, self.profile.get("pageObjectPath"))
        support_root = self._resolve_path(repo_path, self.profile.get("supportPath"))

        if quick:
            index["fileCatalog"] = self._build_lightweight_catalog(
                repo_path, feature_root, step_root, page_root, support_root
            )
        else:
            index["fileCatalog"] = self._build_full_catalog(repo_path, include_content=False)

        if feature_root:
            index["features"] = self._index_features(feature_root, repo_path, ext_feature)
        if step_root:
            index["stepDefinitions"] = self._index_step_defs(step_root, repo_path, ext_step)
        if page_root:
            index["pageObjects"] = self._index_page_objects(page_root, repo_path, ext_page)
        if support_root:
            index["supportFiles"] = self._index_support(support_root, repo_path)

        self._enrich_catalog_from_index(index)

        index["astRegistry"] = self._build_ast_registry(
            repo_path, index["stepDefinitions"], index["pageObjects"], ext_step
        )

        rag = RAGStore(self.index_dir)
        rag_count = rag.build_from_framework_index(index, project_settings)
        rag.save()
        index["ragChunkCount"] = rag_count
        index["ragSearchMode"] = rag.search_mode
        index["ragEmbeddingModel"] = rag.embedding_model

        kg_store = build_and_save_knowledge_graph(self.index_dir, index, repo_path)
        index["knowledgeGraphNodes"] = kg_store.node_count
        index["knowledgeGraphEdges"] = kg_store.edge_count

        self.index_dir.mkdir(parents=True, exist_ok=True)
        with open(self.index_file, "w", encoding="utf-8") as f:
            json.dump(index, f, indent=2, ensure_ascii=False)

        stats = {
            "featureCount": len(index["features"]),
            "stepDefCount": len(index["stepDefinitions"]),
            "pageObjectCount": len(index["pageObjects"]),
            "supportFileCount": len(index["supportFiles"]),
            "catalogFileCount": len(index.get("fileCatalog", {})),
            "totalSteps": sum(len(s.get("steps", [])) for s in index["stepDefinitions"]),
            "astStepCount": len(index.get("astRegistry", {}).get("steps", [])),
            "astPageObjectCount": len(index.get("astRegistry", {}).get("pageObjects", [])),
            "ragChunkCount": index.get("ragChunkCount", 0),
            "ragSearchMode": index.get("ragSearchMode", "tfidf"),
            "ragEmbeddingModel": index.get("ragEmbeddingModel", ""),
            "knowledgeGraphNodes": index.get("knowledgeGraphNodes", 0),
            "knowledgeGraphEdges": index.get("knowledgeGraphEdges", 0),
            "syncedAt": index["syncedAt"],
            "quickSync": quick,
        }

        history = HistoryStore(self.project_name)
        snapshot_id = history.save_sync_snapshot(index, stats)
        stats["snapshotId"] = snapshot_id

        return {"index": index, "stats": stats}

    def ensure_index(self, max_age_seconds: int = 3600) -> dict:
        """Load index or run a fast sync when missing, stale, or repo changed."""
        index = self.load_index()
        repo_path = self.profile.get("repoPath", "").strip()
        stale = True
        if index:
            synced_at = index.get("syncedAt")
            repo_match = index.get("repoPath") == repo_path
            if synced_at and repo_match:
                try:
                    synced_dt = datetime.fromisoformat(synced_at.replace("Z", "+00:00"))
                    age = (datetime.now(timezone.utc) - synced_dt).total_seconds()
                    stale = age > max_age_seconds
                except ValueError:
                    stale = True
            else:
                stale = True

        if not index or stale:
            if self._repo_available():
                return self.sync(quick=True)
            if index and self.profile.get("indexOnly"):
                stats = self.get_stats()
                stats["indexOnly"] = True
                stats["indexSource"] = "deployed"
                return {"index": index, "stats": stats}
            return self.sync(quick=True)
        stats = self.get_stats()
        if self.profile.get("indexOnly") and not self._repo_available():
            stats["indexOnly"] = True
            stats["indexSource"] = "deployed"
        return {"index": index, "stats": stats}

    def load_index(self) -> dict | None:
        """Load the persisted index JSON, or None if not yet synced."""
        if not self.index_file.exists():
            return None
        with open(self.index_file, "r", encoding="utf-8") as f:
            return json.load(f)

    def get_stats(self) -> dict:
        """Return summary counts from the current index."""
        index = self.load_index()
        if not index:
            return {"indexed": False}
        return {
            "indexed": True,
            "syncedAt": index.get("syncedAt"),
            "featureCount": len(index.get("features", [])),
            "stepDefCount": len(index.get("stepDefinitions", [])),
            "pageObjectCount": len(index.get("pageObjects", [])),
            "catalogFileCount": len(index.get("fileCatalog", {})),
            "totalSteps": sum(
                len(s.get("steps", [])) for s in index.get("stepDefinitions", [])
            ),
            "astStepCount": len(index.get("astRegistry", {}).get("steps", [])),
            "astPageObjectCount": len(index.get("astRegistry", {}).get("pageObjects", [])),
            "ragChunkCount": index.get("ragChunkCount", 0),
            "ragSearchMode": index.get("ragSearchMode", "tfidf"),
            "ragEmbeddingModel": index.get("ragEmbeddingModel", ""),
            "knowledgeGraphNodes": index.get("knowledgeGraphNodes", 0),
            "knowledgeGraphEdges": index.get("knowledgeGraphEdges", 0),
        }

    def get_knowledge_graph(self) -> KnowledgeGraphStore:
        """Load persisted Graphify knowledge graph for this project."""
        store = KnowledgeGraphStore(self.index_dir)
        if not store.load():
            index = self.load_index()
            if index:
                return build_and_save_knowledge_graph(
                    self.index_dir, index, self.profile.get("repoPath", "")
                )
        return store

    def get_rag_store(self, project_settings: dict | None = None) -> RAGStore:
        """Load the persisted RAG vector store for this project."""
        rag = RAGStore(self.index_dir)
        if not rag.load():
            index = self.load_index()
            if index:
                rag.build_from_framework_index(index, project_settings)
                rag.save()
        elif project_settings:
            if rag.ensure_embeddings(project_settings):
                rag.save()
        return rag

    def _build_ast_registry(
        self,
        repo_path: str,
        step_definitions: list,
        page_objects: list,
        ext_step: str,
    ) -> dict:
        """Parse Java files via AST and build step/page-object registries."""
        if ext_step != ".java":
            return {"steps": [], "pageObjects": [], "parseErrors": []}

        try:
            ast_entries = parse_java_files_from_index(
                repo_path, step_definitions, page_objects, ext_step
            )
        except Exception as exc:
            return {
                "steps": [],
                "pageObjects": [],
                "parseErrors": [{"file": "", "error": f"AST registry failed: {exc}"}],
            }
        parse_errors = [
            {"file": e.get("file"), "error": e.get("error")}
            for e in ast_entries if e.get("error")
        ]
        return {
            "steps": build_step_registry(ast_entries),
            "pageObjects": build_page_object_registry(ast_entries),
            "parseErrors": parse_errors[:20],
        }

    def list_target_candidates(self, artifact_type: str) -> list[dict]:
        """Return indexed file paths for feature / stepDef / pageObject picker UI."""
        index = self.load_index()
        if not index:
            return []

        if artifact_type == "feature":
            items = index.get("features", [])
            return [
                {"path": (i.get("file") or "").replace("\\", "/"), "label": i.get("file", "")}
                for i in items if i.get("file")
            ]
        if artifact_type == "stepDef":
            items = index.get("stepDefinitions", [])
            return [
                {
                    "path": (i.get("file") or "").replace("\\", "/"),
                    "label": f"{i.get('className', '')} — {i.get('file', '')}",
                }
                for i in items if i.get("file")
            ]
        if artifact_type == "pageObject":
            items = index.get("pageObjects", [])
            return [
                {
                    "path": (i.get("file") or "").replace("\\", "/"),
                    "label": f"{i.get('className', '')} — {i.get('file', '')}",
                }
                for i in items if i.get("file")
            ]
        return []

    def patch_files(
        self,
        index: dict,
        changed_paths: list[str],
        repo_path: str,
        project_settings: dict | None = None,
    ) -> dict:
        """Re-index only the given relative paths and refresh RAG + AST for those files."""
        changed_set = {p.replace("\\", "/") for p in changed_paths}
        ext_feature = self.profile.get("extensions", {}).get("feature", ".feature")
        ext_step = self.profile.get("extensions", {}).get("stepDef", ".java")
        ext_page = self.profile.get("extensions", {}).get("pageObject", ".java")

        for rel_path in changed_set:
            abs_path = os.path.join(repo_path, rel_path)
            if not os.path.isfile(abs_path):
                self._remove_file_from_index(index, rel_path)
                continue

            entry = self._index_single_file(rel_path, abs_path, repo_path, ext_feature, ext_step, ext_page)
            if not entry:
                continue

            category, record = entry
            index[category] = [
                item for item in index.get(category, [])
                if (item.get("file") or "").replace("\\", "/") != rel_path
            ]
            index[category].append(record)
            index.setdefault("fileCatalog", {})[rel_path] = self._catalog_entry_for_file(abs_path, rel_path)

        index["astRegistry"] = self._build_ast_registry(
            repo_path,
            index.get("stepDefinitions", []),
            index.get("pageObjects", []),
            ext_step,
        )

        rag = RAGStore(self.index_dir)
        if rag.load():
            rag.rebuild_from_framework_index(index, project_settings)
            rag.save()
        else:
            rag.build_from_framework_index(index, project_settings)
            rag.save()

        index["ragChunkCount"] = rag.chunk_count
        index["ragSearchMode"] = rag.search_mode
        index["ragEmbeddingModel"] = rag.embedding_model

        return {
            "featureCount": len(index.get("features", [])),
            "stepDefCount": len(index.get("stepDefinitions", [])),
            "pageObjectCount": len(index.get("pageObjects", [])),
            "astStepCount": len(index.get("astRegistry", {}).get("steps", [])),
            "ragChunkCount": index.get("ragChunkCount", 0),
        }

    def _remove_file_from_index(self, index: dict, rel_path: str) -> None:
        rel_path = rel_path.replace("\\", "/")
        for key in ("features", "stepDefinitions", "pageObjects"):
            index[key] = [
                item for item in index.get(key, [])
                if (item.get("file") or "").replace("\\", "/") != rel_path
            ]
        if rel_path in index.get("fileCatalog", {}):
            del index["fileCatalog"][rel_path]

    def _catalog_entry_for_file(self, abs_path: str, rel_path: str) -> dict:
        import hashlib
        try:
            with open(abs_path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
        except OSError:
            content = ""
        ext = os.path.splitext(rel_path)[1].lower()
        return {
            "hash": hashlib.sha256(content.encode("utf-8")).hexdigest()[:16],
            "size": len(content),
            "extension": ext,
            "type": self._infer_file_type(rel_path, ext),
        }

    def _index_single_file(
        self,
        rel_path: str,
        abs_path: str,
        repo_path: str,
        ext_feature: str,
        ext_step: str,
        ext_page: str,
    ) -> tuple[str, dict] | None:
        """Return (category_key, record) for one file path."""
        rel_path = rel_path.replace("\\", "/")
        if rel_path.endswith(ext_feature):
            records = self._index_features(os.path.dirname(abs_path), repo_path, ext_feature)
            for rec in records:
                if (rec.get("file") or "").replace("\\", "/") == rel_path:
                    return ("features", rec)
            return None
        if rel_path.endswith(ext_step):
            records = self._index_step_defs(os.path.dirname(abs_path), repo_path, ext_step)
            for rec in records:
                if (rec.get("file") or "").replace("\\", "/") == rel_path:
                    return ("stepDefinitions", rec)
            return None
        if rel_path.endswith(ext_page):
            records = self._index_page_objects(os.path.dirname(abs_path), repo_path, ext_page)
            for rec in records:
                if (rec.get("file") or "").replace("\\", "/") == rel_path:
                    return ("pageObjects", rec)
            return None
        return None

    def get_file_catalog(self) -> dict:
        """Return the file catalog map from the current index."""
        index = self.load_index()
        if not index:
            return {}
        return index.get("fileCatalog", {})

    def _build_full_catalog(self, repo_path: str, include_content: bool = False) -> dict:
        """Build a catalog of all indexable files under the repo root."""
        catalog = {}
        for dirpath, dirnames, filenames in os.walk(repo_path):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for filename in filenames:
                ext = os.path.splitext(filename)[1].lower()
                if ext not in INDEXABLE_EXTENSIONS and not filename.endswith(".spec.ts"):
                    continue
                filepath = os.path.join(dirpath, filename)
                rel_path = os.path.relpath(filepath, repo_path).replace("\\", "/")
                try:
                    with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
                        content = f.read()
                except OSError:
                    continue
                entry = {
                    "hash": hashlib.sha256(content.encode("utf-8")).hexdigest()[:16],
                    "size": len(content),
                    "extension": ext,
                    "type": self._infer_file_type(rel_path, ext),
                }
                if include_content:
                    entry["content"] = content
                catalog[rel_path] = entry
        return catalog

    def _build_lightweight_catalog(
        self, repo_path: str, feature_root, step_root, page_root, support_root
    ) -> dict:
        """Index only framework-relevant roots — much faster than full repo walk."""
        catalog = {}
        roots = [p for p in (feature_root, step_root, page_root, support_root) if p]
        seen = set()

        for root in roots:
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
                for filename in filenames:
                    ext = os.path.splitext(filename)[1].lower()
                    if ext not in INDEXABLE_EXTENSIONS and not filename.endswith(".spec.ts"):
                        continue
                    filepath = os.path.join(dirpath, filename)
                    rel_path = os.path.relpath(filepath, repo_path).replace("\\", "/")
                    if rel_path in seen:
                        continue
                    seen.add(rel_path)
                    try:
                        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
                            content = f.read()
                    except OSError:
                        continue
                    catalog[rel_path] = {
                        "hash": hashlib.sha256(content.encode("utf-8")).hexdigest()[:16],
                        "size": len(content),
                        "extension": ext,
                        "type": self._infer_file_type(rel_path, ext),
                    }
        return catalog

    @staticmethod
    def _infer_file_type(rel_path: str, ext: str) -> str:
        """Infer artifact type from path and extension."""
        lower = rel_path.lower()
        if ext == ".feature" or "feature" in lower:
            return "feature"
        if "step" in lower or "stepdef" in lower:
            return "stepDef"
        if "page" in lower:
            return "pageObject"
        if ext in (".java", ".ts", ".js", ".py", ".kt", ".groovy"):
            return "source"
        return "other"

    def _enrich_catalog_from_index(self, index: dict):
        """Add indexed artifact paths missing from the file catalog."""
        for category in ("features", "stepDefinitions", "pageObjects", "supportFiles"):
            for item in index.get(category, []):
                rel = item.get("file", "").replace("\\", "/")
                if rel and rel not in index["fileCatalog"]:
                    preview = item.get("preview", "")
                    index["fileCatalog"][rel] = {
                        "hash": hashlib.sha256(preview.encode("utf-8")).hexdigest()[:16],
                        "size": len(preview),
                        "type": category,
                    }

    @staticmethod
    def _resolve_path(repo_path: str, relative_path: str) -> str | None:
        """Resolve a relative framework path to an absolute directory if it exists."""
        if not relative_path:
            return None
        full = os.path.join(repo_path, relative_path)
        return full if os.path.isdir(full) else None

    def _index_features(self, root: str, repo_path: str, extension: str) -> list:
        """Extract scenarios and Gherkin steps from feature files."""
        results = []
        for dirpath, _, filenames in os.walk(root):
            for filename in filenames:
                if not filename.endswith(extension):
                    continue
                filepath = os.path.join(dirpath, filename)
                rel_path = os.path.relpath(filepath, repo_path)
                try:
                    with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
                        content = f.read()
                except OSError:
                    continue

                steps = [
                    {"keyword": m.group(1), "text": m.group(2).strip()}
                    for m in GHERKIN_STEP_PATTERN.finditer(content)
                ]
                scenarios = [
                    {"type": m.group(1), "name": m.group(2).strip()}
                    for m in SCENARIO_PATTERN.finditer(content)
                ]
                results.append({
                    "file": rel_path,
                    "scenarios": scenarios,
                    "steps": steps,
                    "preview": content[:1500],
                    "contentHash": hashlib.sha256(content.encode("utf-8")).hexdigest()[:16],
                })
        return results

    def _index_step_defs(self, root: str, repo_path: str, extension: str) -> list:
        """Extract Cucumber step annotations from step definition files."""
        results = []
        annotations = self.template.get("stepAnnotations", ["Given", "When", "Then"])
        for dirpath, _, filenames in os.walk(root):
            for filename in filenames:
                if not filename.endswith(extension):
                    continue
                filepath = os.path.join(dirpath, filename)
                rel_path = os.path.relpath(filepath, repo_path)
                try:
                    with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
                        content = f.read()
                except OSError:
                    continue

                class_match = CLASS_PATTERN.search(content)
                class_name = class_match.group(1) if class_match else filename

                steps = []
                if annotations:
                    for match in STEP_PATTERN.finditer(content):
                        steps.append({
                            "annotation": match.group(1),
                            "pattern": match.group(2),
                            "signature": f"@{match.group(1)}(\"{match.group(2)}\")",
                        })

                results.append({
                    "file": rel_path,
                    "className": class_name,
                    "steps": steps,
                    "preview": content[:2000],
                })
        return results

    def _index_page_objects(self, root: str, repo_path: str, extension: str) -> list:
        """Extract class names and methods from page object files."""
        results = []
        for dirpath, _, filenames in os.walk(root):
            for filename in filenames:
                if not filename.endswith(extension):
                    continue
                filepath = os.path.join(dirpath, filename)
                rel_path = os.path.relpath(filepath, repo_path)
                try:
                    with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
                        content = f.read()
                except OSError:
                    continue

                class_match = CLASS_PATTERN.search(content)
                class_name = class_match.group(1) if class_match else filename
                methods = [m.group(1) for m in METHOD_PATTERN.finditer(content)]

                results.append({
                    "file": rel_path,
                    "className": class_name,
                    "methods": methods[:50],
                    "preview": content[:2000],
                })
        return results

    def _index_support(self, root: str, repo_path: str) -> list:
        """Index hook and support files with content previews."""
        results = []
        for dirpath, _, filenames in os.walk(root):
            for filename in filenames:
                filepath = os.path.join(dirpath, filename)
                rel_path = os.path.relpath(filepath, repo_path)
                try:
                    with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
                        content = f.read()
                except OSError:
                    continue
                results.append({
                    "file": rel_path,
                    "preview": content[:1000],
                })
        return results
