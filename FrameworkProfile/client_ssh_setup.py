"""Detect client machine details and automate SSH mount configuration."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import socket
import subprocess
from pathlib import Path

from FrameworkProfile.profile_loader import get_framework_index_dir


def get_client_username() -> str:
    try:
        import getpass
        return getpass.getuser()
    except Exception:
        return os.environ.get("USER") or os.environ.get("USERNAME") or ""


def get_hostname() -> str:
    return socket.gethostname().split(".")[0]


def _lan_ips() -> list[str]:
    ips: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addr = info[4][0]
            if not addr.startswith("127.") and addr not in ips:
                ips.append(addr)
    except OSError:
        pass
    # Common trick for primary outbound interface
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            addr = s.getsockname()[0]
            if addr not in ips and not addr.startswith("127."):
                ips.insert(0, addr)
    except OSError:
        pass
    if platform.system() == "Darwin":
        for iface in ("en0", "en1"):
            try:
                out = subprocess.run(
                    ["ipconfig", "getifaddr", iface],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                addr = (out.stdout or "").strip()
                if addr and addr not in ips:
                    ips.append(addr)
            except (OSError, subprocess.SubprocessError):
                pass
    return ips


def _tailscale_addresses() -> dict:
    result = {"dnsName": "", "tailscaleIPs": []}
    if not shutil_which("tailscale"):
        return result
    try:
        proc = subprocess.run(
            ["tailscale", "status", "--json"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0:
            return result
        data = json.loads(proc.stdout or "{}")
        self_node = data.get("Self", {}) or {}
        dns = (self_node.get("DNSName") or "").rstrip(".")
        ips = self_node.get("TailscaleIPs") or []
        result["dnsName"] = dns
        result["tailscaleIPs"] = [ip for ip in ips if ip]
    except (json.JSONDecodeError, subprocess.SubprocessError, OSError):
        pass
    return result


def shutil_which(cmd: str) -> str | None:
    return shutil.which(cmd)


def pick_best_ssh_host() -> str:
    """Prefer Tailscale DNS, then Tailscale IP, then first LAN IP."""
    ts = _tailscale_addresses()
    if ts.get("dnsName"):
        return ts["dnsName"]
    if ts.get("tailscaleIPs"):
        return ts["tailscaleIPs"][0]
    ips = _lan_ips()
    return ips[0] if ips else ""


def detect_client_machine() -> dict:
    """Values detected on the machine running this code (user's Mac/PC)."""
    ts = _tailscale_addresses()
    lan = _lan_ips()
    return {
        "platform": platform.system().lower(),
        "username": get_client_username(),
        "hostname": get_hostname(),
        "lanIPs": lan,
        "suggestedSshHost": pick_best_ssh_host(),
        "tailscaleDNS": ts.get("dnsName", ""),
        "tailscaleIPs": ts.get("tailscaleIPs", []),
        "remoteLoginHint": (
            "Mac: System Settings → General → Sharing → Remote Login ON. "
            "Windows: install OpenSSH Server and allow your user."
        ),
    }


def server_ssh_key_paths(project_name: str) -> tuple[Path, Path]:
    key_dir = get_framework_index_dir(project_name) / "ssh_keys"
    key_dir.mkdir(parents=True, exist_ok=True)
    private_key = key_dir / "id_ed25519"
    public_key = key_dir / "id_ed25519.pub"
    return private_key, public_key


def ensure_server_ssh_keypair(project_name: str) -> dict:
    """Create an ed25519 key on the server for SSHFS to the client machine."""
    private_key, public_key = server_ssh_key_paths(project_name)
    if private_key.is_file() and public_key.is_file():
        pub = public_key.read_text(encoding="utf-8").strip()
        return {
            "privateKeyPath": str(private_key.resolve()),
            "publicKey": pub,
            "created": False,
        }

    subprocess.run(
        [
            "ssh-keygen", "-t", "ed25519", "-f", str(private_key),
            "-N", "", "-C", f"genai-qe-{project_name}",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    os.chmod(private_key, 0o600)
    pub = public_key.read_text(encoding="utf-8").strip()
    return {
        "privateKeyPath": str(private_key.resolve()),
        "publicKey": pub,
        "created": True,
    }


def install_public_key_on_client(public_key: str) -> dict:
    """Append public key to ~/.ssh/authorized_keys on this machine."""
    ssh_dir = Path.home() / ".ssh"
    auth_keys = ssh_dir / "authorized_keys"
    ssh_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    line = public_key.strip()
    if not line:
        return {"installed": False, "error": "Empty public key"}

    existing = ""
    if auth_keys.is_file():
        existing = auth_keys.read_text(encoding="utf-8", errors="ignore")
        if line in existing:
            return {"installed": True, "path": str(auth_keys), "alreadyPresent": True}

    with open(auth_keys, "a", encoding="utf-8") as f:
        if existing and not existing.endswith("\n"):
            f.write("\n")
        f.write(line + "\n")
    try:
        auth_keys.chmod(0o600)
    except OSError:
        pass
    return {"installed": True, "path": str(auth_keys), "alreadyPresent": False}


def build_env_exports(ssh_host: str, ssh_user: str, key_path: str, project_name: str = "") -> dict:
    """Environment variables for server process (optional override)."""
    suffix = re.sub(r"[^\w]", "_", (project_name or "").strip().upper())
    base = {
        "GENAI_QE_SSH_HOST": ssh_host,
        "GENAI_QE_SSH_USER": ssh_user,
        "GENAI_QE_SSH_KEY_PATH": key_path,
        "GENAI_QE_SSH_PORT": "22",
    }
    if suffix:
        for key, val in list(base.items()):
            if key.startswith("GENAI_QE_SSH_"):
                base[f"{key}_{suffix}"] = val
    return base


def merge_remote_mount_into_framework(
    framework: dict,
    ssh_host: str,
    ssh_user: str,
    key_path: str,
    local_repo_path: str = "",
) -> dict:
    """Update framework dict with remote mount settings."""
    fw = dict(framework or {})
    if local_repo_path:
        fw["localRepoPath"] = local_repo_path
        fw["repoPath"] = local_repo_path
    fw["useDeployedIndex"] = False
    fw["remoteMount"] = {
        "enabled": True,
        "sshHost": ssh_host,
        "sshUser": ssh_user,
        "sshPort": 22,
        "sshKeyPath": key_path,
    }
    return fw


LOCAL_AGENT_PORT = int(os.environ.get("GENAI_QE_LOCAL_AGENT_PORT", "5099"))


def run_client_ssh_setup(
    server_base: str,
    project_name: str,
    framework_path: str = "",
    ssh_host: str = "",
    ssh_user: str = "",
) -> dict:
    """
    Full client setup: prepare key on server, authorize on this machine, complete registration.

    Callable from scripts/setup_client_ssh.py or the local agent without manual steps.
    """
    import json
    from urllib.error import HTTPError, URLError
    from urllib.request import Request, urlopen

    base = (server_base or "").rstrip("/")
    if not base or not project_name:
        raise ValueError("server_base and project_name are required")

    detected = detect_client_machine()
    host = (ssh_host or detected.get("suggestedSshHost") or "").strip()
    user = (ssh_user or detected.get("username") or "").strip()
    if not host:
        raise RuntimeError(
            "Could not detect SSH host (install Tailscale or use LAN). "
            f"Detected: {json.dumps(detected)}"
        )
    if not user:
        raise RuntimeError("Could not detect SSH username on this machine.")

    def _post(url: str, payload: dict) -> dict:
        data = json.dumps(payload).encode("utf-8")
        req = Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
        with urlopen(req, timeout=120) as resp:
            return json.loads(resp.read().decode("utf-8"))

    prep = _post(f"{base}/framework/ssh-setup/prepare", {"project_name": project_name})
    if prep.get("error"):
        raise RuntimeError(prep["error"])

    inst = install_public_key_on_client(prep.get("publicKey", ""))
    if not inst.get("installed"):
        raise RuntimeError(inst.get("error", "Failed to update authorized_keys"))

    done = _post(
        f"{base}/framework/ssh-setup/complete",
        {
            "project_name": project_name,
            "sshHost": host,
            "sshUser": user,
            "localRepoPath": framework_path,
        },
    )
    if done.get("error"):
        raise RuntimeError(done["error"])

    return {
        "sshHost": done.get("sshHost", host),
        "sshUser": done.get("sshUser", user),
        "sshKeyPath": done.get("sshKeyPath"),
        "localRepoPath": done.get("localRepoPath", framework_path),
        "envExports": done.get("envExports", {}),
        "detected": detected,
        "authorizedKeys": inst.get("path"),
    }
