#!/bin/sh
# cutover.sh -- Phase 4: make the Flint 2 the home router in place of the XB.
#
# Runs ON the router, immediately before the XB goes into bridge mode.
#
#   cutover.sh <ssid> <psk-file> <leases-file>     (SSIDs are case-sensitive: must match the XB's exactly, e.g. <wifi-name>)
#
#   psk-file     the Wi-Fi password, alone, no trailing newline needed
#   leases-file  one "name mac ip" per line; '#' comments allowed
#
# What it does:
#   - Wi-Fi takes over the XB's network name and password, so existing devices
#     move across without being re-paired.
#   - LAN moves to <router-ip>/24 -- the XB's old gateway address -- and every
#     known device is pinned to the IP it has today. Nothing that hardcodes an
#     address (HA, the agent .env, Matter, HomeKit) has to change.
#   - Caddy's ports (80/tcp, 443/tcp+udp) are forwarded to the Jetson.
#   - The temporary WAN-side SSH / AdGuard rules for the Jetson are removed;
#     the Jetson manages the router from the LAN side from now on.
#
# Between running this and the XB entering bridge mode the router has no
# internet (its WAN and LAN are briefly the same subnet). That is expected.
#
# Rollback: restore the files in /root/backup-20261019/ to /etc/config/, then
# `reload_config`, and turn bridge mode off on the XB.

# Addresses and devices of this home; see private.env.example.
PRIVATE_ENV=${PRIVATE_ENV:-/etc/homelab-private.env}
[ -r "$PRIVATE_ENV" ] || { echo "missing $PRIVATE_ENV" >&2; exit 1; }
. "$PRIVATE_ENV"
: "${ROUTER_IP:?}" "${JETSON_IP:?}"

set -eu

[ $# -eq 3 ] || { echo "usage: cutover.sh <ssid> <psk-file> <leases-file>" >&2; exit 2; }

SSID=$1
PSK=$(cat "$2")
LEASES=$3
LAN_IP="$ROUTER_IP"
JETSON="$JETSON_IP"

[ ${#PSK} -ge 8 ] || { echo "psk shorter than 8 characters" >&2; exit 1; }
grep -q " $JETSON\$" "$LEASES" || { echo "leases file has no entry for the Jetson ($JETSON)" >&2; exit 1; }

# --- Wi-Fi ----------------------------------------------------------------
# 2.4 GHz stays WPA2-only: older IoT radios often fail to join WPA2/WPA3
# transition networks. 5 GHz carries phones and laptops, which handle it.
for r in 0 1; do
	uci set "wireless.default_radio$r.ssid=$SSID"
	uci set "wireless.default_radio$r.key=$PSK"
	uci set "wireless.default_radio$r.disabled=0"
done
uci set wireless.default_radio0.encryption=psk2+ccmp
uci set wireless.default_radio1.encryption=sae-mixed

# --- LAN + DHCP -----------------------------------------------------------
uci set "network.lan.ipaddr=$LAN_IP/24"

# AdGuard owns :53 on the router; dnsmasq sits on :54 and only does DHCP.
uci -q delete dhcp.lan.dhcp_option || true
uci add_list "dhcp.lan.dhcp_option=6,$LAN_IP"
uci set dhcp.lan.start=10
uci set dhcp.lan.limit=240

# Static leases. Sections are named lease_<n> so re-running replaces them.
for s in $(uci show dhcp | sed -n 's/^dhcp\.\(lease_[0-9]*\)=host$/\1/p'); do
	uci delete "dhcp.$s"
done
n=0
while read -r name mac ip; do
	case "$name" in ''|\#*) continue ;; esac
	n=$((n + 1))
	uci set "dhcp.lease_$n=host"
	uci set "dhcp.lease_$n.name=$name"
	uci set "dhcp.lease_$n.mac=$mac"
	uci set "dhcp.lease_$n.ip=$ip"
done < "$LEASES"
echo "static leases: $n"

# --- Firewall -------------------------------------------------------------
uci set firewall.fwd_caddy_http=redirect
uci set firewall.fwd_caddy_http.name='Caddy HTTP'
uci set firewall.fwd_caddy_http.src=wan
uci set firewall.fwd_caddy_http.proto=tcp
uci set firewall.fwd_caddy_http.src_dport=80
uci set firewall.fwd_caddy_http.dest=lan
uci set "firewall.fwd_caddy_http.dest_ip=$JETSON"
uci set firewall.fwd_caddy_http.dest_port=80
uci set firewall.fwd_caddy_http.target=DNAT

uci set firewall.fwd_caddy_https=redirect
uci set firewall.fwd_caddy_https.name='Caddy HTTPS + HTTP/3'
uci set firewall.fwd_caddy_https.src=wan
uci set firewall.fwd_caddy_https.proto='tcp udp'
uci set firewall.fwd_caddy_https.src_dport=443
uci set firewall.fwd_caddy_https.dest=lan
uci set "firewall.fwd_caddy_https.dest_ip=$JETSON"
uci set firewall.fwd_caddy_https.dest_port=443
uci set firewall.fwd_caddy_https.target=DNAT

uci -q delete firewall.jetson_ssh || true
uci -q delete firewall.jetson_adguard || true

uci commit

# Apply after this script returns, so the SSH session that ran it can close
# cleanly instead of hanging on a dead route.
(
	sleep 5
	/etc/init.d/network restart
	/etc/init.d/dnsmasq restart
	/etc/init.d/firewall restart
) >/dev/null 2>&1 </dev/null &

echo "committed; applying in 5s. Router will be at $LAN_IP."
