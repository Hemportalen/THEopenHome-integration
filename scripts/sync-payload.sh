#!/usr/bin/env bash
# Copy the shareable THEsmartHome configuration from the main repository into the
# integration's payload. Only folders and files owned by THEsmartHome are copied.
# The wall panels' parts that are built in the main repository (the panel UI, the installer, the
# agent, and THEtv's THEtv.apk) are copied into custom_components/thesmarthome/panels/.
set -euo pipefail
repo="${1:?usage: sync-payload.sh /path/to/THEsmartHome}"
src="$repo/Home Assistant/config"
dst="$(cd "$(dirname "$0")/.." && pwd)/custom_components/thesmarthome/payload"
[ -d "$src" ] || { echo "Not found: $src" >&2; exit 1; }
rm -rf "$dst"
mkdir -p "$dst"
cd "$src"
for d in packages/thesmarthome themes/thesmarthome blueprints/automation/thesmarthome \
         blueprints/script/thesmarthome custom_sentences esphome/thesmarthome; do
  [ -d "$d" ] || continue
  mkdir -p "$dst/$d"
  cp -R "$d/." "$dst/$d/"
done
cp secrets.example.yaml "$dst/"

# The wall panels: the UI (app/, built), what Home Assistant installs on a panel (install.sh and
# agent/, with checksums for the agent's self-update) and THEtv.apk (THEtv), into panels/.
#   SKIP_PANELS=1 none of it, SKIP_PANELS_BUILD=1 the UI as already built, SKIP_THETV=1 no THEtv.apk.
panels="$repo/Wall Panels/Panels"
cc="$(dirname "$dst")/panels"
if [ -d "$panels/app" ] && [ "${SKIP_PANELS:-}" != 1 ]; then
  [ "${SKIP_PANELS_BUILD:-}" = 1 ] || (cd "$panels/app" && npm ci --no-audit --no-fund >/dev/null && npm run build >/dev/null)
  rm -rf "$cc/frontend" "$cc/panel_files"
  cp -r "$panels/app/dist" "$cc/frontend"
  mkdir -p "$cc/panel_files/agent"
  cp "$panels/install.sh" "$cc/panel_files/install.sh"
  cp "$panels/agent/thesmarthome_panel_agent.py" "$panels/agent/rotate.sh" "$panels/agent/touch.sh" "$panels/agent/otbr.sh" \
     "$panels/agent/thesmarthome-panel-agent.service" "$panels/agent/thesmarthome-kiosk.service" \
     "$panels/agent/thesmarthome-otbr.service" "$panels/agent/99-thesmarthome-thread.rules" \
     "$cc/panel_files/agent/"
  python3 - "$cc/panel_files/agent" "$panels/agent/thesmarthome_panel_agent.py" <<'PY'
import hashlib, json, pathlib, re, sys
d = pathlib.Path(sys.argv[1])
version = re.search(r'^VERSION = "([^"]+)"', pathlib.Path(sys.argv[2]).read_text(), re.M).group(1)
files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(d.iterdir()) if p.name != "manifest.json"}
(d / "manifest.json").write_text(json.dumps({"version": version, "files": files}, indent=2) + "\n")
print("agent", version, len(files), "files")
PY
  grep -q "AGENT_VERSION = \"$(sed -n 's/^VERSION = "\(.*\)".*/\1/p' "$panels/agent/thesmarthome_panel_agent.py")\"" "$cc/const.py" \
    || { echo "AGENT_VERSION in panels/const.py does not match the agent's VERSION" >&2; exit 1; }

  # THEtv.apk (THEtv), so THEtv can be installed from Home Assistant: $THETV_APK, or else the
  # newest THEtv release (tag thetv-v*) of THEsmartHome, fetched with gh.
  thetv="$cc/thetv"
  if [ "${SKIP_THETV:-}" != 1 ]; then
    rm -rf "$thetv"; mkdir -p "$thetv"
    if [ -n "${THETV_APK:-}" ]; then
      cp "$THETV_APK" "$thetv/THEtv.apk"
    else
      tmp="$(mktemp -d)"
      asset="$(gh api repos/Hemportalen/THEsmartHome/releases --jq '[.[] | select(.tag_name | startswith("thetv-v"))][0] | "\(.tag_name) \(.assets[0].id)"')"
      echo "THEtv.apk from THEtv release ${asset% *}"
      gh api -H "Accept: application/octet-stream" "repos/Hemportalen/THEsmartHome/releases/assets/${asset#* }" > "$tmp/thetv.zip"
      (cd "$tmp" && unzip -q thetv.zip)
      cp "$(find "$tmp" -name THEtv.apk | head -1)" "$thetv/THEtv.apk"
      rm -rf "$tmp"
    fi
  fi
fi
echo "Synced $repo -> $dst"
