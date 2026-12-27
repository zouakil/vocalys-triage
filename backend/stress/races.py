"""Concurrency tests against an isolated copy of the application.

  python -m stress.races              every scenario
  python -m stress.races 1 5          only scenarios 1 and 5
  python -m stress.races --serial     control: same requests one after the other, everything must pass
  python -m stress.races --gap=20     the second request leaves 20 ms after the first

A round is counted as bad only when its result is impossible if the requests had run one after the other.
"""
import os
import random
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import psycopg

from stress.stack import FHIR, start

PORT, NAME, ROUNDS = 8110, "races", 20
BASE = f"http://127.0.0.1:{PORT}"
os.environ |= {"DATABASE_URL": f"postgresql+psycopg://stress:stress@127.0.0.1:5545/s_{NAME}", "FHIR_URL": FHIR}
from app import service  # noqa: E402
from app.db import CareTask, Report, Session, Visit, now, uid  # noqa: E402

SERIAL = "--serial" in sys.argv
GAP = next((int(a[6:]) / 1000 for a in sys.argv if a.startswith("--gap=")), 0)
ONLY = [a for a in sys.argv[1:] if not a.startswith("--")]
local, pool, tokens, results = threading.local(), ThreadPoolExecutor(40), {}, []


def call(who, method, path, **kw):
    if not hasattr(local, "http"):
        local.http = httpx.Client(base_url=BASE, timeout=40)
    head = {"Authorization": f"Bearer {tokens.get(who, who)}"} if who else {}
    return local.http.request(method, path, headers=head, **kw)


def post(who, path, **body):
    return lambda: call(who, "POST", path, json=body)


def together(*calls):
    """Run the calls at the same instant, on connections that are already open."""
    if SERIAL:
        return [c() for c in calls]
    gate = threading.Barrier(len(calls))

    def one(i, fn):
        call(None, "GET", "/api/me")
        gate.wait()
        if i and GAP:
            time.sleep(GAP)
        return fn()
    return [f.result() for f in [pool.submit(one, i, c) for i, c in enumerate(calls)]]


def sql(query, *args):
    with psycopg.connect(os.environ["DATABASE_URL"].replace("+psycopg", ""), autocommit=True) as c:
        cur = c.execute(query, args)
        return cur.fetchall() if cur.description else None


def visit(status="awaiting_triage", **kw):
    """A patient without report, so the AI worker does not take part."""
    vid = uid()
    with Session() as db:
        row = {"arrival_mode": "walk_in", "arrived_at": now(), "proposal": {}, "age": 40} | kw
        db.add(Visit(id=vid, ticket=service.new_ticket(db, "walk_in"), status=status, **row))
        db.commit()
    return vid


def clear():
    sql("UPDATE visits SET status = 'closed'")
    sql("UPDATE reports SET status = 'done' WHERE status = 'pending'")
    sql("UPDATE outbox SET sent_at = now() WHERE sent_at IS NULL")


def get(vid, cols):
    return sql(f"SELECT {cols} FROM visits WHERE id = %s", vid)[0]


def audits(vid, like):
    return sql("SELECT count(*) FROM audit WHERE visit_id = %s AND action LIKE %s", vid, like + "%")[0][0]


def report(name, bad, total, note=""):
    results.append(bad == 0)
    print(f"{'FAIL' if bad else 'PASS'}  {name}: {bad}/{total} bad{'  ' + note if note else ''}", flush=True)


def repeat(name, fn, rounds=ROUNDS):
    """fn returns (is_bad, extra note)."""
    out = [fn() for _ in range(rounds)]
    notes = [n for _, n in out if n]
    report(name, sum(bool(b) for b, _ in out), rounds, " ".join(f"{n} x{notes.count(n)}" for n in dict.fromkeys(notes)))


def codes(rs):
    return "+".join(str(c) for c in sorted(r.status_code for r in rs))


# ---------- scenarios ----------

def s7_bursts():
    tickets, errors = [], 0
    for _ in range(3):
        rs = together(*[lambda: call(None, "POST", "/api/intake", data={"text": "test [[delay=0]]"})] * 40)
        errors += sum(r.status_code != 201 for r in rs)
        tickets += [r.json()["ticket"] for r in rs if r.status_code == 201]
    report("7a intake bursts of 40, unique tickets, no error", errors + len(tickets) - len(set(tickets)), 120)

    def balance():
        clear()
        ids = [visit() for _ in range(10)]
        together(*[post("ioa", f"/api/visits/{i}/triage", priority="3A", pathway="doctor") for i in ids])
        n = sql("SELECT count(*) FROM visits WHERE status <> 'closed' GROUP BY doctor_id")
        counts = sorted((r[0] for r in n), reverse=True) + [0]
        return counts[0] - counts[1] > 1, "/".join(map(str, counts[:2]))
    repeat("7b automatic assignment of 10 patients, 2 doctors (5/5 expected)", balance, 10)
    clear()


def s1_lost_safety_update():
    # Proof with the real worker function: the nurse saves vitals between its reads and its commit.
    real, shown = service.recompute, []
    analysis = {"triage_level": "4", "justification": "x", "red_flags": [], "pathway": "doctor", "imaging": [], "complaint": "x",
                "symptoms": [], "questions": [], "trauma": {}}

    def paused(db, v):
        real(db, v)
        shown.append(pool.submit(post("ioa", f"/api/visits/{v.id}/vitals", spo2=80)))
        time.sleep(0.7)  # with a lock in the application the nurse waits here, then recomputes

    def proof():
        clear()
        vid, before = visit(), len(shown)
        with Session() as db:
            db.add(Report(id=uid(), visit_id=vid, speaker="patient", text="x"))
            db.commit()
        service.process_next()
        if len(shown) == before:  # the server's own worker took the report first
            return proof()
        r = shown[-1].result()
        if r.status_code != 200:
            raise RuntimeError(f"vitals refused: {r.status_code} {r.text[:200]}")
        told = r.json()["proposed"]
        final = get(vid, "proposed")[0]
        return final != "1", f"nurse-shown-{told}/stored-{final}"
    service.recompute, service.ai.structure = paused, lambda *a: analysis
    if not SERIAL:
        repeat("1a interleaved: AI level 4 commits after SpO2 80", proof, 3)
    service.recompute = real

    def two_vitals():
        vid = visit()
        rs = together(post("ioa", f"/api/visits/{vid}/vitals", spo2=80), post("ide", f"/api/visits/{vid}/vitals", temp=40.5))
        return get(vid, "proposed")[0] != "1", codes(rs)
    repeat("1b two people enter vitals at once (SpO2 80, temp 40.5)", two_vitals)

    if SERIAL:
        return
    # Real worker. The AI duration is learnt, then the nurse aims at its end with some spread.
    offsets, bad, total = [], 0, 20
    with psycopg.connect(os.environ["DATABASE_URL"].replace("+psycopg", ""), autocommit=True) as c:
        def until(vid, states):
            end = time.time() + 20
            while time.time() < end:
                if c.execute("SELECT status FROM reports WHERE visit_id = %s", (vid,)).fetchone()[0] in states:
                    return time.perf_counter()
                time.sleep(0.001)
            raise RuntimeError("the worker did not answer")

        def begin():
            ticket = call(None, "POST", "/api/intake", data={"text": "test [[level=4]] [[delay=0.1]]"}).json()["ticket"]
            vid = c.execute("SELECT id FROM visits WHERE ticket = %s", (ticket,)).fetchone()[0]
            return vid, until(vid, {"processing", "done"})
        for _ in range(5):
            vid, t0 = begin()
            offsets.append(until(vid, {"done", "failed"}) - t0)
        for _ in range(total):
            vid, t0 = begin()
            middle = sorted(offsets[-9:])[len(offsets[-9:]) // 2]
            wait = t0 + middle - random.uniform(0.0, 0.03) - time.perf_counter()
            f = pool.submit(lambda: (time.sleep(max(0, wait)), post("ioa", f"/api/visits/{vid}/vitals", spo2=80)())[1])
            offsets.append(until(vid, {"done", "failed"}) - t0)
            assert f.result().status_code == 200
            bad += get(vid, "proposed")[0] != "1"
    report("1c real AI worker finishing while the nurse saves SpO2 80", bad, total)


def s2_start():
    def fn():
        vid = visit("awaiting_care", priority="3A")
        rs = together(post("dr.martin", f"/api/visits/{vid}/start"), post("dr.benali", f"/api/visits/{vid}/start"))
        return codes(rs) != "200+409", codes(rs)
    repeat("2 two doctors start the same patient", fn)


def s3_task():
    def fn():
        vid, tid = visit("in_care", priority="3A"), uid()
        with Session() as db:
            db.add(CareTask(id=tid, visit_id=vid, kind="medication", label="Morphine 5 mg", created_by="Dr"))
            db.commit()
        rs = together(post("ide", f"/api/tasks/{tid}/done"), post("ioa", f"/api/tasks/{tid}/done"))
        return codes(rs) != "200+409" or audits(vid, "Soin réalisé") != 1, codes(rs)
    repeat("3 same medication confirmed by two nurses", fn)


ORDER = {"modality": "XR", "body_site": "cheville", "reason": "fracture ?", "safety": {"pregnancy": "no"}}


def s4_order():
    def fn():
        vid = visit("in_care", priority="3A")
        rs = together(*[post("dr.martin", f"/api/visits/{vid}/orders", **ORDER)] * 2)
        return sql("SELECT count(*) FROM imaging_orders WHERE visit_id = %s", vid)[0][0] != 1, codes(rs)
    repeat("4 same imaging order sent twice", fn)


def s5_close():
    def against(status, path, who="ioa", closer="ioa", disposition="left", body=None, **kw):
        def fn():
            vid = visit(status, **kw)
            rs = together(post(closer, f"/api/visits/{vid}/close", disposition=disposition),
                          post(who, f"/api/visits/{vid}/{path}", **(body or {})))
            now_status, closed_at = get(vid, "status, closed_at")
            return closed_at and now_status != "closed", ""
        return fn
    repeat("5a close / triage: patient reopened", against("awaiting_triage", "triage", body={"priority": "3A", "pathway": "doctor"}))
    repeat("5b close / start: patient reopened", against("awaiting_care", "start", who="dr.martin", priority="3A"))
    repeat("5c close / arrived: patient reopened", against("en_route", "arrived", arrival_mode="ambulance", arrived_at=None))

    clear()
    stale = []

    def vitals():
        vid = visit("in_care", priority="3A")
        together(post("ioa", f"/api/visits/{vid}/close", disposition="left"), post("ioa", f"/api/visits/{vid}/vitals", spo2=97))
        last = sql("SELECT resource->>'status' FROM outbox WHERE path = %s ORDER BY id DESC LIMIT 1", f"Encounter/{vid}")[0][0]
        if last != "finished":
            stale.append(vid)
        return get(vid, "status")[0] != "closed", ""
    repeat("5d close / vitals: patient reopened", vitals)
    wrong = 0
    if stale:  # look at the real FHIR server once the queue is empty
        end = time.time() + 30
        while time.time() < end and sql("SELECT count(*) FROM outbox WHERE sent_at IS NULL AND error IS NULL")[0][0]:
            time.sleep(0.5)
        left = sql("SELECT count(*) FROM outbox WHERE sent_at IS NULL")[0][0]
        assert not left, f"{left} FHIR messages not delivered, 5e cannot be judged"
        wrong = sum(httpx.get(f"{FHIR}/Encounter/{i}", timeout=15).json().get("status") != "finished" for i in stale)
    report("5e close / vitals: hospital record (FHIR) still open", wrong, ROUNDS)

    def order():
        vid = visit("in_care", priority="3A")
        rs = together(post("dr.martin", f"/api/visits/{vid}/close", disposition="home"),
                      post("dr.benali", f"/api/visits/{vid}/orders", **ORDER))
        return codes(rs) == "200+200", codes(rs)
    repeat("5f sent home without note while an order is accepted", order)


def s6_double_decisions():
    def arrived():
        vid = visit("en_route", arrival_mode="ambulance", arrived_at=None)
        rs = together(*[post("ioa", f"/api/visits/{vid}/arrived")] * 2)
        return codes(rs) != "200+409", codes(rs)
    repeat("6a arrived twice", arrived)

    def again():
        vid, rid = visit(), uid()
        with Session() as db:
            db.add(Report(id=rid, visit_id=vid, speaker="patient", text="old", status="failed"))
            db.commit()
        rs = together(post("ioa", f"/api/reports/{rid}/analyse", text="A [[delay=0]]"),
                      post("dr.martin", f"/api/reports/{rid}/analyse", text="B [[delay=0]]"))
        return codes(rs) != "200+409", codes(rs)
    repeat("6b two different transcript corrections", again)

    def mixed():
        vid = visit()
        rs = together(post("ioa", f"/api/visits/{vid}/triage", priority="2", pathway="resus", location="Box 1"),
                      post("dr.martin", f"/api/visits/{vid}/triage", priority="4", pathway="nurse"))
        priority, pathway, doctor, place = get(vid, "priority, pathway, doctor_id, location")
        state = (priority, pathway, bool(doctor), place)
        ok = state in {("2", "resus", True, "Box 1"), ("4", "nurse", False, None)}
        lost = audits(vid, "Triage validé") == 2
        return not ok or lost, "mixed-record" if not ok else "first-decision-unseen" if lost else codes(rs)
    repeat("6c two staff triage differently", mixed)


def edit(uid_, name, role="doctor", active=True, on_duty=True):
    return lambda: call("admin", "PATCH", f"/api/admin/staff/{uid_}", json={"name": name, "role": role, "active": active, "on_duty": on_duty})


def person(username, role="doctor"):
    r = call("admin", "POST", "/api/admin/staff", json={"name": username, "role": role, "username": username})
    return r.json()["id"], r.json()["password"]


def s8_admin():
    clear()
    a, b = person("dr.a")[0], person("dr.b")[0]

    def assign():
        edit(a, "dr.a")()
        vid = visit()
        rs = together(edit(a, "dr.a", active=False), post("ioa", f"/api/visits/{vid}/triage", priority="2", pathway="doctor", doctor_id=a))
        active = sql("SELECT u.active FROM visits v JOIN users u ON u.id = v.doctor_id WHERE v.id = %s", vid)
        return active and not active[0][0], codes(rs)
    repeat("8a doctor deactivated while a patient is assigned", assign)

    others = sql("SELECT id, name FROM users WHERE username IN ('dr.martin', 'dr.benali')")
    for i, n in others:
        edit(i, n, on_duty=False)()

    def both():
        clear()
        edit(a, "dr.a")(), edit(b, "dr.b")()
        ids = [visit("in_care", priority="2", doctor_id=d) for d in (a, b)]
        rs = together(edit(a, "dr.a", active=False), edit(b, "dr.b", active=False))
        n = sql("SELECT count(*) FROM visits v JOIN users u ON u.id = v.doctor_id WHERE NOT u.active AND v.id = ANY(%s)", ids)[0][0]
        return n > 0, codes(rs)
    repeat("8b two doctors deactivated at once", both)
    edit(a, "dr.a", active=False)(), edit(b, "dr.b", active=False)()
    for i, n in others:
        edit(i, n)()
    clear()


def s9_retriage():
    def fn():
        vid = visit()
        rs = together(post("ioa", f"/api/visits/{vid}/triage", priority="4", pathway="nurse"),
                      post("ide", f"/api/visits/{vid}/vitals", spo2=80))
        priority, retriage = get(vid, "priority, retriage")
        return codes(rs) == "200+200" and priority == "4" and not retriage, codes(rs)
    repeat("9 SpO2 80 saved while level 4 is validated: no alert", fn)


def s10_radiology():
    clear()
    orders = []
    for _ in range(10):
        vid = visit("in_care", priority="3A")
        orders.append(post("dr.martin", f"/api/visits/{vid}/orders", **ORDER)().json()["orders"][0]["id"])
    slot = {"slot": now().isoformat(), "room": "Salle 1"}
    end = time.time() + 40
    waiting = set(orders)
    while waiting and time.time() < end:
        waiting -= {o for o in waiting if post("radio", f"/api/ris/{o}/schedule", **slot)().status_code == 200}
        time.sleep(0.5)
    assert not waiting, "orders did not reach FHIR"
    bad, seen, winners = 0, [], {}
    for o in orders:
        post("radio", f"/api/ris/{o}/start")()
        rs = together(post("radio", f"/api/ris/{o}/report", conclusion="A fracture"),
                      post("radio", f"/api/ris/{o}/report", conclusion="B normal"))
        seen.append(codes(rs))
        good = [t for t, r in zip(("A fracture", "B normal"), rs) if r.status_code == 200]
        stored = httpx.get(f"{FHIR}/DiagnosticReport/{o}", timeout=15).json()["conclusion"]
        winners[o] = good
        bad += good != [stored]
    end = time.time() + 20
    while time.time() < end and sql("SELECT count(*) FROM imaging_orders WHERE id = ANY(%s) AND result IS NULL", orders)[0][0]:
        time.sleep(0.5)
    shown = dict(sql("SELECT id, result FROM imaging_orders WHERE id = ANY(%s)", orders))
    wrong = sum(winners[o] != [shown[o]] for o in orders)
    report("10 two radiology reports at once: refused text kept", bad, len(orders),
           f"doctor sees the refused text x{wrong}; " + " ".join(f"{s} x{seen.count(s)}" for s in dict.fromkeys(seen)))


def s11_accounts():
    ide, old = sql("SELECT id, password FROM users WHERE username = 'ide'")[0]

    def reset():
        sql("UPDATE users SET password = %s, must_change = false WHERE id = %s", old, ide)
        login, _ = together(lambda: call(None, "POST", "/api/login", json={"username": "ide", "password": "demo"}),
                            post("admin", f"/api/admin/staff/{ide}/reset"))
        alive = login.status_code == 200 and call(login.json()["token"], "GET", "/api/me").status_code == 200
        return alive, f"login-{login.status_code}"
    repeat("11a old password opens a session that survives a reset", reset)
    sql("UPDATE users SET password = %s, must_change = false WHERE id = %s", old, ide)
    tokens["ide"] = call(None, "POST", "/api/login", json={"username": "ide", "password": "demo"}).json()["token"]

    def same_name():
        name = f"u{random.randrange(10**9)}"
        rs = together(*[lambda: call("admin", "POST", "/api/admin/staff", json={"name": name, "role": "as", "username": name})] * 2)
        return codes(rs) != "201+409", codes(rs)
    repeat("11b same username created twice", same_name, 10)

    main = sql("SELECT id, name FROM users WHERE username = 'admin'")[0]
    second = person("admin2", "admin")[0]
    sql("UPDATE users SET password = %s, must_change = false WHERE id = %s", old, second)

    def mutual():
        sql("UPDATE users SET active = true WHERE role = 'admin'")
        for name in ("admin", "admin2"):
            tokens[name] = call(None, "POST", "/api/login", json={"username": name, "password": "demo"}).json()["token"]
        off = {"role": "admin", "active": False}
        rs = together(lambda: call("admin", "PATCH", f"/api/admin/staff/{second}", json=off | {"name": "admin2"}),
                      lambda: call("admin2", "PATCH", f"/api/admin/staff/{main[0]}", json=off | {"name": main[1]}))
        return sql("SELECT count(*) FROM users WHERE role = 'admin' AND active")[0][0] == 0, codes(rs)
    repeat("11c two administrators deactivate each other: none left", mutual)


def main():
    p = start(NAME, PORT)
    try:
        for name in ("ioa", "dr.martin", "dr.benali", "ide", "radio", "admin"):
            tokens[name] = call(None, "POST", "/api/login", json={"username": name, "password": "demo"}).json()["token"]
        for fn in (s7_bursts, s10_radiology, s1_lost_safety_update, s2_start, s3_task, s4_order, s5_close, s6_double_decisions,
                   s8_admin, s9_retriage, s11_accounts):
            number = fn.__name__[1:].split("_")[0]
            if not ONLY or number in ONLY:
                t = time.time()
                fn()
                print(f"      ({time.time() - t:.0f} s)", flush=True)
    finally:
        p.kill()
        p.wait()
    sys.exit(0 if results and all(results) else 1)


if __name__ == "__main__":
    main()
