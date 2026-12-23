import pytest
from sqlalchemy import select

from app import fhir, service
from app.db import Outbox, Session
from conftest import analysis


def arrive(api, ioa, **data):
    ticket = api.post("/api/intake", data={"text": "mal à la jambe", "age": 30, "sex": "M"} | data).json()["ticket"]
    return next(v for v in api.get("/api/visits", **ioa).json() if v["ticket"] == ticket)


def test_patient_survives_ai_failure(api, as_user, fake_ai, drain):
    fake_ai(error=RuntimeError("timeout"))
    ioa = as_user("ioa")
    v = arrive(api, ioa)
    drain()
    d = api.get(f"/api/visits/{v['id']}", **ioa).json()
    assert d["needs_review"] and d["ai"] == "failed" and d["proposed"] is None and d["reports"][0]["text"] == "mal à la jambe"
    fake_ai(analysis("3B"))
    api.post(f"/api/reports/{d['reports'][0]['id']}/analyse", json={}, **ioa)
    drain()
    assert api.get(f"/api/visits/{v['id']}", **ioa).json()["proposed"] == "3B"


def test_kiosk_cannot_read_and_roles_are_enforced(api, as_user):
    assert api.get("/api/visits").status_code == 401
    v = arrive(api, as_user("ioa"))
    for who in ("ambulance", "as", "ide", "radio"):
        assert api.get("/api/visits", **as_user(who)).status_code == 403
        assert api.get(f"/api/visits/{v['id']}", **as_user(who)).status_code == 403
    assert api.post(f"/api/visits/{v['id']}/tasks", json={"kind": "medication", "label": "Paracétamol"}, **as_user("ioa")).status_code == 403
    assert api.post(f"/api/visits/{v['id']}/close", json={"disposition": "home"}, **as_user("ioa")).status_code == 403


def test_board_has_no_identity(api, as_user):
    arrive(api, as_user("ioa"), name="Nom Secret")
    assert "Secret" not in api.get("/api/board", **as_user("radio")).text


def test_immediate_alert_without_any_story(api, as_user):
    v = arrive(api, as_user("ioa"), text="", immediate="true")
    assert v["proposed"] == "1"
    assert api.get("/api/visits", **as_user("ioa")).json()[0]["proposed"] == "1"


def test_lowering_needs_reason_then_deterioration_alerts(api, as_user, fake_ai, drain):
    fake_ai(analysis("3B"))
    ioa = as_user("ioa")
    v = arrive(api, ioa)
    drain()
    url = f"/api/visits/{v['id']}"
    body = {"priority": "4", "pathway": "doctor"}
    assert api.post(f"{url}/triage", json=body, **ioa).status_code == 422
    d = api.post(f"{url}/triage", json=body | {"reason": "marche normalement"}, **ioa).json()
    assert d["priority"] == "4" and d["doctor"] and not d["retriage"]
    assert not api.post(f"{url}/vitals", json={"hr": 80}, **ioa).json()["retriage"]
    d = api.post(f"{url}/vitals", json={"spo2": 84}, **ioa).json()
    assert d["retriage"] and d["priority"] == "4" and d["proposed"] == "1"


def test_ambulance_flow_and_vitals_validation(api, as_user, fake_ai, drain):
    fake_ai(analysis("2"))
    amb, ioa = as_user("ambulance"), as_user("ioa")
    assert api.post("/api/ambulance", data={"text": "x", "vitals": '{"spo2": 400}'}, **amb).status_code == 422
    v = api.post("/api/ambulance", data={"text": "moto", "eta": 5, "vitals": '{"sbp": 85}'}, **amb).json()
    assert v["status"] == "en_route" and v["proposed"] == "2"
    api.post(f"/api/visits/{v['id']}/triage", json={"priority": "2", "pathway": "resus"}, **ioa)
    assert api.post(f"/api/visits/{v['id']}/arrived", **amb).json()["status"] == "awaiting_care"
    assert api.post(f"/api/visits/{v['id']}/arrived", **amb).status_code == 409


def test_imaging_permissions_and_safety(api, as_user):
    ioa, dr = as_user("ioa"), as_user("dr.martin")
    v = arrive(api, ioa, sex="F")
    url = f"/api/visits/{v['id']}/orders"
    xr = {"modality": "XR", "body_site": "jambe", "reason": "trauma"}
    assert api.post(url, json=xr | {"modality": "CT"}, **ioa).status_code == 403
    assert api.post(url, json=xr, **ioa).status_code == 422
    assert api.post(url, json=xr | {"safety": {"pregnancy": "yes"}}, **ioa).status_code == 403
    assert api.post(url, json=xr | {"safety": {"pregnancy": "no"}}, **ioa).status_code == 200
    assert api.post(url, json=xr | {"safety": {"pregnancy": "no"}}, **dr).status_code == 409
    assert api.post(f"/api/visits/{v['id']}/close", json={"disposition": "home"}, **dr).status_code == 409


def test_aide_soignant_only_sees_own_scope(api, as_user):
    v = arrive(api, as_user("ioa"))
    dr = as_user("dr.martin")
    api.post(f"/api/visits/{v['id']}/tasks", json={"kind": "medication", "label": "Paracétamol 1 g PO"}, **dr)
    api.post(f"/api/visits/{v['id']}/tasks", json={"kind": "transport", "label": "Vers radio"}, **dr)
    assert all(t["kind"] in {"transport", "comfort"} for t in api.get("/api/tasks", **as_user("as")).json())
    med = next(t for t in api.get("/api/tasks", **as_user("ide")).json() if t["kind"] == "medication")
    assert api.post(f"/api/tasks/{med['id']}/done", **as_user("as")).status_code == 403
    assert api.post(f"/api/tasks/{med['id']}/done", **as_user("ide")).status_code == 200


def test_fhir_outage_keeps_everything_queued(api, as_user, monkeypatch):
    monkeypatch.setattr(fhir, "FHIR_URL", "http://127.0.0.1:9")
    v = arrive(api, as_user("ioa"))
    service.fhir_cycle()
    assert not service.fhir_state()["online"]
    with Session() as db:
        assert any(o.path == f"Patient/{v['id']}" and o.sent_at is None for o in db.scalars(select(Outbox)))


def test_transcribe_preview_keeps_nothing(api, monkeypatch):
    from app import ai, config
    monkeypatch.setattr(ai, "to_wav", lambda a, b: b.write_bytes(b"x"))
    monkeypatch.setattr(ai, "transcribe", lambda w, lang=None: ("J'ai mal", "fr"))
    before = set(config.AUDIO_DIR.iterdir())
    assert api.post("/api/transcribe", files={"audio": b"abc"}).json() == {"text": "J'ai mal", "language": "fr"}
    assert set(config.AUDIO_DIR.iterdir()) == before

    def silent(w, lang=None):
        raise ai.NoSpeech("rien")
    monkeypatch.setattr(ai, "transcribe", silent)
    assert api.post("/api/transcribe", files={"audio": b"abc"}).status_code == 422


@pytest.mark.parametrize("transcribed,reports", [("true", 1), ("false", 2)])
def test_audio_with_text(api, as_user, fake_ai, drain, monkeypatch, transcribed, reports):
    from app import ai
    fake_ai(analysis("4"))
    monkeypatch.setattr(ai, "to_wav", lambda a, b: b.write_bytes(b"x"))
    monkeypatch.setattr(ai, "transcribe", lambda w, lang=None: ("texte audio", "fr"))
    monkeypatch.setattr(ai, "vocal_distress", lambda w: {"stress": 0.2, "emotions": []})
    ioa = as_user("ioa")
    ticket = api.post("/api/intake", data={"text": "texte corrigé", "transcribed": transcribed, "language": "fr"}, files={"audio": b"abc"}).json()["ticket"]
    drain()
    vid = next(v["id"] for v in api.get("/api/visits", **ioa).json() if v["ticket"] == ticket)
    found = api.get(f"/api/visits/{vid}", **ioa).json()["reports"]
    assert len(found) == reports and "texte corrigé" in {r["text"] for r in found}
    with_audio = next(r for r in found if r["has_audio"])
    assert with_audio["voice"]["stress"] == 0.2  # emotion still analysed when the text came with the audio
    assert with_audio["text"] == ("texte corrigé" if transcribed == "true" else "texte audio")


def test_spoken_language_reaches_whisper(api, fake_ai, drain, monkeypatch):
    from app import ai
    fake_ai(analysis("4"))
    seen = []
    monkeypatch.setattr(ai, "to_wav", lambda a, b: b.write_bytes(b"x"))
    monkeypatch.setattr(ai, "transcribe", lambda w, lang: (seen.append(lang) or "texte", "fr"))
    monkeypatch.setattr(ai, "vocal_distress", lambda w: {"stress": 0.1, "emotions": []})
    api.post("/api/transcribe", files={"audio": b"abc"})
    api.post("/api/transcribe", data={"language": "ar"}, files={"audio": b"abc"})
    api.post("/api/intake", data={"language": "es"}, files={"audio": b"abc"})
    drain()
    assert seen == ["fr", "ar", "es"]
