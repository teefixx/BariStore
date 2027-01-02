"use strict";
// ---------------------------------------------------------------- setup
/** Setup: one step at a time, each a screen of its own. Its first step goes on by itself once the connection answers. */
function confirmStartAgain() {
  ask({ title: "Start again?", message: "BariStore forgets the pairing, the Apple ID session and its settings, and setup starts from the beginning. Apps stay on the device.",
    ok: "Start again", danger: true, run: reset });
}
/** The language menu (setup's first step and Options › Language): the device's language, or one chosen. */
function languagePicker() {
  const set = S.settings.language || "", name = LANGUAGES.find(([c]) => c === set)?.[1] || t("Device language");
  return `<label class="langpick">${ic("globe")}<span>${esc(name)}</span>${ic("down")}
    <select aria-label="${t("Language")}" onchange="setLanguage(this.value)">
    <option value="" ${set ? "" : "selected"}>${t("Device language")}</option>
    ${LANGUAGES.map(([c, n]) => `<option value="${c}" ${set === c ? "selected" : ""} lang="${c}">${n}</option>`).join("")}</select></label>`;
}
async function setLanguage(code) {
  if (mods.language) await moduleCall("language",{id:""});
  const saved = saveSettings({ language: code });
  useLanguage(wantedLanguage());
  const r = await saved;
  if (!r.ok) toast(r.message, true);
}
/** SideStore hands over its certificate (it asks first) or its pairing file, and opens BariStore again with it. */
const fromSideStore = (what) => actShown("sidestore", { what });
/** A pairing file that is there already stands for pairing in Settings. */
function readyPairing() {
  modulePick(t("Pairing file"), [
    { name: t("Choose the pairing file"), icon: sq("plus", COLOURS.indigo), run: choosePairingFile },
    { name: t("Import from SideStore"), note: "SideStore 0.6.4+", icon: sq("bag", COLOURS.purple), run: () => fromSideStore("pairing") }]);
}
/** Whether the device's iOS, when BariStore could read it, is below `major.minor` (a version read without its minor is
 *  not). Below 17.4 there is no way to it; below 27 its Settings pairs with no app: a computer makes the file. */
function iosBelow(major, minor) {
  const [a, b = 99] = String(S.ios || "").split(".").map(Number);
  return a > 0 && (a < major || (a === major && b < minor));
}
const pairsByFile = () => iosBelow(27, 0);
/** How a computer makes the pairing file, and where it is chosen (setup and Options › Pairing). */
function pairingFileSteps() {
  return `<ol class="actions">
    <li>${t("On a computer, get <b>idevice_pair</b>:")}<div class="cmd"><code dir="ltr">github.com/jkcoxson/<wbr>idevice_pair</code><button class="get" onclick="copyText('https://github.com/jkcoxson/idevice_pair')">${t("Copy")}</button></div></li>
    <li>${t("Connect this device by cable. Under <b>Remote pairing</b>, click <b>Create</b>, then <b>Save to file</b>.")}</li>
    <li>${t("Send the file to this device and choose it here.")}</li></ol>`;
}
function choosePairingFile() {
  pickFile("", (name, data, file) => {
    if (file.size > 1 << 20) { toast("That is not a pairing file.", true); return; }
    actShown("import_pairing", { data });
  });
}
/** Setup's connection check: its last answer, and whether one runs (one at a time; a failing one takes under 2 s). */
let vpnMessage = "", checking = false, checkedAt = 0;
async function check(tapped) {
  if (checking) return;
  checking = true;
  checkedAt = Date.now();
  if (tapped) render();
  try { const r = await act("check"); vpnMessage = r.ok ? "" : r.message; }
  finally { checking = false; render(); }
}
function login() {
  const email = $("#email").value.trim(), password = $("#password").value;
  if (!email || !password) { toast("Enter your Apple ID email and password.", true); return; }
  letFocusGo();
  actShown("login", { email, password });
}
/** Where setup is: 1 the connection, 2 pairing, 3 the Apple ID (also asked for from Options beside enterprise
 *  certificates: `signingIn`), 4 done. */
let signingIn = false;
function setupStep() {
  const st = S.setup;
  return !st.paired ? (st.vpn === true ? 2 : 1) : !st.signed_in && (signingIn || !st.enterprise.length) ? 3 : 4;
}
function signIn() {
  signingIn = true;
  act("settings", { settings: { setup_done: false } });
}
function setupDone() {
  signingIn = false;
  act("settings", { settings: { setup_done: true } });
}
VIEWS.setup = () => {
  const st = S.setup, step = setupStep(), old = iosBelow(17, 4);
  const dots = [1, 2, 3, 4].map((n) => `<i class="${n < step ? "done" : n === step ? "on" : ""}"></i>`).join("");
  const top = `<div class="top"><img src="logo.png" alt=""><b>BariStore</b>${old ? "" : `<div class="steps" aria-label="${t("Step {0} of {1}", step, 4)}">${dots}</div>`}</div>`;
  const again = st.paired || st.signed_in || st.enterprise.length
    ? `<button class="textbtn bad" onclick="confirmStartAgain()">${t("Start again")}</button>` : "";
  if (old) {
    return `<div class="setup">${top}<div style="margin-top:12vh">${sq("warn", COLOURS.orange)}</div>
      <h1>${t("BariStore needs iOS 17.4")}</h1>
      <p class="lead">${t("This device has iOS {0}. Update it in {1}, then type <b>baristore</b> in {2} again.",
        esc(S.ios), t("Settings › General › Software Update"), APP)}</p>
      <div class="end">${languagePicker()}</div></div>`;
  }
  let body = "";
  if (step === 1) {
    // What the check said: off Wi-Fi it says only that; on Wi-Fi, whether the loopback VPN answers.
    const offWifi = vpnMessage.startsWith("Not on Wi-Fi"), noVpn = vpnMessage.startsWith("The loopback VPN is not");
    const state = (ok) => ok == null ? `<span class="muted small">${t("Checking…")}</span>`
      : ok ? `<span class="small good b">${t("Connected")}</span>` : `<span class="small bad b">${t("Not connected")}</span>`;
    const known = !!vpnMessage;
    body = `<h1>${t("Wi-Fi and a loopback VPN")}</h1>
      <p class="lead">${t("Join <b>Wi-Fi</b> and connect a <b>loopback VPN</b>. BariStore continues by itself.")}</p>
      <div class="card" style="margin-top:22px"><div class="li status">${sq("wifi", COLOURS.blue)}<div class="grow">${t("Wi-Fi")}</div>
          ${state(offWifi ? false : noVpn ? true : null)}</div>
        <div class="li status">${sq("shield", COLOURS.indigo)}<div class="grow">${t("Loopback VPN")}</div>${offWifi ? "" : state(noVpn ? false : null)}</div>
        ${navRow("push({kind:'loopback'})", sq("help", COLOURS.grey), t("Set up loopback VPN"))}</div>
      ${known && !offWifi && !noVpn ? `<div class="notice bad">${esc(tr(vpnMessage))}</div>` : ""}
      <div class="wait" style="margin-top:18px"><span class="dot"></span>${t("BariStore checks every few seconds.")}</div>
      <div class="end"><button class="btn sec" onclick="check(true)" ${checking ? "disabled" : ""}>${checking ? t("Checking…") : t("Check again")}</button>
        ${languagePicker()}${again}</div>`;
  } else if (step === 2 && pairsByFile()) {
    body = `<h1>${t("Pair this device")}</h1>
      <p class="lead">${t("Below iOS 27, a computer makes the pairing file, once.")}</p>
      <div style="margin-top:20px">${pairingFileSteps()}</div>
      <div class="end"><button class="btn" onclick="choosePairingFile()">${ic("link")}${t("Choose the pairing file")}</button>
        <button class="textbtn" onclick="fromSideStore('pairing')">${t("Import from SideStore")}</button>${again}</div>`;
  } else if (step === 2) {
    body = `<h1>${t("Pair this device")}</h1>
      <p class="lead">${t("Enable Developer Mode in {0}. After a restart, run <b>baristore</b> in {1} and pair again.", t("Settings › Privacy & Security › Developer Mode"), APP)}</p>
      <details><summary>${t("Developer Mode missing?")}</summary>
        <p>${t("Start pairing to reveal it. The floating window shows the code.")} ${t("If the floating window pauses, tap its play button.")}</p></details>
      ${settingsDrawing()}
      <div class="end"><button class="btn" onclick="startPairing()">${ic("link")}${t("Start pairing")}</button>
        <button class="textbtn" onclick="readyPairing()">${t("Continue with an existing pairing file")}</button>${again}</div>`;
  } else if (step === 3) {
    body = `<h1>${t("Apple ID")}</h1>
      <p class="lead">${t("Sign in with your Apple ID. A free one is enough.")}</p>
      ${st.devmode === false ? `<div class="notice">${t("Developer Mode is off: turn it on in {0} (the device restarts).", t("Settings › Privacy & Security › Developer Mode"))}</div>` : ""}
      <div class="card" style="margin-top:20px">
        <input class="field" id="email" type="email" autocomplete="username" autocapitalize="none" spellcheck="false" placeholder="${t("Apple ID email")}" value="${esc(st.email)}">
        <input class="field" id="password" type="password" autocomplete="current-password" placeholder="${t("Password")}"
          onkeydown="if(event.key==='Enter')login()"></div>
      <div class="foot" style="padding-left:16px;padding-right:16px">${t("Your password stays on this device and is never saved.")}</div>
      <div class="card" style="margin-top:20px">${navRow("push({kind:'anisette'})", sq("server", COLOURS.grey), t("Anisette server"),
        S.settings.anisette ? t("Manual") : t("Automatic"))}</div>
      <div class="end"><button class="btn" onclick="login()">${t("Sign in")}</button>
        ${st.enterprise.length ? `<button class="textbtn" onclick="setupDone()">${t("Not now")}</button>`
          : `<button class="textbtn" onclick="push({kind:'enterprise'})">${t("Use a certificate instead")}</button>${again}`}</div>`;
  } else {
    const who = st.signed_in ? esc(st.email || "") : esc(st.enterprise[0]?.team_name || "");
    body = `<div class="donemark">${ic("check")}</div>
      <h1 class="center">${t("All set")}</h1>
      <div class="card" style="margin-top:22px"><div class="li">${sq("phone", COLOURS.blue)}<div class="grow t">${t("Paired with {0}", esc(st.device_name || t("this device")))}</div></div>
        <div class="li">${st.signed_in ? sq("person", COLOURS.brand) : sq("cert", COLOURS.purple)}<div class="grow t ell" dir="auto">${who}</div></div></div>
      <div class="mid"><div class="homebox"><img src="logo.png" alt="" width="44" height="44"><div class="grow">
        <h2>${t("BariStore on the Home Screen")}</h2><div class="muted small">${t("Optional, recommended")}</div>
        <button class="btn sec" onclick="addHome('')">${ic("plus")}<span>${t("Add to Home Screen")}</span></button>
        <div class="muted small">${t("Then Settings › Profile Downloaded › Install.")}</div></div></div></div>
      <div class="end"><button class="btn" onclick="setupDone()">${t("Open the store")}</button>${again}</div>`;
  }
  return `<div class="setup">${top}${body}</div>`;
};

// ---------------------------------------------------------------- the anisette server (setup and Options)
OPEN.anisette = (p) => Object.assign(p, { mode: S.settings.anisette ? "select" : "auto", adding: "", http: false, busy: "", error: "", errorAt: "" });
/** The user's own servers (and one chosen before BariStore kept a list of them). */
function anisetteAdded() {
  const chosen = S.settings.anisette || "", list = (S.settings.anisette_servers || []).filter((u) => !S.anisette_defaults.includes(u));
  if (chosen && !(S.anisette_defaults || []).includes(chosen) && !list.includes(chosen)) list.push(chosen);
  return list;
}
VIEWS.anisette = (p) => {
  const chosen = S.settings.anisette || "", select = p.mode === "select";
  const error = (at) => p.error && p.errorAt === at ? `<div class="notice bad">${esc(tr(p.error))}</div>` : "";
  const row = (url, own) => {
    const http = url.startsWith("http://");
    const note = p.busy === url ? t("Checking the server…") : http && own ? t("Added by you · not secure (HTTP)") : "";
    return `<div class="li tap endpoint"><button class="rowopen" aria-pressed="${chosen === url}" data-url="${esc(url)}" onclick="chooseAnisette(this.dataset.url)">
      <div class="grow"><div class="ell">${esc(url.replace(/^https?:\/\//, ""))}</div><div class="small ${http && own ? "warn" : "muted"}">${note}</div></div></button>
      ${own ? `<button class="get" data-url="${esc(url)}" onclick="event.stopPropagation();removeAnisette(this.dataset.url)">${t("Remove")}</button>` : ""}
      ${chosen === url ? ic("check", "check") : ""}</div>`;
  };
  const added = anisetteAdded();
  const key = select ? "fallback_manual" : "fallback_auto";
  return pageHtml(t("Anisette server"), `<p class="foot" style="padding-top:0">${t("Anisette provides device data for sign-in. Your Apple ID and password are not sent to the server.")}</p>
    <div class="seg" style="margin-top:14px"><button class="${select ? "" : "on"}" onclick="anisetteMode('auto')">${t("Automatic")}</button>
      <button class="${select ? "on" : ""}" onclick="anisetteMode('select')">${t("Manual")}</button></div>
    <div class="card" style="margin-top:14px">${toggleRow(key, t("Try other servers"),
      t("If this server fails, other listed servers may receive your Anisette device data."),
      select ? S.settings.fallback_manual === true : S.settings.fallback_auto !== false, !!p.busy)}</div>
    ${!select ? error("mode") : `
      ${chosen ? "" : foot(t("Pick one. Until then BariStore stays on Automatic."))}
      ${lab(t("Servers"))}<div class="card">${(S.anisette_defaults || []).map((u) => row(u, false)).join("")}</div>
      ${added.length ? `${lab(t("Other servers"))}<div class="card">${added.map((u) => row(u, true)).join("")}</div>` : ""}
      ${error("pick")}
      ${lab(t("Add your own"))}<div class="card"><input class="field" id="anisette" type="url" autocapitalize="none" spellcheck="false"
        placeholder="https://ani.example.com" value="${esc(p.adding)}" oninput="cur().adding=this.value"></div>
      ${p.http ? `<div class="notice">${t("This address uses HTTP, which is not secure: anyone on the network can read and change what the server sends. Use https:// if the server offers it.")}</div>
        <div class="btns"><button class="btn bad" onclick="addAnisette(true)">${t("Add anyway")}</button></div>` : ""}
      ${error("add")}
      <div class="btns"><button class="btn sec" ${p.busy ? "disabled" : ""} onclick="addAnisette(false)">${p.busy === "add" ? t("Checking the server…") : t("Add server")}</button></div>`}`);
};
/** Automatic is saved at once; Manual shows the servers, and the setting changes with the first pick. */
async function anisetteMode(mode) {
  const p = cur();
  const changed = p.mode !== mode;
  p.mode = mode; p.error = "";
  render();
  if (changed) revealSection(mode === "select" ? $(".seg ~ .card") : $(".seg")?.nextElementSibling);
  if (mode !== "auto" || !S.settings.anisette) return;
  const r = await act("anisette", { url: "" });
  if (r.ok) toast(r.message); else { p.error = r.message; p.errorAt = "mode"; render(); }
}
async function chooseAnisette(url) {
  const p = cur();
  if (p.busy || url === S.settings.anisette) return;
  p.busy = url; p.error = ""; render();
  const r = await act("anisette", { url });
  p.busy = "";
  if (r.ok) toast(r.message); else { p.error = r.message; p.errorAt = "pick"; }
  render();
}
/** A server of the user's own: checked, kept and chosen. Plain HTTP only after a warning. */
async function addAnisette(anyway) {
  const p = cur();
  letFocusGo();
  const url = (p.adding || "").trim();
  p.adding = url; p.error = "";
  if (!/^https?:\/\/[^\s\/]+/i.test(url)) {
    p.http = false; p.error = "Enter the server's address, starting with https://"; p.errorAt = "add"; render(); return;
  }
  if (/^http:\/\//i.test(url) && !anyway) { p.http = true; render(); return; }
  p.http = false; p.busy = "add"; render();
  const r = await act("anisette_add", { url });
  p.busy = "";
  if (r.ok) { p.adding = ""; toast(r.message); } else { p.error = r.message; p.errorAt = "add"; }
  render();
}
function removeAnisette(url) {
  if (cur().busy) return;
  act("anisette_remove", { url });
}

// ---------------------------------------------------------------- an enterprise certificate (setup and Options)
/** Its .p12 (and password) and its .mobileprovision. Nothing goes to Apple. */
OPEN.enterprise = (p) => Object.assign(p, { p12: "", p12Name: "", profile: "", profileName: "", pass: "", ...p });
VIEWS.enterprise = (p) => {
  const file = (key, label, accept, icon) => `<button class="li tap" onclick="pickCertificateFile('${key}', '${accept}')">
      ${icon}<div class="grow"><div>${label}</div><div class="muted small ell">${esc(p[key + "Name"] || t("Not chosen"))}</div></div>
      ${p[key] ? ic("check", "check") : `<span class="get">${t("Choose")}</span>`}</button>`;
  return pageHtml(t("Add a certificate"), `<p class="foot" style="padding-top:0">${t("Sign apps with a certificate you have (a .p12 and the .mobileprovision made for it), beside or instead of an Apple ID: Install asks which signs. Nothing is sent to Apple. Apps last as long as the profile; JIT needs an Apple ID's certificate.")}</p>
    <div class="card ics" style="margin-top:16px">${file("p12", t("Certificate (.p12)"), ".p12,application/x-pkcs12", sq("cert", COLOURS.purple))}
      ${file("profile", t("Profile (.mobileprovision)"), ".mobileprovision", sq("idc", COLOURS.teal))}</div>
    <div class="card" style="margin-top:12px"><input class="field" id="entpass" type="text" autocapitalize="none" autocorrect="off" spellcheck="false"
      placeholder="${t("The .p12's password")}" oninput="cur().pass = this.value"></div>
    <div class="btns"><button class="btn" onclick="useEnterprise()">${t("Use it")}</button></div>`);
};
/** A certificate's file, looked at as it is picked: an image or another file is said so before any password (E10). */
function pickCertificateFile(key, accept) {
  pickFile(accept, async (name, data) => {
    const r = await act("certificate_file", { kind: key, data });
    if (!r.ok) { toast(r.message, true); return; }
    const q = cur();
    if (q.kind !== "enterprise") return;
    q[key + "Name"] = name;
    q[key] = data;
    render();
  });
}
async function useEnterprise() {
  const p = cur();
  if (!p.p12 || !p.profile) { toast("Choose the .p12 and the profile.", true); return; }
  const r = await act("enterprise", { p12: p.p12, password: p.pass || "", profile: p.profile });
  if (!r.ok) { toast(r.message, true); return; }
  goBack();
  toast(r.message);
}

// ---------------------------------------------------------------- the loopback VPN
// BariStore reaches the device's services at 10.7.0.1, which a loopback VPN hands back to the device. LocalDevVPN did
// (out of the App Store since 2026-12-10), then Clash, which took it out (2026-12-11). Clash Mi (KaringX, open source,
// mihomo) does with BariStore's profile (docs/loopback.yaml): mihomo's tun.loopback-address, which hands back TCP for
// 10.7.0.1, and no proxy. Clash Mi takes it from its own install-config link (its SchemeHandler, read 2026-12-11);
// a Shortcut connects it with iOS's Set VPN (its name in Settings › VPN is Clash Mi). Other VPNs with such a rule
// work as well.
const CLASHMI_APP = "https://apps.apple.com/app/id6744321968";
/** The way to add it by hand and the other loopback VPNs are under Add manually, as on the website and in README. */
VIEWS.loopback = (p) => {
  const step = (what, button = "") => `<li class="row"><div class="grow">${what}</div>${button}</li>`;
  return pageHtml(t("Loopback VPN"), `<p class="foot" style="padding-top:0">${t("BariStore reaches the device through a VPN that hands back to it what BariStore sends. Clash Mi does it with BariStore's profile.")}</p>
    <div class="card" style="padding:10px"><ol class="actions" style="margin:0">
      ${step(t("Get Clash Mi from the App Store."), `<button class="get" onclick="openOut(CLASHMI_APP)">${t("GET")}</button>`)}
      ${step(t("Add BariStore's profile to Clash Mi."), `<button class="get" onclick="addClashMiProfile()">${t("Add")}</button>`)}
      ${step(t("Choose it in Clash Mi and connect."))}
    </ol></div>
    <div class="card manual"><button class="li tap" aria-expanded="${!!p.manual}" onclick="toggleSection(this,'manual')">
      <span class="grow t">${t("Add manually")}</span>${ic("right", "chev turn" + (p.manual ? " on" : ""))}</button>
      ${p.manual ? `<div class="open"><p>${t("In Clash Mi, Add Profile Link:")}</p>
        <div class="cmd"><code dir="ltr">${esc(S.loopback_profile).replace(/([^/])\/(?=[^/])/g, "$1/<wbr>")}</code><button class="get" onclick="copyText(S.loopback_profile)">${t("Copy")}</button></div>
        <p class="muted">${t("LocalDevVPN, or another loopback VPN you already have, works too.")}</p></div>` : ""}</div>
    ${foot(t("This profile uses no proxy: what is not for 10.7.0.1 goes straight out."))}
    <div class="card ics" style="margin-top:22px">${navRow("push({kind:'endpoint'})", sq("globe", COLOURS.slate), t("Remote endpoint"),
      S.settings.endpoint ? `<bdi dir="ltr">${esc(S.settings.endpoint)}</bdi>` : t("Off"))}</div>`);
};
/** A reflector on another machine in place of the loopback VPN (issue 179): kept once the device is reached through it. */
VIEWS.endpoint = (p) => {
  const now = S.settings.endpoint, busy = p.busy ? "disabled" : "";
  const error = p.error ? `<div class="notice bad">${esc(tr(p.error))}</div>` : "";
  const about = foot(t("For a loopback that runs on another machine, such as a router or a server reached over a VPN. It has to hand back every TCP port to this device, not one alone. The device still needs Wi-Fi."));
  if (now) return pageHtml(t("Remote endpoint"), `<div class="card ics"><div class="li">${sq("globe", COLOURS.slate)}
      <div class="grow ell"><bdi dir="ltr">${esc(now)}</bdi></div>
      <button class="get iconbtn danger" aria-label="${t("Remove")}" ${busy} onclick="setEndpoint('')">${ic("trash")}</button></div></div>${about}${error}`);
  return pageHtml(t("Remote endpoint"), `<div class="card"><input class="field" id="endpoint" autocapitalize="none" autocorrect="off" spellcheck="false"
      inputmode="url" dir="ltr" placeholder="100.64.0.5:49152" aria-label="${t("Remote endpoint")}" ${busy} value="${esc(p.address || "")}"
      oninput="cur().address = this.value" onkeydown="if(event.key==='Enter')setEndpoint(this.value)"></div>
    ${foot(t("The port is optional: BariStore finds it."))}${about}${error}
    <div class="btns"><button class="btn" ${busy} onclick="setEndpoint($('#endpoint').value)">${p.busy ? t("Checking…") : t("Connect")}</button></div>`);
};
async function setEndpoint(address) {
  const p = cur();
  if (p.busy) return;
  letFocusGo();
  p.busy = true;
  p.error = "";
  render();
  const r = await act("endpoint", { address });
  p.busy = false;
  if (r.ok) p.address = "";
  else p.error = r.message;
  if (r.message && (r.ok || cur() !== p)) toast(r.message, !r.ok);
  render();
}
function openOut(url) { act("open_link", { url }).then((r) => { if (!r.ok || !r.message) toast(r.message || "Safari did not open.", true); }); }
function addClashMiProfile() {
  act("clashmi_profile").then((r) => { if (!r.ok || !r.message) toast(r.message || "Clash Mi did not open. Get it from the App Store first.", true); });
}
