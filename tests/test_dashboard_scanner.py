"""Health score, network scanner and their API routes, with the network faked."""

import pytest

import app as web
import diagnostics
import scanner

ARP_WINDOWS = """
Interface: 192.168.1.5 --- 0x7
  Internet Address      Physical Address      Type
  192.168.1.1           a4-2b-b0-11-22-33     dynamic
  192.168.1.9           da-a1-19-00-00-01     dynamic
  192.168.1.255         ff-ff-ff-ff-ff-ff     static
  224.0.0.22            01-00-5e-00-00-16     static
"""


def stage(name, status="ok", **values):
    return diagnostics.StageResult(name=name, label=name, status=status, detail="", **values)


def test_arp_parsing_windows():
    assert scanner.parse_arp(ARP_WINDOWS) == {
        "192.168.1.1": "A4:2B:B0:11:22:33", "192.168.1.9": "DA:A1:19:00:00:01"}


def test_arp_parsing_linux_and_mac():
    text = ("192.168.1.1 dev wlan0 lladdr a4:2b:b0:11:22:33 REACHABLE\n"
            "192.168.1.7 dev wlan0  FAILED\n"
            "? (192.168.1.8) at a4:2b:b0:1:2:3 on en0 ifscope [ethernet]\n")
    assert scanner.parse_arp(text) == {
        "192.168.1.1": "A4:2B:B0:11:22:33", "192.168.1.8": "A4:2B:B0:01:02:03"}


def test_randomized_mac():
    assert scanner.is_randomized("DA:A1:19:00:00:01")
    assert not scanner.is_randomized("A4:2B:B0:11:22:33")
    assert not scanner.is_randomized(None)


@pytest.mark.parametrize("address", ["8.8.8.8", "100.64.0.1", "169.254.3.4"])
def test_only_private_networks_are_scanned(address):
    with pytest.raises(ValueError):
        scanner.subnet_for(address)


def test_scan(monkeypatch):
    monkeypatch.setattr(diagnostics, "get_local_ip", lambda: "192.168.1.5")
    monkeypatch.setattr(diagnostics, "get_default_gateway", lambda: "192.168.1.1")
    monkeypatch.setattr(diagnostics, "ping_host", lambda ip, count=4: {
        "reachable": ip == "192.168.1.1", "latency_ms": 2.0 if ip == "192.168.1.1" else None})
    monkeypatch.setattr(scanner, "read_arp_table", lambda: scanner.parse_arp(ARP_WINDOWS))
    monkeypatch.setattr(scanner, "_reverse_names", lambda addresses: {})
    response = web.app.test_client().post("/api/scan", json={})
    devices = response.get_json()["devices"]
    assert [(d["ip"], d["role"], d["answers_ping"]) for d in devices] == [
        ("192.168.1.1", "router", True),
        ("192.168.1.5", "this computer", True),
        ("192.168.1.9", "device", False),
    ]


def test_health_score():
    good = [stage("router"), stage("internet", latency_ms=20.0, jitter_ms=2.0)]
    lossy = [stage("router"), stage("internet", "degraded", latency_ms=200.0, packet_loss_pct=33.0)]
    assert diagnostics.health_score(good, "none") == 100
    assert 45 <= diagnostics.health_score(lossy, "degraded") < 65
    assert diagnostics.health_score([], "device") == 0
    assert diagnostics.health_score(good, "dns") == 40


def test_live_sample(monkeypatch):
    monkeypatch.setattr(diagnostics, "get_default_gateway", lambda: "192.168.1.1")
    monkeypatch.setattr(diagnostics, "ping_host", lambda host, count=4: {"latency_ms": 7.0})
    response = web.app.test_client().post("/api/live", json={})
    assert response.get_json() == {"router_ms": 7.0, "internet_ms": 7.0}
