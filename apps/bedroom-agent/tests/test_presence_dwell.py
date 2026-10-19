from __future__ import annotations

import json

from agent.mqtt_listener import Z2MMqttListener
from memory.sqlite_kv import SqliteKV


PRESENCE_TOPIC = "zigbee2mqtt/bedroom_mmwave_sensor"


class FakeMQTTMessage:
    def __init__(self, topic: str, payload: dict[str, object]) -> None:
        self.topic = topic
        self.payload = json.dumps(payload).encode("utf-8")


def _build_listener(tmp_path, dwell_s: int = 300):
    kv = SqliteKV(str(tmp_path / "memory.sqlite"))
    dwell_calls: list[dict[str, object]] = []
    vacant_calls: list[dict[str, object]] = []
    listener = Z2MMqttListener(
        mqtt_host="localhost",
        mqtt_port=1883,
        mqtt_username=None,
        mqtt_password=None,
        door_topics="zigbee2mqtt/bedroom_door_sensor",
        presence_topic=PRESENCE_TOPIC,
        tz_name="America/New_York",
        quiet_start="00:00",
        quiet_end="00:00",
        entry_window_s=15,
        entry_cooldown_s=10,
        vacancy_off_delay_s=120,
        kv=kv,
        on_enter=lambda meta: None,
        on_vacant=lambda meta: vacant_calls.append(meta),
        dwell_s=dwell_s,
        on_dwell=lambda meta: dwell_calls.append(meta),
    )
    return listener, kv, dwell_calls, vacant_calls


def _presence(listener, value: bool) -> None:
    listener._on_message(None, None, FakeMQTTMessage(PRESENCE_TOPIC, {"presence": value}))


def test_presence_arms_dwell_timer(tmp_path):
    listener, kv, dwell_calls, _ = _build_listener(tmp_path)
    try:
        _presence(listener, True)

        assert len(kv.recent_events(limit=5, event_type="dwell_timer_started")) == 1
        # Timer armed but not fired: nothing is blocked yet.
        assert kv.get("belief", "presence_sustained", False) is False
        assert dwell_calls == []
    finally:
        listener.stop()


def test_dwell_timer_is_idempotent_across_heartbeats(tmp_path):
    """The FP1E republishes presence=true periodically. If each message
    restarted the clock the timer would never fire while someone lies still."""
    listener, kv, _, _ = _build_listener(tmp_path)
    try:
        _presence(listener, True)
        armed_at = kv.get("belief", "presence_true_since_ts", 0.0)

        for _ in range(5):
            _presence(listener, True)

        assert len(kv.recent_events(limit=10, event_type="dwell_timer_started")) == 1
        assert kv.get("belief", "presence_true_since_ts", 0.0) == armed_at
    finally:
        listener.stop()


def test_dwell_fire_sets_sustained_and_calls_back(tmp_path):
    listener, kv, dwell_calls, _ = _build_listener(tmp_path)
    try:
        _presence(listener, True)
        listener._handle_dwell_timeout()

        assert kv.get("belief", "presence_sustained", False) is True
        assert len(dwell_calls) == 1
        assert dwell_calls[0]["dwell_s"] == 300
        assert len(kv.recent_events(limit=5, event_type="presence_sustained")) == 1
    finally:
        listener.stop()


def test_dwell_fire_ignored_when_room_emptied(tmp_path):
    """Guard mirrors the vacancy timer's: the room can empty between arming
    and firing, and nothing should be cut in that case."""
    listener, kv, dwell_calls, _ = _build_listener(tmp_path)
    try:
        _presence(listener, True)
        _presence(listener, False)
        listener._handle_dwell_timeout()

        assert kv.get("belief", "presence_sustained", False) is False
        assert dwell_calls == []
        assert len(kv.recent_events(limit=5, event_type="dwell_timer_ignored_presence_gone")) == 1
    finally:
        listener.stop()


def test_dwell_survives_brief_presence_dropout(tmp_path):
    """mmWave drops out for seconds at a time. A blip must not restart the
    five minute clock, or lying still in bed would never trigger."""
    listener, kv, dwell_calls, _ = _build_listener(tmp_path)
    try:
        _presence(listener, True)
        armed_at = kv.get("belief", "presence_true_since_ts", 0.0)

        _presence(listener, False)
        _presence(listener, True)

        assert kv.get("belief", "presence_true_since_ts", 0.0) == armed_at
        assert len(kv.recent_events(limit=10, event_type="dwell_timer_started")) == 1

        listener._handle_dwell_timeout()
        assert len(dwell_calls) == 1
    finally:
        listener.stop()


def test_confirmed_vacancy_clears_sustained(tmp_path):
    listener, kv, dwell_calls, vacant_calls = _build_listener(tmp_path)
    try:
        _presence(listener, True)
        listener._handle_dwell_timeout()
        assert kv.get("belief", "presence_sustained", False) is True

        _presence(listener, False)
        listener._handle_vacancy_timeout()

        assert kv.get("belief", "presence_sustained", False) is False
        assert len(kv.recent_events(limit=5, event_type="presence_sustained_cleared")) == 1
        assert len(vacant_calls) == 1
    finally:
        listener.stop()


def test_dwell_disabled_when_no_callback(tmp_path):
    kv = SqliteKV(str(tmp_path / "memory.sqlite"))
    listener = Z2MMqttListener(
        mqtt_host="localhost",
        mqtt_port=1883,
        mqtt_username=None,
        mqtt_password=None,
        door_topics="zigbee2mqtt/bedroom_door_sensor",
        presence_topic=PRESENCE_TOPIC,
        tz_name="America/New_York",
        quiet_start="00:00",
        quiet_end="00:00",
        entry_window_s=15,
        entry_cooldown_s=10,
        vacancy_off_delay_s=120,
        kv=kv,
        on_enter=lambda meta: None,
        on_vacant=lambda meta: None,
    )
    try:
        _presence(listener, True)
        assert kv.recent_events(limit=5, event_type="dwell_timer_started") == []
    finally:
        listener.stop()
