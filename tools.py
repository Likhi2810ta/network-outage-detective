"""
tools.py — hands-on network utilities: DNS lookup, ping, TCP port check,
traceroute, and a summary of this machine's network configuration.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import time

import diagnostics

_LABEL = r"[A-Za-z0-9_]([A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?"
_HOSTNAME = re.compile(rf"{_LABEL}(\.{_LABEL})*\.?")
TRACE_MAX_HOPS = 20


def validate_host(host: object) -> str:
    """
    Accept only an IP address or a plain hostname. This matters because the
    value ends up as an argument to `ping`/`tracert`: something like "-t"
    would otherwise be read as an option.
    """
    if not isinstance(host, str):
        raise ValueError("Enter a host name or IP address.")
    host = host.strip()
    if "%" not in host:
        try:
            return str(ipaddress.ip_address(host))
        except ValueError:
            pass
    if len(host) > 253 or not _HOSTNAME.fullmatch(host):
        raise ValueError("Enter a valid host name or IP address (no spaces, URLs or options).")
    return host


def validate_port(port: object) -> int:
    try:
        number = int(str(port).strip())
    except ValueError:
        raise ValueError("Port must be a number from 1 to 65535.") from None
    if not 1 <= number <= 65535:
        raise ValueError("Port must be a number from 1 to 65535.")
    return number


def dns_lookup(host: str) -> dict:
    host = validate_host(host)
    start = time.perf_counter()
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError) as exc:
        return {"ok": False, "output": f"Could not resolve {host}: {exc}"}
    elapsed = round((time.perf_counter() - start) * 1000, 1)
    addresses = sorted({info[4][0] for info in infos})
    return {"ok": True, "output": f"{host} resolved in {elapsed} ms:\n" + "\n".join(addresses)}


def ping(host: str) -> dict:
    result = diagnostics.ping_host(validate_host(host))
    return {"ok": result["reachable"], "output": result["raw_output"]}


def port_check(host: str, port: object) -> dict:
    host, number = validate_host(host), validate_port(port)
    result = diagnostics.tcp_probe(host, number)
    if result["reachable"]:
        return {"ok": True, "output": f"{host}:{number} is OPEN (connected in {result['latency_ms']} ms)."}
    return {"ok": False, "output": f"{host}:{number} is closed or filtered ({result['error']})."}


def traceroute(host: str) -> dict:
    host = validate_host(host)
    if diagnostics.OS_NAME == "Windows":
        cmd = ["tracert", "-d", "-h", str(TRACE_MAX_HOPS), "-w", "1000", host]
    else:
        cmd = ["traceroute", "-n", "-m", str(TRACE_MAX_HOPS), "-w", "1", host]
    code, output = diagnostics._run(cmd, timeout=90)
    return {"ok": code == 0, "output": output.strip() or "traceroute produced no output."}


def parse_windows_dns(ipconfig_output: str) -> list[str]:
    """Pull DNS server addresses (including continuation lines) from `ipconfig /all`."""
    servers: list[str] = []
    collecting = False
    for line in ipconfig_output.splitlines():
        if "DNS Servers" in line:
            collecting, value = True, line.split(":", 1)[-1]
        elif collecting:
            value = line
        else:
            continue
        value = value.strip().split("%")[0]
        try:
            ipaddress.ip_address(value)
        except ValueError:
            collecting = False
            continue
        if value not in servers:
            servers.append(value)
    return servers


def get_dns_servers() -> list[str]:
    if diagnostics.OS_NAME == "Windows":
        return parse_windows_dns(diagnostics._run(["ipconfig", "/all"])[1])
    if diagnostics.OS_NAME == "Darwin":
        text = diagnostics._run(["scutil", "--dns"])[1]
        return list(dict.fromkeys(re.findall(r"nameserver\[\d+\]\s*:\s*(\S+)", text)))
    try:
        with open("/etc/resolv.conf", encoding="utf-8") as handle:
            return re.findall(r"^nameserver\s+(\S+)", handle.read(), re.MULTILINE)
    except OSError:
        return []


def network_info() -> dict:
    return {
        "hostname": socket.gethostname(),
        "os": diagnostics.OS_NAME,
        "local_ip": diagnostics.get_local_ip(),
        "gateway": diagnostics.get_default_gateway(),
        "dns_servers": get_dns_servers(),
    }
