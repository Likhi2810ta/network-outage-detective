# Internet Outage Detective

Finds which link in the chain **device → router → DNS → internet** is broken.
It runs on the computer that has the problem, using the Python standard library
and the operating system's own network commands. Flask serves the web page.

## Run

    pip install -r requirements.txt
    python app.py          # then open http://127.0.0.1:5050

## Features

- **Dashboard:** health score, animated connection path and live latency graph
- **Devices:** lists what is on your local network (IP, name, MAC address)
- **Diagnose:** per-stage status, latency, jitter and packet loss, with a verdict and next steps
- **Speed test** and a summary of this computer's IP, gateway and DNS servers
- **Auto-refresh** with browser notifications when the verdict changes
- **History:** outage figures, latency chart, table and CSV export
- **Tools:** ping, DNS lookup, TCP port check, traceroute
- **Report download** as a text file
- **Light and dark themes**

## Command line

    python cli.py                 # one diagnosis
    python cli.py --speed         # include a speed test
    python cli.py --watch 60      # monitor every 60 seconds
    python cli.py --json          # machine-readable output

Exit code: `0` healthy, `1` degraded, `2` outage.

## How the verdict is decided

| Check | Method | Networking concept |
|---|---|---|
| Device | UDP socket "connect" to find the outgoing interface | IP addressing, routing |
| Router | Ping the default gateway | Default gateway, ICMP |
| DNS | Resolve two well-known names | DNS |
| Internet | Ping public IPs (TCP 443 if ping is blocked), then an HTTP request expecting 204 | ICMP, TCP handshake, HTTP, captive portals |

## Health score

Outages score 0 (device), 15 (router), 25 (internet) or 40 (DNS). A working connection starts
at 100 and loses points for latency, jitter and packet loss. It is a simple heuristic.

## Network scan

Pings every address in your `/24` subnet, then reads the ARP table (the IP to MAC mapping).
Only private address ranges are scanned. Scan only networks you own or may inspect.

## Limitations

- The scan assumes a `/24` subnet, and some sleeping devices may not appear.
- Ping and `ipconfig` output is parsed from English-language text.
- Diagnosis checks IPv4 only.
- Traceroute needs `tracert` (Windows) or `traceroute` (Linux/macOS) to be installed.
- "Healthy or degraded" is the share of checks without an outage, not measured clock time.

## Files

    app.py               web server and API
    cli.py               terminal interface
    diagnostics.py       the diagnosis engine
    live.py              latency samples for the dashboard
    scanner.py           local network scan
    tools.py             ping, DNS, port, traceroute, network info
    history.py           SQLite storage (data/history.db)
    templates/, static/  web page
    tests/               automated tests (no network needed)

## Tests

    pip install -r requirements-dev.txt
    python -m pytest
