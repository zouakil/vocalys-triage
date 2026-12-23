import json

import pytest

from app.ai import parse_output
from app.triage import build_proposal, imaging_blocks, rank, vital_rules
from conftest import analysis


@pytest.mark.parametrize("vitals,level", [
    ({"sbp": 70}, "1"), ({"sbp": 90}, "2"), ({"sbp": 95, "hr": 105}, "2"), ({"sbp": 95, "hr": 80}, "3B"), ({"sbp": 120}, None),
    ({"hr": 180}, "1"), ({"hr": 130}, "2"), ({"hr": 111}, "3B"), ({"hr": 40}, "1"), ({"hr": 80}, None),
    ({"rr": 40}, "1"), ({"rr": 30}, "2"), ({"spo2": 85}, "1"), ({"spo2": 86}, "2"), ({"spo2": 90}, "2"), ({"spo2": 91}, None),
    ({"gcs": 8}, "1"), ({"gcs": 13}, "2"), ({"gcs": 15}, None), ({"temp": 40}, "2"), ({"temp": 35.2}, "2"), ({"temp": 32}, "1"),
])
def test_french_vital_thresholds(vitals, level):
    found = vital_rules(vitals, 40)
    assert (found[0][0] if found else None) == level


def test_child_never_scored_with_adult_heart_rate():
    assert all(lv != "2" for lv, _ in vital_rules({"hr": 135}, 3))
    assert vital_rules({"sbp": 76}, 3)[0][0] == "2"


def test_rules_only_raise_urgency():
    calm = build_proposal({"age": 60}, [analysis("2")], [{"stress": 0.0}], {"sbp": 120})
    assert calm["level"] == "2"
    assert build_proposal({"age": 60}, [analysis("5")], [], {"spo2": 84})["level"] == "1"


def test_voice_raises_one_level_and_never_above_3a():
    assert build_proposal({"age": 30}, [analysis("4")], [{"stress": 0.9}], None)["level"] == "3B"
    assert build_proposal({"age": 30}, [analysis("3A")], [{"stress": 0.9}], None)["level"] == "3A"


def test_leg_trauma_suggests_xray_and_high_velocity_is_level_2():
    t = {"is_trauma": True, "site": "limb", "site_label": "jambe", "high_velocity": "yes"}
    p = build_proposal({"age": 30}, [analysis("4", trauma=t)], [], None)
    assert p["level"] == "2" and p["imaging"][0]["modality"] == "XR"


def test_unknown_patient_ranks_just_after_level_1():
    assert rank("1") < rank(None) < rank("2")


def test_llm_without_level_is_an_error_not_non_urgent():
    for bad in ({"justification": "x", "pathway": "doctor"}, analysis("9")):
        with pytest.raises(ValueError):
            parse_output(json.dumps({"status": "SUCCESS", "structured_output": bad}))


def test_imaging_safety_questions():
    assert imaging_blocks("XR", "F", 25, {})[0] and not imaging_blocks("XR", "M", 25, {})[0]
    assert len(imaging_blocks("MR", "M", 70, {})[0]) == 2
    assert imaging_blocks("MR", "M", 70, {"pacemaker": "yes", "metal": "no"})[1]
