"""HTTP API, live updates, and the built interface."""
import asyncio
import json
import tempfile
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import delete, exists, or_, select, update
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import contains_eager

from . import admin, ai, config, fhir, ris, service
from .auth import (NOBODY, check_password, check_tries, close_sessions, current_user, digest, ensure_users, hash_password, note_try,
                   open_session, role, staff, user_for)
from .db import Base, CareTask, ImagingOrder, Outbox, Report, Session, Token, User, Visit, Vitals, clean, engine, migrate, iso, now, uid
from .service import audit, detail, order_json, recompute, summary, task_json
from .triage import imaging_blocks, rank, recorded_risks

sockets: dict[WebSocket, str] = {}  # live connection -> its session token


@asynccontextmanager
async def lifespan(app: FastAPI):
    config.AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(engine)
    migrate(engine)
    ensure_users()
    loop = asyncio.get_running_loop()

    waiting = False

    async def broadcast():
        nonlocal waiting
        await asyncio.sleep(0.3)  # several changes at once make one refresh, not one each for every screen
        waiting = False
        check, service.sessions_changed = service.sessions_changed, False
        for ws, token in list(sockets.items()):
            try:
                if check and not await asyncio.to_thread(user_for, token):
                    await ws.close(4401)
                    sockets.pop(ws, None)
                    continue
                await ws.send_text("changed")  # no patient data here; clients refetch with their own rights
            except Exception:
                sockets.pop(ws, None)

    def schedule():
        nonlocal waiting
        if not waiting:
            waiting = True
            loop.create_task(broadcast())

    service.notify = lambda: loop.call_soon_threadsafe(schedule)
    if config.BACKGROUND:
        service.start_workers()
    yield


app = FastAPI(title="Triage urgences (prototype)", lifespan=lifespan, **({} if config.DEMO else {"docs_url": None, "redoc_url": None, "openapi_url": None}))
app.include_router(admin.router)


CSP = (b"default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; "
       b"media-src 'self' blob:; connect-src 'self' ws: wss:; frame-ancestors 'none'")


class Guard:
    """Refuse oversized requests before receiving them, and add basic browser protections."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = dict(scope["headers"])
        size = headers.get(b"content-length", b"0")
        if b"transfer-encoding" in headers or not size.isdigit() or int(size) > config.MAX_AUDIO_BYTES + 2**20:
            return await JSONResponse({"detail": "Envoi trop volumineux"}, 413, {"Connection": "close"})(scope, receive, send)

        async def protected(message):
            if message["type"] == "http.response.start":
                message["headers"] = [*message.get("headers", []), (b"x-content-type-options", b"nosniff"),
                                      (b"x-frame-options", b"DENY"), (b"referrer-policy", b"no-referrer")]
                if scope["path"] not in ("/docs", "/redoc"):
                    message["headers"].append((b"content-security-policy", CSP))
            await send(message)
        await self.app(scope, receive, protected)


app.add_middleware(Guard)


@app.exception_handler(DataError)
@app.exception_handler(RequestValidationError)
def invalid(request: Request, exc: Exception):
    return JSONResponse({"detail": "Certaines valeurs sont invalides."}, 422)


Level = Literal["1", "2", "3A", "3B", "4", "5"]


def load(db, visit_id: str) -> Visit:
    v = db.get(Visit, visit_id)
    if not v:
        raise HTTPException(404, "Dossier introuvable")
    return v


def load_locked(db, visit_id: str) -> Visit:
    v = service.lock_visit(db, visit_id)
    if not v:
        raise HTTPException(404, "Dossier introuvable")
    return v


def load_open(db, visit_id: str) -> Visit:
    v = load_locked(db, visit_id)
    if v.status == "closed":
        raise HTTPException(409, "Ce dossier est clôturé")
    return v


def finish(db, v: Visit) -> dict:
    fhir.queue_visit(db, v)
    db.commit()
    service.notify()
    db.refresh(v)
    return detail(db, v)


# ---------- session ----------

class Login(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=200)


@app.post("/api/login")
def login(body: Login, request: Request):
    name = clean(body.username).strip().lower()
    key = (name, request.client.host if request.client else "")
    check_tries(key)
    with Session() as db:
        user = db.scalar(select(User).where(User.username == name))
    good = check_password(clean(body.password), user.password if user else NOBODY) and user is not None
    note_try(key, good)
    if not good:
        raise HTTPException(401, "Identifiant ou mot de passe incorrect")
    if not user.active:
        raise HTTPException(403, "Ce compte est désactivé. Contactez l'administration.")
    with Session() as db:
        u = db.get(User, user.id, with_for_update={"key_share": True})
        if u.password != user.password or not u.active:  # reset or deactivated in the meantime
            raise HTTPException(401, "Identifiant ou mot de passe incorrect")
        u.last_login = now()
        token = open_session(db, u)
        db.commit()
    return {"token": token, "name": user.name, "role": user.role, "id": user.id, "must_change": user.must_change}


@app.post("/api/logout")
def logout(user: User = Depends(current_user), authorization: str = Header("")):
    with Session() as db:
        db.execute(delete(Token).where(Token.hash == digest(authorization.removeprefix("Bearer "))))
        db.commit()
    return {"ok": True}


class PasswordIn(BaseModel):
    current: str
    new: str = Field(min_length=8, max_length=200)


@app.post("/api/password")
def change_password(body: PasswordIn, user: User = Depends(current_user), authorization: str = Header("")):
    if not check_password(body.current, user.password):
        raise HTTPException(422, "Le mot de passe actuel est incorrect")
    if body.new == body.current or body.new.lower() == user.username:
        raise HTTPException(422, "Choisissez un mot de passe différent de l'ancien et de l'identifiant")
    with Session() as db:
        u = db.get(User, user.id)
        u.password, u.must_change = hash_password(body.new), False
        close_sessions(db, u.id, keep=authorization.removeprefix("Bearer "))
        audit(db, user.name, None, "Mot de passe personnel changé")
        db.commit()
    return {"ok": True}


@app.get("/api/me")
def me(user: User = Depends(current_user)):
    return {"name": user.name, "role": user.role, "id": user.id}


@app.get("/api/health")
def health():
    return {"fhir": service.fhir_state(), "demo": config.DEMO}


@app.websocket("/api/ws")
async def ws(socket: WebSocket):
    await socket.accept()
    try:
        token = await asyncio.wait_for(socket.receive_text(), 5)
        if not await asyncio.to_thread(user_for, token):
            return await socket.close(4401)
        sockets[socket] = token
        while True:
            await socket.receive_text()
    except (WebSocketDisconnect, asyncio.TimeoutError):
        pass
    finally:
        sockets.pop(socket, None)


# ---------- intake ----------

class VitalsIn(BaseModel):
    sbp: int | None = Field(None, ge=0, le=300)
    dbp: int | None = Field(None, ge=0, le=200)
    hr: int | None = Field(None, ge=0, le=300)
    rr: int | None = Field(None, ge=0, le=100)
    spo2: int | None = Field(None, ge=0, le=100)
    temp: float | None = Field(None, ge=20, le=45)
    gcs: int | None = Field(None, ge=3, le=15)

    def empty(self) -> bool:
        return all(x is None for x in self.model_dump().values())


def add_report(db, v: Visit, speaker: str, audio: UploadFile | None, text: str | None,
               transcribed: bool = False, language: str | None = None) -> None:
    """`transcribed` means the text already contains what the recording says."""
    text = (text or "").strip()[:6000] or None
    raw = audio.file.read(config.MAX_AUDIO_BYTES + 1) if audio else b""
    if len(raw) > config.MAX_AUDIO_BYTES:
        raise HTTPException(413, "Enregistrement trop volumineux")
    if not raw and not text:
        return
    if raw and text and not transcribed:  # separate written note: keep both, the audio still needs transcribing
        db.add(Report(id=uid(), visit_id=v.id, speaker=speaker, text=text))
        text = None
    r = Report(id=uid(), visit_id=v.id, speaker=speaker, text=text, language=language or None)
    if raw:
        try:
            config.AUDIO_DIR.mkdir(parents=True, exist_ok=True)
            (config.AUDIO_DIR / f"{r.id}.raw").write_bytes(raw)
            r.audio = f"{r.id}.raw"
        except OSError:  # the patient matters more than the recording
            service.log.exception("recording not saved")
            audit(db, "Système", v.id, "Enregistrement vocal non sauvegardé")
            if not text:
                r.status, r.error = "failed", "Enregistrement vocal non sauvegardé : interrogez le patient"
    db.add(r)


slots = threading.BoundedSemaphore(config.TRANSCRIBE_SLOTS)


@app.post("/api/transcribe")
def transcribe(audio: UploadFile = File(), language: str = Form("fr", max_length=12)):
    """Read a recording back to the person who made it. Local model; nothing is kept."""
    if not slots.acquire(blocking=False):  # never let previews use up the threads the emergency button needs
        raise HTTPException(429, "Beaucoup de demandes en ce moment. Vous pouvez envoyer votre enregistrement tel quel.")
    try:
        return read_back(audio, language)
    finally:
        slots.release()


def read_back(audio: UploadFile, language: str) -> dict:
    raw = audio.file.read(config.MAX_AUDIO_BYTES + 1)
    if len(raw) > config.MAX_AUDIO_BYTES:
        raise HTTPException(413, "Enregistrement trop volumineux")
    with tempfile.TemporaryDirectory(prefix="triage_stt_", ignore_cleanup_errors=True) as tmp:
        source, wav = Path(tmp) / "in.raw", Path(tmp) / "out.wav"
        source.write_bytes(raw)
        try:
            ai.to_wav(source, wav)
            text, language = ai.transcribe(wav, language)
        except ai.NoSpeech as exc:
            raise HTTPException(422, "Aucune parole détectée. Recommencez plus près du micro ou écrivez votre message.") from exc
        except Exception as exc:
            service.log.exception("preview transcription failed")
            raise HTTPException(503, "Transcription indisponible pour le moment. Vous pouvez quand même envoyer l'enregistrement.") from exc
    return {"text": text, "language": language}


@app.post("/api/intake", status_code=201)
def intake(speaker: Literal["patient", "relative"] = Form("patient"), name: str = Form("", max_length=120),
           age: int | None = Form(None, ge=0, le=120), sex: Literal["F", "M", "U"] = Form("U"),
           pregnant: Literal["yes", "no", "unknown"] = Form("unknown"), allergies: str = Form("", max_length=500),
           pain: int | None = Form(None, ge=0, le=10), immediate: bool = Form(False), text: str = Form(""),
           transcribed: bool = Form(False), language: str = Form("", max_length=12), audio: UploadFile | None = File(None),
           request_id: str = Form("", max_length=48, pattern=r"^[A-Za-z0-9-]*$")):
    """Public kiosk. It can create a visit but never read one. The same request_id always gives the same ticket."""
    known = select(Visit.ticket).where(Visit.request_id == request_id)
    if request_id:
        with Session() as db:
            if ticket := db.scalar(known):
                return {"ticket": ticket}
    try:
        return create_visit(speaker, name, age, sex, pregnant, allergies, pain, immediate, text, transcribed, language, audio, request_id)
    except IntegrityError:  # the first copy was being saved at the same instant
        with Session() as db:
            if request_id and (ticket := db.scalar(known)):
                return {"ticket": ticket}
        raise


def create_visit(speaker, name, age, sex, pregnant, allergies, pain, immediate, text, transcribed, language, audio, request_id) -> dict:
    if not immediate and not audio and not text.strip():
        raise HTTPException(422, "Décrivez le problème à la voix ou par écrit")
    with Session() as db:
        mode = "relative" if speaker == "relative" else "walk_in"
        v = Visit(id=uid(), ticket=service.new_ticket(db, mode), arrival_mode=mode, status="awaiting_triage",
                  arrived_at=now(), name=name.strip() or None, age=age, sex=sex, pregnant=pregnant,
                  allergies=allergies.strip() or None, pain=pain, immediate=immediate, request_id=request_id or None, proposal={})
        db.add(v)
        db.flush()
        add_report(db, v, speaker, audio, text, transcribed, language)
        recompute(db, v)
        audit(db, "Borne", v.id, "Alerte immédiate" if immediate else "Arrivée enregistrée à la borne")
        fhir.queue_visit(db, v)
        db.commit()
        service.notify()
        return {"ticket": v.ticket}


@app.post("/api/ambulance", status_code=201)
def ambulance(user: User = Depends(role("ambulance")), name: str = Form("", max_length=120),
              age: int | None = Form(None, ge=0, le=120), sex: Literal["F", "M", "U"] = Form("U"),
              eta: int = Form(10, ge=0, le=240), immediate: bool = Form(False), vitals: str = Form("{}"),
              text: str = Form(""), transcribed: bool = Form(False), language: str = Form("", max_length=12), audio: UploadFile | None = File(None)):
    try:
        measures = VitalsIn(**json.loads(vitals))
    except (ValidationError, ValueError, TypeError) as exc:
        raise HTTPException(422, "Constantes hors limites") from exc
    if not immediate and not audio and not text.strip():
        raise HTTPException(422, "Ajoutez une transmission vocale ou écrite")
    with Session() as db:
        v = Visit(id=uid(), ticket=service.new_ticket(db, "ambulance"), arrival_mode="ambulance", status="en_route",
                  eta_at=now() + timedelta(minutes=eta), name=name.strip() or None, age=age, sex=sex,
                  immediate=immediate, created_by=user.id, proposal={})
        db.add(v)
        db.flush()
        if audio or text.strip():
            add_report(db, v, "paramedic", audio, text, transcribed, language)
        fhir.queue_visit(db, v)
        if not measures.empty():
            m = Vitals(id=uid(), visit_id=v.id, at=now(), by=user.name, **measures.model_dump())
            db.add(m)
            fhir.queue_vitals(db, v, m)
        recompute(db, v)
        audit(db, user.name, v.id, f"Pré-alerte envoyée, arrivée prévue dans {eta} min")
        db.commit()
        service.notify()
        return summary(v)


@app.get("/api/ambulance")
def my_transports(user: User = Depends(role("ambulance"))):
    with Session() as db:
        q = select(Visit).where(Visit.created_by == user.id, Visit.created_at > now() - timedelta(hours=12))
        return [summary(v) for v in db.scalars(q.order_by(Visit.created_at.desc()))]


@app.post("/api/visits/{visit_id}/arrived")
def arrived(visit_id: str, user: User = Depends(role("ambulance", "nurse", "doctor"))):
    with Session() as db:
        v = load_open(db, visit_id)
        if user.role == "ambulance" and v.created_by != user.id:
            raise HTTPException(403, "Ce transport n'est pas le vôtre")
        if v.status != "en_route":
            raise HTTPException(409, "Arrivée déjà enregistrée")
        v.arrived_at, v.status = now(), "awaiting_care" if v.priority else "awaiting_triage"
        audit(db, user.name, v.id, "Arrivée aux urgences")
        finish(db, v)
        return summary(v)


# ---------- triage and care ----------

@app.get("/api/visits")
def visits(closed: bool = False, user: User = Depends(role("nurse", "doctor"))):
    with Session() as db:
        q = select(Visit).options(*service.FOR_LISTS)
        # A result that arrives after the patient has left stays on the working list until a doctor reads it.
        unread = exists().where(ImagingOrder.visit_id == Visit.id, ImagingOrder.status == "completed", ImagingOrder.reviewed_by.is_(None))
        q = (q.where(Visit.status == "closed").order_by(Visit.closed_at.desc()).limit(100) if closed
             else q.where(or_(Visit.status != "closed", unread)))
        rows = [summary(v) for v in db.scalars(q)]
    if not closed:
        rows.sort(key=lambda s: (service.queue_rank(s), s["arrived_at"] or s["eta_at"] or s["created_at"]))
    return rows


@app.get("/api/visits/{visit_id}")
def visit(visit_id: str, user: User = Depends(role("nurse", "doctor"))):
    with Session() as db:
        return detail(db, load(db, visit_id))


@app.get("/api/doctors")
def doctors(user: User = Depends(role("nurse", "doctor"))):
    with Session() as db:
        best = service.pick_doctor(db)
        return [{"id": d.id, "name": d.name, "suggested": bool(best and best.id == d.id),
                 "specialty": d.specialty, "on_duty": d.on_duty,
                 "patients": len(db.scalars(select(Visit.id).where(Visit.doctor_id == d.id, Visit.status != "closed")).all())}
                for d in db.scalars(select(User).where(User.role == "doctor", User.active.is_(True)).order_by(User.name))]


class Identity(BaseModel):
    name: str | None = Field(None, max_length=120)
    age: int | None = Field(None, ge=0, le=120)
    sex: Literal["F", "M", "U"]
    pregnant: Literal["yes", "no", "unknown"]
    allergies: str | None = Field(None, max_length=500)


@app.patch("/api/visits/{visit_id}")
def edit_identity(visit_id: str, body: Identity, user: User = Depends(role("nurse", "doctor"))):
    with Session() as db:
        v = load_open(db, visit_id)
        for key, value in body.model_dump().items():
            setattr(v, key, value)
        recompute(db, v)
        audit(db, user.name, v.id, "Identité mise à jour")
        return finish(db, v)


@app.post("/api/visits/{visit_id}/vitals")
def add_vitals(visit_id: str, body: VitalsIn, user: User = Depends(role("nurse", "doctor", "ide"))):
    if body.empty():
        raise HTTPException(422, "Saisissez au moins une constante")
    with Session() as db:
        v = load_open(db, visit_id)
        m = Vitals(id=uid(), visit_id=v.id, at=now(), by=user.name, **body.model_dump())
        db.add(m)
        fhir.queue_visit(db, v)
        fhir.queue_vitals(db, v, m)
        recompute(db, v)
        audit(db, user.name, v.id, "Constantes enregistrées" + (" : réévaluation nécessaire" if v.retriage else ""))
        result = finish(db, v)
        return result if user.role != "ide" else {"retriage": v.retriage}


class TriageIn(BaseModel):
    priority: Level
    pathway: Literal["resus", "doctor", "nurse"]
    doctor_id: str | None = None
    location: str | None = Field(None, max_length=40)
    reason: str | None = Field(None, max_length=500)
    seen: str | None = None  # priority_at shown on the screen: refuses to overwrite a colleague's newer decision


@app.post("/api/visits/{visit_id}/triage")
def validate_triage(visit_id: str, body: TriageIn, user: User = Depends(role("nurse", "doctor"))):
    if body.priority == "1" and body.pathway == "nurse":
        raise HTTPException(422, "Une urgence vitale doit être vue par un médecin")
    with Session() as db:
        service.lock_staff(db)
        v = load_open(db, visit_id)
        if "seen" in body.model_fields_set and body.seen != iso(v.priority_at):
            raise HTTPException(409, f"{v.priority_by} vient de décider la priorité {v.priority}. Vérifiez avant de la changer.")
        reason = (body.reason or "").strip() or None
        if v.proposed and rank(body.priority) > rank(v.proposed) and not reason:
            raise HTTPException(422, f"Priorité moins urgente que la proposition ({v.proposed}) : justification obligatoire")
        doctor = db.get(User, body.doctor_id) if body.doctor_id else (service.pick_doctor(db) if body.pathway != "nurse" else None)
        if doctor and (doctor.role != "doctor" or not doctor.active):
            raise HTTPException(422, "Médecin invalide")
        first = v.priority is None
        v.priority, v.priority_by, v.priority_at, v.override_reason = body.priority, user.name, now(), reason
        v.decided_on = v.proposed
        v.pathway, v.doctor_id, v.location, v.retriage = body.pathway, doctor.id if doctor else None, body.location, False
        if v.status == "awaiting_triage":
            v.status = "awaiting_care"
        audit(db, user.name, v.id, f"{'Triage validé' if first else 'Priorité réévaluée'} : {body.priority}"
              + (f", {doctor.name}" if doctor else "") + (f". Motif : {reason}" if reason else ""))
        return finish(db, v)


@app.post("/api/visits/{visit_id}/start")
def start_care(visit_id: str, user: User = Depends(role("doctor"))):
    with Session() as db:
        service.lock_staff(db)
        if not db.get(User, user.id).active:
            raise HTTPException(401, "Session expirée, reconnectez-vous")
        v = load_open(db, visit_id)
        if v.status != "awaiting_care":
            raise HTTPException(409, "Le patient doit être arrivé et trié")
        v.status, v.doctor_id = "in_care", user.id
        audit(db, user.name, v.id, "Prise en charge médicale débutée")
        return finish(db, v)


class CloseIn(BaseModel):
    disposition: Literal["home", "admitted", "transferred", "left"]
    note: str = Field("", max_length=2000)


@app.post("/api/visits/{visit_id}/close")
def close(visit_id: str, body: CloseIn, user: User = Depends(role("doctor", "nurse"))):
    with Session() as db:
        v = load_open(db, visit_id)
        if user.role == "nurse" and body.disposition != "left":
            simple = service.nurse_can_discharge(v)
            if body.disposition != "home" or not simple:
                raise HTTPException(403, "La sortie doit être signée par un médecin (un infirmier peut signer un retour à domicile de niveau 4 ou 5, en soins infirmiers, sans imagerie)")
            if not body.note.strip():
                raise HTTPException(422, "Notez les soins et les conseils donnés")
        if body.disposition != "left":
            if v.status == "en_route" or not v.priority:
                raise HTTPException(409, "Ce patient n'a pas encore été évalué : validez d'abord le tri")
            if v.retriage:
                raise HTTPException(409, "Ce patient s'est aggravé : réévaluez sa priorité avant la sortie")
            if any(t.status == "todo" for t in v.tasks) and not body.note.strip():
                raise HTTPException(409, "Un soin demandé n'est pas fait : précisez la suite dans la note")
            if any(o.status == "completed" and not o.reviewed_by for o in v.orders):
                raise HTTPException(409, "Un compte rendu d'imagerie n'a pas été lu")
            if any(o.status != "completed" for o in v.orders) and not body.note.strip():
                raise HTTPException(409, "Un examen est encore en cours : précisez la suite dans la note")
        v.status, v.disposition, v.closing_note, v.closed_at = "closed", body.disposition, body.note.strip() or None, now()
        audit(db, user.name, v.id, "Dossier clôturé")
        return finish(db, v)


class TextIn(BaseModel):
    text: str | None = Field(None, max_length=6000)


@app.post("/api/reports/{report_id}/analyse")
def reanalyse(report_id: str, body: TextIn, user: User = Depends(role("nurse", "doctor"))):
    """Retry after a failure, optionally with a transcript corrected by staff."""
    with Session() as db:
        r = db.get(Report, report_id)
        if not r:
            raise HTTPException(404, "Transmission introuvable")
        v = load_open(db, r.visit_id)
        db.refresh(r)
        if r.status in {"pending", "processing"}:
            raise HTTPException(409, "Analyse déjà en cours")
        if body.text and body.text.strip():
            r.text = body.text.strip()
            audit(db, user.name, v.id, "Transcription corrigée")
        r.status = "pending"
        return finish(db, v)


@app.get("/api/reports/{report_id}/audio")
def audio(report_id: str, user: User = Depends(role("nurse", "doctor"))):
    with Session() as db:
        r = db.get(Report, report_id)
        if not r or not r.audio:
            raise HTTPException(404, "Audio introuvable")
        wav = config.AUDIO_DIR / f"{r.id}.wav"
        if not wav.exists():
            raise HTTPException(404, "Audio en cours de préparation")
        audit(db, user.name, r.visit_id, "Enregistrement écouté")
        db.commit()
        return FileResponse(wav, media_type="audio/wav")


# ---------- imaging ----------

class OrderIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    modality: Literal["XR", "CT", "US", "MR"]
    body_site: str = Field(min_length=2, max_length=80)
    reason: str = Field(min_length=3, max_length=500)
    urgent: bool = False
    safety: dict[str, Literal["yes", "no"]] = {}


@app.post("/api/visits/{visit_id}/orders")
def order_imaging(visit_id: str, body: OrderIn, user: User = Depends(role("nurse", "doctor"))):
    with Session() as db:
        v = load_open(db, visit_id)
        if user.role == "nurse" and body.modality != "XR":
            raise HTTPException(403, "Scanner, échographie et IRM : prescription médicale requise")
        recorded = recorded_risks(v.pregnant, v.allergies)
        missing, risks = imaging_blocks(body.modality, v.sex, v.age, body.safety, recorded)
        if missing:
            raise HTTPException(422, "Sécurité à vérifier : " + ", ".join(missing))
        denied = [k for k in recorded if body.safety.get(k) == "no"]
        if denied:
            what = " et ".join({"pregnancy": "une grossesse possible", "contrast": "une allergie au produit de contraste"}[k] for k in denied)
            raise HTTPException(409, f"Le dossier indique {what}. Répondez « Oui », ou corrigez le dossier s'il est faux.")
        if risks and user.role != "doctor":
            raise HTTPException(403, "Risque signalé (" + ", ".join(risks) + ") : décision médicale requise")
        if any(o.status != "completed" and o.modality == body.modality and o.body_site.lower() == body.body_site.lower() for o in v.orders):
            raise HTTPException(409, "Cet examen est déjà demandé")
        o = ImagingOrder(id=uid(), visit_id=v.id, ordered_by=user.name, created_at=now(), status="requested", **body.model_dump())
        db.add(o)
        audit(db, user.name, v.id, f"Imagerie demandée : {body.modality} {body.body_site}")
        fhir.queue_visit(db, v)
        fhir.queue_order(db, v, o)
        return finish(db, v)


@app.post("/api/orders/{order_id}/review")
def review(order_id: str, user: User = Depends(role("doctor"))):
    with Session() as db:
        o = db.get(ImagingOrder, order_id)
        if not o or o.status != "completed":
            raise HTTPException(409, "Compte rendu non disponible")
        load_locked(db, o.visit_id)
        o.reviewed_by = user.name
        audit(db, user.name, o.visit_id, "Compte rendu d'imagerie lu")
        return finish(db, o.visit)


@app.post("/api/orders/{order_id}/resend")
def resend(order_id: str, user: User = Depends(role("nurse", "doctor"))):
    """Try again what the hospital system refused for this patient."""
    with Session() as db:
        o = db.get(ImagingOrder, order_id)
        if not o:
            raise HTTPException(404, "Demande introuvable")
        db.execute(update(Outbox).where(Outbox.visit_id == o.visit_id, Outbox.sent_at.is_(None)).values(error=None, retry_at=None))
        audit(db, user.name, o.visit_id, "Demande d'imagerie renvoyée")
        db.commit()
        return detail(db, load(db, o.visit_id))


@app.get("/api/ris/worklist")
def ris_worklist(user: User = Depends(role("radiology"))):
    return ris.worklist()


class RisIn(BaseModel):
    slot: datetime | None = None
    room: str | None = Field(None, max_length=40)
    conclusion: str | None = Field(None, max_length=4000)


@app.post("/api/ris/{order_id}/{action}")
def ris_action(order_id: str, action: Literal["schedule", "start", "report"], body: RisIn,
               user: User = Depends(role("radiology"))):
    if action == "schedule" and not (body.slot and body.slot.tzinfo and (body.room or "").strip()):
        raise HTTPException(422, "Indiquez l'heure et la salle")
    if action == "report" and not (body.conclusion or "").strip():
        raise HTTPException(422, "La conclusion est obligatoire")
    ris.advance(order_id, action, user.name, iso(body.slot), body.room, body.conclusion)
    service.notify()
    return {"ok": True}


# ---------- care team ----------

IDE_ONLY = {"medication", "vitals", "dressing"}


class TaskIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    kind: Literal["medication", "vitals", "dressing", "transport", "comfort"]
    label: str = Field(min_length=3, max_length=300)


@app.post("/api/visits/{visit_id}/tasks")
def add_task(visit_id: str, body: TaskIn, user: User = Depends(role("nurse", "doctor"))):
    if body.kind == "medication" and user.role != "doctor":
        raise HTTPException(403, "Un médicament doit être prescrit par un médecin")
    with Session() as db:
        v = load_open(db, visit_id)
        db.add(CareTask(id=uid(), visit_id=v.id, created_by=user.name, **body.model_dump()))
        audit(db, user.name, v.id, f"Soin demandé : {body.label}")
        return finish(db, v)


@app.get("/api/tasks")
def tasks(user: User = Depends(role("ide", "as", "nurse"))):
    with Session() as db:
        q = select(CareTask).join(Visit).options(contains_eager(CareTask.visit)).where(Visit.status != "closed")
        if user.role == "as":
            q = q.where(CareTask.kind.not_in(IDE_ONLY))
        rows = [task_json(t) | {"visit_id": t.visit_id, "ticket": t.visit.ticket, "name": t.visit.name, "age": t.visit.age,
                                "location": t.visit.location, "priority": t.visit.priority, "allergies": t.visit.allergies}
                for t in db.scalars(q)]
    return sorted(rows, key=lambda t: (t["status"] == "done", rank(t["priority"]), t["created_at"]))


@app.post("/api/tasks/{task_id}/done")
def task_done(task_id: str, user: User = Depends(role("ide", "as", "nurse"))):
    with Session() as db:
        t = db.get(CareTask, task_id, with_for_update=True)
        if not t or t.status != "todo":
            raise HTTPException(409, "Soin déjà réalisé")
        if user.role == "as" and t.kind in IDE_ONLY:
            raise HTTPException(403, "Ce soin relève d'un infirmier")
        t.status, t.done_by, t.done_at = "done", user.name, now()
        audit(db, user.name, t.visit_id, f"Soin réalisé : {t.label}")
        db.commit()
        service.notify()
        return {"ok": True}


@app.get("/api/board")
def board(user: User = Depends(staff)):
    """Wall display: ticket numbers only, no names or medical reasons."""
    keep = ("ticket", "status", "arrival_mode", "priority", "location", "arrived_at", "eta_at", "due_at", "imaging", "retriage")
    with Session() as db:
        rows = [summary(v) for v in db.scalars(select(Visit).options(*service.FOR_LISTS).where(Visit.status != "closed"))]
    rows.sort(key=lambda s: (service.queue_rank(s), s["arrived_at"] or s["eta_at"] or ""))
    return [{k: s[k] for k in keep} for s in rows]


@app.get("/{path:path}", include_in_schema=False)
def interface(path: str):
    if path.startswith("api/"):
        raise HTTPException(404, "Adresse inconnue")
    target = (config.DIST_DIR / path).resolve()
    if path and target.is_file() and target.is_relative_to(config.DIST_DIR.resolve()):
        return FileResponse(target)
    index = config.DIST_DIR / "index.html"
    if not index.exists():
        raise HTTPException(404, "Interface non compilée : lancez npm run build dans frontend")
    return FileResponse(index, headers={"Cache-Control": "no-cache"})
