"""
diagnostics.py — Internet Outage Detective core engine.

Walks the connection path a request actually takes:

    DEVICE  ->  ROUTER (default gateway)  ->  DNS  ->  INTERNET

and reports which link in that chain is broken, using only the Python
standard library plus the OS's own `ping` binary (no admin/root rights,
no raw sockets, no third-party network libraries required).

Design notes
------------
* Gateway discovery is OS-specific (Windows / Linux / macOS) and is done
  by shelling out to a normal, unprivileged system command and parsing
  its text output with a regex. If every strategy fails, the tool still
  runs — it just skips the router-specific hop and says so.
* "Ping" is done via subprocess against the platform's `ping` executable
  rather than raw ICMP sockets, because raw sockets need admin/root on
  most OSes. This keeps the tool runnable by anyone, on any OS, with a
  plain `python app.py`.
* Round-trip times and packet loss are parsed from the ping command's
  text output with regexes that are tolerant of the (slightly different)
  wording Windows, Linux and macOS each use.
"""

from __future__ import annotations

import platform
import re
import socket
import statistics
import subprocess
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

# ---------------------------------------------------------------------------
# Tunables
# ---------------------------------------------------------------------------

PING_COUNT = 4
PING_TIMEOUT_S = 2          # per-packet timeout used on the ping command line
SOCKET_TIMEOUT_S = 3        # timeout for DNS / HTTP probes
HTTP_TEST_URL = "http://www.gstatic.com/generate_204"  # tiny, no-redirect
DNS_TEST_HOSTNAMES = ["www.google.com", "www.cloudflare.com"]
PUBLIC_PROBE_IPS = ["1.1.1.1", "8.8.8.8"]   # Cloudflare, Google public DNS
TCP_PROBE_PORT = 443         # fallback for networks that block ping (ICMP)
HIGH_LATENCY_MS = 150

# Speed test: download from Cloudflare's public speed-test endpoint for up to
# SPEED_TEST_MAX_DURATION_S seconds (whichever comes first — the byte count
# in the URL is just an upper bound so slow connections don't hang forever).
SPEED_TEST_URL = "https://speed.cloudflare.com/__down?bytes=25000000"
SPEED_TEST_MAX_DURATION_S = 4.0
SPEED_TEST_CHUNK_BYTES = 65536

OS_NAME = platform.system()  # "Windows", "Linux", "Darwin"

# Short, concrete next steps shown to the user when something is wrong.
# Keyed by verdict_stage; "none" (all healthy) intentionally has no entry.
SUGGESTIONS: dict[str, list[str]] = {
    "device": [
        "Turn Wi-Fi/Ethernet on and make sure you're connected to a network.",
        "Check that airplane mode is switched off.",
        "Try unplugging and reconnecting the network cable, or forget and rejoin the Wi-Fi network.",
    ],
    "router": [
        "Restart your router and modem — unplug both for 10 seconds, then plug them back in.",
        "Check that all cables are firmly connected at both ends.",
        "Try another device on the same Wi-Fi to confirm it isn't just this computer.",
    ],
    "dns": [
        "Change your DNS server to 1.1.1.1 (Cloudflare) or 8.8.8.8 (Google) in your network settings.",
        "Restart your router — many home routers also act as a DNS server and can get stuck.",
        "On Windows, try running `ipconfig /flushdns` in Command Prompt to clear cached lookups.",
    ],
    "internet": [
        "Restart your modem/router and wait a minute before testing again.",
        "Check your ISP's status page or mobile data for a known outage in your area.",
        "If it doesn't clear up after a restart, contact your ISP's support line.",
    ],
    "degraded": [
        "Move closer to your router, or reduce how many devices are using Wi-Fi at once.",
        "Restart your router to clear possible congestion.",
        "If this is a recurring pattern, your ISP plan's speed may simply be the limiting factor.",
    ],
}


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class StageResult:
    name: str                       # "device" | "router" | "dns" | "internet"
    label: str                      # human-readable label for the UI
    status: str                     # "ok" | "degraded" | "fail" | "skipped"
    detail: str                     # short human-readable explanation
    latency_ms: Optional[float] = None
    jitter_ms: Optional[float] = None
    packet_loss_pct: Optional[float] = None
    mbps: Optional[float] = None    # measured download speed, for the speed-test stage
    target: Optional[str] = None    # the host/IP this stage tested against
    raw: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "label": self.label,
            "status": self.status,
            "detail": self.detail,
            "latency_ms": self.latency_ms,
            "jitter_ms": self.jitter_ms,
            "packet_loss_pct": self.packet_loss_pct,
            "mbps": self.mbps,
            "target": self.target,
            "raw": self.raw,
        }


# ---------------------------------------------------------------------------
# Low-level helpers
# ---------------------------------------------------------------------------

def _run(cmd: list[str], timeout: float = 6.0) -> tuple[int, str]:
    """Run a command, return (returncode, combined stdout+stderr text)."""
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
        )
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError) as exc:
        return -1, str(exc)


def ping_host(host: str, count: int = PING_COUNT) -> dict:
    """
    Ping `host` using the OS's own ping binary and parse round-trip times
    and packet loss out of its text output.

    Returns a dict: {reachable, latency_ms (avg), jitter_ms, packet_loss_pct, raw_times}
    """
    if OS_NAME == "Windows":
        cmd = ["ping", "-n", str(count), "-w", str(int(PING_TIMEOUT_S * 1000)), host]
    elif OS_NAME == "Darwin":
        cmd = ["ping", "-c", str(count), "-t", str(int(PING_TIMEOUT_S * count) + 2), host]
    else:  # Linux and friends
        cmd = ["ping", "-c", str(count), "-W", str(int(PING_TIMEOUT_S)), host]

    _, output = _run(cmd, timeout=PING_TIMEOUT_S * count + 5)

    # Round-trip times: handles "time=12.3 ms", "time=12 ms", "time<1ms" (Windows)
    times = [float(m) for m in re.findall(r"time[=<]\s*([\d.]+)\s*ms", output, re.IGNORECASE)]

    # Packet loss: "X% packet loss" (Linux/macOS) or "(X% loss)" (Windows)
    loss_match = re.search(r"(\d+(?:\.\d+)?)\s*%\s*(?:packet )?loss", output, re.IGNORECASE)
    if loss_match:
        packet_loss_pct = float(loss_match.group(1))
    else:
        # Fall back to inferring from how many "time=" lines we actually got
        packet_loss_pct = 100.0 if not times else max(0.0, 100.0 * (count - len(times)) / count)

    reachable = len(times) > 0 and packet_loss_pct < 100.0

    return {
        "reachable": reachable,
        "latency_ms": round(statistics.mean(times), 1) if times else None,
        "jitter_ms": round(statistics.pstdev(times), 1) if len(times) > 1 else 0.0 if times else None,
        "packet_loss_pct": round(packet_loss_pct, 1),
        "raw_times": times,
        "raw_output": output.strip()[-800:],  # keep it bounded
    }


def get_default_gateway() -> Optional[str]:
    """Best-effort, cross-platform default-gateway (router) IP discovery."""
    candidates: list[tuple[list[str], str]] = []

    if OS_NAME == "Windows":
        candidates = [
            (["route", "print", "-4", "0.0.0.0"], r"0\.0\.0\.0\s+0\.0\.0\.0\s+(\d{1,3}(?:\.\d{1,3}){3})"),
            (["ipconfig"], r"Default Gateway[^\d]*(\d{1,3}(?:\.\d{1,3}){3})"),
        ]
    elif OS_NAME == "Darwin":
        candidates = [
            (["route", "-n", "get", "default"], r"gateway:\s*(\d{1,3}(?:\.\d{1,3}){3})"),
        ]
    else:  # Linux
        candidates = [
            (["ip", "route", "show", "default"], r"default via (\d{1,3}(?:\.\d{1,3}){3})"),
            (["route", "-n"], r"^0\.0\.0\.0\s+(\d{1,3}(?:\.\d{1,3}){3})"),
        ]

    for cmd, pattern in candidates:
        _, output = _run(cmd, timeout=4.0)
        match = re.search(pattern, output, re.MULTILINE)
        if match:
            return match.group(1)

    return None


def get_local_ip() -> Optional[str]:
    """
    Return this machine's LAN-facing IP address, or None if there is no
    active network interface at all (device is effectively offline).

    Uses a UDP "connect" (no packets actually sent for UDP) as the
    standard no-admin-required trick to ask the OS which local interface
    it would use to reach the outside world.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(SOCKET_TIMEOUT_S)
            s.connect(("1.1.1.1", 80))
            return s.getsockname()[0]
    except OSError:
        return None


def check_dns(hostname: str) -> dict:
    """Resolve `hostname` via the system resolver and time how long it takes."""
    outcome: dict = {}

    def resolve() -> None:
        try:
            outcome["ip"] = socket.gethostbyname(hostname)
        except (OSError, UnicodeError) as exc:
            outcome["error"] = str(exc)

    # The system resolver has no timeout parameter, so wait on a daemon thread.
    start = time.perf_counter()
    worker = threading.Thread(target=resolve, daemon=True)
    worker.start()
    worker.join(SOCKET_TIMEOUT_S)
    elapsed_ms = round((time.perf_counter() - start) * 1000, 1)
    if "ip" in outcome:
        return {"resolved": True, "ip": outcome["ip"], "time_ms": elapsed_ms}
    return {"resolved": False, "error": outcome.get("error", "timed out"), "time_ms": elapsed_ms}


def tcp_probe(host: str, port: int = TCP_PROBE_PORT) -> dict:
    """Open (and immediately close) a TCP connection, timing the handshake."""
    start = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=SOCKET_TIMEOUT_S):
            pass
    except (OSError, UnicodeError) as exc:
        return {"reachable": False, "latency_ms": None, "error": str(exc)}
    return {"reachable": True, "latency_ms": round((time.perf_counter() - start) * 1000, 1)}


def check_http(url: str = HTTP_TEST_URL) -> dict:
    """
    Do a real HTTP round trip. The test URL must answer 204: anything else
    (typically a 200 login page after a redirect) means something is
    intercepting traffic, such as a captive portal.
    """
    start = time.perf_counter()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "internet-outage-detective/2.0"})
        with urllib.request.urlopen(req, timeout=SOCKET_TIMEOUT_S) as resp:
            elapsed_ms = round((time.perf_counter() - start) * 1000, 1)
            if resp.status != 204:
                return {"ok": False, "status": resp.status, "time_ms": elapsed_ms,
                        "error": f"expected HTTP 204, got {resp.status}"}
            return {"ok": True, "status": resp.status, "time_ms": elapsed_ms}
    except (urllib.error.URLError, OSError) as exc:
        elapsed_ms = round((time.perf_counter() - start) * 1000, 1)
        return {"ok": False, "error": str(exc), "time_ms": elapsed_ms}


def check_speed(max_duration_s: float = SPEED_TEST_MAX_DURATION_S, url: str = SPEED_TEST_URL) -> dict:
    """
    Rough download-speed measurement: stream a response for up to
    `max_duration_s` seconds (or until it ends, if shorter) and compute
    throughput from however many bytes actually arrived in that window.

    This is deliberately time-boxed rather than byte-boxed so a very slow
    connection doesn't make the whole diagnosis hang — the measurement is
    just less precise in that case, which is fine for "roughly how fast."
    """
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "internet-outage-detective/1.0"})
        start = time.perf_counter()
        bytes_read = 0
        with urllib.request.urlopen(req, timeout=SOCKET_TIMEOUT_S) as resp:
            while True:
                chunk = resp.read(SPEED_TEST_CHUNK_BYTES)
                if not chunk:
                    break
                bytes_read += len(chunk)
                if time.perf_counter() - start >= max_duration_s:
                    break
        elapsed = max(time.perf_counter() - start, 0.001)
        if bytes_read == 0:
            return {"ok": False, "mbps": None, "bytes_read": 0, "seconds": round(elapsed, 2), "error": "No data received"}
        mbps = round((bytes_read * 8) / elapsed / 1_000_000, 2)
        return {"ok": True, "mbps": mbps, "bytes_read": bytes_read, "seconds": round(elapsed, 2)}
    except (urllib.error.URLError, socket.timeout, OSError, ValueError) as exc:
        return {"ok": False, "mbps": None, "error": str(exc)}


# ---------------------------------------------------------------------------
# The diagnosis tree
# ---------------------------------------------------------------------------

def run_diagnosis() -> dict:
    """
    Walk device -> router -> DNS -> internet, pinning the blame on the first
    link that is really broken while still recording every stage we could
    test, so the UI can show the whole chain. (Speed testing is a separate,
    on-demand check — see check_speed() and /api/speed.)
    """
    local_ip = get_local_ip()
    if not local_ip:
        device = StageResult(
            name="device", label="Your device", status="fail",
            detail="No active network interface with a usable IP address was found. "
                   "Wi-Fi/Ethernet may be disabled, disconnected, or airplane mode is on.",
        )
        return _report([device], "device", (
            "Your computer itself has no working network connection — "
            "check that Wi-Fi/Ethernet is enabled and connected before anything else."
        ))
    device = StageResult(
        name="device", label="Your device", status="ok",
        detail=f"Active network interface found (local IP {local_ip}).", target=local_ip,
    )

    gateway_ip = get_default_gateway()
    router = _check_router(gateway_ip)
    dns = _check_dns_stage()
    internet, reachable = _check_internet()
    stages = [device, router, dns, internet]

    # A router that ignores ping is only at fault if nothing beyond it works.
    if router.status == "fail":
        if not reachable:
            internet.status = "skipped"
            internet.detail = "Cannot be tested while the router is unreachable."
            return _report(stages, "router", (
                f"Your device can't reach its own router/gateway ({gateway_ip}). "
                "This points to a local network / Wi-Fi / router problem — try restarting "
                "the router, or reconnecting to Wi-Fi, before blaming your ISP."
            ))
        router.status = "ok" if router.packet_loss_pct == 100 else "degraded"
        router.detail = (f"Router ({gateway_ip}) does not answer pings reliably, "
                         "but traffic passes through it.")

    if not reachable:
        return _report(stages, "internet", (
            "Nothing beyond your local network responds — this looks like an ISP outage "
            "or a dead modem/internet line, not a problem with your device or Wi-Fi."
        ))
    if dns.status == "fail":
        # The HTTP test fails too without DNS; the internet link itself is fine.
        internet.status = "ok"
        internet.detail = (f"Public IP {internet.target} is reachable, so the internet "
                           "connection itself is fine.")
        return _report(stages, "dns", (
            "The internet connection itself works (a raw public IP answers), but domain "
            "names won't resolve. This is a DNS problem — try switching your DNS server to "
            "1.1.1.1 or 8.8.8.8, or restart the router."
        ))
    if internet.status == "fail":  # raw IP fine, HTTP not
        internet.status = "degraded"
        return _report(stages, "internet", (
            "Basic connectivity works but real web requests are failing — check for a captive "
            "portal login page (common on public Wi-Fi) or a firewall/proxy blocking traffic."
        ))

    slow = internet.latency_ms is not None and internet.latency_ms >= HIGH_LATENCY_MS
    if slow or any(stage.status == "degraded" for stage in stages):
        loss = max(router.packet_loss_pct or 0, internet.packet_loss_pct or 0)
        return _report(stages, "degraded", (
            f"Connection works end-to-end, but quality is degraded "
            f"(latency {internet.latency_ms} ms, packet loss {loss}%). "
            "This is more likely congestion or a weak Wi-Fi signal than a hard outage."
        ))
    return _report(stages, "none", "Everything looks healthy — device, router, DNS, "
                                   "and internet are all responding normally.")


def _check_router(gateway_ip: Optional[str]) -> StageResult:
    if gateway_ip is None:
        return StageResult(
            name="router", label="Router / gateway", status="skipped",
            detail="Could not automatically determine your router's IP address on this OS; "
                   "skipping this hop and testing further down the chain instead.",
        )
    result = ping_host(gateway_ip)
    loss = result["packet_loss_pct"]
    if result["reachable"] and loss < 50:
        status = "ok" if loss == 0 else "degraded"
        detail = f"Router ({gateway_ip}) responded" + (f" with {loss}% packet loss." if loss else ".")
    else:
        status = "fail"
        detail = f"Router ({gateway_ip}) is not responding to pings."
    return StageResult(
        name="router", label="Router / gateway", status=status, detail=detail,
        latency_ms=result["latency_ms"], jitter_ms=result["jitter_ms"],
        packet_loss_pct=loss, target=gateway_ip, raw=result,
    )


def _check_dns_stage() -> StageResult:
    results = [(host, check_dns(host)) for host in DNS_TEST_HOSTNAMES]
    summary = ", ".join(f"{host} -> {'OK' if r['resolved'] else 'FAILED'}" for host, r in results)
    times = [r["time_ms"] for _, r in results if r["resolved"]]
    if times:
        return StageResult(
            name="dns", label="DNS lookup", status="ok", latency_ms=min(times),
            detail=f"Domain name resolution is working ({summary}).",
        )
    return StageResult(
        name="dns", label="DNS lookup", status="fail",
        detail=f"Could not resolve any test domain name ({summary}).",
    )


def _check_internet() -> tuple[StageResult, bool]:
    """Return the internet stage and whether any public IP was reachable at all."""
    probe, target, over_tcp = None, None, False
    for ip in PUBLIC_PROBE_IPS:
        result = ping_host(ip, count=3)
        if result["reachable"]:
            probe, target = result, ip
            break
    if probe is None:  # some networks drop ping: try TCP before declaring an outage
        for ip in PUBLIC_PROBE_IPS:
            result = tcp_probe(ip)
            if result["reachable"]:
                probe, target, over_tcp = result, ip, True
                break
    if probe is None:
        return StageResult(
            name="internet", label="Internet (ISP)", status="fail",
            detail=f"No response from public IPs {', '.join(PUBLIC_PROBE_IPS)} (ping and TCP).",
        ), False

    http = check_http()
    loss = probe.get("packet_loss_pct")
    if http["ok"]:
        status = "degraded" if loss else "ok"
        detail = f"Full round trip succeeded (HTTP {http['status']} in {http['time_ms']} ms)."
        if over_tcp:
            detail += " Ping appears to be blocked, so latency was measured over TCP."
    else:
        status = "fail"
        detail = (f"Raw IP {target} is reachable, but a real HTTP request failed "
                  f"({http.get('error', 'unknown error')}). This can indicate a captive portal "
                  "(e.g. hotel/airport Wi-Fi login page) or a firewall/proxy block.")
    return StageResult(
        name="internet", label="Internet (ISP)", status=status, detail=detail,
        latency_ms=probe["latency_ms"], jitter_ms=probe.get("jitter_ms"),
        packet_loss_pct=loss, target=target, raw={**probe, "http": http},
    ), True


def health_score(stages: list[StageResult], verdict_stage: str) -> int:
    """
    A 0-100 summary for the dashboard. Outages get a fixed low score (the
    further along the chain the break is, the higher). A working connection
    starts at 100 and loses points for latency, jitter and packet loss.
    """
    outage_scores = {"device": 0, "router": 15, "internet": 25, "dns": 40}
    if verdict_stage in outage_scores:
        return outage_scores[verdict_stage]
    penalty = 0.0
    for stage in stages:
        if stage.name == "internet":
            penalty += min(max((stage.latency_ms or 0) - 40, 0) / 5, 30)
            penalty += min(max((stage.jitter_ms or 0) - 10, 0) / 2, 15)
        # A router marked "ok" despite loss is simply ignoring ping.
        if stage.name in ("router", "internet") and stage.status == "degraded":
            penalty += min((stage.packet_loss_pct or 0) * 1.5, 45)
    score = max(round(100 - penalty), 45)
    return min(score, 80) if verdict_stage == "degraded" else score


def _report(stages: list[StageResult], verdict_stage: str, verdict_detail: str) -> dict:
    return {
        "health_score": health_score(stages, verdict_stage),
        "os": OS_NAME,
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "stages": [stage.to_dict() for stage in stages],
        "verdict_stage": verdict_stage,
        "verdict_detail": verdict_detail,
        "suggestions": SUGGESTIONS.get(verdict_stage, []),
    }


if __name__ == "__main__":
    import json
    print(json.dumps(run_diagnosis(), indent=2))