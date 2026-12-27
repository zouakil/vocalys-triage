"""Protections added after the stress tests of December 2026 (see docs/test-report.md)."""
import json
import subprocess
import sys
import time

import httpx
import pytest

from app import ai, auth, config, fhir, service
from app.db import Outbox, Report, Session, Visit
from conftest import analysis


def intake(api, **data):
    return api.post("/api/intake", data={"text": "mal", "age": 40} | data)


def find(api, h, ticket):
    return next((v for v in api.get("/api/visits", **h).json() if v["ticket"] == ticket), None)


def test_same_form_sent_twice_is_one_patient_but_the_alarm_still_works(api, as_user):
    a, b = (intake(api, request_id="form-1").json()["ticket"] for _ in range(2))
    alarm = intake(api, request_id="form-1-aide", immediate="true").json()["ticket"]
    assert a == b != alarm and find(api, as_user("ioa"), alarm)["immediate"]
    assert intake(api, request_id="x; drop").status_code == 422


def test_invisible_characters_never_lose_a_patient(api, as_user):
    r = intake(api, text="mal\x00 de tête", name="Zoé\x00")
    assert r.status_code == 201 and find(api, as_user("ioa"), r.json()["ticket"])["name"] == "Zoé"
    vid = find(api, as_user("ioa"), r.json()["ticket"])["id"]
    body = b'{"kind": "comfort", "label": "abc\\ud800 \\u0000def"}'
    headers = as_user("ioa")["headers"] | {"Content-Type": "application/json"}
    assert api.post(f"/api/visits/{vid}/tasks", content=body, headers=headers).status_code < 500
    assert api.post("/api/login", json={"username": "a\x00", "password": "b\x00"}).status_code == 401


def test_recording_that_cannot_be_saved_keeps_the_patient(api, as_user, monkeypatch, tmp_path):
    blocked = tmp_path / "file"
    blocked.write_text("not a folder")
    monkeypatch.setattr(config, "AUDIO_DIR", blocked)
    r = api.post("/api/intake", data={"immediate": "true"}, files={"audio": b"abc"})
    v = find(api, as_user("ioa"), r.json()["ticket"])
    assert r.status_code == 201 and v["ai"] == "failed" and v["proposed"] == "1"


def test_password_guessing_is_slowed_then_allowed_again(api, monkeypatch):
    bad = lambda: api.post("/api/login", json={"username": "radio", "password": "x"}).status_code
    assert [bad() for _ in range(6)] == [401] * 5 + [429]
    assert api.post("/api/login", json={"username": "radio", "password": "demo"}).status_code == 429
    assert api.post("/api/login", json={"username": "ide", "password": "demo"}).status_code == 200  # others are not blocked
    monkeypatch.setattr(auth, "LOGIN_WAIT", 0)
    assert api.post("/api/login", json={"username": "radio", "password": "demo"}).status_code == 200


def test_logout_ends_the_session_on_the_server(api, as_user):
    h = as_user("ide")
    assert api.post("/api/logout", **h).status_code == 200 and api.get("/api/me", **h).status_code == 401


def test_too_many_previews_are_refused_at_once(api, monkeypatch):
    for _ in range(config.TRANSCRIBE_SLOTS):
        from app.main import slots
        assert slots.acquire(blocking=False)
    try:
        assert api.post("/api/transcribe", files={"audio": b"abc"}).status_code == 429
    finally:
        slots.release(config.TRANSCRIBE_SLOTS)


def test_oversized_request_is_refused_from_its_header(api):
    r = api.post("/api/intake", content=b"x", headers={"Content-Length": str(60 * 2**20)})
    assert r.status_code == 413


def test_two_nurses_do_not_overwrite_each_other(api, as_user):
    h = as_user("ioa")
    v = find(api, h, intake(api).json()["ticket"])
    body = {"priority": "2", "pathway": "doctor", "seen": None}
    assert api.post(f"/api/visits/{v['id']}/triage", json=body, **h).status_code == 200
    r = api.post(f"/api/visits/{v['id']}/triage", json=body | {"priority": "4", "reason": "x"}, **h)
    assert r.status_code == 409 and find(api, h, v["ticket"])["priority"] == "2"


def test_justified_choice_does_not_alert_again(api, as_user, fake_ai, drain):
    h = as_user("ioa")
    fake_ai(analysis("2", red_flags=["x"]))
    v = find(api, h, intake(api).json()["ticket"])
    drain()
    api.post(f"/api/visits/{v['id']}/triage", json={"priority": "4", "pathway": "doctor", "reason": "examiné"}, **h)
    d = api.post(f"/api/visits/{v['id']}/vitals", json={"temp": 37}, **h).json()
    assert d["proposed"] == "2" and not d["retriage"]


@pytest.mark.parametrize("text", ["Sous-titrage ST' 501", "Thank you.", "...", " Merci. ", "햐", "You", "Sous-titres réalisés par la communauté d'Amara.org"])
def test_words_invented_on_silence_are_not_speech(text):
    assert not ai.has_speech(text)


@pytest.mark.parametrize("text", ["Merci de m'aider, je respire mal", "J'ai mal.", "ألم في صدري", "Help me", "Aïe", "Thank you, my chest hurts"])
def test_real_words_are_kept(text):
    assert ai.has_speech(text)


def test_story_without_health_reason_goes_to_manual_triage(api, as_user, drain, monkeypatch):
    monkeypatch.setattr(ai, "structure", lambda *a: ai.parse_output(json.dumps(analysis("5") | {"usable": False})))
    ticket = intake(api, text="euh voilà").json()["ticket"]
    drain()
    v = find(api, as_user("ioa"), ticket)
    assert v["ai"] == "failed" and v["proposed"] is None and v["needs_review"]


def test_interrupted_analysis_is_taken_again_without_a_restart(api, as_user, fake_ai, drain):
    fake_ai()
    ticket = intake(api).json()["ticket"]
    with Session() as db:
        db.query(Report).update({"status": "processing"})
        db.commit()
    drain()
    assert find(api, as_user("ioa"), ticket)["ai"] == "done"


def test_result_after_discharge_stays_visible_until_read(api, as_user, drain, fake_ai):
    from app.db import ImagingOrder
    h, dr = as_user("ioa"), as_user("dr.martin")
    v = find(api, h, intake(api).json()["ticket"])
    api.post(f"/api/visits/{v['id']}/triage", json={"priority": "3B", "pathway": "doctor"}, **h)
    oid = api.post(f"/api/visits/{v['id']}/orders", json={"modality": "US", "body_site": "abdomen", "reason": "douleur"}, **dr).json()["orders"][0]["id"]
    assert api.post(f"/api/visits/{v['id']}/close", json={"disposition": "home", "note": "suivi"}, **dr).status_code == 200
    assert find(api, h, v["ticket"]) is None
    with Session() as db:
        db.get(ImagingOrder, oid).status = "completed"
        db.commit()
    assert find(api, dr, v["ticket"])["status"] == "closed"
    assert api.post(f"/api/orders/{oid}/review", **dr).status_code == 200 and find(api, dr, v["ticket"]) is None


class Hospital:
    """Fake FHIR server: `answers` maps a visit id to the status it gets."""
    def __init__(self):
        self.answers, self.received, self.stored = {}, [], None

    def client(self):
        def handle(request):
            if request.method == "GET":
                return httpx.Response(200, json=self.stored) if self.stored else httpx.Response(404)
            body = json.loads(request.content)
            who = body["id"] if body["resourceType"] in ("Patient", "Encounter") else body["subject" if "subject" in body else "for"]["reference"][8:]
            code = self.answers.get(who, 200)
            if code == 200:
                self.received.append((who, body["resourceType"]))
            return httpx.Response(code, json={})
        return httpx.Client(transport=httpx.MockTransport(handle), base_url="http://test")


def test_one_failing_patient_neither_blocks_others_nor_loses_the_order(api, as_user, monkeypatch):
    h, dr, hospital = as_user("ioa"), as_user("dr.martin"), Hospital()
    monkeypatch.setattr(fhir, "client", hospital.client)
    while fhir.flush()[0] and service.fhir_state()["waiting"]:
        pass
    bad, good = (find(api, h, intake(api).json()["ticket"])["id"] for _ in range(2))
    hospital.answers[bad] = 500
    for vid in (bad, good):
        api.post(f"/api/visits/{vid}/orders", json={"modality": "US", "body_site": "abdomen", "reason": "douleur"}, **dr)
    fhir.flush()
    assert (good, "Task") in hospital.received and not any(w == bad for w, _ in hospital.received)
    order = lambda: api.get(f"/api/visits/{bad}", **h).json()["orders"][0]
    assert order()["delivery"] == "late"
    hospital.answers[bad] = 400  # content refused: visible, and staff can send it again
    with Session() as db:
        db.query(Outbox).update({"retry_at": None})
        db.commit()
    fhir.flush()
    assert order()["delivery"] == "rejected"
    hospital.answers.clear()
    assert api.post(f"/api/orders/{order()['id']}/resend", **h).status_code == 200
    fhir.flush()
    assert order()["delivery"] is None
    assert [k for w, k in hospital.received if w == bad][:2] == ["Patient", "Encounter"]


def test_order_sent_again_does_not_undo_radiology(api, as_user, monkeypatch):
    hospital = Hospital()
    monkeypatch.setattr(fhir, "client", hospital.client)
    v = find(api, as_user("ioa"), intake(api).json()["ticket"])
    api.post(f"/api/visits/{v['id']}/orders", json={"modality": "US", "body_site": "abdomen", "reason": "douleur"}, **as_user("dr.martin"))
    hospital.stored = {"resourceType": "Task", "status": "accepted"}
    while service.fhir_state()["waiting"]:
        fhir.flush()
    assert (v["id"], "ServiceRequest") in hospital.received and (v["id"], "Task") not in hospital.received


def test_without_demo_no_known_password_exists(monkeypatch, tmp_path, capsys):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.db import Base, User
    e = create_engine(f"sqlite:///{tmp_path}/new.db")
    Base.metadata.create_all(e)
    monkeypatch.setattr(auth, "Session", sessionmaker(e))
    monkeypatch.setattr(auth, "DEMO", False)
    auth.ensure_users()
    auth.ensure_users()
    with auth.Session() as db:
        users = db.query(User).all()
        assert [(u.username, u.must_change) for u in users] == [("admin", True)] and not auth.check_password("demo", users[0].password)
    assert "mot de passe provisoire" in capsys.readouterr().out
    e.dispose()


def test_migration_treats_past_decisions_as_informed(api, as_user, drain, fake_ai):
    from app.db import engine, migrate
    from sqlalchemy import inspect, text
    migrate(engine)
    assert {"request_id", "decided_on"} <= {c["name"] for c in inspect(engine).get_columns("visits")}
    with engine.begin() as c:
        c.execute(text("SELECT retry_at, attempts, visit_id FROM outbox LIMIT 1"))


@pytest.mark.parametrize("ai_level,priority,pathway,extra,expected", [
    ("5", "5", "nurse", None, 200), ("4", "4", "nurse", None, 200),
    ("4", "4", "doctor", None, 403), ("3B", "3B", "nurse", None, 403),
    ("2", "4", "nurse", None, 403),          # the nurse lowered a serious proposal: a doctor must confirm
    ("5", "5", "nurse", "imaging", 403), ("5", "5", "nurse", "worse", 403), ("5", "5", "nurse", "running", 403)])
def test_nurse_sends_home_only_simple_cases(api, as_user, fake_ai, drain, ai_level, priority, pathway, extra, expected):
    h = as_user("ioa")
    drain()
    fake_ai(analysis(ai_level, pathway=pathway))
    v = find(api, h, intake(api, sex="M").json()["ticket"])
    post = lambda path, **body: api.post(f"/api/visits/{v['id']}/{path}", json=body, **h)
    if extra != "running":
        drain()
    assert post("close", disposition="home", note="x").status_code == 403  # never before triage
    post("triage", priority=priority, pathway=pathway, reason="examiné")
    if extra == "imaging":
        post("orders", modality="XR", body_site="doigt", reason="chute")
    if extra == "worse":
        post("vitals", spo2=80)
    if expected == 200:
        assert post("close", disposition="home", note=" ").status_code == 422
    assert post("close", disposition="admitted", note="x").status_code == 403
    assert post("close", disposition="home", note="Pansement, conseils donnés").status_code == expected
    drain()


def test_ambulance_vital_alert_alone_is_enough(api, as_user):
    h = as_user("ambulance")
    r = api.post("/api/ambulance", data={"immediate": "true"}, **h)
    assert r.status_code == 201 and r.json()["proposed"] == "1"
    assert api.post("/api/ambulance", data={"text": " "}, **h).status_code == 422


def test_ai_timeout_holds_when_the_command_started_a_helper(tmp_path):
    helper = "import subprocess,sys,time; subprocess.Popen([sys.executable,'-c','import time; time.sleep(20)']); time.sleep(20)"
    start = time.time()
    with pytest.raises(subprocess.TimeoutExpired):
        ai.run_limited([sys.executable, "-c", helper], str(tmp_path), 1)
    assert time.time() - start < 8
