#!/bin/sh
# force-dns.sh -- make personal devices use AdGuard, whatever DNS they have set.
#
# Runs ON the router. Idempotent: re-running replaces the same named sections.
#
#   1. Any plain DNS (port 53) from a personal device is redirected to the
#      router, i.e. AdGuard -- so a device hardcoded to 8.8.8.8 is still filtered.
#   2. DNS-over-TLS / DNS-over-QUIC (853) from those devices is rejected.
#   3. DNS-over-HTTPS to the well-known public resolvers is rejected, which also
#      stops Chrome's "secure DNS" auto-upgrade (it upgrades 8.8.8.8 -> dns.google).
#
# Only devices in the `personal_devices` set are affected. The work laptop and
# the company-managed Apple device are deliberately not in it -- see
# docs/bedroom-network-cutoff-plan.md.
#
# fw4 ties a MAC set to one address family, so there are two sets with the
# same members: personal_devices (IPv4 rules) and personal_devices6 (IPv6).
# Add a device to BOTH:
#   uci add_list firewall.personal_devices.entry=<mac>
#   uci add_list firewall.personal_devices6.entry=<mac>
#   uci commit firewall && /etc/init.d/firewall reload

# Addresses and devices of this home; see private.env.example.
PRIVATE_ENV=${PRIVATE_ENV:-/etc/homelab-private.env}
[ -r "$PRIVATE_ENV" ] || { echo "missing $PRIVATE_ENV" >&2; exit 1; }
. "$PRIVATE_ENV"
: "${PHONE_MAC:?}" "${MACBOOK_MAC:?}"

set -eu

uci -q delete firewall.personal_devices || true
uci set firewall.personal_devices=ipset
uci set firewall.personal_devices.name=personal_devices
uci set firewall.personal_devices.match=src_mac
uci add_list firewall.personal_devices.entry=$PHONE_MAC   # personal iPhone (<phone-ip>)
uci add_list firewall.personal_devices.entry=$MACBOOK_MAC   # MacBook (<macbook-ip>)

uci -q delete firewall.force_dns_personal || true
uci set firewall.force_dns_personal=redirect
uci set firewall.force_dns_personal.name='Force DNS to AdGuard - personal devices'
uci set firewall.force_dns_personal.src=lan
uci set firewall.force_dns_personal.proto='tcp udp'
uci set firewall.force_dns_personal.src_dport=53
uci set firewall.force_dns_personal.dest_port=53
uci set firewall.force_dns_personal.ipset=personal_devices
uci set firewall.force_dns_personal.target=DNAT

uci -q delete firewall.block_dot_personal || true
uci set firewall.block_dot_personal=rule
uci set firewall.block_dot_personal.name='Block DNS-over-TLS/QUIC - personal devices'
uci set firewall.block_dot_personal.src=lan
uci set firewall.block_dot_personal.dest=wan
uci set firewall.block_dot_personal.proto='tcp udp'
uci set firewall.block_dot_personal.dest_port=853
uci set firewall.block_dot_personal.ipset=personal_devices
uci set firewall.block_dot_personal.target=REJECT

uci -q delete firewall.block_doh_personal || true
uci set firewall.block_doh_personal=rule
uci set firewall.block_doh_personal.name='Block public DoH resolvers - personal devices'
uci set firewall.block_doh_personal.src=lan
uci set firewall.block_doh_personal.dest=wan
uci set firewall.block_doh_personal.proto='tcp udp'
uci set firewall.block_doh_personal.dest_port=443
for ip in \
	8.8.8.8 8.8.4.4 1.1.1.1 1.0.0.1 9.9.9.9 149.112.112.112 \
	208.67.222.222 208.67.220.220 94.140.14.14 94.140.15.15; do
	uci add_list firewall.block_doh_personal.dest_ip="$ip"
done
uci set firewall.block_doh_personal.ipset=personal_devices
uci set firewall.block_doh_personal.target=REJECT

# --- IPv6 copies ------------------------------------------------------------
uci -q delete firewall.personal_devices6 || true
uci set firewall.personal_devices6=ipset
uci set firewall.personal_devices6.name=personal_devices6
uci set firewall.personal_devices6.family=ipv6
uci set firewall.personal_devices6.match=src_mac
for m in $(uci get firewall.personal_devices.entry); do
	uci add_list firewall.personal_devices6.entry="$m"
done
for s in force_dns_personal block_dot_personal block_doh_personal; do
	uci -q delete "firewall.${s}6" || true
	uci set "firewall.${s}6=$(uci get "firewall.$s")"
	uci set "firewall.${s}6.name=$(uci get "firewall.$s.name") (v6)"
	for o in src dest proto src_dport dest_port target; do
		v=$(uci -q get "firewall.$s.$o") && uci set "firewall.${s}6.$o=$v"
	done
	uci set "firewall.${s}6.family=ipv6"
	uci set "firewall.${s}6.ipset=personal_devices6"
done
for ip in 2001:4860:4860::8888 2001:4860:4860::8844 \
	2606:4700:4700::1111 2606:4700:4700::1001 2620:fe::fe 2620:fe::9; do
	uci add_list firewall.block_doh_personal6.dest_ip="$ip"
done

uci commit firewall
fw4 check
/etc/init.d/firewall reload
echo "force-dns: applied"
