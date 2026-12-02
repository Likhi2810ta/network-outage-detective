"""Verdict logic, with every network call faked."""

import pytest

import diagnostics as d

GATEWAY = "192.168.0.1"


def ping_result(reachable=True, loss=0.0, latency=10.0):
    return {
        "reachable": reachable, "latency_ms": latency if reachable else None,
        "jitter_ms": 1.0 if reachable else None, "packet_loss_pct": loss if reachable else 100.0,
        "raw_times": [], "raw_output": "",
    }


@pytest.fixture
def network(monkeypatch):
    """A healthy network; tests flip individual switches to break it."""
    state = {
        "local_ip": "192.168.0.5", "router": ping_result(), "public": ping_result(),
        "tcp": True, "dns": True, "http": True,
    }
    monkeypatch.setattr(d, "get_local_ip", lambda: state["local_ip"])
    monkeypatch.setattr(d, "get_default_gateway", lambda: GATEWAY)
    monkeypatch.setattr(d, "ping_host", lambda host, count=4: state["router" if host == GATEWAY else "public"])
    monkeypatch.setattr(d, "tcp_probe", lambda host, port=443: {
        "reachable": state["tcp"], "latency_ms": 20.0 if state["tcp"] else None})
    monkeypatch.setattr(d, "check_dns", lambda host: {"resolved": state["dns"], "time_ms": 5.0})
    monkeypatch.setattr(d, "check_http", lambda: (
        {"ok": True, "status": 204, "time_ms": 50.0} if state["http"] else {"ok": False, "error": "x"}))
    return state


def verdict():
    result = d.run_diagnosis()
    return result["verdict_stage"], {s["name"]: s["status"] for s in result["stages"]}


def test_healthy(network):
    assert verdict()[0] == "none"


def test_no_interface(network):
    network["local_ip"] = None
    assert verdict() == ("device", {"device": "fail"})


def test_router_down(network):
    network.update(router=ping_result(False), public=ping_result(False), tcp=False, dns=False, http=False)
    stage, statuses = verdict()
    assert stage == "router"
    assert statuses["internet"] == "skipped"


def test_router_ignoring_ping_is_not_blamed(network):
    network["router"] = ping_result(False)
    stage, statuses = verdict()
    assert stage == "none"
    assert statuses["router"] == "ok"


def test_blocked_ping_falls_back_to_tcp(network):
    network["public"] = ping_result(False)
    assert verdict()[0] == "none"


def test_isp_outage(network):
    network.update(public=ping_result(False), tcp=False, dns=False, http=False)
    assert verdict()[0] == "internet"


def test_dns_only_outage(network):
    network.update(dns=False, http=False)
    stage, statuses = verdict()
    assert stage == "dns"
    assert statuses["internet"] == "ok"


def test_captive_portal(network):
    network["http"] = False
    stage, statuses = verdict()
    assert stage == "internet"
    assert statuses["internet"] == "degraded"


@pytest.mark.parametrize("key,result", [
    ("router", ping_result(loss=25.0)),
    ("public", ping_result(loss=25.0)),
    ("public", ping_result(latency=300.0)),
])
def test_degraded(network, key, result):
    network[key] = result
    assert verdict()[0] == "degraded"


def test_ping_parsing_windows_output(monkeypatch):
    output = ("Reply from 1.1.1.1: bytes=32 time=10ms TTL=57\n"
              "Reply from 1.1.1.1: bytes=32 time<1ms TTL=57\n"
              "    Packets: Sent = 2, Received = 2, Lost = 0 (0% loss),")
    monkeypatch.setattr(d, "_run", lambda cmd, timeout=6.0: (0, output))
    result = d.ping_host("1.1.1.1", count=2)
    assert result["reachable"] and result["latency_ms"] == 5.5 and result["packet_loss_pct"] == 0
