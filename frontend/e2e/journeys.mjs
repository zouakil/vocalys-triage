// Full journeys, one after the other, then sizes and screenshots.   node e2e/journeys.mjs   (ONLY=regex runs some groups, VERBOSE=1 shows details)
import { BASE, api, button, byName, check, finish, group, intake, kiosk, open, overflow, patient, server, shot, sleep, until, visits } from "./lib.mjs";

await server.start();
const run = Date.now().toString(36).slice(-4);
const N = { text: `Texte ${run}`, mic: `Micro ${run}`, rel: `Proche ${run}`, amb: `Ambulance ${run}`, all: `Parcours ${run}` };
const choose = (p, name) => p.locator("li button", { hasText: name }).first().click();

await group("1 arrivals", async () => {
  const p = await open("/borne");
  await kiosk(p, { name: N.text, text: "Mal au ventre depuis hier", allergies: "Pénicilline" });
  await button(p, "Envoyer").click();
  await p.getByText("Votre arrivée est enregistrée").waitFor();
  check("kiosk text: ticket shown", /P-\d+/.test(await p.locator("p.pop").innerText()));
  await button(p, "Terminer").click();
  await kiosk(p, { name: N.mic });
  await button(p, "Appuyer pour parler").click(); await sleep(1500); await button(p, "Terminer").click();
  await p.getByText("Voici ce que nous avons compris").waitFor(); await sleep(2400);
  check("kiosk microphone: transcript read back", (await p.locator("#voice-text").inputValue()).includes("Transcription simulée"));
  await button(p, "Envoyer").click(); await p.getByText("Votre arrivée est enregistrée").waitFor(); await button(p, "Terminer").click();
  await kiosk(p, { name: N.rel, who: "J'accompagne quelqu'un", text: "Mon père est tombé" });
  await button(p, "Envoyer").click(); await p.getByText("Votre arrivée est enregistrée").waitFor();
  const rows = await visits(), v = (n) => rows.find((x) => x.name === n);
  check("three arrivals stored once with the right mode", v(N.text)?.arrival_mode === "walk_in" && v(N.mic)?.arrival_mode === "walk_in" && v(N.rel)?.arrival_mode === "relative" && rows.filter((x) => Object.values(N).includes(x.name)).length === 3);
  check("microphone recording kept with the visit", (await api("ioa", `/visits/${v(N.mic).id}`)).reports[0].has_audio);

  const a = await open("/", { user: "ambulance" });
  await a.getByLabel("Patient (si connu)").fill(N.amb); 
  await a.locator("#voice-text").fill("Chute de 3 mètres [[level=2]]"); await a.getByLabel("PAS (mmHg)").fill("110");
  await button(a, "Prévenir les urgences").click(); await a.getByText(/Pré-alerte S-\d+ transmise/).waitFor();
  await until(async () => (await byName(N.amb))[0]?.proposed === "2");
  await a.locator("li", { hasText: N.amb }).getByRole("button", { name: "Patient arrivé" }).click();
  check("ambulance: pre-alert then arrival", !!await until(async () => (await byName(N.amb))[0]?.status === "awaiting_triage"));
});

await group("1 full care", async () => {
  await patient(N.all, { text: "Cheville tordue [[level=3B]]", sex: "M", allergies: "Latex" });
  const n = await open("/", { user: "ioa" });
  await choose(n, N.all); await button(n, "Saisir").click();
  await n.getByLabel("FC (/min)").fill("88"); await button(n, "Enregistrer").click(); await n.getByText("88/min").waitFor();
  await n.getByRole("radiogroup", { name: "Priorité" }).getByRole("radio", { name: /^3B/ }).click();
  await n.getByLabel("Médecin", { exact: false }).selectOption({ label: await n.locator("select option", { hasText: /^Dr Claire Martin,/ }).innerText() });
  await n.getByLabel("Emplacement").fill("Box 4"); await button(n, "Valider", true).click();
  await n.getByText(/Priorité 3B validée par Nadia/).waitFor(); check("nurse triage validated", true);
  await n.context().close();

  const d = await open("/", { user: "dr.martin" });
  await choose(d, N.all); await button(d, "Prendre en charge").click(); await d.getByText("Prise en charge médicale débutée").waitFor();
  await button(d, "Autre examen").click(); await d.getByLabel("Région").fill("cheville droite"); await d.getByLabel("Indication").fill("recherche de fracture");
  await button(d, "Envoyer à la radiologie").click(); await d.getByText("Demandé", { exact: true }).waitFor();
  for (const [k, l] of [["medication", "Paracétamol 1 g per os"], ["comfort", "Couverture chaude"]]) { await d.getByLabel("Type de soin").selectOption(k); await d.getByLabel("Consigne").fill(l); await button(d, "Ajouter").click(); await d.getByText(`: ${l}`).first().waitFor(); }

  const r = await open("/", { user: "radio" });
  await r.locator("li button", { hasText: N.all }).click({ timeout: 15000 });
  await r.getByLabel("Salle").fill("Radio 2"); await button(r, "Réserver le créneau").click();
  await button(r, "Commencer l'examen").click(); await r.getByLabel("Conclusion").fill("Pas de fracture."); await button(r, "Signer et envoyer").click();
  await r.getByText("Compte rendu transmis").waitFor(); await r.context().close();
  await button(d, "Marquer comme lu").click({ timeout: 15000 }); await d.getByText("Lu par Dr Claire Martin").waitFor(); check("imaging: order, schedule, report, read", true);

  const i = await open("/", { user: "ide" });
  const med = i.locator("li", { hasText: "Paracétamol 1 g per os" }).filter({ hasText: N.all });
  check("ide sees allergies on a medication", (await med.innerText()).includes("Latex"));
  await med.getByRole("button", { name: "Fait" }).click(); await i.context().close();
  const s = await open("/", { user: "as" });
  check("as does not see the medication", await s.locator("li", { hasText: "Couverture" }).filter({ hasText: N.all }).waitFor().then(() => s.getByText("Paracétamol 1 g").count()) === 0);
  await s.locator("li", { hasText: "Couverture" }).filter({ hasText: N.all }).getByRole("button", { name: "Fait" }).click();
  await d.getByText("Fait, Marc Leroy").waitFor(); await d.getByText("Fait, Julie Petit").waitFor(); check("tasks done appear live for the doctor", true);
  await s.goto(`${BASE}/tableau`); await s.getByText("Pris en charge").waitFor(); await s.getByText("Box 4").first().waitFor();
  check("board shows tickets and no names", !(await s.locator("main").innerText()).includes(run));
  await d.getByRole("radio", { name: "Retour à domicile" }).click(); await d.getByLabel("Note et consignes").fill("Repos"); await button(d, "Clôturer le dossier").click();
  await d.getByText("Retour à domicile. Repos").waitFor(); check("discharge", (await visits(true)).some((v) => v.name === N.all));
});

await group("1 admin", async () => {
  const a = await open("/", { user: "admin" });
  await button(a, "Ajouter une personne").click(); await a.getByLabel("Nom complet").fill(`Zoé Test ${run}`); await a.getByRole("radio", { name: "Aide-soignant" }).click();
  await button(a, "Créer le compte").click(); await a.getByText("Accès à transmettre").waitFor();
  const [username, password] = await a.locator("dialog dd").allInnerTexts();
  const p = await open("/");
  await p.getByLabel("Identifiant").fill(username); await p.getByLabel("Mot de passe").fill(password); await button(p, "Se connecter").click();
  await p.getByLabel("Mot de passe provisoire").fill(password); await p.getByLabel(/^Nouveau mot de passe/).fill("nouveau-mdp-1"); await p.getByLabel("Répétez").fill("nouveau-mdp-1"); await button(p, "Enregistrer").click();
  await p.getByText("Soins à réaliser").waitFor(); check("new person logs in and must change the password", true);
  await button(p, "Se déconnecter").click(); await p.getByLabel("Identifiant").fill(username); await p.getByLabel("Mot de passe").fill("nouveau-mdp-1"); await button(p, "Se connecter").click();
  await p.getByText("Soins à réaliser").waitFor(); check("new password works", true);
});

await group("4 sizes", async () => {
  const long = (await visits())[0] ?? await patient(`Taille ${run}`);
  const p = await open("/borne");
  for (const [w, h] of [[390, 844], [820, 1180], [1440, 900]]) {
    await p.setViewportSize({ width: w, height: h });
    await p.evaluate(() => sessionStorage.clear()); await p.goto(`${BASE}/borne`); const wide = [await overflow(p)];
    await kiosk(p, { text: "Test", name: "x" }); wide.push(await overflow(p)); await shot(p, `kiosk-${w}`);
    check(`kiosk ${w}: no horizontal overflow`, Math.max(...wide) <= 0, wide);
    for (const [u, paths] of Object.entries({ ioa: ["/dossiers", `/dossiers/${long.id}`, "/soins"], "dr.martin": ["/dossiers", `/dossiers/${long.id}`], ide: ["/soins"], as: ["/soins"], radio: ["/radiologie"], ambulance: ["/ambulance"], admin: ["/personnel", "/tableau", "/compte"] })) {
      const me = await (await fetch(`${BASE}/api/login`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ username: u, password: "demo" }) })).json();
      await p.evaluate((s) => sessionStorage.setItem("triage-session", JSON.stringify(s)), me);
      const bad = [];
      for (const path of paths) { await p.goto(BASE + path); await p.locator("main").waitFor(); await sleep(300); const o = await overflow(p); if (o > 0) bad.push(`${path} +${o}px`); await shot(p, `${u}-${path.split("/")[1]}${path.split("/")[2] ? "-case" : ""}-${w}`); }
      const nav = await p.locator("header nav a").evaluateAll((a) => a.every((x) => { const r = x.getBoundingClientRect(); return r.width && r.left >= 0 && r.right <= innerWidth; }));
      check(`${u} ${w}: no overflow, nav reachable`, !bad.length && nav, bad);
      check(`${u} ${w}: password page reachable from the header`, await p.locator('header a[href="/compte"]').isVisible());
    }
  }
});
await finish();
