import { useState } from "react";
import { Send } from "lucide-react";
import { type Summary, clock, send, sendForm, useLive } from "./api";
import { Button, Choice, Field, NO_VOICE, Notice, Priority, Tag, type VitalDraft, VitalInputs, VoiceInput, useAction, vitalBody, voiceForm } from "./ui";

export function Ambulance() {
  const { data, error: loadError, reload } = useLive<Summary[]>("/ambulance");
  const [form, setForm] = useState(0);
  const [sent, setSent] = useState<string | null>(null);
  const arrive = useAction();
  return <main className="mx-auto grid w-full max-w-6xl gap-6 p-4 lg:grid-cols-[1fr_22rem]">
    <PreAlert key={form} onSent={(t) => { setSent(t); setForm(form + 1); reload(); window.scrollTo(0, 0); }} sent={sent} />
    <aside><h2 className="mb-3 text-lg font-semibold">Mes transports</h2>
      {(loadError || arrive.error) && <Notice>{loadError ?? arrive.error}</Notice>}
      {data?.length === 0 && <p className="text-mute">Aucun transport depuis 12 h.</p>}
      <ul className="space-y-3">{data?.map((v) => <li key={v.id} className="card p-4"><div className="flex items-start gap-3"><Priority level={v.priority ?? v.proposed} proposed={!v.priority} />
        <div className="min-w-0"><b>{v.ticket}</b> {v.name ?? "Identité inconnue"}<p className="text-sm text-mute">{v.complaint ?? (v.ai === "running" ? "Analyse en cours" : "Transmis à l'infirmière")}</p>
          {v.location && <Tag>Destination : {v.location}</Tag>}</div></div>
        {v.status === "en_route" ? <Button kind="primary" className="mt-3 w-full" disabled={arrive.busy} onClick={() => arrive.run(async () => { await send(`/visits/${v.id}/arrived`); await reload(); })}>Patient arrivé</Button>
          : <p className="mt-2 text-sm text-ok">Arrivé à {clock(v.arrived_at)}</p>}</li>)}</ul></aside>
  </main>;
}

function PreAlert({ onSent, sent }: { onSent: (ticket: string) => void; sent: string | null }) {
  const [f, setF] = useState({ name: "", age: "", sex: "U" as "F" | "M" | "U", eta: "10", immediate: false });
  const [vitals, setVitals] = useState<VitalDraft>({});
  const [voice, setVoice] = useState(NO_VOICE);
  const { busy, error, run } = useAction();
  const set = (p: Partial<typeof f>) => setF((x) => ({ ...x, ...p }));
  const submit = () => run(async () => {
    const d = new FormData();
    d.set("name", f.name); d.set("sex", f.sex); d.set("eta", f.eta || "0"); voiceForm(d, voice); d.set("immediate", String(f.immediate));
    d.set("vitals", JSON.stringify(vitalBody(vitals)));
    if (f.age) d.set("age", f.age);
    onSent((await sendForm<Summary>("/ambulance", d)).ticket);
  });
  return <section className="card space-y-6 p-5"><h1 className="text-2xl font-bold">Pré-alerte hôpital</h1>
    {sent && <Notice tone="ok">Pré-alerte {sent} transmise aux urgences.</Notice>}
    <div className="grid gap-4 sm:grid-cols-[1fr_6rem_9rem]"><Field label="Patient (si connu)"><input className="field" maxLength={120} value={f.name} onChange={(e) => set({ name: e.target.value })} /></Field>
      <Field label="Âge"><input className="field nums" inputMode="numeric" value={f.age} onChange={(e) => set({ age: e.target.value.replace(/\D/g, "") })} /></Field>
      <Field label="Arrivée dans (min)"><input className="field nums" inputMode="numeric" value={f.eta} onChange={(e) => set({ eta: e.target.value.replace(/\D/g, "") })} /></Field></div>
    <Choice label="Sexe" value={f.sex} onChange={(sex) => set({ sex })} options={[["F", "Femme"], ["M", "Homme"], ["U", "Inconnu"]]} />
    <div><h2 className="font-semibold">Transmission vocale</h2><p className="mb-3 text-sm text-mute">Heure, mécanisme, lésions, signes, traitement donné (ATMIST).</p><VoiceInput value={voice} onChange={setVoice} /></div>
    <div><h2 className="mb-3 font-semibold">Constantes</h2><VitalInputs value={vitals} onChange={setVitals} /></div>
    <label className="flex items-center gap-3 rounded-xl bg-alert-tint p-4 font-semibold text-alert"><input type="checkbox" className="h-5 w-5" checked={f.immediate} onChange={(e) => set({ immediate: e.target.checked })} /> Urgence vitale : préparer le déchocage</label>
    {error && <Notice>{error}</Notice>}
    {!f.immediate && !voice.audio && !voice.text.trim() && <p className="text-sm text-warn">Ajoutez une transmission vocale ou quelques mots pour pouvoir envoyer.</p>}
    <Button kind="primary" className="min-h-14 w-full text-lg" disabled={busy || (!f.immediate && !voice.audio && !voice.text.trim())} onClick={submit}><Send size={20} /> {busy ? "Envoi…" : "Prévenir les urgences"}</Button>
  </section>;
}
