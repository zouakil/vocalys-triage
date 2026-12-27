import { type ButtonHTMLAttributes, type ReactNode, useEffect, useRef, useState } from "react";
import { Check, Mic, RotateCcw, Square, Upload } from "lucide-react";
import { type Level, sendForm } from "./api";

export const LEVELS: Level[] = ["1", "2", "3A", "3B", "4", "5"];
export const LEVEL_NAME: Record<Level, string> = {
  "1": "Urgence vitale", "2": "Très urgent", "3A": "Urgent, terrain à risque", "3B": "Urgent", "4": "Peu urgent", "5": "Non urgent",
};
export const LEVEL_COLOR: Record<Level, string> = {
  "1": "bg-[#b3201f] text-white", "2": "bg-[#c2500a] text-white", "3A": "bg-[#f0b429] text-[#2b1d00]",
  "3B": "bg-[#f7dc7a] text-[#2b1d00]", "4": "bg-[#2f7d4f] text-white", "5": "bg-[#3d6c94] text-white",
};
export const MODALITY: Record<string, string> = { XR: "Radiographie", CT: "Scanner", US: "Échographie", MR: "IRM" };
export const ORDER_STATUS: Record<string, string> = { requested: "Demandé", scheduled: "Planifié", in_progress: "En cours", completed: "Compte rendu reçu" };
export const PATHWAY: Record<string, string> = { resus: "Déchocage", doctor: "Médecin", nurse: "Soins infirmiers" };
export const ARRIVAL: Record<string, string> = { ambulance: "Ambulance", walk_in: "Par ses moyens", relative: "Avec un proche" };

/** Solid = decided by a clinician. Dashed outline = AI proposal only. */
export function Priority({ level, proposed = false, big = false }: { level: Level | null; proposed?: boolean; big?: boolean }) {
  const size = big ? "h-14 w-14 text-2xl" : "h-10 w-10 text-base";
  const look = !level ? "border-2 border-dashed border-alert bg-white text-alert"
    : proposed ? "border-2 border-dashed border-ink bg-white text-ink" : LEVEL_COLOR[level];
  return <span className={`nums inline-flex shrink-0 items-center justify-center rounded-xl font-bold ${size} ${look}`}
    aria-label={level ? `Priorité ${level}${proposed ? ", proposition" : ""}` : "Priorité non évaluée"}>{level ?? "?"}</span>;
}

const KINDS = {
  primary: "bg-brand text-white hover:bg-brand-dark", plain: "border border-[#9fb0b5] bg-white hover:bg-tint",
  danger: "bg-alert text-white hover:bg-[#8f1918]", quiet: "text-brand hover:bg-tint",
};
export function Button({ kind = "plain", className = "", ...p }: ButtonHTMLAttributes<HTMLButtonElement> & { kind?: keyof typeof KINDS }) {
  return <button type="button" {...p} className={`inline-flex min-h-10 items-center justify-center gap-2 rounded-xl px-4 py-2 font-medium transition active:scale-[.97] disabled:cursor-not-allowed disabled:opacity-50 ${KINDS[kind]} ${className}`} />;
}
export const Field = ({ label, children, className = "" }: { label: string; children: ReactNode; className?: string }) =>
  <label className={`block text-sm font-medium ${className}`}><span className="mb-1 block">{label}</span>{children}</label>;

const TONES = { alert: "bg-alert-tint text-alert", warn: "bg-warn-tint text-warn", ok: "bg-ok-tint text-ok", info: "bg-tint text-brand-dark" };
export const Tag = ({ tone = "info", children }: { tone?: keyof typeof TONES; children: ReactNode }) =>
  <span className={`inline-flex items-center gap-1 rounded px-2 py-0.5 text-xs font-semibold ${TONES[tone]}`}>{children}</span>;
export const Notice = ({ tone = "alert", children }: { tone?: keyof typeof TONES; children: ReactNode }) =>
  <div role={tone === "alert" ? "alert" : "status"} className={`rounded-xl px-4 py-3 text-sm font-medium ${TONES[tone]}`}>{children}</div>;

export function Choice<T extends string>({ value, onChange, options, label }: { value: T | null; onChange: (v: T) => void; options: [T, string][]; label: string }) {
  return <div role="radiogroup" aria-label={label} className="flex flex-wrap gap-2">
    {options.map(([v, text]) => <button key={v} type="button" role="radio" aria-checked={value === v} onClick={() => onChange(v)}
      className={`min-h-10 rounded-xl border px-4 py-2 font-medium transition duration-200 active:scale-95 ${value === v ? "border-brand bg-brand text-white" : "border-[#9fb0b5] bg-white hover:bg-tint"}`}>{text}</button>)}
  </div>;
}

/** Run an action once at a time and keep its error message. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async (fn: () => Promise<unknown>) => {
    if (busy) return false;
    setBusy(true); setError(null);
    try { await fn(); return true; } catch (e) { setError((e as Error).message); return false; } finally { setBusy(false); }
  };
  return { busy, error, run };
}

export type Voice = { audio: Blob | null; text: string; transcribed: boolean; language: string; spoken: string };
export const NO_VOICE: Voice = { audio: null, text: "", transcribed: false, language: "", spoken: "fr" };
export const SPOKEN = [["fr", "Français"], ["en", "English"], ["ar", "العربية"], ["es", "Español"], ["pt", "Português"], ["it", "Italiano"], ["de", "Deutsch"], ["tr", "Türkçe"], ["other", "Autre langue"]];
export const voiceForm = (d: FormData, v: Voice) => {
  d.set("text", v.text); d.set("transcribed", String(v.transcribed)); d.set("language", v.transcribed ? v.language : v.spoken);
  if (v.audio) d.set("audio", v.audio, "voice");
};
const BARS = 32;

/** Record or import, then read the transcript back in the same place so it can be corrected. */
export function VoiceInput({ value, onChange, large = false, askLanguage = true }: { value: Voice; onChange: (v: Voice) => void; large?: boolean; askLanguage?: boolean }) {
  const [state, setState] = useState<"idle" | "rec" | "done">("idle");
  const [seconds, setSeconds] = useState(0);
  const [bars, setBars] = useState<number[]>(Array(BARS).fill(0));
  const [url, setUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [reveal, setReveal] = useState<string | null>(null);
  const stopper = useRef<() => void>(() => {}), file = useRef<HTMLInputElement>(null);
  const job = useRef(0), opening = useRef(false), typed = useRef(""), live = useRef(value);
  live.current = value;
  useEffect(() => () => { job.current++; stopper.current(); }, []);
  useEffect(() => () => { if (url) URL.revokeObjectURL(url); }, [url]);
  useEffect(() => { if (!reveal) return; const t = setTimeout(() => setReveal(null), 2200); return () => clearTimeout(t); }, [reveal]);

  const transcribe = async (audio: Blob) => {
    const n = ++job.current;
    setBusy(true); setError(null);
    onChange({ ...live.current, audio, transcribed: false, language: "" });
    try {
      const d = new FormData(); d.set("audio", audio, "voice"); d.set("language", live.current.spoken);
      const r = await sendForm<{ text: string; language: string }>("/transcribe", d);
      if (n !== job.current) return;
      typed.current = live.current.text;
      const text = [live.current.text.trim(), r.text].filter(Boolean).join("\n");
      onChange({ ...live.current, audio, text, transcribed: true, language: r.language });
      if (!matchMedia("(prefers-reduced-motion: reduce)").matches) setReveal(text);
    } catch (e) { if (n === job.current) setError((e as Error).message); }
    finally { if (n === job.current) setBusy(false); }
  };
  const accept = (audio: Blob) => { setUrl(URL.createObjectURL(audio)); setState("done"); transcribe(audio); };
  const reset = () => {
    job.current++; setBusy(false); setReveal(null); setError(null); setUrl(null); setState("idle");
    onChange({ ...NO_VOICE, spoken: live.current.spoken, text: live.current.transcribed ? typed.current : live.current.text });
  };
  const start = async () => {
    if (opening.current) return;
    opening.current = true; setError(null);
    const asked = job.current;
    let stream: MediaStream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
    catch { setError("Micro indisponible. Autorisez-le, importez un fichier ou écrivez votre message."); return; }
    finally { opening.current = false; }
    if (asked !== job.current) { stream.getTracks().forEach((t) => t.stop()); return; }  // the person left while the microphone was opening
    const mine = job.current, rec = new MediaRecorder(stream), chunks: Blob[] = [];
    const ctx = new AudioContext(), an = ctx.createAnalyser(), buf = new Uint8Array(an.fftSize);
    ctx.createMediaStreamSource(stream).connect(an);
    const began = Date.now();
    const timer = window.setInterval(() => {
      an.getByteTimeDomainData(buf);
      const loud = Math.min(1, Math.max(...buf.map((x) => Math.abs(x - 128))) / 60);
      setBars((b) => [...b.slice(1), loud]);
      const s = Math.floor((Date.now() - began) / 1000); setSeconds(s);
      if (s >= 175) stopper.current();
    }, 80);
    rec.ondataavailable = (e) => chunks.push(e.data);
    rec.onstop = () => {
      clearInterval(timer); stream.getTracks().forEach((t) => t.stop()); ctx.close();
      if (mine === job.current) accept(new Blob(chunks, { type: rec.mimeType }));
    };
    stopper.current = () => { if (rec.state !== "inactive") rec.stop(); };
    rec.start(); setSeconds(0); setBars(Array(BARS).fill(0)); setState("rec");
  };
  // Changing the language after recording replaces the transcript instead of adding a second one.
  const speak = (spoken: string) => {
    const v = live.current, next = { ...v, spoken, text: v.transcribed ? typed.current : v.text, transcribed: false };
    live.current = next; onChange(next);
    if (next.audio) transcribe(next.audio);
  };
  const time = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
  const pad = large ? "min-h-24 text-xl" : "min-h-14";
  return <div className="space-y-4">
    {askLanguage && <label className="flex flex-wrap items-center gap-3 text-sm font-medium">Langue parlée
      <select className="field max-w-52" disabled={state === "rec"} value={value.spoken} onChange={(e) => speak(e.target.value)}>{SPOKEN.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select></label>}
    {state === "idle" && <div className="flex flex-wrap gap-3"><Button kind="primary" className={`min-w-60 flex-1 ${pad}`} onClick={start}><Mic size={large ? 30 : 20} /> Appuyer pour parler</Button>
      <Button className={pad} onClick={() => file.current?.click()}><Upload size={20} /> Importer un audio</Button>
      <input ref={file} type="file" hidden aria-label="Fichier audio" accept="audio/*,.mp3,.wav,.m4a,.ogg,.webm" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) f.size > 25 * 1024 * 1024 ? setError("Fichier trop volumineux (25 Mo maximum).") : accept(f); }} /></div>}
    {state === "rec" && <><div data-recording className="flex h-16 items-center gap-1" aria-hidden>{bars.map((b, i) => <span key={i} className="flex-1 rounded-full bg-alert transition-[height] duration-100" style={{ height: `${8 + b * 92}%` }} />)}</div>
      <Button kind="danger" className={`w-full ${pad}`} onClick={() => stopper.current()}><Square size={20} fill="currentColor" /> Terminer <span className="nums">{time}</span></Button></>}
    {state === "done" && url && <div className="rise flex flex-wrap items-center gap-3"><audio controls src={url} className="min-w-0 flex-1" /><Button onClick={reset}><RotateCcw size={16} /> Recommencer</Button></div>}
    {error && <Notice>{error}</Notice>}
    <div><div className="mb-1 flex items-center justify-between gap-3"><label htmlFor="voice-text" className="text-sm font-medium">{value.transcribed ? "Voici ce que nous avons compris. Corrigez si besoin." : state === "done" ? "Transcription" : "Ou écrivez ici"}</label>
      {value.transcribed && <span className="rise text-ok"><Check size={20} aria-label="Transcription terminée" /></span>}</div>
      <div aria-live="polite">{busy ? <div className="field min-h-28 space-y-3 py-4"><p className="text-sm font-medium text-brand">Transcription en cours…</p>{["w-11/12", "w-8/12"].map((w) => <div key={w} className={`shimmer h-4 rounded ${w}`} />)}</div>
        : reveal ? <p className="field min-h-28 whitespace-pre-wrap" onClick={() => setReveal(null)}>{reveal.split(/(\s+)/).map((w, i, all) => <span key={i} className="word" style={{ animationDelay: `${(i / all.length) * 1.6}s` }}>{w}</span>)}</p>
          : <textarea id="voice-text" className={`field min-h-28 ${large ? "text-lg" : ""}`} maxLength={6000} value={value.text} onChange={(e) => onChange({ ...value, text: e.target.value })} />}</div></div>
  </div>;
}

export const VITALS: [string, string, string][] = [["sbp", "PAS", "mmHg"], ["dbp", "PAD", "mmHg"], ["hr", "FC", "/min"], ["rr", "FR", "/min"], ["spo2", "SpO₂", "%"], ["temp", "Temp.", "°C"], ["gcs", "Glasgow", "/15"]];
export type VitalDraft = Record<string, string>;
export const vitalBody = (d: VitalDraft) => Object.fromEntries(Object.entries(d).filter(([, v]) => v.trim()).map(([k, v]) => [k, Number(v.replace(",", "."))]));
export function VitalInputs({ value, onChange }: { value: VitalDraft; onChange: (v: VitalDraft) => void }) {
  return <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">{VITALS.map(([k, l, u]) => <Field key={k} label={`${l} (${u})`}>
    <input className="field nums" inputMode="decimal" value={value[k] ?? ""} onChange={(e) => onChange({ ...value, [k]: e.target.value.replace(/[^\d.,]/g, "") })} /></Field>)}</div>;
}
