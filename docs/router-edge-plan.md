# Edge duties on the Flint 2 -- plan

Decided 2026-10-19: **exposer stays on the Jetson.** Caddy, CrowdSec's engine
and fail2ban keep running there. Two pieces move to the router because they
work better at the internet edge:

| Piece | Today (Jetson, `~/exposer`) | After (Flint 2) | Why |
|---|---|---|---|
| DuckDNS updater | `duckdns` container, looks up the IP via Cloudflare every 5 min | OpenWrt `ddns-scripts`, reads the WAN IP directly | Router knows the moment the IP changes; the container failed during the cutover until restarted |
| CrowdSec bouncer | `crowdsec-bouncer`, iptables `INPUT` on the Jetson | `crowdsec-firewall-bouncer`, nftables on the router's WAN | Bans drop at the edge, before DNAT, for every forwarded port |

Not moving, and why:

- **Caddy** -- every backend is on the Jetson, so it buys no uptime; it would
  put the internet-facing TLS terminator on the box whose compromise exposes
  the whole network; cert storage on router flash; LuCI owns :443 there.
- **fail2ban** -- tails Jellyfin/Immich log files on the Jetson's disk.
- **CrowdSec engine (LAPI + parsers)** -- reads Caddy's logs; ~1 GB router RAM.

Done already: only **443** is forwarded (tcp+udp). Port 80 was added during the
cutover by mistake and removed the same day.

## Phase A -- DuckDNS on the router

Status 2026-10-19: steps 1-3 done (uci section `ddns.duckdns`, HTTPS via
`uclient-fetch`, first forced update answered `OK`). Side-by-side period
started 16:38; retire the container on/after 2026-10-20.

1. `apk add ddns-scripts luci-app-ddns`. HTTPS works with the stock
   `uclient-fetch`; `cacert` must be the bundle *file*
   `/etc/ssl/certs/ca-certificates.crt`, not the directory. Confirm `duckdns.org` is in the bundled
   service list.
2. uci `ddns` section: service `duckdns.org`, domain/username `<home-domain>`,
   password = the DuckDNS token, IP source = the `wan` interface, IPv4 only
   (matches the container's `UPDATE_IP=ipv4`), HTTPS on, check every 10 min,
   forced update every 72 h.
   *Secret:* the token is copied from `~/exposer/.env` into `/etc/config/ddns`
   (root-only). Needs your approval when it runs.
3. Verify: `logread -e ddns` shows a successful update;
   `<home-domain>` resolves to the WAN IP.
4. Run both updaters side by side for a day (they write the same value).
5. Retire the container: remove `duckdns` from `~/exposer/docker-compose.yaml`,
   update `~/exposer/CLAUDE.md`, `docker compose up -d --remove-orphans`.

Rollback: re-add the container; `/etc/init.d/ddns stop && disable`.

## Phase B -- CrowdSec bouncer on the router

1. **Expose the LAPI on the LAN.** In `~/exposer/docker-compose.yaml` add
   `<jetson-ip>:8089:8080` next to the existing `127.0.0.1:8089:8080`, then
   recreate `crowdsec` (brief restart; the Jetson bouncer reconnects).
   Trade-off: any LAN device can reach the LAPI port. Every bouncer endpoint
   needs an API key, and the Jetson has no passwordless sudo for a host
   firewall rule, so this is accepted.
2. `docker exec crowdsec cscli bouncers add flint2` -- a separate key, so the
   router can be revoked on its own. *Secret:* goes into the router's uci
   config; needs your approval.
3. Router: `apk add crowdsec-firewall-bouncer` (OpenWrt build, nftables).
   Configure: `api_url http://<jetson-ip>:8089/`, the key, `deny_action drop`,
   IPv4 + IPv6, applied to WAN input and forward only -- never to LAN.
4. Verify:
   - `cscli bouncers list` shows `flint2` with a recent pull.
   - The router's nft sets fill with the current decisions (~17.7k, mostly
     the community blocklist). Check router memory after.
   - **End-to-end, needs you:** phone on cellular. Ban its public IP for 5
     minutes (`cscli decisions add --ip <ip> --duration 5m`), confirm
     `ha.<home-domain>` stops loading on the phone, then
     `cscli decisions delete --ip <ip>` and confirm it loads again.
5. **Keep the Jetson bouncer running.** It costs nothing and still protects
   the Jetson if the router's bouncer stops (bad key, upgrade, reboot race).

Rollback: `/etc/init.d/crowdsec-firewall-bouncer stop && disable`; remove the
LAN port from the compose file; `cscli bouncers delete flint2`.

## Phase C -- upgrades and docs

- Firmware upgrades wipe packages installed after flashing: `kmod-nft-bridge`,
  `ddns-scripts`, `crowdsec-firewall-bouncer`. Use **Attended Sysupgrade**
  (`luci-app-attendedsysupgrade` is installed), which rebuilds the image with
  the installed packages. Otherwise reinstall them by hand after upgrading.
- Update `infra/openwrt/README.md` and `~/exposer/CLAUDE.md` (DuckDNS gone
  from exposer; bouncer now on two hosts; only 443 forwarded).

## Order

A before B: it is smaller, independent, and fixes a failure already seen.
Total: two short sessions, plus a day of side-by-side DuckDNS in between.
