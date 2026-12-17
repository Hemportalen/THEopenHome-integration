#!/usr/bin/env bash
# Copy the shareable THEopenHome configuration from the main repository into the
# integration's payload. Only folders and files owned by THEopenHome are copied.
# The wall panels' integration is built and packed as payload/integrations/theopenhome_panels.zip,
# which THEopenHome copies into custom_components when it is missing or older.
set -euo pipefail
repo="${1:?usage: sync-payload.sh /path/to/THEopenHome}"
src="$repo/Home Assistant/config"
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

panels="$repo/Wall Panels/Panels/home-assistant"
if [ -d "$panels" ] && [ "${SKIP_PANELS:-}" != 1 ]; then
  [ "${SKIP_PANELS_BUILD:-}" = 1 ] || "$panels/scripts/sync.sh"
  mkdir -p "$dst/integrations"
  (cd "$panels/custom_components/theopenhome_panels" && \
    python3 - "$dst/integrations/theopenhome_panels.zip" <<'PY'
import os, sys, zipfile
with zipfile.ZipFile(sys.argv[1], "w", zipfile.ZIP_DEFLATED) as zf:
    for root, dirs, files in os.walk("."):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for name in sorted(files):
            path = os.path.join(root, name)
            info = zipfile.ZipInfo(os.path.normpath(path), (2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            with open(path, "rb") as f:
                zf.writestr(info, f.read())
PY
  )
fi
echo "Synced $repo -> $dst"
