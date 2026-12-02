"""
scanner.py — list the devices on your local network.

1. Ping every address in this computer's /24 subnet (a "ping sweep").
2. Read the operating system's ARP table, which maps IP addresses to MAC
   addresses. Devices that ignore ping usually still answer ARP, so they
   show up too.

Only private (home/office) address ranges are ever scanned. Scan only
networks you own or have permission to inspect.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait

import diagnostics

WORKERS = 64
NAME_LOOKUP_TIMEOUT_S = 3
PRIVATE_NETWORKS = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]

_ARP_ENTRY = re.compile(
    r"(\d{1,3}(?:\.\d{1,3}){3})\)?\s+(?:at\s+|dev\s+\S+\s+lladdr\s+)?"
    r"((?:[0-9a-fA-F]{1,2}[:-]){5}[0-9a-fA-F]{1,2})"
)
_scan_lock = threading.Lock()


def subnet_for(local_ip: str) -> ipaddress.IPv4Network:
    """The /24 around `local_ip`; refuses anything that is not a private LAN."""
    address = ipaddress.ip_address(local_ip)
    if not any(address in network for network in PRIVATE_NETWORKS):
        raise ValueError(f"{local_ip} is not a private network address, so it will not be scanned.")
    return ipaddress.ip_network(f"{local_ip}/24", strict=False)


def parse_arp(output: str) -> dict[str, str]:
    """Return {ip: mac} from `arp -a` (Windows/macOS) or `ip neigh` (Linux) output."""
    table = {}
    for ip, mac in _ARP_ENTRY.findall(output):
        mac = ":".join(part.zfill(2) for part in re.split("[:-]", mac)).upper()
        first_octet = int(mac[:2], 16)
        # Skip broadcast/multicast (low bit of first octet set) and empty entries.
        if first_octet & 1 or mac == "00:00:00:00:00:00":
            continue
        table[ip] = mac
    return table


def is_randomized(mac: str | None) -> bool:
    """Phones often use a made-up "locally administered" MAC for privacy."""
    return bool(mac) and bool(int(mac[:2], 16) & 2)


def read_arp_table() -> dict[str, str]:
    cmd = ["ip", "neigh"] if diagnostics.OS_NAME == "Linux" else ["arp", "-a"]
    return parse_arp(diagnostics._run(cmd, timeout=10)[1])


def _reverse_names(addresses: list[str]) -> dict[str, str]:
    """Best-effort host names; lookups that take too long are simply left out."""
    pool = ThreadPoolExecutor(max_workers=WORKERS)
    futures = {pool.submit(socket.gethostbyaddr, ip): ip for ip in addresses}
    done, _ = wait(futures, timeout=NAME_LOOKUP_TIMEOUT_S)
    pool.shutdown(wait=False, cancel_futures=True)
    return {futures[f]: f.result()[0] for f in done if f.exception() is None}


def _scan() -> dict:
    start = time.perf_counter()
    local_ip = diagnostics.get_local_ip()
    if not local_ip:
        raise ValueError("No active network connection to scan.")
    subnet = subnet_for(local_ip)
    gateway = diagnostics.get_default_gateway()
    hosts = [str(host) for host in subnet.hosts()]

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        pings = dict(zip(hosts, pool.map(lambda ip: diagnostics.ping_host(ip, count=1), hosts)))
    arp = read_arp_table()

    found = [ip for ip in hosts if ip == local_ip or ip in arp or pings[ip]["reachable"]]
    names = _reverse_names(found)
    names[local_ip] = socket.gethostname()

    devices = []
    for ip in found:
        mac = arp.get(ip)
        role = "this computer" if ip == local_ip else "router" if ip == gateway else "device"
        devices.append({
            "ip": ip,
            "mac": mac,
            "name": names.get(ip),
            "role": role,
            "answers_ping": ip == local_ip or pings[ip]["reachable"],
            "latency_ms": None if ip == local_ip else pings[ip]["latency_ms"],
            "randomized_mac": is_randomized(mac),
        })
    return {
        "subnet": str(subnet),
        "devices": devices,
        "seconds": round(time.perf_counter() - start, 1),
    }


def scan() -> dict:
    """Run one scan at a time: two sweeps at once would only slow each other."""
    if not _scan_lock.acquire(blocking=False):
        raise ValueError("A scan is already running.")
    try:
        return _scan()
    finally:
        _scan_lock.release()
