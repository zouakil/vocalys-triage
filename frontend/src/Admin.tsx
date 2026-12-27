import { type FormEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { Check, Copy, KeyRound, Search, UserPlus, X } from "lucide-react";
import { type Me, send, session, useLive } from "./api";
import { Button, Choice, Field, Notice, Tag, useAction } from "./ui";

type Person = { id: string; username: string; name: string; role: string; specialty: string | null; on_duty: boolean; active: boolean; must_change: boolean; last_login: string | null; patients: number };
const ROLES: [string, string, string][] = [
  ["doctor", "Médecins", "Médecin"], ["nurse", "Infirmiers de tri", "Infirmier de tri"], ["ide", "Infirmiers de soins", "Infirmier de soins"], ["as", "Aides-soignants", "Aide-soignant"],
  ["ambulance", "Ambulanciers", "Ambulancier"], ["radiology", "Radiologie", "Radiologie"], ["admin", "Administration", "Administration"]];
const ROLE = Object.fromEntries(ROLES.map(([k, , one]) => [k, one]));
const ACCESS: Record<string, string> = {
  doctor: "Voit tous les dossiers, prescrit, demande tous les examens, signe les sorties.", nurse: "Voit tous les dossiers, valide le tri, demande des radiographies.",
  ide: "Voit les soins à réaliser, donne les médicaments, saisit les constantes.", as: "Voit seulement les accompagnements et soins de confort.",
  ambulance: "Envoie des pré-alertes et suit ses propres transports.", radiology: "Voit seulement les demandes d'imagerie.", admin: "Gère les comptes, sans accès aux dossiers médicaux." };
const SPECIALTIES = ["Médecine d'urgence", "Anesthésie-réanimation", "Cardiologie", "Chirurgie viscérale", "Gynécologie-obstétrique", "Neurologie", "Orthopédie", "Pédiatrie", "Psychiatrie", "Médecine générale"];
const plain = (s: string) => s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
const suggest = (name: string) => plain(name).replace(/^(dr|pr|m|mme)\.?\s+/, "").replace(/[^a-z0-9]+/g, ".").replace(/^\.|\.$/g, "").slice(0, 40);
const initials = (name: string) => name.replace(/^(Dr|Pr|M|Mme)\.?\s+/i, "").split(/[\s-]+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();
const when = (s: string | null) => (s ? new Date(s).toLocaleString("fr-FR", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "Jamais connecté");
const body = (p: Person, over: Partial<Person> = {}) => { const { name, role, specialty, on_duty, active } = { ...p, ...over }; return { name, role, specialty, on_duty, active }; };

export function Admin({ me }: { me: Me }) {
  const [tab, setTab] = useState<"staff" | "log">("staff");
  const { data, error, reload } = useLive<Person[]>("/admin/staff");
  const [q, setQ] = useState(""), [role, setRole] = useState<string | null>(null), [off, setOff] = useState(false);
  const [open, setOpen] = useState<Person | "new" | null>(null);
  const active = data?.filter((p) => p.active) ?? [], inactive = (data?.length ?? 0) - active.length;
  const rows = data?.filter((p) => p.active !== off && (!role || p.role === role) && plain(`${p.name} ${p.username} ${p.specialty ?? ""}`).includes(plain(q)));
  const missing = data ? [["doctor", "médecin"], ["nurse", "infirmier de tri"]].filter(([r]) => !active.some((p) => p.role === r && p.on_duty)).map(([, l]) => l) : [];
  return <main className="mx-auto w-full max-w-6xl p-4 sm:p-6">
    <div className="mb-6 flex flex-wrap items-center gap-4"><h1 className="mr-auto text-3xl font-bold tracking-tight">Personnel</h1>
      <Choice label="Vue" value={tab} onChange={setTab} options={[["staff", "Équipe"], ["log", "Journal"]]} />
      <Button kind="primary" onClick={() => setOpen("new")}><UserPlus size={18} /> Ajouter une personne</Button></div>
    {error && <Notice>{error}</Notice>}
    {tab === "log" ? <Log /> : <div className="rise">
      {missing.length > 0 && <div className="mb-4"><Notice>Aucun {missing.join(" ni aucun ")} en service.</Notice></div>}
      <div className="mb-5 grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7">{ROLES.map(([k, many]) => { const team = active.filter((p) => p.role === k); return <button key={k} aria-pressed={role === k} onClick={() => setRole(role === k ? null : k)}
        className={`card p-3 text-left transition duration-200 hover:-translate-y-0.5 active:scale-[.98] ${role === k ? "border-brand! bg-tint!" : ""}`}><span className="nums block text-2xl font-bold">{team.filter((p) => p.on_duty).length}<span className="text-base font-medium text-mute">/{team.length}</span></span><span className="text-sm leading-tight">{many}</span></button>; })}</div>
      <div className="mb-3 flex flex-wrap items-center gap-3"><label className="relative min-w-60 flex-1"><span className="sr-only">Rechercher</span><Search size={16} className="absolute left-3 top-3 text-mute" /><input className="field pl-9" placeholder="Nom, identifiant ou spécialité" value={q} onChange={(e) => setQ(e.target.value)} /></label>
        <Choice label="Statut" value={off ? "off" : "on"} onChange={(v) => setOff(v === "off")} options={[["on", `Actifs ${active.length}`], ["off", `Désactivés ${inactive}`]]} /></div>
      <p className="mb-2 text-sm text-mute">Les chiffres du haut indiquent les personnes en service sur l'effectif actif.</p>
      <ul className="card divide-y divide-line overflow-hidden"><AnimatePresence initial={false} mode="popLayout">{rows?.map((p) => <Row key={p.id} p={p} self={p.id === me.id} open={() => setOpen(p)} reload={reload} />)}</AnimatePresence>
        {rows?.length === 0 && <li className="p-10 text-center text-mute">{q || role ? "Personne ne correspond à cette recherche." : "Aucun compte désactivé."}</li>}{!data && !error && [0, 1, 2, 3].map((i) => <li key={i} className="p-4"><div className="shimmer h-10 rounded-xl" /></li>)}</ul></div>}
    {open && <Editor key={open === "new" ? "new" : open.id} person={open === "new" ? null : open} self={open !== "new" && open.id === me.id} taken={data?.map((p) => p.username) ?? []} close={() => setOpen(null)} reload={reload} />}
  </main>;
}

function Row({ p, self, open, reload }: { p: Person; self: boolean; open: () => void; reload: () => Promise<void> }) {
  const { busy, error, run } = useAction();
  return <motion.li layout="position" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={{ duration: 0.2 }}><div className="flex items-center gap-3 pr-4 transition-colors hover:bg-paper">
    <button onClick={open} className="flex min-w-0 flex-1 items-center gap-4 p-4 text-left"><span aria-hidden className={`grid h-11 w-11 shrink-0 place-items-center rounded-full font-bold ${p.active ? "bg-tint text-brand-dark" : "bg-line text-mute"}`}>{initials(p.name)}</span>
      <span className="min-w-0 flex-1"><b className="block truncate">{p.name}{self && <span className="font-normal text-mute"> (vous)</span>}</b><span className="block truncate text-sm text-mute">{p.username}</span></span>
      <span className="hidden w-48 text-sm sm:block"><span className="block font-medium">{ROLE[p.role]}</span><span className="text-mute">{p.specialty}</span></span>
      <span className="hidden w-40 text-sm text-mute lg:block">{p.must_change ? <Tag tone="warn">Mot de passe provisoire</Tag> : when(p.last_login)}{p.patients > 0 && <span className="block">{p.patients} patient{p.patients > 1 && "s"} en cours</span>}</span></button>
    {p.active && <button role="switch" aria-checked={p.on_duty} aria-label={`${p.name} en service`} disabled={busy} onClick={() => run(async () => { await send(`/admin/staff/${p.id}`, body(p, { on_duty: !p.on_duty }), "PATCH"); await reload(); })} className="flex w-32 items-center gap-2 py-3 text-sm font-medium">
      <span className={`flex h-6 w-11 shrink-0 rounded-full p-0.5 transition-colors duration-200 ${p.on_duty ? "justify-end bg-ok" : "bg-[#8a9aa0]"}`}><motion.span layout transition={{ type: "spring", stiffness: 500, damping: 34 }} className="h-5 w-5 rounded-full bg-white shadow" /></span>{p.on_duty ? "En service" : "Absent"}</button>}</div>
    {error && <div className="px-4 pb-3"><Notice>{error}</Notice></div>}</motion.li>;
}

function Editor({ person, self, taken, close, reload }: { person: Person | null; self: boolean; taken: string[]; close: () => void; reload: () => Promise<void> }) {
  const box = useRef<HTMLDialogElement>(null);
  const [f, setF] = useState({ name: person?.name ?? "", role: person?.role ?? "", specialty: person?.specialty ?? "", username: person?.username ?? "", on_duty: person?.on_duty ?? true });
  const [own, setOwn] = useState(false), [secret, setSecret] = useState<{ username: string; password: string } | null>(null), [ask, setAsk] = useState<"off" | "reset" | null>(null);
  const { busy, error, run } = useAction();
  useEffect(() => { box.current?.showModal(); }, []);
  const set = (p: Partial<typeof f>) => setF((x) => ({ ...x, ...p }));
  const username = person || own ? f.username : suggest(f.name), clash = !person && taken.includes(username);
  const values = { name: f.name.trim(), role: f.role, specialty: f.role === "doctor" ? f.specialty.trim() || null : null, on_duty: f.on_duty };
  const leaves = !!person && person.role === "doctor" && person.patients > 0;
  const save = (e: FormEvent) => { e.preventDefault(); run(async () => {
    if (person) { await send(`/admin/staff/${person.id}`, { ...values, active: person.active }, "PATCH"); await reload(); box.current?.close(); }
    else { const r = await send<Person & { password: string }>("/admin/staff", { ...values, username }); await reload(); setSecret(r); } }); };
  const toggle = () => run(async () => { await send(`/admin/staff/${person!.id}`, body(person!, { active: !person!.active }), "PATCH"); await reload(); box.current?.close(); });
  return <dialog ref={box} aria-labelledby="editor-title" onClose={close} className="drawer"><div className="flex min-h-full flex-col p-6">
    <div className="mb-6 flex items-start justify-between gap-4"><div><h2 id="editor-title" className="text-2xl font-bold">{secret ? "Accès à transmettre" : person ? person.name : "Nouvelle personne"}</h2>{person && !secret && <p className="text-mute">{person.username}, dernière connexion : {when(person.last_login).toLowerCase()}</p>}</div>
      <button aria-label="Fermer" className="rounded-xl p-2 hover:bg-tint" onClick={() => box.current?.close()}><X /></button></div>
    {secret ? <Secret {...secret} done={() => box.current?.close()} /> : <><form className="space-y-5" onSubmit={save}>
      <Field label="Nom complet"><input className="field" autoFocus={!person} maxLength={80} placeholder="ex. Dr Lina Haddad" value={f.name} onChange={(e) => set({ name: e.target.value })} /></Field>
      <fieldset disabled={self}><legend className="mb-2 text-sm font-medium">Rôle</legend><div className="grid grid-cols-2 gap-2" role="radiogroup" aria-label="Rôle">{ROLES.map(([k, , l]) => <button key={k} type="button" role="radio" aria-checked={f.role === k} onClick={() => set({ role: k })} className={`min-h-11 rounded-xl border px-3 py-2 text-left text-sm font-medium transition duration-200 active:scale-[.98] disabled:opacity-50 ${f.role === k ? "border-brand bg-brand text-white" : "border-[#9fb0b5] hover:bg-tint"}`}>{l}</button>)}</div>
        {f.role && <p key={f.role} className="rise mt-2 text-sm text-mute">{ACCESS[f.role]}</p>}</fieldset>
      {f.role === "doctor" && <Field label="Spécialité (facultatif)" className="rise"><input className="field" list="specialties" maxLength={60} value={f.specialty} onChange={(e) => set({ specialty: e.target.value })} /><datalist id="specialties">{SPECIALTIES.map((s) => <option key={s} value={s} />)}</datalist></Field>}
      {!person && <Field label="Identifiant de connexion"><input className="field" autoComplete="off" maxLength={40} value={username} onChange={(e) => { setOwn(true); set({ username: e.target.value.toLowerCase().replace(/[^a-z0-9._-]/g, "") }); }} />{clash && <span className="mt-1 block text-alert">Cet identifiant est déjà utilisé.</span>}</Field>}
      <label className="flex items-center gap-3 font-medium"><input type="checkbox" className="h-5 w-5 accent-brand" checked={f.on_duty} onChange={(e) => set({ on_duty: e.target.checked })} /> En service maintenant</label>
      {leaves && f.role !== "doctor" && <Notice tone="warn">Ses {person.patients} patients en cours seront réattribués aux autres médecins en service.</Notice>}
      {error && <Notice>{error}</Notice>}
      <Button type="submit" kind="primary" className="w-full" disabled={busy || values.name.length < 2 || !f.role || username.length < 2 || clash}>{person ? "Enregistrer" : "Créer le compte"}</Button></form>
      {person && !self && <div className="mt-8 space-y-3 border-t border-line pt-5">
        {ask === null && <div className="flex flex-wrap gap-2">{person.active && <Button onClick={() => setAsk("reset")}><KeyRound size={16} /> Réinitialiser le mot de passe</Button>}{person.active ? <Button className="text-alert" onClick={() => setAsk("off")}>Désactiver le compte</Button> : <Button kind="primary" disabled={busy} onClick={toggle}>Réactiver le compte</Button>}</div>}
        {ask === "reset" && <Confirm text="Son mot de passe actuel cessera de fonctionner et ses sessions seront fermées." label="Réinitialiser" busy={busy} no={() => setAsk(null)} yes={() => run(async () => { const r = await send<{ password: string }>(`/admin/staff/${person.id}/reset`); await reload(); setSecret({ username: person.username, password: r.password }); })} />}
        {ask === "off" && <Confirm danger text={`${person.name} sera déconnecté(e) immédiatement. L'historique est conservé.${leaves ? ` Ses ${person.patients} patients en cours seront réattribués aux autres médecins en service.` : ""}`} label="Désactiver" busy={busy} no={() => setAsk(null)} yes={toggle} />}</div>}</>}
  </div></dialog>;
}
const Confirm = ({ text, label, yes, no, busy, danger = false }: { text: string; label: string; yes: () => void; no: () => void; busy: boolean; danger?: boolean }) =>
  <div className="rise space-y-3 rounded-xl bg-paper p-4"><p className="text-sm">{text}</p><div className="flex gap-2"><Button kind={danger ? "danger" : "primary"} disabled={busy} onClick={yes}>{label}</Button><Button onClick={no}>Annuler</Button></div></div>;

function Secret({ username, password, done }: { username: string; password: string; done: () => void }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => { try { await navigator.clipboard.writeText(`Identifiant : ${username}\nMot de passe provisoire : ${password}`); setCopied(true); } catch { setCopied(false); } };
  return <div className="rise space-y-5"><dl className="rounded-2xl bg-tint p-5"><dt className="text-sm text-mute">Identifiant</dt><dd className="mb-4 text-xl font-bold">{username}</dd><dt className="text-sm text-mute">Mot de passe provisoire</dt><dd className="nums select-all text-2xl font-bold tracking-wide">{password}</dd></dl>
    <Notice tone="warn">Notez-le maintenant : il ne sera plus affiché. La personne devra le changer à sa première connexion.</Notice>
    <div className="flex gap-2"><Button className="flex-1" onClick={copy}>{copied ? <><Check size={18} /> Copié</> : <><Copy size={18} /> Copier</>}</Button><Button kind="primary" className="flex-1" onClick={done}>Terminer</Button></div></div>;
}

function Log() {
  const { data, error } = useLive<{ id: number; at: string; actor: string; action: string }[]>("/admin/log");
  return <div className="rise">{error && <Notice>{error}</Notice>}<p className="mb-3 text-mute">Changements de comptes uniquement. Les événements médicaux restent dans les dossiers.</p>
    <ol className="card divide-y divide-line">{data?.map((e) => <li key={e.id} className="grid gap-x-4 px-4 py-3 text-sm sm:grid-cols-[9rem_1fr_12rem]"><span className="nums text-mute">{when(e.at)}</span><span className="font-medium">{e.action}</span><span className="text-mute sm:text-right">{e.actor}</span></li>)}{data?.length === 0 && <li className="p-10 text-center text-mute">Aucun changement pour le moment.</li>}</ol></div>;
}

export function Password({ me, forced = false }: { me: Me; forced?: boolean }) {
  const [f, setF] = useState({ current: "", next: "", again: "" }), [ok, setOk] = useState(false);
  const { busy, error, run } = useAction();
  const input = (k: keyof typeof f, label: string, auto: string): ReactNode => <Field label={label}><input type="password" className="field" autoComplete={auto} value={f[k]} onChange={(e) => { setOk(false); setF({ ...f, [k]: e.target.value }); }} /></Field>;
  return <main className="mx-auto w-full max-w-md p-6"><form className="rise card space-y-4 p-6" onSubmit={(e) => { e.preventDefault(); run(async () => { await send("/password", { current: f.current, new: f.next }); setF({ current: "", next: "", again: "" }); setOk(true); if (forced) session.set({ ...me, must_change: false }); }); }}>
    <h1 className="text-2xl font-bold">{forced ? "Choisissez votre mot de passe" : "Mon mot de passe"}</h1>{forced && <p className="text-mute">Bienvenue {me.name}. Remplacez le mot de passe provisoire pour continuer.</p>}
    {input("current", forced ? "Mot de passe provisoire" : "Mot de passe actuel", "current-password")}{input("next", "Nouveau mot de passe (8 caractères minimum)", "new-password")}{input("again", "Répétez le nouveau mot de passe", "new-password")}
    {f.again && f.next !== f.again && <Notice tone="warn">Les deux mots de passe sont différents.</Notice>}{error && <Notice>{error}</Notice>}{ok && <Notice tone="ok">Mot de passe changé.</Notice>}
    <Button type="submit" kind="primary" className="w-full" disabled={busy || !f.current || f.next.length < 8 || f.next !== f.again}>Enregistrer</Button></form></main>;
}
