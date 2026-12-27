"""Simulated radiology system (RIS). It only knows FHIR and never touches our database."""
import threading
from datetime import datetime, timezone

import httpx
from fastapi import HTTPException

from .fhir import client, ref


_writing = threading.Lock()  # two reports sent together must not overwrite each other


def _call(fn):
    try:
        return fn()
    except httpx.HTTPError as exc:
        raise HTTPException(503, "Serveur FHIR injoignable") from exc


def _text(order: dict, key: str) -> str:
    """One incomplete order must not hide the whole list."""
    return (order.get(key) or [{}])[0].get("text") or "Non précisé"


def worklist() -> list[dict]:
    def load():
        with client() as http:
            entries = []
            # Everything unfinished, however old, then only the latest finished ones.
            for status, pages in (("requested,accepted,in-progress", 50), ("completed", 1)):
                r = http.get("Task", params=[("code", "imaging"), ("status", status), ("_sort", "-_lastUpdated"), ("_count", "100"),
                                             ("_include", "Task:focus"), ("_include", "Task:patient")])
                for page in range(1, pages + 1):
                    r.raise_for_status()
                    bundle = r.json()
                    entries += bundle.get("entry", [])
                    link = next((x["url"] for x in bundle.get("link", []) if x["relation"] == "next"), None)
                    if not link or page == pages:
                        break
                    r = http.get(link)
            return entries

    found = {(e["resource"]["resourceType"], e["resource"]["id"]): e["resource"] for e in _call(load)}
    rows = []
    for (kind, id_), task in found.items():
        order = found.get(("ServiceRequest", id_))
        if kind != "Task" or not order:
            continue
        patient = found.get(("Patient", order["subject"]["reference"].split("/")[1]), {})
        rows.append({
            "id": id_, "status": task["status"], "urgent": order.get("priority") == "stat",
            "modality": order["code"]["text"], "body_site": _text(order, "bodySite"),
            "reason": _text(order, "reasonCode"), "requester": (order.get("requester") or {}).get("display", "Inconnu"),
            "safety": _text(order, "note"), "at": order["authoredOn"],
            "patient": (patient.get("name") or [{}])[0].get("text", "Inconnu"),
            "ticket": (patient.get("identifier") or [{}])[0].get("value", ""),
            "slot": (task.get("executionPeriod") or {}).get("start"), "room": (task.get("owner") or {}).get("display"),
        })
    done = {"completed"}
    return sorted(rows, key=lambda r: (r["status"] in done, not r["urgent"], r["at"]))


def advance(order_id: str, action: str, actor: str, slot: str | None, room: str | None, conclusion: str | None) -> None:
    expected = {"schedule": {"requested"}, "start": {"accepted"}, "report": {"in-progress"}}[action]

    def run():
        with client() as http:
            r = http.get(f"Task/{order_id}")
            if r.status_code != 200:
                raise HTTPException(404, "Demande introuvable")
            task = r.json()
            if task["status"] not in expected:
                raise HTTPException(409, "Cette demande a déjà changé d'état")
            if action == "schedule":
                task |= {"status": "accepted", "executionPeriod": {"start": slot}, "owner": {"display": room}}
            elif action == "start":
                task["status"] = "in-progress"
            else:
                order = http.get(f"ServiceRequest/{order_id}").json()
                http.put(f"DiagnosticReport/{order_id}", json={
                    "resourceType": "DiagnosticReport", "id": order_id, "status": "final", "code": order["code"],
                    "subject": order["subject"], "encounter": order["encounter"], "basedOn": [ref("ServiceRequest", order_id)],
                    "issued": datetime.now(timezone.utc).isoformat(), "resultsInterpreter": [{"display": actor}],
                    "conclusion": conclusion}).raise_for_status()
                task |= {"status": "completed", "output": [{"type": {"text": "report"},
                                                           "valueReference": ref("DiagnosticReport", order_id)}]}
            # If-Match stops two radiology staff from overwriting each other.
            put = http.put(f"Task/{order_id}", json=task, headers={"If-Match": f'W/"{task["meta"]["versionId"]}"'})
            if put.status_code in (409, 412):
                raise HTTPException(409, "Cette demande vient d'être modifiée")
            put.raise_for_status()

    with _writing:
        _call(run)
