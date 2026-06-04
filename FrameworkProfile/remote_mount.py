"""Mount a developer's local framework folder (Mac/Windows) on the server via SSHFS."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ENV_SSH_HOST = "GENAI_QE_SSH_HOST"
ENV_SSH_USER = "GENAI_QE_SSH_USER"
ENV_SSH_PORT = "GENAI_QE_SSH_PORT"
ENV_SSH_KEY = "GENAI_QE_SSH_KEY_PATH"
ENV_SSH_PREFIX = "GENAI_QE_SSH_"

WINDOWS_DRIVE_RE = re.compile(r"^([A-Za-z]):[/\\](.*)$")
MAC_USER_HOME_RE = re.compile(r"^/Users/[^/]+/", re.IGNORECASE)


def classify_local_path(path: str) -> str:
    """Return windows, mac, unix, or unknown for a user-entered framework path."""
    normalized = (path or "").strip()
    if not normalized:
        return "unknown"
    if WINDOWS_DRIVE_RE.match(normalized.replace("/", "\\")):
        return "windows"
    if MAC_USER_HOME_RE.match(normalized.replace("\\", "/")):
        return "mac"
    if normalized.startswith("/"):
        return "unix"
    return "unknown"


def normalize_user_local_path(path: str) -> str:
    """Normalize Mac/Windows paths for display and SSH (forward slashes on Windows drive)."""
    text = (path or "").strip().strip('"').strip("'")
    if not text:
        return ""
    match = WINDOWS_DRIVE_RE.match(text.replace("/", "\\"))
    if match:
        drive, rest = match.group(1), match.group(2)
        rest = rest.replace("\\", "/").lstrip("/")
        return f"{drive.upper()}:/{rest}" if rest else f"{drive.upper()}:/"
    return text.replace("\\", "/")


def to_ssh_remote_path(local_path: str) -> str:
    """Path as required by sshfs/SFTP on the remote machine (Mac, Windows, or Linux)."""
    normalized = normalize_user_local_path(local_path)
    if not normalized:
        raise ValueError("Local framework path is empty.")
    return normalized


def path_is_accessible_dir(path: str) -> bool:
    expanded = os.path.expanduser((path or "").strip())
    return bool(expanded) and os.path.isdir(expanded)


def _project_env_suffix(project_name: str) -> str:
    return re.sub(r"[^\w]", "_", (project_name or "").strip().upper())


def get_ssh_mount_config(profile: dict, project_name: str = "") -> dict:
    """Merge SSH settings from profile.remoteMount and environment variables."""
    remote = profile.get("remoteMount") or {}
    suffix = _project_env_suffix(project_name)

    def _env(name: str, default: str = "") -> str:
        if suffix:
            val = os.environ.get(f"{ENV_SSH_PREFIX}{name}_{suffix}", "").strip()
            if val:
                return val
        return os.environ.get(f"{ENV_SSH_PREFIX}{name}", default).strip()

    host = (remote.get("sshHost") or _env("HOST")).strip()
    user = (remote.get("sshUser") or _env("USER")).strip()
    port = int(remote.get("sshPort") or _env("PORT", "22") or 22)
    key_path = (remote.get("sshKeyPath") or _env("KEY_PATH")).strip()
    enabled = remote.get("enabled")
    if enabled is None:
        enabled = bool(host and user)
    else:
        enabled = bool(enabled)

    return {
        "enabled": enabled,
        "sshHost": host,
        "sshUser": user,
        "sshPort": port,
        "sshKeyPath": os.path.expanduser(key_path) if key_path else "",
    }


def ssh_mount_configured(profile: dict, project_name: str = "") -> bool:
    cfg = get_ssh_mount_config(profile, project_name)
    return bool(cfg.get("enabled") and cfg.get("sshHost") and cfg.get("sshUser"))


def get_mount_point(project_name: str) -> Path:
    safe = re.sub(r"[^\w\-]", "_", (project_name or "default").strip())
    return Path("FrameworkIndex") / safe / "sshfs_mount"


def is_mounted(mount_point: Path) -> bool:
    if not mount_point.exists():
        return False
    if sys.platform == "darwin":
        try:
            out = subprocess.run(
                ["mount"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            return str(mount_point.resolve()) in out.stdout
        except Exception:
            pass
    try:
        return os.path.ismount(str(mount_point))
    except OSError:
        return path_is_accessible_dir(str(mount_point)) and any(mount_point.iterdir())


def _sshfs_available() -> bool:
    from FrameworkProfile.runtime_deps import sshfs_binary_available
    return sshfs_binary_available()


def _fusermount_available() -> bool:
    return shutil.which("fusermount") is not None or shutil.which("fusermount3") is not None


def _run_cmd(cmd: list[str], timeout: int = 120) -> None:
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(detail or f"Command failed: {' '.join(cmd)}")


def mount_local_repo_via_sshfs(
    project_name: str,
    local_repo_path: str,
    mount_config: dict,
) -> str:
    """
    Mount the developer's local framework directory onto this server.

    Returns the mount point path used as repoPath for indexing.
    """
    from FrameworkProfile.runtime_deps import require_sshfs_for_mount
    require_sshfs_for_mount()

    host = mount_config.get("sshHost", "").strip()
    user = mount_config.get("sshUser", "").strip()
    port = int(mount_config.get("sshPort") or 22)
    key_path = mount_config.get("sshKeyPath") or ""

    if not host or not user:
        raise RuntimeError(
            "SSH host and user are required to mount your local framework path. "
            "Set them in Settings → Remote SSH or via GENAI_QE_SSH_HOST / GENAI_QE_SSH_USER."
        )

    remote_path = to_ssh_remote_path(local_repo_path)
    mount_point = get_mount_point(project_name)
    mount_point.mkdir(parents=True, exist_ok=True)

    if is_mounted(mount_point) and path_is_accessible_dir(str(mount_point)):
        return str(mount_point.resolve())

    if is_mounted(mount_point):
        unmount_local_repo(project_name, quiet=True)

    remote_spec = f"{user}@{host}:{remote_path}"
    cmd = [
        "sshfs",
        remote_spec,
        str(mount_point),
        "-p", str(port),
        "-o", "reconnect",
        "-o", "ServerAliveInterval=15",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "follow_symlinks",
    ]
    if key_path:
        if not os.path.isfile(key_path):
            raise RuntimeError(f"SSH private key not found on server: {key_path}")
        cmd.extend(["-o", f"IdentityFile={key_path}"])

    _run_cmd(cmd)

    if not path_is_accessible_dir(str(mount_point)):
        raise RuntimeError(
            f"SSHFS mount completed but path is not readable: {mount_point}. "
            f"Check that {remote_path} exists on {host} and SSH user {user} can read it."
        )

    return str(mount_point.resolve())


def unmount_local_repo(project_name: str, quiet: bool = False) -> None:
    """Unmount SSHFS mount for a project."""
    mount_point = get_mount_point(project_name)
    if not mount_point.exists():
        return
    if not is_mounted(mount_point):
        return

    for unmount_cmd in (
        ["fusermount3", "-u", str(mount_point)],
        ["fusermount", "-u", str(mount_point)],
        ["umount", str(mount_point)],
    ):
        if not shutil.which(unmount_cmd[0]):
            continue
        try:
            _run_cmd(unmount_cmd, timeout=30)
            return
        except RuntimeError:
            if quiet:
                return
            continue
    if not quiet:
        raise RuntimeError(f"Could not unmount {mount_point}")


def should_mount_local_path(
    local_repo_path: str,
    resolved_repo_path: str,
    profile: dict,
    project_name: str = "",
) -> bool:
    """True when the saved path is not on this machine and SSH mount is configured."""
    if profile.get("useDeployedIndex") and not ssh_mount_configured(profile, project_name):
        return False
    expanded = os.path.expanduser(local_repo_path.strip())
    if path_is_accessible_dir(resolved_repo_path) or path_is_accessible_dir(expanded):
        return False
    if not local_repo_path.strip():
        return False
    if not ssh_mount_configured(profile, project_name):
        return False
    # Windows app host: use direct local paths only unless sshfs is installed
    if sys.platform == "win32" and not _sshfs_available():
        return False
    return True


def ensure_local_framework_access(
    profile: dict,
    project_name: str = "",
) -> dict:
    """
    Resolve profile repoPath: use local disk, auto SSHFS mount, or leave for index-only.

    Preserves profile['localRepoPath'] as the user-entered Mac/Windows path.
    """
    local_path = (profile.get("localRepoPath") or profile.get("repoPath") or "").strip()
    profile["localRepoPath"] = normalize_user_local_path(local_path) or local_path
    profile["localPathType"] = classify_local_path(profile["localRepoPath"])

    from FrameworkProfile.profile_loader import resolve_framework_repo_path

    env_resolved = resolve_framework_repo_path(profile["localRepoPath"], project_name)
    profile["mountError"] = ""

    # Server-side override path (env) when it exists on this machine
    if env_resolved != profile["localRepoPath"] and path_is_accessible_dir(env_resolved):
        profile["repoPath"] = os.path.abspath(os.path.expanduser(env_resolved))
        profile["mountedViaSshfs"] = False
        return profile

    expanded_local = os.path.expanduser(profile["localRepoPath"])
    if path_is_accessible_dir(expanded_local):
        profile["repoPath"] = os.path.abspath(expanded_local)
        profile["mountedViaSshfs"] = False
        return profile

    if should_mount_local_path(profile["localRepoPath"], env_resolved, profile, project_name):
        mount_config = get_ssh_mount_config(profile, project_name)
        try:
            mounted = mount_local_repo_via_sshfs(
                project_name, profile["localRepoPath"], mount_config
            )
            profile["repoPath"] = mounted
            profile["mountedViaSshfs"] = True
            profile["sshRemotePath"] = to_ssh_remote_path(profile["localRepoPath"])
        except Exception as exc:
            profile["mountError"] = str(exc)
            profile["repoPath"] = env_resolved
            profile["mountedViaSshfs"] = False
    else:
        profile["repoPath"] = env_resolved
        profile["mountedViaSshfs"] = False

    return profile
