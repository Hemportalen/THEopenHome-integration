#!/usr/bin/env bash
# THEsmartHome panel installer
#
# Normally Home Assistant runs this for you: add the panel under Settings → Devices &
# services (it is found on the network, or THEsmartHome > Add device > Wall panel).
#
# It can also be run by hand on the panel over SSH, on a freshly installed
# Raspberry Pi OS (Lite or with desktop, 64-bit):
#   curl -fsSL <url of this file> | sudo HA_URL=http://homeassistant.local:8123 bash
#
# Options (put them between sudo and bash):
#   HA_URL=http://192.168.50.10:8123   Home Assistant address (default: http://homeassistant.local:8123)
#   PANEL_ID=kitchen                   Panel ID (default: the hostname)
#   NO_REBOOT=1                        Do not restart when done
#   BT_PROXY=0                         Do not install the Bluetooth proxy
#   LOCAL_FILES=/path                  Agent files and agent.json are here (set by Home Assistant)
#
# What it does:
#   1. Network: Ethernet (PoE) turns Wi-Fi off; Wi-Fi keeps Wi-Fi on with power saving off
#   2. Updates the system (kernel and screen firmware) and installs Chromium, cage
#      (a minimal kiosk compositor), wlr-randr and MQTT for Python
#   3. Screen: makes sure Touch Display 2 is detected at boot, turns touch with the screen
#   4. Kiosk: starts the panel UI full screen on boot, without a desktop
#   5. Panel agent: brightness, screen, orientation, restart and updates, over MQTT
#   6. Bluetooth proxy: the panel's own Bluetooth radio, for Home Assistant (btproxy)
#   7. Thread border router: starts by itself when an nRF52840 (OpenThread RCP) is plugged in
set -euo pipefail

HA_URL="${HA_URL:-http://homeassistant.local:8123}"
PANEL_ID="${PANEL_ID:-$(hostname)}"
KIOSK_USER="${SUDO_USER:-}"
LOCAL_FILES="${LOCAL_FILES:-}"
BT_PROXY="${BT_PROXY:-1}"
ETC=/etc/thesmarthome-panel
OPT=/opt/thesmarthome-panel

say()  { printf '\n==> %s\n' "$*"; }
ok()   { printf '    %s\n' "$*"; }
fail() { printf '\nError: %s\n' "$*" >&2; exit 1; }

# --- Checks ------------------------------------------------------------------
[ "$(id -u)" -eq 0 ] || fail "Run with sudo."
[ -n "$KIOSK_USER" ] && [ "$KIOSK_USER" != root ] || fail "Run with sudo from the panel's normal user, not as root."
id "$KIOSK_USER" >/dev/null 2>&1 || fail "User $KIOSK_USER not found."
if ! tr -d '\0' < /proc/device-tree/model 2>/dev/null | grep -q "Raspberry Pi"; then
  ok "Warning: this does not look like a Raspberry Pi. Continuing anyway."
fi
case "$PANEL_ID" in *[!a-zA-Z0-9_-]*|"") fail "PANEL_ID may only contain letters, digits, - and _ (got: $PANEL_ID)";; esac

echo "THEsmartHome panel installer"
ok "Panel ID:       $PANEL_ID"
ok "Home Assistant: $HA_URL"
ok "User:           $KIOSK_USER"

# --- 1. Network --------------------------------------------------------------
say "1/7 Network"
NET="unknown"
if command -v nmcli >/dev/null; then
  ETH_DEV="$(nmcli -t -f DEVICE,TYPE,STATE device | awk -F: '$2=="ethernet" && $3=="connected" {print $1; exit}')"
  WIFI_DEV="$(nmcli -t -f DEVICE,TYPE,STATE device | awk -F: '$2=="wifi" && $3=="connected" {print $1; exit}')"
  if [ -n "$ETH_DEV" ]; then
    nmcli radio wifi off
    ok "Ethernet (PoE) on $ETH_DEV. Wi-Fi turned off: the panel only uses the cable"
    NET="ethernet"
  elif [ -n "$WIFI_DEV" ]; then
    CON="$(nmcli -t -f NAME,DEVICE connection show --active | awk -F: -v d="$WIFI_DEV" '$2==d {print $1; exit}')"
    [ -n "$CON" ] && nmcli connection modify "$CON" 802-11-wireless.powersave 2
    ok "Wi-Fi on $WIFI_DEV, power saving off so the panel stays reachable"
    NET="wifi"
  else
    fail "No network connection. Connect the Ethernet cable (or set up Wi-Fi) and try again."
  fi
else
  ok "NetworkManager not found: network left as it is"
fi

# --- 2. Packages -------------------------------------------------------------
say "2/7 System update and packages"
export DEBIAN_FRONTEND=noninteractive
APT_OPTS="-y -qq -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold"
apt-get update -qq
# Kernel and firmware: Touch Display 2 (above all the 10") needs a current kernel.
# shellcheck disable=SC2086
apt-get full-upgrade $APT_OPTS >/dev/null
ok "System up to date (kernel and firmware)"
# shellcheck disable=SC2086
apt-get install $APT_OPTS --no-install-recommends cage chromium wlr-randr python3-paho-mqtt curl >/dev/null
ok "Chromium, cage, wlr-randr and paho-mqtt installed"
if command -v rpi-eeprom-update >/dev/null; then
  # Raspberry Pi 4 and 5 boot firmware. Applied at the next start.
  rpi-eeprom-update -a >/dev/null 2>&1 && ok "Boot firmware (EEPROM) up to date" \
    || ok "Warning: could not update the boot firmware (EEPROM). Continuing."
fi

# --- 3. Screen ---------------------------------------------------------------
say "3/7 Screen"
CFG=/boot/firmware/config.txt
[ -f "$CFG" ] || CFG=/boot/config.txt
if [ -f "$CFG" ]; then
  # Touch Display 2 is found by the firmware at boot when display_auto_detect=1 and the
  # KMS graphics driver is on. Both are the default on Raspberry Pi OS, but may have
  # been turned off. Added lines go under [all], so no [pi4]/[cm5] section can hide them.
  cfg_added=""
  if grep -Eq '^[[:space:]]*display_auto_detect=0' "$CFG"; then
    sed -i -E 's/^[[:space:]]*display_auto_detect=0/display_auto_detect=1/' "$CFG"
    ok "display_auto_detect turned back on in $CFG"
  fi
  grep -Eq '^[[:space:]]*display_auto_detect=1' "$CFG" || cfg_added="$cfg_added display_auto_detect=1"
  grep -Eq '^[[:space:]]*dtoverlay=vc4-kms-v3d' "$CFG" || cfg_added="$cfg_added dtoverlay=vc4-kms-v3d"
  if [ -n "$cfg_added" ]; then
    printf '\n[all]\n# THEsmartHome panel: Touch Display 2\n' >> "$CFG"
    for line in $cfg_added; do echo "$line" >> "$CFG"; done
    ok "Added to $CFG:$cfg_added"
  fi
else
  ok "Warning: config.txt not found; screen settings left as they are"
fi
if tr -d '\0' < /proc/device-tree/model 2>/dev/null | grep -q "Compute Module"; then
  ok "Compute Module: DSI screens are not detected automatically. Add the screen's"
  ok "dtoverlay to $CFG (see Raspberry Pi's Touch Display 2 documentation)."
fi
DSI=""
for st in /sys/class/drm/card*-DSI-*/status; do
  [ -f "$st" ] && [ "$(cat "$st")" = connected ] && DSI="$(basename "$(dirname "$st")" | sed 's/^card[0-9]*-//')"
done
if [ -n "$DSI" ]; then ok "Touch screen found on $DSI"
else ok "No touch screen on the DSI connector right now. It is used at the next start if it is connected."
fi

# --- 3. Kiosk ----------------------------------------------------------------
say "4/7 Kiosk"
install -d -m 755 "$ETC" "$OPT/agent"
URL="${HA_URL%/}/thesmarthome-panel/?panel=${PANEL_ID}"
printf 'KIOSK_USER=%s\nPANEL_URL=%s\n' "$KIOSK_USER" "$URL" > "$ETC/kiosk.env"
[ -f "$ETC/orientation" ] || echo port > "$ETC/orientation"

fetch() { # fetch <name> <dest>: from LOCAL_FILES or from Home Assistant
  if [ -n "$LOCAL_FILES" ]; then install -m "${3:-644}" "$LOCAL_FILES/agent/$1" "$2"
  else curl -fsSL "${HA_URL%/}/thesmarthome-panel/agent/$1" -o "$2" && chmod "${3:-644}" "$2"; fi
}
fetch thesmarthome-kiosk.service /etc/systemd/system/thesmarthome-kiosk.service
sed -i "s/__KIOSK_USER__/$KIOSK_USER/" /etc/systemd/system/thesmarthome-kiosk.service
usermod -aG video,render,input "$KIOSK_USER"

# No desktop, no login prompt on the screen: the kiosk owns tty1.
systemctl disable --now lightdm.service 2>/dev/null || true
systemctl disable getty@tty1.service 2>/dev/null || true
systemctl set-default graphical.target >/dev/null
ok "Opens $URL full screen at boot (no desktop, no screen blanking)"

# --- 4. Panel agent ----------------------------------------------------------
say "5/7 Panel agent"
for f in thesmarthome_panel_agent.py rotate.sh touch.sh otbr.sh manifest.json; do
  mode=644; case "$f" in *.py|*.sh) mode=755;; esac
  fetch "$f" "$OPT/agent/$f" "$mode"
done
fetch thesmarthome-panel-agent.service /etc/systemd/system/thesmarthome-panel-agent.service
"$OPT/agent/touch.sh" >/dev/null
ok "Touch input follows the screen's orientation ($(cat "$ETC/orientation"))"
if [ -n "$LOCAL_FILES" ] && [ -f "$LOCAL_FILES/agent.json" ]; then
  install -m 600 "$LOCAL_FILES/agent.json" "$ETC/agent.json"
  ok "Connected to Home Assistant's MQTT broker"
elif [ ! -f "$ETC/agent.json" ]; then
  printf '{"panel_id": "%s", "ha_url": "%s", "mqtt": null}\n' "$PANEL_ID" "$HA_URL" > "$ETC/agent.json"
  chmod 600 "$ETC/agent.json"
  ok "Add the panel in Home Assistant to connect the agent (Settings → Devices & services)"
fi
systemctl daemon-reload
systemctl enable thesmarthome-kiosk.service thesmarthome-panel-agent.service >/dev/null
systemctl restart thesmarthome-panel-agent.service
ok "Agent running"

# --- 6. Bluetooth proxy -----------------------------------------------------
# btproxy (github.com/yuzi-co/btproxy, MIT) speaks the same API as ESPHome's Bluetooth
# proxy, so Home Assistant finds it as an ESPHome device and uses the panel's radio
# for Bluetooth devices in the room. It comes from btproxy's signed apt repository, so
# it is updated with the rest of the system, or else from btproxy's latest GitHub release.
# btproxy cannot take an encryption key from Home Assistant, so the panel makes its own
# (/etc/btproxy.key, root only); the agent reports it and THEsmartHome adds the proxy with it.
BTPROXY_KEY_FPR=5D15BAA83BB1BC6138D38DC47493FF184AB28213
say "6/7 Bluetooth proxy"
if [ "$BT_PROXY" = 1 ]; then
  bt_bin=""
  key=$(mktemp)
  # shellcheck disable=SC2086
  if apt-get install $APT_OPTS --no-install-recommends gpg >/dev/null \
     && curl -fsSL https://yuzi-co.github.io/btproxy/keys/btproxy.gpg -o "$key" \
     && [ "$(gpg --show-keys --with-colons "$key" 2>/dev/null | awk -F: '/^fpr/ {print $10; exit}')" = "$BTPROXY_KEY_FPR" ] \
     && install -m 644 "$key" /usr/share/keyrings/btproxy.gpg \
     && curl -fsSL https://yuzi-co.github.io/btproxy/deb/btproxy.sources -o /etc/apt/sources.list.d/btproxy.sources \
     && apt-get update -qq && apt-get install $APT_OPTS btproxy >/dev/null; then
    bt_bin=/usr/bin/btproxy
  else
    rm -f /etc/apt/sources.list.d/btproxy.sources
    apt-get update -qq >/dev/null 2>&1 || true
    # btproxy's latest release on GitHub, for this panel's processor, checked against the
    # release's SHA-256 sums when it has them.
    case "$(uname -m)" in aarch64|arm64) arch=arm64 ;; armv7l|armv6l) arch=armv7 ;; *) arch="$(uname -m)" ;; esac
    rel=$(mktemp -d)
    if curl -fsSL https://api.github.com/repos/yuzi-co/btproxy/releases/latest -o "$rel/release.json"; then
      url=$(python3 - "$rel/release.json" "$arch" <<'PY'
import json, re, sys
assets = json.load(open(sys.argv[1])).get("assets", [])
for a in assets:
    n = a["name"].lower()
    if "linux" in n and sys.argv[2] in n and not re.search(r"\.(ipk|apk|deb|rpm|sha256|sig|asc|txt)$", n):
        print(a["browser_download_url"]); break
PY
)
      sums=$(python3 -c 'import json,sys; print(next((a["browser_download_url"] for a in json.load(open(sys.argv[1])).get("assets", []) if "sha256" in a["name"].lower() or "checksum" in a["name"].lower()), ""))' "$rel/release.json")
      if [ -n "$url" ] && curl -fsSL "$url" -o "$rel/${url##*/}"; then
        ok_sum=1
        if [ -n "$sums" ] && curl -fsSL "$sums" -o "$rel/sums"; then
          (cd "$rel" && grep -F "${url##*/}" sums | sha256sum -c --status) || ok_sum=0
        fi
        if [ "$ok_sum" = 1 ]; then
          case "$url" in
            *.tar.gz|*.tgz) tar -xzf "$rel/${url##*/}" -C "$rel" && found=$(find "$rel" -type f -name btproxy | head -n1) ;;
            *) found="$rel/${url##*/}" ;;
          esac
          [ -n "${found:-}" ] && install -m 755 "$found" /usr/local/bin/btproxy && bt_bin=/usr/local/bin/btproxy
        else
          ok "Warning: btproxy's download did not match its checksum."
        fi
      fi
    fi
    rm -rf "$rel"
    if [ -n "$bt_bin" ] && [ ! -f /etc/systemd/system/btproxy.service ] && [ ! -f /lib/systemd/system/btproxy.service ]; then
      cat > /etc/systemd/system/btproxy.service <<'UNIT'
[Unit]
Description=btproxy, Bluetooth proxy for Home Assistant
After=network-online.target
Wants=network-online.target

[Service]
ExecStart=/usr/local/bin/btproxy -config /etc/btproxy/config.json
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT
    fi
  fi
  rm -f "$key"
  if [ -n "$bt_bin" ]; then
    install -d -m 700 /etc/btproxy
    if [ ! -s /etc/btproxy.key ]; then
      head -c 32 /dev/urandom | base64 > /etc/btproxy.key
    fi
    chmod 600 /etc/btproxy.key
    if [ ! -f /etc/btproxy/config.json ]; then
      # Its own MAC (the Ethernet MAC, marked locally administered), so it becomes a device
      # of its own in Home Assistant instead of merging into the panel's device.
      eth_mac=$(cat /sys/class/net/eth0/address 2>/dev/null || true)
      bt_mac=""
      [ -n "$eth_mac" ] && bt_mac=$(printf '%02x%s' $(( 0x${eth_mac%%:*} | 2 )) "${eth_mac#??}")
      printf '{"name": "%s-bluetooth", "encryption-key-file": "/etc/btproxy.key"%s}\n' "$PANEL_ID" \
        "${bt_mac:+, \"mac\": \"$bt_mac\"}" > /etc/btproxy/config.json
      chmod 600 /etc/btproxy/config.json
    fi
    # Started with the config file however it was installed (the agent keeps this in step).
    install -d /etc/systemd/system/btproxy.service.d
    printf '[Service]\nExecStart=\nExecStart=%s -config /etc/btproxy/config.json\n' "$bt_bin" \
      > /etc/systemd/system/btproxy.service.d/thesmarthome.conf
    systemctl daemon-reload
    # The panel needs no Bluetooth of its own (no headphones, no keyboard), so btproxy
    # gets the radio to itself through the kernel, without bluetoothd.
    systemctl disable --now bluetooth.service >/dev/null 2>&1 || true
    systemctl enable btproxy.service >/dev/null
    systemctl restart btproxy.service
    ok "Running, encrypted. THEsmartHome adds it to Home Assistant: $PANEL_ID-bluetooth"
  else
    ok "Warning: btproxy could not be installed. Bluetooth proxy skipped."
  fi
else
  ok "Skipped (BT_PROXY=0)"
fi

# --- 7. Thread border router -----------------------------------------------
# An nRF52840 with OpenThread's RCP firmware on USB makes the panel a Thread border
# router (OpenThread's official container), so Thread reaches every room with a panel.
# udev starts it when the radio is plugged in, also later, and stops it when it is
# unplugged. Home Assistant adds it and gives it the house's Thread network.
say "7/7 Thread border router"
fetch 99-thesmarthome-thread.rules /etc/udev/rules.d/99-thesmarthome-thread.rules
fetch thesmarthome-otbr.service /etc/systemd/system/thesmarthome-otbr.service
systemctl daemon-reload
udevadm control --reload-rules 2>/dev/null || true
udevadm trigger --subsystem-match=tty --action=add 2>/dev/null || true
udevadm settle 2>/dev/null || true
if [ -e /dev/thesmarthome-thread ]; then
  # Installed now, so the border router is ready without waiting at the next start.
  if "$OPT/agent/otbr.sh" prepare; then
    systemctl start thesmarthome-otbr.service || true
    ok "Thread radio found: border router running. Home Assistant adds it by itself."
  else
    ok "Warning: Thread radio found, but the border router could not be set up. It tries again at the next start."
  fi
elif lsusb 2>/dev/null | grep -qi "1915:521f"; then
  ok "An nRF52840 is plugged in, but without OpenThread RCP firmware. Flash it, and the"
  ok "border router starts by itself."
else
  ok "No Thread radio. Plug in an nRF52840 with OpenThread RCP firmware at any time."
fi

# --- Done --------------------------------------------------------------------
say "Done ($NET)"
if [ "${NO_REBOOT:-0}" = 1 ]; then
  ok "Restart the panel to start the kiosk: sudo reboot"
else
  ok "Restarting in 5 seconds..."
  sleep 5
  reboot
fi
