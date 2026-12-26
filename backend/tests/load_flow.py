"""Two local Uvicorn workers, a disposable SQLite file and synthetic data only.

From backend, run python -m tests.load_flow. The stress test deliberately removes
think time and skips the pre-trade tasks, which are covered by test_flow.py.
"""
import asyncio
import csv
import io
import os
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

import httpx


def add_export_fixture(file: Path, people: list[dict]):
    """Extend 100 completed rounds to 1,000 participants with 2 rounds each."""
    with sqlite3.connect(file) as db:
        db.executemany(
            "INSERT INTO participants (id, experiment_id, session_token, current_step) VALUES(?,?,?,?)",
            [(str(i), people[0]["experiment_id"], str(i), "completed") for i in range(100, 1000)],
        )
        extra = [(f"{i}.{rnd}", str(i), rnd) for i in range(100, 1000) for rnd in (1, 2)]
        extra.extend((f"{i}.2", person["participant_id"], 2) for i, person in enumerate(people))
        db.executemany(
            """INSERT INTO trading_sessions
            (id, participant_id, round_num, current_period, total_periods, observation_periods, status, initial_cash)
            VALUES(?,?,?,22,22,2,'completed',100000)""", extra,
        )
        db.executemany(
            """INSERT INTO trade_actions
            (id,trading_session_id,period,stock_symbol,action,quantity,price,total_amount)
            VALUES(?,?,?,'A','hold',0,100,0)""",
            ((f"{sid}.{j}", sid, j) for sid, _, _ in extra for j in range(22)),
        )


async def workload(url: str, file: Path):
    async with httpx.AsyncClient(base_url=url, timeout=30, trust_env=False) as client:
        async def post(path, data, token=None):
            headers = {"Authorization": "Bearer " + token} if token else {}
            response = await client.post(path, json=data, headers=headers)
            response.raise_for_status()
            return response.json()

        for _ in range(100):
            try:
                if (await client.get("health")).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.1)
        else:
            raise RuntimeError("Local API did not become ready")

        people = await asyncio.gather(*(post("auth/join", {"experiment_code": "DEMO2026"}) for _ in range(100)))
        counts = Counter(p["group"] for p in people)
        print("Group sizes", counts)
        assert sorted(counts.values()) == [25] * 4
        with sqlite3.connect(file) as db:
            db.execute("UPDATE participants SET current_step='personality_feedback'")

        async def run_round(person):
            token = person["token"]
            state = await post("trading/start", {"round_num": 1}, token)
            sid = state["session_id"]
            for i in range(22):
                action = dict(session_id=sid, period=i, stock_symbol="A",
                              action="buy" if i == 2 else "hold", quantity=100 if i == 2 else 0)
                result = await post("trading/action", action, token)
                assert result["new_period"] == i + 1
            settlement = await post("trading/complete", {"session_id": sid}, token)
            assert settlement["final_portfolio_value"] == 96094

        start = time.perf_counter()
        await asyncio.gather(*(run_round(person) for person in people))
        print("100 concurrent rounds in seconds", round(time.perf_counter() - start, 2))
        with sqlite3.connect(file) as db:
            assert db.execute("SELECT count(*) FROM trade_actions").fetchone() == (2200,)
            assert db.execute("SELECT count(*) FROM portfolio_snapshots").fetchone() == (2300,)
            assert db.execute("SELECT count(*) FROM trading_sessions WHERE status='completed'").fetchone() == (100,)

        add_export_fixture(file, people)
        admin = await post("auth/admin/login", dict(username="admin", password="admin123"))
        timings = []
        for _ in range(3):
            start = time.perf_counter()
            response = await client.get(f"admin/experiments/{people[0]['experiment_id']}/export/trades",
                                        headers={"Authorization": "Bearer " + admin["token"]})
            response.raise_for_status()
            timings.append(time.perf_counter() - start)
            rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
            assert len(rows) == 44001
            assert len({(row[0], row[3], row[4]) for row in rows[1:]}) == 44000
        print("44,000 rows exported, median seconds", round(statistics.median(timings), 3))


def main():
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as sock:
        file = Path(tmp) / "load.db"
        env = dict(os.environ, DATABASE_URL=f"sqlite+aiosqlite:///{file}", SECRET_KEY="local-only")
        subprocess.run([sys.executable, "-m", "app.seed"], env=env, check=True)
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}/api/"
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--fd", str(sock.fileno()),
             "--workers", "2", "--log-level", "warning"], pass_fds=(sock.fileno(),), env=env,
        )
        try:
            asyncio.run(workload(url, file))
        finally:
            process.terminate()
            process.wait(timeout=15)


if __name__ == "__main__":
    main()
