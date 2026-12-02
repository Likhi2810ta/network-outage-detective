"""
history.py — remembers past diagnoses in a small local SQLite file, so you can
see when the connection dropped and show it to your ISP.
"""

from __future__ import annotations

import csv
import io
import os
import sqlite3
from contextlib import closing
from pathlib import Path

DB_PATH = Path(os.environ.get("OUTAGE_DB") or Path(__file__).with_name("data") / "history.db")
MAX_ROWS = 5000

COLUMNS = [
    "checked_at", "verdict", "detail",
    "router_ms", "dns_ms", "internet_ms", "packet_loss_pct",
]
OUTAGE_VERDICTS = ("device", "router", "dns", "internet")


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute(
        "CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY, checked_at TEXT NOT NULL, "
        "verdict TEXT NOT NULL, detail TEXT, router_ms REAL, dns_ms REAL, internet_ms REAL, "
        "packet_loss_pct REAL)"
    )
    return conn


def save(result: dict) -> None:
    """Store one run_diagnosis() result, trimming the oldest rows past MAX_ROWS."""
    stages = {stage["name"]: stage for stage in result["stages"]}

    def get(name: str, key: str):
        return stages.get(name, {}).get(key)

    row = (
        result["checked_at"], result["verdict_stage"], result["verdict_detail"],
        get("router", "latency_ms"), get("dns", "latency_ms"), get("internet", "latency_ms"),
        get("internet", "packet_loss_pct"),
    )
    with closing(_connect()) as conn, conn:
        conn.execute(f"INSERT INTO runs ({', '.join(COLUMNS)}) VALUES (?,?,?,?,?,?,?)", row)
        conn.execute("DELETE FROM runs WHERE id <= (SELECT MAX(id) FROM runs) - ?", (MAX_ROWS,))


def recent(limit: int = 100) -> list[dict]:
    """The newest `limit` runs, returned oldest first."""
    with closing(_connect()) as conn:
        rows = conn.execute(
            f"SELECT {', '.join(COLUMNS)} FROM runs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(row) for row in reversed(rows)]


def summarize(runs: list[dict]) -> dict:
    """
    Headline numbers for a list of runs. `uptime_pct` is the share of checks
    that were not outages (checks, not clock time).
    """
    total = len(runs)
    outages = sum(run["verdict"] in OUTAGE_VERDICTS for run in runs)
    latencies = [run["internet_ms"] for run in runs if run["internet_ms"] is not None]
    return {
        "checks": total,
        "outages": outages,
        "degraded": sum(run["verdict"] == "degraded" for run in runs),
        "uptime_pct": round(100 * (total - outages) / total, 1) if total else None,
        "avg_internet_ms": round(sum(latencies) / len(latencies), 1) if latencies else None,
    }


def to_csv() -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(recent(MAX_ROWS))
    return out.getvalue()


def clear() -> None:
    with closing(_connect()) as conn, conn:
        conn.execute("DELETE FROM runs")
