"""Load, merge, and save per-project framework profiles from user settings."""

import copy
import os
import re
from pathlib import Path

from FrameworkProfile.templates import get_template
from FrameworkProfile.path_discovery import enrich_profile_from_repo

ENV_FRAMEWORK_REPO_GLOBAL = "GENAI_QE_FRAMEWORK_REPO_PATH"
ENV_FRAMEWORK_REPO_PROJECT_PREFIX = "GENAI_QE_FRAMEWORK_REPO_PATH_"


DEFAULT_FRAMEWORK = {
    "enabled": False,
    "frameworkType": "cucumber-java-selenium",
    "repoPath": "",
    "featurePath": "",
    "stepDefPath": "",
    "pageObjectPath": "",
    "supportPath": "",
    "basePackage": "",
    "language": "java",
    "reuseExistingSteps": True,
    "namingConvention": "{storyKey}_{featureName}",
    "customContext": "",
    "extensions": {"feature": ".feature", "stepDef": ".java", "pageObject": ".java"},
    "lastSyncedAt": None,
    "indexStats": {},
    "useDeployedIndex": False,
    "localRepoPath": "",
    "remoteMount": {
        "enabled": True,
        "sshHost": "",
        "sshUser": "",
        "sshPort": 22,
        "sshKeyPath": "",
    },
}


def get_framework_index_dir(project_name: str) -> Path:
    """Directory where FrameworkIndexer persists index.json for a project."""
    safe = re.sub(r"[^\w\-]", "_", (project_name or "").strip())
    return Path("FrameworkIndex") / safe


def deployed_framework_index_exists(project_name: str) -> bool:
    """True if index.json was synced elsewhere and copied to this app."""
    return (get_framework_index_dir(project_name) / "index.json").is_file()


def framework_repo_available(profile: dict) -> bool:
    """True if repoPath points to an existing directory on this machine."""
    repo_path = (profile.get("repoPath") or "").strip()
    return bool(repo_path) and os.path.isdir(repo_path)


def _merge_remote_mount(framework_data: dict) -> dict:
    """Merge saved remoteMount with defaults."""
    defaults = copy.deepcopy(DEFAULT_FRAMEWORK["remoteMount"])
    saved = framework_data.get("remoteMount") or {}
    if isinstance(saved, dict):
        defaults.update({k: v for k, v in saved.items() if v is not None})
    return defaults


def apply_index_source_flags(profile: dict, project_name: str = "") -> dict:
    """
    Mark index-only mode only when the user explicitly chose deployed index.

    A copied FrameworkIndex on the server is still used for coverage/RAG reads
    via deployedIndexAvailable, but Sync will not silently skip indexing unless
    useDeployedIndex is checked.
    """
    use_deployed = bool(profile.get("useDeployedIndex"))
    has_index = deployed_framework_index_exists(project_name) if project_name else False
    repo_ok = framework_repo_available(profile)
    profile["repoAvailable"] = repo_ok
    profile["indexOnly"] = use_deployed
    profile["deployedIndexAvailable"] = has_index
    return profile


def framework_sync_blocked_message(profile: dict, project_name: str = "") -> str:
    """Explain why Framework Sync cannot read the repo on this host."""
    from FrameworkProfile.remote_mount import (
        classify_local_path,
        get_ssh_mount_config,
        ssh_mount_configured,
    )
    from FrameworkProfile.runtime_deps import framework_mount_dependency_status

    local_path = profile.get("localRepoPath") or profile.get("repoPath") or "(not set)"
    mount_error = (profile.get("mountError") or "").strip()
    index_dir = get_framework_index_dir(project_name)
    deps = framework_mount_dependency_status()
    lines = [
        f"Cannot sync framework repo on this machine. Local path: {local_path}",
    ]

    if mount_error:
        lines.append(f"SSH mount failed: {mount_error}")
    elif not ssh_mount_configured(profile, project_name):
        cfg = get_ssh_mount_config(profile, project_name)
        lines.append(
            "Configure SSH in Settings → Automation Framework: "
            "SSH host (your Mac/PC IP or Tailscale name), SSH user, and SSH private key path on this server."
        )
        if cfg.get("enabled"):
            lines.append(
                f"Example: host={cfg.get('sshHost') or '<your-mac-ip>'}, "
                f"user={cfg.get('sshUser') or '<your-mac-username>'}."
            )
        lines.append(
            f"Path type detected: {classify_local_path(local_path)}. "
            "Install server tools: bash scripts/install_framework_system_deps.sh"
        )
        if not deps.get("remoteMountReady"):
            lines.append(deps.get("installInstructions", ""))
    else:
        lines.append(framework_repo_path_error(local_path, project_name))

    if profile.get("deployedIndexAvailable"):
        lines.append(
            f"Alternatively: check 'Use index from local machine' in Settings to keep using "
            f"the copied {index_dir}/ without live sync, or rsync a fresh index after syncing on your Mac."
        )
    return " ".join(lines)


def _merge_with_template(framework_data: dict) -> dict:
    """Merge saved framework settings with template defaults."""
    merged = copy.deepcopy(DEFAULT_FRAMEWORK)
    template_key = framework_data.get("frameworkType", merged["frameworkType"])
    template = get_template(template_key)

    for key in ("featurePath", "stepDefPath", "pageObjectPath", "supportPath",
                "basePackage", "language", "extensions"):
        if not framework_data.get(key) and template.get(key):
            merged[key] = template[key]
        elif framework_data.get(key):
            merged[key] = framework_data[key]

    for key, value in framework_data.items():
        if key not in merged or framework_data.get(key) not in (None, ""):
            merged[key] = framework_data.get(key, merged.get(key))

    merged["frameworkType"] = template_key
    merged["remoteMount"] = _merge_remote_mount(framework_data)
    if framework_data.get("localRepoPath"):
        merged["localRepoPath"] = framework_data.get("localRepoPath", "")
    return merged


def _project_env_key(project_name: str) -> str:
    """Safe suffix for per-project env var (e.g. GTF -> GTF)."""
    return re.sub(r"[^\w]", "_", (project_name or "").strip().upper())


def resolve_framework_repo_path(repo_path: str, project_name: str = "") -> str:
    """
    Resolve the framework repo directory for the machine running this app.

    Order: per-project env, global env, then saved settings path. Expands ~ and
    strips whitespace. The path must exist on the server (not on your laptop)
    when deployed remotely.
    """
    proj_key = _project_env_key(project_name)
    if proj_key:
        env_proj = os.environ.get(f"{ENV_FRAMEWORK_REPO_PROJECT_PREFIX}{proj_key}", "").strip()
        if env_proj:
            return os.path.expanduser(env_proj)
    env_global = os.environ.get(ENV_FRAMEWORK_REPO_GLOBAL, "").strip()
    if env_global:
        return os.path.expanduser(env_global)
    return os.path.expanduser((repo_path or "").strip())


def framework_repo_path_error(repo_path: str, project_name: str = "") -> str:
    """Human-readable error when the framework repo path is missing on disk."""
    proj_key = _project_env_key(project_name)
    env_hint = f" or set {ENV_FRAMEWORK_REPO_GLOBAL}"
    if proj_key:
        env_hint += f" / {ENV_FRAMEWORK_REPO_PROJECT_PREFIX}{proj_key}"
    index_dir = get_framework_index_dir(project_name) if project_name else None
    deploy_hint = ""
    if index_dir:
        deploy_hint = (
            f" Or enable 'Use index from local machine' in Settings, sync Framework Hub on your Mac, "
            f"then copy {index_dir}/ to the same path on this server."
        )
    return (
        f"Framework repo path is not available on this server: {repo_path}. "
        f"Configure Remote SSH (host, user, key) in Settings so the app can mount your "
        f"local Mac/Windows path via SSHFS{deploy_hint} "
        f"Or set a server-side path{env_hint}."
    )


def index_only_sync_message(project_name: str) -> str:
    """Instructions when sync is requested but only a deployed index is available."""
    index_dir = get_framework_index_dir(project_name)
    return (
        f"Using deployed framework index for {project_name} (no repo on this server). "
        f"To refresh: run Framework Hub → Sync on your Mac, then copy {index_dir}/ to the server."
    )


def load_framework_profile(project_settings: dict, project_name: str = "") -> dict:
    """Load and enrich the framework profile for a project."""
    from FrameworkProfile.remote_mount import ensure_local_framework_access

    framework = project_settings.get("framework", {})
    profile = _merge_with_template(framework)
    saved_path = (profile.get("localRepoPath") or profile.get("repoPath") or "").strip()
    if saved_path and not profile.get("localRepoPath"):
        profile["localRepoPath"] = saved_path
    profile["repoPath"] = saved_path
    profile = ensure_local_framework_access(profile, project_name)
    if profile.get("enabled") and framework_repo_available(profile):
        profile = enrich_profile_from_repo(profile)
    return apply_index_source_flags(profile, project_name)


def save_framework_profile(data: dict) -> dict:
    """Build a framework profile dict from settings form data."""
    local_path = (data.get("frameworkRepoPath") or "").strip()
    framework = {
        "enabled": bool(data.get("frameworkEnabled", False)),
        "frameworkType": data.get("frameworkType", "cucumber-java-selenium"),
        "repoPath": local_path,
        "localRepoPath": local_path,
        "reuseExistingSteps": bool(data.get("frameworkReuseSteps", True)),
        "customContext": (data.get("frameworkCustomContext") or "").strip(),
        "useDeployedIndex": bool(data.get("frameworkUseDeployedIndex", False)),
        "remoteMount": {
            "enabled": bool(data.get("frameworkAutoMount", True)),
            "sshHost": (data.get("frameworkSshHost") or "").strip(),
            "sshUser": (data.get("frameworkSshUser") or "").strip(),
            "sshPort": int(data.get("frameworkSshPort") or 22),
            "sshKeyPath": (data.get("frameworkSshKeyPath") or "").strip(),
        },
    }
    profile = _merge_with_template(framework)
    expanded = os.path.expanduser(local_path) if local_path else ""
    if expanded and os.path.isdir(expanded):
        profile = enrich_profile_from_repo(profile)
    profile.pop("discoveredPaths", None)
    return profile


def framework_to_settings_response(framework: dict) -> dict:
    """Map internal profile fields to settings API response keys."""
    discovered = framework.get("discoveredPaths") or {
        "featurePath": framework.get("featurePath", ""),
        "stepDefPath": framework.get("stepDefPath", ""),
        "pageObjectPath": framework.get("pageObjectPath", ""),
        "basePackage": framework.get("basePackage", ""),
    }
    return {
        "frameworkEnabled": framework.get("enabled", False),
        "frameworkType": framework.get("frameworkType", "cucumber-java-selenium"),
        "frameworkRepoPath": framework.get("localRepoPath") or framework.get("repoPath", ""),
        "frameworkReuseSteps": framework.get("reuseExistingSteps", True),
        "frameworkCustomContext": framework.get("customContext", ""),
        "frameworkLastSyncedAt": framework.get("lastSyncedAt"),
        "frameworkIndexStats": framework.get("indexStats", {}),
        "frameworkDiscoveredPaths": discovered,
        "frameworkUseDeployedIndex": framework.get("useDeployedIndex", False),
        "frameworkAutoMount": (framework.get("remoteMount") or {}).get("enabled", True),
        "frameworkSshHost": (framework.get("remoteMount") or {}).get("sshHost", ""),
        "frameworkSshUser": (framework.get("remoteMount") or {}).get("sshUser", ""),
        "frameworkSshPort": (framework.get("remoteMount") or {}).get("sshPort", 22),
        "frameworkSshKeyPath": (framework.get("remoteMount") or {}).get("sshKeyPath", ""),
    }
