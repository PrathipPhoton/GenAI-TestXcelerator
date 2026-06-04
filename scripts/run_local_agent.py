#!/usr/bin/env python3
"""Keep the GenAI QE local agent running (for automatic SSH setup from the browser)."""

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from FrameworkProfile.local_agent import LOCAL_AGENT_PORT, ensure_local_agent_running  # noqa: E402


def main() -> None:
    if not ensure_local_agent_running():
        print(f"Failed to start local agent on port {LOCAL_AGENT_PORT}", file=sys.stderr)
        raise SystemExit(1)
    print(f"GenAI QE local agent listening on http://127.0.0.1:{LOCAL_AGENT_PORT}")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()
