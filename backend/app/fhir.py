"""FHIR R4: mapping, outgoing queue, and reading back what radiology did."""
import httpx
from sqlalchemy import select

from .config import FHIR_URL
from .db import ImagingOrder, Outbox, Session, Visit, Vitals, iso, now

SYS = "http://triage.local/fhir"
MODALITY = {"XR": ("168537006", "Plain radiography"), "CT": ("77477000", "Computed tomography"),
            "US": ("16310003", "Ultrasonography"), "MR": ("113091000", "Magnetic resonance imaging")}
LOINC = {"hr": ("8867-4", "Heart rate", "/min"), "rr": ("9279-1", "Respiratory rate", "/min"),
         "spo2": ("2708-6", "Oxygen saturation in Arterial blood", "%"), "temp": ("8310-5", "Body temperature", "Cel"),
         "gcs": ("9269-2", "Glasgow coma score total", "{score}")}
ENCOUNTER = {"en_route": "planned", "awaiting_triage": "arrived", "awaiting_care": "triaged",
             "in_care": "in-progress", "closed": "finished"}


def ref(kind: str, id_: str) -> dict:
    return {"reference": f"{kind}/{id_}"}


def client() -> httpx.Client:
    return httpx.Client(base_url=FHIR_URL, timeout=15,
                        headers={"Content-Type": "application/fhir+json", "Cache-Control": "no-cache"})


def queue(db, resource: dict) -> None:
    db.add(Outbox(path=f"{resource['resourceType']}/{resource['id']}", resource=resource))


def queue_visit(db, v: Visit) -> None:
    patient = {"resourceType": "Patient", "id": v.id,
               "identifier": [{"system": f"{SYS}/ticket", "value": v.ticket}],
               "name": [{"text": v.name or "Identité inconnue"}],
               "gender": {"F": "female", "M": "male"}.get(v.sex, "unknown")}
    enc = {"resourceType": "Encounter", "id": v.id, "status": ENCOUNTER[v.status],
           "class": {"system": "http://terminology.hl7.org/CodeSystem/v3-ActCode", "code": "EMER"},
           "subject": ref("Patient", v.id), "period": {"start": iso(v.arrived_at or v.created_at)}}
    level = v.priority or v.proposed
    if level:
        enc["priority"] = {"coding": [{"system": f"{SYS}/french-triage", "code": level}],
                           "text": f"FRENCH {level}" + ("" if v.priority else " (proposition)")}
    if v.proposal.get("complaint"):
        enc["reasonCode"] = [{"text": v.proposal["complaint"]}]
    if v.closed_at:
        enc["period"]["end"] = iso(v.closed_at)
    queue(db, patient)
    queue(db, enc)


def queue_vitals(db, v: Visit, m: Vitals) -> None:
    def obs(key: str, code: str, name: str) -> dict:
        return {"resourceType": "Observation", "id": f"{m.id[:30]}-{key}", "status": "final",
                "category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category", "code": "vital-signs"}]}],
                "code": {"coding": [{"system": "http://loinc.org", "code": code, "display": name}]},
                "subject": ref("Patient", v.id), "encounter": ref("Encounter", v.id), "effectiveDateTime": iso(m.at)}

    def qty(value, unit: str) -> dict:
        return {"value": value, "unit": unit, "system": "http://unitsofmeasure.org", "code": unit}

    for key, (code, name, unit) in LOINC.items():
        if getattr(m, key) is not None:
            queue(db, obs(key, code, name) | {"valueQuantity": qty(getattr(m, key), unit)})
    parts = [("8480-6", "Systolic blood pressure", m.sbp), ("8462-4", "Diastolic blood pressure", m.dbp)]
    if any(p[2] is not None for p in parts):
        queue(db, obs("bp", "85354-9", "Blood pressure panel") | {"component": [
            {"code": {"coding": [{"system": "http://loinc.org", "code": c, "display": n}]}, "valueQuantity": qty(x, "mm[Hg]")}
            for c, n, x in parts if x is not None]})


def queue_order(db, v: Visit, o: ImagingOrder) -> None:
    code, name = MODALITY[o.modality]
    risks = [k for k, x in o.safety.items() if x == "yes"]
    priority = "stat" if o.urgent else "routine"
    queue(db, {"resourceType": "ServiceRequest", "id": o.id, "status": "active", "intent": "order", "priority": priority,
               "category": [{"coding": [{"system": "http://snomed.info/sct", "code": "363679005", "display": "Imaging"}]}],
               "code": {"coding": [{"system": "http://snomed.info/sct", "code": code, "display": name}], "text": o.modality},
               "bodySite": [{"text": o.body_site}], "reasonCode": [{"text": o.reason}],
               "subject": ref("Patient", v.id), "encounter": ref("Encounter", v.id),
               "authoredOn": iso(o.created_at), "requester": {"display": o.ordered_by},
               "note": [{"text": "Risques signalés : " + (", ".join(risks) or "aucun")}]})
    queue(db, {"resourceType": "Task", "id": o.id, "status": "requested", "intent": "order", "priority": priority,
               "code": {"coding": [{"system": f"{SYS}/task", "code": "imaging"}]}, "focus": ref("ServiceRequest", o.id),
               "for": ref("Patient", v.id), "encounter": ref("Encounter", v.id), "authoredOn": iso(o.created_at)})


def flush() -> tuple[bool, bool]:
    """Send queued resources in order. Returns (server reachable, an imaging order was delivered)."""
    orders = False
    with Session() as db, client() as http:
        for item in db.scalars(select(Outbox).where(Outbox.sent_at.is_(None), Outbox.error.is_(None)).order_by(Outbox.id).limit(50)):
            try:
                r = http.put(item.path, json=item.resource)
            except httpx.HTTPError:
                return False, orders
            if r.status_code >= 500 or r.status_code == 429:
                return False, orders
            if r.is_success:
                item.sent_at = now()
                orders = orders or item.path.startswith("Task/")
            else:  # rejected content: keep it visible instead of blocking the queue
                item.error = f"{r.status_code} {r.text[:500]}"
            db.commit()
    return True, orders


TASK_STATUS = {"requested": "requested", "accepted": "scheduled", "in-progress": "in_progress", "completed": "completed"}


def pull_orders() -> list[str]:
    """Read radiology's progress from FHIR. Returns the visits that changed."""
    from datetime import datetime

    changed = []
    with Session() as db, client() as http:
        for o in db.scalars(select(ImagingOrder).where(ImagingOrder.status != "completed")):
            r = http.get(f"Task/{o.id}")
            if r.status_code != 200:
                continue
            task = r.json()
            status = TASK_STATUS.get(task["status"], o.status)
            if status == o.status:
                continue
            start = (task.get("executionPeriod") or {}).get("start")
            if start:
                o.scheduled_at = datetime.fromisoformat(start.replace("Z", "+00:00"))
            o.room = (task.get("owner") or {}).get("display") or o.room
            if status == "completed":
                report = http.get(f"DiagnosticReport/{o.id}")
                if report.status_code != 200:
                    continue  # never show "completed" without its report
                o.result, o.result_at = report.json().get("conclusion"), now()
            o.status = status
            changed.append(o.visit_id)
        db.commit()
    return changed
