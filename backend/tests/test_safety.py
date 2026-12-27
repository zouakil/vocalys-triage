"""Triage safety: thresholds, combination rules, AI output abuse, queue order, alerts, workflow.

"Fixed:" comments describe the problem each test proved before it was corrected.
"""
import json
import random

import pytest

from app import ai, service
from app.ai import parse_output
from app.triage import LEVELS, build_proposal, imaging_blocks, most_urgent, rank, vital_rules
from conftest import analysis


def level(vitals, age=40):
    return most_urgent(*(lv for lv, _ in vital_rules(vitals, age)))


def at_least(found, wanted):
    return found in LEVELS and rank(found) <= rank(wanted)


def parsed(**over):
    return parse_output(json.dumps({"status": "SUCCESS", "structured_output": analysis("4") | over}))


def propose(a, age=40):
    return build_proposal({"age": age}, [a], [], None)


# ---------- 1. thresholds ----------

ADULT = [
    ("sbp", [(69, "1"), (70, "1"), (71, "2"), (89, "2"), (90, "2"), (91, "3B"), (99, "3B"), (100, "3B"), (101, None),
             (179, None), (180, "3B"), (181, "3B"), (219, "3B"), (220, "2"), (221, "2")]),
    ("hr", [(0, "1"), (39, "1"), (40, "1"), (41, "3B"), (49, "3B"), (50, "3B"), (51, None), (110, None), (111, "3B"),
            (129, "3B"), (130, "2"), (131, "2"), (179, "2"), (180, "1"), (181, "1")]),
    ("rr", [(29, None), (30, "2"), (31, "2"), (39, "2"), (40, "1"), (41, "1")]),
    ("spo2", [(85, "1"), (86, "2"), (87, "2"), (89, "2"), (90, "2"), (91, None)]),
    ("temp", [(31.9, "1"), (32, "1"), (32.1, "2"), (35.1, "2"), (35.2, "2"), (35.3, None), (39.9, None), (40, "2"), (40.1, "2")]),
    ("gcs", [(3, "1"), (7, "1"), (8, "1"), (9, "2"), (12, "2"), (13, "2"), (14, None), (15, None)]),
]


@pytest.mark.parametrize("age", [15, 40, 120, None])
@pytest.mark.parametrize("key,cases", ADULT)
def test_adult_thresholds_and_neighbours(key, cases, age):
    assert [(x, level({key: x}, age)) for x, _ in cases] == cases


@pytest.mark.parametrize("age", [0, 1, 3, 14])
@pytest.mark.parametrize("key,cases", ADULT[3:])
def test_spo2_temp_gcs_are_the_same_for_children(key, cases, age):
    if key == "temp" and age == 0:  # any fever is urgent before 1 year, see test_fever_in_an_infant_is_flagged
        cases = [(x, lv or ("2" if x >= 38 else None)) for x, lv in cases]
    assert [(x, level({key: x}, age)) for x, _ in cases] == cases


@pytest.mark.parametrize("sbp,hr,expected", [(100, 100, "3B"), (100, 101, "2"), (91, 101, "2"), (101, 101, None), (90, 60, "2")])
def test_combined_pressure_and_heart_rate(sbp, hr, expected):
    assert level({"sbp": sbp, "hr": hr}) == expected


@pytest.mark.parametrize("age", range(1, 11))
def test_child_pressure_formula(age):
    limit = 70 + 2 * age
    assert [level({"sbp": x}, age) for x in (limit - 1, limit, limit + 1)] == ["2", "2", "3B"]


# Fixed: adult or child with rr 0 (apnoea) fires no urgent rule
@pytest.mark.parametrize("age", [40, None, 5, 0])
def test_apnoea_is_level_1(age):
    assert level({"rr": 0}, age) == "1"


# Fixed: heart rate 0 in a child is only 3B
@pytest.mark.parametrize("age", [0, 1, 14])
def test_child_without_heart_beat_is_level_1(age):
    assert level({"hr": 0}, age) == "1"


# Fixed: FRENCH paediatric heart rate thresholds (Tri 2) are not coded
@pytest.mark.parametrize("age,hr", [(0, 80), (0, 79), (0, 180), (0, 181), (1, 60), (1, 59), (1, 160), (2, 161), (2, 240)])
def test_french_paediatric_heart_rate_is_level_2(age, hr):
    assert at_least(level({"hr": hr}, age), "2")


# Fixed: no urgent pressure rule below 1 year nor from 11 to 14 years
@pytest.mark.parametrize("age", [0, 11, 12, 14])
def test_collapsed_pressure_in_a_child_is_urgent(age):
    assert at_least(level({"sbp": 50}, age), "2")


# Fixed: children never get more than 3B on respiratory rate
@pytest.mark.parametrize("age,rr", [(0, 90), (3, 80), (14, 45)])
def test_extreme_respiratory_rate_in_a_child_is_urgent(age, rr):
    assert at_least(level({"rr": rr}, age), "2")


# Fixed: fever under 3 months is Tri 2 in FRENCH; age 0 with fever gives nothing at all
@pytest.mark.parametrize("temp", [38.0, 38.5, 39.9])
def test_fever_in_an_infant_is_flagged(temp):
    assert level({"temp": temp}, 0) is not None


# Fixed: FRENCH fever row: shock index >= 1 is Tri 3B, not coded
def test_fever_with_shock_index_above_1():
    assert at_least(level({"temp": 39, "sbp": 105, "hr": 108}), "3B")


# ---------- 2. never lowers ----------

def random_case(rng):
    vitals = {k: x for k, x in {"sbp": rng.randint(20, 300), "hr": rng.randint(0, 300), "rr": rng.randint(0, 100),
              "spo2": rng.randint(30, 100), "temp": round(rng.uniform(20, 45), 1), "gcs": rng.randint(3, 15)}.items() if rng.random() < .4}
    return ({"age": rng.choice([None, 0, 1, 5, 10, 11, 14, 15, 40, 90]), "pain": rng.choice([None, 0, 7]), "immediate": False},
            [random_analysis(rng) for _ in range(rng.randint(0, 2))],
            [{"stress": rng.random()} for _ in range(rng.randint(0, 2))], vitals)


def random_analysis(rng):
    pick = lambda *x: rng.choice(x)
    trauma = {} if rng.random() < .5 else {
        "is_trauma": True, "site": pick("limb", "head", "trunk_neck", "other"), "high_velocity": pick("yes", "no", "unknown"),
        "penetrating": pick("yes", "no"), "amputation": pick("no", "no", "yes"), "deformity": pick("none", "small", "large"),
        "function_loss": pick("none", "partial", "total"), "ischemia": pick("yes", "no"),
        "loss_of_consciousness": pick("yes", "no"), "anticoagulant": pick("yes", "no")}
    return analysis(pick(*LEVELS), pathway=pick("doctor", "nurse", "resus"), trauma=trauma)


def test_adding_evidence_never_lowers_the_level():
    rng = random.Random(20261223)
    order = lambda lv: LEVELS.index(lv) if lv else len(LEVELS)
    for _ in range(20000):
        visit, analyses, voices, vitals = random_case(rng)
        before = order(build_proposal(visit, analyses, voices, vitals)["level"])
        new = random_case(rng)[3]
        missing = {k: x for k, x in new.items() if k not in vitals}
        flagged = [a | {"red_flags": ["signe"]} for a in analyses]
        for changed in [(visit, analyses, voices, vitals | missing), (visit, analyses + [random_analysis(rng)], voices, vitals),
                        (visit, flagged, voices, vitals), (visit | {"pain": 9}, analyses, voices, vitals),
                        (visit, analyses, voices + [{"stress": 1}], vitals), (visit | {"immediate": True}, analyses, voices, vitals)]:
            assert order(build_proposal(*changed)["level"]) <= before, ((visit, analyses, voices, vitals), changed)


# ---------- 3. voice ----------

@pytest.mark.parametrize("base,raised", [("1", "1"), ("2", "2"), ("3A", "3A"), ("3B", "3A"), ("4", "3B"), ("5", "4")])
def test_voice_limits(base, raised):
    run = lambda *stress: build_proposal({"age": 30}, [analysis(base)], [{"stress": s} for s in stress], None)["level"]
    assert (run(0), run(.75), run(.76), run(1, 1, 1)) == (base, base, raised, raised)


@pytest.mark.parametrize("speaker,expected", [("patient", "3B"), ("relative", "4")])
def test_only_the_patient_voice_counts(api, as_user, fake_ai, drain, monkeypatch, speaker, expected):
    fake_ai(analysis("4"))
    monkeypatch.setattr(ai, "to_wav", lambda a, b: b.write_bytes(b"x"))
    monkeypatch.setattr(ai, "transcribe", lambda w, lang=None: ("texte", "fr"))
    monkeypatch.setattr(ai, "vocal_distress", lambda w: {"stress": 1.0, "emotions": []})
    v = arrive(api, as_user("ioa"), text="", speaker=speaker, files={"audio": b"abc"})
    drain()
    assert get(api, as_user, v)["proposed"] == expected


# ---------- 4. AI output abuse ----------

@pytest.mark.parametrize("over", [
    {"triage_level": "3"}, {"triage_level": 3}, {"triage_level": "3a"}, {"triage_level": 1}, {"triage_level": None},
    {"triage_level": ["1"]}, {"pathway": None}, {"pathway": ["doctor"]}, {"justification": " "}, {"justification": None},
    {"imaging": ["radio jambe"]}, {"imaging": [None]}, {"red_flags": 5}])
def test_invalid_ai_answer_is_refused(over):
    with pytest.raises(Exception):
        parsed(**over)


@pytest.mark.parametrize("raw", ["", "null", "[]", "{}", '"4"', '{"status":"ERROR"}', '{"structured_output":[]}', '{"response":"désolé"}'])
def test_unusable_ai_envelope_is_refused(raw):
    with pytest.raises(Exception):
        parse_output(raw)


@pytest.mark.parametrize("key", ["symptoms", "red_flags", "questions", "imaging", "trauma", "atmist", "complaint"])
def test_null_or_missing_optional_field_is_harmless(key):
    assert propose(parsed(**{key: None}))["level"] == "4"
    a = analysis("4")
    del a[key]
    assert propose(parse_output(json.dumps(a)))["level"] == "4"


# Fixed: a placeholder such as 'aucun' counts as a real red flag and forces level 2
@pytest.mark.parametrize("flag", ["aucun", "Aucun signe d'alerte", "none", "unknown", "inconnu", None])
def test_empty_red_flag_placeholder_is_ignored(flag):
    assert propose(parsed(red_flags=[flag]))["level"] == "4"


# Fixed: a string instead of a list is split into letters
def test_red_flags_as_a_string_is_not_split_into_letters():
    assert parsed(red_flags="malaise")["red_flags"] in (["malaise"], [])


# Fixed: trauma answers outside yes/no/unknown are accepted and silently ignored
@pytest.mark.parametrize("value", [True, "oui", "Yes"])
def test_amputation_with_a_wrong_type_is_not_silently_dropped(value):
    try:
        a = parsed(trauma={"is_trauma": True, "site": "limb", "amputation": value})
    except Exception:
        return  # a clear failure for manual triage is fine
    assert propose(a)["level"] == "1"


# Fixed: AI pathway 'resus' (vital threat) with level 4/5 is silently reduced to 'doctor'
def test_ai_contradiction_between_pathway_and_level_is_visible():
    try:
        p = propose(parsed(triage_level="5", pathway="resus"))
    except Exception:
        return
    assert at_least(p["level"], "2") or p["pathway"] == "resus"


# Fixed: bad nested type passes parse_output, then recompute crashes: report stuck in 'processing', never 'failed'
@pytest.mark.parametrize("over", [{"trauma": "oui"}, {"trauma": ["jambe"]}, {"imaging": [{"modality": "XR", "body_site": 5, "reason": "x"}]}])
def test_bad_nested_type_ends_as_a_visible_failure(api, as_user, drain, monkeypatch, over):
    drain()
    monkeypatch.setattr(ai, "structure", lambda *a: parsed(**over))
    v = arrive(api, as_user("ioa"))
    try:
        drain()
    except AttributeError:
        pass  # the real worker logs this and moves on
    assert service.process_next() is False  # nobody will ever pick it up again before a restart
    assert get(api, as_user, v)["ai"] == "failed"


# ---------- API helpers ----------

def arrive(api, ioa, files=None, **data):
    r = api.post("/api/intake", data={"text": "mal", "age": 40, "sex": "M"} | data, files=files)
    assert r.status_code == 201, r.text
    return next(v["id"] for v in api.get("/api/visits", **ioa).json() if v["ticket"] == r.json()["ticket"])


def get(api, as_user, vid):
    return api.get(f"/api/visits/{vid}", **as_user("ioa")).json()


def post(api, user, vid, path, **body):
    return api.post(f"/api/visits/{vid}/{path}", json=body, **user)


@pytest.fixture
def triaged(api, as_user, fake_ai, drain):
    """A patient analysed at `proposed` and validated at `priority`."""
    def make(priority="4", proposed=None, vitals=None, **data):
        fake_ai(analysis(proposed or priority))
        ioa = as_user("ioa")
        vid = arrive(api, ioa, **data)
        drain()
        if vitals:
            post(api, ioa, vid, "vitals", **vitals)
        r = post(api, ioa, vid, "triage", priority=priority, pathway="doctor", reason="test")
        assert r.status_code == 200 and not r.json()["retriage"]
        return vid
    return make


# ---------- 5. queue ----------

def positions(api, user, path, *tickets):
    rows = [r["ticket"] for r in api.get(path, **user).json()]
    return [rows.index(t) for t in tickets]


def test_failed_ai_stays_high_and_visible(api, as_user, fake_ai, drain, triaged):
    ioa = as_user("ioa")
    two = get(api, as_user, triaged("2"))
    fake_ai(error=RuntimeError("timeout"))
    vid = arrive(api, ioa)
    drain()
    post(api, ioa, vid, "vitals", sbp=120, hr=80, spo2=98)
    d = get(api, as_user, vid)
    assert d["proposed"] is None and d["needs_review"] and d["ai"] == "failed"
    a, b = positions(api, ioa, "/api/visits", d["ticket"], two["ticket"])
    assert a < b


def test_immediate_is_ahead_of_unassessed_and_en_route_is_listed(api, as_user, drain, fake_ai):
    ioa = as_user("ioa")
    unknown = get(api, as_user, arrive(api, ioa))
    amb = api.post("/api/ambulance", data={"text": "acr", "eta": 30, "immediate": "true"}, **as_user("ambulance")).json()
    a, b = positions(api, ioa, "/api/visits", amb["ticket"], unknown["ticket"])
    assert a < b
    fake_ai()
    drain()


# Fixed: a deteriorating patient stays sorted by the old priority, below stable patients
@pytest.mark.parametrize("path", ["/api/visits", "/api/board"])
def test_retriage_patient_moves_up(api, as_user, triaged, path):
    ioa = as_user("ioa")
    worse, stable = triaged("5"), triaged("4")
    assert post(api, ioa, worse, "vitals", spo2=70).json()["retriage"]
    a, b = positions(api, ioa, path, get(api, as_user, worse)["ticket"], get(api, as_user, stable)["ticket"])
    assert a < b


# Fixed: the board ignores needs_review: a failed analysis is ranked by its partial 3B, unlike the nurse list
def test_board_and_nurse_list_agree_on_failed_analysis(api, as_user, fake_ai, drain):
    ioa = as_user("ioa")
    fake_ai(error=RuntimeError("timeout"))
    failed = arrive(api, ioa, pain=9)
    drain()
    fake_ai(analysis("2"))
    two = arrive(api, ioa)
    drain()
    tickets = [get(api, as_user, x)["ticket"] for x in (failed, two)]
    a, b = positions(api, ioa, "/api/visits", *tickets)
    assert a < b, "nurse list"
    a, b = positions(api, ioa, "/api/board", *tickets)
    assert a < b, "board"


# Fixed: needs_review is false while a second report is still waiting: sorted last on half the information
def test_partial_analysis_is_not_treated_as_complete(api, as_user, fake_ai, drain):
    fake_ai(analysis("5"))
    drain()
    ioa = as_user("ioa")
    vid = arrive(api, ioa, text="note", files={"audio": b"abc"})
    assert service.process_next()
    d = get(api, as_user, vid)
    try:
        assert d["ai"] == "running" and d["proposed"] == "5" and d["needs_review"]
    finally:
        drain()


# Fixed: no target time while no level is known: an unassessed patient is never shown as late
def test_unassessed_patient_has_a_deadline(api, as_user, fake_ai, drain):
    fake_ai(error=RuntimeError("timeout"))
    vid = arrive(api, as_user("ioa"))
    drain()
    assert get(api, as_user, vid)["due_at"]


# ---------- 6. alert after triage ----------

@pytest.mark.parametrize("vitals", [{"sbp": 80}, {"hr": 135}, {"rr": 32}, {"spo2": 88}, {"temp": 40.5}, {"gcs": 12}])
def test_each_adult_vital_alerts_then_alert_is_kept_and_can_repeat(api, as_user, triaged, vitals):
    ioa, vid = as_user("ioa"), triaged("3B")
    assert post(api, ioa, vid, "vitals", **vitals).json()["retriage"]
    assert post(api, ioa, vid, "vitals", sbp=120, hr=80, rr=16, spo2=98, temp=37, gcs=15).json()["retriage"]  # kept until someone decides
    assert not post(api, ioa, vid, "triage", priority="2", pathway="doctor").json()["retriage"]
    assert post(api, ioa, vid, "vitals", spo2=80).json()["retriage"]


# Fixed: each new measurement is judged alone: sbp 95 then hr 120 is level 2 together but never alerts
@pytest.mark.parametrize("first_after_triage", [True, False])
def test_deterioration_across_two_measurements_alerts(api, as_user, triaged, first_after_triage):
    ioa = as_user("ioa")
    vid = triaged("3B", vitals=None if first_after_triage else {"sbp": 95})
    if first_after_triage:
        post(api, ioa, vid, "vitals", sbp=95)
    d = post(api, ioa, vid, "vitals", hr=120).json()
    assert d["proposed"] == "2" and d["priority"] == "3B"
    assert d["retriage"]


# Fixed: AI result more urgent than a priority already validated raises no alert
def test_urgent_ai_result_after_triage_alerts(api, as_user, fake_ai, drain):
    ioa = as_user("ioa")
    vid = arrive(api, ioa)
    assert post(api, ioa, vid, "triage", priority="5", pathway="nurse").status_code == 200
    fake_ai(analysis("1", red_flags=["détresse respiratoire"]))
    drain()
    d = get(api, as_user, vid)
    assert d["proposed"] == "1" and d["priority"] == "5"
    assert d["retriage"]


# Fixed: correcting the age after triage changes the rules but raises no alert
def test_age_correction_after_triage_alerts(api, as_user, triaged):
    vid = triaged("3B", age=3, vitals={"hr": 185})
    d = api.patch(f"/api/visits/{vid}", json={"age": 33, "sex": "M", "pregnant": "unknown"}, **as_user("ioa")).json()
    assert d["proposed"] == "1" and d["priority"] == "3B"
    assert d["retriage"]


# Fixed: child already at 3B: no heart rate or breathing rate can ever trigger the alert
@pytest.mark.parametrize("vitals", [{"hr": 250}, {"hr": 20}, {"rr": 90}])
def test_child_deterioration_alerts(api, as_user, triaged, vitals):
    vid = triaged("3B", age=2)
    assert post(api, as_user("ioa"), vid, "vitals", **vitals).json()["retriage"]


# ---------- 7. workflow ----------

def test_lowering_requires_a_reason_that_is_not_blank(api, as_user, fake_ai, drain):
    fake_ai(analysis("2"))
    vid = arrive(api, as_user("ioa"))
    drain()
    for reason in (None, "", "   "):
        assert post(api, as_user("ioa"), vid, "triage", priority="3A", pathway="doctor", reason=reason).status_code == 422


# Fixed: level 1 can be sent to the nurse-only pathway, with no doctor and no reason
def test_level_1_cannot_go_to_the_nurse_pathway(api, as_user):
    vid = arrive(api, as_user("ioa"), text="", immediate="true")
    assert post(api, as_user("ioa"), vid, "triage", priority="1", pathway="nurse").status_code == 422


# Fixed: a doctor can discharge home a patient never triaged
def test_never_triaged_patient_cannot_be_sent_home(api, as_user):
    vid = arrive(api, as_user("ioa"), text="", immediate="true")
    assert post(api, as_user("dr.martin"), vid, "close", disposition="home").status_code in (409, 422)


# Fixed: a patient still in the ambulance can be discharged home
def test_en_route_patient_cannot_be_sent_home(api, as_user):
    vid = api.post("/api/ambulance", data={"text": "moto"}, **as_user("ambulance")).json()["id"]
    assert post(api, as_user("dr.martin"), vid, "close", disposition="home").status_code in (409, 422)


# Fixed: open care tasks do not block or warn, and vanish from the care list
def test_open_tasks_need_a_note_before_discharge(api, as_user, triaged):
    vid, dr = triaged("4"), as_user("dr.martin")
    post(api, dr, vid, "tasks", kind="medication", label="Antibiotique IV")
    assert post(api, dr, vid, "close", disposition="home").status_code in (409, 422)


# Fixed: discharge ignores an active deterioration alert
def test_active_alert_blocks_discharge(api, as_user, triaged):
    vid = triaged("4")
    assert post(api, as_user("ioa"), vid, "vitals", spo2=80).json()["retriage"]
    assert post(api, as_user("dr.martin"), vid, "close", disposition="home").status_code in (409, 422)


def test_unread_imaging_blocks_discharge(api, as_user, triaged):
    from app.db import ImagingOrder, Session
    vid, dr = triaged("4"), as_user("dr.martin")
    oid = post(api, dr, vid, "orders", modality="XR", body_site="jambe", reason="chute").json()["orders"][0]["id"]
    with Session() as db:
        db.get(ImagingOrder, oid).status = "completed"
        db.commit()
    assert post(api, dr, vid, "close", disposition="home", note="ok").status_code == 409
    assert api.post(f"/api/orders/{oid}/review", **as_user("ioa")).status_code == 403
    assert api.post(f"/api/orders/{oid}/review", **dr).status_code == 200
    assert post(api, dr, vid, "close", disposition="home").status_code == 200


def test_pregnancy_question_with_unknown_sex_or_age():
    for sex, age, asked in [("U", None, True), ("F", None, True), ("U", 12, True), ("F", 55, True), ("F", 11, False), ("F", 56, False), ("M", None, False)]:
        assert bool(imaging_blocks("XR", sex, age, {})[0]) == asked
    assert len(imaging_blocks("CT", "F", 30, {})[0]) == 2


XR = {"modality": "XR", "body_site": "bassin", "reason": "chute"}


# Fixed: pregnancy recorded at the kiosk is ignored: a nurse can answer 'no' and send the X-ray
def test_recorded_pregnancy_is_not_contradicted_silently(api, as_user):
    vid = arrive(api, as_user("ioa"), sex="F", age=30, pregnant="yes")
    assert post(api, as_user("ioa"), vid, "orders", **XR, safety={"pregnancy": "no"}).status_code in (403, 409, 422)


# Fixed: pregnancy recorded for a patient outside 12-55 years is never considered
def test_recorded_pregnancy_outside_the_age_window(api, as_user):
    vid = arrive(api, as_user("ioa"), sex="F", age=56, pregnant="yes")
    assert post(api, as_user("ioa"), vid, "orders", **XR).status_code in (403, 409, 422)


# Fixed: a recorded contrast allergy is ignored when the CT form says 'no'
def test_recorded_contrast_allergy_is_not_contradicted_silently(api, as_user):
    vid = arrive(api, as_user("ioa"), allergies="Produit de contraste iodé (choc)")
    r = post(api, as_user("dr.martin"), vid, "orders", modality="CT", body_site="thorax", reason="douleur", safety={"contrast": "no"})
    assert r.status_code in (403, 409, 422)


# Fixed: a pre-alert with pressure 0 or SpO2 below 30 is refused entirely instead of being saved
@pytest.mark.parametrize("vitals", ['{"sbp": 0}', '{"spo2": 25}'])
def test_cardiac_arrest_values_do_not_block_the_pre_alert(api, as_user, vitals):
    r = api.post("/api/ambulance", data={"text": "ACR", "immediate": "true", "vitals": vitals}, **as_user("ambulance"))
    assert r.status_code == 201
