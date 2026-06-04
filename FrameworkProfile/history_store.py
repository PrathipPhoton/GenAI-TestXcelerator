"""Persist framework sync snapshots and change history per project."""

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path


def _safe_project_name(name: str) -> str:
    """Sanitize project name for use as a filesystem directory."""
    return re.sub(r'[^\w\-]', '_', name)


class HistoryStore:
    """Read and write sync snapshots, change records, and timeline entries."""
    def __init__(self, project_name: str):
        """Initialize store for a project under FrameworkIndex/."""
        safe = _safe_project_name(project_name)
        self.base_dir = Path("FrameworkIndex") / safe
        self.history_dir = self.base_dir / "history"
        self.change_history_file = self.base_dir / "change_history.json"

    def save_sync_snapshot(self, index: dict, stats: dict) -> str:
        """Persist a sync snapshot and append to the timeline."""
        self.history_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        snapshot_id = f"sync_{ts}_{uuid.uuid4().hex[:8]}"
        snapshot = {
            "id": snapshot_id,
            "type": "sync",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "repoPath": index.get("repoPath"),
            "frameworkType": index.get("frameworkType"),
            "stats": stats,
            "fileCount": len(index.get("fileCatalog", {})),
            "files": list(index.get("fileCatalog", {}).keys()),
        }
        path = self.history_dir / f"{snapshot_id}.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(snapshot, f, indent=2)
        self._append_timeline(snapshot)
        return snapshot_id

    def record_change(self, record: dict) -> str:
        """Append a change record and update the timeline."""
        record_id = record.get("id") or f"change_{uuid.uuid4().hex[:12]}"
        record["id"] = record_id
        record["timestamp"] = record.get("timestamp") or datetime.now(timezone.utc).isoformat()

        history = self.load_change_history()
        history.insert(0, record)
        history = history[:100]

        self.base_dir.mkdir(parents=True, exist_ok=True)
        with open(self.change_history_file, "w", encoding="utf-8") as f:
            json.dump(history, f, indent=2)

        self._append_timeline({
            "id": record_id,
            "type": "change",
            "timestamp": record["timestamp"],
            "storyKey": record.get("storyKey"),
            "action": record.get("action"),
            "fileCount": len(record.get("files", [])),
            "prUrl": record.get("prUrl"),
        })
        return record_id

    def load_change_history(self) -> list:
        """Load the list of recorded framework changes."""
        if not self.change_history_file.exists():
            return []
        with open(self.change_history_file, "r", encoding="utf-8") as f:
            return json.load(f)

    def load_timeline(self, limit: int = 50) -> list:
        """Load recent sync and change timeline entries."""
        timeline_file = self.base_dir / "timeline.json"
        if not timeline_file.exists():
            return []
        with open(timeline_file, "r", encoding="utf-8") as f:
            items = json.load(f)
        return items[:limit]

    def _append_timeline(self, entry: dict):
        """Prepend an entry to the capped timeline JSON file."""
        timeline_file = self.base_dir / "timeline.json"
        timeline = []
        if timeline_file.exists():
            with open(timeline_file, "r", encoding="utf-8") as f:
                timeline = json.load(f)
        timeline.insert(0, entry)
        timeline = timeline[:200]
        self.base_dir.mkdir(parents=True, exist_ok=True)
        with open(timeline_file, "w", encoding="utf-8") as f:
            json.dump(timeline, f, indent=2)
