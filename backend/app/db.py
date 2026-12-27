"""Database tables."""
import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, object_mapper, relationship, sessionmaker

from .config import DATABASE_URL

engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    **({} if DATABASE_URL.startswith("sqlite") else {"pool_size": 20, "max_overflow": 25}),  # one per request thread, plus workers
    connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {"connect_timeout": 5},
)
Session = sessionmaker(engine, expire_on_commit=False)


def clean(value):
    """PostgreSQL refuses NUL characters and half emojis; drop them instead of losing the patient."""
    if isinstance(value, str):
        return value.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, dict):
        return {k: clean(x) for k, x in value.items()}
    if isinstance(value, list):
        return [clean(x) for x in value]
    return value


@event.listens_for(Session, "before_flush")
def _clean_text(db, *_):
    for obj in [*db.new, *db.dirty]:
        for column in object_mapper(obj).column_attrs:
            if column.key in obj.__dict__:
                value = obj.__dict__[column.key]
                if isinstance(value, (str, dict, list)) and (cleaned := clean(value)) != value:
                    setattr(obj, column.key, cleaned)


def now() -> datetime:
    return datetime.now(timezone.utc)


def uid() -> str:
    return str(uuid.uuid4())


def iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True), dict: JSON, list: JSON}


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    username: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    role: Mapped[str] = mapped_column(String(20))
    password: Mapped[str] = mapped_column(String(200))
    on_duty: Mapped[bool] = mapped_column(Boolean, default=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    must_change: Mapped[bool] = mapped_column(Boolean, default=False)
    specialty: Mapped[str | None] = mapped_column(String(60))
    last_login: Mapped[datetime | None]


def migrate(target) -> None:
    """Add columns introduced after the first version, keeping existing data."""
    wanted = {
        "users": {"active": "BOOLEAN NOT NULL DEFAULT TRUE", "must_change": "BOOLEAN NOT NULL DEFAULT FALSE",
                  "specialty": "VARCHAR(60)", "last_login": "TIMESTAMP WITH TIME ZONE"},
        "visits": {"request_id": "VARCHAR(48)", "decided_on": "VARCHAR(2)"},
        "outbox": {"visit_id": "VARCHAR(36)", "attempts": "INTEGER NOT NULL DEFAULT 0", "retry_at": "TIMESTAMP WITH TIME ZONE"},
    }
    tables = set(inspect(target).get_table_names())
    with target.begin() as conn:
        for table in wanted.keys() & tables:
            have = {c["name"] for c in inspect(conn).get_columns(table)}
            for name in wanted[table].keys() - have:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {wanted[table][name]}"))
                if name == "request_id":
                    conn.execute(text("CREATE UNIQUE INDEX visits_request_id ON visits (request_id)"))
                if name == "decided_on":  # decisions already taken were taken knowing the current proposal
                    conn.execute(text("UPDATE visits SET decided_on = proposed WHERE priority IS NOT NULL"))


class Token(Base):
    __tablename__ = "tokens"
    hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"))
    expires_at: Mapped[datetime]


class Ticket(Base):
    __tablename__ = "tickets"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(default=now)


class Visit(Base):
    """One emergency visit: en_route > awaiting_triage > awaiting_care > in_care > closed."""

    __tablename__ = "visits"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    ticket: Mapped[str] = mapped_column(String(12), unique=True)
    created_at: Mapped[datetime] = mapped_column(default=now)
    arrived_at: Mapped[datetime | None]
    eta_at: Mapped[datetime | None]
    arrival_mode: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), index=True)
    name: Mapped[str | None] = mapped_column(String(120))
    age: Mapped[int | None]
    sex: Mapped[str] = mapped_column(String(1), default="U")
    pregnant: Mapped[str] = mapped_column(String(8), default="unknown")
    allergies: Mapped[str | None] = mapped_column(Text)
    pain: Mapped[int | None]
    immediate: Mapped[bool] = mapped_column(default=False)
    created_by: Mapped[str | None] = mapped_column(String(36))
    request_id: Mapped[str | None] = mapped_column(String(48), unique=True)  # same form sent twice = same patient

    proposed: Mapped[str | None] = mapped_column(String(2))
    proposal: Mapped[dict] = mapped_column(default=dict)
    needs_review: Mapped[bool] = mapped_column(default=True)
    retriage: Mapped[bool] = mapped_column(default=False)

    priority: Mapped[str | None] = mapped_column(String(2))
    priority_by: Mapped[str | None] = mapped_column(String(80))
    priority_at: Mapped[datetime | None]
    decided_on: Mapped[str | None] = mapped_column(String(2))  # proposal shown when the clinician decided
    override_reason: Mapped[str | None] = mapped_column(Text)
    pathway: Mapped[str | None] = mapped_column(String(12))
    doctor_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"))
    location: Mapped[str | None] = mapped_column(String(40))
    disposition: Mapped[str | None] = mapped_column(String(20))
    closing_note: Mapped[str | None] = mapped_column(Text)
    closed_at: Mapped[datetime | None]

    doctor: Mapped[User | None] = relationship()
    reports: Mapped[list["Report"]] = relationship(order_by="Report.created_at")
    vitals: Mapped[list["Vitals"]] = relationship(order_by="Vitals.at")
    orders: Mapped[list["ImagingOrder"]] = relationship(order_by="ImagingOrder.created_at", back_populates="visit")
    tasks: Mapped[list["CareTask"]] = relationship(order_by="CareTask.created_at", back_populates="visit")


class Report(Base):
    """A spoken or typed account. Saved before any AI runs so it can never be lost."""

    __tablename__ = "reports"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    visit_id: Mapped[str] = mapped_column(ForeignKey("visits.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(default=now)
    speaker: Mapped[str] = mapped_column(String(12))
    audio: Mapped[str | None] = mapped_column(String(200))
    text: Mapped[str | None] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(String(12))
    status: Mapped[str] = mapped_column(String(12), default="pending", index=True)
    error: Mapped[str | None] = mapped_column(Text)
    analysis: Mapped[dict | None]
    voice: Mapped[dict | None]


class Vitals(Base):
    __tablename__ = "vitals"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    visit_id: Mapped[str] = mapped_column(ForeignKey("visits.id"), index=True)
    at: Mapped[datetime] = mapped_column(default=now)
    by: Mapped[str] = mapped_column(String(80))
    sbp: Mapped[int | None]
    dbp: Mapped[int | None]
    hr: Mapped[int | None]
    rr: Mapped[int | None]
    spo2: Mapped[int | None]
    temp: Mapped[float | None] = mapped_column(Float)
    gcs: Mapped[int | None]


class ImagingOrder(Base):
    __tablename__ = "imaging_orders"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    visit_id: Mapped[str] = mapped_column(ForeignKey("visits.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(default=now)
    modality: Mapped[str] = mapped_column(String(2))
    body_site: Mapped[str] = mapped_column(String(80))
    reason: Mapped[str] = mapped_column(Text)
    safety: Mapped[dict] = mapped_column(default=dict)
    urgent: Mapped[bool] = mapped_column(default=False)
    ordered_by: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(12), default="requested")
    scheduled_at: Mapped[datetime | None]
    room: Mapped[str | None] = mapped_column(String(40))
    result: Mapped[str | None] = mapped_column(Text)
    result_at: Mapped[datetime | None]
    reviewed_by: Mapped[str | None] = mapped_column(String(80))
    visit: Mapped[Visit] = relationship(back_populates="orders")


class CareTask(Base):
    __tablename__ = "care_tasks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    visit_id: Mapped[str] = mapped_column(ForeignKey("visits.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(default=now)
    kind: Mapped[str] = mapped_column(String(12))
    label: Mapped[str] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(8), default="todo")
    done_by: Mapped[str | None] = mapped_column(String(80))
    done_at: Mapped[datetime | None]
    visit: Mapped[Visit] = relationship(back_populates="tasks")


class Audit(Base):
    __tablename__ = "audit"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(default=now)
    actor: Mapped[str] = mapped_column(String(80))
    visit_id: Mapped[str | None] = mapped_column(String(36), index=True)
    action: Mapped[str] = mapped_column(Text)


class Outbox(Base):
    """FHIR writes, stored with the change itself so an HIS outage loses nothing."""

    __tablename__ = "outbox"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    path: Mapped[str] = mapped_column(String(120))
    visit_id: Mapped[str | None] = mapped_column(String(36), index=True)
    attempts: Mapped[int] = mapped_column(default=0)
    retry_at: Mapped[datetime | None]
    resource: Mapped[dict]
    created_at: Mapped[datetime] = mapped_column(default=now)
    sent_at: Mapped[datetime | None]
    error: Mapped[str | None] = mapped_column(Text)
