"""Add fictional demo patients:  python -m app.seed"""
from datetime import timedelta

from . import fhir
from .auth import ensure_users
from .db import Base, Report, Session, Visit, Vitals, engine, migrate, now, uid
from .service import audit, new_ticket, recompute

NO_TRAUMA = {"is_trauma": False, "site": "none"}


def case(level, complaint, symptoms, why, pathway="doctor", red=(), imaging=(), trauma=None, questions=(), atmist=None):
    return {"triage_level": level, "complaint": complaint, "symptoms": symptoms, "justification": why, "pathway": pathway,
            "red_flags": list(red), "imaging": [dict(zip(("modality", "body_site", "reason"), i)) for i in imaging],
            "trauma": trauma or NO_TRAUMA, "questions": list(questions), "atmist": atmist or {}}


# name, age, sex, pain, mode, minutes ago (negative = expected in), text, analysis, vitals, stress
CASES = [
    ("Paul Garnier", 34, "M", None, "ambulance", -8,
     "Homme de 34 ans, accident de moto à 80 km/h il y a vingt minutes. Déformation importante de la jambe gauche, conscient, attelle posée, paracétamol un gramme IV.",
     case("2", "Accident de moto, jambe gauche", ["douleur de jambe", "déformation"], "Haute vélocité avec déformation importante.",
          red=["déformation importante de jambe"], imaging=[("XR", "jambe gauche", "Déformation après choc à haute vélocité"), ("CT", "corps entier", "Mécanisme à haute vélocité, à discuter")],
          trauma={"is_trauma": True, "site": "limb", "site_label": "jambe gauche", "high_velocity": "yes", "deformity": "large"},
          questions=["Pouls distal présent ?", "Perte de connaissance ?"],
          atmist={"time": "il y a 20 min", "mechanism": "Moto, 80 km/h", "injuries": "Déformation jambe gauche", "signs": "Conscient", "treatment": "Attelle, paracétamol 1 g IV"}),
     dict(sbp=108, dbp=70, hr=112, rr=22, spo2=97, gcs=15), None),
    ("Monique Lefèvre", 67, "F", 6, "walk_in", 6, "J'ai une douleur qui serre dans la poitrine depuis une heure, ça descend dans le bras gauche.",
     case("2", "Douleur thoracique constrictive", ["douleur thoracique", "irradiation bras gauche"], "Douleur thoracique typique depuis une heure.",
          red=["douleur thoracique constrictive"], questions=["ECG réalisé ?", "Antécédents cardiaques ?"]), None, 0.41),
    ("Inès Caron", 23, "F", 5, "walk_in", 24, "Je me suis tordu la cheville droite au basket, je n'arrive presque pas à marcher.",
     case("4", "Traumatisme de cheville droite", ["douleur de cheville", "marche difficile"], "Traumatisme à faible énergie, appui difficile.",
          trauma={"is_trauma": True, "site": "limb", "site_label": "cheville droite", "high_velocity": "no", "function_loss": "partial"},
          questions=["Quatre pas possibles ?", "Grossesse possible ?"]), None, 0.22),
    ("Léo Marchand", 8, "M", 4, "relative", 15, "Mon fils a de la fièvre depuis hier soir et mal à la gorge, il boit bien.",
     case("5", "Fièvre et mal de gorge", ["fièvre", "mal de gorge"], "Bon état général décrit, hydratation conservée.", "nurse", questions=["Température actuelle ?"]), None, None),
    ("Karim Nasri", 41, "M", 3, "walk_in", 40, "Je me suis coupé le doigt en cuisinant, ça ne saigne presque plus.",
     case("5", "Plaie superficielle du doigt", ["plaie du doigt"], "Plaie décrite comme superficielle, saignement contrôlé.", "nurse", questions=["Vaccination tétanos à jour ?"]), None, 0.12),
]


def main() -> None:
    Base.metadata.create_all(engine)
    migrate(engine)
    ensure_users()
    with Session() as db:
        for name, age, sex, pain, mode, ago, text, analysis, vitals, stress in CASES:
            at = now() - timedelta(minutes=max(ago, 0))
            en_route = ago < 0
            v = Visit(id=uid(), ticket=new_ticket(db, mode), arrival_mode=mode, name=name, age=age, sex=sex, pain=pain, created_at=at,
                      status="en_route" if en_route else "awaiting_triage", arrived_at=None if en_route else at,
                      eta_at=now() + timedelta(minutes=-ago) if en_route else None, proposal={})
            db.add(v)
            db.flush()
            speaker = {"ambulance": "paramedic", "relative": "relative"}.get(mode, "patient")
            voice = {"stress": stress, "emotions": []} if stress is not None else None
            db.add(Report(id=uid(), visit_id=v.id, created_at=at, speaker=speaker, text=text, language="fr", status="done", analysis=analysis, voice=voice))
            fhir.queue_visit(db, v)
            if vitals:
                m = Vitals(id=uid(), visit_id=v.id, at=at, by="Équipe SMUR 12", **vitals)
                db.add(m)
                fhir.queue_vitals(db, v, m)
            recompute(db, v)
            audit(db, "Démo", v.id, "Patient fictif créé")
        db.commit()
    print(f"{len(CASES)} patients fictifs ajoutés")


if __name__ == "__main__":
    main()
