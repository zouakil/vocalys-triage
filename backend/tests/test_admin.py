import pytest
from sqlalchemy import create_engine, text

from app.db import migrate


@pytest.fixture
def add(api, as_user):
    def make(username, role="doctor", **over):
        r = api.post("/api/admin/staff", json={"name": f"Dr {username}", "username": username, "role": role} | over, **as_user("admin"))
        assert r.status_code == 201, r.text
        return r.json()
    return make


def login(api, username, password):
    return api.post("/api/login", json={"username": username, "password": password})


def edit(p, **over):
    return {k: p[k] for k in ("name", "role", "specialty", "on_duty", "active")} | over


def test_admin_is_separated_from_medical_records(api, as_user):
    for path in ("/api/visits", "/api/tasks", "/api/ris/worklist", "/api/doctors"):
        assert api.get(path, **as_user("admin")).status_code == 403
    for who in ("ioa", "dr.martin", "ide", "as", "radio", "ambulance"):
        assert api.get("/api/admin/staff", **as_user(who)).status_code == 403
    assert api.get("/api/admin/staff").status_code == 401
    assert "password" not in api.get("/api/admin/staff", **as_user("admin")).text


def test_first_login_forces_a_new_password(api, add):
    p = add("lina.haddad", "nurse")
    r = login(api, "lina.haddad", p["password"]).json()
    h = {"headers": {"Authorization": f"Bearer {r['token']}"}}
    assert r["must_change"] and api.get("/api/visits", **h).status_code == 403
    assert api.get("/api/board", **h).status_code == 403
    assert api.post("/api/password", json={"current": "faux", "new": "nouveau-secret"}, **h).status_code == 422
    assert api.post("/api/password", json={"current": p["password"], "new": "court"}, **h).status_code == 422
    assert api.post("/api/password", json={"current": p["password"], "new": "nouveau-secret"}, **h).status_code == 200
    assert api.get("/api/visits", **h).status_code == 200
    assert login(api, "lina.haddad", p["password"]).status_code == 401


def test_username_rules(api, as_user, add):
    add("unique.nom")
    body = {"name": "Autre", "role": "nurse"}
    assert api.post("/api/admin/staff", json=body | {"username": "unique.nom"}, **as_user("admin")).status_code == 409
    assert api.post("/api/admin/staff", json=body | {"username": "Avec Espace"}, **as_user("admin")).status_code == 422


def test_deactivation_cuts_access_and_reassigns_patients(api, as_user, add):
    p, ioa, adm = add("dr.sortant", specialty="Orthopédie"), as_user("ioa"), as_user("admin")
    token = login(api, "dr.sortant", p["password"]).json()["token"]
    ticket = api.post("/api/intake", data={"text": "douleur"}).json()["ticket"]
    vid = next(v["id"] for v in api.get("/api/visits", **ioa).json() if v["ticket"] == ticket)
    body = {"priority": "2", "pathway": "doctor", "doctor_id": p["id"]}
    api.post(f"/api/visits/{vid}/triage", json=body, **ioa)
    assert api.patch(f"/api/admin/staff/{p['id']}", json=edit(p, active=False), **adm).status_code == 200
    assert api.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert login(api, "dr.sortant", p["password"]).status_code == 403
    d = api.get(f"/api/visits/{vid}", **ioa).json()
    assert d["doctor_id"] not in (None, p["id"]) and any("réattribué" in e["action"] for e in d["timeline"])
    assert p["id"] not in {x["id"] for x in api.get("/api/doctors", **ioa).json()}
    assert api.post(f"/api/visits/{vid}/triage", json=body, **ioa).status_code == 422
    assert "réattribué" not in api.get("/api/admin/log", **adm).text  # patient events stay out of the admin log


def test_off_duty_doctor_is_not_suggested(api, as_user, add):
    p = add("dr.repos", on_duty=False)
    d = next(x for x in api.get("/api/doctors", **as_user("ioa")).json() if x["id"] == p["id"])
    assert not d["on_duty"] and not d["suggested"]


def test_admin_cannot_lock_self_out(api, as_user):
    adm = as_user("admin")
    me = next(p for p in api.get("/api/admin/staff", **adm).json() if p["username"] == "admin")
    assert api.patch(f"/api/admin/staff/{me['id']}", json=edit(me, active=False), **adm).status_code == 409
    assert api.patch(f"/api/admin/staff/{me['id']}", json=edit(me, role="nurse"), **adm).status_code == 409


def test_reset_closes_sessions(api, as_user, add):
    p = add("a.reset", "ide")
    token = login(api, "a.reset", p["password"]).json()["token"]
    new = api.post(f"/api/admin/staff/{p['id']}/reset", **as_user("admin")).json()["password"]
    assert api.get("/api/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert login(api, "a.reset", new).json()["must_change"]


def test_migration_keeps_existing_accounts(tmp_path):
    e = create_engine(f"sqlite:///{tmp_path}/old.db")
    with e.begin() as c:
        c.execute(text("CREATE TABLE users (id TEXT PRIMARY KEY, username TEXT, name TEXT, role TEXT, password TEXT, on_duty BOOLEAN)"))
        c.execute(text("INSERT INTO users VALUES ('1','ioa','Nadia','nurse','x',1)"))
    migrate(e)
    migrate(e)
    with e.connect() as c:
        assert tuple(c.execute(text("SELECT name, active, must_change FROM users")).one()) == ("Nadia", 1, 0)
    e.dispose()
