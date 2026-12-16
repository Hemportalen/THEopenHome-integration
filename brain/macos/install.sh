#!/bin/bash
# Installs THEopenHome's brain on the Mac Studio, next to Ollama, and starts it at login.
#
#   ./install.sh [model]       model: the Ollama model for suggestions (default qwen3:14b)
#
# Prints the address and token to enter in Home Assistant:
# Settings → Devices & services → THEopenHome → Configure → Assistant.
set -euo pipefail

HERE="$(cd "$(dirname "$0")/.." && pwd)"
HOME_DIR="$HOME/Library/Application Support/THEopenHome"
VENV="$HOME_DIR/venv"
PLIST="$HOME/Library/LaunchAgents/se.theopenhome.brain.plist"
MODEL="${1:-qwen3:14b}"

mkdir -p "$HOME_DIR" "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
python3 -m venv "$VENV"
"$VENV/bin/pip" install --quiet --upgrade pip
"$VENV/bin/pip" install --quiet "$HERE[voice]"

TOKEN_FILE="$HOME_DIR/token"
if [ ! -s "$TOKEN_FILE" ]; then
  openssl rand -hex 24 > "$TOKEN_FILE"
  chmod 600 "$TOKEN_FILE"
fi
TOKEN="$(cat "$TOKEN_FILE")"

sed -e "s|@PYTHON@|$VENV/bin/python|g" \
    -e "s|@TOKEN@|$TOKEN|" \
    -e "s|@MODEL@|$MODEL|" \
    -e "s|@LOGS@|$HOME/Library/Logs|" \
    -e "s|@HERE@|$HERE|g" \
    "$HERE/macos/se.theopenhome.brain.plist" > "$PLIST"
chmod 600 "$PLIST"

launchctl bootout "gui/$(id -u)" "$PLIST" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"

if command -v ollama >/dev/null; then
  ollama pull "$MODEL"
fi

ADDRESS="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || hostname)"
echo
echo "THEopenHome's brain is running."
echo "In Home Assistant: THEopenHome → Configure → Assistant"
echo "  Address: http://$ADDRESS:8765"
echo "  Token:   $TOKEN"
