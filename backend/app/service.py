"""Shared visit logic: creation, proposals, serialization, and the background workers."""
import logging
import threading
import time
from datetime import timedelta

import httpx
from sqlalchemy import select, update

from . import ai, fhir
from .config import AUDIO_DIR
from .db import (Audit, CareTask, ImagingOrder, Outbox, Report, Session, Ticket, User, Visit, Vitals, iso, now)
from .triage import TARGET_MINUTES, build_proposal, most_urgent, rank

log = logging.getLogger("triage")
VITAL_KEYS = ("sbp", "dbp", "hr", "rr", "spo2", "temp", "gcs")
notify = lambda: None  # replaced by main.py with the WebSocket broadcast


def audit(db, actor: str, visit_id: str | None, action: str) -> None:
    db.add(Audit(actor=actor, visit_id=visit_id, action=action))


def new_ticket(db, mode: str) -> str:
    t = Ticket()
    db.add(t)
    db.flush()
    return f"{'S' if mode == 'ambulance' else 'P'}-{t.id:03d}"


def recompute(db, v: Visit) -> None:
    """Refresh the proposal from everything known. Never touches the clinician's decision."""
    db.flush()
    reports = db.scalars(select(Report).where(Report.visit_id == v.id).order_by(Report.created_at)).all()
    measures = db.scalars(select(Vitals).where(Vitals.visit_id == v.id).order_by(Vitals.at)).all()
    latest = {}
    for m in measures:
        latest |= {k: getattr(m, k) for k in VITAL_KEYS if getattr(m, k) is not None}
    analyses = [r.analysis for r in reports if r.analysis]
    v.proposal = build_proposal({"immediate": v.immediate, "age": v.age, "pain": v.pain}, analyses,
                                [r.voice for r in reports if r.voice], latest)
    v.proposed = v.proposal["level"]
    v.needs_review = not analyses or any(r.status == "failed" for r in reports)
    if v.priority and v.proposed and rank(v.proposed) < rank(v.priority) and v.status != "closed":
        # Alert only on evidence newer than the decision, not on a choice already justified.
        newer = [m for m in measures if v.priority_at and iso(m.at) > iso(v.priority_at)]
        if newer:
            from .triage import vital_rules
            worst = most_urgent(*(lv for m in newer[-1:] for lv, _ in vital_rules({k: getattr(m, k) for k in VITAL_KEYS}, v.age)))
            v.retriage = v.retriage or (worst is not None and rank(worst) < rank(v.priority))


def pick_doctor(db) -> User | None:
    """On-duty doctor with the lightest load, urgent patients counting more."""
    weight = {"1": 6, "2": 4, "3A": 3, "3B": 2, "4": 1, "5": 1}
    doctors = db.scalars(select(User).where(User.role == "doctor", User.on_duty.is_(True), User.active.is_(True)).order_by(User.name)).all()
    load = {d.id: 0 for d in doctors}
    for v in db.scalars(select(Visit).where(Visit.status != "closed", Visit.doctor_id.in_(load))):
        load[v.doctor_id] += weight.get(v.priority, 2)
    return min(doctors, key=lambda d: load[d.id], default=None)


def summary(v: Visit) -> dict:
    ai_state = "none"
    if v.reports:
        states = {r.status for r in v.reports}
        ai_state = "failed" if "failed" in states else "running" if states & {"pending", "processing"} else "done"
    level = v.priority or v.proposed
    target = due = None
    if v.arrived_at and level and v.status in {"awaiting_triage", "awaiting_care"}:
        target = TARGET_MINUTES[level]
        due = iso(v.arrived_at + timedelta(minutes=target))
    return {
        "id": v.id, "ticket": v.ticket, "status": v.status, "name": v.name, "age": v.age, "sex": v.sex,
        "arrival_mode": v.arrival_mode, "created_at": iso(v.created_at), "arrived_at": iso(v.arrived_at),
        "eta_at": iso(v.eta_at), "pain": v.pain, "immediate": v.immediate, "priority": v.priority,
        "proposed": v.proposed, "needs_review": v.needs_review, "retriage": v.retriage, "ai": ai_state,
        "complaint": v.proposal.get("complaint"), "pathway": v.pathway, "location": v.location,
        "doctor": v.doctor.name if v.doctor else None, "doctor_id": v.doctor_id, "due_at": due,
        "disposition": v.disposition, "tasks_open": sum(t.status == "todo" for t in v.tasks),
        "imaging": [{"modality": o.modality, "status": o.status, "reviewed": bool(o.reviewed_by)} for o in v.orders],
    }


def order_json(o: ImagingOrder) -> dict:
    return {"id": o.id, "modality": o.modality, "body_site": o.body_site, "reason": o.reason, "urgent": o.urgent,
            "status": o.status, "ordered_by": o.ordered_by, "created_at": iso(o.created_at), "room": o.room,
            "scheduled_at": iso(o.scheduled_at), "result": o.result, "result_at": iso(o.result_at),
            "reviewed_by": o.reviewed_by, "safety": o.safety}


def task_json(t: CareTask) -> dict:
    return {"id": t.id, "kind": t.kind, "label": t.label, "status": t.status, "created_by": t.created_by,
            "created_at": iso(t.created_at), "done_by": t.done_by, "done_at": iso(t.done_at)}


def detail(db, v: Visit) -> dict:
    events = db.scalars(select(Audit).where(Audit.visit_id == v.id).order_by(Audit.id.desc()).limit(60))
    return summary(v) | {
        "pregnant": v.pregnant, "allergies": v.allergies, "proposal": v.proposal, "priority_by": v.priority_by,
        "priority_at": iso(v.priority_at), "override_reason": v.override_reason, "closing_note": v.closing_note,
        "reports": [{"id": r.id, "speaker": r.speaker, "at": iso(r.created_at), "text": r.text, "language": r.language,
                     "status": r.status, "error": r.error, "voice": r.voice, "has_audio": bool(r.audio),
                     "atmist": (r.analysis or {}).get("atmist")} for r in v.reports],
        "vitals": [{"at": iso(m.at), "by": m.by} | {k: getattr(m, k) for k in VITAL_KEYS} for m in reversed(v.vitals)],
        "orders": [order_json(o) for o in v.orders], "tasks": [task_json(t) for t in v.tasks],
        "timeline": [{"at": iso(e.at), "actor": e.actor, "action": e.action} for e in events],
    }


# ---------- background work ----------

def process_next() -> bool:
    """Analyse one waiting report. Any failure leaves the patient in the queue for manual triage."""
    with Session() as db:
        r = db.scalars(select(Report).join(Visit, Visit.id == Report.visit_id).where(Report.status == "pending")
                       .order_by(Visit.immediate.desc(), Report.created_at).limit(1)).first()
        if not r:
            return False
        v = db.get(Visit, r.visit_id)
        r.status, r.error = "processing", None
        rid, vid, speaker, audio, text, lang, voice = r.id, v.id, r.speaker, r.audio, r.text, r.language, r.voice
        age, sex, pain = v.age, v.sex, v.pain
        db.commit()
    notify()

    analysis = error = None
    try:
        wav = AUDIO_DIR / f"{rid}.wav"
        if audio and not wav.exists():
            try:
                ai.to_wav(AUDIO_DIR / audio, wav)
            except Exception:
                if not text:  # a transcript already read back to the patient is enough to continue
                    raise
                log.exception("audio unreadable for %s", rid)
        if not text or (voice is None and wav.exists()):
            if not text:
                text, lang = ai.transcribe(wav, lang)
            if speaker == "patient":  # only the patient's own voice says anything about the patient
                try:
                    voice = ai.vocal_distress(wav)
                except Exception:
                    log.exception("voice analysis skipped for %s", rid)
            with Session() as db:  # keep the transcript even if the next step fails
                db.execute(update(Report).where(Report.id == rid).values(text=text, language=lang, voice=voice))
                db.commit()
            notify()
        analysis = ai.structure(text, speaker, age, sex, pain)
    except Exception as exc:
        log.exception("analysis failed for %s", rid)
        error = str(exc)[:400] or type(exc).__name__

    with Session() as db:
        r, v = db.get(Report, rid), db.get(Visit, vid)
        r.status, r.error, r.analysis = ("failed", error, r.analysis) if error else ("done", None, analysis)
        recompute(db, v)
        audit(db, "Système", vid, "Analyse IA échouée : triage manuel requis" if error else f"Analyse IA terminée : proposition {v.proposed}")
        fhir.queue_visit(db, v)
        db.commit()
    notify()
    return True


fhir_online = False


def fhir_cycle() -> None:
    global fhir_online
    try:
        fhir_online, delivered = fhir.flush()
        if delivered:  # radiology can only see an order once it is in FHIR
            notify()
        changed = fhir.pull_orders() if fhir_online else []
    except httpx.HTTPError:
        fhir_online, changed = False, []
    if changed:
        with Session() as db:
            for vid in changed:
                audit(db, "RIS", vid, "Radiologie : statut de l'examen mis à jour")
            db.commit()
        notify()


def fhir_state() -> dict:
    with Session() as db:
        rows = db.execute(select(Outbox.error).where(Outbox.sent_at.is_(None))).all()
    return {"online": fhir_online, "waiting": sum(r[0] is None for r in rows), "rejected": sum(r[0] is not None for r in rows)}


def start_workers() -> None:
    with Session() as db:  # resume anything interrupted by a restart
        db.execute(update(Report).where(Report.status == "processing").values(status="pending"))
        db.commit()

    def warm_up() -> None:
        for load in (ai.warm_whisper, ai.warm_emotion):  # so the first patient does not wait for the models
            try:
                load()
            except Exception:
                log.exception("model not loaded")

    def loop(fn, idle: float, before=lambda: None):
        before()
        while True:
            try:
                busy = fn()
            except Exception:
                log.exception("worker error")
                busy = False
            if not busy:
                time.sleep(idle)

    threading.Thread(target=loop, args=(process_next, 1, warm_up), daemon=True).start()
    threading.Thread(target=loop, args=(fhir_cycle, 2), daemon=True).start()
