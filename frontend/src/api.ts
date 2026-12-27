import { useCallback, useEffect, useRef, useState } from "react";

export type Me = { id: string; name: string; role: string; token: string; must_change?: boolean };
export type Level = "1" | "2" | "3A" | "3B" | "4" | "5";
export type Imaging = { modality: string; body_site: string; reason: string };
export type Summary = {
  id: string; ticket: string; status: string; name: string | null; age: number | null; sex: string; arrival_mode: string;
  created_at: string; arrived_at: string | null; eta_at: string | null; pain: number | null; immediate: boolean;
  priority: Level | null; proposed: Level | null; needs_review: boolean; retriage: boolean; ai: string;
  complaint: string | null; pathway: string | null; location: string | null; doctor: string | null; doctor_id: string | null;
  due_at: string | null; disposition: string | null; tasks_open: number;
  imaging: { modality: string; status: string; reviewed: boolean }[];
};
export const plain = (s: string) => s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
export type Order = Imaging & {
  id: string; urgent: boolean; status: string; ordered_by: string; room: string | null; scheduled_at: string | null;
  result: string | null; reviewed_by: string | null; delivery: "late" | "rejected" | null;
};
export type Report = {
  id: string; speaker: string; at: string; text: string | null; language: string | null; status: string; error: string | null;
  voice: { stress: number; emotions: { label: string; score: number }[] } | null; has_audio: boolean; atmist: Record<string, string> | null;
};
export type VitalSet = { sbp: number | null; dbp: number | null; hr: number | null; rr: number | null; spo2: number | null; temp: number | null; gcs: number | null };
export type Detail = Summary & {
  nurse_can_discharge: boolean;
  pregnant: string; allergies: string | null; priority_by: string | null; priority_at: string | null; override_reason: string | null; closing_note: string | null;
  proposal: { level: Level | null; reasons: { source: string; level: Level; text: string }[]; pathway: string | null; imaging: Imaging[]; symptoms: string[]; red_flags: string[]; questions: string[]; voice_recheck: boolean };
  reports: Report[]; vitals: (VitalSet & { at: string; by: string })[]; orders: Order[];
  tasks: { id: string; kind: string; label: string; status: string; done_by: string | null }[];
  timeline: { at: string; actor: string; action: string }[];
};

const KEY = "triage-session";
export const EXPIRED = "triage-expired";
export const session = {
  get: (): Me | null => JSON.parse(sessionStorage.getItem(KEY) ?? "null"),
  set: (me: Me | null) => { me ? sessionStorage.setItem(KEY, JSON.stringify(me)) : sessionStorage.removeItem(KEY); window.dispatchEvent(new Event("session")); },
};

export async function request(path: string, init: RequestInit = {}): Promise<Response> {
  const me = session.get();
  let r: Response;
  try {
    r = await fetch(`/api${path}`, { ...init, headers: { ...(me ? { Authorization: `Bearer ${me.token}` } : {}), ...init.headers } });
  } catch { throw new Error("Serveur injoignable. Vérifiez la connexion puis réessayez."); }
  if (r.status === 401 && me && session.get()?.token === me.token) { sessionStorage.setItem(EXPIRED, "1"); session.set(null); }
  if (!r.ok) {
    const body = await r.json().catch(() => null);
    throw new Error(typeof body?.detail === "string" ? body.detail : r.status === 422 ? "Certaines valeurs sont invalides." : `Erreur du serveur (${r.status})`);
  }
  return r;
}
export const get = async <T,>(path: string): Promise<T> => (await request(path)).json();
export const send = async <T,>(path: string, body: unknown = {}, method = "POST"): Promise<T> =>
  (await request(path, { method, body: JSON.stringify(body), headers: { "Content-Type": "application/json" } })).json();
export const sendForm = async <T,>(path: string, body: FormData): Promise<T> => (await request(path, { method: "POST", body })).json();

/** Load a path and keep it fresh: on every server change, plus a slow poll as a safety net. */
export function useLive<T>(path: string | null) {
  const [state, setState] = useState<{ path: string | null; data: T | null; error: string | null }>({ path, data: null, error: null });
  const latest = useRef(0), running = useRef<Promise<void> | null>(null), again = useRef(false);
  // One request at a time. A change arriving meanwhile asks for one more, so answers are never thrown away.
  const reload = useCallback((): Promise<void> => {
    if (!path) return Promise.resolve();
    if (running.current) { again.current = true; return running.current; }
    const n = latest.current;
    const load = async () => {
      do {
        again.current = false;
        try { const data = await get<T>(path); if (n === latest.current) setState({ path, data, error: null }); }
        catch (e) { if (n === latest.current) setState((s) => ({ path, data: s.path === path ? s.data : null, error: (e as Error).message })); }
      } while (again.current && n === latest.current);
    };
    const mine = load().finally(() => { if (running.current === mine) running.current = null; });
    return (running.current = mine);
  }, [path]);
  useEffect(() => {
    reload();
    const timer = setInterval(reload, 15000);
    window.addEventListener("live", reload);
    return () => { latest.current++; running.current = null; clearInterval(timer); window.removeEventListener("live", reload); };
  }, [reload]);
  return { data: state.path === path ? state.data : null, error: state.path === path ? state.error : null, reload };
}

export function useSocket(me: Me | null) {
  const [online, setOnline] = useState(true);
  useEffect(() => {
    if (!me) return;
    let ws: WebSocket, timer: number, stop = false;
    const open = () => {
      ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/ws`);
      ws.onopen = () => { ws.send(me.token); setOnline(true); window.dispatchEvent(new Event("live")); };
      ws.onmessage = () => window.dispatchEvent(new Event("live"));
      ws.onclose = () => { if (!stop) { setOnline(false); timer = window.setTimeout(open, 2000); } };
    };
    open();
    return () => { stop = true; clearTimeout(timer); ws.close(); };
  }, [me?.token]);
  return online;
}

export function useNow(ms = 15000) {
  const [t, set] = useState(Date.now());
  useEffect(() => { const i = setInterval(() => set(Date.now()), ms); return () => clearInterval(i); }, [ms]);
  return t;
}
export const clock = (s: string | null) => (s ? new Date(s).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" }) : "");
export const minutes = (from: string, to: number) => Math.round((to - Date.parse(from)) / 60000);
export const span = (m: number) => (m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")}`);
