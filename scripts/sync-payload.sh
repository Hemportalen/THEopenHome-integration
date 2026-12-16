#!/usr/bin/env bash
# Copy the shareable THEopenHome configuration from the main repository into the
# integration's payload. Only folders and files owned by THEopenHome are copied.
set -euo pipefail
src="${1:?usage: sync-payload.sh /path/to/THEopenHome}/Home Assistant/config"
dst="$(cd "$(dirname "$0")/.." && pwd)/custom_components/theopenhome/payload"
[ -d "$src" ] || { echo "Not found: $src" >&2; exit 1; }
rm -rf "$dst"
mkdir -p "$dst"
cd "$src"
for d in packages/theopenhome themes/theopenhome blueprints/automation/theopenhome \
         blueprints/script/theopenhome custom_sentences esphome/theopenhome; do
  [ -d "$d" ] || continue
  mkdir -p "$dst/$d"
  cp -R "$d/." "$dst/$d/"
done
cp secrets.example.yaml "$dst/"
echo "Synced $src -> $dst"
