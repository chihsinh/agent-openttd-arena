#!/usr/bin/env bash
set -u

echo "Stopping OpenTTD Arena..."

# Stop optional Python services.
pkill -TERM -f "agent\.sandbox\.dashboard" 2>/dev/null || true
pkill -TERM -f "agent\.sandbox\.conductor" 2>/dev/null || true
pkill -TERM -f "agent/sandbox/mcp_server\.py" 2>/dev/null || true
pkill -TERM -f "agent\.sandbox\.mcp_http" 2>/dev/null || true

# Stop dedicated and graphical OpenTTD processes.
osascript -e 'tell application "OpenTTD" to quit' >/dev/null 2>&1 || true
pkill -TERM -f "/Applications/OpenTTD\.app/Contents/MacOS/openttd" 2>/dev/null || true

sleep 2
rm -f /tmp/ottd_cmd

echo "Verifying shutdown..."
if pgrep -if "/Applications/OpenTTD\.app/Contents/MacOS/openttd|agent\.sandbox\.dashboard|agent\.sandbox\.conductor|agent/sandbox/mcp_server\.py|agent\.sandbox\.mcp_http" >/dev/null; then
    echo "Some Arena processes are still running:"
    ps aux | grep -E "[O]penTTD|agent\.sandbox\.(dashboard|conductor|mcp_server|mcp_http)"
    exit 1
fi

echo "Arena stopped."
lsof -nP -iTCP:3977 -iTCP:8080 2>/dev/null || true

# chmod +x agent/stop_arena.sh
# ./agent/stop_arena.sh