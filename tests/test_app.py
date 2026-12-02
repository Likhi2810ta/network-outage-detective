"""API, input validation, history and CLI."""

import pytest

import app as web
import cli
import diagnostics
import history
import tools


def fake_result(verdict="none", latency=12.0):
    return {
        "os": "Test", "checked_at": "2026-01-01T00:00:00+00:00", "verdict_stage": verdict,
        "verdict_detail": "detail", "suggestions": [],
        "stages": [{"name": "internet", "label": "Internet (ISP)", "status": "ok",
                    "latency_ms": latency, "packet_loss_pct": 0.0}],
    }


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(diagnostics, "run_diagnosis", fake_result)
    return web.app.test_client()


@pytest.mark.parametrize("host", ["github.com", "1.1.1.1", "::1", "my_pc.local", "localhost"])
def test_valid_hosts(host):
    assert tools.validate_host(host) == host


@pytest.mark.parametrize("host", [
    "", "-t", "--help", "a b", "x;rm", "x&calc", "x|y", "http://x.com", "x\n-t", "fe80::1%x&y", None, 5,
])
def test_invalid_hosts(host):
    with pytest.raises(ValueError):
        tools.validate_host(host)


@pytest.mark.parametrize("port", ["0", "65536", "abc", None])
def test_invalid_ports(port):
    with pytest.raises(ValueError):
        tools.validate_port(port)


def test_parse_windows_dns():
    text = ("   DNS Servers . . . . . . . . . . . : 192.168.0.1\n"
            "                                       8.8.8.8\n"
            "   NetBIOS over Tcpip. . . . . . . . : Enabled\n")
    assert tools.parse_windows_dns(text) == ["192.168.0.1", "8.8.8.8"]


def test_diagnose_is_recorded(client):
    assert client.post("/api/diagnose", json={}).status_code == 200
    data = client.get("/api/history").get_json()
    assert data["summary"]["checks"] == 1
    assert data["runs"][0]["internet_ms"] == 12.0
    assert "2026-01-01" in client.get("/api/history.csv").get_data(as_text=True)
    client.post("/api/history/clear", json={})
    assert client.get("/api/history").get_json()["runs"] == []


def test_summary():
    for verdict in ["none", "dns", "degraded", "none"]:
        history.save(fake_result(verdict))
    summary = history.summarize(history.recent())
    assert (summary["outages"], summary["degraded"], summary["uptime_pct"]) == (1, 1, 75.0)


def test_cross_site_requests_are_rejected(client):
    assert client.post("/api/diagnose", data="x=1").status_code == 415
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 403


def test_tool_rejects_option_injection(client):
    response = client.post("/api/tools/ping", json={"host": "-t"})
    assert response.status_code == 400 and not response.get_json()["ok"]


def test_page_and_assets_load(client):
    for path in ["/", "/static/app.js", "/static/style.css"]:
        assert client.get(path).status_code == 200


@pytest.mark.parametrize("verdict,code", [("none", 0), ("degraded", 1), ("dns", 2)])
def test_cli_exit_codes(monkeypatch, capsys, verdict, code):
    monkeypatch.setattr(diagnostics, "run_diagnosis", lambda: fake_result(verdict))
    assert cli.main([]) == code
    assert "Internet (ISP)" in capsys.readouterr().out
