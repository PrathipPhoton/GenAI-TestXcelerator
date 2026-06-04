"""Runtime checks for framework indexing (SSHFS mount on server, optional locally)."""

from __future__ import annotations

import platform
import shutil
import sys


def sshfs_binary_available() -> bool:
    return shutil.which("sshfs") is not None


def ssh_client_available() -> bool:
    return shutil.which("ssh") is not None


def get_platform_label() -> str:
    system = platform.system()
    if system == "Darwin":
        return "macos"
    if system == "Windows":
        return "windows"
    if system == "Linux":
        return "linux"
    return system.lower()


def get_sshfs_install_instructions() -> str:
    """OS-specific install steps for SSHFS (system packages, not pip)."""
    plat = get_platform_label()
    if plat == "linux":
        return (
            "Linux: sudo apt-get install -y sshfs fuse3 openssh-client "
            "(or run: bash scripts/install_framework_system_deps.sh)"
        )
    if plat == "macos":
        return (
            "macOS: brew install --cask macfuse && brew install gromgit/fuse/sshfs-mac "
            "(or run: bash scripts/install_framework_system_deps.sh)"
        )
    if plat == "windows":
        return (
            "Windows mount host: install WinFsp and SSHFS-Win. "
            "For local framework path only, use a direct C:\\ path (no SSH mount on this machine)."
        )
    return "Install sshfs and FUSE for your operating system."


def framework_mount_dependency_status() -> dict:
    """
    Report SSHFS tooling status.

    Local dev: framework works without sshfs when the repo path exists on disk.
    Server: sshfs is required only when auto-mounting a remote Mac/Windows path.
    """
    plat = get_platform_label()
    sshfs = sshfs_binary_available()
    ssh = ssh_client_available()
    ready = sshfs and ssh
    return {
        "platform": plat,
        "sshfsAvailable": sshfs,
        "sshClientAvailable": ssh,
        "remoteMountReady": ready,
        "installInstructions": get_sshfs_install_instructions(),
        "localModeHint": (
            "Local run: set your Mac/Windows framework path in Settings; "
            "SSH mount is skipped when that folder exists on this computer."
        ),
        "serverModeHint": (
            "Server run: enter the same local path plus SSH host/user, "
            "or copy FrameworkIndex after syncing locally."
        ),
    }


def require_sshfs_for_mount() -> None:
    """Raise RuntimeError with install instructions if SSHFS tools are missing."""
    status = framework_mount_dependency_status()
    if status["remoteMountReady"]:
        return
    missing = []
    if not status["sshClientAvailable"]:
        missing.append("openssh-client (ssh)")
    if not status["sshfsAvailable"]:
        missing.append("sshfs")
    parts = ", ".join(missing) if missing else "SSHFS dependencies"
    raise RuntimeError(
        f"{parts} not found on this machine. {status['installInstructions']}"
    )
