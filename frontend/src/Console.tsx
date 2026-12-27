import { type ReactNode, useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { AnimatePresence, motion } from "motion/react";
import { AlertTriangle, ArrowLeft, HeartPulse, Loader2, Search, Volume2 } from "lucide-react";
import { type Detail, type Imaging, type Level, type Me, type Report, type Summary, clock, minutes, plain, request, send, span, useLive, useNow } from "./api";
import { ARRIVAL, Button, Choice, Field, LEVELS, LEVEL_COLOR, LEVEL_NAME, MODALITY, Notice, ORDER_STATUS, PATHWAY, Priority, Tag, VITALS, type VitalDraft, VitalInputs, useAction, vitalBody } from "./ui";
import { TASK } from "./Teams";

type Tab = "triage" | "mine" | "all" | "closed";
const EXIT: Record<string, string> = { home: "Retour à domicile", admitted: "Hospitalisation", transferred: "Transfert", left: "Parti sans attendre" };

export function Console({ me }: { me: Me }) {
  const { id } = useParams(), go = useNavigate(), now = useNow();
  const doctor = me.role === "doctor";
  const [tab, setTab] = useState<Tab>(doctor ? "mine" : "triage"), [q, setQ] = useState("");
  const { data, error, reload } = useLive<Summary[]>(tab === "closed" ? "/visits?closed=true" : "/visits");
  const mine = (v: Summary) => v.doctor_id === me.id, untriaged = (v: Summary) => v.status !== "closed" && (!v.priority || v.retriage);
  const inTab = (v: Summary) => (tab === "triage" ? untriaged(v) : tab === "mine" ? mine(v) : true);
  const rows = data?.filter(inTab).filter((v) => plain(`${v.ticket} ${v.name ?? ""} ${v.complaint ?? ""}`).includes(plain(q)));
  const count = (f: (v: Summary) => boolean) => (tab === "closed" || !data ? "" : ` ${data.filter(f).length}`);
  const tabs: [Tab, string][] = [...(doctor ? [["mine", `Mes patients${count(mine)}`]] : []) as [Tab, string][], ["triage", `À trier${count(untriaged)}`], ["all", `Tous${count(() => true)}`], ["closed", "Sortis"]];
  return <main className="grid flex-1 lg:min-h-0 lg:grid-cols-[25rem_1fr] lg:grid-rows-[minmax(0,1fr)]">
    <section className={`flex min-h-0 flex-col border-r border-line bg-white ${id ? "hidden lg:flex" : ""}`}>
      <div className="space-y-3 border-b border-line p-3"><div role="tablist" className="flex gap-1 text-sm">{tabs.map(([t, l]) => <button key={t} role="tab" aria-selected={tab === t} onClick={() => setTab(t)} className={`nums relative flex-1 whitespace-nowrap rounded-xl px-2 py-2 font-semibold transition-colors duration-200 ${tab === t ? "text-white" : "hover:bg-tint"}`}>{tab === t && <motion.span layoutId="tab" className="absolute inset-0 rounded-xl bg-brand" transition={{ type: "spring", stiffness: 420, damping: 36 }} />}<span className="relative">{l}</span></button>)}</div>
        <label className="relative block"><span className="sr-only">Rechercher</span><Search size={16} className="absolute left-3 top-3 text-mute" /><input className="field pl-9" placeholder="Nom, numéro ou motif" value={q} onChange={(e) => setQ(e.target.value)} /></label></div>
      {error && <div className="p-3"><Notice>{error}</Notice></div>}
      <motion.ul layoutScroll className="relative min-h-0 flex-1 divide-y divide-line overflow-y-auto"><AnimatePresence initial={false}>{rows?.map((v) => <Row key={v.id} v={v} now={now} active={v.id === id} open={() => go(`/dossiers/${v.id}`)} />)}</AnimatePresence>
        {rows?.length === 0 && <li className="p-8 text-center text-mute">{q ? "Aucun dossier ne correspond." : tab === "mine" ? "Aucun patient ne vous est attribué." : "Aucun dossier ici."}</li>}</motion.ul></section>
    <section className={`relative min-h-0 overflow-y-auto ${id ? "" : "hidden lg:block"}`}>{id ? <Case key={id} id={id} me={me} now={now} changed={reload} back={() => go("/dossiers")} /> : <p className="p-16 text-center text-lg text-mute">Choisissez un patient dans la liste.</p>}</section>
  </main>;
}

function Row({ v, now, active, open }: { v: Summary; now: number; active: boolean; open: () => void }) {
  const late = v.due_at && Date.parse(v.due_at) < now;
  const unread = v.imaging.some((i) => i.status === "completed" && !i.reviewed);
  return <motion.li layout="position" initial={{ opacity: 0, x: -24 }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0 }} transition={{ type: "spring", stiffness: 420, damping: 38 }}><button onClick={open} aria-current={active} className={`flex w-full gap-3 p-3 text-left transition-colors ${active ? "bg-tint" : "hover:bg-paper"}`}>
    <span className={`h-10 rounded-xl ${!v.priority && v.proposed === "1" || v.retriage ? "ring-alert" : ""}`}><Priority level={v.priority ?? v.proposed} proposed={!v.priority} /></span><span className="min-w-0 flex-1">
      <span className="flex justify-between gap-2"><b className="truncate">{v.name ?? "Identité inconnue"}</b><span className={`nums shrink-0 text-sm ${late ? "font-bold text-alert" : "text-mute"}`}>{v.status === "closed" ? EXIT[v.disposition ?? ""] : v.arrived_at ? span(minutes(v.arrived_at, now)) : `arrive ${clock(v.eta_at)}`}</span></span>
      <span className="block truncate text-sm">{v.complaint ?? (v.ai === "running" ? "Analyse en cours…" : "Motif à recueillir")}</span>
      <span className="mt-1 flex flex-wrap items-center gap-1 text-xs text-mute"><span className="nums">{v.ticket}</span><span>{v.age !== null && `${v.age} ans, `}{ARRIVAL[v.arrival_mode].toLowerCase()}</span>
        {v.immediate && !v.priority && <Tag tone="alert">Alerte immédiate</Tag>}{v.retriage && <Tag tone="alert">Aggravation : réévaluer</Tag>}{v.needs_review && v.ai !== "running" && !v.priority && <Tag tone="alert">À évaluer manuellement</Tag>}
        {late && <Tag tone="alert">Délai dépassé</Tag>}{unread && <Tag tone="warn">Imagerie à lire</Tag>}</span></span></button></motion.li>;
}

// The button that opened a form disappears: move the keyboard to its first field.
const focusFirst = (e: HTMLElement | null) => { e?.querySelector<HTMLElement>("input, select, textarea")?.focus(); };
const Block = ({ title, aside, children }: { title: string; aside?: ReactNode; children: ReactNode }) =>
  <section className="card p-4"><div className="mb-3 flex items-center justify-between gap-3"><h2 className="font-semibold">{title}</h2>{aside}</div>{children}</section>;

function Case({ id, me, now, changed, back }: { id: string; me: Me; now: number; changed: () => void; back: () => void }) {
  const { data: v, error, reload } = useLive<Detail>(`/visits/${id}`);
  const refresh = async () => { await reload(); changed(); };
  const start = useAction();
  if (!v) return <div className="p-10 text-center text-mute">{error ? <Notice>{error}</Notice> : "Chargement du dossier…"}</div>;
  const open = v.status !== "closed", doctor = me.role === "doctor";
  return <div className="rise space-y-4 p-4 xl:p-6">
    <button className="flex items-center gap-1 font-medium text-brand lg:hidden" onClick={back}><ArrowLeft size={18} /> Liste</button>
    <header className="flex flex-wrap items-center gap-4"><Priority big level={v.priority ?? v.proposed} proposed={!v.priority} />
      <div className="min-w-0 flex-1"><h1 className="text-2xl font-bold wrap-anywhere">{v.name ?? "Identité inconnue"}</h1><p className="text-mute">{v.ticket}{v.age !== null && `, ${v.age} ans`}{v.sex !== "U" && (v.sex === "F" ? ", femme" : ", homme")}, {ARRIVAL[v.arrival_mode].toLowerCase()}{v.arrived_at ? `, sur place depuis ${span(minutes(v.arrived_at, now))}` : `, attendu à ${clock(v.eta_at)}`}</p>
        <p className="text-sm">{v.priority ? <>Priorité {v.priority} validée par {v.priority_by} à {clock(v.priority_at)}. {v.pathway && PATHWAY[v.pathway]}{v.doctor && `, ${v.doctor}`}{v.location && `, ${v.location}`}</> : <b>{v.proposed ? "Proposition automatique, à valider" : "Priorité à définir"}</b>}</p></div>
      {open && v.status === "en_route" && <Button disabled={start.busy} onClick={() => start.run(async () => { await send(`/visits/${id}/arrived`); await refresh(); })}>Patient arrivé</Button>}
      {doctor && v.status === "awaiting_care" && <Button kind="primary" disabled={start.busy} onClick={() => start.run(async () => { await send(`/visits/${id}/start`); await refresh(); })}>Prendre en charge</Button>}</header>
    {(error || start.error) && <Notice>{start.error ?? error}</Notice>}
    {v.retriage && <Notice>De nouvelles informations sont plus graves que la priorité actuelle{v.proposed && ` : proposition ${v.proposed}`}. Réévaluez ce patient.</Notice>}
    {v.reports.some((r) => r.status === "failed") && <Notice>L'analyse automatique a échoué. Évaluez ce patient directement.</Notice>}
    {!open && <Notice tone="info">{EXIT[v.disposition ?? ""]}. {v.closing_note}</Notice>}
    <div className="grid items-start gap-4 xl:grid-cols-2"><div className="space-y-4">
      {v.reports.map((r) => <ReportBlock key={r.id} r={r} open={open} refresh={refresh} />)}
      {v.reports.length === 0 && <Notice tone="warn">Aucun récit : le patient a demandé une aide immédiate.</Notice>}
      <Proposal v={v} /><VitalsBlock v={v} open={open} refresh={refresh} /><IdentityBlock v={v} open={open} refresh={refresh} />
    </div><div className="space-y-4">
      {open && <Decision key={v.priority_at ?? "new"} v={v} refresh={refresh} />}
      <ImagingBlock v={v} me={me} open={open} refresh={refresh} /><TasksBlock v={v} doctor={doctor} open={open} refresh={refresh} />
      {open && <CloseBlock v={v} doctor={doctor} refresh={refresh} />}
      <Block title="Historique"><ol className="space-y-1 text-sm">{v.timeline.map((e, i) => <li key={i} className="grid grid-cols-[3rem_1fr] gap-2"><span className="nums text-mute">{clock(e.at)}</span><span>{e.action} <span className="text-mute">({e.actor})</span></span></li>)}</ol></Block>
    </div></div></div>;
}
type P = { v: Detail; refresh: () => Promise<void> };

const SPEAKER: Record<string, string> = { patient: "Récit du patient", relative: "Récit d'un proche", paramedic: "Transmission de l'ambulancier" };
const ORIGIN: Record<string, string> = { patient: "Déclaré par le patient", relative: "Information indirecte", paramedic: "Observé par un professionnel" };
const ATMIST: [string, string][] = [["time", "Heure"], ["mechanism", "Mécanisme"], ["injuries", "Lésions"], ["signs", "Signes"], ["treatment", "Traitement"]];
function ReportBlock({ r, open, refresh }: { r: Report; open: boolean; refresh: () => Promise<void> }) {
  const [draft, setDraft] = useState<string | null>(null), [url, setUrl] = useState<string | null>(null);
  const { busy, error, run } = useAction();
  useEffect(() => () => { if (url) URL.revokeObjectURL(url); }, [url]);
  const running = r.status === "pending" || r.status === "processing";
  return <Block title={SPEAKER[r.speaker]} aside={<Tag tone={r.speaker === "paramedic" ? "ok" : "info"}>{ORIGIN[r.speaker]}</Tag>}>
    {draft === null ? <p className="text-lg leading-relaxed">{r.text ? `« ${r.text} »` : running ? "Transcription en cours…" : "Transcription indisponible."}</p> : <textarea className="field min-h-28" value={draft} onChange={(e) => setDraft(e.target.value)} />}
    {running && <p className="mt-2 flex items-center gap-2 text-sm text-brand"><Loader2 size={16} className="animate-spin" /> Analyse en cours. Vous pouvez déjà trier ce patient.</p>}
    {r.speaker === "paramedic" && r.atmist && <dl className="mt-3 grid grid-cols-[6rem_1fr] gap-y-1 border-t border-line pt-3 text-sm">{ATMIST.filter(([k]) => r.atmist![k]).map(([k, l]) => <div key={k} className="contents"><dt className="text-mute">{l}</dt><dd>{r.atmist![k]}</dd></div>)}</dl>}
    {r.voice && <p className="mt-3 border-t border-line pt-3 text-sm"><b>Tension vocale {r.voice.stress > 0.75 ? "marquée" : r.voice.stress > 0.4 ? "modérée" : "faible"}</b>{r.voice.emotions[0] && ` (${r.voice.emotions.map((e) => `${e.label} ${Math.round(e.score * 100)} %`).join(", ")})`}. Indice secondaire : une voix calme n'exclut pas une urgence.</p>}
    {error && <div className="mt-3"><Notice>{error}</Notice></div>}
    <div className="mt-3 flex flex-wrap gap-2 text-sm">{r.has_audio && !url && <Button disabled={busy} onClick={() => run(async () => setUrl(URL.createObjectURL(await (await request(`/reports/${r.id}/audio`)).blob())))}><Volume2 size={16} /> Écouter</Button>}{url && <audio controls src={url} />}
      {open && !running && (draft === null ? <><Button onClick={() => setDraft(r.text ?? "")}>Corriger le texte</Button>{r.status === "failed" && <Button disabled={busy} onClick={() => run(async () => { await send(`/reports/${r.id}/analyse`); await refresh(); })}>Relancer l'analyse</Button>}</>
        : <><Button kind="primary" disabled={busy || !draft.trim()} onClick={() => run(async () => { await send(`/reports/${r.id}/analyse`, { text: draft }); setDraft(null); await refresh(); })}>Enregistrer et réanalyser</Button><Button onClick={() => setDraft(null)}>Annuler</Button></>)}</div></Block>;
}

const SOURCE: Record<string, string> = { ia: "IA", regle: "Règle", constante: "Constante", alerte: "Alerte", voix: "Voix" };
function Proposal({ v }: { v: Detail }) {
  const p = v.proposal;
  if (!p.reasons?.length) return null;
  return <Block title="Pourquoi cette proposition" aside={p.level && <Tag>Niveau {p.level}</Tag>}>
    {p.red_flags.length > 0 && <p className="mb-3 flex gap-2 font-semibold text-alert"><AlertTriangle size={20} className="shrink-0" /> {p.red_flags.join(", ")}</p>}
    <ul className="space-y-2 text-sm">{p.reasons.map((r, i) => <li key={i} className="grid grid-cols-[2rem_5rem_1fr] gap-2"><b className="nums">{r.level}</b><span className="text-mute">{SOURCE[r.source]}</span><span>{r.text}</span></li>)}</ul>
    {p.questions.length > 0 && <div className="mt-4 border-t border-line pt-3"><h3 className="mb-1 text-sm font-semibold">À demander</h3><ul className="list-inside list-disc text-sm">{p.questions.map((q) => <li key={q}>{q}</li>)}</ul></div>}</Block>;
}

function VitalsBlock({ v, open, refresh }: P & { open: boolean }) {
  const [edit, setEdit] = useState(false), [d, setD] = useState<VitalDraft>({});
  const { busy, error, run } = useAction(), last = v.vitals[0];
  return <Block title="Constantes" aside={open && !edit && <Button className="text-sm" onClick={() => setEdit(true)}><HeartPulse size={16} /> Saisir</Button>}>
    {last ? <><dl className="grid grid-cols-4 gap-3">{VITALS.map(([k, l, u]) => { const x = last[k as keyof typeof last]; return x !== null && <div key={k}><dt className="text-xs text-mute">{l}</dt><dd className="nums text-xl font-bold">{x}<span className="ml-1 text-xs font-normal text-mute">{u}</span></dd></div>; })}</dl><p className="mt-2 text-xs text-mute">{last.by}, {clock(last.at)}{v.vitals.length > 1 && `. ${v.vitals.length} relevés`}</p></> : !edit && <p className="text-sm text-warn">Aucune constante. À mesurer avant de valider le tri.</p>}
    {edit && <div ref={focusFirst} className="mt-3 space-y-3"><VitalInputs value={d} onChange={setD} />{error && <Notice>{error}</Notice>}<div className="flex gap-2"><Button kind="primary" disabled={busy || !Object.keys(vitalBody(d)).length} onClick={() => run(async () => { await send(`/visits/${v.id}/vitals`, vitalBody(d)); setD({}); setEdit(false); await refresh(); })}>Enregistrer</Button><Button onClick={() => setEdit(false)}>Annuler</Button></div></div>}</Block>;
}

function IdentityBlock({ v, open, refresh }: P & { open: boolean }) {
  const current = () => ({ name: v.name ?? "", age: v.age?.toString() ?? "", sex: v.sex, pregnant: v.pregnant, allergies: v.allergies ?? "" });
  const [edit, setEdit] = useState(false), [f, setF] = useState(current), [from, setFrom] = useState("");
  const changed = edit && from !== JSON.stringify(current());
  const { busy, error, run } = useAction();
  return <Block title="Identité et terrain" aside={open && !edit && <Button className="text-sm" onClick={() => { setF(current()); setFrom(JSON.stringify(current())); setEdit(true); }}>Modifier</Button>}>
    {!edit ? <dl className="grid grid-cols-[7rem_1fr] gap-y-1 text-sm"><dt className="text-mute">Allergies</dt><dd className={v.allergies ? "font-semibold text-alert wrap-anywhere" : ""}>{v.allergies ?? "Non renseignées"}</dd><dt className="text-mute">Douleur</dt><dd>{v.pain === null ? "Non évaluée" : `${v.pain}/10`}</dd>{v.sex !== "M" && <><dt className="text-mute">Grossesse</dt><dd>{{ yes: "Possible ou confirmée", no: "Non" }[v.pregnant] ?? "Non renseignée"}</dd></>}</dl>
      : <div ref={focusFirst} className="space-y-3">{changed && <Notice tone="warn">Un collègue vient de modifier cette fiche{v.allergies ? `. Allergies enregistrées : ${v.allergies}` : ""}. Vérifiez avant d'enregistrer.</Notice>}<div className="grid grid-cols-[1fr_5rem] gap-3"><Field label="Nom"><input className="field" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field><Field label="Âge"><input className="field" inputMode="numeric" value={f.age} onChange={(e) => setF({ ...f, age: e.target.value.replace(/\D/g, "") })} /></Field></div>
        <div className="grid grid-cols-2 gap-3"><Field label="Sexe"><select className="field" value={f.sex} onChange={(e) => setF({ ...f, sex: e.target.value })}><option value="U">Inconnu</option><option value="F">Femme</option><option value="M">Homme</option></select></Field><Field label="Grossesse"><select className="field" value={f.pregnant} onChange={(e) => setF({ ...f, pregnant: e.target.value })}><option value="unknown">Non renseignée</option><option value="no">Non</option><option value="yes">Possible ou confirmée</option></select></Field></div>
        <Field label="Allergies"><input className="field" value={f.allergies} onChange={(e) => setF({ ...f, allergies: e.target.value })} /></Field>{error && <Notice>{error}</Notice>}
        <div className="flex gap-2"><Button kind="primary" disabled={busy} onClick={() => run(async () => { await send(`/visits/${v.id}`, { ...f, name: f.name.trim() || null, age: f.age ? +f.age : null, allergies: f.allergies.trim() || null }, "PATCH"); setEdit(false); await refresh(); })}>Enregistrer</Button><Button onClick={() => setEdit(false)}>Annuler</Button></div></div>}</Block>;
}

function Decision({ v, refresh }: P) {
  const { data: docs } = useLive<{ id: string; name: string; suggested: boolean; patients: number; specialty: string | null; on_duty: boolean }[]>("/doctors");
  const [open, setOpen] = useState(!v.priority || v.retriage);
  // What the clinician picked always wins. The proposal only fills what they have not touched.
  const [picked, setLevel] = useState<Level | null>(null), [way, setPath] = useState<string | null>(null), [first] = useState(v.proposed);
  const level = picked ?? (v.retriage ? null : v.priority ?? v.proposed), path = way ?? v.pathway ?? v.proposal.pathway ?? null;
  const news = v.proposed !== first && !!picked && picked !== v.proposed;
  const [doc, setDoc] = useState(v.doctor_id ?? ""), [loc, setLoc] = useState(v.location ?? ""), [why, setWhy] = useState("");
  const { busy, error, run } = useAction();
  const lower = !!level && !!v.proposed && LEVELS.indexOf(level) > LEVELS.indexOf(v.proposed);
  if (!open && !v.retriage) return <Block title="Priorité et orientation" aside={<Button className="text-sm" onClick={() => setOpen(true)}>Réévaluer</Button>}><p>{LEVEL_NAME[v.priority!]}, {PATHWAY[v.pathway!].toLowerCase()}</p>{v.override_reason && <p className="text-sm text-mute">Motif : {v.override_reason}</p>}</Block>;
  return <section className="card border-2 border-brand p-4"><h2 className="mb-3 text-lg font-semibold">{v.priority ? "Réévaluer la priorité" : "Valider le tri"}</h2><div className="space-y-4">
    <div role="radiogroup" aria-label="Priorité" className="grid grid-cols-6 gap-2">{LEVELS.map((l) => <button key={l} role="radio" aria-checked={level === l} aria-label={`${l}, ${LEVEL_NAME[l]}`} onClick={() => setLevel(l)} className={`nums min-h-14 rounded-xl text-xl font-bold transition duration-200 active:scale-95 ${LEVEL_COLOR[l]} ${level === l ? "scale-105 outline-4 outline-offset-2 outline-ink" : "hover:scale-105"}`}>{level === l && "✓ "}{l}</button>)}</div>
    <p className="text-sm font-medium">{level ? LEVEL_NAME[level] : "Choisissez une priorité"}{v.proposed && `. Proposition : ${v.proposed}`}</p>
    {news && <Notice tone="warn">Nouvelle proposition : {v.proposed}. Votre choix ({picked}) est conservé.</Notice>}
    <Choice label="Orientation" value={path} onChange={setPath} options={[["resus", "Déchocage"], ["doctor", "Médecin"], ["nurse", "Soins infirmiers"]]} />
    <div className="grid grid-cols-2 gap-3">{path !== "nurse" && <Field label="Médecin"><select className="field" value={doc} onChange={(e) => setDoc(e.target.value)}><option value="">Automatique{docs?.some((d) => d.suggested) && ` (${docs.find((d) => d.suggested)!.name})`}</option>{docs?.map((d) => <option key={d.id} value={d.id}>{d.name}{d.specialty && ` (${d.specialty})`}, {d.on_duty ? `${d.patients} en cours` : "absent"}</option>)}</select></Field>}
      <Field label="Emplacement"><input className="field" maxLength={40} placeholder="ex. Box 4" value={loc} onChange={(e) => setLoc(e.target.value)} /></Field></div>
    {lower && <Field label="Pourquoi moins urgent que la proposition ? (obligatoire)"><input className="field" value={why} onChange={(e) => setWhy(e.target.value)} /></Field>}{error && <Notice>{error}</Notice>}
    <div className="flex gap-2"><Button kind="primary" className="flex-1" disabled={busy || !level || !path || (lower && !why.trim())} onClick={() => run(async () => { await send(`/visits/${v.id}/triage`, { priority: level, pathway: path, doctor_id: path === "nurse" ? null : doc || null, location: loc.trim() || null, reason: lower ? why : null, seen: v.priority_at }); await refresh(); })}>Valider</Button>{v.priority && !v.retriage && <Button onClick={() => setOpen(false)}>Annuler</Button>}</div></div></section>;
}

function ImagingBlock({ v, me, open, refresh }: P & { me: Me; open: boolean }) {
  const [draft, setDraft] = useState<Imaging | null>(null);
  const { busy, error, run } = useAction(), doctor = me.role === "doctor";
  const suggestions = (v.proposal.imaging ?? []).filter((s) => !v.orders.some((o) => o.modality === s.modality && o.body_site.toLowerCase() === s.body_site.toLowerCase()));
  return <Block title="Imagerie" aside={open && !draft && <Button className="text-sm" onClick={() => setDraft({ modality: "XR", body_site: "", reason: "" })}>Autre examen</Button>}>
    <ul className="space-y-3">{v.orders.map((o) => <li key={o.id} className="rounded-xl bg-paper p-3"><div className="flex flex-wrap justify-between gap-2"><b>{MODALITY[o.modality]}, {o.body_site}</b><Tag tone={o.status === "completed" ? "ok" : "info"}>{ORDER_STATUS[o.status]}</Tag></div>{o.delivery && <div className="mt-2 flex flex-wrap items-center gap-2"><Tag tone="alert">Pas encore reçu par la radiologie</Tag><Button className="text-sm" disabled={busy} onClick={() => run(async () => { await send(`/orders/${o.id}/resend`); await refresh(); })}>Renvoyer</Button></div>}{o.scheduled_at && o.status !== "completed" && <p className="text-sm">{o.room}, {clock(o.scheduled_at)}</p>}{o.result && <p className="mt-2">{o.result}</p>}
      {o.status === "completed" && (o.reviewed_by ? <p className="mt-1 text-sm text-mute">Lu par {o.reviewed_by}</p> : doctor ? <Button kind="primary" className="mt-2 text-sm" disabled={busy} onClick={() => run(async () => { await send(`/orders/${o.id}/review`); await refresh(); })}>Marquer comme lu</Button> : <p className="mt-1 text-sm font-semibold text-warn">En attente de lecture par le médecin</p>)}</li>)}
      {open && !draft && suggestions.map((s) => <li key={s.modality + s.body_site} className="flex flex-wrap items-center gap-3 rounded-xl border border-dashed border-[#9fb0b5] p-3"><div className="min-w-0 flex-1"><b>{MODALITY[s.modality]}, {s.body_site}</b><p className="text-sm text-mute">Suggestion : {s.reason}</p></div>{doctor || s.modality === "XR" ? <Button className="text-sm" onClick={() => setDraft(s)}>Demander</Button> : <span className="text-sm text-mute">Décision médicale</span>}</li>)}</ul>
    {!draft && !v.orders.length && !suggestions.length && <p className="text-sm text-mute">Aucun examen demandé.</p>}{error && <Notice>{error}</Notice>}
    {draft && <OrderForm v={v} doctor={doctor} initial={draft} done={async () => { setDraft(null); await refresh(); }} cancel={() => setDraft(null)} />}</Block>;
}
function OrderForm({ v, doctor, initial, done, cancel }: { v: Detail; doctor: boolean; initial: Imaging; done: () => Promise<void>; cancel: () => void }) {
  const [f, setF] = useState({ ...initial, urgent: ["1", "2"].includes(v.priority ?? v.proposed ?? "") });
  const [safety, setSafety] = useState<Record<string, string>>(v.pregnant === "unknown" ? {} : { pregnancy: v.pregnant });
  const { busy, error, run } = useAction();
  const fertile = v.sex !== "M" && (v.pregnant === "yes" || v.age === null || (v.age >= 12 && v.age <= 55));
  const asks: [string, string][] = [...((["XR", "CT"].includes(f.modality) && fertile ? [["pregnancy", "Grossesse possible ?"]] : []) as [string, string][]), ...((f.modality === "MR" ? [["pacemaker", "Pacemaker ou dispositif implanté ?"], ["metal", "Corps étranger métallique ?"]] : []) as [string, string][]), ...((f.modality === "CT" ? [["contrast", "Allergie au produit de contraste ou insuffisance rénale ?"]] : []) as [string, string][])];
  const ankle = f.modality === "XR" && /cheville|pied/i.test(f.body_site);
  return <div className="mt-3 space-y-3 rounded-xl border border-line p-4">
    {doctor ? <Choice label="Examen" value={f.modality} onChange={(modality) => setF({ ...f, modality })} options={Object.entries(MODALITY)} /> : <p className="text-sm">Radiographie. Les autres examens sont prescrits par un médecin.</p>}
    <Field label="Région"><input className="field" value={f.body_site} onChange={(e) => setF({ ...f, body_site: e.target.value })} /></Field><Field label="Indication"><input className="field" value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} /></Field>
    {ankle && <Notice tone="info">Critères d'Ottawa : douleur osseuse à la palpation des malléoles, du naviculaire ou du 5e métatarsien, ou incapacité à faire quatre pas.</Notice>}
    {f.modality === "CT" && <p className={`text-sm ${v.allergies ? "font-semibold text-alert" : "text-mute"}`}>Allergies : {v.allergies ?? "non renseignées, à vérifier"}</p>}
    {asks.map(([k, l]) => <div key={k}><p className="mb-1 text-sm font-medium">{l}</p><Choice label={l} value={safety[k] ?? null} onChange={(x) => setSafety({ ...safety, [k]: x })} options={[["no", "Non"], ["yes", "Oui"]]} /></div>)}
    <label className="flex items-center gap-2 text-sm font-medium"><input type="checkbox" className="h-4 w-4" checked={f.urgent} onChange={(e) => setF({ ...f, urgent: e.target.checked })} /> Examen urgent</label>{error && <Notice>{error}</Notice>}
    <div className="flex gap-2"><Button kind="primary" disabled={busy || f.body_site.trim().length < 2 || f.reason.trim().length < 3 || asks.some(([k]) => !safety[k])} onClick={() => run(async () => { await send(`/visits/${v.id}/orders`, { ...f, safety: Object.fromEntries(asks.map(([k]) => [k, safety[k]])) }); await done(); })}>Envoyer à la radiologie</Button><Button onClick={cancel}>Annuler</Button></div></div>;
}

function TasksBlock({ v, doctor, open, refresh }: P & { doctor: boolean; open: boolean }) {
  const [kind, setKind] = useState(doctor ? "medication" : "vitals"), [label, setLabel] = useState("");
  const { busy, error, run } = useAction();
  return <Block title="Soins et prescriptions"><ul className="space-y-1 text-sm">{v.tasks.map((t) => <li key={t.id} className="flex justify-between gap-3"><span>{TASK[t.kind]} : {t.label}</span><span className={t.status === "done" ? "text-ok" : "text-warn"}>{t.status === "done" ? `Fait, ${t.done_by}` : "À faire"}</span></li>)}</ul>
    {open && <form className="mt-3 grid gap-2 sm:grid-cols-[10rem_1fr_auto]" onSubmit={(e) => { e.preventDefault(); run(async () => { await send(`/visits/${v.id}/tasks`, { kind, label }); setLabel(""); await refresh(); }); }}>
      <select aria-label="Type de soin" className="field" value={kind} onChange={(e) => setKind(e.target.value)}>{Object.entries(TASK).filter(([k]) => doctor || k !== "medication").map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
      <input aria-label="Consigne" className="field" placeholder={kind === "medication" ? "Médicament, dose, voie" : "Consigne"} value={label} onChange={(e) => setLabel(e.target.value)} /><Button type="submit" disabled={busy || label.trim().length < 3}>Ajouter</Button></form>}
    {kind === "medication" && open && doctor && <p className="mt-2 text-sm text-mute">Allergies : {v.allergies ?? "non renseignées, à vérifier"}</p>}{error && <div className="mt-2"><Notice>{error}</Notice></div>}</Block>;
}

function CloseBlock({ v, doctor, refresh }: P & { doctor: boolean }) {
  const [out, setOut] = useState<string | null>(null), [note, setNote] = useState("");
  const { busy, error, run } = useAction();
  return <Block title="Sortie"><div className="space-y-3"><Choice label="Sortie" value={out} onChange={setOut} options={Object.entries(EXIT).filter(([k]) => doctor || k === "left" || (k === "home" && v.nurse_can_discharge))} />{!doctor && <p className="text-sm text-mute">{v.nurse_can_discharge ? "Cas simple : vous pouvez signer le retour à domicile. Notez les soins et conseils donnés." : "Le retour à domicile est possible pour un cas de niveau 4 ou 5 en soins infirmiers, sans imagerie. Sinon, un médecin signe."}</p>}
    {out && <><Field label="Note et consignes"><textarea className="field" value={note} onChange={(e) => setNote(e.target.value)} /></Field>{error && <Notice>{error}</Notice>}<Button kind="primary" disabled={busy || (!doctor && out === "home" && !note.trim())} onClick={() => run(async () => { await send(`/visits/${v.id}/close`, { disposition: out, note }); await refresh(); })}>Clôturer le dossier</Button></>}</div></Block>;
}
