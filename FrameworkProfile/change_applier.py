"""Apply accepted framework file changes to the local repository."""

import os
from datetime import datetime, timezone

from FrameworkProfile.history_store import HistoryStore
from FrameworkProfile.indexer import FrameworkIndexer


class ChangeApplier:
    """Writes planned changes to disk and records history."""
    def __init__(self, project_name: str, repo_path: str, profile: dict):
        """Initialize applier for a project, repo path, and profile."""
        self.project_name = project_name
        self.repo_path = repo_path
        self.profile = profile
        self.history = HistoryStore(project_name)

    def apply(self, changes: list, story_key: str, action_label: str = "apply_local") -> dict:
        """Write accepted changes to disk, record history, and re-sync the index."""
        applied = []
        errors = []

        for change in changes:
            if change.get("skipApply"):
                continue
            rel_path = change.get("path", "").replace("\\", "/")
            content = change.get("newContent", "")
            abs_path = os.path.join(self.repo_path, rel_path)

            try:
                os.makedirs(os.path.dirname(abs_path), exist_ok=True)
                with open(abs_path, "w", encoding="utf-8") as f:
                    f.write(content)
                applied.append({
                    "path": rel_path,
                    "action": change.get("action"),
                    "status": "success",
                })
            except OSError as e:
                errors.append({"path": rel_path, "error": str(e)})

        if applied:
            record = {
                "storyKey": story_key,
                "action": action_label,
                "repoPath": self.repo_path,
                "files": [
                    {
                        "path": c["path"],
                        "action": c.get("action"),
                        "diff": next(
                            (ch.get("diff", "") for ch in changes if ch.get("path") == c["path"]),
                            "",
                        ),
                    }
                    for c in applied
                ],
                "appliedAt": datetime.now(timezone.utc).isoformat(),
            }
            change_id = self.history.record_change(record)

            indexer = FrameworkIndexer(self.project_name, self.profile)
            indexer.sync()

            return {
                "success": len(errors) == 0,
                "applied": applied,
                "errors": errors,
                "changeId": change_id,
                "message": f"Applied {len(applied)} file(s) to framework.",
            }

        return {
            "success": False,
            "applied": [],
            "errors": errors or [{"error": "No changes to apply"}],
            "message": "No files were applied.",
        }
