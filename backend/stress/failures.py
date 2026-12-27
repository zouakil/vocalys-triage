"""Failure tests: can a patient, an order or a result be lost, stuck or silently mis-shown when something breaks?

  python -m stress.failures                       every group (several minutes)
  python -m stress.failures crash db              only these groups (see GROUPS at the end)
  python -m stress.failures fhir --port 8113      second copy, to run two groups at the same time

FAIL means the application did not do what a hospital would expect; the line gives the measured evidence.
"""
import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import wave
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import psycopg

from stress import stack

sys.stdout.reconfigure(encoding="utf-8")
PORT = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 8112
SECOND = PORT != 8112
NAME = "failures2" if SECOND else "failures"
FHIR_PORT = 8123 if SECOND else 8120
BASE, DB = f"http://127.0.0.1:{PORT}", f"s_{NAME}"
DSN = f"postgresql://stress:stress@127.0.0.1:5545/{DB}"
DATA = Path(tempfile.gettempdir()) / "triage_stress" / NAME
AUDIO = DATA / "audio"
http, tokens, results = httpx.Client(base_url=BASE, timeout=60), {}, []


def __getattr__(name):
    """`uvicorn stress.failures:faulty` = the fake application plus one fault chosen by FAULT."""
    if name != "faulty":
        raise AttributeError(name)
    from stress import fake_app
    from app import ai
    if os.getenv("FAULT") == "no_agy":
        os.environ["AGY_PATH"] = "C:/missing/agy.exe"
    if os.getenv("FAULT") == "grandchild":  # an LLM command that starts a helper process sharing its output
        real, limited = ai.run_limited, fake_app.real_run_limited
        code = ("import subprocess,sys,time;"
                "subprocess.Popen([sys.executable,'-I','-c','import time;time.sleep(45)']);time.sleep(45)")
        ai.run_limited = lambda cmd, cwd, seconds: (limited([sys._base_executable, "-I", "-c", code], cwd, seconds)
                                                    if "[[tree]]" in str(cmd) else real(cmd, cwd, seconds))
    return fake_app.app


# ---------- helpers ----------

def check(name, ok, evidence=""):
    results.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'}  {name}: {evidence}", flush=True)
    return ok


def app(fresh=True, fault=None, **env):
    assert not listening(), f"port {PORT} is already used"
    if fresh:
        shutil.rmtree(AUDIO, ignore_errors=True)
    if fault:
        full = stack.environment(NAME, fresh, FAULT=fault, **env)
        log = open(DATA / "server.log", "a", encoding="utf-8")
        p = subprocess.Popen([sys.executable, "-m", "uvicorn", "stress.failures:faulty", "--port", str(PORT)],
                             cwd=stack.BACKEND, env=full, stdout=log, stderr=log)
        until(lambda: httpx.get(f"{BASE}/api/health", timeout=2).is_success, 60)
    else:
        p = stack.start(NAME, PORT, fresh=fresh, **env)
    if fresh:
        tokens.clear()
    return p


def stop(p):
    p.kill()
    p.wait(10)
    until(lambda: not listening(), 10, 0.05)  # the real server is a child of the venv launcher and ends just after it
    assert not listening(), "old copy still running"


def listening():
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", PORT)) == 0


def until(fn, timeout=30, step=0.15):
    end = time.time() + timeout
    while time.time() < end:
        try:
            got = fn()
            if got:
                return got
        except (httpx.HTTPError, psycopg.Error):
            pass
        time.sleep(step)
    return None


def call(who, method, path, client=None, **kw):
    client = client or http
    if who and who not in tokens:
        tokens[who] = client.post("/api/login", json={"username": who, "password": "demo"}).json()["token"]
    return client.request(method, "/api" + path, headers={"Authorization": f"Bearer {tokens[who]}"} if who else {}, **kw)


def post(who, path, **body):
    return call(who, "POST", path, json=body)


def intake(text="", audio=None, client=None, **form):
    files = {"audio": ("a.wav", audio)} if audio is not None else None
    return (client or http).post("/api/intake", data={"text": text, "age": 40, "sex": "M"} | form, files=files)


def sql(query, *args):
    with psycopg.connect(DSN, autocommit=True) as c:
        cur = c.execute(query, args)
        return cur.fetchall() if cur.description else None


def visit_id(ticket):
    return sql("SELECT id FROM visits WHERE ticket = %s", ticket)[0][0]


def report(ticket):
    row = sql("SELECT r.status, r.error, r.id FROM reports r JOIN visits v ON v.id = r.visit_id WHERE v.ticket = %s", ticket)
    return row[0] if row else (None, None, None)


def new(text="", **form):
    r = intake(text, **form)
    assert r.status_code == 201, r.text
    t = r.json()["ticket"]
    return t, visit_id(t)


def order(vid, site="cheville", **kw):
    r = post("dr.martin", f"/visits/{vid}/orders", modality="XR", body_site=site, reason="Contrôle", **kw)
    assert r.status_code == 200, r.text
    return next(o["id"] for o in r.json()["orders"] if o["body_site"] == site)


def health():
    return http.get("/api/health").json()["fhir"]


def tone(seconds=1.5):
    out = BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        w.writeframes(b"\x00\x10\x00\xf0" * int(8000 * seconds))
    return out.getvalue()


def cut_database():
    with psycopg.connect(stack.ADMIN, autocommit=True) as c:
        c.execute(f"ALTER DATABASE {DB} ALLOW_CONNECTIONS false")
        c.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s", (DB,))


def restore_database():
    with psycopg.connect(stack.ADMIN, autocommit=True) as c:
        c.execute(f"ALTER DATABASE {DB} ALLOW_CONNECTIONS true")


class Fhir:
    """A small FHIR server in memory, or a proxy to the real test server, with faults.

    rule(method, path, body) returns None (normal), a status code, "hang" (no answer), "drop" (not applied, connection
    closed) or "lost" (applied, but the answer never arrives)."""

    def __init__(self, real=False):
        self.port, self.real, self.rule = FHIR_PORT, real, lambda *a: None
        self.store, self.log, self.lock, self.clock = {}, [], threading.Lock(), 0
        self.upstream = httpx.Client(base_url=stack.FHIR, timeout=30, headers={"Content-Type": "application/fhir+json", "Cache-Control": "no-cache"})
        self.server = None
        self.up()

    url = property(lambda self: f"http://127.0.0.1:{self.port}/fhir")

    def up(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def serve(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                body = json.loads(raw) if raw else None
                path = self.path.split("/fhir/", 1)[-1]
                rule = outer.rule(self.command, path, body)
                if rule == "hang":
                    time.sleep(40)
                if rule in ("hang", "drop"):
                    self.close_connection = True
                    return
                if isinstance(rule, int):
                    status, out = rule, {"resourceType": "OperationOutcome", "issue": [{"severity": "error", "diagnostics": "simulated"}]}
                else:
                    status, out = outer.handle(self.command, path, body, self.headers.get("If-Match"))
                outer.log.append((time.time(), self.command, path, status, (body or {}).get("status")))
                if rule == "lost":
                    self.close_connection = True
                    return
                data = json.dumps(out).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/fhir+json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_PUT = serve

        ThreadingHTTPServer.allow_reuse_address = False
        self.server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        self.server.daemon_threads = True
        self.server.handle_error = lambda *a: None
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def down(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    def handle(self, method, path, body, match):
        if self.real:
            r = self.upstream.request(method, path, json=body, headers={"If-Match": match} if match else {})
            return r.status_code, r.json() if r.content else {}
        with self.lock:
            if method == "PUT":
                old = self.store.get(path)
                version = int(old["meta"]["versionId"]) if old else 0
                if match and match != f'W/"{version}"':
                    return 412, {}
                for key in ("bodySite", "reasonCode"):  # like HAPI, which drops blank texts
                    if body.get(key) and not body[key][0]["text"].strip():
                        body = {k: x for k, x in body.items() if k != key}
                self.clock += 1
                self.store[path] = body | {"meta": {"versionId": str(version + 1), "clock": self.clock}}
                return 200, self.store[path]
            if path.startswith("Task?"):  # like HAPI: newest first, _count tasks per page, plus the included resources
                args = parse_qs(urlparse(path).query)
                count, wanted = int(args["_count"][0]), args["status"][0].split(",") if "status" in args else None
                tasks = sorted((r for k, r in self.store.items() if k.startswith("Task/") and (not wanted or r["status"] in wanted)), key=lambda r: -r["meta"]["clock"])[:count]
                refs = {t[k]["reference"] for t in tasks for k in ("focus", "for")}
                return 200, {"resourceType": "Bundle", "entry": [{"resource": r} for r in tasks + [self.store[x] for x in refs if x in self.store]]}
            return (200, self.store[path]) if path in self.store else (404, {})


# ---------- 1. crash ----------

def crash():
    p = app()
    try:
        tickets = [new(f"patient {i} [[delay=3]]")[0] for i in range(4)]
        until(lambda: report(tickets[0])[0] == "processing", 15)
        tickets.append(intake("", audio=tone()).json()["ticket"])
        tickets.append(intake("dernier").json()["ticket"])
        stop(p)  # one analysis is running, one ticket has just been acknowledged
        # Kill in the middle of an intake with audio, after the file is written and before the commit.
        p = app(fresh=False)
        files = set(AUDIO.glob("*.raw"))
        lock = psycopg.connect(DSN)
        lock.execute("LOCK TABLE audit IN ACCESS EXCLUSIVE MODE")
        with ThreadPoolExecutor(1) as pool:
            f = pool.submit(lambda: intake("", audio=tone(), client=httpx.Client(base_url=BASE, timeout=60)))
            orphan = until(lambda: set(AUDIO.glob("*.raw")) - files, 10)
            stop(p)
            failed = isinstance(f.exception(20), httpx.HTTPError)
        lock.close()
        p = app(fresh=False)
        done = until(lambda: all(report(t)[0] == "done" for t in tickets), 60)
        check("1 killed during analysis and after intake, every ticket is analysed", done, {t: report(t)[0] for t in tickets})
        n = sql("SELECT count(*) FROM visits")[0][0]
        check("1 killed during intake: no ticket given and no half visit", failed and n == len(tickets), f"client error {failed}, visits {n}/{len(tickets)}")
        known = {r[0] for r in sql("SELECT audio FROM reports WHERE audio IS NOT NULL")}
        left = [x.name for x in AUDIO.glob("*.raw") if x.name not in known]
        check("5 interrupted intake leaves no recording without a visit", not left, f"{len(left)} orphan voice file(s) after restart, seen during intake: {len(orphan or [])}")
    finally:
        stop(p)


# ---------- 2. database ----------

def db():
    p = app()
    try:
        call("ioa", "GET", "/me"), call("dr.martin", "GET", "/me")
        ready, ready_id = new("patient à trier")
        until(lambda: report(ready)[0] == "done", 20)
        victim, vid = new("douleur thoracique [[level=2]] [[delay=4]]")
        until(lambda: report(victim)[0] == "processing", 10)
        cut_database()
        start = time.time()
        t0 = time.time(); a = intake("pendant la coupure"); ta = time.time() - t0
        t0 = time.time(); b = post("ioa", f"/visits/{ready_id}/triage", priority="3A", pathway="doctor"); tb = time.time() - t0
        time.sleep(max(0, 10 - (time.time() - start)))
        restore_database()
        t0 = time.time()
        back = until(lambda: intake("après la coupure").status_code == 201, 30)
        check("2 client gets an error during the cut, never a false success", a.status_code >= 500 and b.status_code >= 500,
              f"intake {a.status_code} in {ta:.1f}s {a.text[:40]!r}, triage {b.status_code} in {tb:.1f}s")
        check("2 application recovers by itself", back, f"intake works {time.time() - t0:.1f}s after the database is back")
        check("2 triage refused during the cut was not half saved", sql("SELECT priority FROM visits WHERE id = %s", ready_id)[0][0] is None)
        later = new("contrôle")[0]
        alive = until(lambda: report(later)[0] == "done", 30)
        fhir_alive = until(lambda: health()["waiting"] == 0 and health()["online"], 40)
        check("2 background threads survive", alive and fhir_alive, f"new report {report(later)[0]}, fhir {health()}")
        time.sleep(20)
        row = report(victim)
        retry = post("ioa", f"/reports/{row[2]}/analyse")
        shown = next(v for v in call("ioa", "GET", "/visits").json() if v["ticket"] == victim)
        check("2 analysis finishing during the cut is saved, failed or retried", row[0] in ("done", "failed"),
              f"report still {row[0]!r} more than 20 s after recovery, manual retry gives {retry.status_code} {retry.json().get('detail')}, "
              f"list shows ai={shown['ai']} proposed={shown['proposed']}")
    finally:
        restore_database()
        stop(p)


# ---------- 3. FHIR ----------

def fhir():
    f = Fhir()
    p = app(FHIR_URL=f.url)
    try:
        call("ioa", "GET", "/me"), call("dr.martin", "GET", "/me")
        for mode in ("refused", "hang", 500, 429):
            f.down() if mode == "refused" else setattr(f, "rule", lambda *a, m=mode: m)
            time.sleep(2.5)
            times = []
            for i in range(5):
                t0 = time.time(); t, vid = new("cas", immediate=True); times.append(time.time() - t0)
                t0 = time.time(); r = post("ioa", f"/visits/{vid}/triage", priority="1", pathway="resus"); times.append(time.time() - t0)
                assert r.status_code == 200, r.text
            seen = health()
            if mode == "refused":
                f.up()
            f.rule = lambda *a: None
            ok = until(lambda: health()["waiting"] == 0, 45)
            enc = f.store.get(f"Encounter/{vid}", {})
            check(f"3 FHIR {mode}: care stays fast, everything arrives after", max(times) < 2 and ok and enc.get("status") == "triaged",
                  f"slowest request {max(times):.2f}s, during: {seen}, after: {health()}, last encounter {enc.get('status')}")
        # Order of arrival
        rows = [r[0] for r in sql("SELECT path FROM outbox WHERE sent_at IS NOT NULL ORDER BY id")]
        got = [x[2] for x in f.log if x[1] == "PUT" and x[3] == 200]
        check("3 messages arrive in the order they were written", got == rows, f"{len(got)} received, {len(rows)} written")
    finally:
        stop(p)
        f.down()


def rejected():
    f = Fhir()
    p = app(FHIR_URL=f.url)
    try:
        # A short wrong answer (server restarting behind a proxy, expired credential) that ends after a few seconds.
        for code in (404, 401, 400):
            _, vid = new("", immediate=True)
            until(lambda: health()["waiting"] == 0)
            f.rule = lambda m, path, b, c=code: c if m == "PUT" else None
            oid = order(vid, urgent=True)
            delivery = lambda: call("ioa", "GET", f"/visits/{vid}").json()["orders"][0]["delivery"]
            told = until(lambda: delivery() == ("rejected" if code == 400 else "late"), 15)
            f.rule = lambda *a: None
            if code == 400:  # a refused content is never retried alone: staff see it and send it again
                until(lambda: health()["waiting"] == 0, 15)
                assert post("ioa", f"/orders/{oid}/resend").status_code == 200
            until(lambda: f"Task/{oid}" in f.store and delivery() is None, 40)
            wl = call("radio", "GET", "/ris/worklist").json()
            mine = call("dr.martin", "GET", f"/visits/{vid}").json()
            again = post("dr.martin", f"/visits/{vid}/orders", modality="XR", body_site="cheville", reason="Contrôle")
            check(f"3 imaging order survives a short FHIR {code}", any(w["id"] == oid for w in wl),
                  f"after recovery doctor sees {mine['orders'][0]['status']!r}, "
                  f"ordering again gives {again.status_code}, health {health()}")
            check(f"3 the record says radiology has not got it ({code})", told, "during the fault")
        # One message the server always answers with 500: everything behind it waits.
        f.log.clear()
        _, bad = new("", immediate=True)
        f.rule = lambda m, path, b: 500 if path == f"Patient/{bad}" else None
        _, good = new("", immediate=True)
        oid = order(good, urgent=True)
        time.sleep(25)
        check("3 one message always answered 500 does not block other patients", f"Task/{oid}" in f.store,
              f"after 25 s the urgent order of another patient is not delivered, {health()}, {len(f.log)} tries")
        f.rule = lambda *a: None
        until(lambda: f"Task/{oid}" in f.store, 20)
    finally:
        stop(p)
        f.down()


def drain():
    f = Fhir(real=True)
    p = app(FHIR_URL=f.url)
    try:
        f.down()
        call("dr.martin", "GET", "/me")
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(lambda i: intake("", immediate=True), range(250)))
        vid = sql("SELECT id FROM visits LIMIT 1")[0][0]
        oid = order(vid, urgent=True)
        n = health()["waiting"]
        f.up()
        t0 = time.time()
        ok = until(lambda: health()["waiting"] == 0 and health()["online"], 170, 0.5)
        took = time.time() - t0
        check("3 backlog drains", ok and took < 120, f"{n} messages in {took:.0f}s ({n / took:.0f}/s), rejected {health()['rejected']}; an urgent order queued last waits all of it")
        got = [x[2] for x in f.log if x[1] == "PUT" and x[3] in (200, 201)]
        rows = [r[0] for r in sql("SELECT path FROM outbox ORDER BY id")]
        check("3 backlog arrives in order", got == rows, f"{len(got)}/{len(rows)}")
    finally:
        stop(p)
        f.down()


def content():
    """Texts the API accepts, sent to the real FHIR server."""
    p = app()
    try:
        cases = {"control char": ("a\x07b", "x\x01y\x1f"), "emoji": ("🦶" * 80, "🚑" * 500),
                 "long": ("x" * 80, "é" * 500), "html": ("<b>&", "<script>x</script>"), "newline": ("a\n\r\tb", "l1\nl2\u2028l3")}
        ids = {}
        for k, (site, reason) in cases.items():
            r = intake("", immediate=True, name=site[:60] )
            vid = visit_id(r.json()["ticket"])
            r = post("dr.martin", f"/visits/{vid}/orders", modality="XR", body_site=site, reason=reason)
            ids[k] = (r.status_code, vid)
        until(lambda: health()["waiting"] == 0, 40)
        bad = sql("SELECT path, left(error, 300) FROM outbox WHERE error IS NOT NULL")
        check("3 every text accepted by the forms is accepted by FHIR", not bad and health()["waiting"] == 0,
              f"{ {k: v[0] for k, v in ids.items()} }, rejected {bad[:4]}, {health()}")
        wl = call("radio", "GET", "/ris/worklist")
        seen = {w["id"] for w in wl.json()} if wl.status_code == 200 else set()
        mine = {r[0]: r[1] for r in sql("SELECT id, body_site FROM imaging_orders")}
        check("7 radiology worklist still opens with these orders", wl.status_code == 200 and set(mine) <= seen,
              f"HTTP {wl.status_code} {wl.text[:80]!r}, missing {[s[:10] for i, s in mine.items() if i not in seen]}")
    finally:
        stop(p)


def blank():
    """The browser form refuses blanks, the API does not. In the fake FHIR because one such order breaks every worklist."""
    f = Fhir()
    p = app(FHIR_URL=f.url)
    try:
        _, vid = new("", immediate=True)
        order(vid, "poignet", urgent=True)
        until(lambda: health()["waiting"] == 0, 20)
        before = call("radio", "GET", "/ris/worklist")
        r = post("ioa", f"/visits/{vid}/orders", modality="XR", body_site="  ", reason="   ")
        until(lambda: health()["waiting"] == 0, 20)
        after = call("radio", "GET", "/ris/worklist")
        check("7 one blank order does not close radiology's worklist", after.status_code == 200,
              f"blank order accepted with {r.status_code}, worklist {before.status_code} before, {after.status_code} after, for all patients")
    finally:
        stop(p)
        f.down()


def worklist():
    f = Fhir()
    p = app(FHIR_URL=f.url)
    try:
        _, vid = new("", immediate=True)
        oid = order(vid, "première demande urgente", urgent=True)
        others = [new("", immediate=True)[1] for _ in range(20)]
        for i in range(100):
            order(others[i % 20], f"site {i}")
        until(lambda: health()["waiting"] == 0, 60)
        for k, r in list(f.store.items()):  # radiology has already finished all the newer ones
            if k.startswith("Task/") and k != f"Task/{oid}":
                r["status"] = "completed"
        wl = call("radio", "GET", "/ris/worklist").json()
        check("7 the oldest waiting order stays on the radiology worklist", any(w["id"] == oid for w in wl),
              f"{len(wl)} rows returned, all completed: {all(w['status'] == 'completed' for w in wl)}, the only waiting urgent order is missing")
    finally:
        stop(p)
        f.down()


# ---------- 4. LLM ----------

def llm():
    p = app(AGY_TIMEOUT_SECONDS="3")
    try:
        for mark in ("[[fail]]", "[[garbage]]", "[[nolevel]]", "[[delay=60]]"):
            t0 = time.time()
            t, vid = new("douleur " + mark)
            until(lambda: report(t)[0] == "failed", 40)
            took = time.time() - t0
            v = call("ioa", "GET", f"/visits/{vid}").json()
            check(f"4 {mark} ends as failed and asks for manual triage", v["ai"] == "failed" and v["needs_review"],
                  f"{took:.1f}s, error {v['reports'][0]['error'][:60]!r}")
        rid = v["reports"][0]["id"]
        r = post("ioa", f"/reports/{rid}/analyse", text="texte corrigé")
        check("4 manual retry works after a failure", until(lambda: report(t)[0] == "done", 20), r.status_code)
    finally:
        stop(p)
    p = app(fault="no_agy")
    try:
        t, vid = new("douleur")
        until(lambda: report(t)[0] == "failed", 20)
        check("4 missing executable ends as failed", report(t)[0] == "failed", report(t)[1])
    finally:
        stop(p)


def tree():
    p = app(fault="grandchild", AGY_TIMEOUT_SECONDS="3")
    try:
        t0 = time.time()
        t, _ = new("[[tree]]")
        after, _ = new("patient suivant")
        until(lambda: report(t)[0] == "failed", 90)
        took = time.time() - t0
        assert took > 15, f"the time limit was not reached: {report(t)[1]}"
        check("4 the timeout also holds when the LLM command starts a helper process", took < 22, f"limit is 3+15 s, the only worker was held {took:.0f}s (helper lives 45 s)")
    finally:
        stop(p)


def queue():
    p = app()
    try:
        call("ioa", "GET", "/me")
        for i in range(10):
            new(f"ordinaire {i} [[delay=4]]")
        time.sleep(1.5)
        t0 = time.time()
        quiet, qid = new("je ne sens plus mon bras gauche [[level=1]]")
        alert, aid = new("malaise [[level=1]]", immediate=True)
        rows = call("ioa", "GET", "/visits").json()
        place = [v["ticket"] for v in rows].index(quiet) + 1
        until(lambda: report(alert)[0] == "done", 60); ta = time.time() - t0
        until(lambda: report(quiet)[0] == "done", 90); tq = time.time() - t0
        check("4 emergency button is analysed next", ta < 10, f"{ta:.1f}s behind 10 analyses of 4 s; level 1 shown at once")
        check("4 serious text without the button is not kept behind ordinary cases", tq < 15,
              f"{tq:.1f}s behind 10 analyses of 4 s, then level {sql('SELECT proposed FROM visits WHERE id=%s', qid)[0][0]}; meanwhile row {place} of {len(rows)} in the list")
    finally:
        stop(p)


# ---------- 5. audio ----------

def audio():
    p = app()
    try:
        t = intake("", audio=b"not audio at all" * 500).json()["ticket"]
        t2 = intake("ma transcription", audio=b"junk" * 500, transcribed=True).json()["ticket"]
        until(lambda: report(t)[0] == "failed" and report(t2)[0] == "done", 25)
        check("5 corrupt audio: failed and visible, or analysed from the text", report(t)[0] == "failed" and report(t2)[0] == "done", (report(t)[:2], report(t2)[0]))
        new("occupe [[delay=4]]")
        time.sleep(1.2)
        t = intake("", audio=tone()).json()["ticket"]
        (AUDIO / f"{report(t)[2]}.raw").unlink()
        until(lambda: report(t)[0] == "failed", 25)
        check("5 recording deleted before analysis: failed and visible", report(t)[0] == "failed", report(t)[1])
        shutil.rmtree(AUDIO)
        before = sql("SELECT count(*) FROM visits")[0][0]
        a = intake("douleur thoracique", audio=tone(), transcribed=True)
        b = intake("", audio=tone(), immediate=True)
        after = sql("SELECT count(*) FROM visits")[0][0]
        check("5 audio folder missing: the patient is still registered", after == before + 2,
              f"text+audio {a.status_code}, emergency button+audio {b.status_code}, visits created {after - before}/2, text only {intake('texte').status_code}")
        if AUDIO.is_dir():  # the app created it again, which is what it should do
            shutil.rmtree(AUDIO)
        AUDIO.write_text("not a folder")
        c = intake("douleur", audio=tone(), transcribed=True)
        check("5 audio folder not writable: the patient is still registered", c.status_code == 201, c.status_code)
        AUDIO.unlink()
    finally:
        stop(p)
        if AUDIO.is_file():
            AUDIO.unlink()
    empty = DATA / "no_assets"
    empty.mkdir(exist_ok=True)
    p = app(ASSETS_DIR=str(empty))
    try:
        t = intake("", audio=tone()).json()["ticket"]
        t2 = intake("ma transcription", audio=tone(), transcribed=True).json()["ticket"]
        until(lambda: report(t)[0] == "failed" and report(t2)[0] == "done", 25)
        check("5 ffmpeg missing: failed and visible, or analysed from the text", report(t)[0] == "failed" and report(t2)[0] == "done", (report(t)[:2], report(t2)[0]))
    finally:
        stop(p)


# ---------- 6. WebSocket ----------

def ws():
    from websockets.sync.client import connect
    url = BASE.replace("http", "ws") + "/api/ws"
    p = app()
    try:
        call("ioa", "GET", "/me")
        raw = socket.socket()
        raw.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024)
        raw.connect(("127.0.0.1", PORT))
        raw.sendall(f"GET /api/ws HTTP/1.1\r\nHost: 127.0.0.1:{PORT}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n"
                    f"Sec-WebSocket-Key: {base64.b64encode(os.urandom(16)).decode()}\r\n\r\n".encode())
        time.sleep(0.5)
        tok = tokens["ioa"].encode()
        raw.sendall(bytes([0x81, 0x80 | len(tok), 0, 0, 0, 0]) + tok)  # text frame, zero mask; then never read again
        time.sleep(0.5)
        with connect(url) as c:
            c.send(tokens["ioa"])
            time.sleep(0.5)
            with ThreadPoolExecutor(8) as pool:
                list(pool.map(lambda i: intake("", immediate=True), range(300)))
            got, end = 0, time.time() + 5
            try:
                while time.time() < end:
                    c.recv(timeout=2); got += 1
            except TimeoutError:
                pass
            t0 = time.time(); intake("", immediate=True); c.recv(timeout=10); lag = time.time() - t0
        check("6 a client that never reads does not delay the others", got >= 1 and lag < 1, f"{got} grouped messages received for 300 intakes (at most one every 0.3 s), next one after {lag * 1000:.0f} ms")
        raw.close()
        stop(p)
        p = app(fresh=False)
        with connect(url) as c:
            c.send(tokens["ioa"])
            time.sleep(0.5)
            intake("", immediate=True)
            check("6 same session receives updates after a restart", c.recv(timeout=10) == "changed", "changed")
    finally:
        stop(p)


# ---------- 7. radiology ----------

def ris():
    f = Fhir()
    p = app(FHIR_URL=f.url)
    slot = datetime.now(timezone.utc).isoformat()

    def ready(site):
        _, vid = new("", immediate=True)
        oid = order(vid, site)
        until(lambda: f"Task/{oid}" in f.store, 20)
        assert post("radio", f"/ris/{oid}/schedule", slot=slot, room="R1").status_code == 200
        assert post("radio", f"/ris/{oid}/start").status_code == 200
        return vid, oid

    def seen(vid):
        o = call("dr.martin", "GET", f"/visits/{vid}").json()["orders"][0]
        return o["status"], o["result"]

    try:
        call("ioa", "GET", "/me")
        for how in (500, "drop", "lost"):
            f.rule = lambda *a: None
            vid, oid = ready(f"site {how}")
            f.rule = lambda m, path, b, h=how, o=oid: h if m == "PUT" and path == f"Task/{o}" and b["status"] == "completed" else None
            a = post("radio", f"/ris/{oid}/report", conclusion="Fracture")
            time.sleep(4)
            half = seen(vid)
            f.rule = lambda *a: None
            b = post("radio", f"/ris/{oid}/report", conclusion="Fracture")
            ok = until(lambda: seen(vid) == ("completed", "Fracture"), 15)
            check(f"7 report interrupted before the Task update ({how}): retry works", ok and a.status_code == 503 and (half[0] != "completed" or half[1]),
                  f"first {a.status_code}, meanwhile {half}, retry {b.status_code}, then {seen(vid)}")
        # Result after the visit is closed
        vid, oid = ready("tardif")
        until(lambda: seen(vid)[0] == "in_progress", 10)
        assert post("ioa", f"/visits/{vid}/triage", priority="1", pathway="resus").status_code == 200
        r = post("dr.martin", f"/visits/{vid}/close", disposition="home", note="suite à voir")
        assert r.status_code == 200, r.text
        post("radio", f"/ris/{oid}/report", conclusion="Fracture déplacée, à rappeler")
        until(lambda: seen(vid)[0] == "completed", 15)
        active = [v for v in call("dr.martin", "GET", "/visits").json() if v["id"] == vid]
        closed = [v for v in call("dr.martin", "GET", "/visits?closed=true").json() if v["id"] == vid]
        check("7 a result arriving after the exit reaches a doctor", active, f"stored {seen(vid)}; in the working lists: {len(active)}, only in 'Sortis' ({closed and closed[0]['imaging']})")
        for i in range(101):
            _, x = new("", immediate=True)
            post("ioa", f"/visits/{x}/close", disposition="left")
        closed = [v for path in ("/visits", "/visits?closed=true") for v in call("dr.martin", "GET", path).json() if v["id"] == vid]
        check("7 this unread result can still be found after 100 more exits", closed, "no list shows it any more, only its direct address")
    finally:
        stop(p)
        f.down()


# ---------- 8. order of states ----------

def stale():
    f = Fhir()
    p = app(FHIR_URL=f.url, FAKE_AGY_SECONDS="0")
    try:
        call("ioa", "GET", "/me"), call("dr.martin", "GET", "/me")
        # Window opened on purpose: the worker has read the visit and waits to write while the visit is closed.
        t, vid = new("cas [[delay=1]]")
        until(lambda: report(t)[0] == "processing", 10)
        lock = psycopg.connect(DSN)
        lock.execute("SELECT 1 FROM reports WHERE visit_id = %s FOR UPDATE", (vid,))
        until(lambda: sql("SELECT 1 FROM pg_stat_activity WHERE datname = %s AND wait_event_type = 'Lock'", DB), 10)
        # The worker now holds the patient until it has written, so the exit waits for it: send it from another thread.
        box = {}
        closing = threading.Thread(target=lambda: box.update(r=post("ioa", f"/visits/{vid}/close", disposition="left")))
        closing.start()
        time.sleep(1)
        lock.rollback(); lock.close()
        closing.join()
        r = box["r"]
        until(lambda: report(t)[0] == "done", 10)
        until(lambda: health()["waiting"] == 0, 20)
        time.sleep(2.5)
        local, remote = sql("SELECT status FROM visits WHERE id = %s", vid)[0][0], f.store[f"Encounter/{vid}"]["status"]
        check("8 closing while the analysis ends (window held open): FHIR agrees", local == "closed" and remote == "finished", f"close {r.status_code}, database {local}, FHIR {remote}")
        # The same without help
        wrong = 0
        for i in range(60):
            t, vid = new("cas")
            until(lambda: report(t)[0] == "processing", 10, 0.005)
            time.sleep(0.05 + (i % 20) * 0.008)
            post("ioa", f"/visits/{vid}/close", disposition="left")
        until(lambda: health()["waiting"] == 0 and not sql("SELECT 1 FROM reports WHERE status IN ('pending','processing')"), 60)
        time.sleep(2.5)
        ids = [r[0] for r in sql("SELECT id FROM visits WHERE status = 'closed'")][-60:]
        wrong = sum(f.store[f"Encounter/{x}"]["status"] != "finished" for x in ids)
        check("8 closing while the analysis ends (natural timing, 60 tries): FHIR agrees", wrong == 0, f"{wrong} closed visits remain open in FHIR")
        # The order reached FHIR but the answer was slow or lost: the resend must not undo what radiology did.
        _, vid = new("", immediate=True)
        until(lambda: health()["waiting"] == 0, 20)
        lose = {"n": 1}

        def rule(m, path, b):
            if m == "PUT" and path.startswith("Task/") and b["status"] == "requested" and lose["n"]:
                lose["n"] -= 1
                return "lost"
        f.rule = rule
        oid = order(vid, "poignet")
        until(lambda: f"Task/{oid}" in f.store, 10, 0.02)
        r = post("radio", f"/ris/{oid}/schedule", slot=datetime.now(timezone.utc).isoformat(), room="R1")
        time.sleep(6)
        state = f.store[f"Task/{oid}"]["status"]
        check("8 a resent order does not erase radiology's appointment", r.status_code == 200 and state == "accepted", f"schedule {r.status_code}, then Task is {state!r}")
    finally:
        stop(p)
        f.down()


GROUPS = {g.__name__: g for g in (crash, db, fhir, rejected, drain, content, blank, worklist, llm, tree, queue, audio, ws, ris, stale)}

if __name__ == "__main__":
    chosen = [a for a in sys.argv[1:] if a in GROUPS] or list(GROUPS)
    for g in chosen:
        t0 = time.time()
        try:
            GROUPS[g]()
        except Exception:
            traceback.print_exc()
            check(f"{g} scenario ran to the end", False, "test error, see above")
        print(f"      ({g}: {time.time() - t0:.0f}s)", flush=True)
    print(f"{sum(results)}/{len(results)} passed")
    sys.exit(0 if all(results) else 1)
