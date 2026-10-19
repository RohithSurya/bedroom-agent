"""AdGuard Home client for per-client blocked services.

Used for the personal devices (phone, tablet, e-reader): social media goes away
while presence is sustained during the configured window. The work laptop is
deliberately NOT handled here -- it is corporate-managed, gets a full WAN cut
at the firewall instead, and is excluded from DNS interception entirely.

See docs/bedroom-network-cutoff-plan.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

import requests

from contracts.ha import ToolResult


TOOL_NAME = "adguard.blocked_services"


class AdGuardClientNotFound(LookupError):
    pass


@dataclass
class AdGuardClient:
    base_url: str
    username: str = ""
    password: str = ""
    timeout_s: float = 8.0
    mode: str = "shadow"  # "shadow" or "active"
    session: requests.Session | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        self.base_url = self.base_url.rstrip("/")
        if self.session is None:
            self.session = requests.Session()
        if self.username:
            self.session.auth = (self.username, self.password)

    def _url(self, path: str) -> str:
        return self.base_url + path

    def list_clients(self) -> list[dict[str, Any]]:
        resp = self.session.get(self._url("/control/clients"), timeout=self.timeout_s)
        resp.raise_for_status()
        body = resp.json() or {}
        return list(body.get("clients") or [])

    def get_client(self, name: str) -> dict[str, Any]:
        for client in self.list_clients():
            if client.get("name") == name:
                return client
        raise AdGuardClientNotFound(f"no AdGuard client named {name!r}")

    def block_services(self, name: str, services: Iterable[str]) -> ToolResult:
        return self._apply(name, list(services))

    def clear_services(self, name: str) -> ToolResult:
        return self._apply(name, [])

    @staticmethod
    def _with_services(client: dict[str, Any], services: list[str]) -> dict[str, Any]:
        """Return `client` with its blocked-services list replaced.

        The shape is version-dependent: older AdGuard builds store a flat list
        of service ids, newer ones an object with `ids` alongside a `schedule`.
        Rather than guess, mirror whatever the server just handed back and
        replace only the ids -- which also preserves any schedule already set.
        """
        data = dict(client)
        data["use_global_blocked_services"] = False

        existing = data.get("blocked_services")
        if isinstance(existing, dict):
            nested = dict(existing)
            nested["ids"] = services
            data["blocked_services"] = nested
        else:
            data["blocked_services"] = services
        return data

    def _apply(self, name: str, services: list[str]) -> ToolResult:
        if not self.base_url:
            return ToolResult(
                ok=False,
                tool=TOOL_NAME,
                details={"client": name, "error": "no_base_url_configured"},
            )

        try:
            existing = self.get_client(name)
        except AdGuardClientNotFound as exc:
            return ToolResult(
                ok=False, tool=TOOL_NAME, details={"client": name, "error": str(exc)}
            )
        except requests.RequestException as exc:
            return ToolResult(
                ok=False, tool=TOOL_NAME, details={"client": name, "error": str(exc)}
            )

        data = self._with_services(existing, services)

        if self.mode == "shadow":
            return ToolResult(
                ok=True,
                tool=TOOL_NAME,
                details={
                    "client": name,
                    "services": services,
                    "shadow": True,
                    "note": "AdGuard update skipped in shadow mode",
                },
            )

        try:
            resp = self.session.post(
                self._url("/control/clients/update"),
                json={"name": name, "data": data},
                timeout=self.timeout_s,
            )
            resp.raise_for_status()
        except requests.RequestException as exc:
            return ToolResult(
                ok=False,
                tool=TOOL_NAME,
                details={"client": name, "services": services, "error": str(exc)},
            )

        return ToolResult(
            ok=True,
            tool=TOOL_NAME,
            details={"client": name, "services": services, "status": resp.status_code},
        )
