import { useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { ArrowLeft, ArrowRight, Siren } from "lucide-react";
import { Logo } from "./Logo";
import { sendForm } from "./api";
import { Button, Choice, Field, NO_VOICE, Notice, SPOKEN, VoiceInput, useAction, voiceForm } from "./ui";

const BLANK = { speaker: null as "patient" | "relative" | null, name: "", age: "", sex: null as "F" | "M" | "U" | null, pregnant: "unknown", allergies: "", pain: null as number | null };

const SLIDE = { from: (d: number) => ({ opacity: 0, x: 60 * d }), here: { opacity: 1, x: 0 }, to: (d: number) => ({ opacity: 0, x: -60 * d }) };

const IDLE_WARNING = 60, IDLE_RESET = 90;  // seconds without a touch: the next person must never see this form

export function Kiosk() {
  const [step, setStepRaw] = useState(0), [dir, setDir] = useState(1);
  const moved = useRef(0), form = useRef<string>(crypto.randomUUID());
  // The two steps slide over each other: ignore a second click meant for the previous one.
  const setStep = (n: number) => { if (Date.now() - moved.current < 300) return; moved.current = Date.now(); setSettled(false); setDir(n < step ? -1 : 1); setStepRaw(n); };
  const [settled, setSettled] = useState(true);
  useEffect(() => {
    if (settled) return;
    const t = setTimeout(() => {
      setSettled(true);
      const title = document.querySelector<HTMLElement>("main section h1");  // keyboard and screen readers follow the new question
      if (title && !title.closest("section")!.contains(document.activeElement)) { title.tabIndex = -1; title.focus({ preventScroll: true }); }
    }, 300);
    return () => clearTimeout(t);
  }, [settled, step]);
  useEffect(() => {  // the browser's Back button goes to the previous question, not out of the kiosk
    if (step === 0) return;
    if (history.state?.kiosk !== step) history.pushState({ ...history.state, kiosk: step }, "");
    const back = () => { moved.current = 0; if (!ticketShown.current) setStep(step - 1); };
    window.addEventListener("popstate", back);
    return () => window.removeEventListener("popstate", back);
  }, [step]);
  const [f, setF] = useState(BLANK);
  const [voice, setVoice] = useState(NO_VOICE);
  const [ticket, setTicket] = useState<{ code: string; urgent: boolean } | null>(null);
  const { busy, error, run } = useAction(), alarm = useAction();
  const ticketShown = useRef(false); ticketShown.current = ticket !== null;
  const [left, setLeft] = useState<number | null>(null);
  const set = (p: Partial<typeof BLANK>) => setF((x) => ({ ...x, ...p }));
  const reset = () => { form.current = crypto.randomUUID(); setF(BLANK); setVoice(NO_VOICE); setTicket(null); setLeft(null); setDir(-1); setStepRaw(0); };
  const sending = busy || alarm.busy, started = !ticket && (step > 0 || f !== BLANK);
  useEffect(() => {
    if (!started || sending) return;
    let last = Date.now();
    const touch = () => { last = Date.now(); setLeft(null); };
    const events = ["pointerdown", "keydown", "input"];
    events.forEach((e) => window.addEventListener(e, touch));
    const timer = setInterval(() => {
      if (document.querySelector("[data-recording]")) last = Date.now();  // speaking is not being idle
      const idle = (Date.now() - last) / 1000;
      if (idle >= IDLE_RESET) reset(); else setLeft(idle >= IDLE_WARNING ? Math.ceil(IDLE_RESET - idle) : null);
    }, 500);
    return () => { clearInterval(timer); events.forEach((e) => window.removeEventListener(e, touch)); };
  }, [started, sending]);
  const relative = f.speaker === "relative";
  useEffect(() => { if (!ticket) return; const t = setTimeout(reset, ticket.urgent ? 120000 : 45000); return () => clearTimeout(t); }, [ticket]);

  const submit = (immediate: boolean) => (immediate ? alarm.run : run)(async () => {
    const d = new FormData(), mine = form.current;
    if (!immediate && Date.now() - moved.current < 300) return;
    d.set("request_id", immediate ? `${mine}-aide` : mine);  // sent again after a lost answer: same patient, not a second one
    d.set("speaker", f.speaker ?? "patient"); d.set("name", f.name); d.set("sex", f.sex ?? "U"); d.set("immediate", String(immediate));
    d.set("pregnant", f.sex === "M" ? "no" : f.pregnant); d.set("allergies", f.allergies); voiceForm(d, voice);
    if (f.age) d.set("age", f.age);
    if (f.pain !== null) d.set("pain", String(f.pain));
    const r = await sendForm<{ ticket: string }>("/intake", d);
    if (mine === form.current) setTicket((t) => (t?.urgent ? t : { code: r.ticket, urgent: immediate }));
  });

  if (ticket) return <main className={`flex min-h-screen flex-col items-center justify-center p-8 text-center ${ticket.urgent ? "bg-alert text-white" : ""}`}>
    <h1 className="text-3xl font-bold">{ticket.urgent ? "L'équipe est prévenue. Restez ici." : "Votre arrivée est enregistrée"}</h1>
    <p className="pop nums my-8 text-8xl font-bold">{ticket.code}</p>
    <p className="max-w-lg text-xl">{ticket.urgent ? "Si personne n'arrive tout de suite, appelez à voix haute ou allez au comptoir." : "Gardez ce numéro. Une infirmière va vous appeler. Si votre état s'aggrave, prévenez immédiatement l'accueil."}</p>
    <Button className="mt-10 text-ink" onClick={reset}>Terminer</Button></main>;

  const ok = [true, f.speaker !== null, f.age !== "" && f.sex !== null, f.pain !== null, !!voice.audio || !!voice.text.trim()][step];
  return <main className="mx-auto flex min-h-screen max-w-3xl flex-col p-5 sm:p-8">
    <div className="mb-5 flex items-center gap-2 text-2xl font-bold text-brand"><Logo size={34} /> Vocalys</div>
    <button disabled={alarm.busy} onClick={() => submit(true)} className="mb-8 flex w-full items-center gap-4 rounded-lg bg-alert p-5 text-left text-white hover:bg-[#8f1918]">
      <Siren size={40} className="shrink-0" /><span><b className="block text-xl">Appeler de l'aide immédiatement</b>
        Difficulté à respirer, douleur dans la poitrine, malaise, paralysie, saignement important</span></button>
    {alarm.error && <div className="mb-6"><Notice>{alarm.error} Appelez à voix haute ou allez au comptoir.</Notice></div>}
    {left !== null && <div className="mb-6" role="alert"><button onClick={() => setLeft(null)} className="w-full rounded-xl bg-warn-tint p-5 text-left text-xl font-bold text-warn">Êtes-vous toujours là ? Touchez l'écran, sinon ce formulaire sera effacé dans {left} s.</button></div>}
    <div className="mb-6 flex gap-2" aria-label={`Étape ${step + 1} sur 5`}>{[0, 1, 2, 3, 4].map((i) => <div key={i} className="h-1.5 flex-1 overflow-hidden rounded-full bg-line"><div className={`h-full origin-left bg-brand transition-transform duration-500 ${i <= step ? "" : "scale-x-0"}`} /></div>)}</div>
    <AnimatePresence mode="wait" initial={false} custom={dir}><motion.section key={step} custom={dir} variants={SLIDE} initial="from" animate="here" exit="to" transition={{ duration: 0.22, ease: [0.2, 0.8, 0.2, 1] }} aria-disabled={!settled} className="flex-1 space-y-6 text-lg">
      {step === 0 && <><h1 className="text-3xl font-bold">Quelle langue parlez-vous ?</h1><p className="text-mute" lang="en">Which language do you speak?</p>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">{SPOKEN.map(([k, l]) => <button key={k} lang={k === "other" ? "fr" : k} onClick={() => { if (k !== voice.spoken) setVoice({ ...NO_VOICE, spoken: k }); setStep(1); }} className="card min-h-24 p-4 text-xl font-semibold transition duration-200 hover:-translate-y-1 hover:border-brand hover:shadow-lg active:scale-[.98]">{l}</button>)}</div></>}
      {step === 1 && <><h1 className="text-3xl font-bold">Pour qui venez-vous ?</h1>
        <div className="grid gap-4 sm:grid-cols-2">{([["patient", "Pour moi"], ["relative", "J'accompagne quelqu'un"]] as const).map(([v, l]) =>
          <button key={v} aria-pressed={f.speaker === v} onClick={() => { set({ speaker: v }); setStep(2); }} className="card min-h-36 p-6 text-2xl font-semibold transition duration-200 hover:-translate-y-1 hover:border-brand hover:shadow-lg active:scale-[.98]">{l}</button>)}</div>
        <p className="text-base text-mute">Prototype de démonstration : n'entrez pas de vraies données médicales. L'enregistrement reste sur ce poste ; sa transcription, sans votre nom, est analysée par un service d'IA externe.</p></>}
      {step === 2 && <><h1 className="text-3xl font-bold">{relative ? "Qui est le patient ?" : "Qui êtes-vous ?"}</h1>
        <div className="grid gap-4 sm:grid-cols-[1fr_8rem]"><Field label="Nom et prénom (facultatif)"><input className="field text-lg" autoComplete="off" maxLength={120} value={f.name} onChange={(e) => set({ name: e.target.value })} /></Field>
          <Field label="Âge"><input className="field nums text-lg" inputMode="numeric" value={f.age} onChange={(e) => { const v = e.target.value.replace(/\D/g, ""); if (v === "" || +v <= 120) set({ age: v }); }} /></Field></div>
        <div><p className="mb-2 text-sm font-medium">Sexe</p><Choice label="Sexe" value={f.sex} onChange={(sex) => set({ sex })} options={[["F", "Femme"], ["M", "Homme"], ["U", "Ne pas préciser"]]} /></div>
        {f.sex && f.sex !== "M" && +f.age >= 12 && +f.age <= 55 && <div><p className="mb-2 text-sm font-medium">Grossesse possible ?</p><Choice label="Grossesse possible" value={f.pregnant} onChange={(pregnant) => set({ pregnant })} options={[["yes", "Oui"], ["no", "Non"], ["unknown", "Je ne sais pas"]]} /></div>}
        <Field label="Allergies connues (facultatif)"><input className="field text-lg" maxLength={500} value={f.allergies} onChange={(e) => set({ allergies: e.target.value })} /></Field></>}
      {step === 3 && <><h1 className="text-3xl font-bold">{relative ? "Quelle douleur ressent le patient ?" : "Quelle est votre douleur ?"}</h1>
        <div role="radiogroup" aria-label="Douleur de 0 à 10" className="grid grid-cols-4 gap-2 sm:grid-cols-11">{Array.from({ length: 11 }, (_, i) =>
          <button key={i} role="radio" aria-checked={f.pain === i} onClick={() => set({ pain: i })} className={`nums min-h-16 rounded-xl border text-2xl font-bold transition duration-200 active:scale-95 ${f.pain === i ? "scale-105 " : ""}${f.pain === i ? "border-brand bg-brand text-white" : "border-[#9fb0b5] bg-white hover:bg-tint"}`}>{i}</button>)}</div>
        <div className="flex justify-between text-mute"><span>0 : aucune</span><span>10 : insupportable</span></div></>}
      {step === 4 && <><h1 className="text-3xl font-bold">Que se passe-t-il ?</h1>
        <p>Dites où est le problème, depuis quand, et comment c'est arrivé. Langue choisie : <b>{SPOKEN.find(([k]) => k === voice.spoken)?.[1]}</b>.</p>
        <VoiceInput large askLanguage={false} value={voice} onChange={setVoice} /></>}
      {error && <Notice>{error} Si le problème continue, allez au comptoir d'accueil.</Notice>}
    </motion.section></AnimatePresence>
    {step > 0 && <div aria-disabled={!settled} className={`mt-8 flex justify-between gap-4 transition-opacity ${settled ? "" : "opacity-60"}`}><Button className="min-h-14 text-lg" onClick={() => setStep(step - 1)}><ArrowLeft /> Retour</Button>
      {step < 4 ? <Button kind="primary" className="min-h-14 px-8 text-lg" disabled={!ok} onClick={() => setStep(step + 1)}>Continuer <ArrowRight /></Button>
        : <Button kind="primary" className="min-h-14 px-8 text-lg" disabled={!ok || busy} onClick={() => submit(false)}>{busy ? "Envoi…" : "Envoyer"}</Button>}</div>}
  </main>;
}
