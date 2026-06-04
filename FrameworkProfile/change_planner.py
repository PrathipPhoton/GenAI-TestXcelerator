"""Plan create/update actions for generated automation artifacts against a local repo."""

import os

from FrameworkProfile.change_parser import (
    parse_generated_content,
    extract_story_key,
    make_diff,
    content_hash,
)
from FrameworkProfile.smart_merge import resolve_smart_target, merge_content_smart


class ChangePlanner:
    """Maps parsed LLM output to concrete file changes with diffs."""
    ARTIFACT_TYPES = [
        ("feature", "feature"),
        ("stepDef", "stepDef"),
        ("pageObject", "pageObject"),
    ]

    def __init__(
        self,
        repo_path: str,
        profile: dict,
        file_catalog: dict,
        framework_index: dict | None = None,
        rag_store=None,
        project_settings: dict | None = None,
    ):
        """Initialize planner with repo path, profile, catalog, and optional RAG/index."""
        self.repo_path = repo_path
        self.profile = profile
        self.file_catalog = file_catalog or {}
        self.framework_index = framework_index
        self.rag_store = rag_store
        self.project_settings = project_settings

    def plan_changes(self, generated_content: str, story_hint: str = "") -> dict:
        """Parse generated content and return a list of planned file changes."""
        parsed = parse_generated_content(generated_content)
        story_key = extract_story_key(story_hint or generated_content)

        changes = []
        summary = {"create": 0, "update": 0, "unchanged": 0}

        for artifact_key, artifact_type in self.ARTIFACT_TYPES:
            new_content = parsed.get(artifact_key, "").strip()
            if not new_content:
                continue

            rel_path, merge_reason = resolve_smart_target(
                artifact_type,
                new_content,
                story_key,
                self.profile,
                self.file_catalog,
                self.framework_index,
                self.rag_store,
            )
            abs_path = os.path.join(self.repo_path, rel_path)
            existing = self._read_existing(rel_path)

            if existing:
                merged = merge_content_smart(
                    existing, new_content, artifact_type, self.framework_index
                )
                action = "update" if merged != existing else "unchanged"
            else:
                merged = new_content
                action = "create"
                if merge_reason.startswith("rag:") or merge_reason.startswith("matched_class:"):
                    merge_reason = "new_file"

            if action == "unchanged":
                summary["unchanged"] += 1
                continue

            summary[action] += 1
            changes.append({
                "path": rel_path.replace("\\", "/"),
                "absolutePath": abs_path,
                "artifactType": artifact_type,
                "action": action,
                "storyKey": story_key,
                "mergeReason": merge_reason,
                "existingContent": existing,
                "newContent": merged,
                "generatedContent": new_content,
                "diff": make_diff(existing, merged, rel_path),
                "linesAdded": self._count_added_lines(existing, merged),
                "linesRemoved": self._count_removed_lines(existing, merged),
                "contentHash": content_hash(merged),
            })

        return {
            "storyKey": story_key,
            "changes": changes,
            "summary": summary,
            "totalFiles": len(changes),
        }

    def _read_existing(self, rel_path: str) -> str:
        """Read existing file content from catalog or filesystem."""
        rel_path = rel_path.replace("\\", "/")
        if rel_path in self.file_catalog:
            return self.file_catalog[rel_path].get("content", "")

        abs_path = os.path.join(self.repo_path, rel_path)
        if os.path.isfile(abs_path):
            try:
                with open(abs_path, "r", encoding="utf-8", errors="ignore") as f:
                    return f.read()
            except OSError:
                pass
        return ""

    @staticmethod
    def _count_added_lines(old: str, new: str) -> int:
        """Count lines present in new content but not in old."""
        old_set = set(old.splitlines())
        return sum(1 for line in new.splitlines() if line not in old_set)

    @staticmethod
    def _count_removed_lines(old: str, new: str) -> int:
        """Count lines present in old content but not in new."""
        new_set = set(new.splitlines())
        return sum(1 for line in old.splitlines() if line not in new_set)
