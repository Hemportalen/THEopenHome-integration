#!/bin/sh
# Turns the kiosk's screen to the panel's orientation (touch.sh turns the touch input). Run as the kiosk user inside
# its session (thesmarthome-kiosk.service runs it after start).
o=$(cat /etc/thesmarthome-panel/orientation 2>/dev/null || echo port)
[ "$o" = land ] && t=90 || t=normal
export XDG_RUNTIME_DIR="/run/user/$(id -u)"
for i in 1 2 3 4 5 6 7 8 9 10; do
  WAYLAND_DISPLAY=$(cd "$XDG_RUNTIME_DIR" 2>/dev/null && ls wayland-[0-9] 2>/dev/null | head -n1)
  [ -n "$WAYLAND_DISPLAY" ] && break
  sleep 1
done
[ -n "$WAYLAND_DISPLAY" ] || exit 0
export WAYLAND_DISPLAY
wlr-randr | awk '/^[^ ]/ {print $1}' | while read -r out; do
  wlr-randr --output "$out" --transform "$t"
done
