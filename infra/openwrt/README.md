# OpenWrt per-device internet cutoff

Presence-triggered WAN blocking for specific devices, driven by the bedroom
mmWave sensor. Blocks at the firewall rather than at DNS, because DNS blocking
leaves established connections running -- a video already playing keeps playing.

## Current router

GL.iNet Flint 2 on vanilla OpenWrt 25.12.5, hostname `flint2`. Since
2026-10-19 it is the home router; the Xfinity XB is in bridge mode.

- LAN `<router-ip>/24`, Wi-Fi `<wifi-name>` (2.4 GHz WPA2, 5 GHz WPA2/WPA3). Every device
  from the XB era is pinned to its old IP; the Jetson stays `<jetson-ip>`.
- WAN gets the public Comcast IP directly. Only port 443 (tcp, plus udp for
  HTTP/3) is forwarded to the Jetson for Caddy. Not 80: Comcast blocks it and
  Caddy issues certificates over TLS-ALPN-01 on 443.
- From the Jetson: `ssh -i ~/.ssh/openwrt root@<router-ip>`.
- AdGuard Home owns :53 for the whole house; dnsmasq sits on :54 and only
  does DHCP. AdGuard forwards `.lan` names and reverse lookups to it.
  The agent logs in to the AdGuard API as `bedroom-agent` (credentials in
  `apps/bedroom-agent/.env`).
- Pre-cutover config backup: `/root/backup-20261019/` on the router.
- DuckDNS: updated by the router itself (`ddns-scripts`, section
  `ddns.duckdns`, log `/var/log/ddns/duckdns.log`). The token lives in
  `/etc/config/ddns` (mode 600). See `docs/router-edge-plan.md`.
- `jellyfin-curfew` (cron 01:00/07:00) blocks Jellyfin for home devices
  overnight; needs `kmod-nft-bridge`, which a sysupgrade drops -- reinstall
  it after upgrading. `netblock`, `jellyfin-curfew`, `wifi-curfew` and
  `querylog-ship` (+ its init script) are listed in `/etc/sysupgrade.conf`
  so the scripts themselves survive.
- `wifi-curfew` (cron every minute, `sync` at boot) keeps the work laptop
  and the MacBook off Wi-Fi at lunch (12:45-14:00 daily) and at night
  (22:30-06:00; Fri/Sat nights start at 00:30). It uses hostapd ubus bans:
  no wifi reload, nobody else notices. `wifi-curfew check <dow> <HH:MM>`
  evaluates the schedule without touching Wi-Fi.
- `cronloglevel=9`: busybox crond logs every job run below that, which with
  a per-minute job would send a line to Loki every minute.
- AdGuard query log: 7 days, in RAM (`/var/lib/adguardhome`, tmpfs).
  Rotation keeps one previous file, so up to ~14 days / ~235 MB.
  `size_memory: 20` so it flushes every few seconds. At 90 days it had filled
  `/tmp` by 2026-11-24 (500 MB in one month), after which AdGuard stopped logging, dnsmasq lost
  `/tmp/dhcp.leases`, and `uci commit` (so `netblock`) failed.
  Long-term copy: `querylog-ship` (procd service `/etc/init.d/querylog-ship`)
  streams each new line to Loki on the HP (90-day retention) as
  `{host="router", ident="adguard-querylog"} | json`.
- After a cutover-style IPv6 prefix change, restart `matter-server`; it keeps
  retrying stale device addresses otherwise.
- Remote syslog (since 2026-10-27): every router log line also goes to the
  HP's central Loki (`system.@system[0].log_ip=<hp-ip>`, `log_port=1514`,
  `log_proto=tcp`; logread keeps a TCP connection open). Read it in Grafana
  (`http://<hp-ip>:3020`) as `{host="router"}`, e.g. `{host="router",
  ident="dropbear"}`. Receiver: homelab `stacks/logging/alloy/syslog.alloy`.
  Undo: `uci delete system.@system[0].log_ip; uci delete
  system.@system[0].log_port; uci delete system.@system[0].log_proto; uci
  commit system; /etc/init.d/log restart`. AdGuard's DNS query log is not
  syslog and is deliberately not shipped.

## Private values

Addresses, device MACs and the home domain are not in this repo: it is public.
`cutover.sh`, `force-dns.sh`, `jellyfin-curfew`, `querylog-ship` and
`wifi-curfew` read them from `/etc/homelab-private.env` and stop before
changing anything if that file or a value is missing. Before installing a
script from this repo on the router:

```bash
cp infra/openwrt/private.env.example infra/openwrt/private.env   # git ignores it; fill it in
scp -O infra/openwrt/private.env root@<router-ip>:/etc/homelab-private.env
ssh root@<router-ip> 'chmod 600 /etc/homelab-private.env; echo /etc/homelab-private.env >> /etc/sysupgrade.conf'
```

Scripts installed before 2026-12-23 still hold their values and keep working.

## Firmware requirement

Needs **fw4/nftables (OpenWrt 22.03+)**. Verify with `fw4 -v` before starting.

GL.iNet's stock firmware ships an OpenWrt **21.02** base (fw3/iptables) even on
current 4.8.x releases. Either flash vanilla OpenWrt or use GL's 24.10-based
build. The uci rule syntax survives fw3, but IPv6 coverage and the dnsmasq
`nftset=` domain-blocking syntax do not.

Flashing also fixes AdGuard Home. GL's stock firmware bundles it
(APPLICATIONS > AdGuard Home) but gates it behind GL's own auth: there are no
AdGuard credentials out of the box, and its API wants a GL session id passed as
an Admin-Token cookie. On vanilla, `apk add adguardhome
luci-app-adguardhome` gives you normal credentials and a normal HTTP API --
which is what the per-client blocked-services toggle needs.

## Router setup

```sh
# OpenWrt 25.12 uses apk, not opkg
apk update && apk add conntrack

# Stable addressing for the target device (Network > DHCP > Static Leases,
# or edit /etc/config/dhcp). The firewall rule matches by MAC, but the
# conntrack flush needs a resolvable IP.

cat firewall.uci.example >> /etc/config/firewall   # edit the MAC first
/etc/init.d/firewall reload

scp netblock root@<router>:/usr/bin/netblock
ssh root@<router> chmod +x /usr/bin/netblock
```

## Verify by hand before automating

```sh
netblock block_laptop status   # -> off
netblock block_laptop on       # device loses internet, LAN still reachable
netblock block_laptop off
```

Check that a *running* stream actually dies on `on`. If it survives,
conntrack-tools is missing or the lease lookup found no IP.

## Control path

Key auth from the Jetson:

```sh
ssh-keygen -t ed25519 -f ~/.ssh/openwrt -N ''
ssh root@<router> "tee -a /etc/dropbear/authorized_keys" < ~/.ssh/openwrt.pub
```

Then either:

- **From the agent** (preferred -- presence already lives there): call over SSH
  from `on_enter` / `on_vacant` in `apps/bedroom-agent/src/app.py`.
- **From HA**, as a `shell_command` + template switch, for a dashboard toggle
  and manual override.

## Notes

- Rules survive reboots and firewall reloads; no re-apply loop needed.
- MAC matching covers IPv4 and IPv6 in one rule.
- LAN stays reachable while blocked, so Jellyfin/Immich keep working.
