#!/bin/sh
# Turns the touchscreen with the screen. Run as root (install.sh and the agent run it).
#
# cage turns the picture (rotate.sh) but not the touch input, so in landscape a tap
# would land in the wrong place. libinput fixes that with a calibration matrix,
# set here through a udev rule for every touchscreen. libinput reads it when the
# device appears, so the kiosk must be restarted after a change.
#
# Prints "changed" when the rule was changed.
#
# The matrix matches rotate.sh's "--transform 90" (picture turned 90° clockwise).
# If a panel turns the other way on some hardware, put the matrix you need in
# /etc/thesmarthome-panel/touch-matrix (for example "0 -1 1 1 0 0"); it then wins.
set -eu
ETC=/etc/thesmarthome-panel
RULE=/etc/udev/rules.d/99-thesmarthome-touch.rules
o=$(cat "$ETC/orientation" 2>/dev/null || echo port)

if [ "$o" = land ]; then
  m=$(cat "$ETC/touch-matrix" 2>/dev/null || echo "0 1 0 -1 0 1")
  new="ENV{ID_INPUT_TOUCHSCREEN}==\"1\", ENV{LIBINPUT_CALIBRATION_MATRIX}=\"$m\""
else
  new=""
fi
old=$(cat "$RULE" 2>/dev/null || true)
[ "$new" = "$old" ] && exit 0

if [ -n "$new" ]; then
  printf '%s\n' "$new" > "$RULE"
else
  rm -f "$RULE"
fi
udevadm control --reload-rules 2>/dev/null || true
udevadm trigger --subsystem-match=input --action=change 2>/dev/null || true
echo changed
