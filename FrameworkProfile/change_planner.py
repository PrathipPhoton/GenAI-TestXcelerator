"""Plan create/update actions for generated automation artifacts against a local repo."""

import os
import re

from FrameworkProfile.change_parser import (
    parse_generated_content,
    extract_story_key,
    make_diff,
    content_hash,
    read_framework_file_content,
    framework_file_exists,
    merge_content,
)
from FrameworkProfile.java_artifacts import normalize_java_artifact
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

    def plan_changes(
        self,
        generated_content: str,
        story_hint: str = "",
        target_overrides: dict | None = None,
    ) -> dict:
        """Parse generated content and return a list of planned file changes."""
        parsed = parse_generated_content(generated_content)
        story_key = extract_story_key(story_hint or generated_content)

        changes = []
        summary = {"create": 0, "update": 0, "unchanged": 0}

        parsed_summary = {
            k: bool((parsed.get(k) or "").strip())
            for k in ("feature", "stepDef", "pageObject")
        }

        for artifact_key, artifact_type in self.ARTIFACT_TYPES:
            new_content = parsed.get(artifact_key, "").strip()
            if not new_content:
                continue

            generated_raw = new_content
            rel_path, merge_reason = resolve_smart_target(
                artifact_type,
                new_content,
                story_key,
                self.profile,
                self.file_catalog,
                self.framework_index,
                self.rag_store,
                story_text=story_hint or generated_content,
            )
            override_path = (target_overrides or {}).get(artifact_type, "").strip()
            if override_path:
                rel_path = override_path.replace("\\", "/")
                merge_reason = "user_override"
            abs_path = os.path.join(self.repo_path, rel_path)
            existing = self._read_existing(rel_path)
            file_exists = framework_file_exists(
                self.repo_path, self.file_catalog, rel_path
            )

            if artifact_type in ("stepDef", "pageObject"):
                target_class = None
                if existing:
                    class_match = re.search(r"public\s+class\s+(\w+)", existing)
                    target_class = class_match.group(1) if class_match else None
                new_content = normalize_java_artifact(
                    new_content,
                    artifact_type,
                    story_key,
                    rel_path,
                    existing,
                    target_class_name=target_class,
                )

            if file_exists or existing:
                merged = merge_content_smart(
                    existing, new_content, artifact_type, self.framework_index
                )
                if (
                    merged == existing
                    and generated_raw.strip()
                    and artifact_type == "feature"
                ):
                    fallback = merge_content(existing, generated_raw, artifact_type)
                    if fallback != existing:
                        merged = fallback
                        merge_reason = f"{merge_reason}+fallback_merge"
                action = "update" if merged != existing else "unchanged"
            else:
                merged = new_content
                action = "create"
                if merge_reason.startswith("rag:") or merge_reason.startswith("matched_class:"):
                    merge_reason = "new_file"

            if action == "unchanged":
                summary["unchanged"] += 1
                changes.append({
                    "path": rel_path.replace("\\", "/"),
                    "absolutePath": abs_path,
                    "artifactType": artifact_type,
                    "action": action,
                    "storyKey": story_key,
                    "mergeReason": f"{merge_reason} (already in file)",
                    "existingContent": existing,
                    "newContent": merged,
                    "generatedContent": generated_raw,
                    "diff": make_diff(existing, generated_raw, rel_path),
                    "linesAdded": 0,
                    "linesRemoved": 0,
                    "contentHash": content_hash(merged),
                    "skipApply": True,
                })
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
                "generatedContent": generated_raw,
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
            "parsedArtifacts": parsed_summary,
        }

    def _read_existing(self, rel_path: str) -> str:
        """Read existing file content from catalog (if stored) or framework repo on disk."""
        return read_framework_file_content(
            self.repo_path, self.file_catalog, rel_path
        )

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
