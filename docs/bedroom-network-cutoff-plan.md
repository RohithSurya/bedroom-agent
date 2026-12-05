# Presence-driven internet control — build plan

Hardware: GL.iNet Flint 2 (GL-MT6000), ordered.
Sensor: existing Aqara FP1E mmWave (`zigbee2mqtt/bedroom_mmwave_sensor`).

## Policies

All three policies consume one signal: **`presence_sustained`** -- presence
continuously true for 5 minutes. Walking in briefly does nothing.

| Device | Trigger | Action | Mechanism |
|---|---|---|---|
| Work laptop | `presence_sustained` | full internet cut | fw4 rule + conntrack flush |
| iPhone | `presence_sustained` **AND** time window | block specific sites | AdGuard per-client |
| Tablet | `presence_sustained` **AND** time window | block specific sites | AdGuard per-client |
| E-reader | `presence_sustained` **AND** time window | block specific sites | AdGuard per-client |

Release: presence false for `VACANCY_OFF_DELAY_S` (120s), not immediately --
otherwise a momentary mmWave dropout restores access and then re-cuts.

Plus one **house-wide, time-only** rule that does not involve presence at all:

| Rule | Window | Scope | Mechanism |
|---|---|---|---|
| No social media | 23:00-07:00 | personal devices | AdGuard per-client blocked services with its native schedule |
| No Jellyfin | 01:00-07:00 | every device **inside the home** | `infra/openwrt/jellyfin-curfew`, cron on the router |

| Laptops off Wi-Fi | 12:45-14:00 daily; 22:30-06:00 Sun-Thu nights, 00:30-06:00 Fri/Sat nights | work laptop + MacBook | `infra/openwrt/wifi-curfew`, hostapd ban, cron every minute |

The laptop Wi-Fi curfew (added 2026-12-01) is a Wi-Fi cut, not a WAN cut:
the laptops lose the LAN too. It keys on MAC, so a laptop on Ethernet is not
affected, and the MacBook's private Wi-Fi address must stay "Fixed".

Social media list: youtube, instagram, tiktok, facebook (includes Messenger),
twitter, reddit, snapchat, twitch. Messaging (iMessage, WhatsApp, Telegram,
Discord) stays open.

No override, by decision. The manual escape is always
`ssh root@<router> netblock block_laptop off`.

The laptop rule is the strict one on purpose: work should not happen in the
bedroom, so there is no schedule and no grace period. The phone rule is the
permissive one -- calls and messages keep working, only the time-wasting
services go away, and only during the hours chosen.

## Jellyfin curfew: on the router, keyed on "inside the home"

Decided 2026-10-19: Jellyfin stops for every device in the home from 01:00 to
07:00, the XGIMI included. People streaming from outside -- friends' accounts,
your own phone on cellular, Tailscale -- keep working.

Jellyfin's per-user Access Schedules were the original plan and were dropped:
they key on the account, not the location. The same accounts are used from
inside and outside the home (`rosurya` on the Mac at home and on the iPhone
over cellular; friends' accounts remotely), so a schedule would cut remote
viewers too.

`infra/openwrt/jellyfin-curfew` (cron 01:00 on / 07:00 off, `sync` at boot):

- Direct LAN access (`<jetson-ip>:8096`) is bridged traffic, invisible to fw4.
  A bridge-family nft table REJECTs it with a TCP reset, so a playing stream
  dies. Tested from the Wi-Fi MacBook.
- Access by name (`jellyfin.<home-domain>`, hairpin through the router):
  an AdGuard custom rule stops it resolving. A hairpinned stream that is
  already running survives until the app reconnects.
- **Gap:** wired-to-wired traffic is switched in hardware and never reaches
  nftables, so a *wired* Jellyfin client is not blocked. Every home Jellyfin
  client is on Wi-Fi today.

## Accepted limitation: the router cannot see where the laptop is

The rule keys on MAC, not location, so the laptop gets cut wherever it
physically sits. Accepted by decision -- no bedroom AP, no separate SSID.

The 5-minute dwell absorbs most of this. A quick trip into the bedroom never
triggers anything, so the remaining false positive is narrow: you are settled
in the bedroom for 5+ minutes while the laptop is actively doing something
elsewhere.

## Corporate-managed laptop

Two adjustments, both because it is a managed device.

**Exclude it from DNS interception.** The Phase 2 step that redirects :53 and
blocks :853 must skip this device. Intercepting a work machine's DNS can break
corporate split-horizon resolution and can trip endpoint security software. It
buys nothing anyway -- its rule REJECTs everything, so DNS never matters. Keep
the meddling on the personal devices.

Blocking at the router stays clean: from the laptop's point of view this is
indistinguishable from bad Wi-Fi. Nothing is installed or changed on the
device itself. Keep it that way -- no certificates, no proxy config, no
profile changes.

**MAC randomization may be locked by policy.** If you cannot disable it, you do
not need to: macOS and Windows generate a randomized MAC that is *stable per
SSID*. Join the Flint 2's network first, then read the MAC the laptop actually
presents (`ip neigh` on the router, or the DHCP lease table) and write the rule
against that. Re-check it after any OS update or profile refresh.

### Remaining hole

Cellular/eSIM fallback is confirmed absent on the work laptop, so the WAN cut
is effective there.

**Phone tethering** is still open: the phone is only site-blocked, never cut,
and hotspot traffic runs over cellular where the router cannot see it. The
commitment device has a deliberate hole shaped exactly like your phone.

## Phase 0 — while it ships

- [ ] Collect MACs for the three devices. On each device's own settings screen,
      not from the XB (the XB may show a randomized address).
- [ ] **Disable MAC randomization** for the Flint 2's future SSID:
      iOS `Private Wi-Fi Address` off, macOS/Windows equivalent off. Otherwise
      rules silently stop matching after a reconnect. Check whether the work
      laptop's management policy even allows this.
- [x] Download the vanilla OpenWrt image for `glinet_gl-mt6000`.
- [ ] Record current XB settings (DHCP range, any port forwards for Caddy).

## Phase 1 — router up, behind the XB

- [x] Flint 2 WAN -> XB LAN port. WAN is `<router-wan-ip>` -- reserve it on the XB.
- [x] Update GL firmware, then sysupgrade to vanilla OpenWrt 25.12.x (25.12.5).
      GL stock is OpenWrt 21.02 (fw3/iptables); everything here needs fw4.
      Verify with `fw4 -v`.
- [x] **Set Flint 2 LAN to 10.0.1.0/24 for now.** It must not collide with the
      XB's <home-lan>/24 while both are routing. It moves to <home-lan>/24 at
      Phase 4.
- [x] SSH key from the Jetson into `/etc/dropbear/authorized_keys`. WAN-side
      SSH and AdGuard API (:3000) open to the Jetson's IP only.
- [x] Put it where it will actually live and **check Wi-Fi coverage** before
      anything depends on it. This is the go/no-go for Phase 4. Good
      everywhere (2026-10-19).

## Phase 2 — blocking works by hand

- [x] `apk add conntrack adguardhome luci-app-adguardhome` (25.12 uses apk).
      AdGuard on :53, dnsmasq on :54, `.lan` + PTR forwarded to dnsmasq.
- [ ] Static DHCP leases for all three devices.
- [x] Firewall rules from `infra/openwrt/firewall.uci.example`, one named
      section per device. `block_laptop` (disabled, `proto all`) matches the
      work laptop's hardware MAC `<work-laptop-mac>`, pinned to <work-laptop-ip>.
- [x] `scp infra/openwrt/netblock root@<router>:/usr/bin/netblock` -- on/off/
      status verified against the staged rule; nft output correct.
- [ ] AdGuard: create each personal device as a client keyed on its MAC, set
      `use_global_blocked_services: false`, add the social media services.
      iPhone done (`personal-iphone`: <phone-ip> + MAC, blocked 23:00-07:00).
      Tablet and e-reader still to join. IPv6 DNS is no longer advertised
      (`dhcp.lan.dns_service=0`) so every device queries AdGuard over IPv4
      from its pinned address -- otherwise per-client rules miss v6 queries.
- [x] Jellyfin curfew 01:00-07:00 via `jellyfin-curfew` on the router (see
      above). Replaces the per-user Access Schedule plan.
- [x] Force DNS on the **personal devices only** -- redirect :53, REJECT :853,
      enable AdGuard's DoH-provider blocklist. Check iCloud Private Relay on
      the iPhone. Exclude the work laptop (see above).
      Done 2026-10-19 via `infra/openwrt/force-dns.sh` (iPhone + MacBook, v4
      and v6). DoH is blocked by resolver IP, not by a DoH blocklist, because
      AdGuard lists are global and would also hit the work laptop. Verified
      from the MacBook: `dig @8.8.8.8` answered by AdGuard, DoH/DoT refused.
      iCloud Private Relay disabled for the same two devices with AdGuard
      custom rules (`mask.icloud.com`, `mask-h2.icloud.com` -> NXDOMAIN, keyed
      on <phone-ip>|<macbook-ip>). The work Apple device keeps Private Relay.
      `jellyfin-curfew` edits the same custom-rule list and preserves these.
- [x] **Verify by hand before automating.** (2026-10-19: laptop on its
      corporate VPN, video stopped mid-stream, 8 flows flushed.) Especially: start a video on the
      laptop, run `netblock block_laptop on`, confirm it dies *mid-stream*. If
      it keeps playing, the conntrack flush is not working and the whole design
      is weaker than it looks.
- [ ] Capture `GET /control/clients` output -- the AdGuard client schema varies
      by version and the toggle must be written against the real shape.

## Phase 3 — automation in the agent

Presence already lands in `belief.presence` via `mqtt_listener.py`, and
`app.py` already has `on_enter` / `on_vacant` with a presence-returned race
guard at `app.py:426`. This hangs off what exists.

- [ ] `core/config.py`: router host/key path, per-device MAC + rule name,
      phone time window, cooldowns, enable flags.
- [ ] `tools/openwrt_client.py` — SSH `netblock <rule> on|off|status`.
- [ ] `tools/adguard_client.py` — HTTP client toggle.
- [ ] `agent/intent_registry.py`: `internet_block`, `internet_allow`,
      `sites_block`, `sites_allow`.
- [ ] `agent/actions.py`: a `SwitchAction`-style action (there is `light`,
      `fan`, `speech`, `climate` -- nothing generic yet).
- [ ] `agent/orchestrator.py`: plans, same shape as `_build_fan_on`
      (orchestrator.py:36).
- [ ] `agent/policies.py`: cooldown so presence flapping cannot thrash the
      rules; time-window gate for the personal-device policy only.
- [ ] **`presence_sustained` dwell timer in `mqtt_listener.py`.** Mirror of the
      existing vacancy timer: arm a 300s `threading.Timer` when presence goes
      true, cancel it if presence goes false, and re-check presence when it
      fires (same guard as `vacancy_timer_ignored_presence_returned`).
- [ ] Hook the laptop policy into the dwell callback and `on_vacant`.
      The phone's 23:00-07:00 social block is AdGuard's own schedule; the agent
      must NOT call `clear_services` on `personal-iphone`, or it wipes that
      schedule. A presence-gated phone window only adds anything if it starts
      earlier than 23:00.
- [ ] **Run in `AGENT_MODE=shadow` for several days first.** It logs what it
      would have done without doing it. Read the episode log and confirm the
      trigger pattern matches real life before anything actually cuts.
- [ ] Override path: an Assist intent ("unblock my laptop for 30 minutes")
      plus an HA switch, with auto-expiry so a forgotten override does not
      quietly disable the whole system.

## Phase 4 — bridge the XB

Done early, on 2026-10-19, before Phase 3 -- by decision.

Scripted: `infra/openwrt/cutover.sh <ssid> <psk-file> <leases-file>` runs on
the router just before the XB goes to bridge mode. It takes over the XB's SSID
and password, moves LAN to <router-ip>/24, pins every known device to its current
IP, forwards 443 to the Jetson, and drops the temporary WAN-side rules.
Order: run the script -> XB bridge mode (Xfinity app) -> move the Jetson and
other wired devices from the XB to the Flint's LAN ports.

- [x] Flint 2 LAN -> <home-lan>/24, DHCP-reserve **<jetson-ip>** for the Jetson.
      Done 2026-10-19 via `cutover.sh`; all 20 known devices kept their IPs.
      Five places hardcode it: `ha_config/configuration.yaml:22,71,82` and
      `apps/bedroom-agent/.env:5,13`. Keeping the address means touching none.
- [x] Enable bridge mode on the XB. This kills its Wi-Fi and leaves one
      ethernet port live.
- [x] Re-create port forwards for Caddy / DuckDNS on the Flint 2.
- [x] Verify: HA, agent `/health`, Z2M, MQTT, Jellyfin, Immich, Nextcloud,
      and remote access via ha.<home-domain>. Matter nodes stayed
      unavailable until `docker restart matter-server`; the public IP changed,
      so the duckdns container was restarted to push it immediately.
      AdGuard's blocklists were empty (it started while the router had no
      internet) and had to be refreshed by hand: Filters -> Check for updates.
- [x] If you have Xfinity Voice, confirm the TEL ports still provision.
      N/A -- no landline on the XB.

## Phase 5 — tune

- [ ] Review episode logs for false triggers.
- [ ] Adjust `ENTRY_WINDOW_S` (12), `VACANCY_OFF_DELAY_S` (120), cooldowns.
- [ ] Decide the tablet/e-reader policy once the other two are settled.

## Settled

- Laptop location limitation: accepted, no extra hardware.
- Trigger: 5-minute sustained presence for everything.
- Tablet and e-reader: same policy as the phone.
- Override: none. Manual SSH escape only.
- Work laptop is corporate-managed -> firewall-only, no DNS interception.
- Work laptop still uses AdGuard as its DHCP-assigned resolver, with the
  normal filters and query logging. Left that way by decision (2026-10-19);
  it is not forced or intercepted, and no per-client exemption is set.
- YouTube-only blocking on the work laptop is not possible while it is on the
  corporate VPN (video runs inside the tunnel). Full cut stays.
- No cellular fallback on the work laptop, so the WAN cut is effective.
- After 23:00: no social media on personal devices (AdGuard native schedule).
- 01:00-07:00: no Jellyfin for any device inside the home, XGIMI included;
  remote viewers unaffected.
- Jellyfin enforcement on the router (location-based), not per-user
  Access Schedules (account-based, would hit remote viewers).

## Still open

(none)
