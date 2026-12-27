import { useEffect, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { Check } from "lucide-react";
import { type Me, type Summary, clock, minutes, send, span, useLive, useNow } from "./api";
import { ARRIVAL, Button, Field, MODALITY, Notice, ORDER_STATUS, Priority, Tag, type VitalDraft, VitalInputs, useAction, vitalBody } from "./ui";

export const TASK: Record<string, string> = { medication: "Médicament", vitals: "Constantes", dressing: "Pansement", transport: "Accompagnement", comfort: "Confort" };
type CareItem = { id: string; visit_id: string; kind: string; label: string; status: string; created_by: string; created_at: string; done_by: string | null; done_at: string | null; ticket: string; name: string | null; age: number | null; location: string | null; priority: Summary["priority"]; allergies: string | null };

export function Care({ me }: { me: Me }) {
  const { data, error, reload } = useLive<CareItem[]>("/tasks");
  const todo = data?.filter((t) => t.status === "todo"), done = data?.filter((t) => t.status === "done");
  return <main className="mx-auto w-full max-w-4xl p-4"><h1 className="mb-4 text-2xl font-bold">Soins à réaliser {todo && <span className="nums text-mute">({todo.length})</span>}</h1>
    {error && <Notice>{error}</Notice>}
    {todo?.length === 0 && <p className="card p-8 text-center text-mute">Aucun soin en attente. Les nouvelles demandes apparaissent ici automatiquement.</p>}
    <ul className="space-y-3"><AnimatePresence initial={false}>{todo?.map((t) => <CareRow key={t.id} t={t} me={me} reload={reload} />)}</AnimatePresence></ul>
    {!!done?.length && <><h2 className="mb-2 mt-8 font-semibold">Réalisés</h2><ul className="card divide-y divide-line">{done.map((t) => <li key={t.id} className="flex flex-wrap gap-x-3 px-4 py-2 text-sm"><b>{t.ticket}</b>{t.label}<span className="ml-auto text-mute">{t.done_by}, {clock(t.done_at)}</span></li>)}</ul></>}
  </main>;
}
function CareRow({ t, me, reload }: { t: CareItem; me: Me; reload: () => void }) {
  const { busy, error, run } = useAction();
  const [vitals, setVitals] = useState<VitalDraft>({});
  const measure = t.kind === "vitals" && me.role !== "as";
  return <motion.li layout="position" initial={{ opacity: 0, y: 16 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, x: 60 }} transition={{ type: "spring", stiffness: 420, damping: 38 }} className="card p-4"><div className="flex flex-wrap items-start gap-4"><Priority level={t.priority} /><div className="min-w-0 flex-1">
    <p className="text-lg font-semibold">{t.label}</p><p className="text-sm">{t.ticket}, {t.name ?? "Identité inconnue"}{t.age !== null && `, ${t.age} ans`}. <b>{t.location ?? "Salle d'attente"}</b></p>
    <p className="text-sm text-mute">{TASK[t.kind]}, demandé par {t.created_by} à {clock(t.created_at)}</p>
    {t.kind === "medication" && <p className={`mt-1 text-sm font-semibold ${t.allergies ? "text-alert" : "text-warn"}`}>{t.allergies ? `Allergies : ${t.allergies}` : "Allergies non renseignées : à vérifier"}</p>}</div>
    <Button kind="primary" disabled={busy || (measure && !Object.keys(vitalBody(vitals)).length)} onClick={() => run(async () => { if (measure) await send(`/visits/${t.visit_id}/vitals`, vitalBody(vitals)); await send(`/tasks/${t.id}/done`); reload(); })}><Check size={18} /> {measure ? "Enregistrer" : "Fait"}</Button></div>
    {measure && <div className="mt-4"><VitalInputs value={vitals} onChange={setVitals} /></div>}{error && <div className="mt-3"><Notice>{error}</Notice></div>}</motion.li>;
}

type RisRow = { id: string; status: string; urgent: boolean; modality: string; body_site: string; reason: string; requester: string; safety: string; at: string; patient: string; ticket: string; slot: string | null; room: string | null };
const RIS_STATUS: Record<string, string> = { requested: "À planifier", accepted: "Planifié", "in-progress": "En cours", completed: "Terminé" };
export function Radiology() {
  const { data, error, reload } = useLive<RisRow[]>("/ris/worklist");
  const [id, setId] = useState<string | null>(null);
  const row = data?.find((r) => r.id === id);
  // Pick the first request once, then stay on it: the panel must never switch patient by itself.
  const first = data?.find((r) => r.status !== "completed")?.id;
  useEffect(() => { if (!id && first) setId(first); }, [id, first]);
  return <main className="mx-auto w-full max-w-6xl p-4"><h1 className="text-2xl font-bold">Radiologie</h1><p className="mb-4 text-mute">Demandes reçues des urgences par FHIR.</p>
    {error && <Notice>{error}</Notice>}{data?.length === 0 && <p className="card p-8 text-center text-mute">Aucune demande d'imagerie.</p>}
    {!!data?.length && <div className="grid items-start gap-5 lg:grid-cols-[1fr_24rem]"><ul className="card divide-y divide-line overflow-hidden">{data.map((r) => <li key={r.id}><button onClick={() => setId(r.id)} aria-current={r.id === row?.id} className={`flex w-full flex-wrap items-center gap-3 p-4 text-left ${r.id === row?.id ? "bg-tint" : "hover:bg-paper"} ${r.status === "completed" ? "text-mute" : ""}`}>
      <span className="min-w-0 flex-1"><b>{MODALITY[r.modality]}, {r.body_site}</b><span className="block text-sm">{r.ticket}, {r.patient}</span></span>{r.urgent && <Tag tone="alert">Urgent</Tag>}<Tag tone={r.status === "completed" ? "ok" : r.status === "requested" ? "warn" : "info"}>{RIS_STATUS[r.status] ?? r.status}{r.status === "accepted" && ` ${clock(r.slot)}`}</Tag></button></li>)}</ul>
      {row && <RisPanel key={row.id + row.status} r={row} reload={reload} />}</div>}</main>;
}
function RisPanel({ r, reload }: { r: RisRow; reload: () => void }) {
  const { busy, error, run } = useAction();
  const soon = new Date(Date.now() + 10 * 60000 - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  const [slot, setSlot] = useState(soon), [room, setRoom] = useState(""), [text, setText] = useState("");
  const act = (action: string, body = {}) => run(async () => { await send(`/ris/${r.id}/${action}`, body); reload(); });
  return <section className="rise card space-y-4 p-5"><h2 className="text-xl font-bold">{MODALITY[r.modality]}, {r.body_site}</h2>
    <dl className="grid grid-cols-[6rem_1fr] gap-y-1 text-sm"><dt className="text-mute">Patient</dt><dd>{r.patient} ({r.ticket})</dd><dt className="text-mute">Indication</dt><dd>{r.reason}</dd><dt className="text-mute">Demandeur</dt><dd>{r.requester}, {clock(r.at)}</dd>{r.room && <><dt className="text-mute">Salle</dt><dd>{r.room}, {clock(r.slot)}</dd></>}</dl>
    <Notice tone={r.safety.endsWith("aucun") ? "info" : "alert"}>{r.safety}</Notice>
    {r.status === "requested" && <><Field label="Créneau"><input type="datetime-local" className="field" value={slot} onChange={(e) => setSlot(e.target.value)} /></Field><Field label="Salle"><input className="field" placeholder="ex. Radio 2" value={room} onChange={(e) => setRoom(e.target.value)} /></Field>
      <Button kind="primary" className="w-full" disabled={busy || !slot || !room.trim()} onClick={() => act("schedule", { slot: new Date(slot).toISOString(), room })}>Réserver le créneau</Button></>}
    {r.status === "accepted" && <Button kind="primary" className="w-full" disabled={busy} onClick={() => act("start")}>Commencer l'examen</Button>}
    {r.status === "in-progress" && <><Field label="Conclusion du compte rendu"><textarea className="field min-h-32" value={text} onChange={(e) => setText(e.target.value)} /></Field><Button kind="primary" className="w-full" disabled={busy || !text.trim()} onClick={() => act("report", { conclusion: text })}>Signer et envoyer</Button></>}
    {r.status === "completed" && <Notice tone="ok">Compte rendu transmis aux urgences.</Notice>}{error && <Notice>{error}</Notice>}</section>;
}

type BoardRow = Pick<Summary, "ticket" | "status" | "arrival_mode" | "priority" | "location" | "arrived_at" | "eta_at" | "due_at" | "imaging" | "retriage">;
export function Board() {
  const { data, error } = useLive<BoardRow[]>("/board"), now = useNow();
  const cols: [string, string][] = [["en_route", "En route"], ["awaiting_triage", "À trier"], ["awaiting_care", "Attend un soignant"], ["in_care", "Pris en charge"]];
  return <main className="p-4">{error && <Notice>{error}</Notice>}<div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">{cols.map(([s, title]) => { const rows = data?.filter((v) => v.status === s) ?? []; return <section key={s}>
    <h2 className="mb-3 flex justify-between border-b-2 border-ink pb-2 text-xl font-bold">{title}<span className="nums">{rows.length}</span></h2><ul className="space-y-2">{rows.map((v) => { const img = v.imaging.at(-1); return <motion.li key={v.ticket} layoutId={v.ticket} initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ type: "spring", stiffness: 260, damping: 30 }} className="card flex items-center gap-3 p-3"><Priority level={v.priority} />
      <div className="min-w-0"><b className="nums text-xl">{v.ticket}</b><p className="text-sm text-mute">{s === "en_route" ? `Arrivée ${clock(v.eta_at)}` : v.location ?? ARRIVAL[v.arrival_mode]}</p>{v.retriage && <Tag tone="alert">À réévaluer</Tag>}{img && <Tag>{MODALITY[img.modality]} : {ORDER_STATUS[img.status].toLowerCase()}</Tag>}</div>
      {v.arrived_at && <span className={`nums ml-auto text-sm font-semibold ${v.due_at && Date.parse(v.due_at) < now ? "text-alert" : ""}`}>{span(minutes(v.arrived_at, now))}</span>}</motion.li>; })}</ul></section>; })}</div></main>;
}
