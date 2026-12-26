# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**Bedroom-Agent** is a local-first embodied AI system for bedroom automation running on an NVIDIA Jetson Orin Nano (8GB). It combines an LLM served by another machine on the home network (`LLM_BASE_URL` and `LLM_MODEL` in `.env`), MQTT-based sensor integration, and a Home Assistant backend to enable voice-controlled and sensor-driven room automation — entirely offline.

## Development Commands

All commands run from `apps/bedroom-agent/`:

```bash
# Setup
python -m venv .venv && source .venv/bin/activate
pip install -U pip && pip install -e ".[dev]"

# Run locally (no HA or vision required)
TOOL_BACKEND=local VISION_ANALYSIS_ENABLED=false \
  uvicorn src.app:app --host 0.0.0.0 --port 9000 --reload

# Lint
./.venv/bin/ruff check src tests

# Test (all)
./.venv/bin/pytest tests -q

# Test (single file)
./.venv/bin/pytest tests/test_nl_router.py -q

# Dev validation (reload HA, restart agent, run tests)
./apps/bedroom-agent/dev-check.sh
```

Docker deployment (all services):
```bash
# From repo root — starts HA, Mosquitto, Zigbee2MQTT, Wyoming STT/TTS, and bedroom-agent
docker compose up -d

# To rebuild bedroom-agent image
docker compose up --build -d
```

## Architecture

The agent follows a **three-tier pipeline** for every request:

```
Input (HTTP /agent/run or /agent/chat)
  → NLRouter (text → intent)
  → Orchestrator (intent → action plan, policy gates, cooldowns)
  → Runner (execute tool calls with retry + circuit breaker)
  → SQLite (persist beliefs, preferences, episode logs)
```

### Key Components

**`src/agent/`**
- `nl_router.py` — Maps natural language to intents via pattern matching, falls back to LLM
- `orchestrator.py` — Deterministic planner: converts intents to `ToolCall[]` lists, applies policies and cooldowns
- `policies.py` — Safety gates (guest_mode, presence_required, per-intent cooldowns)
- `runner.py` — Executes tool plans; handles retry, circuit breaker, deadline budget, and verification reads
- `decision_engine.py` — LLM-based decision making for ambiguous requests
- `mqtt_listener.py` — MQTT subscriber for door/presence sensor events; drives entry/vacancy automation
- `actions.py` — AgentAction protocol and concrete action types
- `status_service.py` — Handles `status` intent; room status summaries
- `tool_behaviors.py` — Verification and retry logic per tool type

**`src/memory/`**
- `sqlite_kv.py` — Namespaced SQLite KV store (namespaces: `belief`, `prefs`, `vision`, `decision`, `status`, `episodes`)
- `tiered_memory.py` — Aggregates preferences and episode summaries for LLM context
- `preference_feedback.py` — Applies user preference feedback from chat

**`src/tools/`**
- `tool_executor.py` — Local mock backend (used in dev/tests)
- `ha_http_client.py` — REST backend for Home Assistant
- `ha_real_client.py` — WebSocket HA client

**`src/core/config.py`** — All configuration via Pydantic settings (~80 fields). Critical ones:
- `AGENT_MODE`: `shadow` (log-only) or `active` (executes actions)
- `TOOL_BACKEND`: `local`, `http`, or `ha`
- `LLM_DECISION_ENABLED`: enables LLM routing fallback
- `ENTRY_WINDOW_S`, `ENTRY_COOLDOWN_S`, `VACANCY_OFF_DELAY_S`: timing for sensor-driven automation

**`src/reliability/`** — Circuit breaker, retry, deadline budget, timeout — used by `runner.py`

### Intents

Defined in `agent/intent_registry.py`: `fan_on`, `fan_off`, `enter_room`, `sleep_mode`, `focus_start`, `focus_end`, `comfort_adjust`, `no_action`, `analyze_bedroom`, `decision_request`, `status`

### Data Flow for Sensor Events

MQTT (Zigbee2MQTT) → `MqttListener` → updates `belief` namespace in SQLite → triggers `enter_room` intent if door open + presence within `ENTRY_WINDOW_S` → Orchestrator → Runner → HA

### Services & Ports

| Service | Port |
|---|---|
| bedroom-agent (FastAPI) | 9000 |
| LLM server (on another machine) | 8910 |
| Home Assistant | 8123 |
| HomeKit Bridge (Apple Home) | 21064 |
| Mosquitto (MQTT) | 1883 |
| Music Assistant (UI / streams / Sendspin) | 8095 / 8097 / 8927 |
| sendspin-bt-bridge (UI / first speaker) | 8088 / 8928 |

`llama-server-config/` is history: an earlier setup ran a small model on the Jetson itself (llama.cpp, port 8081). That service is switched off.

## Infra Layout

> **The infra Docker stacks are required to run bedroom-agent in active mode.** Bring up `infra/home-automation/` and `wyoming/` before starting the agent. Only `TOOL_BACKEND=local` bypasses this for local dev/testing.

### `infra/home-automation/` *(required)*

```bash
cd infra/home-automation && docker compose up -d
```

Six services:
- **homeassistant** — HA instance (port 8123, host network, privileged); REST command endpoints for agent at <jetson-ip>:9000; HomeKit Bridge "Bedroom Agent Bridge" (port 21064) exposes the in-use lights, thermostat, Roborock and bedroom temp/humidity sensor to Apple Home/Siri — the exposed set is the `homekit:` block in `ha_config/configuration.yaml` (YAML-managed; adding a new bridge needs an HA restart, edits to an existing one only `homekit.reload`)
- **mosquitto** — MQTT broker (port 1883 MQTT, 9001 WebSocket); anonymous access; persistence enabled
- **zigbee2mqtt** — Zigbee-to-MQTT bridge via ZBT-2 USB dongle; depends on mosquitto
- **matter-server** — matterjs-server (`ghcr.io/matter-js/matterjs-server`), HA's Matter controller at `ws://localhost:5580/ws`; host network; data in `matter-server/data` must be owned by uid 1000. Replaced python-matter-server (archived) on 2026-09-13.
- **music-assistant** — Music Assistant server (`ghcr.io/music-assistant/server`), UI at `http://<jetson-ip>:8095`; host network; plays to the HomePod "Main Bedroom" over AirPlay and to the soundbar through sendspin-bt-bridge. Added 2026-10-01.
- **sendspin-bt-bridge** — third-party bridge (`ghcr.io/trudenboy/sendspin-bt-bridge`) exposing the Sony HT-S400 (`<speaker-mac>`) to Music Assistant as the Sendspin player "Soundbar". It owns no radio: it drives the **host's** BlueZ over D-Bus and the host user's PipeWire (`pipewire-pulse` socket, uid 1000; WirePlumber registers the A2DP endpoints), so speakers are paired on the host with `bluetoothctl` and listed in `sendspin-bt-bridge/config/config.json`. Host prerequisites: `libspa-0.2-bluetooth`; `/etc/systemd/system/bluetooth.service.d/zz-enable-audio.conf`, which undoes Jetson's stock `--noplugin=audio,a2dp,avrcp` (without it there is no A2DP); and `~/.config/wireplumber/wireplumber.conf.d/50-bluez-headless.conf`, which disables `monitor.bluez.seat-monitoring` — without it WirePlumber drops A2DP whenever no login/SSH session is open, connects fail with `a2dp-sink profile connect failed: Protocol not available`, and after 5 failures the bridge auto-releases the speaker (reclaim: `POST :8088/api/bt/management {"player_name": "Soundbar @ rosurya-desktop", "enabled": true}`). Restarting `bluetooth.service` stops HA's scanner; reload HA's Bluetooth config entry afterwards.

> The running containers belong to the **root** compose project (`bedroom-agent`, via `include:`). Recreate services from the repo root (`docker compose up -d --no-deps <service>`); running compose from `infra/home-automation/` is a different project and fails with a container-name conflict.

### `wyoming/` *(required for voice)*

```bash
cd wyoming && docker compose up -d
```

- **faster-whisper** — STT; auto language detection; models at `/share/whisper`
- **wyoming-piper** — TTS; English US male voice (`en_US-hfc_male-medium`)

Data flow: faster-whisper → HA Assist → `bedroom_agent_voice_chat` automation → `/agent/chat`

### `evals/`

Scenario-based evaluation harness for the full Orchestrator → Runner pipeline:
- `harness.py` — Loads YAML scenarios, advances simulated time, compares expected vs actual tool calls
- `ab_report.py` — A/B comparison reports with deterministic cooldown replay
- `scenarios/` — 17 YAML test cases (fan control, sleep mode, cooldowns, guest mode, presence gates, retry, idempotency)

## Validation Cycle

Primary workflow — run after any significant change:

```bash
./apps/bedroom-agent/dev-check.sh
```

This reloads HA, restarts the agent, and runs the test suite. For manual checks:

```bash
# Verify all Docker services are up
docker compose ps && cd infra/home-automation && docker compose ps && cd ../../wyoming && docker compose ps

# HA reload (automations/scripts only — fast)
HA_TOKEN=$(grep HA_TOKEN apps/bedroom-agent/.env | cut -d= -f2)
curl -sf -X POST http://localhost:8123/api/services/automation/reload \
  -H "Authorization: Bearer $HA_TOKEN" -H "Content-Type: application/json" -d '{}'
curl -sf -X POST http://localhost:8123/api/services/script/reload \
  -H "Authorization: Bearer $HA_TOKEN" -H "Content-Type: application/json" -d '{}'

# Health checks
curl -sf http://localhost:9000/health | python3 -m json.tool
curl -sf http://localhost:8123/api/ -H "Authorization: Bearer $HA_TOKEN" | python3 -m json.tool
```

Expected: all 79 tests pass.
