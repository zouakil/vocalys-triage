"""Staff administration. This role manages accounts and never sees medical records."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from . import service
from .auth import close_sessions, hash_password, role, temporary_password
from .db import Audit, Session, User, Visit, iso, uid

router = APIRouter(prefix="/api/admin")
admin_only = role("admin")
Role = Literal["nurse", "doctor", "ide", "as", "ambulance", "radiology", "admin"]
LABEL = {"nurse": "Infirmier de tri", "doctor": "Médecin", "ide": "Infirmier de soins", "as": "Aide-soignant",
         "ambulance": "Ambulancier", "radiology": "Radiologie", "admin": "Administration"}


class PersonIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    role: Role
    specialty: str | None = Field(None, max_length=60)
    on_duty: bool = True


class NewPerson(PersonIn):
    username: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{1,39}$")


class PersonEdit(PersonIn):
    active: bool = True


def person(u: User, patients: int = 0) -> dict:
    return {"id": u.id, "username": u.username, "name": u.name, "role": u.role, "specialty": u.specialty, "on_duty": u.on_duty,
            "active": u.active, "must_change": u.must_change, "last_login": iso(u.last_login), "patients": patients}


def find(db, user_id: str) -> User:
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(404, "Personne introuvable")
    return u


def clean(body: PersonIn) -> tuple[str, str | None]:
    name = body.name.strip()
    if len(name) < 2:
        raise HTTPException(422, "Le nom est obligatoire")
    return name, ((body.specialty or "").strip() or None) if body.role == "doctor" else None


@router.get("/staff")
def list_staff(me: User = Depends(admin_only)):
    with Session() as db:
        load = dict(db.execute(select(Visit.doctor_id, func.count()).where(Visit.status != "closed", Visit.doctor_id.is_not(None))
                               .group_by(Visit.doctor_id)).all())
        return [person(u, load.get(u.id, 0)) for u in db.scalars(select(User).order_by(User.name))]


@router.post("/staff", status_code=201)
def add_person(body: NewPerson, me: User = Depends(admin_only)):
    name, specialty = clean(body)
    password = temporary_password()
    with Session() as db:
        u = User(id=uid(), username=body.username, name=name, role=body.role, specialty=specialty, on_duty=body.on_duty,
                 active=True, must_change=True, password=hash_password(password))
        db.add(u)
        service.audit(db, me.name, None, f"Compte créé : {name} ({body.username}), {LABEL[body.role]}")
        try:
            db.commit()
        except IntegrityError as exc:
            raise HTTPException(409, "Cet identifiant est déjà utilisé") from exc
        result = person(u) | {"password": password}
    service.notify()
    return result


@router.patch("/staff/{user_id}")
def edit_person(user_id: str, body: PersonEdit, me: User = Depends(admin_only)):
    name, specialty = clean(body)
    with Session() as db:
        service.lock_staff(db)
        if not db.get(User, me.id).active:
            raise HTTPException(401, "Session expirée, reconnectez-vous")
        u = find(db, user_id)
        if u.id == me.id and (not body.active or body.role != "admin"):
            raise HTTPException(409, "Vous ne pouvez pas désactiver votre propre compte ni retirer votre rôle")
        changes = []
        if u.name != name:
            changes.append(f"nom « {name} »")
        if u.role != body.role:
            changes.append(f"rôle {LABEL[u.role]} → {LABEL[body.role]}")
        if u.specialty != specialty:
            changes.append(f"spécialité {specialty or 'retirée'}")
        if u.on_duty != body.on_duty:
            changes.append("en service" if body.on_duty else "hors service")
        if u.active != body.active:
            changes.append("compte réactivé" if body.active else "compte désactivé")
        old = u.name
        lost_access = (u.active and not body.active) or u.role != body.role
        stops_treating = u.role == "doctor" and lost_access
        u.name, u.role, u.specialty, u.on_duty, u.active = name, body.role, specialty, body.on_duty, body.active
        db.flush()
        if stops_treating:  # no patient may be left with a doctor who can no longer log in
            for v in db.scalars(select(Visit).where(Visit.doctor_id == u.id, Visit.status != "closed").order_by(Visit.id).with_for_update()).all():
                other = service.pick_doctor(db)
                if not other:
                    raise HTTPException(409, "Ce médecin suit des patients et aucun autre médecin n'est en service")
                v.doctor_id = other.id
                db.flush()
                service.audit(db, me.name, v.id, f"Patient réattribué de {old} à {other.name}")
        if lost_access:
            close_sessions(db, u.id)
            service.sessions_changed = True
        if changes:
            service.audit(db, me.name, None, f"{old} : " + ", ".join(changes))
        db.commit()
        result = person(u)
    service.notify()
    return result


@router.post("/staff/{user_id}/reset")
def reset_password(user_id: str, me: User = Depends(admin_only)):
    if user_id == me.id:
        raise HTTPException(409, "Changez votre propre mot de passe depuis « Mon compte »")
    password = temporary_password()
    with Session() as db:
        u = db.get(User, find(db, user_id).id, with_for_update={"key_share": True}, populate_existing=True)
        u.password, u.must_change = hash_password(password), True
        close_sessions(db, u.id)
        service.sessions_changed = True
        service.audit(db, me.name, None, f"{u.name} : mot de passe réinitialisé")
        db.commit()
    service.notify()
    return {"password": password}


@router.get("/log")
def account_log(me: User = Depends(admin_only)):
    with Session() as db:  # visit_id is empty only for account events, so no medical information appears here
        rows = db.scalars(select(Audit).where(Audit.visit_id.is_(None)).order_by(Audit.id.desc()).limit(200))
        return [{"id": a.id, "at": iso(a.at), "actor": a.actor, "action": a.action} for a in rows]
