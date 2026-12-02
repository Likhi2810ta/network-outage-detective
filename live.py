"""
live.py — one quick latency sample (router and internet) for the dashboard graph.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import diagnostics

GATEWAY_CACHE_S = 30
_gateway: tuple[float, str | None] | None = None


def _cached_gateway() -> str | None:
    global _gateway
    if _gateway is None or time.monotonic() - _gateway[0] > GATEWAY_CACHE_S:
        _gateway = (time.monotonic(), diagnostics.get_default_gateway())
    return _gateway[1]


def _latency(host: str | None) -> float | None:
    return diagnostics.ping_host(host, count=1)["latency_ms"] if host else None


def sample() -> dict:
    """Ping both targets once, in parallel. None means no reply."""
    with ThreadPoolExecutor(max_workers=2) as pool:
        router, internet = pool.map(_latency, [_cached_gateway(), diagnostics.PUBLIC_PROBE_IPS[0]])
    return {"router_ms": router, "internet_ms": internet}
