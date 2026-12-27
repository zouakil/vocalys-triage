"""Deterministic triage rules.

Thresholds marked FRENCH come from the SFMU "FRENCH triage" grid (sfmu.org). Rules
marked "prototype" are project choices and are not clinically validated.
Every rule can only make a case more urgent, never less.
"""
LEVELS = ["1", "2", "3A", "3B", "4", "5"]

# Prototype targets in minutes until a doctor sees the patient. Confirm locally.
TARGET_MINUTES = {"1": 0, "2": 20, "3A": 60, "3B": 90, "4": 120, "5": 240}


def rank(level: str | None) -> float:
    """Sort key. An unassessed patient sits just behind level 1: they could be anything."""
    return LEVELS.index(level) if level in LEVELS else 0.5


def most_urgent(*levels: str | None) -> str | None:
    known = [lv for lv in levels if lv in LEVELS]
    return min(known, key=LEVELS.index) if known else None


def child_rules(out: list, age: int, sbp, hr, rr, temp) -> None:
    """Under 15. FRENCH gives heart rate up to 2 years and pressure from 1 to 10; the rest is a cautious prototype."""
    def add(level: str, text: str, french: bool) -> None:
        out.append((level, f"{text} pour {age} an{'s' if age > 1 else ''} ({'FRENCH' if french else 'prototype'})"))

    if sbp is not None and sbp <= 70 + 2 * min(age, 10):
        add("2", f"PAS {sbp} mmHg", 1 <= age <= 10)
    if hr is not None:
        low, high = (80, 180) if age < 1 else (60, 160) if age <= 2 else (50, 180)
        if hr <= low or hr >= high:
            add("2", f"FC {hr}/min", age <= 2)
    if rr is not None:
        high = 60 if age < 1 else 50 if age < 5 else 40
        if rr >= high or rr <= 10:
            add("2", f"FR {rr}/min", False)
    if age < 1 and temp is not None and temp >= 38:
        out.append(("2", f"Fièvre {temp} °C avant 1 an : vérifier si le nourrisson a moins de 3 mois (FRENCH)"))
    if any(x is not None for x in (sbp, hr, rr)):
        out.append(("3B", "Enfant : seuils adultes TA/FC/FR non applicables, avis soignant requis (prototype)"))


def vital_rules(v: dict, age: int | None) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []

    def hit(level: str, text: str) -> None:
        out.append((level, f"{text} (FRENCH)"))

    sbp, hr, rr, spo2, temp, gcs = (v.get(k) for k in ("sbp", "hr", "rr", "spo2", "temp", "gcs"))
    if gcs is not None:
        if gcs <= 8:
            hit("1", f"Glasgow {gcs}")
        elif gcs <= 13:
            hit("2", f"Glasgow {gcs}")
    if spo2 is not None:
        if spo2 < 86:
            hit("1", f"SpO₂ {spo2} %")
        elif spo2 <= 90:
            hit("2", f"SpO₂ {spo2} %")
    if temp is not None:
        if temp <= 32:
            hit("1", f"Température {temp} °C")
        elif temp <= 35.2 or temp >= 40:
            hit("2", f"Température {temp} °C")

    if hr == 0 or rr == 0 or sbp == 0:  # at any age
        out.append(("1", "Absence de pouls, de respiration ou de tension (prototype)"))

    if age is not None and age < 15:
        child_rules(out, age, sbp, hr, rr, temp)
        return out

    if rr is not None and 0 < rr <= 8:
        out.append(("2", f"FR {rr}/min, respiration très lente (prototype)"))
    if temp is not None and temp >= 38 and sbp and hr is not None and hr >= sbp:
        hit("3B", f"Fièvre avec FC {hr} supérieure ou égale à la PAS {sbp}")
    if sbp is not None:
        if sbp <= 70:
            hit("1", f"PAS {sbp} mmHg")
        elif sbp <= 90 or (sbp <= 100 and hr is not None and hr > 100):
            hit("2", f"PAS {sbp} mmHg" + (f" avec FC {hr}/min" if sbp > 90 else ""))
        elif sbp <= 100:
            hit("3B", f"PAS {sbp} mmHg")
        elif sbp >= 220:
            hit("2", f"PAS {sbp} mmHg")
        elif sbp >= 180:
            hit("3B", f"PAS {sbp} mmHg")
    if hr is not None:
        if hr >= 180 or hr <= 40:
            hit("1", f"FC {hr}/min")
        elif hr >= 130:
            hit("2", f"FC {hr}/min")
        elif hr > 110 or hr <= 50:
            hit("3B", f"FC {hr}/min")
    if rr is not None:
        if rr >= 40:
            hit("1", f"FR {rr}/min")
        elif rr >= 30:
            hit("2", f"FR {rr}/min")
    return out


def trauma_rules(t: dict) -> list[tuple[str, str]]:
    if not t or not t.get("is_trauma"):
        return []
    out: list[tuple[str, str]] = []
    site = t.get("site")
    label = t.get("site_label") or "traumatisme"

    def hit(level: str, text: str) -> None:
        out.append((level, f"{label} : {text} (FRENCH)"))

    if t.get("amputation") == "yes":
        hit("1", "amputation")
    if t.get("penetrating") == "yes" and site == "trunk_neck":
        hit("1", "traumatisme pénétrant")
    if t.get("high_velocity") == "yes" and site != "head":
        hit("2", "haute vélocité")
    if site == "limb":
        if t.get("ischemia") == "yes" or t.get("deformity") == "large":
            hit("2", "grande déformation ou ischémie")
        elif t.get("function_loss") == "total" or t.get("deformity") == "small":
            hit("3B", "impotence totale ou déformation")
        elif t.get("function_loss") == "partial":
            hit("4", "impotence modérée")
    if site == "head":
        if t.get("anticoagulant") == "yes":
            hit("2", "traumatisme crânien sous anticoagulant")
        elif t.get("loss_of_consciousness") == "yes":
            hit("3B", "perte de connaissance")
    return out


def build_proposal(visit: dict, analyses: list[dict], voices: list[dict], vitals: dict | None) -> dict:
    """Combine AI and rules. Returns level, reasons, and the material shown to staff."""
    reasons: list[dict] = []

    def add(source: str, level: str, text: str) -> None:
        reasons.append({"source": source, "level": level, "text": text})

    if visit.get("immediate"):
        add("alerte", "1", "Alerte immédiate déclenchée à l'accueil")
    for a in analyses:
        add("ia", a["triage_level"], a["justification"])
        if a["red_flags"]:
            add("alerte", "2", "Signes d'alerte : " + ", ".join(a["red_flags"]))
        for level, text in trauma_rules(a.get("trauma") or {}):
            add("regle", level, text)
        if a["pathway"] == "resus":
            add("ia", "2", "L'IA évoque une menace vitale")
    for level, text in vital_rules(vitals or {}, visit.get("age")):
        add("constante", level, text)
    if (visit.get("pain") or 0) >= 8:
        add("regle", "3B", f"Douleur déclarée {visit['pain']}/10 (prototype)")

    level = most_urgent(*(r["level"] for r in reasons))

    # Voice never proves or disproves what a patient says; it can only raise urgency.
    recheck = any(v.get("stress", 0) > 0.75 for v in voices)
    if recheck and level and LEVELS.index(level) > LEVELS.index("3A"):
        level = LEVELS[LEVELS.index(level) - 1]
        add("voix", level, "Détresse vocale marquée : priorité relevée d'un niveau (prototype)")

    pathway = None
    if level:
        pathway = "resus" if level == "1" else "doctor"
        if LEVELS.index(level) >= LEVELS.index("4") and analyses and all(a["pathway"] == "nurse" for a in analyses):
            pathway = "nurse"

    imaging: dict[tuple[str, str], dict] = {}
    for a in analyses:
        for item in a["imaging"]:
            imaging.setdefault((item["modality"], item["body_site"].lower()), item)
        t = a.get("trauma") or {}
        if t.get("is_trauma") and t.get("site") == "limb" and not any(k[0] == "XR" for k in imaging):
            site = t.get("site_label") or "membre"
            imaging[("XR", site.lower())] = {
                "modality": "XR", "body_site": site, "reason": "Traumatisme de membre : recherche de fracture"}

    def merged(key: str) -> list[str]:
        return list(dict.fromkeys(x for a in analyses for x in a.get(key, [])))

    return {
        "level": level, "reasons": sorted(reasons, key=lambda r: rank(r["level"])), "pathway": pathway,
        "imaging": list(imaging.values()), "symptoms": merged("symptoms"), "red_flags": merged("red_flags"),
        "questions": merged("questions"), "complaint": analyses[-1]["complaint"] if analyses else None,
        "voice_recheck": recheck,
    }


def recorded_risks(pregnant: str | None, allergies: str | None) -> set[str]:
    """Imaging risks already written in the file."""
    found = {"pregnancy"} if pregnant == "yes" else set()
    if any(word in (allergies or "").lower() for word in ("iode", "iodé", "contraste", "gadolin")):
        found.add("contrast")
    return found


def imaging_blocks(modality: str, sex: str, age: int | None, safety: dict, recorded: set[str] = frozenset()) -> tuple[list[str], list[str]]:
    """Return (missing answers, positive risks) for an imaging request."""
    questions = []
    if modality in {"XR", "CT"} and sex != "M" and (age is None or 12 <= age <= 55 or "pregnancy" in recorded):
        questions.append(("pregnancy", "grossesse possible"))
    if modality == "MR":
        questions += [("pacemaker", "pacemaker ou dispositif implanté"), ("metal", "corps étranger métallique")]
    if modality == "CT":
        questions.append(("contrast", "allergie au produit de contraste ou insuffisance rénale"))
    missing = [label for key, label in questions if safety.get(key) not in {"yes", "no"}]
    risks = [label for key, label in questions if safety.get(key) == "yes"]
    return missing, risks
