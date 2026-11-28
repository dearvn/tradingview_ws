#!/usr/bin/env bash
set -euo pipefail
LABEL="com.tradingview-ws.server"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
echo "removed $LABEL"
