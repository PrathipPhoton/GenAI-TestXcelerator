#!/usr/bin/env bash
# Install a login-item so the local agent runs automatically on Mac (browser SSH setup with no Terminal).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON="$(command -v python3)"
PLIST="$HOME/Library/LaunchAgents/com.genaiqe.localagent.plist"
LOG_DIR="$HOME/Library/Logs/genai-qe"
mkdir -p "$LOG_DIR"

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.genaiqe.localagent</string>
  <key>ProgramArguments</key>
  <array>
    <string>$PYTHON</string>
    <string>$ROOT/scripts/run_local_agent.py</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>StandardOutPath</key>
  <string>$LOG_DIR/local-agent.log</string>
  <key>StandardErrorPath</key>
  <string>$LOG_DIR/local-agent.err</string>
</dict>
</plist>
EOF

launchctl unload "$PLIST" 2>/dev/null || true
launchctl load "$PLIST"
echo "Installed. Local agent will start at login: http://127.0.0.1:5099"
echo "Open GenAI QE in your browser; SSH fields will auto-configure when you save settings."
