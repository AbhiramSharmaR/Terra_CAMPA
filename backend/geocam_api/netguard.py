"""Network guard for the offline rehearsal (Phase 4, F1).

The rehearsal runs with an unreachable proxy so any hidden network call fails
loudly, and drives the UI through Playwright with every non-localhost request
blocked and recorded.  A rehearsal only passes when nothing left localhost.
"""

from __future__ import annotations

import os
from urllib.parse import urlparse

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}

#: An address that refuses connections immediately on all platforms.
UNREACHABLE_PROXY = "http://127.0.0.1:9"


def is_local(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return host in LOCAL_HOSTS


def offline_env(base: dict[str, str] | None = None) -> dict[str, str]:
    """Return an environment in which any real network call fails."""

    env = dict(base if base is not None else os.environ)
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        env[key] = UNREACHABLE_PROXY
    env["NO_PROXY"] = "127.0.0.1,localhost,::1"
    env["no_proxy"] = "127.0.0.1,localhost,::1"
    return env


class NetworkGuard:
    """Collect non-localhost requests seen during the walkthrough."""

    def __init__(self) -> None:
        self.blocked: list[str] = []

    def should_block(self, url: str) -> bool:
        if is_local(url):
            return False
        self.blocked.append(url)
        return True

    @property
    def ok(self) -> bool:
        return not self.blocked


def rehearsal_ok(*, steps_ok: bool, blocked: list[str]) -> bool:
    """A rehearsal passes only when every step passed and nothing left localhost."""

    return bool(steps_ok) and not blocked
