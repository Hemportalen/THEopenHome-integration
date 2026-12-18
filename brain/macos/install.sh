#!/bin/bash
# Installs THEsmartHome's brain on the Mac Studio, next to Ollama, and starts it at login.
#
#   ./install.sh [model]       model: the Ollama model for suggestions (default qwen3:14b)
#
# Prints the address and token to enter in Home Assistant:
# Settings → Devices & services → THEsmartHome → Configure → Assistant.
set -euo pipefail

HERE="$(cd "$(dirname "$0")/.." && pwd)"
HOME_DIR="$HOME/Library/Application Support/THEsmartHome"
VENV="$HOME_DIR/venv"
PLIST="$HOME/Library/LaunchAgents/se.thesmarthome.brain.plist"
MODEL="${1:-qwen3:14b}"

# Before the rename to THEsmartHome the brain was THEopenHome's: stop it and move its
# history, recordings and token over (the token stays the same, so Home Assistant needs
# no change). Its venv is made again, since a venv cannot be moved.
OLD_DIR="$HOME/Library/Application Support/THEopenHome"
OLD_PLIST="$HOME/Library/LaunchAgents/se.theopenhome.brain.plist"
if [ -f "$OLD_PLIST" ]; then
  launchctl unload "$OLD_PLIST" 2>/dev/null || true
  rm -f "$OLD_PLIST"
fi
if [ -d "$OLD_DIR" ] && [ ! -e "$HOME_DIR" ]; then
  mv "$OLD_DIR" "$HOME_DIR"
  rm -rf "$HOME_DIR/venv"
  echo "Moved the brain from THEopenHome to THEsmartHome."
fi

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
    "$HERE/macos/se.thesmarthome.brain.plist" > "$PLIST"
chmod 600 "$PLIST"

launchctl bootout "gui/$(id -u)" "$PLIST" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"

if command -v ollama >/dev/null; then
  ollama pull "$MODEL"
fi

ADDRESS="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || hostname)"
echo
echo "THEsmartHome's brain is running."
echo "In Home Assistant: THEsmartHome → Configure → Assistant"
echo "  Address: http://$ADDRESS:8765"
echo "  Token:   $TOKEN"
