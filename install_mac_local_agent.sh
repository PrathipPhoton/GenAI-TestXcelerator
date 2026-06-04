#!/usr/bin/env bash
# Install GenAI QE local agent (Mac). Run from anywhere inside this repo.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
exec bash "$ROOT/scripts/install_mac_local_agent.sh"
