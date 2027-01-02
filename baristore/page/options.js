"use strict";
// ---------------------------------------------------------------- options
function confirmEnterpriseStop(serial) {
  ask({ title: "Remove the certificate?", message: "BariStore forgets it. Apps it signed stay until its profile expires.",
    ok: "Remove", danger: true, run: async () => {
      await actShown("enterprise_stop", { serial });
      if (cur().kind === "certificate") goBack();
    } });
}
function confirmSignOut(id) {
  ask({ title: "Sign out?", message: "BariStore forgets this Apple ID session. Installed apps stay.", ok: "Sign out", danger: true,
    run: () => actShown("sign_out", id == null ? {} : { id }) });
}
function confirmReset() {
  ask({ title: "Reset BariStore?", message: "BariStore forgets the Apple ID session, the pairing, sources, settings and its app list, and starts setup again. Apps stay on the device.",
    ok: "Reset", danger: true, run: reset });
}
/** Another Apple ID that is signed in here: used from now on, or signed out. */
function chooseAccount(id) {
  const a = S.accounts.find((x) => x.id === id);
  if (!a) return;
  modulePick(a.email, [
    { name: t("Use this Apple ID"), icon: sq("person", COLOURS.blue), run: () => actShown("account_use", { id }) },
    { name: t("Sign out"), icon: sq("trash", COLOURS.red), run: () => confirmSignOut(id) }]);
}
/** One more Apple ID, with a certificate and App IDs of its own. */
function addAccount() {
  let email, password;
  ask({ title: t("Add another Apple ID"), ok: t("Sign in"),
    html: `<input class="field" id="newmail" type="email" autocomplete="off" autocapitalize="none" spellcheck="false" placeholder="${t("Apple ID email")}">
      <input class="field" id="newpass" type="password" autocomplete="off" placeholder="${t("Password")}">`,
    check: () => {
      email = $("#newmail").value.trim(); password = $("#newpass").value;
      if (!email || !password) toast("Enter your Apple ID email and password.", true);
      return !!(email && password);
    },
    run: () => actShown("login", { email, password, add: true }) });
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
      ${navRow("push({kind:'modules'})", sq("puzzle", COLOURS.indigo), t("Modules"), activeModules().length || "")}
      ${navRow("push({kind:'pairing'})", sq("link", COLOURS.green), t("Pairing"), st.paired ? esc(st.device_name || t("Paired")) : t("Not paired"))}
      ${navRow("push({kind:'enterprises'})", sq("cert", COLOURS.purple), t("Added certificates"), st.enterprise.length || "")}
      ${navRow("push({kind:'install'})", sq("sliders", COLOURS.orange), t("Install options"))}
      ${navRow("push({kind:'loopback'})", sq("shield", COLOURS.blue), t("Loopback VPN"))}
      ${navRow("push({kind:'proxy'})", sq("server", COLOURS.slate), t("Proxy"), set.proxy ? set.proxy.on ? `<bdi dir="ltr">${esc(set.proxy.server)}</bdi>` : t("Off") : "")}
      ${navRow("push({kind:'scripts'})", sq("code", COLOURS.red), t("JIT scripts"), (S.scripts || []).length || "")}</div>
    <div class="card ics">
      ${navRow("push({kind:'appearance'})", sq("moon", COLOURS.indigo), t("Appearance"), t(THEMES[set.theme || "system"]))}
      ${navRow("push({kind:'language'})", sq("globe", COLOURS.mint), t("Language"), esc(lang))}
      ${navRow("push({kind:'shortcuts'})", sq("cmd", COLOURS.brown), t("Shortcuts"))}
      ${toggleRow("opens", t("Open with {0}", esc(APP)), t("BariStore starts as {0} opens.", esc(APP)), S.opens, false, sq("terminal", COLOURS.cyan))}</div>
    <div class="card ics">
      ${navRow("push({kind:'help'})", sq("help", COLOURS.teal), t("Help"))}
      ${navRow("push({kind:'storage'})", sq("box", COLOURS.grey), t("Storage"), cacheBytes != null ? mb(cacheBytes + ipaBytes + offlineBytes) : "")}
      ${navRow("push({kind:'about'})", sq("info", COLOURS.brand), t("About"), ver(S.version))}</div>
    ${foot(t("MIT licence. No tracking. Optional features contact their configured services."))}`;
};
/** Options › Proxy: for a network where servers cannot be reached straight (issue 98). The form while there is none;
 *  one that connected is shown instead, with its switch, until it is removed. `S.proxy_check`: the one being tried, or
 *  the last that did not connect, also when the page was left and opened again meanwhile. */
const proxyBusy = (p) => p.busy || !!S.proxy_check?.busy;
VIEWS.proxy = (p) => {
  const set = S.settings.proxy, check = S.proxy_check, trying = proxyBusy(p), busy = trying ? "disabled" : "";
  const wrong = trying ? "" : p.error || check?.error;
  const error = wrong ? `<div class="notice bad">${esc(tr(wrong))}</div>` : "";
  const about = foot(t("Sources, modules, downloads and Apple are reached through it."));
  if (set) return pageHtml(t("Proxy"), `<div class="card ics"><div class="li">${sq("server", COLOURS.slate)}
      <div class="grow"><div class="ell"><bdi dir="ltr">${esc(set.server)}</bdi></div>
      <div class="muted small ell">${set.kind === "http" ? "HTTP" : "SOCKS5"}${set.user ? ` · <bdi>${esc(set.user)}</bdi>` : ""}</div></div>
      <button class="get iconbtn danger" aria-label="${t("Remove")}" ${busy} onclick="askProxy('proxy_on', { on: false, forget: true })">${ic("trash")}</button></div>
      ${toggleRow("proxy", trying ? t("Checking…") : t("Use a proxy"), "", p.on ?? (trying || set.on), trying)}</div>${about}${error}`);
  const kind = p.proxy || check?.kind || "http";
  const field = (id, more) => `<input class="field" id="proxy${id}" autocapitalize="none" autocorrect="off" spellcheck="false"
      ${busy} ${more} onkeydown="if(event.key==='Enter')saveProxy()">`;
  return pageHtml(t("Proxy"), `<div class="seg">${[["http", "HTTP"], ["socks5", "SOCKS5"]].map(([v, l]) =>
      `<button class="${kind === v ? "on" : ""}" data-v="${v}" ${busy} onclick="cur().proxy = this.dataset.v; render()">${l}</button>`).join("")}</div>
    <div class="card" style="margin-top:16px">
      ${field("server", `inputmode="url" dir="ltr" placeholder="192.168.1.5:7890" aria-label="${t("Proxy")}" value="${esc(p.server ?? check?.server ?? "")}" oninput="cur().server = this.value"`)}
      ${field("user", `autocomplete="off" placeholder="${t("User name (optional)")}" value="${esc(p.user ?? check?.user ?? "")}" oninput="cur().user = this.value"`)}
      ${field("password", `type="password" autocomplete="off" placeholder="${t("Password (optional)")}"`)}</div>
    ${about}${error}
    <div class="btns"><button class="btn" ${busy} onclick="saveProxy()">${trying ? t("Checking…") : t("Connect")}</button></div>`);
};
function saveProxy() {
  if (proxyBusy(cur())) return;
  letFocusGo();
  askProxy("proxy", { kind: cur().proxy || S.proxy_check?.kind || "http", server: $("#proxyserver").value, user: $("#proxyuser").value,
    password: $("#proxypassword").value });
}
/** Off and removed at once; on, or a new one, once BariStore reached the internet through it. */
async function askProxy(action, what) {
  const p = cur();
  p.on = what.on;
  p.busy = true;
  p.error = "";
  render();
  const r = await act(action, what);
  p.busy = false;
  p.on = undefined;
  if (r.ok) p.proxy = p.server = p.user = undefined;
  else p.error = r.message;
  if (r.message && (r.ok || cur().kind !== "proxy")) toast(r.message, !r.ok);
  render();
}
VIEWS.account = () => {
  const st = S.setup, set = S.settings;
  const anisette = navRow("push({kind:'anisette'})", sq("server", COLOURS.grey), t("Anisette server"),
    esc(set.anisette ? set.anisette.replace(/^https?:\/\//, "") : t("Automatic")));
  const body = st.signed_in ? `<div class="card"><div class="li"><div class="grow"><div class="ell b" dir="auto">${esc(st.name || st.email)}</div><div class="muted small ell" dir="auto">${esc(st.name ? st.email : st.team_name || st.team)}</div></div></div></div>
    <div class="card ics" style="margin-top:22px">${(S.accounts || []).filter((a) => !a.used).map((a) => `<button class="li tap" data-id="${esc(a.id)}" onclick="chooseAccount(this.dataset.id)">${sq("person", COLOURS.grey)}
      <div class="grow"><div class="ell" dir="auto">${esc(a.name || a.email)}</div><div class="muted small ell" dir="auto">${esc(a.name ? a.email : a.team_name || a.team)}</div></div>${chev()}</button>`).join("")}
      ${navRow("addAccount()", sq("plus", COLOURS.green), t("Add another Apple ID"))}</div>
    ${foot(t("New installs are signed with the Apple ID at the top. Each app is refreshed with the one that signed it."))}
    <div class="card ics" style="margin-top:22px">${navRow("push({kind:'certs'})", sq("cert", COLOURS.purple), t("Apple certificates"))}${anisette}</div>
    <div class="card" style="margin-top:22px"><button class="li tap" onclick="actShown('reauthenticate')"><span class="grow t center">${t("Sign in again")}</span></button>
      <button class="li tap danger" onclick="confirmSignOut()"><span class="grow t center">${t("Sign out")}</span></button></div>`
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
  return pageHtml(t("Added certificates"), `${rows ? `<div class="card ics">${rows}</div>` : ""}
    <div class="card ics">${navRow("push({kind:'enterprise'})", sq("plus", COLOURS.green), t("Add a certificate"))}</div>
    ${foot(t("Sign apps with a certificate you have, beside or instead of an Apple ID. Install asks which signs."))}`);
};
/** A certificate: what it is, until when (the first of the certificate and its profiles to end), and its extension
 *  profiles (feature 12): an extension whose App ID one is for is signed with it, any other with the certificate's
 *  own profile. */
VIEWS.certificate = (p) => {
  const c = S.setup.enterprise.find((x) => x.serial === p.serial);
  if (!c) return pageHtml(t("Added certificates"), `<div class="empty">${t("That certificate is no longer in BariStore.")}</div>`);
  const line = (k, v) => `<div class="li"><span class="grow t">${k}</span><span class="val ell" dir="auto">${esc(v)}</span></div>`;
  const profiles = (tv) => (c.extensions || []).filter((x) => !!x.tv === tv).map((x) => `<div class="li">${sq(tv ? "film" : "puzzle", tv ? COLOURS.slate : COLOURS.teal)}<div class="grow" style="overflow-wrap:anywhere">
      <div><bdi dir="ltr">${esc(x.app_id)}</bdi></div><div class="muted small" dir="auto">${esc(x.name)} · ${esc(t("until {0}", dateText(x.expires, true)))}</div></div>
      <button class="get" data-id="${esc(x.app_id)}" onclick="removeExtensionProfile(this.dataset.id, ${tv})">${t("Remove")}</button></div>`).join("");
  return pageHtml(c.team_name, `<div class="card">${line(t("Certificate"), c.name)}${line(t("App ID"), c.app_id)}
      ${line(t("Until"), dateText(c.expires, true))}</div>
    ${lab(t("Extension profiles"))}<div class="card ics">${profiles(false)}${navRow("addExtensionProfile()", sq("plus", COLOURS.green), t("Add an extension profile"))}</div>
    ${foot(t("An extension whose App ID a profile here is for is signed with it; the others with the certificate's own profile."))}
    ${lab("Apple TV")}<div class="card ics">${profiles(true)}${navRow("addExtensionProfile()", sq("plus", COLOURS.green), t("Add an Apple TV profile"))}</div>
    ${foot(t("A tvOS profile that lists your Apple TV signs its apps with this certificate."))}
    <div class="card" style="margin-top:22px"><button class="li tap" data-serial="${esc(c.serial)}" onclick="confirmEnterpriseStop(this.dataset.serial)"><span class="grow t center bad">${t("Remove the certificate")}</span></button></div>`);
};
function addExtensionProfile() {
  const serial = cur().serial;
  pickFile(".mobileprovision", async (name, data) => {
    const r = await act("extension_profile", { serial, profile: data });
    if (!r.ok) { toast(r.message, true); return; }
    toast(t("Profile for {0} added.", r.message));
  });
}
function removeExtensionProfile(appId, tv) {
  const serial = cur().serial;
  ask({ title: t("Remove the profile for {0}?", appId), message: tv ? "Apps on an Apple TV cannot be signed with this certificate without one."
    : "Its extension is signed with the certificate's own profile from the next install.",
    ok: "Remove", danger: true, run: () => actShown("extension_profile", { serial, remove: appId, tv }) });
}
VIEWS.pairing = () => {
  const st = S.setup;
  return pageHtml(t("Pairing"), `<div class="card"><div class="li status">${sq("phone", st.paired ? COLOURS.green : COLOURS.grey)}<div class="grow">
      <div>${st.paired ? t("Paired") : t("Not paired")}</div><div class="muted small">${esc(st.device_name || "")}${st.devmode === false ? " · " + t("Developer Mode off") : ""}</div></div></div></div>
    <div class="card ics" style="margin-top:22px">
      ${st.paired ? `<button class="li tap act" onclick="exportPairing()">${sq("share", COLOURS.blue)}<span class="grow t">${t("Export pairing file")}</span></button>` : ""}
      ${pairsByFile() ? "" : `<button class="li tap act" onclick="startPairing()">${sq("refresh", COLOURS.green)}<span class="grow t">${t("Pair again")}</span></button>`}
      <button class="li tap act" onclick="choosePairingFile()">${sq("plus", COLOURS.indigo)}<span class="grow t">${t("Choose the pairing file")}</span></button>
      <button class="li tap act" onclick="fromSideStore('pairing')">${sq("bag", COLOURS.purple)}<span class="grow t">${t("Import from SideStore")}</span></button></div>
    ${pairsByFile() ? `${lab(t("Pair again"))}<div class="card" style="padding:0 10px">${pairingFileSteps()}</div>` : ""}`);
};
async function exportPairing() {
  const r = await act("export_pairing");
  if (!r.ok) { toast(r.message, true); return; }
  ask({ title: t("Pairing file"), message: t("SideStore, StikDebug and other tools use this file to reach this device. Keep it private."),
    ok: t("Share"), run: () => shareFile(r.file) });
}
VIEWS.install = () => {
  const set = S.settings;
  return pageHtml(t("Install options"), `<div class="card ics install-options">
    ${toggleRow("remove_extensions", t("Remove extensions"), t("Removing extensions saves App IDs but disables widgets, sharing extensions and Apple Watch apps."), set.remove_extensions, false, sq("puzzle", COLOURS.purple))}
    ${!S.setup.signed_in ? "" : toggleRow("install_main_profile", t("Use main profile"), t("The app and its extensions share one App ID. On by default for free accounts."), mainProfileOn(), false, sq("idc", COLOURS.blue))}
    ${!S.setup.signed_in ? "" : toggleRow("watch_app", t("Install on Apple Watch"), t("For apps that have an Apple Watch app.") + " " + watchNote(), set.watch_app && !set.remove_extensions, set.remove_extensions, sq("watch", COLOURS.teal))}
    ${toggleRow("increased_memory", t("Raise memory limit"), t("More memory for emulators and LiveContainer, where the device supports it."), set.increased_memory, false, sq("cpu", COLOURS.orange))}
    ${!S.setup.enterprise.length ? "" : toggleRow("keep_id", t("Keep original ID"), t("The original ID may be needed for notifications. The App Store copy cannot coexist."), set.keep_id !== false, false, sq("bell", COLOURS.red))}</div>
    <div class="install-info muted small">${t("Default for new installs.")}</div>`);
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
    <div class="card" style="margin-top:22px">${LANGUAGES.map(([c, n]) => row(c, n)).join("")}</div>${moduleLanguages()}`);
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
  // Before iOS 27 there is no such action: a-Shell opens and does it.
  const long = !pairsByFile();
  const runLong = (command) => !long ? run(command, "Yes") : step(`<b>Execute Long Command</b> <span style="white-space:nowrap">(${APP})</span>`, cmd(command));
  // A profile adds the icon with no Shortcut (home.py): its button and note are the card; the Shortcut's steps wait
  // under a disclosure (closed at first, kept in the page's state).
  const profile = (app) => `<button class="btn addhome" data-app="${esc(app)}" onclick="addHome(this.dataset.app)">${ic("plus")}<span>${t("Add to Home Screen")}</span></button>
    <p class="muted small">${t("Then Settings › Profile Downloaded › Install.")}</p>`;
  const card = (k, title, about, steps, after = "", more = "", lead = "") => {
    const open = !lead || !!p.shown?.[k];
    const expanded = (p.card ?? "home") === k;
    const head = `<button class="rowopen" aria-expanded="${expanded}" onclick="toggleShortcut(this)">
      <span class="grow b">${title}</span>${ic("down", "chev flip" + (expanded ? " up" : ""))}</button>`;
    if (!expanded) return `<div class="shortcut" data-sc="${k}">${head}</div>`;
    return `<div class="shortcut" data-sc="${k}">${head}<p class="muted small">${about}</p>${lead}${!lead ? "" :
      `<button class="disc" aria-expanded="${open}" data-sc="${k}" onclick="scDisclose(this)"><span class="grow">${open ? t("Hide the Shortcut") : t("Show the Shortcut")}</span>${ic("right", "chev turn" + (open ? " on" : ""))}</button>`}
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
  return pageHtml(t("Shortcuts"), `<p class="foot" style="padding-top:0">${t("These are guides, not settings: nothing here turns on by itself. Make each one in the Shortcuts app.")}</p><div class="sclist">
    ${moduleShortcuts(card, runLong, long)}
        ${card("home", t("BariStore on the Home Screen"), esc(APP),
      `${vpn(t("Optional: then it needs no tap. Set VPN: Connect, Clash Mi."))}${run("baristore", "Yes")}`,
      t("Name it BariStore, then ⓘ › Add to Home Screen."),
      `<div class="scicon"><img src="icon.png" alt="BariStore" width="60" height="60"><span class="muted small">${t("Its icon: touch and hold it, Save to Photos, then choose it in Add to Home Screen.")}</span></div>`,
      profile(""))}
    ${card("refresh", t("Refresh all"), long ? t("Renews every app for 7 more days, in the background.") : t("Renews every app for 7 more days."),
      `${vpn()}${runLong("baristore refresh")}${long ? step(t("Show Notification"), t("With the result of Execute Long Command: BariStore's answer.")) : ""}`,
      long ? t("A question only you can answer waits for BariStore's page.") : "")}
    ${card("auto", t("Refresh by itself"), t("Runs Refresh all every day. Make Refresh all first."),
      `${step(t("Automation › New Automation"), t("Time of Day, Daily (or When Charger Is Connected), Run Immediately."))}
      ${step(t("Run Shortcut: Refresh all"))}`, long ? t("Needs Wi-Fi with the loopback VPN; off Wi-Fi, the notification says so.")
        : t("Needs the device unlocked, on Wi-Fi with the loopback VPN."))}
    ${card("jit", t("Open an app with JIT"), t("Starts the app with JIT at once."), jit, pick ? t("Name it after the app, then ⓘ › Add to Home Screen.") : "", "", picker)}
    </div><div class="btns"><button class="btn sec" onclick="openShortcuts()">${t("Open Shortcuts")}</button></div>`);
};
function toggleShortcut(button) {
  const card = button.closest(".shortcut"), key = card.dataset.sc;
  const opening = button.getAttribute("aria-expanded") !== "true";
  cur().card = opening ? key : "";
  render();
  revealSection(card, opening);
}
/** A card's Shortcut steps, under their disclosure. */
function scDisclose(button) {
  const p = cur(), k = button.dataset.sc;
  p.shown = { ...p.shown, [k]: !p.shown?.[k] };
  render();
  revealSection(button.nextElementSibling || button.closest(".shortcut"), p.shown[k]);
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
  p.list = null; p.error = ""; p.at = 0; p.fresh = p.signin = false;
  act("kept_certificates").then((r) => { if (r.ok && r.list && !p.fresh) { p.list = r.list; p.at = r.at; render(); } });
  act("certificates").then((r) => { if (r.ok) Object.assign(p, { list: r.list, at: 0, fresh: true }); else { p.error = signInError(r); p.signin = !!r.signin; } render(); });
};
VIEWS.certs = (p) => {
  const rows = (p.list || []).map((c) => `<div class="li">${sq("cert", c.current ? COLOURS.purple : COLOURS.grey)}<div class="grow"><div class="ell" dir="auto">${esc(c.name)}</div>
      <div class="muted small">${c.expires ? esc(t("until {0}", dateText(c.expires, true))) : ""}${c.current ? `${c.expires ? " · " : ""}${t("BariStore signs with it")}` : ""}</div></div>
      <button class="get" data-serial="${esc(c.serial)}" data-name="${esc(c.name)}" onclick="revokeCert(this.dataset.serial, this.dataset.name)">${t("Revoke")}</button></div>`).join("");
  return pageHtml(t("Apple certificates"), `<p class="foot" style="padding-top:0">${t("Your Apple ID's development certificates. It has room for only a few: when an install says it is full, revoke one you no longer use here.")}</p>
    <div class="card ics" style="margin-top:14px">${p.error && !p.list ? `<div class="empty">${esc(tr(p.error))}${p.signin ? `<br>${SIGN_IN_AGAIN()}` : ""}</div>` : !p.list ? `<div class="empty">${t("Loading…")}</div>`
      : rows || `<div class="empty">${t("None yet: BariStore makes one with the first install.")}</div>`}</div>
    ${p.list && p.at ? foot(p.error ? `${esc(t("As Apple listed them on {0}.", dateText(p.at, true)))} ${esc(tr(p.error))}${p.signin ? ` ${SIGN_IN_AGAIN()}` : ""}` : t("Asking Apple…")) : ""}
    <div class="card ics" style="margin-top:22px">
      <button class="li tap act" onclick="act('export_certificate',{bscert:true})">${sq("share", COLOURS.blue)}<span class="grow t">${t("Export to BariStore on another device")}</span></button>
      <button class="li tap act" onclick="act('export_certificate')">${sq("share", COLOURS.indigo)}<span class="grow t">${t("Export BariStore's certificate")}</span></button>
      <button class="li tap act" onclick="pickP12()">${sq("plus", COLOURS.green)}<span class="grow t">${t("Import a certificate")}</span></button>
      <button class="li tap act" onclick="fromSideStore('certificate')">${sq("bag", COLOURS.purple)}<span class="grow t">${t("Import from SideStore")}</span></button></div>`);
};
/** Import: a .bscert or .p12 exported by BariStore on another device, and its password. Any file can be picked (iOS
 *  may not offer one whose kind it does not know): the store checks it. */
function pickP12() {
  pickFile("", (name, base64) => {
    let password = "";
    ask({ title: t("Import a certificate"), ok: t("Import"),
      html: `<p class="ell b">${esc(name)}</p><p class="muted">${t("The password it was exported with.")}</p>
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
  return pageHtml(bug ? t("Report a problem") : t("Request or suggestion"), `<p class="foot" style="padding-top:0"><strong>${t("Write the title and description in English.")}</strong><br>${bug ? t("What did you do, what happened, and what did you expect?") : t("What would you like BariStore to do, and why?")}</p>
    <div class="card" style="margin-top:14px"><input class="field" maxlength="120" placeholder="${t("Title")}" value="${esc(d.title)}" oninput="cur().draft.title=this.value">
      <textarea class="field" rows="7" maxlength="4000" placeholder="${bug ? t("What happened") : t("Your idea")}" oninput="cur().draft.text=this.value">${esc(d.text)}</textarea></div>
    ${lab(t("Photos"))}<div class="card"><div class="photos" id="photos">${photosHtml(d)}</div></div>
    ${foot(t("Up to {0} screenshots or photos. They are copied as you continue, to paste in the issue.", MAX_PHOTOS))}
    ${bug ? `<div class="card" style="margin-top:14px">${toggleRow("draft:logs", t("Send logs"), t("Check the log before sharing."), d.logs)}</div>` : ""}
    ${foot(t("Review and submit on GitHub. Issues are public."))}
    <div class="btns"><button class="btn" onclick="sendReport()">${t("Review")}</button></div>`);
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
/** Only open the exact report the author reviewed, even if the log grew meanwhile. */
async function sendReport() {
  const p = cur(), d = p.draft, bug = p.type === "bug";
  if (!d.title.trim() && !d.text.trim()) { toast(bug ? "Write what happened first." : "Write your request first.", true); return; }
  const photos = [...(d.photos || [])];
  const data = { kind: p.type, title: d.title, text: d.text, logs: bug && d.logs, photos: photos.length };
  const r = await actShown("report_preview", data);
  if (!r.ok || p !== cur() || alertBox || photos.length !== (d.photos || []).length || photos.some((x, i) => x !== d.photos[i]) || d.title !== data.title || d.text !== data.text || (bug && d.logs) !== data.logs) return;
  ask({ title: bug ? (d.logs ? t("Logs are being sent") : t("Logs are off")) : t("Review"),
    message: t("Write the title and description in English.") + " " + t("Review and submit on GitHub. Issues are public."),
    ok: t("Continue on GitHub"),
    html: `<pre class="preview" dir="auto">${esc(r.preview)}</pre>`,
    run: () => openReport(p, data, photos, r.token) });
}
async function openReport(p, data, photos, token) {
  const onClipboard = photos.length ? await copyPhotos(photos) : false;
  const r = await act("report", { ...data, token });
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
let cacheBytes = null, ipaBytes = null, offlineBytes = 0;
const mb = (bytes) => `<span dir="ltr">${Math.round(bytes / 1e6)} MB</span>`;
async function loadCacheSize() { const r = await act("cache_size"); if (r.ok) { cacheBytes = r.cache; ipaBytes = r.ipas; offlineBytes = r.offline || 0; render(); } }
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
function clearOffline() {
  ask({ title: t("Clear offline sources?"), message: t("Source addresses stay. Apps and news reload online."),
    ok: t("Clear"), danger: true, run: () => clearFiles("clear_offline") });
}
VIEWS.storage = () => pageHtml(t("Storage"), `<div class="card ics">
    <button class="li tap" onclick="confirmClearCache()">${sq("image", COLOURS.blue)}<span class="grow t">${t("Clear cache")}</span>
      <span class="val">${cacheBytes != null ? mb(cacheBytes) : ""}</span></button>
    <button class="li tap" onclick="clearOffline()">${sq("layers", COLOURS.indigo)}<span class="grow t">${t("Offline sources")}</span>
      <span class="val">${cacheBytes != null ? mb(offlineBytes) : ""}</span></button>
    <button class="li tap danger" onclick="confirmClearIpas()">${sq("ipa", COLOURS.red)}<span class="grow t">${t("Clear stored IPAs")}</span>
      <span class="val">${ipaBytes != null ? mb(ipaBytes) : ""}</span></button></div>`);
async function reset() {
  await saving;
  if (!(await actShown("reset")).ok) return;
  try { for (const k of ["last", "nav"]) sessionStorage.removeItem(k); localStorage.removeItem("seen-news"); } catch (e) {}
  seenNews.clear();
  for (const key of Object.keys(drafts)) {
    drafts[key]?.photos?.forEach((x) => URL.revokeObjectURL(x.url));
    delete drafts[key];
  }
  C = { apps: [], sources: [], news: [], suggested: [] };
  cacheBytes = ipaBytes = savedCatalog = oversizedCatalog = lastSaved = null;
  offlineBytes = 0;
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
    ${supporterRows()}
    ${foot(t("Thank you! Telling a friend about BariStore helps too."))}`);
/** What came with each version (changes.json), in the page's language: Options › About › What's New, the newer build's
 *  from its row in My Apps › Updates (`next`), and once by itself after an update (issues 81, 111). */
const changesHtml = (list) => list.map((c) => `<ul class="news">${(c.notes[LANG_CODE] || c.notes.en).map((x) => `<li dir="auto">${esc(x)}</li>`).join("")}</ul>`);
OPEN.changes = (p) => act("changes", { next: !!p.next }).then((r) => { p.list = r.ok ? r.list : []; p.error = r.ok ? "" : r.message; render(); });
VIEWS.changes = (p) => pageHtml(t("What's New"), !p.list ? `<div class="card"><div class="empty">${t("Loading…")}</div></div>`
  : !p.list.length ? `<div class="card"><div class="empty">${p.error ? esc(tr(p.error)) : t("Nothing here yet.")}</div></div>`
  : changesHtml(p.list).map((x, i) => `${lab(ver(p.list[i].version))}<div class="card">${x}</div>`).join(""));
/** After an update, once nothing else is over the page. */
let newsShown = false;
function showWhatsNew() {
  const news = S?.whats_new;
  if (!news || newsShown || needsSetup() || closed || S.link || S.task || S.question || adding || viewer || menu || exitOpen || alertBox) return;
  newsShown = true;
  act("whats_new_seen");
  inform({ title: t("What's New in {0}", S.version), html: `<div class="mbox">${changesHtml(news).join("")}</div>` });
}
VIEWS.about = () => pageHtml(t("About"), `<div class="card"><div class="li"><img src="logo.png" alt="" width="44" height="44" style="border-radius:11px">
      <div class="grow"><div class="b">BariStore</div><div class="muted small">${ver(S.version)} · ${esc(APP)}</div></div></div></div>
    <div class="card ics" style="margin-top:22px">
      <button class="li tap act" onclick="actShown('update')">${sq("update", COLOURS.blue)}<span class="grow t">${t("Update BariStore")}</span></button>
      ${navRow("push({kind:'changes'})", sq("sparkle", COLOURS.yellow), t("What's New"))}</div>
    <div class="card" style="margin-top:22px">
      <button class="li tap danger" onclick="confirmReset()"><span class="grow t">${t("Reset BariStore")}</span></button>
      <button class="li tap danger" onclick="quit()"><span class="grow t">${t("Quit BariStore")}</span></button></div>
    ${foot(t("MIT licence. No tracking. Optional features contact their configured services."))}`);
