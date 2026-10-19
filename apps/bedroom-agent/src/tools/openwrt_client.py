"""SSH client for the OpenWrt router's `netblock` script.

The script itself lives at infra/openwrt/netblock and is what actually toggles
the uci firewall rule and flushes conntrack. This is only the remote-call
wrapper. See docs/bedroom-network-cutoff-plan.md.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass

from contracts.ha import ToolResult


# Rule names are interpolated into a remote shell command, so they are
# restricted to what a uci section name can legally contain.
_RULE_RE = re.compile(r"^[A-Za-z0-9_-]+$")

TOOL_NAME = "openwrt.netblock"


class InvalidRuleName(ValueError):
    pass


@dataclass
class OpenWrtClient:
    host: str
    user: str = "root"
    ssh_key: str = ""
    timeout_s: float = 8.0
    mode: str = "shadow"  # "shadow" or "active"

    def block(self, rule: str) -> ToolResult:
        return self._run(rule, "on")

    def allow(self, rule: str) -> ToolResult:
        return self._run(rule, "off")

    def status(self, rule: str) -> ToolResult:
        return self._run(rule, "status")

    def _ssh_argv(self, rule: str, action: str) -> list[str]:
        argv = [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            f"ConnectTimeout={max(1, int(self.timeout_s))}",
        ]
        if self.ssh_key:
            argv += ["-i", self.ssh_key]
        argv += [f"{self.user}@{self.host}", "netblock", rule, action]
        return argv

    def _run(self, rule: str, action: str) -> ToolResult:
        if not _RULE_RE.match(rule or ""):
            raise InvalidRuleName(f"unsafe firewall rule name: {rule!r}")

        if not self.host:
            return ToolResult(
                ok=False,
                tool=TOOL_NAME,
                details={"rule": rule, "action": action, "error": "no_host_configured"},
            )

        # `status` is a read and stays safe in shadow mode; the toggles do not.
        if self.mode == "shadow" and action != "status":
            return ToolResult(
                ok=True,
                tool=TOOL_NAME,
                details={
                    "rule": rule,
                    "action": action,
                    "shadow": True,
                    "note": "ssh call skipped in shadow mode",
                },
            )

        try:
            proc = subprocess.run(
                self._ssh_argv(rule, action),
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return ToolResult(
                ok=False,
                tool=TOOL_NAME,
                details={"rule": rule, "action": action, "error": "ssh_timeout"},
            )
        except OSError as exc:  # ssh binary missing, etc.
            return ToolResult(
                ok=False,
                tool=TOOL_NAME,
                details={"rule": rule, "action": action, "error": str(exc)},
            )

        return ToolResult(
            ok=proc.returncode == 0,
            tool=TOOL_NAME,
            details={
                "rule": rule,
                "action": action,
                "returncode": proc.returncode,
                "stdout": proc.stdout.strip(),
                "stderr": proc.stderr.strip(),
            },
        )
