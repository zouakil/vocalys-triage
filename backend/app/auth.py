"""Demo accounts, sessions and role checks."""
import hashlib
import hmac
import secrets
import threading
import time
from datetime import timedelta, timezone

from fastapi import Depends, Header, HTTPException
from sqlalchemy import delete, select

from .config import DEMO, LOGIN_TRIES, LOGIN_WAIT, SESSION_HOURS
from .db import Session, Token, User, now

DEMO_PASSWORD = "demo"
DEMO_USERS = [
    ("ambulance", "Équipe SMUR 12", "ambulance"), ("ioa", "Nadia Roche, IOA", "nurse"),
    ("dr.martin", "Dr Claire Martin", "doctor"), ("dr.benali", "Dr Samir Benali", "doctor"),
    ("ide", "Julie Petit, IDE", "ide"), ("as", "Marc Leroy, aide-soignant", "as"),
    ("radio", "Service Radiologie", "radiology"), ("admin", "Administration", "admin"),
]


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    return f"{salt}${hashlib.scrypt(password.encode(), salt=salt.encode(), n=2**14, r=8, p=1).hex()}"


def check_password(password: str, stored: str) -> bool:
    return hmac.compare_digest(hash_password(password, stored.split("$")[0]), stored)


NOBODY = hash_password(secrets.token_hex(8))  # checked for unknown names, so both answers take the same time
_tries: dict[tuple[str, str], list[float]] = {}
_tries_lock = threading.Lock()


def check_tries(key: tuple[str, str]) -> None:
    with _tries_lock:
        recent = _tries[key] = [t for t in _tries.get(key, []) if t > time.monotonic() - LOGIN_WAIT]
        if not recent:
            del _tries[key]
        if len(recent) >= LOGIN_TRIES:
            raise HTTPException(429, "Trop d'essais. Réessayez dans une minute.")


def note_try(key: tuple[str, str], good: bool) -> None:
    with _tries_lock:
        if good:
            _tries.pop(key, None)
        else:
            _tries.setdefault(key, []).append(time.monotonic())


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def ensure_users() -> None:
    with Session() as db:
        have = set(db.scalars(select(User.username)))
        if not DEMO:
            if not have:
                password = temporary_password()
                db.add(User(username="admin", name="Administration", role="admin", password=hash_password(password), must_change=True))
                db.commit()
                print(f"\nPremier compte : identifiant admin, mot de passe provisoire {password}\n", flush=True)
            return
        db.add_all(User(username=u, name=n, role=r, password=hash_password(DEMO_PASSWORD))
                   for u, n, r in DEMO_USERS if u not in have)
        db.commit()


def open_session(db, user: User) -> str:
    token = secrets.token_urlsafe(32)
    db.execute(delete(Token).where(Token.expires_at < now()))
    db.add(Token(hash=digest(token), user_id=user.id, expires_at=now() + timedelta(hours=SESSION_HOURS)))
    return token


def user_for(token: str) -> User | None:
    with Session() as db:
        t = db.get(Token, digest(token))
        if not t:
            return None
        expires = t.expires_at if t.expires_at.tzinfo else t.expires_at.replace(tzinfo=timezone.utc)
        user = db.get(User, t.user_id)
        return user if expires > now() and user.active else None


def close_sessions(db, user_id: str, keep: str | None = None) -> None:
    db.execute(delete(Token).where(Token.user_id == user_id, Token.hash != (digest(keep) if keep else "")))


def temporary_password() -> str:
    letters = "abcdefghjkmnpqrstuvwxyz23456789"  # no look-alike characters: it is read aloud or copied by hand
    return "-".join("".join(secrets.choice(letters) for _ in range(4)) for _ in range(3))


def current_user(authorization: str = Header("")) -> User:
    user = user_for(authorization.removeprefix("Bearer "))
    if not user:
        raise HTTPException(401, "Session expirée, reconnectez-vous")
    return user


def staff(user: User = Depends(current_user)) -> User:
    if user.must_change:
        raise HTTPException(403, "Choisissez d'abord votre nouveau mot de passe")
    return user


def role(*allowed: str):
    def check(user: User = Depends(staff)) -> User:
        if user.role not in allowed:
            raise HTTPException(403, "Action non autorisée pour votre rôle")
        return user
    return check
