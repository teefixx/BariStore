"use strict";
// ---------------------------------------------------------------- my apps
const installedOf = (id) => (S.installed || []).find((x) => x.bundle_id === id);
const updatesCount = () => (S.updates || []).length + (S.self_update ? 1 : 0);
/** An installed app's row: its icon in a ring of the time it has left, its name, version and time left, Refresh. */
function mineRow(i) {
  const left = appLeft(i);
  return `${ringIcon(i, left)}<div class="grow"><div class="ell b" dir="auto">${esc(i.name)}</div><div class="ell muted small">${ver(i.version)}</div>
    ${left ? `<div class="ell left ${left.cls}">${left.short}</div>` : ""}</div>
    <button class="get" data-id="${esc(i.bundle_id)}" data-name="${esc(i.name)}" onclick="event.stopPropagation();refreshApp(this.dataset.id, this.dataset.name)">${t("Refresh")}</button>`;
}
function refreshApp(id, name) { haptic(); act("refresh", { bundle_id: id, name }).then((r) => { if (!r.ok) toast(r.message, true); }); }
VIEWS.home_apps = (p) => {
  const list = (S.installed || []).slice().sort((a, b) => a.name.localeCompare(b.name));
  const n = updatesCount();
  const soon = list.filter((i) => i.expires).sort((a, b) => a.expires - b.expires)[0];
  const soonLeft = soon && appLeft(soon);
  const banner = n ? `<button class="banner" onclick="push({kind:'updates'})">${ic("update")}<span class="grow">${plural(n, "update available", "updates available")}</span>${chev()}</button>`
    : `<button class="banner quiet" onclick="push({kind:'updates'})">${ic("update")}<span class="grow">${t("Updates")}</span>${chev()}</button>`;
  // Refresh all on top of the apps and In LiveContainer under them, thin rows of the same card (owner,
  // 1.4.0-alpha.4: the big Refresh all tile, and In LiveContainer stuck to App IDs).
  const refresh = list.length ? `<button class="li tap thin" onclick="haptic();act('refresh_all').then((r) => { if (!r.ok) toast(r.message, true); })">
      ${sq("refresh", COLOURS.green)}<span class="grow t ell">${t("Refresh all")}</span>${soonLeft ? `<span class="val ell ${soonLeft.cls}">${soonLeft.short}</span>` : ""}</button>` : "";
  return `<div class="large"><h1>${t("My Apps")}</h1></div>${banner}
    <div class="card apps mine" style="margin-top:12px">${refresh}${batched(list, p, (i) => `<div class="li tap" role="button" data-id="${esc(i.bundle_id)}">${mineRow(i)}</div>`)
      || `<div class="empty">${t("Apps you install from BariStore appear here.")}<br>${freeTeam() ? t("A free Apple ID keeps them for 7 days: refresh them before that.") : t("Refresh them before they expire.")}</div>`}${lcOnDevice() ? lcRow() : ""}</div>
    ${list.length ? foot(t("Touch and hold an app for more.")) : ""}
    ${S.setup.signed_in ? `<div class="card ics" style="margin-top:${list.length ? 14 : 24}px">${navRow("push({kind:'appids'})", sq("idc", COLOURS.teal), t("App IDs"),
      S.app_ids?.list && S.app_ids.free ? t("{0} of {1} left", S.app_ids.left, S.app_ids.max) : "")}</div>` : ""}`;
};
/** My Apps › In LiveContainer: its count, or how many have an update. */
function lcRow() {
  const apps = S.lc_apps?.apps || [], ups = apps.filter((a) => a.update).length;
  const lcApp = catalogApp("com.kdt.livecontainer");
  return navRow("push({kind:'lcapps'})", lcApp ? iconHtml(lcApp, "i30") : sq("box", COLOURS.blue), t("In LiveContainer"),
    ups ? `<span class="n">${ups}</span>` : apps.length || "").replace('class="li tap"', 'class="li tap thin"');
}
// ---------------------------------------------------------------- in LiveContainer
/** LiveContainer's apps (lcapps.py): read on the device each time the page opens, the last list shown meanwhile.
 *  One tap opens one with JIT: LiveContainer starts under the debugger with it (owner, 1.4.0-alpha.3). Its shared
 *  apps (in its app group) cannot be read, nor are its hidden or locked ones shown. */
OPEN.lcapps = (p) => {
  p.loading = true; p.error = "";
  act("lc_apps").then((r) => { p.loading = false; if (!r.ok) p.error = r.message || "LiveContainer could not be read."; render(); });
};
const lcApps = () => (S.lc_apps?.apps || []).slice().sort((a, b) => a.name.localeCompare(b.name));
/** The sources' app with this identifier, in any case. */
const catalogApp = (id) => { const want = String(id || "").toLowerCase(); return C.apps.find((a) => String(a.bundle_id || "").toLowerCase() === want); };
/** A LiveContainer app with its source's icon when a source has it, which is big and drawn as the page's own shape
 *  cuts it; else the app's own (owner, 1.4.0-alpha.4: the one LiveContainer draws for its list looked poor here). */
const lcPic = (a) => { const c = catalogApp(a.bundle_id); return c?.icon ? { name: a.name, icon: c.icon } : a; };
const lcAppOf = (id) => (S.lc_apps?.apps || []).find((a) => a.bundle_id === id);
function lcJit(id, name) { haptic(); act("jit", { bundle_id: id, name, lc: true }).then((r) => { if (!r.ok) toast(r.message, true); }); }
/** A newer version a source offers, sent through LiveContainer's own install. */
function lcUpdate(b) { act("lc_install", { key: b.dataset.k, version: +b.dataset.v, name: b.dataset.name }).then((r) => { if (!r.ok) toast(r.message, true); }); }
/** Update: on the app's page in words, in the list a circular arrow beside JIT (owner, 1.4.3: in words it left no
 *  room for the version). */
const lcUpdateBtn = (a, icon) => `<button class="get fill${icon ? " iconbtn" : ""}" data-k="${esc(a.update.key)}" data-v="${a.update.version}" data-name="${esc(a.name)}"
  ${icon ? `aria-label="${t("Update")}" onclick="event.stopPropagation();lcUpdate(this)">${ic("refresh")}` : `onclick="lcUpdate(this)">${t("Update")}`}</button>`;
/** While LiveContainer is read, it says so in the list, with a spinner, and nowhere else (owner, 1.4.3: it said so
 *  above the list too). An app with an update has Update beside JIT (owner, 1.4.3: only its page had it). */
VIEWS.lcapps = (p) => {
  const apps = lcApps();
  const error = !p.loading && p.error
    ? `<div class="foot" style="padding-top:0">${esc(tr(p.error))} <button class="textbtn" onclick="OPEN.lcapps(cur());render()">${t("Try again")}</button></div>` : "";
  const rows = batched(apps, p, (a) => `<div class="li tap" role="button" data-lc="${esc(a.bundle_id)}" onclick="push({kind:'lcapp',id:this.dataset.lc})">
      ${iconHtml(lcPic(a))}<div class="grow"><div class="ell b" dir="auto">${esc(a.name)}</div>${a.update
        ? `<div class="vers small b" style="color:var(--acc)">${ver(a.update.to)}</div><div class="vers muted small">${t("Now {0}", ver(a.version || "?"))}</div>`
        : `<div class="ell muted small">${ver(a.version)}</div>`}</div>
      ${a.update ? lcUpdateBtn(a, true) : ""}
      <button class="get" data-id="${esc(a.bundle_id)}" data-name="${esc(a.name)}" onclick="event.stopPropagation();lcJit(this.dataset.id, this.dataset.name)">${ic("bolt")} JIT</button></div>`);
  const reading = rows ? `<div class="li reading"><span class="spin"></span><div class="grow muted">${t("Reading LiveContainer…")}</div></div>`
    : `<div class="empty"><div style="position:relative;height:40px"><span class="spin"></span></div>${t("Reading LiveContainer…")}</div>`;
  return pageHtml(t("In LiveContainer"), `${error}
    <div class="card apps" style="margin-top:${error ? 12 : 0}px">${p.loading ? reading : ""}${rows || (p.loading ? "" : `<div class="empty">${t("No apps in LiveContainer yet.")}</div>`)}</div>
    ${foot(t("Apps it shares with LiveContainer2 and 3, and its hidden or locked apps, do not show here."))}`);
};
/** A row of an app's details: what it is, then its value. */
const line = (k, v) => `<div class="li"><div class="grow muted">${k}</div><div class="small" style="max-width:62%;word-break:break-all;text-align:end">${v}</div></div>`;
/** An app in LiveContainer: its head as an app's page in Featured has it (owner, 1.4.3: its buttons were not under
 *  its name, nor centred): the icon beside its name and version, Open with JIT wide under them, Open small. */
VIEWS.lcapp = (p) => {
  const a = lcAppOf(p.id);
  if (!a) return navBar() + `<div class="empty" style="padding-top:20vh">${t("LiveContainer no longer has this app.")}</div>`;
  const command = "baristore openjit lc " + a.bundle_id;
  const auto = a.lc_script ? t("LiveContainer's") : JIT_NAMES.universal;
  const lcApp = catalogApp("com.kdt.livecontainer");
  const jit = `data-id="${esc(a.bundle_id)}" data-name="${esc(a.name)}" onclick="lcJit(this.dataset.id, this.dataset.name)"`;
  return navBar(iconHtml(lcPic(a), "i30"), `<button class="get fill late" ${jit}>${ic("bolt")} JIT</button>`)
    + `<div class="dhead ins" id="dhead">${iconHtml(lcPic(a), "i140")}<div class="col"><h1 dir="auto">${esc(a.name)}</h1>
      <div class="subrow"><span class="sub ell" dir="auto">${esc(a.version)}</span></div>
      <div class="acts"><button class="btn dl" ${jit}>${ic("bolt")}<span class="ell">${t("Open with JIT")}</span></button>
        <button class="lclink" data-f="${esc(a.folder)}" onclick="act('lc_open',{folder:this.dataset.f}).then((r) => { if (!r.ok) toast(r.message, true); })">${lcApp ? iconHtml(lcApp, "i20") : ic("box")}<span class="ell">${t("Open")}</span></button>
      </div></div></div>
    ${a.update ? `${lab(t("Update"))}<div class="card"><div class="li"><div class="grow"><div class="b" style="color:var(--acc)">${ver(a.update.to)}</div>
      <div class="muted small">${t("Now {0}", ver(a.version || "?"))}</div></div>${lcUpdateBtn(a, false)}</div></div>
      ${foot(t("LiveContainer downloads and installs it."))}` : ""}
    ${lab("JIT")}<div class="card">${jitScriptRow("lc:" + a.bundle_id, auto)}</div>
    ${foot(t("Automatic: the script LiveContainer keeps for the app, else Universal, which answers what the app asks through LiveContainer."))}
    ${lab(t("Shortcut"))}<div class="card"><div class="li"><div class="cmd" style="flex:1;margin:0"><code>${esc(command)}</code>
      <button class="get" data-t="${esc(command)}" onclick="copyText(this.dataset.t)">${t("Copy")}</button></div></div></div>
    ${foot(t("For Execute Command in a Shortcut, as Options › Shortcuts › Open with JIT shows."))}
    ${lab(t("About this app"))}<div class="card">${line(t("Identifier"), esc(a.bundle_id))}${line(t("Launch with JIT"), a.jit ? t("On") : t("Off"))}</div>`;
};
// A tap opens the app's page; a touch held (or a right click) opens its menu, the device's tap with it.
let holdTimer = 0, held = null;
document.addEventListener("pointerdown", (e) => {
  const row = e.target.closest?.(".mine .li[data-id]");
  if (!row || e.target.closest(".get")) return;
  held = { row, x: e.clientX, y: e.clientY, fired: false };
  clearTimeout(holdTimer);
  holdTimer = setTimeout(() => { if (held?.row === row) { held.fired = true; letGo(true); openMenu(row); } }, 450);
}, { passive: true });
document.addEventListener("pointermove", (e) => {
  if (held && !held.fired && Math.hypot(e.clientX - held.x, e.clientY - held.y) > 10) { clearTimeout(holdTimer); held = null; }
}, { passive: true });
document.addEventListener("pointercancel", () => { clearTimeout(holdTimer); held = null; }, { passive: true });
document.addEventListener("click", (e) => {
  const row = e.target.closest?.(".mine .li[data-id]");
  clearTimeout(holdTimer);
  const fired = held?.fired;
  held = null;
  if (!row || e.target.closest(".get")) return;
  if (!fired) push({ kind: "installed", id: row.dataset.id });
});
document.addEventListener("contextmenu", (e) => {
  const row = e.target.closest?.(".mine .li[data-id]");
  if (!row) return;
  e.preventDefault();
  if (!menu) openMenu(row);
});
function openMenu(row) {
  haptic();
  const r = row.getBoundingClientRect();
  menu = { id: row.dataset.id, rect: { left: r.left, top: r.top, width: r.width, height: r.height } };
  renderOverlay();
}
function closeMenu() { menu = null; renderOverlay(); }
function menuItems(i) {
  const lc = isLcKind(i.kind);
  return [["jit", "JIT", "bolt"], ["refresh", t("Refresh"), "refresh"], ["icon", t("Change icon"), "image"],
    ...(lc ? [["cert", t("Give it the certificate"), "cert"]] : []),
    ...(PAIRING_KINDS.includes(i.kind) ? [["pairing", t("Give it the pairing file again"), "link"]] : []),
    ["details", t("Details"), "info"], "gap", ["delete", t("Delete app"), "trash"]];
}
/** The row lifted where it was, its menu under it (above it near the bottom of the screen). */
function menuHtml(m) {
  const i = installedOf(m.id);
  if (!i) return "";
  const items = menuItems(i), r = m.rect;
  const height = items.reduce((h, x) => h + (x === "gap" ? 8 : 47), 0);
  const room = innerHeight - 24;
  let top = r.top + r.height + 8;
  if (top + height > room) top = Math.max(16, r.top - height - 8);
  const left = Math.min(Math.max(12, document.documentElement.dir === "rtl" ? r.left + r.width - 250 : r.left + 8), innerWidth - 262);
  return `<div class="lift li" style="left:${r.left}px;top:${r.top}px;width:${r.width}px;height:${r.height}px;display:flex">${mineRow(i)}</div>
    <div class="menu" style="left:${left}px;top:${top}px">${items.map((x) => x === "gap" ? '<div class="gap"></div>'
      : `<button class="${x[0] === "delete" ? "bad" : ""}" onclick="menuDo('${x[0]}')">${esc(x[1])}${ic(x[2])}</button>`).join("")}</div>`;
}
function menuDo(what) {
  const i = installedOf(menu?.id);
  closeMenu();
  if (!i) return;
  const id = i.bundle_id, name = i.name;
  if (what === "jit") act("jit", { bundle_id: id, name });
  else if (what === "refresh") refreshApp(id, name);
  else if (what === "icon") changeIcon(id);
  else if (what === "cert") act("lc_certificate", { bundle_id: id, name });
  else if (what === "pairing") act("place_pairing", { bundle_id: id });
  else if (what === "details") push({ kind: "installed", id });
  else if (what === "delete") deleteApp(id, name);
}
/** My Apps › an app: what its row and menu cannot hold. */
VIEWS.installed = (p) => {
  const i = installedOf(p.id);
  if (!i) return navBar() + `<div class="empty" style="padding-top:20vh">${t("This app is no longer installed.")}</div>`;
  const id = i.bundle_id, left = appLeft(i);
  const lc = isLcKind(i.kind);
  // increased_memory: in the app as signed; options: what its next signing asks Apple for. Not in its signature
  // with its IPA here: Turn on signs it again now (asked before, Apple may not have added it, or that signing
  // failed). An enterprise profile has it or not: signing again changes nothing.
  const memory = i.increased_memory ? t("On") : i.options.increased_memory && !i.ipa ? t("Asked for: comes with its next signing") : t("Off");
  const memoryButton = !i.increased_memory && !i.signer && (i.ipa || !i.options.increased_memory);
  const ids = Object.values(i.ids || {});
  // Its source's tracks (stable, nightly, alpha…), when it has more than one.
  const offered = (appOf(i.store_key)?.versions || []).filter((v) => v.source_url === i.origin);
  const stable = (c) => c === "" || c === "stable";
  const tracks = offered.length > 1 ? offered.map((v) => v.channel) : [];
  const action = (onclick, icon, colour, label, cls = "") => `<button class="li tap ${cls}" data-id="${esc(id)}" data-name="${esc(i.name)}" onclick="${onclick}">${sq(icon, colour)}<span class="grow t">${label}</span></button>`;
  const refresh = `data-id="${esc(id)}" data-name="${esc(i.name)}" onclick="refreshApp(this.dataset.id, this.dataset.name)"`;
  // Its head as an app's page in Featured has it (owner, 1.4.3: its buttons were neither centred nor where the icon
  // ends): the icon in its ring beside its name, its version and time left, Refresh wide under them, JIT small.
  return navBar(`${iconHtml(i, "i30")}`, `<button class="get fill late" ${refresh}>${t("Refresh")}</button>`)
    + `<div class="dhead ins" id="dhead">${ringIcon(i, left, "i120")}<div class="col"><h1 dir="auto">${esc(i.name)}</h1>
      <div class="subrow"><span class="sub ell" dir="auto">${esc(i.version || "")}</span>${left ? `<span class="chip ${left.cls}">${left.short}</span>` : ""}</div>
      <div class="acts"><button class="btn dl" ${refresh}>${ic("refresh")}<span class="ell">${t("Refresh")}</span></button>
        <button class="lclink" data-id="${esc(id)}" data-name="${esc(i.name)}" onclick="act('jit',{bundle_id:this.dataset.id,name:this.dataset.name})">${ic("bolt")}<span class="ell">${t("Open with JIT")}</span></button>
      </div></div></div>
    ${tracks.length ? `${lab(t("Beta updates"))}<div class="seg">${tracks.map((c) => `<button class="${c === i.channel || (stable(c) && stable(i.channel)) ? "on" : ""}" data-id="${esc(id)}" data-c="${esc(c)}"
      onclick="setChannel(this.dataset.id, this.dataset.c)">${stable(c) ? t("Off") : esc(c[0].toUpperCase() + c.slice(1))}</button>`).join("")}</div>
      ${foot(t("Updates offers the newest build of the chosen track. Off: stable releases only."))}` : ""}
    ${lab(t("About this app"))}<div class="card">
      ${line(t("Expires"), left ? `${esc(new Date(i.expires * 1000).toLocaleString(locale(), { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }))}
        <div class="muted">${left.text}</div>` : "–")}
      ${line(t("Increased Memory Limit"), esc(memory))}
      ${line(t("Extensions"), i.options.remove_extensions ? t("Removed") : i.options.main_profile ? t("Kept, on the main profile") : t("Kept"))}
      ${line(t("Installed from"), i.source_url ? t("Store") : t("Added IPA"))}
      ${S.setup.enterprise.length ? line(t("Signed by"), i.signer ? esc(S.setup.enterprise.find((c) => c.serial === i.signer)?.team_name || "") : t("Apple ID")) : ""}
      ${line(ids.length > 1 ? t("App IDs") : "App ID", (ids.length ? ids : [i.bundle_id]).map(esc).join("<br>"))}</div>
    ${lab("JIT")}<div class="card">${jitScriptRow(i.bundle_id, t(JIT_NAMES[i.jit_auto] || "Attach only"))}</div>
    ${lab(t("Options"))}<div class="card ics">
      ${memoryButton ? action("turnOnMemory(this.dataset.id)", "cpu", COLOURS.orange, t("Turn on Increased Memory Limit")) : ""}
      ${action("changeIcon(this.dataset.id)", "image", COLOURS.green, t("Change icon"))}
      ${i.custom_icon || i.options.icon ? action("changeApp(this.dataset.id, { icon: '' }, 'its own icon')", "refresh", COLOURS.grey, t("Use its own icon again")) : ""}
      ${lc ? action("act('lc_certificate',{bundle_id:this.dataset.id,name:this.dataset.name})", "cert", COLOURS.purple, t("Give it the certificate")) : ""}
      ${PAIRING_KINDS.includes(i.kind) ? action("act('place_pairing',{bundle_id:this.dataset.id})", "link", COLOURS.blue, t("Give it the pairing file again")) : ""}</div>
    <div class="card" style="margin-top:22px"><button class="li tap danger" data-id="${esc(id)}" data-name="${esc(i.name)}" onclick="deleteApp(this.dataset.id, this.dataset.name)">
      <span class="grow t center">${t("Delete app")}</span></button></div>`;
};
const JIT_NAMES = { universal: "Universal", legacy: "Legacy", geode: "Geode", macios: "maciOS", detach: "Attach only" };
/** The app's JIT script, as StikDebug's: universal.js, legacy.js, Geode.js and maciOS.js answer the app's requests
 *  while it runs (an emulator, LiveContainer's apps), "Attach only" marks it debugged and lets go. Automatic:
 *  StikDebug's lists, else the requests found in the app's code (universal when it was not read); attach only on a
 *  device without TXM. */
function jitScriptRow(key, auto) {
  const saved = (S.settings.jit_scripts || {})[key] || "";
  const opt = (v, label) => `<option value="${esc(v)}"${saved === v ? " selected" : ""}>${label}</option>`;
  const own = S.scripts || [];
  return `<div class="li"><div class="grow">${t("JIT script")}</div>
    <select class="pick" data-id="${esc(key)}" onchange="setJitScript(this.dataset.id, this.value)" aria-label="${t("JIT script")}">
      ${opt("", t("Automatic: {0}", auto))}${Object.entries(JIT_NAMES).map(([v, label]) => opt(v, t(label))).join("")}
      ${own.length ? `<optgroup label="${t("Imported")}">${own.map((x) => opt(x.id, esc(x.name))).join("")}</optgroup>` : ""}</select></div>`;
}
function setJitScript(id, value) {
  const m = { ...(S.settings.jit_scripts || {}) };
  if (value) m[id] = value; else delete m[id];
  saveSettings({ jit_scripts: m });
}
/** An installed app's Increased Memory Limit or its icon, after the install. Both are in the app's signature:
 *  with its IPA still here BariStore signs it again at once (its data stays); without it, the change is kept for
 *  its next signing, and nothing is downloaded for it. */
function changeApp(id, change, what) {
  const i = installedOf(id);
  if (!i) return;
  ask({ title: i.ipa ? t("Sign {0} again?", i.name) : t("Keep for {0}'s next update?", i.name),
    message: i.ipa ? t("{0} is signed and installed again with {1}. Its data and App IDs stay.", i.name, t(what))
      : t("iOS reads this from the app's signature, so {0} must be signed again for it, and BariStore no longer has its IPA. It gets {1} with its next update; Install again on its page applies it now.", i.name, t(what)),
    ok: i.ipa ? "Sign again" : "Keep it", run: async () => {
      const r = await act("app_options", { bundle_id: id, name: i.name, ...change });
      if (!r.ok || r.message !== "started") toast(r.message, !r.ok);
    } });
}
function turnOnMemory(id) { changeApp(id, { increased_memory: true }, "Increased Memory Limit"); }
function changeIcon(id) { pickIcon((r) => changeApp(id, { icon: r.icon }, "the new icon")); }
async function setChannel(id, channel) {
  const r = await act("set_channel", { bundle_id: id, channel });
  if (!r.ok) toast(r.message, true);
}
function deleteApp(id, name) {
  ask({ title: t("Delete {0}?", name), message: "It is removed from this device with its data.", ok: "Delete", danger: true,
    run: async () => { const r = await act("delete", { bundle_id: id, name }); if (!r.ok) toast(r.message, true); else if (cur().kind === "installed") goBack(); } });
}
/** Updates: newer versions from the apps' sources (each on its own track), and a newer BariStore. */
VIEWS.updates = (p) => {
  const ups = S.updates || [];
  const rows = batched(ups, p, (u) => `<div class="li">${iconHtml({ name: u.name, icon_url: u.icon_url })}
      <div class="grow"><div class="ell b" dir="auto">${esc(u.name)}</div>
      <div class="ell small b" style="color:var(--acc)">${ver(u.to)}</div>
      <div class="ell muted small">${t("Now {0}", ver(u.from || "?"))}</div></div>
      <button class="get" data-id="${esc(u.bundle_id)}" data-name="${esc(u.name)}" onclick="act('update_app',{bundle_id:this.dataset.id,name:this.dataset.name})">${t("Update")}</button></div>`);
  // BariStore as the other apps are (E21): the version the branch holds, the one it has.
  const self = S.self_update ? `<div class="li"><div class="icon"><img src="logo.png" alt="" class="fade ok"></div>
      <div class="grow"><div class="b">BariStore</div><div class="ell small b" style="color:var(--acc)">${ver(S.self_update)}</div>
      <div class="ell muted small">${t("Now {0}", ver(S.version))}</div></div>
      <button class="get" onclick="act('update')">${t("Update")}</button></div>` : "";
  const body = p.checking ? `<div class="empty"><div style="position:relative;height:40px"><span class="spin"></span></div>${t("Checking your sources…")}</div>`
    : rows || self ? `${ups.length > 1 ? `<div class="btns" style="padding-top:4px;padding-bottom:14px"><button class="btn" onclick="haptic();act('update_all')">${ic("update")}${t("Update all")}</button></div>` : ""}
      <div class="card apps" style="--sep:84px">${rows}${self}</div>`
    : `<div class="empty">${t("No updates found.")}${p.error ? `<div class="note">${esc(tr(p.error))}</div>` : ""}</div>`;
  return pageHtml(t("Updates"), body + `<div class="btns"><button class="btn sec" ${p.checking ? "disabled" : ""} onclick="checkUpdates()">${t("Check for updates")}</button></div>`);
};
async function checkUpdates() {
  const p = cur();
  p.checking = true; p.error = ""; render();
  const r = await act("check_updates");
  await loadCatalog();
  p.checking = false; p.error = r.ok ? "" : r.message; render();
}
/** My Apps › App IDs: each app's and extension's, what it is under, until when. */
VIEWS.appids = (p) => {
  const ids = S.app_ids;
  if (!ids || !ids.list) {
    return pageHtml(t("App IDs"), `<div class="card"><div class="empty">${appIdsError
      ? `${esc(tr(appIdsError))}<br><button class="textbtn" onclick="appIdsError='';loadAppIds(true)">${t("Try again")}</button>` : t("Loading your App IDs…")}</div></div>`);
  }
  const rows = batched(ids.list.slice().sort((a, b) => a.expires - b.expires), p, (a) => `<div class="li"><div class="grow">
      <div class="ell">${esc(a.title || a.name)}${a.note ? `<span class="tag" dir="auto">${esc(tr(a.note))}</span>` : ""}</div><div class="ell muted small" dir="auto">${esc(a.identifier)}</div></div>
      <div class="small muted" style="text-align:end;flex:none">${a.app ? "" : `<div class="note" style="margin:0">${t("Not on this device")}</div>`}${a.expires ? esc(t("until {0}", dateText(a.expires))) : ""}</div></div>`);
  return pageHtml(t("App IDs"), `${ids.free ? `<div class="foot" style="padding-top:0">${t("{0} of {1} left", ids.left, ids.max)}</div>` : ""}
    <div class="card" style="margin-top:12px">${rows || `<div class="empty">${t("No App IDs yet.")}</div>`}</div>
    ${foot(t("Each app and each of its extensions needs one.") + (ids.free ? " " + t("They free up 7 days after they were made.") : ""))}`);
};
let appIdsError = "", appIdsLoading = false;
/** The App IDs (My Apps, install pages): asked for when shown and not known yet. */
async function loadAppIds(asked) {
  if (S.app_ids) appIdsError = "";
  if (appIdsLoading || appIdsError || (tab !== "apps" && !asked) || needsSetup() || !S.setup.signed_in || S.app_ids) return;
  appIdsLoading = true;
  const r = await act("app_ids");
  appIdsLoading = false;
  if (!r.ok) { appIdsError = r.message || "Could not load the App IDs."; render(); }
}
