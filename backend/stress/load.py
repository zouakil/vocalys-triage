"""Busy department: arrivals at the kiosk while staff screens refresh as the real interface does.

  python -m stress.load [SECONDS=60] [ARRIVALS=50] [SCREENS=30] [EXISTING=0]

Like frontend/src/api.ts, each screen reloads on every "changed" message and never has two reloads running.
Pass marks: no error, no lost or duplicated patient, 95 % of patient lists under 1 second.
"""
import asyncio
import statistics
import subprocess
import sys
import time

import httpx
import psycopg
import websockets

from .stack import ADMIN, start

SECONDS, ARRIVALS, SCREENS, EXISTING = [int(a) for a in sys.argv[1:]] + [60, 50, 30, 0][len(sys.argv) - 1:]
PORT = 8115
BASE = f"http://127.0.0.1:{PORT}"
WHO = ["ioa", "dr.martin", "dr.benali", "ide", "as", "radio"]
PATH = {"ioa": "/api/visits", "dr.martin": "/api/visits", "dr.benali": "/api/visits", "ide": "/api/tasks", "as": "/api/tasks", "radio": "/api/board"}
times: dict[str, list[float]] = {}
errors: list[str] = []


async def timed(http, kind, method, path, **kw):
    t = time.perf_counter()
    try:
        r = await http.request(method, path, **kw)
        times.setdefault(kind, []).append(time.perf_counter() - t)
        if r.status_code >= 400:
            errors.append(f"{kind} {r.status_code}")
        return r
    except httpx.HTTPError as exc:
        errors.append(f"{kind} {type(exc).__name__}")


async def screen(http, i, tokens, stop):
    who = WHO[i % len(WHO)]
    changed = asyncio.Event()
    changed.set()

    async def listen():
        async with websockets.connect(f"ws://127.0.0.1:{PORT}/api/ws") as ws:
            await ws.send(tokens[who])
            async for _ in ws:
                changed.set()
    task = asyncio.create_task(listen())
    while not stop.is_set():
        try:
            await asyncio.wait_for(changed.wait(), 15)
        except asyncio.TimeoutError:
            pass
        changed.clear()
        await timed(http, PATH[who], "GET", PATH[who], headers={"Authorization": f"Bearer {tokens[who]}"})
    task.cancel()


def memory(pid):
    out = subprocess.run(["powershell", "-NoProfile", "-c",
                          f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid} or ParentProcessId={pid}' | Measure-Object WorkingSetSize -Sum).Sum/1MB"],
                         capture_output=True, text=True).stdout.strip().replace(",", ".")
    return round(float(out or 0))


async def main(proc):
    limits = httpx.Limits(max_connections=200, keepalive_expiry=3)
    async with httpx.AsyncClient(base_url=BASE, timeout=60, limits=limits) as http:
        tokens = {w: (await http.post("/api/login", json={"username": w, "password": "demo"})).json()["token"] for w in WHO}
        for _ in range(0, EXISTING, 20):
            await asyncio.gather(*[http.post("/api/intake", data={"text": "déjà présent [[delay=0]]"}) for _ in range(20)])
        errors.clear()
        before = memory(proc.pid)
        stop, tickets = asyncio.Event(), []
        screens = [asyncio.create_task(screen(http, i, tokens, stop)) for i in range(SCREENS)]
        begin = time.perf_counter()

        async def arrive(n):
            await asyncio.sleep(SECONDS * n / ARRIVALS)
            r = await timed(http, "arrival", "POST", "/api/intake", data={"text": f"patient {n}", "age": 40, "pain": 3})
            if r is not None and r.status_code == 201:
                tickets.append(r.json()["ticket"])
            if n % 10 == 0:
                await timed(http, "emergency", "POST", "/api/intake", data={"immediate": "true"})
            h = {"Authorization": f"Bearer {tokens['ioa']}"}
            rows = await timed(http, "nurse opens list", "GET", "/api/visits", headers=h)
            mine = next((v for v in rows.json() if v["ticket"] == tickets[-1]), None) if rows is not None and tickets else None
            if mine:
                await timed(http, "triage", "POST", f"/api/visits/{mine['id']}/triage", json={"priority": "2", "pathway": "doctor"}, headers=h)
        await asyncio.gather(*[arrive(n) for n in range(ARRIVALS)])
        await asyncio.sleep(max(0, SECONDS - (time.perf_counter() - begin)))
        db = ADMIN.rsplit("/", 1)[0] + "/s_load"
        with psycopg.connect(db) as c:
            conns = c.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = 's_load'").fetchone()[0]
            waiting = c.execute("SELECT count(*) FROM reports WHERE status IN ('pending', 'processing')").fetchone()[0]
            failed = c.execute("SELECT count(*) FROM reports WHERE status = 'failed' AND text <> ''").fetchone()[0]
            known = {r[0] for r in c.execute("SELECT ticket FROM visits")}
        stop.set()
        await asyncio.gather(*screens, return_exceptions=True)
    lost = len(set(tickets) - known) + len(tickets) - len(set(tickets))
    slow = 0.0
    for kind, t in sorted(times.items()):
        p95 = statistics.quantiles(t, n=20)[-1] if len(t) > 1 else t[0]
        slow = max(slow, p95 if kind in ("/api/visits", "nurse opens list") else 0)
        print(f"{kind:18} n={len(t):5}  median {statistics.median(t):6.2f}s  p95 {p95:6.2f}s  max {max(t):6.2f}s")
    print(f"tickets {len(tickets)}/{ARRIVALS} lost-or-duplicate {lost}  errors {({e: errors.count(e) for e in set(errors)})}")
    print(f"memory {before} -> {memory(proc.pid)} MB, database connections {conns - 1}, analyses waiting at the end {waiting}, failed {failed}")
    ok = not errors and not failed and not lost and len(tickets) == ARRIVALS and slow < 1
    print("PASS" if ok else "FAIL")
    return ok


if __name__ == "__main__":
    p = start("load", PORT)
    try:
        good = asyncio.run(main(p))
    finally:
        p.kill()
    sys.exit(not good)
