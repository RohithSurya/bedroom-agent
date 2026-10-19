from __future__ import annotations

import subprocess

import pytest

from tools.adguard_client import AdGuardClient, TOOL_NAME as ADGUARD_TOOL
from tools.openwrt_client import InvalidRuleName, OpenWrtClient


# --- OpenWrt ---------------------------------------------------------------


class FakeCompleted:
    def __init__(self, returncode=0, stdout="on", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def test_openwrt_builds_expected_ssh_command(monkeypatch):
    seen: list[list[str]] = []

    def fake_run(argv, **kwargs):
        seen.append(argv)
        return FakeCompleted()

    monkeypatch.setattr(subprocess, "run", fake_run)
    client = OpenWrtClient(host="10.0.1.1", ssh_key="/k/id", mode="active")

    result = client.block("block_laptop")

    assert result.ok is True
    assert seen[0][-4:] == ["root@10.0.1.1", "netblock", "block_laptop", "on"]
    assert "-i" in seen[0] and "/k/id" in seen[0]


def test_openwrt_rejects_unsafe_rule_names():
    client = OpenWrtClient(host="10.0.1.1", mode="active")
    # Rule names reach a remote shell, so anything outside uci's charset is out.
    with pytest.raises(InvalidRuleName):
        client.block("block_laptop; rm -rf /")


def test_openwrt_shadow_mode_skips_toggles_but_allows_status(monkeypatch):
    calls: list[list[str]] = []
    monkeypatch.setattr(
        subprocess, "run", lambda argv, **kw: calls.append(argv) or FakeCompleted()
    )
    client = OpenWrtClient(host="10.0.1.1", mode="shadow")

    blocked = client.block("block_laptop")
    assert blocked.details["shadow"] is True
    assert calls == []

    client.status("block_laptop")
    assert len(calls) == 1


def test_openwrt_reports_ssh_timeout(monkeypatch):
    def boom(argv, **kwargs):
        raise subprocess.TimeoutExpired(cmd=argv, timeout=8)

    monkeypatch.setattr(subprocess, "run", boom)
    result = OpenWrtClient(host="10.0.1.1", mode="active").allow("block_laptop")

    assert result.ok is False
    assert result.details["error"] == "ssh_timeout"


def test_openwrt_without_host_fails_cleanly():
    result = OpenWrtClient(host="", mode="active").block("block_laptop")
    assert result.ok is False
    assert result.details["error"] == "no_host_configured"


# --- AdGuard ---------------------------------------------------------------


class FakeResponse:
    def __init__(self, payload=None, status_code=200):
        self._payload = payload or {}
        self.status_code = status_code

    def json(self):
        return self._payload

    def raise_for_status(self):
        return None


class FakeSession:
    def __init__(self, clients):
        self._clients = clients
        self.auth = None
        self.posted: list[dict] = []

    def get(self, url, timeout=None):
        return FakeResponse({"clients": self._clients})

    def post(self, url, json=None, timeout=None):
        self.posted.append(json)
        return FakeResponse()


def _client(clients, mode="active"):
    session = FakeSession(clients)
    return AdGuardClient(base_url="http://r:3000", mode=mode, session=session), session


def test_adguard_replaces_flat_service_list():
    """Older AdGuard builds store blocked_services as a flat list of ids."""
    agh, session = _client([{"name": "phone", "blocked_services": ["reddit"]}])

    result = agh.block_services("phone", ["instagram", "tiktok"])

    assert result.ok is True
    sent = session.posted[0]["data"]
    assert sent["blocked_services"] == ["instagram", "tiktok"]
    assert sent["use_global_blocked_services"] is False


def test_adguard_preserves_schedule_on_nested_schema():
    """Newer builds nest ids under an object that also carries a schedule.
    Replacing the whole value would silently drop the schedule."""
    agh, session = _client(
        [
            {
                "name": "phone",
                "blocked_services": {"ids": ["reddit"], "schedule": {"time_zone": "Local"}},
            }
        ]
    )

    agh.block_services("phone", ["youtube"])

    sent = session.posted[0]["data"]
    assert sent["blocked_services"]["ids"] == ["youtube"]
    assert sent["blocked_services"]["schedule"] == {"time_zone": "Local"}


def test_adguard_clear_services_empties_the_list():
    agh, session = _client([{"name": "phone", "blocked_services": ["youtube"]}])

    agh.clear_services("phone")

    assert session.posted[0]["data"]["blocked_services"] == []


def test_adguard_shadow_mode_does_not_post():
    agh, session = _client([{"name": "phone", "blocked_services": []}], mode="shadow")

    result = agh.block_services("phone", ["tiktok"])

    assert result.ok is True
    assert result.details["shadow"] is True
    assert session.posted == []


def test_adguard_unknown_client_is_reported_not_raised():
    agh, _ = _client([{"name": "tablet", "blocked_services": []}])

    result = agh.block_services("phone", ["tiktok"])

    assert result.ok is False
    assert result.tool == ADGUARD_TOOL
    assert "phone" in result.details["error"]
