#!/bin/sh
# Thread border router for the panel: OpenThread's official container image,
# pinned by digest. Run by thesmarthome-otbr.service as root.
#   otbr.sh prepare   install Docker and the image if missing, IP forwarding, settings
#   otbr.sh run       run the border router in the foreground
set -eu
IMAGE="openthread/border-router:v2026.12.0@sha256:4798f4c0ddc8f80160e2fec36d3594e0910fe4f6d6e869ef3164b77acc2b0b3c"
ETC=/etc/thesmarthome-panel
DATA=/var/lib/thesmarthome-otbr
DEV=/dev/thesmarthome-thread

infra_if() { # the interface the panel reaches Home Assistant on
  ip -o route get 1.1.1.1 2>/dev/null | sed -n 's/.* dev \([^ ]*\).*/\1/p' | head -n1
}

case "${1:-}" in
  prepare)
    if ! command -v docker >/dev/null; then
      # The border router uses the host's network. Docker's own firewall rules would set
      # forwarding to DROP and cut Thread off from the rest of the network.
      if [ ! -f /etc/docker/daemon.json ]; then
        install -d /etc/docker
        printf '{"iptables": false, "ip6tables": false}\n' > /etc/docker/daemon.json
      fi
      DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends docker.io >/dev/null
      systemctl enable --now docker.service >/dev/null
    fi
    docker image inspect "$IMAGE" >/dev/null 2>&1 || docker pull -q "$IMAGE" >/dev/null
    IF="$(infra_if)"; IF="${IF:-eth0}"
    cat > /etc/sysctl.d/60-thesmarthome-otbr.conf <<SYSCTL
net.ipv6.conf.all.forwarding = 1
net.ipv4.ip_forward = 1
net.ipv6.conf.$IF.accept_ra = 2
net.ipv6.conf.$IF.accept_ra_rt_info_max_plen = 64
SYSCTL
    sysctl -q -p /etc/sysctl.d/60-thesmarthome-otbr.conf || true
    PANEL_ID="$(sed -n 's/.*"panel_id": *"\([^"]*\)".*/\1/p' "$ETC/agent.json" 2>/dev/null || true)"
    cat > "$ETC/otbr.env" <<ENV
OT_RCP_DEVICE=spinel+hdlc+uart:///dev/ttyACM0?uart-baudrate=1000000
OT_INFRA_IF=$IF
OT_THREAD_IF=wpan0
OT_REST_LISTEN_ADDR=0.0.0.0
OT_REST_LISTEN_PORT=8081
OT_VENDOR_NAME=THEsmartHome
OT_VENDOR_MODEL=${PANEL_ID:-Panel}
OT_LOG_LEVEL=5
ENV
    install -d -m 700 "$DATA"
    docker rm -f thesmarthome-otbr >/dev/null 2>&1 || true
    ;;
  run)
    exec docker run --rm --name thesmarthome-otbr --network host --cap-add NET_ADMIN \
      --device "$(readlink -f "$DEV"):/dev/ttyACM0" --device /dev/net/tun \
      --volume "$DATA:/data" --env-file "$ETC/otbr.env" "$IMAGE"
    ;;
  *)
    echo "usage: $0 prepare|run" >&2; exit 2;;
esac
