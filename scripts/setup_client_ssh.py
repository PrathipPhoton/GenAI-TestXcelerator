#!/usr/bin/env python3
"""CLI wrapper for automatic client SSH registration (also invoked by the local agent)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from FrameworkProfile.client_ssh_setup import run_client_ssh_setup  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Register this Mac/PC for server SSHFS mount")
    parser.add_argument("--server", required=True, help="GenAI app base URL, e.g. http://host:5001")
    parser.add_argument("--project", required=True, help="Project name, e.g. GTF")
    parser.add_argument("--framework-path", default="", help="Local framework repo path")
    parser.add_argument("--ssh-host", default="", help="Override detected SSH host")
    parser.add_argument("--ssh-user", default="", help="Override detected SSH user")
    args = parser.parse_args()

    try:
        result = run_client_ssh_setup(
            args.server,
            args.project,
            args.framework_path,
            args.ssh_host,
            args.ssh_user,
        )
    except Exception as exc:
        print(f"Setup failed: {exc}")
        return 1

    print("Success. Server settings updated.")
    print(json.dumps(result, indent=2))
    print("\nNext: Save settings in the UI (if needed) and run Framework Hub → Sync on the server.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
