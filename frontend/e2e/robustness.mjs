// Things that go wrong: abandoned kiosk, lost answers, live updates while typing, restart, accessibility.
// node e2e/robustness.mjs   (ONLY=regex runs some groups, VERBOSE=1 shows details)
import { BASE, api, button, byName, check, finish, group, intake, kiosk, login, open, overflow, patient, server, shot, sleep, until, visits } from "./lib.mjs";

await server.start();
const run = Date.now().toString(36).slice(-4), name = (s) => `${s} ${run}`;
const net = /Failed to load resource|WebSocket/;
const done = (p) => p.getByText("Votre arrivée est enregistrée").waitFor();
const level = (p, l) => p.getByRole("radiogroup", { name: "Priorité" }).getByRole("radio", { name: new RegExp(`^${l},`) });
const caseOf = async (v, user = "ioa", o = {}) => { const p = await open(`/dossiers/${v.id}`, { user, ...o }); await p.locator("h1").waitFor(); return p; };

await group("2 kiosk abandoned", async () => {
  const p = await open("/borne"); await kiosk(p, { name: name("Abandon"), allergies: "Pénicilline", text: "Je suis enceinte" }); // real time: a simulated clock freezes the animations
  const warn = p.getByText("Êtes-vous toujours là"); check("idle kiosk warns before clearing", await warn.waitFor({ timeout: 65000 }).then(() => true, () => false));
  await p.locator("h1").click(); await sleep(700); check("touching the screen keeps the form", await p.locator("#voice-text").inputValue() === "Je suis enceinte" && !await warn.count());
  const cleared = await p.getByText("Quelle langue parlez-vous").waitFor({ timeout: 95000 }).then(() => true, () => false);
  if (cleared) { await button(p, "Français").click(); await button(p, "Pour moi").click(); await p.getByLabel("Allergies").waitFor(); }
  const kept = !cleared || await p.getByLabel("Allergies").inputValue() || await p.getByLabel("Nom et prénom").inputValue();
  check("half-filled form is cleared after 90 s without a touch", !kept, kept);
});

await group("2 kiosk sending", async () => {
  const p = await open("/borne", { expect: net });
  await kiosk(p, { name: name("Double"), text: "a" }); await button(p, "Envoyer").dblclick(); await done(p);
  check("double click on Envoyer: one patient", (await byName(name("Double"))).length === 1);
  await button(p, "Terminer").click();
  const lose = () => p.route("**/api/intake", async (r) => { await r.fetch(); await r.abort(); }, { times: 1 });
  await kiosk(p, { name: name("Perdu"), text: "a" }); await lose(); await button(p, "Envoyer").click(); await p.getByText("Serveur injoignable").waitFor();
  await button(p, "Envoyer").click(); await done(p);
  check("answer lost, sent again: one patient", (await byName(name("Perdu"))).length === 1, `${(await byName(name("Perdu"))).map((v) => v.ticket)} for one person`);
  await button(p, "Terminer").click();
  await kiosk(p, { name: name("Panne"), text: "Texte gardé" }); await p.route("**/api/**", (r) => r.abort()); await button(p, "Envoyer").click();
  check("server unreachable: announced with role=alert, text kept", await p.getByRole("alert").innerText().then((t) => t.includes("injoignable")) && await p.locator("#voice-text").inputValue() === "Texte gardé");
  await p.unroute("**/api/**"); await button(p, "Envoyer").click(); await done(p); check("server back: sending works", (await byName(name("Panne"))).length === 1);
  await button(p, "Terminer").click();
  await kiosk(p, { name: name("Retour"), text: "a" }); await button(p, "Retour").click(); await p.getByText("Quelle est votre douleur").waitFor(); await sleep(400);
  await button(p, "Continuer").dblclick({ delay: 20 }); await sleep(800);
  check("double click on Continuer never sends the form", !(await byName(name("Retour"))).length);
});

await group("2 kiosk emergency", async () => {
  const p = await open("/borne", { expect: net, viewport: { width: 390, height: 844 } });
  const help = button(p, "Appeler de l'aide"), called = () => p.getByText("L'équipe est prévenue").waitFor(), count = async () => (await visits()).filter((v) => v.immediate).length;
  const start = await count();
  const steps = [async () => {}, () => button(p, "Français").click(), () => button(p, "Pour moi").click(), async () => { await p.getByLabel("Âge").fill("50"); await p.getByRole("radio", { name: "Femme" }).click(); await button(p, "Continuer").click(); }, async () => { await p.getByRole("radio", { name: "9", exact: true }).click(); await button(p, "Continuer").click(); }];
  for (let n = 0; n < 5; n++) { for (const s of steps.slice(0, n + 1)) await s(); await help.click(); await called(); await button(p, "Terminer").click(); }
  check("emergency button works at each of the 5 steps", await count() === start + 5);
  await kiosk(p, { name: name("Rec") }); await button(p, "Appuyer pour parler").click(); await button(p, "Terminer").waitFor(); await help.click(); await called(); check("emergency while recording", true); await button(p, "Terminer").click();
  await kiosk(p, { name: name("Bloque"), text: "a" });
  let release; const held = new Promise((r) => (release = r)); await p.route("**/api/intake", async (r) => { await held; await r.continue().catch(() => {}); });
  await button(p, "Envoyer").click(); await sleep(6000);
  check("emergency button usable while a slow Envoyer is running", await help.isEnabled(), "disabled for as long as the request hangs, no timeout"); await shot(p, "kiosk-emergency-disabled", false);
  release(); await p.unrouteAll({ behavior: "ignoreErrors" }); await p.goto(`${BASE}/borne`);
  await button(p, "Français").click(); await button(p, "Pour moi").click(); await p.getByLabel("Âge").waitFor(); await sleep(400);
  await p.route("**/api/intake", (r) => r.abort()); await help.click(); await p.getByRole("alert").waitFor(); await sleep(300);
  const box = await p.getByRole("alert").boundingBox(); await shot(p, "kiosk-emergency-failed", false);
  check("failed emergency call: message visible without scrolling (390x844)", box.y + box.height <= 844, `message at y=${Math.round(box.y)}`);
});

await group("2 kiosk final screen and navigation", async () => {
  const p = await open("/"); await p.clock.install(); await p.reload(); await p.getByRole("link", { name: "Ouvrir la borne" }).click();
  await kiosk(p, { text: "a", name: name("Fin") }); await button(p, "Envoyer").click(); await done(p);
  await p.clock.runFor(44000); const still = await p.getByText("Votre arrivée est enregistrée").isVisible(); await p.clock.runFor(2000);
  check("ticket screen resets at 45 s", still && await p.getByText("Quelle langue").isVisible());
  await button(p, "Appeler de l'aide").click(); await p.getByText("L'équipe est prévenue").waitFor(); await p.clock.runFor(119000); const red = await p.getByText("L'équipe est prévenue").isVisible(); await p.clock.runFor(2000);
  check("emergency screen resets at 120 s", red && await p.getByText("Quelle langue").isVisible());
  await p.context().close();
  const q = await open("/"); await q.getByRole("link", { name: "Ouvrir la borne" }).click(); await kiosk(q, { name: name("Nav"), text: "a" }); await q.goBack(); await sleep(500);
  check("browser Back stays inside the kiosk form", q.url().endsWith("/borne"), `goes to ${q.url()} (staff login), form lost`);
  await q.goto(`${BASE}/borne`); await kiosk(q, { name: name("Nav"), text: "a" }); await q.reload(); check("refresh starts a blank form", await q.getByText("Quelle langue").isVisible());
  await button(q, "English").click(); await sleep(500); const h = await q.locator("h1").innerText();
  check("choosing English changes the questions", h !== "Pour qui venez-vous ?", `still "${h}"`);
});

await group("2 kiosk microphone", async () => {
  const p = await open("/borne");
  await p.evaluate(() => { const m = navigator.mediaDevices; window.real = m.getUserMedia.bind(m); m.getUserMedia = async () => { throw new DOMException("no", "NotAllowedError"); }; });
  await kiosk(p); await button(p, "Appuyer pour parler").click();
  check("microphone refused: clear message, typing still possible", await p.getByRole("alert").innerText().then((t) => t.includes("Micro indisponible")) && await p.locator("#voice-text").isEditable());
  await p.evaluate(() => { window.streams = []; navigator.mediaDevices.getUserMedia = async (c) => { await new Promise((r) => setTimeout(r, 300)); const s = await window.real(c); window.streams.push(s); return s; }; });
  const live = () => p.evaluate(() => window.streams.filter((s) => s.getTracks().some((t) => t.readyState === "live")).length);
  await button(p, "Appuyer pour parler").dblclick(); await sleep(1500); await button(p, "Terminer").click(); await p.getByText("Voici ce que").waitFor(); await sleep(2400); await button(p, "Envoyer").click(); await done(p); await sleep(300);
  check("double click on the microphone: nothing still recording after sending", await live() === 0, `${await live()} of ${await p.evaluate(() => window.streams.length)} microphone streams still live on the ticket screen`);
  await button(p, "Terminer").click(); await p.evaluate(() => { window.streams = []; });
  await kiosk(p); await button(p, "Appuyer pour parler").click(); await button(p, "Retour").click(); await sleep(1500);
  check("leaving the step while the microphone opens: it is released", await live() === 0, `${await live()} stream live after Retour`);
});

await group("3 live update while triaging", async () => {
  await intake({ name: name("Course"), text: "Douleur [[level=4]] [[delay=8]]" });
  const v = (await byName(name("Course")))[0], p = await caseOf(v);
  await level(p, "2").click(); await p.getByRole("radio", { name: "Déchocage" }).click(); await p.getByLabel("Emplacement").fill("Box 7"); await shot(p, "race-before", false);
  await until(async () => (await byName(name("Course")))[0].ai === "done", 20000); await p.getByText("Nouvelle proposition : 4").waitFor(); await sleep(300); await shot(p, "race-after", false);
  const kept = await level(p, "2").getAttribute("aria-checked");
  check("AI answer does not replace the level the nurse chose", kept === "true" && await p.getByLabel("Emplacement").inputValue() === "Box 7", `level 4 now selected: ${await level(p, "4").getAttribute("aria-checked")}, location "${await p.getByLabel("Emplacement").inputValue()}"`);
  await button(p, "Valider", true).click(); await p.getByText(/Priorité .* validée par/).waitFor(); const saved = await api("ioa", `/visits/${v.id}`);
  check("Valider saves what the nurse chose (2, Déchocage)", saved.priority === "2" && saved.pathway === "resus", `saved ${saved.priority} / ${saved.pathway}`);
});

await group("3 drafts and selection", async () => {
  const v = await patient(name("Brouillon")), p = await caseOf(v);
  await button(p, "Modifier").click(); await p.getByLabel("Allergies").fill("Arachide (en cours de saisie)");
  await button(p, "Saisir").click(); await p.getByLabel("FC (/min)").fill("77");
  await button(p, "Corriger le texte").click(); await p.locator("main textarea").first().fill("Brouillon de correction");
  await patient(name("Autre"), { text: "x [[level=1]]" }); await sleep(500);
  check("new urgent arrival: same patient stays open, drafts kept", await p.locator("h1").innerText() === name("Brouillon") && await p.getByLabel("FC (/min)").inputValue() === "77" && await p.locator("main textarea").first().inputValue() === "Brouillon de correction" && (await p.getByLabel("Allergies").inputValue()).startsWith("Arachide"));
  await api("dr.martin", `/visits/${v.id}`, { name: v.name, age: 41, sex: "F", pregnant: "unknown", allergies: null }, "PATCH"); await p.getByText("41 ans").first().waitFor(); await sleep(300);
  check("a colleague's edit does not erase the allergies being typed", await p.getByLabel("Allergies").count() > 0, "the form closed by itself, text lost without a message");
  if (!await p.getByLabel("Allergies").count()) await button(p, "Modifier").click();
  await p.getByLabel("Allergies").fill("ERREUR"); await p.locator("section", { hasText: "Identité et terrain" }).last().getByRole("button", { name: "Annuler" }).click(); await button(p, "Modifier").click();
  check("Annuler discards the identity draft", await p.getByLabel("Allergies").inputValue() !== "ERREUR", "cancelled text comes back and would be saved");
  await p.reload(); await p.locator("h1").waitFor(); check("refresh stays on the same patient", await p.locator("h1").innerText() === name("Brouillon"));
  await level(p, "3B").click(); await button(p, "Valider", true).dblclick(); await p.getByText(/Priorité 3B validée/).waitFor(); await sleep(500);
  check("double click on Valider: recorded once", (await api("ioa", `/visits/${v.id}`)).timeline.filter((t) => /Triage validé|réévaluée/.test(t.action)).length === 1);
  await api("dr.martin", `/visits/${v.id}/tasks`, { kind: "medication", label: "Adrénaline 0,5 mg IM" });
  const d = await caseOf(v, "dr.martin", { expect: /409/ }); await d.getByRole("radio", { name: "Retour à domicile" }).click(); await d.getByText("Adrénaline 0,5 mg IM").first().waitFor(); await button(d, "Clôturer le dossier").click(); await sleep(1000);
  const left = (await api("ide", "/tasks")).some((t) => t.visit_id === v.id), closed = (await visits(true)).some((x) => x.id === v.id);
  check("closing with a medication not given asks first", !closed || left, "closed at once, the medication disappears from the nurse's list"); await shot(d, "closed-open-task", false);
  await patient(name("Hélène"));
  await p.goto(`${BASE}/dossiers`); await p.getByPlaceholder("Nom, numéro").fill(name("helene")); await sleep(500); check("search ignores accents", await p.locator("li button").count() === 1, '"helene" does not find "Hélène"');
});

await group("3 sessions", async () => {
  const v = await patient(name("Session")), a = await caseOf(v, "ioa", { expect: net }), b = await a.context().newPage();
  await b.goto(BASE); await button(b, "Radiologie").click(); await b.getByText("Demandes reçues").waitFor(); await a.reload(); await a.locator("h1").waitFor();
  check("two tabs keep two different users", await a.getByText("Nadia Roche").first().isVisible() && await b.getByText("Service Radiologie").first().isVisible()); await b.close();
  await button(a, "Corriger le texte").click(); await a.locator("main textarea").first().fill("Texte long non enregistré");
  await a.evaluate(() => { const s = JSON.parse(sessionStorage.getItem("triage-session")); sessionStorage.setItem("triage-session", JSON.stringify({ ...s, token: "expired" })); window.dispatchEvent(new Event("live")); });
  await a.getByText("Connexion du personnel").waitFor(); await sleep(300);
  check("expired session: the login page says why", /expir/i.test(await a.locator("body").innerText()), "plain login page, no message, typed text lost");
});

await group("3 server restart", async () => {
  if (!server.pid) return console.log("SKIP  the copy was not started by this script");
  const v = await patient(name("Reprise")), p = await caseOf(v, "ioa", { expect: net });
  await p.getByLabel("Emplacement").fill("Box 9"); server.stop();
  check("offline banner appears", await p.getByText("Mises à jour en direct interrompues").waitFor({ timeout: 6000 }).then(() => true, () => false));
  await button(p, "Valider", true).click(); check("saving while offline gives an error", await p.getByText("Serveur injoignable").first().waitFor().then(() => true, () => false)); await shot(p, "offline", false);
  await server.start(true); check("banner clears after restart", await p.getByText("Mises à jour en direct interrompues").waitFor({ state: "hidden", timeout: 15000 }).then(() => true, () => false));
  check("typing kept and saving works after restart", await p.getByLabel("Emplacement").inputValue() === "Box 9" && (await button(p, "Valider", true).click(), await p.getByText(/validée par/).waitFor().then(() => true, () => false)));
});

await group("3 long names and 60 patients", async () => {
  const long = `${"Wolfeschlegelsteinhausenbergerdorff".repeat(3)} 👩‍👩‍👧 ${run}`.slice(0, 120), v = await patient(long, { allergies: "x".repeat(400) });
  for (const w of [390, 1440]) { const p = await caseOf(v, "ioa", { viewport: { width: w, height: 844 } }); await sleep(500); const o = await p.locator("main > section").last().evaluate((e) => e.scrollWidth - e.clientWidth); await shot(p, `long-${w}`); check(`120-character name and allergies at ${w}: everything fits`, o <= 0, `file ${o}px wider than the screen`); await p.context().close(); }
});

const crowd = () => group("3 list with 60 patients", async () => {
  await Promise.all(Array.from({ length: 60 }, (_, i) => intake({ name: `Foule ${i} ${run}`, text: "x" })));
  await until(async () => !(await visits()).some((v) => v.ai === "running"), 90000); await sleep(1000);
  const p = await open("/dossiers", { user: "ioa" }); const listed = (ms) => p.locator("li button").first().waitFor({ timeout: ms }).then(() => true, () => false);
  check("60 patients listed", await listed(5000) && await p.locator("li button").count() >= 60);
  await p.locator("li button").last().click(); await p.locator("h1").waitFor(); check("last of 60 opens, page itself does not scroll", await p.evaluate(() => document.documentElement.scrollHeight - innerHeight) <= 0);
  const v = (await visits())[0]; let stop = false; const burst = (async () => { while (!stop) { api("ioa", `/visits/${v.id}/vitals`, { hr: 80 }).catch(() => {}); await sleep(200); } })();
  await sleep(800); await p.goto(`${BASE}/dossiers`); const ok = await listed(10000); await shot(p, "burst-empty", false); stop = true; await burst;
  check("list still appears while 5 changes a second arrive", ok, "empty for 10 s: every answer is thrown away because a newer request has started");
});

// ---------- accessibility ----------
const contrast = (p) => p.evaluate(() => {
  const g = Object.assign(document.createElement("canvas"), { width: 1, height: 1 }).getContext("2d", { willReadFrequently: true });
  const rgba = (c) => { g.clearRect(0, 0, 1, 1); g.fillStyle = c; g.fillRect(0, 0, 1, 1); const d = g.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255]; };
  const over = (a, b) => a.slice(0, 3).map((x, i) => x * a[3] + b[i] * (1 - a[3]));
  const lum = (c) => c.slice(0, 3).map((x) => (x /= 255) <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4).reduce((s, x, i) => s + x * [0.2126, 0.7152, 0.0722][i], 0);
  // Paint the ancestors in order, treating opacity as a group, with or without the text itself.
  const paint = (e, text) => {
    const chain = [], groups = []; for (let x = e; x; x = x.parentElement) chain.unshift(getComputedStyle(x));
    let c = [255, 255, 255];
    for (const s of chain) { if (+s.opacity < 1) groups.push([c, +s.opacity]); c = over(rgba(s.backgroundColor), c); }
    if (text) c = over(rgba(chain.at(-1).color), c);
    for (const [before, o] of groups.reverse()) c = c.map((x, i) => x * o + before[i] * (1 - o));
    return c;
  };
  const out = new Map();
  for (const e of document.querySelectorAll("body *")) {
    const text = [...e.childNodes].filter((n) => n.nodeType === 3).map((n) => n.data.trim()).join(""), r = e.getBoundingClientRect(), s = getComputedStyle(e);
    if (!text || !r.width || s.visibility === "hidden" || e.closest(":disabled, svg, option, .sr-only, [role=tab]")) continue;
    const a = lum(paint(e, true)), b = lum(paint(e)), ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    const large = parseFloat(s.fontSize) >= 24 || (parseFloat(s.fontSize) >= 18.66 && +s.fontWeight >= 700);
    if (ratio < (large ? 3 : 4.5)) out.set(`${text.slice(0, 24)} ${ratio.toFixed(2)}`, 1);
  }
  return [...out.keys()];
});
const unnamed = (p) => p.locator("input:not([type=file]), select, textarea").evaluateAll((l) => l.filter((e) => !e.labels?.length && !e.getAttribute("aria-label")).map((e) => e.outerHTML.slice(0, 80)));
const tabTo = async (p, target, max = 80) => { for (let i = 0; i < max; i++) { if (await target.evaluate((e) => e === document.activeElement).catch(() => false)) return true; await p.keyboard.press("Tab"); } throw new Error("not reachable with Tab"); };
const ring = (p) => p.evaluate(() => { const s = getComputedStyle(document.activeElement); return s.outlineStyle !== "none" && parseFloat(s.outlineWidth) >= 2; });
const press = async (p, target) => { await target.waitFor(); await tabTo(p, target); const ok = await ring(p); await p.keyboard.press("Enter"); return ok; };

await group("5 keyboard", async () => {
  const p = await open("/borne"), rings = [];
  rings.push(await press(p, button(p, "Français"))); await button(p, "Pour moi").waitFor(); await sleep(400);
  check("kiosk: focus moves to the new step", await p.evaluate(() => document.activeElement !== document.body), "focus falls back to the page body, a screen reader hears nothing");
  rings.push(await press(p, button(p, "Pour moi"))); await p.getByLabel("Âge").waitFor(); await sleep(300); await tabTo(p, p.getByLabel("Nom et prénom")); await p.keyboard.type(name("Clavier")); await tabTo(p, p.getByLabel("Âge")); await p.keyboard.type("44");
  rings.push(await press(p, p.getByRole("radio", { name: "Homme" }))); rings.push(await press(p, button(p, "Continuer"))); await sleep(400); rings.push(await press(p, p.getByRole("radio", { name: "4", exact: true }))); rings.push(await press(p, button(p, "Continuer"))); await sleep(400);
  await tabTo(p, p.locator("#voice-text")); await p.keyboard.type("Au clavier"); rings.push(await press(p, button(p, "Envoyer"))); await done(p);
  check("kiosk with the keyboard only", (await byName(name("Clavier"))).length === 1); check("focus visible at each kiosk step", rings.every(Boolean), rings);
  await until(async () => (await byName(name("Clavier")))[0].ai === "done", 60000);
  const n = await open("/dossiers", { user: "ioa" }); await press(n, n.locator("li button", { hasText: name("Clavier") })); await press(n, level(n, "3B")); await press(n, button(n, "Valider", true));
  check("triage with the keyboard only", await n.getByText(/Priorité 3B validée/).waitFor().then(() => true));
  await n.getByRole("radiogroup", { name: "Sortie" }).getByRole("radio").first().focus(); await button(n, "Saisir").focus(); await n.keyboard.press("Enter"); await sleep(200); check("opening a form does not lose focus", await n.evaluate(() => document.activeElement !== document.body), "Saisir disappears and focus goes to body");
});

await group("5 admin drawer", async () => {
  const p = await open("/personnel", { user: "admin" }), add = button(p, "Ajouter une personne"), focused = () => p.evaluate(() => document.activeElement.textContent.trim().slice(0, 40) || document.activeElement.tagName);
  await add.focus(); await p.keyboard.press("Enter"); await p.locator("dialog").waitFor(); await sleep(400); let out = 0;
  for (let i = 0; i < 40; i++) { await p.keyboard.press("Tab"); if (await p.evaluate(() => document.activeElement !== document.body && !document.activeElement.closest("dialog"))) out++; }
  check("drawer keeps the focus inside", out === 0, out); await p.keyboard.press("Escape"); await sleep(300); check("Escape closes and gives the focus back", !await p.locator("dialog").count() && await focused() === "Ajouter une personne", await focused());
  const row = p.locator("li button", { hasText: "dr.benali" }).first(); await row.focus(); await p.keyboard.press("Enter"); await button(p, "Enregistrer").click(); await p.locator("dialog").waitFor({ state: "detached" }); await sleep(300);
  check("focus comes back after saving", (await focused()).includes("Benali"), `focus on ${await focused()}`);
});

await group("5 contrast, labels, motion", async () => {
  const v = await patient(name("Aplat"), { allergies: "Iode" }), p = await open("/borne");
  const audit = async (where) => { await sleep(700); const c = await contrast(p), u = await unnamed(p); check(`contrast ${where}`, !c.length, c.slice(0, 8).join(", ")); check(`labels ${where}`, !u.length, u); };
  check("page language is French", await p.locator("html").getAttribute("lang") === "fr"); await audit("kiosk language"); await kiosk(p); await audit("kiosk message");
  for (const [u, path] of [["ioa", `/dossiers/${v.id}`], ["ide", "/soins"], ["radio", "/radiologie"], ["ambulance", "/ambulance"], ["admin", "/personnel"], ["admin", "/tableau"]]) { await p.evaluate((s) => sessionStorage.setItem("triage-session", JSON.stringify(s)), await login(u)); await p.goto(BASE + path); await p.locator("main").waitFor(); if (u === "ioa") { await button(p, "Modifier").click(); await button(p, "Saisir").click(); } await audit(`${u} ${path.split("/")[1]}`); }
  const r = await open("/borne", { reducedMotion: "reduce" }); await button(r, "Français").click(); await sleep(60);
  const places = new Set(); for (let i = 0; i < 20; i++) { places.add(await r.evaluate(() => getComputedStyle(document.querySelector("section")).transform)); await sleep(20); }
  check("reduced motion: the step fades and does not slide", places.size <= 3, [...places]);
  const a = await open("/", { user: "ambulance" }); await a.getByRole("checkbox").check(); check("ambulance: a ticked Urgence vitale alone can be sent", await button(a, "Prévenir les urgences").isEnabled(), "button stays grey, nothing says that a text or a recording is required"); await shot(a, "ambulance-vital");
});
await crowd();
await finish();
