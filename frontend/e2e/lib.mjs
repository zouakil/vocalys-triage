// Shared helpers. Starts its own isolated copy on 8114 (fake AI, throwaway database) unless one already answers.
import { chromium } from "playwright-core";
import { execFileSync, spawn } from "node:child_process";
import { mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

export const BASE = "http://127.0.0.1:8114";
export const SHOTS = process.env.SHOTS ?? join(tmpdir(), "triage_e2e");
mkdirSync(SHOTS, { recursive: true });
const BACKEND = fileURLToPath(new URL("../../backend/", import.meta.url));
export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const up = () => fetch(`${BASE}/api/health`).then((r) => r.ok, () => false);

export const server = {
  pid: null,
  async start(keep = false) {
    if (await up()) return console.log("INFO  using the copy already running on 8114 (restart checks are skipped)");
    const p = spawn(join(BACKEND, "../.venv/Scripts/python.exe"), ["-m", "stress.stack", "run", "ui", "8114", ...(keep ? ["keep"] : [])], { cwd: BACKEND, stdio: ["ignore", "pipe", "inherit"] });
    server.pid = await new Promise((ok, no) => { p.stdout.on("data", (d) => { const m = /pid (\d+)/.exec(d); if (m) ok(+m[1]); }); p.on("exit", () => no(new Error("copy did not start"))); });
  },
  stop() { if (server.pid) try { execFileSync("taskkill", ["/PID", String(server.pid), "/T", "/F"], { stdio: "ignore" }); } catch { /* already stopped */ } server.pid = null; },
};

let failed = 0, passed = 0;
export const check = (name, ok, detail = "") => { ok ? passed++ : failed++; console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail !== "" && (!ok || process.env.VERBOSE) ? `  [${detail}]` : ""}`); return ok; };
/** Run a group; an exception is a failure of the test itself and is labelled so. */
export async function group(name, fn) {
  if (process.env.ONLY && !name.match(new RegExp(process.env.ONLY))) return;
  console.log(`---- ${name}`);
  try { await fn(); } catch (e) { check(`${name}: script reached the end`, false, e.message.split("\n").slice(0, 4).join(" | ")); }
  while (contexts.length) await contexts.pop().close().catch(() => {});
}

let browser;
const contexts = [];
export const problems = [];
export async function open(path = "/", { user, expect = /$^/, ...options } = {}) {
  browser ??= await chromium.launch({ channel: "chrome", headless: true, args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"] });
  const c = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "fr-FR", ...options });
  contexts.push(c);
  c.setDefaultTimeout(8000);
  const p = await c.newPage();
  p.on("pageerror", (e) => problems.push(`${path} pageerror ${e.message}`));
  p.on("console", (m) => { if (m.type() === "error" && !expect.test(m.text())) problems.push(`${path} console ${m.text()} ${m.location().url}`); });
  if (user) { await p.goto(`${BASE}/`); await p.evaluate((s) => sessionStorage.setItem("triage-session", JSON.stringify(s)), await login(user)); }
  await p.goto(BASE + path);
  return p;
}
export async function finish() {
  check("no unexpected page or console error", !problems.length, [...new Set(problems)].slice(0, 6).join(" ; "));
  await browser?.close(); server.stop();
  console.log(`${passed} passed, ${failed} failed`);
  process.exit(failed ? 1 : 0);
}

const sessions = {};
export const login = async (u, password = "demo") => sessions[u] ??= await (await fetch(`${BASE}/api/login`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ username: u, password }) })).json();
export async function api(user, path, body, method = body ? "POST" : "GET") {
  const r = await fetch(`${BASE}/api${path}`, { method, headers: { Authorization: `Bearer ${(await login(user)).token}`, "Content-Type": "application/json" }, body: body && JSON.stringify(body) });
  if (!r.ok) throw new Error(`${path} ${r.status} ${await r.text()}`);
  return r.json();
}
export async function intake(fields) {
  const d = new FormData();
  for (const [k, v] of Object.entries({ sex: "F", age: "40", pain: "3", text: "Douleur", ...fields })) d.set(k, v);
  return (await (await fetch(`${BASE}/api/intake`, { method: "POST", body: d })).json()).ticket;
}
export const visits = (closed = false) => api("ioa", `/visits${closed ? "?closed=true" : ""}`);
export const byName = async (name) => (await visits()).filter((v) => v.name === name);
export async function until(fn, ms = 10000) { const end = Date.now() + ms; let v; while (!(v = await fn()) && Date.now() < end) await sleep(200); return v; }
/** A patient whose analysis is finished. */
export async function patient(name, fields = {}) { await intake({ name, ...fields }); return until(async () => (await byName(name)).find((v) => v.ai !== "running"), 25000); }

export const button = (p, name, exact = false) => p.getByRole("button", { name, exact });
/** Fill the kiosk up to the message step. */
export async function kiosk(p, { name = "", age = "40", sex = "Femme", allergies = "", pain = 3, who = "Pour moi", text } = {}) {
  await button(p, "Français").click(); await button(p, who).click();
  await p.getByLabel("Nom et prénom").fill(name); await p.getByLabel("Âge").fill(age);
  await p.getByRole("radio", { name: sex }).click(); await p.getByLabel("Allergies").fill(allergies);
  await button(p, "Continuer").click(); await p.getByRole("radio", { name: String(pain), exact: true }).click(); await button(p, "Continuer").click();
  await p.getByText("Que se passe-t-il ?").waitFor();
  if (text) await p.locator("#voice-text").fill(text);
}
export const overflow = (p) => p.evaluate(() => document.documentElement.scrollWidth - innerWidth);
export const shot = (p, name, fullPage = true) => p.screenshot({ path: join(SHOTS, `${name}.png`), fullPage });
