import "@fontsource-variable/inter";
import "./index.css";
import { type FormEvent, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Link, NavLink, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { MotionConfig } from "motion/react";
import { LogOut, UserRound } from "lucide-react";
import { EXPIRED, type Me, get, send, session, useLive, useSocket } from "./api";
import { Button, Field, Notice, Tag, useAction } from "./ui";
import { Logo, SLOGAN } from "./Logo";
import { Kiosk } from "./Kiosk";
import { Ambulance } from "./Ambulance";
import { Console } from "./Console";
import { Admin, Password } from "./Admin";
import { Board, Care, Radiology } from "./Teams";

const HOME: Record<string, string> = { ambulance: "/ambulance", nurse: "/dossiers", doctor: "/dossiers", ide: "/soins", as: "/soins", radiology: "/radiologie", admin: "/personnel" };
const DEMO = [["ioa", "Infirmière de tri"], ["dr.martin", "Médecin"], ["ambulance", "Ambulancier"], ["ide", "Infirmière de soins"], ["as", "Aide-soignant"], ["radio", "Radiologie"], ["admin", "Administration"]];

function Login() {
  const [expired] = useState(() => sessionStorage.getItem(EXPIRED) !== null), [demo, setDemo] = useState(false);
  useEffect(() => { sessionStorage.removeItem(EXPIRED); get<{ demo: boolean }>("/health").then((h) => setDemo(h.demo), () => {}); }, []);
  const [username, setUser] = useState(""), [password, setPass] = useState("");
  const { busy, error, run } = useAction();
  const enter = (u: string, p: string) => run(async () => session.set(await send<Me>("/login", { username: u, password: p })));
  return <main className="mx-auto grid min-h-screen max-w-5xl items-center gap-10 p-6 md:grid-cols-2">
    <div className="rise"><Logo className="mb-5 text-brand" size={72} /><h1 className="text-5xl font-bold tracking-tight">Vocalys</h1>
      <p className="mt-2 text-xl font-semibold text-brand">{SLOGAN}</p>
      <p className="mt-3 max-w-md text-lg text-mute">De l'arrivée à la sortie : tri, soins et imagerie dans une même file.</p>
      <Link to="/borne" className="mt-6 inline-block rounded-xl border border-brand px-4 py-3 font-semibold text-brand hover:bg-tint">Ouvrir la borne patient</Link></div>
    <div className="rise card p-6" style={{ animationDelay: "120ms" }}><form className="space-y-4" onSubmit={(e: FormEvent) => { e.preventDefault(); enter(username, password); }}>
      <h2 className="text-xl font-semibold">Connexion du personnel</h2>
      <Field label="Identifiant"><input className="field" autoComplete="username" value={username} onChange={(e) => setUser(e.target.value)} /></Field>
      <Field label="Mot de passe"><input className="field" type="password" autoComplete="current-password" value={password} onChange={(e) => setPass(e.target.value)} /></Field>
      {expired && !error && <Notice tone="warn">Votre session a expiré ou a été fermée. Reconnectez-vous.</Notice>}{error && <Notice>{error}</Notice>}
      <Button type="submit" kind="primary" className="w-full" disabled={busy || !username || !password}>Se connecter</Button></form>
      {demo && <div className="mt-6 border-t border-line pt-4"><p className="mb-2 text-sm text-mute">Comptes de démonstration</p>
        <div className="grid grid-cols-2 gap-2">{DEMO.map(([u, l]) => <Button key={u} className="text-sm" disabled={busy} onClick={() => enter(u, "demo")}>{l}</Button>)}</div></div>}</div>
  </main>;
}

function Shell({ me }: { me: Me }) {
  const online = useSocket(me);
  const { data: health } = useLive<{ fhir: { online: boolean; waiting: number; rejected: number } }>("/health");
  const link = ({ isActive }: { isActive: boolean }) => `rounded-xl px-3 py-2 font-medium ${isActive ? "bg-white/15" : "hover:bg-white/10"}`;
  const home = HOME[me.role];
  const fixed = useLocation().pathname.startsWith("/dossiers");  // the list and the case scroll inside their own column
  return <div className={`flex min-h-screen flex-col ${fixed ? "lg:h-screen" : ""}`}>
    <header className="flex flex-wrap items-center gap-x-4 gap-y-2 bg-brand-dark px-4 py-2 text-white">
      <span className="flex items-center gap-2 text-lg font-bold"><Logo size={26} /> Vocalys</span>
      <nav className="flex gap-1 text-sm"><NavLink to={home} className={link}>Mon poste</NavLink>
        {me.role === "nurse" && <NavLink to="/soins" className={link}>Soins</NavLink>}<NavLink to="/tableau" className={link}>Tableau</NavLink></nav>
      <div className="ml-auto flex items-center gap-3 text-sm">
        {health && !health.fhir.online && <Tag tone="warn">SIH hors ligne{health.fhir.waiting > 0 && `, ${health.fhir.waiting} envois en attente`}</Tag>}
        {health && health.fhir.rejected > 0 && <Tag tone="alert">{health.fhir.rejected} envois FHIR refusés</Tag>}
        <NavLink to="/compte" className="rounded-xl p-2 hover:bg-white/10" title="Changer mon mot de passe" aria-label={`${me.name}, changer mon mot de passe`}><UserRound size={18} className="sm:hidden" /><span className="hidden sm:inline">{me.name}</span></NavLink>
        <button className="rounded p-2 hover:bg-white/10" aria-label="Se déconnecter" onClick={() => { send("/logout").catch(() => {}); session.set(null); }}><LogOut size={18} /></button></div>
    </header>
    {!online && <div role="alert" className="bg-warn-tint px-4 py-2 text-center text-sm font-semibold text-warn">Mises à jour en direct interrompues. Reconnexion en cours, les données peuvent dater.</div>}
    {me.must_change ? <Password me={me} forced /> : <Routes>
      {me.role === "admin" && <Route path="/personnel" element={<Admin me={me} />} />}<Route path="/compte" element={<Password me={me} />} />
      {me.role === "ambulance" && <Route path="/ambulance" element={<Ambulance />} />}
      {["nurse", "doctor"].includes(me.role) && <Route path="/dossiers/:id?" element={<Console me={me} />} />}
      {["ide", "as", "nurse"].includes(me.role) && <Route path="/soins" element={<Care me={me} />} />}
      {me.role === "radiology" && <Route path="/radiologie" element={<Radiology />} />}
      <Route path="/tableau" element={<Board />} /><Route path="*" element={<Navigate to={home} replace />} />
    </Routes>}</div>;
}

function App() {
  const [me, setMe] = useState(session.get());
  useEffect(() => { const f = () => setMe(session.get()); window.addEventListener("session", f); return () => window.removeEventListener("session", f); }, []);
  return <Routes><Route path="/borne" element={<Kiosk />} /><Route path="*" element={me ? <Shell key={me.token} me={me} /> : <Login />} /></Routes>;
}
createRoot(document.getElementById("root")!).render(<MotionConfig reducedMotion="user"><BrowserRouter><App /></BrowserRouter></MotionConfig>);
