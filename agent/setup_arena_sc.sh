#!/bin/bash
# setup_arena_sc.sh — start an arena from an existing OpenTTD scenario.
#
#   ./agent/setup_arena_sc.sh "/path/to/scenario.scn"
#
# Encodes every gotcha discovered getting a headless arena live on macOS
# (see TROUBLESHOOTING.md). Idempotent: safe to re-run. Starts a dedicated
# server with the admin port enabled, the Nutz Executor AI loaded, and the
# bridge GameScript active — the full stack an agent needs.
#
# Env overrides:
#   OTTD_DIR      personal/config dir (default: ~/Documents/OpenTTD)
#   ADMIN_PW      admin-port password (default: nutzarena — matches admin_client.py)
#   ADMIN_PORT    default 3977
#   GAME_PORT     default 3979
#   SERVER_NAME   default "arena"
#   GS_NAME       name of the empty-town bridge to generate
#                 (default: "Nutz Bridge: scenario_empty")
#
# A scenario retains its selected GameScript. To use the bridge, select the
# generated empty-town bridge in the Scenario Editor and save the scenario.
set -euo pipefail

if [ "$#" -ne 1 ]; then
  echo "Usage: $0 /path/to/scenario.scn" >&2
  exit 1
fi
case "$1" in
  *.[sS][cC][nN]) ;;
  *) echo "Expected an OpenTTD .scn file: $1" >&2; exit 1 ;;
esac
if [ ! -f "$1" ] || [ ! -r "$1" ]; then
  echo "Scenario file not found or not readable: $1" >&2
  exit 1
fi
SCENARIO="$(cd "$(dirname "$1")" && pwd -P)/$(basename "$1")"
if [ -n "${HEIGHTMAP:-}" ]; then
  echo "HEIGHTMAP is not supported by this launcher; pass a .scn file instead." >&2
  exit 1
fi

OTTD_DIR="${OTTD_DIR:-$HOME/Documents/OpenTTD}"
ADMIN_PW="${ADMIN_PW:-nutzarena}"
ADMIN_PORT="${ADMIN_PORT:-3977}"
GAME_PORT="${GAME_PORT:-3979}"
SERVER_NAME="${SERVER_NAME:-arena}"
AI_NAME="${AI_NAME:-Nutz Executor}"
GS_NAME="${GS_NAME:-Nutz Bridge: scenario_empty}"
GS_PREFIX="Nutz Bridge: "

case "$GS_NAME" in
  "$GS_PREFIX"*)
    GS_SCENARIO="${GS_NAME#"$GS_PREFIX"}"
    ;;
  *)
    echo "GS_NAME must have the form 'Nutz Bridge: <handle>'" >&2
    exit 1
    ;;
esac

if [ -z "$GS_SCENARIO" ]; then
  echo "GS_NAME must include a scenario handle" >&2
  exit 1
fi
# Public multiplayer: PUBLIC=1 registers with OpenTTD's Game Coordinator, which
# NAT-punches so remote human clients can join by invite code (no port-forward).
# PUBLIC=2 = invite-only. Agents do NOT use this — they connect over HTTP MCP
# (see mcp_http.py + the gateway); this only governs the OpenTTD game socket.
PUBLIC="${PUBLIC:-0}"
MAX_COMPANIES="${MAX_COMPANIES:-8}"     # how many companies/agents share the world
MAX_CLIENTS="${MAX_CLIENTS:-25}"
SERVER_PASSWORD="${SERVER_PASSWORD:-}"  # optional join password for humans
REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
OTTD_BIN="/Applications/OpenTTD.app/Contents/MacOS/openttd"
OPENGFX_VER="7.1"
AI_NAME="${AI_NAME:-Nutz Executor}"
LOG_TIMESTAMP="$(date +%Y%m%d-%H%M%S)"

say() { printf "\033[1;32m▸ %s\033[0m\n" "$*"; }
warn() { printf "\033[1;33m! %s\033[0m\n" "$*"; }

# Refuse to interfere with an existing server.
python3 - "$GAME_PORT" "$ADMIN_PORT" <<'PY'
import socket
import sys

for port in sys.argv[1:]:
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", int(port)))
        except (OSError, ValueError) as exc:
            raise SystemExit(f"Port {port} is unavailable: {exc}")
PY

# 1. OpenTTD ---------------------------------------------------------------
if [ ! -x "$OTTD_BIN" ]; then
  if command -v brew >/dev/null; then
    say "Installing OpenTTD via brew…"
    brew install --cask openttd
  else
    warn "OpenTTD not found and no brew. Install from https://www.openttd.org then re-run."
    exit 1
  fi
fi
say "OpenTTD: $("$OTTD_BIN" --help 2>&1 | head -1)"
say "OpenGFX: $OPENGFX_VER"

# 2. Base graphics (brew cask ships NONE — the #1 gotcha) ------------------
mkdir -p "$OTTD_DIR/baseset"
if ! ls "$OTTD_DIR"/baseset/*/*.obg >/dev/null 2>&1 && ! ls "$OTTD_DIR"/baseset/opengfx* >/dev/null 2>&1; then
  say "No base graphics — downloading OpenGFX $OPENGFX_VER …"
  TMP="$(mktemp -d)"
  curl -sL -o "$TMP/opengfx.zip" "https://cdn.openttd.org/opengfx-releases/$OPENGFX_VER/opengfx-$OPENGFX_VER-all.zip"
  unzip -oq "$TMP/opengfx.zip" -d "$TMP"
  tar -xf "$TMP"/opengfx-*.tar -C "$OTTD_DIR/baseset/"
  rm -rf "$TMP"
  say "OpenGFX installed."
else
  say "Base graphics present."
fi

# 3. Content: Nutz Executor AI + its libraries + bridge GameScript --------
mkdir -p "$OTTD_DIR/ai" "$OTTD_DIR/game"
cp -R "$REPO_DIR/ottd_user/ai/nutz_executor" "$OTTD_DIR/ai/"
say "Nutz Executor AI installed."
AI_LIBRARY_DIR="$OTTD_DIR/content_download/ai/library"
mkdir -p "$AI_LIBRARY_DIR"
# A headless server can't fetch AI libraries from BaNaNaS. Install the
# vendored dependencies and require SuperLib 13 + Pathfinder.Road 3, which
# RoadBuilder uses for high-level route construction.
if ls "$REPO_DIR"/ottd_user/ai/library/*.tar >/dev/null 2>&1; then
  cp "$REPO_DIR"/ottd_user/ai/library/*.tar "$AI_LIBRARY_DIR/"
else
  echo "No vendored AI libraries found under ottd_user/ai/library." >&2
  exit 1
fi

for library in "5350524c-SuperLib-13.tar" "5046524f-Pathfinder.Road-3.tar"; do
  if [ ! -f "$AI_LIBRARY_DIR/$library" ]; then
    echo "Missing required AI library: $AI_LIBRARY_DIR/$library" >&2
    echo "Ensure SuperLib 13 and Pathfinder.Road 3 are in $AI_LIBRARY_DIR, then rerun setup_arena.sh." >&2
    exit 1
  fi
done
say "AI libraries installed (SuperLib 13 + Pathfinder.Road 3 and dependencies)."

# Generate a bridge without towns: the scenario already contains its towns.
python3 - "$OTTD_DIR/game" "$REPO_DIR" "$GS_SCENARIO" <<'PY'
import sys
from pathlib import Path

out_dir, repo, scenario = sys.argv[1:4]
sys.path.insert(0, str(Path(repo) / "agent" / "sandbox"))
import bridge_gs

meta = bridge_gs.generate_bridge_with_towns(
    [], scenario, out_dir=Path(out_dir)
)
print("bridge GS:", meta["path"])
PY
say "Scenario GameScripts are selected in the Scenario Editor; select '$GS_NAME' there to use this bridge."

# 4. Config — admin port + insecure login + AI slot + GS slot -------------
# OpenTTD 15.x DISABLES password admin login by default; admin_client.py
# uses it, so allow_insecure_admin_login MUST be true. AIs/GS load from
# slot lines ("none" = empty; replace with the script's GetName()).
CFG="$OTTD_DIR/openttd.cfg"
say "Writing config with admin port + AI + GameScript…"
python3 - "$CFG" "$ADMIN_PW" "$ADMIN_PORT" "$SERVER_NAME" \
  "$PUBLIC" "$MAX_COMPANIES" "$MAX_CLIENTS" "$SERVER_PASSWORD" \
  "$GS_NAME" "$AI_NAME" <<'PY'
import sys, re, os

cfg, pw, port, name = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
public, max_co, max_cl, srv_pw = sys.argv[5], sys.argv[6], sys.argv[7], sys.argv[8]
gs_name = sys.argv[9]
ai_name = sys.argv[10]
s = open(cfg).read() if os.path.exists(cfg) else ""

def set_kv(s, section, key, val):
    pat = re.compile(r"(\[" + re.escape(section) + r"\]\n)(.*?)(?=\n\[|\Z)", re.S)
    m = pat.search(s)
    if not m:
        return s.rstrip() + f"\n\n[{section}]\n{key} = {val}\n"
    blk = m.group(2)
    if re.search(rf"^{re.escape(key)}\s*=", blk, re.M):
        blk = re.sub(rf"^{re.escape(key)}\s*=.*$", f"{key} = {val}", blk, flags=re.M)
    else:
        blk = blk + f"{key} = {val}\n"
    return s[:m.start(2)] + blk + s[m.end(2):]

for sec, k, v in [
    ("network", "admin_password", pw),
    ("network", "server_admin_port", port),
    ("network", "allow_insecure_admin_login", "true"),
    ("network", "server_name", name),
    ("network", "server_game_type", public),   # 0=LAN/local, 1=public, 2=invite-only
    ("network", "max_companies", "1"),
    ("network", "max_clients", max_cl),
    ("network", "server_password", srv_pw),
    ("network", "autoclean_companies", "false"),
    ("ai", "ai_in_multiplayer", "true"),
    ("difficulty", "max_no_competitors", "0"),
]:
    s = set_kv(s, sec, k, v)

# AI + GS slots. CRITICAL: OpenTTD's config parser truncates the script
# name at the first SPACE ("Nutz Executor" -> "Nutz" -> "not found"), so the
# name MUST be quoted. Replace the whole section body to stay idempotent
# across OpenTTD's own config rewrites (it resets unknown slots to "none").
def set_section(s, name, body):
    pat = re.compile(r"\[" + re.escape(name) + r"\]\n(?:.*?\n)*?(?=\n\[|\Z)")
    block = f"[{name}]\n{body}\n"
    return pat.sub(block, s, count=1) if ("[" + name + "]") in s else s.rstrip() + f"\n\n{block}"

s = set_section(s, "ai_players", f'"{ai_name}" = \nnone = \nnone = \nnone = ')
s = set_section(s, "game_scripts", f'"{gs_name}" = ')

open(cfg, "w").write(s)
print("config written:", cfg)
PY

# 5. Launch dedicated server ----------------------------------------------
mkdir -p "$OTTD_DIR/logs"
FIFO=/tmp/ottd_cmd; LOG=/tmp/ottd_stdout.log
DASH_LOG="$OTTD_DIR/logs/dashboard.log"
# Keep the FIFO open for console input. Redirect the keeper's streams to
# /dev/null so it never holds this script's stdout/stderr open (else a caller
# that pipes our output hangs waiting for EOF).
mkfifo "$FIFO"
tail -f /dev/null 2>/dev/null </dev/null > "$FIFO" &
FIFO_PID=$!
say "Starting dedicated server from ${SCENARIO}…"
"$OTTD_BIN" -D ":$GAME_PORT" -d script=2 -g "$SCENARIO" -c "$CFG" > "$LOG" 2>&1 < "$FIFO" &
SERVER_PID=$!
if ! python3 - "$SERVER_PID" "$ADMIN_PORT" <<'PY'
import os
import socket
import sys
import time

pid, port = map(int, sys.argv[1:])
deadline = time.monotonic() + 30
while time.monotonic() < deadline:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        raise SystemExit("OpenTTD exited during startup")
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            break
    except OSError:
        time.sleep(0.5)
else:
    raise SystemExit("OpenTTD admin port did not become ready")
PY
then
  kill "$SERVER_PID" 2>/dev/null || true
  kill "$FIFO_PID" 2>/dev/null || true
  echo "OpenTTD failed to start; see $LOG" >&2
  exit 1
fi

echo 'cmgamespeed 250' > "$FIFO"
echo 'debug_level script=5' > "$FIFO"

# Start the AI via the admin port. The [ai_players] slot alone doesn't spawn
# an AI on a dedicated -g game, so kick it explicitly (rcon, reliable).
say "Starting the $AI_NAME AI…"
python3 - "$ADMIN_PORT" "$ADMIN_PW" "$REPO_DIR/agent" "$AI_NAME" <<'PY' || warn "could not auto-start AI — run: (admin) start_ai \"$AI_NAME\""
import sys, time
sys.path.insert(0, sys.argv[3])
from admin_client import OpenTTDAdminClient as C
port, pw, ai_name = int(sys.argv[1]), sys.argv[2], sys.argv[4]
c = C(password=pw, port=port); c.connect()
c.rcon(f'start_ai "{ai_name}"')
time.sleep(4); c._poll(2); time.sleep(2)
comps = getattr(c, "companies", {})
print("  AI company:", comps if comps else "(none yet — it may take a game-month)")
c.close()
PY

# 6. Web dashboard — view the game in any browser (no native client) --------
DASH_PORT="${DASH_PORT:-8080}"
if [ "${START_DASHBOARD:-1}" = "1" ]; then
  say "Starting web dashboard…"
  ( cd "$REPO_DIR" && ADMIN_PW="$ADMIN_PW" python3 -m agent.sandbox.dashboard \
      --admin-port "$ADMIN_PORT" --port "$DASH_PORT" > "$DASH_LOG" 2>&1 & )
  sleep 2
fi

# If public, OpenTTD registers with the Game Coordinator and logs an invite
# code remote players use to join without any port-forwarding.
NET_LINE="server name : $SERVER_NAME   (Multiplayer → Search LAN)"
if [ "$PUBLIC" != "0" ]; then
  INVITE="$(grep -oiE "invite code[: ]+\+[A-Za-z0-9]+" "$LOG" | grep -oE "\+[A-Za-z0-9]+" | tail -1 || true)"
  [ -z "$INVITE" ] && INVITE="(registering… check: tail -f $LOG | grep -i invite)"
  NET_LINE="visibility  : PUBLIC (game type $PUBLIC) — remote clients join by invite code
  invite code : $INVITE   (OpenTTD → Multiplayer → Add server → paste this)"
fi

cat <<EOF

$(say "Arena server is up.")
  dashboard   : http://localhost:$DASH_PORT      ← open this to watch the game
  server name : $SERVER_NAME   (Multiplayer → Search LAN)
  companies   : up to $MAX_COMPANIES ($MAX_CLIENTS clients) can share this world
  game port   : 127.0.0.1:$GAME_PORT   (join here to watch/play natively)
  admin port  : 127.0.0.1:$ADMIN_PORT  (password: $ADMIN_PW — the MCP layer uses this)
  console     : echo "<cmd>" > $FIFO    (e.g.  echo "companies" > $FIFO)
  server pid  : $SERVER_PID
  logs        : tail -f $LOG   $DASH_LOG

Next:
  • Watch it:     open http://localhost:$DASH_PORT   (browser + Kitesurf; JSON at /state.json)
  • Play it:      open -a OpenTTD  → Multiplayer → join 127.0.0.1
  • Drive it:     python3 -m agent.sandbox.mcp_server        (stdio, local agent)
  • Serve remote: python3 -m agent.sandbox.mcp_http --port 8990   (HTTP, for distant agents)
  • Autoplay:     python3 -u -m agent.sandbox.conductor --interval 30 --intra-town
                  (dispatches blueprints the Nutz Executor builds — this is what
                   makes agents actually build)
EOF

# 7. Run pause and finance polling scripts in background
PAUSE_SCRIPT="${REPO_DIR}/agent/pause_at_year.py"
FINANCE_SCRIPT="${REPO_DIR}/agent/poll_finances.py"
FINANCE_OUTPUT="${OTTD_DIR}/logs/finances-${LOG_TIMESTAMP}.csv"

if [ "${ENABLE_PAUSE:-1}" = "1" ]; then
  say "Starting pause-at-year script (target: ${PAUSE_YEAR:-1980}-${PAUSE_MONTH:-1})..."
  python3 "$PAUSE_SCRIPT" "${PAUSE_YEAR:-1980}" "${PAUSE_MONTH:-1}" > "$OTTD_DIR/logs/pause-${LOG_TIMESTAMP}.log" 2>&1 &
fi

if [ "${ENABLE_FINANCE_POLL:-1}" = "1" ]; then
  say "Starting finance polling script (interval: ${FINANCE_INTERVAL:-1} month(s))..."
  python3 "$FINANCE_SCRIPT" --output "$FINANCE_OUTPUT" --interval "${FINANCE_INTERVAL:-1}" \
    --admin-port "$ADMIN_PORT" --admin-pw "$ADMIN_PW" > "$OTTD_DIR/logs/finance-poll-${LOG_TIMESTAMP}.log" 2>&1 &
fi