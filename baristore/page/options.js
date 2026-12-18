"use strict";
// ---------------------------------------------------------------- options
function confirmEnterpriseStop(serial) {
  ask({ title: "Remove the certificate?", message: "BariStore forgets it. Apps it signed stay until its profile expires.",
    ok: "Remove", danger: true, run: async () => {
      await actShown("enterprise_stop", { serial });
      if (cur().kind === "certificate") goBack();
    } });
}
function confirmSignOut() {
  ask({ title: "Sign out?", message: "BariStore forgets this Apple ID session. Installed apps stay.", ok: "Sign out", danger: true,
    run: () => act("sign_out") });
}
function confirmReset() {
  ask({ title: "Reset BariStore?", message: "BariStore forgets the Apple ID session, the pairing, sources, settings and its app list, and starts setup again. Apps stay on the device.",
    ok: "Reset", danger: true, run: reset });
}
/** The account at the top of Options: its initials, the Apple ID and its team. */
function accountCard() {
  const st = S.setup;
  const initials = (st.name || st.team_name || st.email || "").split(/[\s@._-]+/).filter(Boolean).slice(0, 2).map((w) => w[0].toUpperCase()).join("");
  const avatar = st.signed_in && initials ? `<span class="avatar">${esc(initials)}</span>` : `<span class="avatar" style="background:var(--track);color:var(--muted)">${ic("person")}</span>`;
  // The account holder's name large, the email under it (owner, 1.4.0-alpha.2); the email and the team without a name.
  const [name, sub] = !st.signed_in ? [t("Apple ID"), t("Not signed in.")] : st.name ? [st.name, st.email] : [st.email, st.team_name || st.team || "Apple ID"];
  // As far under the title as My Apps' Updates (owner, 1.4.0-alpha.3: Options' card sat closer).
  return `<div class="card" style="margin-top:6px"><button class="acct" onclick="push({kind:'account'})">${avatar}<div class="grow"><div class="b ell" style="font-size:19px" dir="auto">${esc(name)}</div>
    <div class="muted small ell" dir="auto">${esc(sub)}</div></div>${chev()}</button></div>`;
}
const THEMES = { system: "System", light: "Light", dark: "Dark" };
VIEWS.home_options = () => {
  const st = S.setup, set = S.settings;
  const lang = set.language ? LANGUAGES.find(([c]) => c === set.language)?.[1] || "" : t("Device language");
  return `<div class="large"><h1>${t("Options")}</h1></div>${accountCard()}
    <div class="card ics" style="margin-top:14px">${navRow("push({kind:'donate'})", sq("heart", COLOURS.pink), t("Support BariStore"))}</div>
    <div class="card ics" style="margin-top:22px">
      ${navRow("push({kind:'sources'})", sq("layers", COLOURS.yellow), t("Sources"), C.sources.filter((s) => !s.off).length)}
      ${navRow("push({kind:'pairing'})", sq("link", COLOURS.green), t("Pairing"), st.paired ? esc(st.device_name || t("Paired")) : t("Not paired"))}
      ${navRow("push({kind:'enterprises'})", sq("cert", COLOURS.purple), t("Certificates"), st.enterprise.length || t("None"))}
      ${navRow("push({kind:'install'})", sq("sliders", COLOURS.orange), t("Install options"))}
      ${navRow("push({kind:'loopback'})", sq("shield", COLOURS.blue), t("Loopback VPN"))}
      ${navRow("push({kind:'scripts'})", sq("code", COLOURS.red), t("JIT scripts"), (S.scripts || []).length || "")}</div>
    <div class="card ics">
      ${navRow("push({kind:'appearance'})", sq("moon", COLOURS.indigo), t("Appearance"), t(THEMES[set.theme || "system"]))}
      ${navRow("push({kind:'language'})", sq("globe", COLOURS.mint), t("Language"), esc(lang))}
      ${navRow("push({kind:'shortcuts'})", sq("cmd", COLOURS.brown), t("Shortcuts"))}</div>
    <div class="card ics">
      ${navRow("push({kind:'help'})", sq("help", COLOURS.teal), t("Help"))}
      ${navRow("push({kind:'storage'})", sq("box", COLOURS.grey), t("Storage"), cacheBytes != null ? mb(cacheBytes + ipaBytes) : "")}
      ${navRow("push({kind:'about'})", sq("info", COLOURS.brand), t("About"), ver(S.version))}</div>
    ${foot(t("MIT licence. No accounts, no analytics: BariStore talks only to Apple, the anisette server and the sources you add."))}`;
};
VIEWS.account = () => {
  const st = S.setup, set = S.settings;
  const anisette = navRow("push({kind:'anisette'})", sq("server", COLOURS.grey), t("Anisette server"),
    esc(set.anisette ? set.anisette.replace(/^https?:\/\//, "") : t("Automatic")));
  const body = st.signed_in ? `<div class="card"><div class="li"><div class="grow"><div class="ell b" dir="auto">${esc(st.name || st.email)}</div><div class="muted small ell" dir="auto">${esc(st.name ? st.email : st.team_name || st.team)}</div></div></div></div>
    <div class="card ics" style="margin-top:22px">${navRow("push({kind:'certs'})", sq("cert", COLOURS.purple), t("Certificates"))}${anisette}</div>
    <div class="card" style="margin-top:22px"><button class="li tap danger" onclick="confirmSignOut()"><span class="grow t center">${t("Sign out")}</span></button></div>`
    : `<div class="card"><div class="li"><div class="grow muted">${t("Not signed in.")}</div>
      <button class="get fill" onclick="signIn()">${t("Sign in")}</button></div></div>
    <div class="card ics" style="margin-top:22px">${anisette}</div>`;
  return pageHtml(t("Apple ID"), body);
};
/** Options › Certificates (the .p12s added to sign with, owner, 1.4.3: not "Enterprise", as there are other kinds): each one kept (its team, its name, until when, the apps it signed here),
 *  removed with a tap; another added. Install asks which signs when there is more than one way (issue 41). */
VIEWS.enterprises = () => {
  const rows = S.setup.enterprise.map((c) => {
    const apps = (S.installed || []).filter((i) => i.signer === c.serial).length;
    return `<button class="li tap" data-serial="${esc(c.serial)}" onclick="push({kind:'certificate', serial: this.dataset.serial})">${sq("cert", COLOURS.purple)}
      <div class="grow"><div class="ell" dir="auto">${esc(c.team_name)}</div>
      <div class="muted small ell" dir="auto">${esc(c.name)} · ${esc(t("until {0}", dateText(c.expires, true)))} · ${plural(apps, "app")}</div></div>${chev()}</button>`;
  }).join("");
  return pageHtml(t("Certificates"), `${rows ? `<div class="card ics">${rows}</div>` : ""}
    <div class="card ics">${navRow("push({kind:'enterprise'})", sq("plus", COLOURS.green), t("Add a certificate"))}</div>
    ${foot(t("Sign apps with a certificate you have, beside or instead of an Apple ID. Install asks which signs."))}`);
};
/** A certificate: what it is, until when (the first of the certificate and its profiles to end), and its extension
 *  profiles (feature 12): an extension whose App ID one is for is signed with it, any other with the certificate's
 *  own profile. */
VIEWS.certificate = (p) => {
  const c = S.setup.enterprise.find((x) => x.serial === p.serial);
  if (!c) return pageHtml(t("Certificates"), `<div class="empty">${t("That certificate is no longer in BariStore.")}</div>`);
  const line = (k, v) => `<div class="li"><span class="grow t">${k}</span><span class="val ell" dir="auto">${esc(v)}</span></div>`;
  const ext = (c.extensions || []).map((x) => `<div class="li">${sq("puzzle", COLOURS.teal)}<div class="grow">
      <div class="ell" dir="ltr">${esc(x.app_id)}</div><div class="muted small ell" dir="auto">${esc(x.name)} · ${esc(t("until {0}", dateText(x.expires, true)))}</div></div>
      <button class="get" data-id="${esc(x.app_id)}" onclick="removeExtensionProfile(this.dataset.id)">${t("Remove")}</button></div>`).join("");
  return pageHtml(c.team_name, `<div class="card">${line(t("Certificate"), c.name)}${line(t("App ID"), c.app_id)}
      ${line(t("Until"), dateText(c.expires, true))}</div>
    ${lab(t("Extension profiles"))}<div class="card ics">${ext}${navRow("addExtensionProfile()", sq("plus", COLOURS.green), t("Add an extension profile"))}</div>
    ${foot(t("An extension whose App ID a profile here is for is signed with it; the others with the certificate's own profile."))}
    <div class="card"><button class="li tap" data-serial="${esc(c.serial)}" onclick="confirmEnterpriseStop(this.dataset.serial)"><span class="grow t center bad">${t("Remove the certificate")}</span></button></div>`);
};
function addExtensionProfile() {
  const serial = cur().serial;
  pickFile(".mobileprovision", async (name, data) => {
    const r = await act("extension_profile", { serial, profile: data });
    if (!r.ok) { toast(r.message, true); return; }
    toast(t("Profile for {0} added.", r.message));
  });
}
function removeExtensionProfile(appId) {
  const serial = cur().serial;
  ask({ title: t("Remove the profile for {0}?", appId), message: "Its extension is signed with the certificate's own profile from the next install.",
    ok: "Remove", danger: true, run: () => actShown("extension_profile", { serial, remove: appId }) });
}
VIEWS.pairing = () => {
  const st = S.setup;
  return pageHtml(t("Pairing"), `<div class="card"><div class="li status">${sq("phone", st.paired ? COLOURS.green : COLOURS.grey)}<div class="grow">
      <div>${st.paired ? t("Paired") : t("Not paired")}</div><div class="muted small">${esc(st.device_name || "")}${st.devmode === false ? " · " + t("Developer Mode off") : ""}</div></div></div></div>
    <div class="card ics" style="margin-top:22px">
      ${st.paired ? `<button class="li tap act" onclick="exportPairing()">${sq("share", COLOURS.blue)}<span class="grow t">${t("Export pairing file")}</span></button>` : ""}
      <button class="li tap act" onclick="startPairing()">${sq("refresh", COLOURS.green)}<span class="grow t">${t("Pair again")}</span></button></div>`);
};
async function exportPairing() {
  const r = await act("export_pairing");
  if (!r.ok) { toast(r.message, true); return; }
  ask({ title: t("Pairing file"), message: t("SideStore, StikDebug and other tools use this file to reach this device. Keep it private."),
    ok: t("Share"), run: () => shareFile(r.file) });
}
VIEWS.install = () => {
  const set = S.settings;
  return pageHtml(t("Install options"), `<div class="card ics">
    ${toggleRow("remove_extensions", t("Remove extensions"), t("Default for new installs: fewer App IDs, no widgets."), set.remove_extensions, false, sq("puzzle", COLOURS.purple))}
    ${!S.setup.signed_in ? "" : toggleRow("install_main_profile", t("Use main profile"), t("Default for new installs: one App ID for an app and its extensions. At first on for a free Apple ID, off for a paid one."), mainProfileOn(), false, sq("idc", COLOURS.blue))}
    ${toggleRow("increased_memory", t("Increased Memory Limit"), t("Default for new installs."), set.increased_memory, false, sq("cpu", COLOURS.orange))}
    ${!S.setup.enterprise.length ? "" : toggleRow("keep_id", t("Keep the original identifier (for notifications)"),
      t("Default for a certificate's new installs: notifications come, but not beside the App Store copy."), set.keep_id !== false, false, sq("bell", COLOURS.red))}</div>`);
};
function setTheme(theme) {
  saveSettings({ theme });
  render();
}
VIEWS.appearance = () => {
  const theme = S.settings.theme || "system";
  return pageHtml(t("Appearance"), `<div class="seg">${Object.entries(THEMES).map(([v, l]) =>
      `<button class="${theme === v ? "on" : ""}" data-v="${v}" onclick="setTheme(this.dataset.v)">${t(l)}</button>`).join("")}</div>
    <div class="card" style="margin-top:16px">${toggleRow("oled", t("Black background"), t("Dark mode on pure black, for OLED screens."), S.settings.oled)}</div>`);
};
VIEWS.language = () => {
  const set = S.settings.language || "";
  const row = (code, name) => `<button class="li tap" data-c="${code}" onclick="setLanguage(this.dataset.c)" ${code ? `lang="${code}"` : ""}>
    <span class="grow t">${name}</span>${set === code ? ic("check", "check") : ""}</button>`;
  return pageHtml(t("Language"), `<div class="card">${row("", t("Device language"))}</div>
    <div class="card" style="margin-top:22px">${LANGUAGES.map(([c, n]) => row(c, n)).join("")}</div>`);
};

// ---------------------------------------------------------------- JIT scripts
/** Options › JIT scripts: StikDebug's, built in, and .js files the user imports, run as StikDebug runs them
 *  (jsjit.py: the same functions); each app's is chosen on its page (owner, 1.4.0-alpha.3). */
const SCRIPT_ABOUT = { universal: "Answers both kinds of request until the app lets go (emulators, LiveContainer).",
  legacy: "One region, then lets go (UTM, DolphiniOS, Flycast).", geode: "Geode's requests.", macios: "Three regions, then lets go." };
VIEWS.scripts = () => {
  const own = S.scripts || [];
  const built = Object.entries(SCRIPT_ABOUT).map(([k, about]) => `<div class="li"><div class="grow"><div>${t(JIT_NAMES[k])}</div>
    <div class="muted small">${t(about)}</div></div></div>`).join("");
  const rows = own.map((x) => `<div class="li">${sq("code", COLOURS.red)}<div class="grow"><div class="ell" dir="auto">${esc(x.name)}</div>
    <div class="muted small" dir="ltr">${Math.max(1, Math.round(x.size / 1000))} KB</div></div>
    <button class="get" data-id="${esc(x.id)}" data-name="${esc(x.name)}" onclick="removeScript(this.dataset.id, this.dataset.name)">${t("Delete")}</button></div>`).join("");
  return pageHtml(t("JIT scripts"), `<p class="foot" style="padding-top:0">${t("A script answers what an app asks of the debugger while it runs, as StikDebug's do. Choose each app's on its page.")}</p>
    ${lab(t("Imported"))}<div class="card ics">${rows || `<div class="empty">${t("None yet.")}</div>`}</div>
    <div class="card ics" style="margin-top:12px"><button class="li tap act" onclick="importScript()">${sq("plus", COLOURS.blue)}<span class="grow t">${t("Import a script (.js)")}</span></button></div>
    ${foot(t("A script made for StikDebug works here: BariStore gives it the same functions."))}
    ${lab(t("Built in"))}<div class="card">${built}</div>`);
};
function importScript() {
  pickFile(".js,text/javascript,application/javascript", (name, text) => {
    try { new Function(text); } catch (e) { toast(t("That is not a script: {0}", e.message), true); return; }
    act("script_add", { name, text }).then((r) => { if (r.ok) toast(t("Script added")); else toast(r.message, true); });
  }, true);
}
function removeScript(id, name) {
  ask({ title: t("Delete {0}?", name), message: "Apps that use it go back to Automatic.", ok: "Delete", danger: true,
    run: () => actShown("script_remove", { id }) });
}

// ---------------------------------------------------------------- shortcuts
/** Options › Shortcuts (docs/shortcut.md), as on the website: buttons side by side pick a card, the cards scroll
 *  sideways (swipe, snapping) and the button follows. Commands are copied with a tap (a-Shell's pbcopy: its
 *  browser's clipboard API does not work). */
const SHORTCUTS = [["home", "Home Screen"], ["refresh", "Refresh all"], ["auto", "Refresh by itself"], ["jit", "Open with JIT"]];
VIEWS.shortcuts = (p) => {
  const step = (what, more) => `<li><div>${what}</div>${more ? `<div class="muted small">${more}</div>` : ""}</li>`;
  // iOS's own Set VPN (owner, 1.4.2: Clash Mi's ON/OFF did not work). It asks for the connection and goes on; no
  // Wait after it: a task waits for the VPN itself (session.VPN_WAIT).
  const vpn = (more = t("Set VPN: Connect, Clash Mi.")) => step(t("Connect the loopback VPN"), more);
  const cmd = (text) => `<div class="cmd"><code>${esc(text)}</code><button class="get" data-t="${esc(text)}" onclick="copyText(this.dataset.t)">${t("Copy")}</button></div>`;
  // a-Shell's action and its setting are in English (a-Shell is); Show More is iOS's.
  const run = (command, open) => step(`<b>Execute Command</b> <span style="white-space:nowrap">(${APP})</span>`, `${cmd(command)}${t("Show More")} › Open the app: <b>${open}</b>`);
  // In the background as long as it takes (iOS 27; BariStore reports its progress): Execute Command there gives up
  // after 10 s (owner, 1.4.1: "The operation took too long").
  const runLong = (command) => step(`<b>Execute Long Command</b> <span style="white-space:nowrap">(${APP})</span>`, cmd(command));
  // A profile adds the icon with no Shortcut (home.py): its button and note are the card; the Shortcut's steps wait
  // under a disclosure (closed at first, kept in the page's state).
  const profile = (app) => `<button class="btn addhome" data-app="${esc(app)}" onclick="addHome(this.dataset.app)">${ic("plus")}<span>${t("Add to Home Screen")}</span></button>
    <p class="muted small">${t("Then Settings › Profile Downloaded › Install.")}</p>`;
  const card = (k, title, about, steps, after = "", more = "", lead = "") => {
    const open = !lead || !!p.shown?.[k];
    return `<div class="shortcut" data-sc="${k}"><h3>${title}</h3><p class="muted small">${about}</p>${lead}${!lead ? "" :
      `<button class="disc" aria-expanded="${open}" data-sc="${k}" onclick="scDisclose(this.dataset.sc)"><span class="grow">${open ? t("Hide the Shortcut") : t("Show the Shortcut")}</span>${ic("right", "chev turn" + (open ? " on" : ""))}</button>`}
      ${!open ? "" : `<ol class="actions">${steps}</ol>${after ? `<p class="muted small">${after}</p>` : ""}${more}`}</div>`;
  };
  // BariStore's apps, then LiveContainer's ("lc " before their identifier: `baristore openjit lc APP`).
  const apps = (S.installed || []).slice().sort((a, b) => a.name.localeCompare(b.name)).map((a) => ({ id: a.bundle_id, name: a.name }));
  const inLc = lcApps().map((a) => ({ id: "lc " + a.bundle_id, name: a.name }));
  const pick = [...apps, ...inLc].find((a) => a.id === p.app) || apps[0] || inLc[0];
  const opts = (list) => list.map((a) => `<option value="${esc(a.id)}"${a === pick ? " selected" : ""}>${esc(a.name)}</option>`).join("");
  const jit = pick ? `${vpn()}${run("baristore openjit " + pick.id, "Yes")}`
    : `<li class="plain"><div class="muted small">${t("Install an app first.")}</div></li>`;
  const picker = pick ? `<select class="pick" onchange="cur().app=this.value;render()" aria-label="${t("App")}">${opts(apps)}
    ${inLc.length ? `<optgroup label="${t("In LiveContainer")}">${opts(inLc)}</optgroup>` : ""}</select>${profile(pick.id)}` : "";
  return pageHtml(t("Shortcuts"), `<div class="sctabs" role="tablist" aria-label="${t("Shortcuts")}">${SHORTCUTS.map(([k, label]) =>
      `<button role="tab" data-sc="${k}" aria-selected="${(p.card || "home") === k}" onclick="scShow(this.dataset.sc, true)">${t(label)}</button>`).join("")}</div>
    <div class="sccards" onscroll="scScrolled(this)">
    ${card("home", t("BariStore on the Home Screen"), t("Opens the store; while it runs, the running one."),
      `${vpn(t("Optional: then it needs no tap. Set VPN: Connect, Clash Mi."))}${run("baristore", "Yes")}`,
      t("Name it BariStore, then ⓘ › Add to Home Screen."),
      `<div class="scicon"><img src="icon.png" alt="BariStore" width="60" height="60"><span class="muted small">${t("Its icon: touch and hold it, Save to Photos, then choose it in Add to Home Screen.")}</span></div>`,
      profile(""))}
    ${card("refresh", t("Refresh all"), t("Renews every app for 7 more days, in the background."),
      `${vpn()}${runLong("baristore refresh")}${step(t("Show Notification"), t("With the result of Execute Long Command: BariStore's answer."))}`,
      t("A question only you can answer waits for BariStore's page."))}
    ${card("auto", t("Refresh by itself"), t("Runs Refresh all every day. Make Refresh all first."),
      `${step(t("Automation › New Automation"), t("Time of Day, Daily (or When Charger Is Connected), Run Immediately."))}
      ${step(t("Run Shortcut: Refresh all"))}`, t("Needs Wi-Fi with the loopback VPN; off Wi-Fi, the notification says so."))}
    ${card("jit", t("Open an app with JIT"), t("Starts the app with JIT at once."), jit, pick ? t("Name it after the app, then ⓘ › Add to Home Screen.") : "", "", picker)}
    </div><div class="btns"><button class="btn sec" onclick="openShortcuts()">${t("Open Shortcuts")}</button></div>`);
};
/** A card's Shortcut steps, under their disclosure. */
function scDisclose(k) {
  const p = cur();
  p.shown = { ...p.shown, [k]: !p.shown?.[k] };
  render();
}
/** The Shortcuts page's card: a button scrolls to it; a swipe moves the button along. */
let scPinnedUntil = 0;
function scSelect(name) {
  cur().card = name;
  document.querySelectorAll(".sctabs button").forEach((b) => {
    b.setAttribute("aria-selected", String(b.dataset.sc === name));
    const bar = b.parentElement;   // the button in view, without scrolling the page up or down
    if (b.dataset.sc === name && (b.offsetLeft < bar.scrollLeft || b.offsetLeft + b.offsetWidth > bar.scrollLeft + bar.clientWidth))
      bar.scrollTo({ left: b.offsetLeft - (bar.clientWidth - b.offsetWidth) / 2, behavior: "smooth" });
  });
}
function scShow(name, smooth) {
  const cards = $(".sccards"), card = cards?.querySelector(`[data-sc="${name}"]`);
  if (!card) return;
  scPinnedUntil = smooth ? Date.now() + 900 : 0;
  cards.scrollTo({ left: card.offsetLeft - parseFloat(getComputedStyle(cards).paddingLeft),
    behavior: smooth && !calm.matches ? "smooth" : "auto" });
  scSelect(name);
}
let scFrame = 0;
function scScrolled(cards) {
  cancelAnimationFrame(scFrame);
  scFrame = requestAnimationFrame(() => {
    if (Date.now() < scPinnedUntil) return;
    const at = cards.scrollLeft + parseFloat(getComputedStyle(cards).paddingLeft);
    const all = [...cards.children];
    const near = all.reduce((a, c) => Math.abs(c.offsetLeft - at) < Math.abs(a.offsetLeft - at) ? c : a, all[0]);
    // At the end, the last card, even when it cannot reach the start.
    const end = cards.scrollLeft + cards.clientWidth >= cards.scrollWidth - 2;
    scSelect((end ? all[all.length - 1] : near).dataset.sc);
  });
}
/** Add to Home Screen (`app`: "" BariStore, "<bundle id>", "lc <bundle id>"): a profile for Safari to install, no Shortcut. */
function addHome(app) {
  haptic();
  act("add_home", { app }).then((r) => { if (!r.ok) toast(r.message, true); });
}
async function copyText(text) {
  const r = await act("copy", { text });
  toast(r.ok && r.message ? "Copied." : "Select it and copy it.", !(r.ok && r.message));
}
async function openShortcuts() {
  const r = await act("open_shortcuts");
  if (!r.ok || !r.message) toast(r.message || "Shortcuts did not open: open it from the Home Screen.", true);
}

// ---------------------------------------------------------------- certificates
// The list Apple gave last shows at once (off Wi-Fi too, as long as it takes Apple to answer); Apple's answer replaces it.
OPEN.certs = (p) => {
  p.list = null; p.error = ""; p.at = 0;
  act("kept_certificates").then((r) => { if (r.ok && r.list && !p.fresh) { p.list = r.list; p.at = r.at; render(); } });
  act("certificates").then((r) => { if (r.ok) Object.assign(p, { list: r.list, at: 0, fresh: true }); else p.error = r.message; render(); });
};
VIEWS.certs = (p) => {
  const rows = (p.list || []).map((c) => `<div class="li">${sq("cert", c.current ? COLOURS.purple : COLOURS.grey)}<div class="grow"><div class="ell" dir="auto">${esc(c.name)}</div>
      <div class="muted small">${c.expires ? esc(t("until {0}", dateText(c.expires, true))) : ""}${c.current ? `${c.expires ? " · " : ""}${t("BariStore signs with it")}` : ""}</div></div>
      <button class="get" data-serial="${esc(c.serial)}" data-name="${esc(c.name)}" onclick="revokeCert(this.dataset.serial, this.dataset.name)">${t("Revoke")}</button></div>`).join("");
  return pageHtml(t("Certificates"), `<p class="foot" style="padding-top:0">${t("Your Apple ID's development certificates. It has room for only a few: when an install says it is full, revoke one you no longer use here.")}</p>
    <div class="card ics" style="margin-top:14px">${p.error && !p.list ? `<div class="empty">${esc(tr(p.error))}</div>` : !p.list ? `<div class="empty">${t("Loading…")}</div>`
      : rows || `<div class="empty">${t("None yet: BariStore makes one with the first install.")}</div>`}</div>
    ${p.list && p.at ? foot(p.error ? `${esc(t("As Apple listed them on {0}.", dateText(p.at, true)))} ${esc(tr(p.error))}` : t("Asking Apple…")) : ""}
    <div class="card ics" style="margin-top:22px">
      <button class="li tap act" onclick="act('export_certificate',{bscert:true})">${sq("share", COLOURS.blue)}<span class="grow t">${t("Export to BariStore on another device")}</span></button>
      <button class="li tap act" onclick="act('export_certificate')">${sq("share", COLOURS.indigo)}<span class="grow t">${t("Export BariStore's certificate")}</span></button>
      <button class="li tap act" onclick="pickP12()">${sq("plus", COLOURS.green)}<span class="grow t">${t("Import a certificate")}</span></button></div>`);
};
/** Import: a .bscert or .p12 exported by BariStore on another device, and its password. Any file can be picked (iOS
 *  may not offer one whose kind it does not know): the store checks it. */
function pickP12() {
  pickFile("", (name, base64) => {
    let password = "";
    ask({ title: t("Import a certificate"), ok: t("Import"),
      html: `<p class="ell b">${esc(name)}</p><p class="muted">${t("The password BariStore showed when it exported the file.")}</p>
        <input class="field" id="p12pass" type="text" autocapitalize="none" autocorrect="off" spellcheck="false" placeholder="${t("Password")}">`,
      check: () => { password = ($("#p12pass")?.value || "").trim(); if (!password) toast("Enter the file's password.", true); return !!password; },
      run: () => actShown("import_certificate", { base64, password }) });
  });
}
function revokeCert(serial, name) {
  ask({ title: t("Revoke {0}?", name), message: t("Apps signed with it stop opening until they are installed again."), ok: t("Revoke"), danger: true,
    run: () => actShown("revoke_certificate", { serial }) });
}

// ---------------------------------------------------------------- help
VIEWS.help = () => pageHtml(t("Help"), `<div class="card ics">
    ${navRow("push({kind:'report',type:'bug'})", sq("warn", COLOURS.red), t("Report a problem"))}
    ${navRow("push({kind:'report',type:'idea'})", sq("sparkle", COLOURS.yellow), t("Request or suggestion"))}
    ${navRow("push({kind:'log'})", sq("term", COLOURS.grey), t("Log"))}</div>`);
/** Options › Help › Report a problem ("bug") or Request or suggestion ("idea"): written here, opened as a new GitHub
 *  issue (doctor.issue). The draft stays until GitHub opened with it. */
const drafts = {};
OPEN.report = (p) => { p.draft = drafts[p.type] || (drafts[p.type] = { title: "", text: "", logs: true }); };
VIEWS.report = (p) => {
  const bug = p.type === "bug", d = p.draft;
  return pageHtml(bug ? t("Report a problem") : t("Request or suggestion"), `<p class="foot" style="padding-top:0">${bug ? t("What did you do, what happened, and what did you expect?") : t("What would you like BariStore to do, and why?")}</p>
    <div class="card" style="margin-top:14px"><input class="field" maxlength="120" placeholder="${t("Title")}" value="${esc(d.title)}" oninput="cur().draft.title=this.value">
      <textarea class="field" rows="7" maxlength="4000" placeholder="${bug ? t("What happened") : t("Your idea")}" oninput="cur().draft.text=this.value">${esc(d.text)}</textarea></div>
    ${lab(t("Photos"))}<div class="card"><div class="photos" id="photos">${photosHtml(d)}</div></div>
    ${foot(t("Up to {0} screenshots or photos. They are copied as you continue, to paste in the issue.", MAX_PHOTOS))}
    ${bug ? `<div class="card" style="margin-top:14px">${toggleRow("draft:logs", t("Send logs"), t("The log has no password, token or key."), d.logs)}</div>` : ""}
    ${foot(t("It opens on GitHub as a new issue for you to check and submit (a GitHub account is needed). Issues are public: your Apple ID, your name and your device's name are left out."))}
    <div class="btns"><button class="btn" onclick="sendReport()">${t("Continue on GitHub")}</button></div>`);
};
/** A report's photos (owner, 1.4.0-alpha.4): GitHub takes pictures only pasted or attached in its own page, so they
 *  are put on the clipboard as the report goes (WebKit writes PNG only), and the issue says where to paste them.
 *  Each is made a PNG of at most 1600 px as it is picked. Untested on device. */
const MAX_PHOTOS = 4;
function photosHtml(d) {
  const photos = d.photos || [];
  return photos.map((x, i) => `<div class="ph" data-k="${esc(x.url)}"><img src="${esc(x.url)}" alt="">
      <button aria-label="${t("Remove")}" onclick="dropPhoto(${i})">${ic("x")}</button></div>`).join("")
    + (photos.length < MAX_PHOTOS ? `<label class="addph" aria-label="${t("Add photos")}">${ic("camera")}
      <input type="file" accept="image/*" multiple onchange="addPhotos(this)"></label>` : "");
}
/** Drawn by itself: a page whose field has the focus is not drawn again (the text being written would jump). */
const drawPhotos = () => { const el = $("#photos"); if (el) morph(el, photosHtml(cur().draft)); };
function addPhotos(input) {
  const d = cur().draft, picked = [...input.files].filter((f) => f.type.startsWith("image/"));
  d.photos = d.photos || [];
  if (d.photos.length + picked.length > MAX_PHOTOS) toast(t("Up to {0} photos.", MAX_PHOTOS), true);
  for (const f of picked.slice(0, MAX_PHOTOS - d.photos.length)) {
    const x = { url: URL.createObjectURL(f), png: pngOf(f) };
    x.png.catch(() => { const i = d.photos.indexOf(x); if (i >= 0) { URL.revokeObjectURL(x.url); d.photos.splice(i, 1); drawPhotos(); }
      toast(t("This picture could not be read."), true); });
    d.photos.push(x);
  }
  input.value = "";
  drawPhotos();
}
function dropPhoto(i) {
  const d = cur().draft, x = d.photos?.[i];
  if (!x) return;
  URL.revokeObjectURL(x.url);
  d.photos.splice(i, 1);
  drawPhotos();
}
function pngOf(file) {
  return new Promise((done, fail) => {
    const img = new Image(), url = URL.createObjectURL(file);
    img.onload = () => {
      const k = Math.min(1, 1600 / Math.max(img.naturalWidth, img.naturalHeight)), c = document.createElement("canvas");
      c.width = Math.max(1, Math.round(img.naturalWidth * k));
      c.height = Math.max(1, Math.round(img.naturalHeight * k));
      c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
      URL.revokeObjectURL(url);
      c.toBlob((b) => (b ? done(b) : fail(new Error("no PNG"))), "image/png");
    };
    img.onerror = () => { URL.revokeObjectURL(url); fail(new Error("not a picture")); };
    img.src = url;
  });
}
/** The photos on the clipboard as one picture, side by side when there are several (a clipboard takes one picture
 *  in every browser); whether it took it. Called in the tap (WebKit writes only then), the picture given as its
 *  promise, which WebKit waits for. */
function copyPhotos(photos) {
  try {
    const picture = photos.length === 1 ? photos[0].png : Promise.all(photos.map((x) => x.png)).then(sideBySide);
    return navigator.clipboard.write([new ClipboardItem({ "image/png": picture })]).then(() => true, () => false);
  } catch (e) { return Promise.resolve(false); }
}
async function sideBySide(blobs) {
  const imgs = await Promise.all(blobs.map((b) => new Promise((done, fail) => {
    const img = new Image(), url = URL.createObjectURL(b);
    img.onload = () => { URL.revokeObjectURL(url); done(img); };
    img.onerror = () => { URL.revokeObjectURL(url); fail(new Error("not a picture")); };
    img.src = url;
  })));
  const h = Math.min(1200, Math.max(...imgs.map((i) => i.naturalHeight))), gap = 16;
  const widths = imgs.map((i) => Math.round(i.naturalWidth * h / i.naturalHeight)), c = document.createElement("canvas");
  c.width = widths.reduce((a, w) => a + w, 0) + gap * (imgs.length - 1);
  c.height = h;
  const g = c.getContext("2d");
  g.fillStyle = "#fff";
  g.fillRect(0, 0, c.width, c.height);
  let x = 0;
  imgs.forEach((img, i) => { g.drawImage(img, x, 0, widths[i], h); x += widths[i] + gap; });
  return new Promise((done, fail) => c.toBlob((b) => (b ? done(b) : fail(new Error("no PNG"))), "image/png"));
}
/** A problem's report says first what goes with it (owner, S32): Send logs on (as it starts), that the log goes,
 *  Continue or Cancel; off, that logs are off, with Turn on and continue. `asked`: the answer, in the tap that gave
 *  it (the photos go on the clipboard in it). */
async function sendReport(asked) {
  const p = cur(), d = p.draft, bug = p.type === "bug";
  if (!d.title.trim() && !d.text.trim()) { toast(bug ? "Write what happened first." : "Write your request first.", true); return; }
  if (bug && !asked) {
    if (d.logs) ask({ title: t("Logs are being sent"), message: t("The log goes with the report: it has no password, token or key, and your Apple ID, your name and your device's name are left out."),
      ok: t("Continue"), run: () => sendReport(true) });
    else ask({ title: t("Logs are off"), message: t("With the log, we can find and fix the problem much more easily. It has no password, token or key."),
      ok: t("Turn on and continue"), run: () => { d.logs = true; render(); sendReport(true); },
      other: { label: t("Continue without logs"), run: () => sendReport(true) } });
    return;
  }
  const photos = d.photos || [], onClipboard = photos.length ? await copyPhotos(photos) : false;
  const r = await act("report", { kind: p.type, title: d.title, text: d.text, logs: bug && d.logs, photos: onClipboard ? photos.length : 0 });
  if (!r.ok) { toast(r.message, true); return; }
  if (r.opened) { photos.forEach((x) => URL.revokeObjectURL(x.url)); drafts[p.type] = null; goBack(); }
  toast(tr(r.message) + (!photos.length ? "" : onClipboard && !r.copied ? " " + t("The photos are copied: paste them in the issue.")
    : " " + t("Add the photos there with GitHub's own button for files.")));
}
OPEN.log = (p) => showLog(p, false);
async function showLog(p, checks) {
  p.text = checks ? t("Running checks (network, tunnel, Apple sign-in)…") : t("Loading…");
  render();
  const r = await act(checks ? "checks" : "log");
  p.text = r.message;
  render();
}
VIEWS.log = (p) => pageHtml(t("Log"), `<p class="foot" style="padding-top:0">${t("No password, token or key is in here.")}</p>
  <div style="padding:12px 16px 0"><textarea class="log" readonly dir="ltr">${esc(p.text || "")}</textarea></div>
  <div class="btns"><button class="btn" onclick="copyLog()">${t("Copy")}</button><button class="btn sec" onclick="showLog(cur(), true)">${t("Run checks")}</button></div>`);
async function copyLog() {
  try { await navigator.clipboard.writeText(cur().text || ""); toast("Copied. Paste it where you asked for help."); }
  catch (e) {
    const r = await act("copy", { text: cur().text || "" });
    if (r.ok && r.message) { toast("Copied. Paste it where you asked for help."); return; }
    const box = $("textarea.log"); box.focus(); box.select(); toast("Selected: tap Copy.");
  }
}

// ---------------------------------------------------------------- storage and about
let cacheBytes = null, ipaBytes = null;
const mb = (bytes) => `<span dir="ltr">${Math.round(bytes / 1e6)} MB</span>`;
async function loadCacheSize() { const r = await act("cache_size"); if (r.ok) { cacheBytes = r.cache; ipaBytes = r.ipas; render(); } }
OPEN.storage = () => loadCacheSize();
async function clearFiles(action) { const r = await act(action); toast(r.message, !r.ok); loadCatalog(); loadCacheSize(); }
/** Clear cache keeps the IPAs installed apps are signed from; Clear stored IPAs deletes only those. */
function confirmClearCache() {
  ask({ title: t("Clear the cache?"), message: t("Deletes pictures, the copy of the catalog and downloads no installed app needs. Installed apps and their stored IPAs stay."),
    ok: t("Clear cache"), run: () => clearFiles("clear_cache") });
}
function confirmClearIpas() {
  ask({ title: t("Clear stored IPAs?"), message: t("Deletes the IPA BariStore keeps for each installed app. The apps stay, but without their IPA: Increased Memory Limit or a new icon waits for the next update, a new certificate downloads the app again, and an IPA you added must be added again."),
    ok: t("Clear stored IPAs"), danger: true, run: () => clearFiles("clear_ipas") });
}
VIEWS.storage = () => pageHtml(t("Storage"), `<div class="card ics">
    <button class="li tap" onclick="confirmClearCache()">${sq("image", COLOURS.blue)}<span class="grow t">${t("Clear cache")}</span>
      <span class="val">${cacheBytes != null ? mb(cacheBytes) : ""}</span></button>
    <button class="li tap danger" onclick="confirmClearIpas()">${sq("ipa", COLOURS.red)}<span class="grow t">${t("Clear stored IPAs")}</span>
      <span class="val">${ipaBytes != null ? mb(ipaBytes) : ""}</span></button></div>`);
async function reset() {
  await act("reset");
  for (const k of TABS) stacks[k] = [{ kind: "home" }];
  stacks.setup = [{ kind: "setup" }];
  tab = "featured";
  saveNav();
  render();
  toast("BariStore is reset.");
}
/** Options › Quit BariStore: the exit screen, as the swipe at a tab's home brings it (M17). */
function quit() {
  finishSlide();
  toExitEntry();
}
/** Options › Support BariStore, right under the Apple ID (owner, 1.4.0-alpha.4): the owner's Buy Me a Coffee and
 *  GitHub Sponsors pages, in Safari. */
const DONATE = { coffee: "https://buymeacoffee.com/barismd", sponsors: "https://github.com/sponsors/barismd" };
VIEWS.donate = () => pageHtml(t("Support BariStore"), `<div class="card"><div class="li" style="padding-top:16px;padding-bottom:16px">
      <img src="logo.png" alt="" width="52" height="52" style="border-radius:13px;flex:none">
      <div class="grow small" style="line-height:1.45">${t("BariStore is free, with no ads and no tracking. If you find it useful, your support helps its development continue.")}</div></div></div>
    <div class="card ics" style="margin-top:22px">
      ${navRow(`openOut('${DONATE.coffee}')`, sq("cup", COLOURS.orange), "Buy me a coffee")}
      ${navRow(`openOut('${DONATE.sponsors}')`, sq("heart", COLOURS.pink), "GitHub Sponsors")}</div>
    ${foot(t("Thank you! Telling a friend about BariStore helps too."))}`);
VIEWS.about = () => pageHtml(t("About"), `<div class="card"><div class="li"><img src="logo.png" alt="" width="44" height="44" style="border-radius:11px">
      <div class="grow"><div class="b">BariStore</div><div class="muted small">${ver(S.version)} · ${esc(APP)}</div></div></div></div>
    <div class="card ics" style="margin-top:22px">
      <button class="li tap act" onclick="act('update')">${sq("update", COLOURS.blue)}<span class="grow t">${t("Update BariStore")}</span></button></div>
    <div class="card" style="margin-top:22px">
      <button class="li tap danger" onclick="confirmReset()"><span class="grow t">${t("Reset BariStore")}</span></button>
      <button class="li tap danger" onclick="quit()"><span class="grow t">${t("Quit BariStore")}</span></button></div>
    ${foot(t("MIT licence. No accounts, no analytics: BariStore talks only to Apple, the anisette server and the sources you add."))}`);
