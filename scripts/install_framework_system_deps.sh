#!/usr/bin/env bash
# Install system packages for Framework Hub SSH mount (SSHFS).
# Not installable via pip — run once on Linux server or macOS when remote mount is needed.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
echo "GenAI QE Accelerator — framework system dependencies"
echo "Project root: $ROOT"

OS="$(uname -s)"
install_linux() {
  if command -v apt-get >/dev/null 2>&1; then
    echo "Using apt (Debian/Ubuntu)..."
    sudo apt-get update
    sudo apt-get install -y sshfs fuse3 openssh-client
    return 0
  fi
  if command -v dnf >/dev/null 2>&1; then
    echo "Using dnf (RHEL/Fedora)..."
    sudo dnf install -y fuse-sshfs fuse openssh-clients
    return 0
  fi
  if command -v yum >/dev/null 2>&1; then
    echo "Using yum..."
    sudo yum install -y fuse-sshfs fuse openssh-clients
    return 0
  fi
  echo "Unsupported Linux package manager. Install manually: sshfs, fuse3, openssh-client"
  return 1
}

install_macos() {
  if ! command -v brew >/dev/null 2>&1; then
    echo "Homebrew required on macOS. Install from https://brew.sh then re-run this script."
    return 1
  fi
  echo "Using Homebrew..."
  brew install --cask macfuse 2>/dev/null || brew install --cask osxfuse 2>/dev/null || true
  if brew tap gromgit/fuse 2>/dev/null; then
    brew install gromgit/fuse/sshfs-mac
  else
    brew install sshfs
  fi
  return 0
}

case "$OS" in
  Linux)
    install_linux
    ;;
  Darwin)
    install_macos
    ;;
  MINGW*|MSYS*|CYGWIN*)
    echo "On Windows, use a direct framework path (C:\\...) when running the app locally."
    echo "For SSHFS on Windows server: install WinFsp and SSHFS-Win manually."
    exit 0
    ;;
  *)
    echo "Unknown OS: $OS"
    exit 1
    ;;
esac

echo ""
echo "Verifying..."
command -v sshfs >/dev/null && echo "  sshfs: $(command -v sshfs)" || echo "  sshfs: NOT FOUND"
command -v ssh >/dev/null && echo "  ssh: $(command -v ssh)" || echo "  ssh: NOT FOUND"
echo "Done. Local runs work without SSHFS when the framework folder exists on disk."
