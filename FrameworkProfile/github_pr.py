"""Create GitHub branches and pull requests for framework changes."""

import base64
from datetime import datetime, timezone

import requests

from FrameworkProfile.history_store import HistoryStore


class GitHubPRService:
    """Low-level GitHub API client for branch and PR creation."""
    def __init__(self, token: str, owner: str, repo: str):
        """Initialize with GitHub token, owner, and repository name."""
        self.token = token
        self.owner = owner
        self.repo = repo
        self.headers = {
            "Authorization": f"token {token}",
            "Accept": "application/vnd.github.v3+json",
        }
        self.base = f"https://api.github.com/repos/{owner}/{repo}"

    def create_pull_request(
        self,
        changes: list,
        story_key: str,
        project_name: str,
        base_branch: str = None,
        branch_prefix: str = "genai-testx",
    ) -> dict:
        """Create a branch, commit changes, and open a pull request."""
        repo_info = self._get_repo_info()
        default_branch = base_branch or repo_info.get("default_branch", "main")

        branch_name = f"{branch_prefix}/{story_key.lower()}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
        base_sha = self._get_branch_sha(default_branch)
        self._create_branch(branch_name, base_sha)

        committed_files = []
        for change in changes:
            rel_path = change.get("path", "").replace("\\", "/")
            content = change.get("newContent", "")
            action = change.get("action", "update")
            result = self._commit_file(rel_path, content, branch_name, action, story_key)
            committed_files.append(result)

        pr_title = f"[GenAI] Automation for {story_key}"
        pr_body = self._build_pr_body(changes, story_key, project_name)
        pr = self._open_pull_request(branch_name, default_branch, pr_title, pr_body)

        return {
            "success": True,
            "branch": branch_name,
            "prNumber": pr.get("number"),
            "prUrl": pr.get("html_url"),
            "prTitle": pr_title,
            "files": committed_files,
        }

    def _get_repo_info(self) -> dict:
        """Fetch repository metadata from the GitHub API."""
        resp = requests.get(self.base, headers=self.headers, timeout=30)
        resp.raise_for_status()
        return resp.json()

    def _get_branch_sha(self, branch: str) -> str:
        """Return the HEAD commit SHA for a branch."""
        resp = requests.get(
            f"{self.base}/git/ref/heads/{branch}",
            headers=self.headers,
            timeout=30,
        )
        resp.raise_for_status()
        return resp.json()["object"]["sha"]

    def _create_branch(self, branch_name: str, sha: str):
        """Create a new branch from a base commit SHA."""
        resp = requests.post(
            f"{self.base}/git/refs",
            headers=self.headers,
            json={"ref": f"refs/heads/{branch_name}", "sha": sha},
            timeout=30,
        )
        if resp.status_code not in (201, 422):
            resp.raise_for_status()

    def _commit_file(
        self, path: str, content: str, branch: str, action: str, story_key: str
    ) -> dict:
        """Create or update a file on a branch via the Contents API."""
        url = f"{self.base}/contents/{path}"
        resp = requests.get(url, headers=self.headers, params={"ref": branch}, timeout=30)

        data = {
            "message": f"{action}: {path} for {story_key}",
            "content": base64.b64encode(content.encode("utf-8")).decode("ascii"),
            "branch": branch,
        }

        if resp.status_code == 200:
            data["sha"] = resp.json()["sha"]

        put_resp = requests.put(url, headers=self.headers, json=data, timeout=30)
        put_resp.raise_for_status()
        return {"path": path, "action": action, "status": "committed"}

    def _open_pull_request(
        self, head_branch: str, base_branch: str, title: str, body: str
    ) -> dict:
        """Open a pull request between head and base branches."""
        resp = requests.post(
            f"{self.base}/pulls",
            headers=self.headers,
            json={
                "title": title,
                "body": body,
                "head": head_branch,
                "base": base_branch,
            },
            timeout=30,
        )
        resp.raise_for_status()
        return resp.json()

    @staticmethod
    def _build_pr_body(changes: list, story_key: str, project_name: str) -> str:
        """Build markdown body text for the pull request."""
        lines = [
            f"## GenAI-TestXcelerator — {story_key}",
            f"**Project:** {project_name}",
            "",
            "### Files changed",
            "",
        ]
        for change in changes:
            action = change.get("action", "update").upper()
            path = change.get("path", "")
            added = change.get("linesAdded", 0)
            removed = change.get("linesRemoved", 0)
            lines.append(f"- **{action}** `{path}` (+{added}/-{removed} lines)")

        lines.extend([
            "",
            "---",
            "*Generated by GenAI-TestXcelerator*",
        ])
        return "\n".join(lines)


def create_pr_for_changes(
    project_name: str,
    settings: dict,
    changes: list,
    story_key: str,
) -> dict:
    """High-level helper to create a PR and record it in history."""
    token = settings.get("githubtoken", "").strip()
    owner = settings.get("githubowner", "").strip()
    repo = settings.get("repositoryname", "").strip()

    if not token:
        raise ValueError("GitHub token is not configured.")
    if not owner:
        raise ValueError("GitHub owner is not configured.")
    if not repo:
        raise ValueError("GitHub repository name is not configured.")

    service = GitHubPRService(token, owner, repo)
    result = service.create_pull_request(changes, story_key, project_name)

    history = HistoryStore(project_name)
    history.record_change({
        "storyKey": story_key,
        "action": "create_pr",
        "prUrl": result.get("prUrl"),
        "branch": result.get("branch"),
        "files": [
            {"path": c.get("path"), "action": c.get("action"), "diff": c.get("diff", "")}
            for c in changes
        ],
    })

    return result
