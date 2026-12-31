"use strict";
// ---------------------------------------------------------------- featured
/** AltStore's category identifiers (and BariStore's own "stores"), in the order Featured shows them. */
const CATEGORIES = [["games", "Games", "game", "#2E5BE0"], ["entertainment", "Entertainment", "film", "#E0703A"], ["stores", "Stores", "bag", "#7A4BE0"],
  ["utilities", "Utilities", "wrench", "#1D9A74"], ["developer", "Developer", "code", "#3A4A6B"], ["photo-video", "Photo & Video", "camera", "#D6336C"],
  ["social", "Social", "chat", "#0A84FF"], ["lifestyle", "Lifestyle", "heart", "#E84A5F"], ["other", "Other", "sparkle", "#8E8E93"]];
function categoryOf(a) { const c = (asShown(a).category || "").toLowerCase(); return CATEGORIES.some(([k]) => k === c) ? c : "other"; }
function categoryName(c) { return c === "all" ? t("All apps") : t(CATEGORIES.find(([k]) => k === c)?.[1] || "Other"); }
const appOf = (key) => catalogApps().find((a) => a.key === key);
function matches(a, q) {
  q = (q || "").trim().toLowerCase();
  return !q || [a.name, a.developer, a.subtitle, a.bundle_id, ...a.versions.map((v) => v.app_name),
    ...Object.values(a.by_source || {}).flatMap((f) => [f.name, f.developer, f.subtitle])]
    .some((x) => (x || "").toLowerCase().includes(q));
}
/** The app as one of its versions shows it (`i`; else the one its page opens on): where several sources list it,
 *  the name, developer, subtitle, description, icon, tint, screenshots and category that version's source gives,
 *  each the app's own where that source gives none (store.py, as_shown). */
function asShown(a, i) {
  if (!a.by_source) return a;
  const said = a.by_source[a.versions[i ?? defaultVersion(a)]?.source_url];
  if (!said) return a;
  const out = { ...a };
  for (const [k, x] of Object.entries(said)) if (Array.isArray(x) ? x.length : x) out[k] = x;
  return out;
}
const byShownName = (a, b) => asShown(a).name.localeCompare(asShown(b).name);
/** BariStore's installs of a store app: from its own catalog entry, or added by hand with its identifier. */
function copyOf(i, a) { if(a.module)return !!a.bundle_id && (i.ipa_id||i.original_id)===a.bundle_id; return i.store_key ? i.store_key === a.key : i.original_id === a.bundle_id; }
function isInstalled(a) { return (S.installed || []).some((i) => copyOf(i, a)); }
/** One line about the app: its subtitle, else its description's first sentence. */
function shortText(a) {
  if (a.subtitle) return tr(a.subtitle);
  const d = plain(tr(a.description || "")).replace(/\s+/g, " ").trim();
  const first = d.split(/(?<=[.!?])\s/)[0] || d;
  return first.length > 140 ? first.slice(0, 137) + "…" : first;
}
/** Screenshots come shrunk from BariStore (full-size ones would fill the page's memory). */
function shotUrl(u, size) { return "icon?s=" + size + "&" + picStamp(u) + "u=" + encodeURIComponent(u); }
function appMark(a) {
  return isInstalled(a) ? `<span class="good" role="img" aria-label="${t("Installed")}">${ic("check")}</span>` : chev();
}
/** The whole row opens the app's page. */
function lockup(a, { i = "", name = "", sub = "" } = {}) {
  const s = asShown(a, i === "" ? undefined : +i);
  return `<button class="lock" data-key="${esc(a.key)}" data-i="${i}"
    onclick="openApp(this.dataset.key, this.dataset.i)">${iconHtml(s)}
    <div class="grow"><div class="nm ell" dir="auto">${esc(name || s.name)}</div><div class="ds ell" dir="auto">${esc(a.module?t("Module")+" · "+moduleById(a.module).manifest.name:sub || shortText(s) || s.developer || "")}</div></div>
    ${appMark(a)}</button>`;
}
/** A list shows a batch at a time: the next one when its end comes near (scrolling). */
const BATCH = 30;
const moreObserver = new IntersectionObserver((entries) => {
  for (const e of entries) {
    if (!e.isIntersecting || !e.target.isConnected) continue;
    if (!topLayer()?.contains(e.target)) continue;
    moreObserver.unobserve(e.target);
    const p = cur();
    p.shown = (p.shown || BATCH) + BATCH;
    if (p.kind === "search") morph($("#results"), searchResults(p));
    else if (p.kind === "source" && $("#srcapps")) morph($("#srcapps"), sourceRows(p));
    else render();
  }
}, { rootMargin: "600px 0px" });
function batched(list, p, row) {
  const shown = p.shown || BATCH;
  return list.slice(0, shown).map(row).join("") + (list.length > shown ? '<div class="more"><span class="spin"></span></div>' : "");
}
/** A hex colour a source gives (its tint), or BariStore's blue. */
function tintOf(a) {
  const h = String(a.tint || "").replace(/^#/, "");
  return /^[0-9a-f]{6}$/i.test(h) ? "#" + h : "#2450C8";
}
/** Apps not installed (owner, 1.1.0: installed ones live in My Apps); a search finds those too. */
const notInstalled = () => catalogApps().filter((a) => !isInstalled(a));
const newest = (a) => a.versions.reduce((d, v) => String(v.date || "") > d ? String(v.date || "") : d, "");
VIEWS.home_featured = () => {
  const apps = notInstalled();
  const hero = apps.filter((a) => a.recommended);
  // News is here (owner, 1.4.0-alpha.2: off the tab bar), with a dot while some is not seen yet.
  const head = `<div class="large"><h1>${t("Featured")}</h1>
    <button class="circ" onclick="push({kind:'search'})" aria-label="${t("Search")}">${ic("search")}</button>
    <button class="circ" onclick="push({kind:'news'})" aria-label="${t("News")}">${ic("news")}${unseenNews() ? '<span class="cdot"></span>' : ""}</button>
    <button class="circ" onclick="push({kind:'addipa'})" aria-label="${t("Add IPA")}">${ic("ipa")}</button></div>`;
  if (!catalogApps().length) {
    const failed = catalogFailures || offlineNow() || C.sources.some((s) => !s.off && s.error);
    if (failed && !S.refreshing) return head + `<div class="empty" style="padding-top:18vh">${t("Could not load sources.")}
      <p class="small">${srcErrors()}</p>
      <div class="btns"><button class="btn" onclick="${catalogFailures ? "loadCatalog()" : "actShown('catalog_refresh')"}">${t("Try again")}</button>
      <button class="btn sec" onclick="push({kind:'sources'})">${t("Sources")}</button></div></div>`;
    return head + `<div class="empty" style="padding-top:18vh">${S.refreshing ? `<div style="position:relative;height:40px"><span class="spin"></span></div>${t("Loading sources…")}`
      : `${t("No apps.")}<div class="btns"><button class="btn sec" onclick="push({kind:'sources'})">${t("Sources")}</button></div>`}</div>`;
  }
  const carousel = !hero.length ? "" : `<div class="carousel" onscroll="heroDots(this)">${hero.map((app) => {
    const a = asShown(app), c = tintOf(a);
    return `<button class="hero" data-key="${esc(a.key)}" onclick="openApp(this.dataset.key)"
      style="background:linear-gradient(140deg, color-mix(in srgb, ${c} 88%, #000) 0%, color-mix(in srgb, ${c} 48%, #000) 100%)">
      ${iconHtml(a, "glyph")}<div class="eyebrow">${t("Recommended")}</div><h3 dir="auto">${esc(a.name)}</h3><p dir="auto">${esc(shortText(a))}</p>
      <div class="bot">${iconHtml(a, "i44")}<div class="grow"></div>${chev()}</div></button>`;
  }).join("")}</div>${hero.length > 1 ? `<div class="dots">${hero.map((_, i) => `<i class="${i ? "" : "on"}"></i>`).join("")}</div>` : ""}`;
  const shelves = CATEGORIES.map(([k]) => {
    const list = apps.filter((a) => categoryOf(a) === k).sort((x, y) => newest(y).localeCompare(newest(x)) || x.name.localeCompare(y.name));
    if (!list.length) return "";
    const cols = [];
    for (let i = 0; i < Math.min(list.length, 12); i += 3) cols.push(list.slice(i, i + 3));
    return `<h2 class="sec">${categoryName(k)}${list.length > 3 ? `<button class="all" data-c="${k}" onclick="push({kind:'category',cat:this.dataset.c})">${t("See all")}</button>` : ""}</h2>
      <div class="shelf">${cols.map((c) => `<div class="col">${c.map((a) => lockup(a)).join("")}</div>`).join("")}</div>`;
  }).join("");
  // The errors of the fetch that ended, not while a new one runs; no source's address found: one warning (issue 60).
  const errors = S.refreshing ? [] : C.sources.filter((s) => s.error);
  return head + carousel + shelves
    + `<div class="card ics" style="margin-top:26px">${navRow("push({kind:'category',cat:'all'})", sq("grid", COLOURS.brand), t("All apps"), catalogApps().length)}</div>
    ${S.refreshing ? foot(t("updating…")) : ""}
    ${errors.length ? `<div class="notice">${offlineNow() ? offlineText() : errors.map((s) => `${esc(s.name)}: ${esc(tr(s.error))}`).join("<br>")}</div>` : ""}`;
};
/** The carousel's dots follow its scroll. */
function heroDots(el) {
  const dots = el.nextElementSibling;
  if (!dots?.classList.contains("dots")) return;
  const card = el.firstElementChild?.offsetWidth + 12 || 1;
  const at = Math.round(Math.abs(el.scrollLeft) / card);
  [...dots.children].forEach((d, i) => d.classList.toggle("on", i === at));
}
/** A category, or every app: all of it, by name, a batch at a time. */
function statusFilter(p) {
  return `<div class="chiprow">${[t("All"), t("Not installed"), t("Installed")].map((title, i) => {
    const active = (p.filter || 0) === i;
    return `<button class="${active ? "on" : ""}" aria-pressed="${active}" onclick="setStatusFilter(${i})">${title}</button>`;
  }).join("")}</div>`;
}
function setStatusFilter(filter) {
  const p = cur();
  if ((p.filter || 0) === filter) return;
  p.filter = filter;
  p.shown = BATCH;
  if (p.kind === "search") morph($("#results"), searchResults(p));
  else render();
  revealSection($(".chiprow"));
}
const filteredApps = (p) => p.filter ? catalogApps().filter((a) => isInstalled(a) === (p.filter === 2)) : catalogApps();
VIEWS.category = (p) => {
  const list = filteredApps(p).filter((a) => p.cat === "all" || categoryOf(a) === p.cat).sort(byShownName);
  return pageHtml(categoryName(p.cat), `${statusFilter(p)}<div class="foot" style="padding-top:0">${plural(list.length, "app")}</div>
    <div class="card" style="margin-top:12px">${list.length ? batched(list, p, (a) => lockup(a)) : `<div class="empty">${t("No apps.")}</div>`}</div>`, p.cat === "all" ? refreshSources() : "");
};
/** Search: every app, those installed too. */
OPEN.search = (p) => { p.q = p.q || ""; if (booted) setTimeout(() => { if (cur() === p) $("#q")?.focus(); }, 380); };
function searchResults(p) {
  const q = (p.q || "").trim();
  if (!q) return `<div class="empty">${t("Search by name, developer or identifier.")}</div>`;
  const list = filteredApps(p).filter((a) => matches(a, q)).sort(byShownName);
  return statusFilter(p) + (list.length ? `<div class="card">${batched(list, p, (a) => lockup(a))}</div>` : `<div class="empty">${t("No apps match.")}<div class="btns"><button class="btn sec" onclick="push({kind:'sources'})">${t("Add a source")}</button></div></div>`);
}
VIEWS.search = (p) => navBar() + `<h1 class="ptitle">${t("Search")}</h1>
  <label class="searchbox">${ic("search")}<input id="q" type="search" enterkeyhint="search" autocomplete="off" autocorrect="off" spellcheck="false"
    placeholder="${t("Search apps")}" value="${esc(p.q)}" oninput="searched(this.value)"></label>
  <div id="results">${searchResults(p)}</div>`;
function searched(q) {
  const p = cur();
  const show = !!q.trim() && !p.q?.trim();
  p.q = q; p.shown = BATCH;
  if (show || !q.trim()) p.filter = 0;
  morph($("#results"), searchResults(p));
  if (show) revealSection($("#results .chiprow"));
}

// ---------------------------------------------------------------- an app's page
/** reuse_id: the App ID choice the user tapped (null: the first one, see idChoices); custom_id: one typed for
 *  Custom App ID; icon: a picture BariStore keeps for the app's icon ("": the app's own), icon_url to show it;
 *  libraries: the .dylib files added to it, as BariStore keeps them ("<24 hex>-<file name>");
 *  main_profile: Use main profile (its extensions on the app's App ID and profile); watch_app: its Apple Watch app
 *  goes on the paired watch. */
function freshOpts() {
  return { remove_extensions: !!S.settings.remove_extensions, increased_memory: !!S.settings.increased_memory,
           main_profile: mainProfileOn(), watch_app: !!S.settings.watch_app, keep_id: S.settings.keep_id !== false, reuse_id: null, reuse_extensions: false,
           custom_id: "", icon: "",
           icon_url: "", libraries: [] };
}
/** The app of an install page: a store app as the version picked shows it, or an added IPA. */
const pageApp = (p) => { const a = p.kind === "local" ? p.ipa : appOf(p.key); return a && asShown(a, p.v); };
/** Taps an App ID choice. Replacing a copy BariStore installed takes its options over: Increased Memory Limit
 *  once it has it (owner, 1.1.0: an update turned it off), its icon, Remove extensions, and how its extensions
 *  were signed (an app installed before Use main profile keeps an App ID for each). */
function pickChoice(id) {
  const p = cur();
  p.opts.reuse_id = id;
  copyDefaults(pageApp(p), p);
  render();
}
function copyDefaults(app, p) {
  const c = idChoice(app, p.opts);
  const copy = c?.replace && (S.installed || []).find((i) => i.bundle_id === c.id);
  if (!copy) return;
  const o = p.opts;
  o.rename = copy.options.rename || "";
  o.increased_memory = !!(copy.options.increased_memory || copy.increased_memory);
  o.remove_extensions = !!copy.options.remove_extensions;
  o.main_profile = !!copy.options.main_profile;
  o.watch_app = !!copy.options.watch_app;
  o.icon = copy.options.icon || "";
  o.icon_url = o.icon ? "custom:" + o.icon : "";
  o.libraries = [...(copy.options.libraries || [])];
}
/** The version an app's page starts on: the installed copy's (its source and track, as its updates come); else the
 *  newest stable one; a track's (nightly, beta) when no stable one is left that its developers do not mark (owner,
 *  1.4.0: "if the newest stable is marked outdated, nightly"). */
function defaultVersion(a) {
  const copy = !a.module && (S.installed || []).find((x) => x.store_key && x.store_key === a.key);
  const mine = copy ? a.versions.findIndex((v) => v.source_url === copy.origin && (v.channel || "") === (copy.channel || "")) : -1;
  if (mine >= 0) return mine;
  const all = a.versions.map((v, i) => ({ v, i }));
  const usable = all.filter(({ v }) => !v.warning);
  const stable = usable.filter(({ v }) => !v.channel || /^(stable|release)$/i.test(v.channel));
  const pool = stable.length ? stable : usable.length ? usable : all;
  return pool.reduce((best, x) => String(x.v.date || "") > String(best.v.date || "") ? x : best, pool[0])?.i || 0;
}
/** An app's page; from a source's apps (`from`: its address) with that source's version picked. */
function openApp(key, version) {
  const app=appOf(key);
  if(!app)return;
  if(app.ipa)return moduleOffer(app);
  push({ kind: "app", key, v: version === "" || version == null ? null : +version });
}
OPEN.app = (p) => {
  const a = appOf(p.key);
  if (!a || !S) return;
  if (p.offer) p.v = a.versions.findIndex((v) => v.offer === p.offer);
  else {
    if (p.v == null) p.v = defaultVersion(a);
    p.offer = a.versions[p.v]?.offer;
  }
  p.opts = freshOpts();
  copyDefaults(a, p);
  loadAppIds(true);
  loadIpaInfo(p);
};
function pickVersion(i) { const p = cur(); p.versionsOpen = false; p.v = i; p.offer = appOf(p.key).versions[i].offer; render(); loadIpaInfo(p); }
/** Counts the chosen version's extensions (BariStore reads only the IPA's file list). */
async function loadIpaInfo(p) {
  const { key, offer, v: version } = p;
  if (!offer || version < 0) return;
  p.info = { state: "loading" };
  const r = await act("ipa_info", { key, version, offer });
  if (p.key !== key || p.offer !== offer) return;
  p.info = r.ok ? { state: "ok", ...r.info } : { state: "error" };
  render();
}
/** The Apple ID here that signed an installed app; none for one a certificate signed, or whose Apple ID is not here. */
const signedBy = (i) => i.signer ? null : (S.accounts || []).find((a) => a.team === i.team);
/** The App ID choices for an app (`bundle_id`: its own identifier, `name`), best first:
 *  - copies of it BariStore installed: Replace (the new build goes over one as an update: its App IDs, its data),
 *    signed by the Apple ID that signed it (App.work_for), named when there are several; one whose Apple ID is not
 *    here cannot be replaced, as iOS takes no other team's in its place: `gone`, installed beside it (issue 160);
 *  - its own App ID (identifier + team) when there is one: free, it is taken again (what a new one would be);
 *    installed under it another way, Replace; another app reused it, an option that replaces that app;
 *  - New App ID: what install.fresh_identifier takes, its own identifier or, with an app on the device under it,
 *    the first of …2, 3… none is; an App ID left with that identifier (a copy installed and deleted before) is
 *    offered as its own instead, so New App ID and a Reuse never name the same one;
 *  - App IDs of apps not on this device, in one Reuse row and its page. */
function idChoices(app) {
  const team = S.setup.signed_in ? S.setup.team : "", ids = S.app_ids, list = ids?.list || [];
  const own = app.bundle_id.endsWith("." + team) ? app.bundle_id : app.bundle_id + "." + team;
  const until = (a) => a?.expires ? " · " + t("until {0}", dateText(a.expires)) : "";
  const copies = (S.installed || []).filter((i) => i.original_id === app.bundle_id);
  const out = copies.map((i) => {
    const by = signedBy(i), gone = !i.signer && i.team && !by;
    const app = `${i.name} ${i.version || ""}`.trim();
    return { id: i.bundle_id, replace: true, gone, title: gone ? t("Install beside it") : t("Replace {0}", app),
      note: (gone ? app + " · " : "") + i.bundle_id + (by && S.accounts.length > 1 ? " · " + by.email : ""),
      hint: gone ? "" : t("Installed with BariStore. It is updated in place: its data and App IDs stay."),
      warn: gone ? t("The Apple ID that signed it is not signed in: a second copy is installed. Add that Apple ID to update it in place.") : "" };
  });
  const typed = { id: "custom", custom: true, title: t("Custom App ID"), note: t("One you type or a random one") };
  // Certificates alone: none of an Apple ID's App IDs; a copy to replace, else what enterprise.prepare_and_sign gives it.
  if (!team) return [...out, ...(copies.length ? [] : [{ id: "", title: t("Automatic"), note: "" }]), typed];
  const mine = list.find((a) => a.identifier === own);
  const onDevice = (id) => (S.device_apps || []).some((d) => d.bundle_id === id) || (S.installed || []).some((i) => i.bundle_id === id)
    || list.some((a) => a.identifier === id && a.app && !a.note.startsWith("created under") && a.note !== "extension");
  // Its own App IDs: its identifier, or one New App ID made for a second copy before (…2, …3), and their extensions'.
  const base = own.slice(0, -team.length - 1);
  const itsOwn = (i) => { const m = i.startsWith(base) && i.slice(base.length).match(/^(\d*)\.(.+)$/);
    return !!m && (m[2] === team || m[2].startsWith(team + ".")) && m[1] !== "1"; };
  let fresh = own, other = null;
  if (mine && onDevice(own)) {
    let n = 2;
    while (onDevice(`${base}${n}.${team}`)) n++;
    fresh = `${base}${n}.${team}`;
  }
  if (mine && !copies.some((i) => i.bundle_id === own)) {
    if (!mine.app) out.push({ id: own, title: t("Its own App ID"), note: own + until(mine), hint: t("Made for it before and free again.") });
    else if (!mine.note.startsWith("used by")) out.push({ id: own, replace: true, title: t("Replace {0}", mine.app), note: own,
      hint: t("{0} is on this device under its own App ID. It is updated in place: its data stays.", mine.app) });
    else other = { id: own, title: t("Its own App ID"), note: own,
      warn: t("{0} is installed under it now: installing replaces {0}.", mine.app) };
  }
  const left = fresh !== own && list.find((a) => a.identifier === fresh && !a.app);
  if (left) out.push({ id: fresh, title: t("Its own App ID"), note: fresh + until(left), hint: t("Made for it before and free again.") });
  else if (!mine || mine.app) out.push({ id: "", title: t("New App ID"), note: ids?.list && ids.free ? t("{0} of {1} left", ids.left, ids.max) : "" });
  if (other) out.push(other);
  for (const a of list) {
    if (!a.app && !itsOwn(a.identifier) && !copies.some((i) => i.bundle_id === a.identifier)) {
      out.push({ id: a.identifier, reused: true, name: a.name, tag: a.note, note: a.identifier, until: a.expires });
    }
  }
  out.push(typed);
  return out;
}
/** The choice picked: the one tapped, else the first. */
function idChoice(app, opts) {
  const all = idChoices(app);
  return all.find((c) => c.id === opts.reuse_id) || all[0];
}
/** Reuse an App ID: the App IDs of apps not on this device by name, each with what it is under (as My Apps tags
 *  it), its identifier, and until when on the right. */
VIEWS.reuse = (p) => {
  const s = stack(), parent = s[s.length - 2], app = pageApp(parent), picked = idChoice(app, parent.opts);
  const rows = batched(idChoices(app).filter((c) => c.reused).sort((a, b) => a.id < b.id ? -1 : 1), p, (c) => `<button class="li tap"
      data-id="${esc(c.id)}" onclick="pickReuse(this.dataset.id)"><div class="grow">
      <div dir="auto">${esc(c.name)}${c.tag ? `<span class="tag" dir="auto">${esc(tr(c.tag))}</span>` : ""}</div>
      <div class="ell muted small" dir="auto">${esc(c.note)}</div></div>
      ${c.until ? `<div class="small muted" style="flex:none">${esc(t("until {0}", dateText(c.until)))}</div>` : ""}
      ${c.id === picked.id ? ic("check", "check") : '<span style="width:20px"></span>'}</button>`);
  return pageHtml(t("Reuse an App ID"), `<div class="card">${rows}</div>${foot(t("App IDs of apps not on this device. The app takes the one you tap."))}`);
};
function pickReuse(id) {
  const s = stack(), parent = s[s.length - 2];
  parent.opts.reuse_id = id;
  copyDefaults(pageApp(parent), parent);
  goBack();
}
/** A custom App ID as BariStore makes it (install.custom_identifier): the Apple ID's team appended, as typed for a
 *  certificate; null when it is not one. */
function customId(typed) {
  const id = (typed || "").trim(), team = S.setup.team;
  if (!/^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$/.test(id)) return null;
  return !S.setup.signed_in || id.endsWith("." + team) ? id : id + "." + team;
}
function customIdNote(typed) {
  const full = customId(typed);
  if (!full) return t("Letters, digits, '-' and dots, such as com.example.app.");
  return [S.setup.signed_in ? t("Installs as {0}: an App ID belongs to one developer everywhere, so your team is added. Apple sees this, not the app's name.", full) : "",
    S.setup.enterprise.length ? t("A certificate uses it exactly as typed.") : ""].filter(Boolean).join(" ");
}
function typedId(value) { cur().opts.custom_id = value; $("#customnote").textContent = customIdNote(value); }
/** Random: an identifier such as com.kqzvtm.wfrbxa, which names nothing (issue #22). */
function randomId() {
  const word = () => Array.from(crypto.getRandomValues(new Uint8Array(6)), (b) => "abcdefghijklmnopqrstuvwxyz"[b % 26]).join("");
  const id = `com.${word()}.${word()}`;
  $("#customid").value = id;
  typedId(id);
}
/** The App ID choice's "Extensions too": whether it can be on, and what to say. */
function extensionsToo(choice, p) {
  const ids = S.app_ids, pick = choice?.id, info = p.info, opts = p.opts;
  if (!pick || choice.replace || choice.custom || !ids?.list) return null;
  if (opts.main_profile) return { ok: false, hidden: true };
  const freeUnder = ids.list.filter((a) => !a.app && a.identifier.startsWith(pick + ".")).length;
  const known = info?.state === "ok";
  const need = known ? (opts.remove_extensions ? info.extensions - info.removable : info.extensions) : null;
  if (need === 0) return { ok: false, hidden: true };
  if (info?.state === "loading") return { ok: false, note: t("Counting the app's extensions…") };
  const under = plural(freeUnder, "free App ID under the chosen one", "free App IDs under the chosen one");
  if (!known) return { ok: freeUnder > 0, note: t("BariStore could not count the app's extensions before downloading it; {0}.", under) };
  return { ok: freeUnder >= need, note: t("The app has {0}; {1}.", plural(need, "extension"), under) + (freeUnder >= need ? "" : " " + t("Too few: they get new App IDs.")) };
}
function versionPicker(a, p, v) {
  return `<div class="card adv"><button class="li tap versions" aria-expanded="${!!p.versionsOpen}" onclick="toggleSection(this,'versionsOpen')">
    <div class="grow"><div class="b ell">${t("Choose a version")}</div>
    <div class="muted small ell" dir="auto">${esc(channelName(a, v))} · ${ver(versionOf(a, v))}</div></div>
    ${ic("down", "chev flip" + (p.versionsOpen ? " up" : ""))}</button>${p.versionsOpen ? `<div class="version-list">${versionRows(a, p)}</div>` : ""}</div>`;
}
function versionRows(a, p) {
  return `${batched(a.versions.map((x, i) => ({ x, i })), p, ({ x, i }) => `<button class="choice ${i === p.v ? "on" : ""}" aria-pressed="${i === p.v}" data-i="${i}" onclick="pickVersion(+this.dataset.i)">
      <div class="radio"></div><div class="grow"><div class="b">${esc(channelName(a, x))} <span class="muted" style="font-weight:400">${ver(versionOf(a, x))}</span></div>
      <div class="muted small" dir="auto">${esc(x.source)}${x.date ? " · " + esc(String(x.date).slice(0, 10)) : ""}${x.size ? " · " + Math.round(x.size / 1e6) + " MB" : ""}</div>
      ${x.warning ? `<div class="note">${esc(tr(x.warning))}</div>` : ""}</div></button>`)}`;
}
function advancedHtml(app, p) {
  const o = p.opts, info = p.info, ids = S.app_ids, choices = idChoices(app), picked = idChoice(app, o);
  // #customid (the custom bundle ID) is the field at a page's very bottom: nav.js makes room for the keyboard before it has the focus.
  const choice = (c) => `<button class="choice ${c.id === picked.id ? "on" : ""}" aria-pressed="${c.id === picked.id}" data-id="${esc(c.id)}" onclick="pickChoice(this.dataset.id)">
      <div class="radio"></div><div class="grow"><div class="b ell">${esc(c.title)}</div>
      ${c.note ? `<div class="muted small ell">${esc(c.note)}</div>` : ""}${c.hint ? `<div class="muted small">${esc(c.hint)}</div>` : ""}
      ${c.warn ? `<div class="note">${esc(c.warn)}</div>` : ""}
      </div></button>${c.custom && c.id === picked.id ? `<div style="display:flex;gap:8px;align-items:center;margin-top:8px" onclick="event.stopPropagation()">
        <input class="field" id="customid" autocapitalize="none" autocorrect="off" spellcheck="false" style="padding:10px 12px"
        placeholder="com.example.app" value="${esc(o.custom_id)}" oninput="typedId(this.value)">
        <button class="get" onclick="randomId()">${t("Random")}</button></div>
        <div class="muted small" id="customnote" style="margin-top:6px">${esc(customIdNote(o.custom_id))}</div>` : ""}`;
  // App IDs of apps not on this device: one row, their page behind it; the one picked shows in it.
  const reusable = choices.filter((c) => c.reused), reusing = picked.reused;
  const reuseRow = !reusable.length ? "" : `<button class="choice ${reusing ? "on" : ""}" onclick="push({kind:'reuse'})">
      <div class="radio"></div><div class="grow"><div class="b ell">${t("Reuse an App ID")}</div>
      ${reusing ? `<div class="small" dir="auto">${esc(picked.name)}${picked.tag ? `<span class="tag" dir="auto">${esc(tr(picked.tag))}</span>` : ""}</div>
        <div class="muted small ell" dir="auto">${esc(picked.note)}${picked.until ? " · " + esc(t("until {0}", dateText(picked.until))) : ""}</div>`
        : `<div class="muted small">${esc(plural(reusable.length, "free App ID"))}</div>`}</div>${chev()}</button>`;
  const ext = extensionsToo(picked, p);
  const appIds = !S.setup.signed_in && !S.setup.enterprise.length ? "" : `${lab("App ID")}${S.setup.signed_in && S.setup.enterprise.length
       ? `<div class="muted small" style="margin:-2px 4px 8px">${t("With a certificate, only Replace and Custom App ID apply.")}</div>` : ""}${choices.filter((c) => !c.reused).map((c) => (c.custom ? reuseRow : "") + choice(c)).join("")}
       ${!S.setup.signed_in ? "" : !ids || !ids.list ? `<div class="muted small" style="margin-top:8px">${appIdsError ? esc(tr(appIdsError)) + (appIdsSignIn ? ` ${SIGN_IN_AGAIN()}` : "") : t("Loading your App IDs…")}</div>`
         : reusable.length ? "" : `<div class="muted small" style="margin-top:8px">${t("No App ID of a deleted app is free to reuse.")}</div>`}
       ${ext && !ext.hidden ? `<div class="card" style="margin-top:8px">${toggleRow("opt:reuse_extensions", t("Extensions too"),
         `${t("Extensions take free App IDs under the chosen one instead of new ones.")} ${esc(ext.note)}`, o.reuse_extensions && ext.ok, !ext.ok)}</div>` : ""}`;
  const shown = o.icon ? { name: app.name, icon_url: o.icon_url } : app;
  const modules = installSelection(p), handled = moduleHandles(modules), ours = (k, row) => handled.has(k) ? "" : row;
  if (asSigned(modules)) return `<div class="open">${foot(t("Keeps its own signature. No refresh needed."))}${processorRows(p)}</div>`;
  return `<div class="open">${lab(t("Options"))}<div class="card ics">
      ${ours("remove_extensions", toggleRow("opt:remove_extensions", t("Remove extensions"), `${freeTeam() ? t("Uses fewer App IDs (a free Apple ID has 10).") + " " : ""}${t("Its widgets, share sheets and Apple Watch app stop working.")}`,
        o.remove_extensions, false, sq("puzzle", COLOURS.purple)))}
      ${!S.setup.signed_in || info?.state === "ok" && !info.extensions ? "" : toggleRow("opt:main_profile", t("Use main profile"),
        t("Its extensions use the app's App ID and profile: one App ID for all. A few extensions may not work."),
        o.main_profile && !o.remove_extensions, o.remove_extensions, sq("idc", COLOURS.blue))}
      ${!S.setup.signed_in || !info?.watch ? "" : toggleRow("opt:watch_app", t("Install on Apple Watch"),
        watchNote(),
        o.watch_app && !o.remove_extensions, o.remove_extensions, sq("watch", COLOURS.teal))}
      ${ours("rename", navRow("renameApp()", sq("idc", COLOURS.indigo), t("Rename App"), esc(o.rename || app.name)))}
      ${toggleRow("opt:increased_memory",t("Increased Memory Limit"),t("More memory for emulators and LiveContainer, where the device supports it."),
        o.increased_memory, !S.setup.signed_in && !S.setup.enterprise.some(c=>c.memory && c.expires*1000>Date.now()) && !o.increased_memory, sq("cpu",COLOURS.orange))}
      ${!S.setup.enterprise.length ? "" : toggleRow("opt:keep_id", t("Keep original ID"),
        t("The original ID may be needed for notifications. The App Store copy cannot coexist."),
        o.keep_id, false, sq("bell", COLOURS.red))}
      ${ours("icon", `<div class="li">${iconHtml(shown, "i30")}<div class="grow"><div>${t("App icon")}</div>
        <div class="muted small">${o.icon ? t("Your picture") : t("The app's own")}</div></div>
        ${o.icon ? `<button class="get" onclick="const o = cur().opts; o.icon = ''; o.icon_url = ''; render()">${t("Reset")}</button>` : ""}
        <button class="get" onclick="choosePageIcon()">${t("Choose")}</button></div>`)}
      <div class="li">${sq("code", COLOURS.slate)}<div class="grow"><div>${t("Add .dylib")}</div>
        <div class="muted small">${t("Loaded as the app opens. One that is not made for the app can crash it.")}</div></div>
        <button class="get" onclick="addLibrary()">${t("Add")}</button></div>
      ${o.libraries.map((n, i) => `<div class="li"><div class="grow ell"><bdi dir="ltr">${esc(libraryName(n))}</bdi></div>
        <button class="get" onclick="cur().opts.libraries.splice(${i}, 1); render()">${t("Remove")}</button></div>`).join("")}</div>
    ${processorRows(p)}${appIds}</div>`;
}
/** What Install on Apple Watch takes, here and in Options › Install options. */
function watchNote() {
  return freeTeam() ? t("Uses more App IDs. Refresh renews it on the watch too: keep the watch near and unlocked.") : "";
}
/** Advanced, closed: what it holds in one line. */
function advancedSummary(app, p) {
  const parts = [signers().length > 1 ? t("Sign with") + "…" :
    S.setup.signed_in ? t("Apple ID") : S.setup.enterprise[0]?.team_name || ""];
  const id = idChoice(app, p.opts);
  if (S.setup.signed_in || id.custom) parts.push(id.title);
  if (p.opts.remove_extensions) parts.push(t("Remove extensions"));
  else if (p.opts.watch_app && p.info?.watch) parts.push(t("Install on Apple Watch"));
  if (p.opts.increased_memory) parts.push(t("Increased Memory Limit"));
  if (p.opts.icon) parts.push(t("Your picture"));
  parts.push(...p.opts.libraries.map(libraryName));
  return parts.join(" · ");
}
function advanced(app, p) {
  return `<div class="card adv"><button aria-expanded="${!!p.adv}" class="li tap" onclick="toggleSection(this,'adv')">${sq("sliders", "#5B6478")}
      <div class="grow"><div class="b">${t("Advanced")}</div><div class="muted small${p.adv ? "" : " ell"}">${esc(p.adv ? t("The defaults suit most apps.") : advancedSummary(app, p))}</div></div>
      ${ic("down", "chev flip" + (p.adv ? " up" : ""))}</button>${p.adv ? advancedHtml(app, p) : ""}</div>`;
}
/** Advanced › App icon › Choose: the picture shows at once and goes with the install. */
function choosePageIcon() {
  const p = cur();
  pickIcon((r) => { p.opts.icon = r.icon; p.opts.icon_url = r.url; render(); });
}
const libraryName = (kept) => kept.slice(25);
/** Advanced › Add .dylib: BariStore looks at the file at once; what it needs is looked for as the app is signed. */
function addLibrary() {
  const p = cur();
  pickFile(".dylib,application/octet-stream", async (file) => {
    if (file.size > 64 << 20) return toast(t("{0} is larger than 64 MB.", file.name), true);
    try {
      const r = await (await timed(T + "/api/library?name=" + encodeURIComponent(file.name), { method: "POST", body: file }, 60000)).json();
      if (!r.ok) return toast(r.message, true);
      p.opts.libraries = [...p.opts.libraries.filter((n) => libraryName(n) !== libraryName(r.library)), r.library];
      render();
    } catch (e) { toast("Sending failed.", true); }
  }, "file");
}
/** Photos or Files for an app's icon. The page makes it square (the middle of the picture), 512 px, on white
 *  (iOS shows an icon's see-through parts black), and BariStore keeps it; `done` gets {icon, url}. */
function pickIcon(done) {
  pickFile("image/*", async (file) => {
    try {
      const png = await squareIcon(file);
      const r = await (await timed(T + "/api/upload-icon", { method: "POST", body: png }, 60000)).json();
      if (r.ok) done(r); else toast(r.message, true);
    } catch (e) { toast("That picture cannot be used.", true); }
  }, "file");
}
function squareIcon(file) {
  return new Promise((resolve, reject) => {
    const img = new Image(), url = URL.createObjectURL(file);
    img.onload = () => {
      const side = Math.min(img.naturalWidth, img.naturalHeight), canvas = document.createElement("canvas");
      canvas.width = canvas.height = 512;
      const g = canvas.getContext("2d");
      g.fillStyle = "#fff"; g.fillRect(0, 0, 512, 512);
      g.drawImage(img, (img.naturalWidth - side) / 2, (img.naturalHeight - side) / 2, side, side, 0, 0, 512, 512);
      URL.revokeObjectURL(url);
      canvas.toBlob((b) => b ? resolve(b) : reject(new Error("no PNG")), "image/png");
    };
    img.onerror = () => { URL.revokeObjectURL(url); reject(new Error("not a picture")); };
    img.src = url;
  });
}
/** Whether LiveContainer is on this device, whoever installed it (the device's app list, asked when BariStore
 *  connects and with the App IDs; BariStore's own list before that): Install to LiveContainer is offered then
 *  (`app`: not for LiveContainer itself). */
const isLc = (id) => String(id || "").toLowerCase().startsWith("com.kdt.livecontainer");
const isLcKind = (kind) => kind === "livecontainer" || kind === "livecontainer+sidestore";
/** LiveContainer is on the device (BariStore installed it, or the device's apps last seen have it). */
function lcOnDevice() {
  return (S.installed || []).some((i) => isLcKind(i.kind))
    || (S.device_apps || []).some((d) => isLc(d.bundle_id) || d.name === "LiveContainer");
}
// Not on LiveContainer's own pages, its copies' (com.kdt.LiveContainer2, 3) too.
function hasLiveContainer(app) { return !app?.versions?.some(v=>v.account) && !isLc(app?.bundle_id) && lcOnDevice(); }
/** The install button: Update or Install again when the new build goes over an installed one. */
function installLabel(app, version, opts) {
  if (hasLiveContainer(app)) return t("Install on device");
  const c = idChoice(app, opts);
  if (!c?.replace || c.gone) return t("Install");
  const copy = (S.installed || []).find((i) => i.bundle_id === c.id);
  return copy && version && copy.version !== version ? t("Update") : t("Install again");
}
/** A version's name: its track as its source names it ("Nightly", in every language), "Stable" beside tracks,
 *  else its source. */
function channelName(a, x) {
  if (x.channel) return x.channel[0].toUpperCase() + x.channel.slice(1);
  return a.versions.some((v) => v.source_url === x.source_url && v.channel) ? t("Stable") : x.source;
}
/** A version as it shows beside its track's name: "nightly 2026-12-05" of Nightly is "2026-12-05" (it said "Nightly
 *  nightly 2026-12-05"). */
function versionOf(a, x) {
  const name = channelName(a, x).toLowerCase(), v = String(x.version || "");
  return v.toLowerCase().startsWith(name + " ") ? v.slice(name.length + 1) : v;
}
/** The device's iOS is older than a version asks for. */
function tooOld(minOs) {
  const have = String(S.ios || "").split(".").map(Number), want = String(minOs || "").split(".").map(Number);
  if (!S.ios || !minOs || !want[0]) return false;
  for (let i = 0; i < 3; i++) { if ((have[i] || 0) !== (want[i] || 0)) return (have[i] || 0) < (want[i] || 0); }
  return false;
}
/** The head of an install page: a big icon; beside it the name, Install and, small under it, Install to
 *  LiveContainer with LiveContainer's icon (owner, 1.4.0-alpha.2: the two buttons were out of proportion). */
function installHead(app, p, { title, sub, version, lc }) {
  const label = installLabel(app, version, p.opts), tv = forTv(app, p);
  const lcApp = catalogApp("com.kdt.livecontainer");
  const lcLink = hasLiveContainer(app), targets = [...moduleTargets(app), ...appDevices(app)];
  if (tv) return `<div class="dhead ins solo" id="dhead">${iconHtml(app, "i140")}<div class="col"><h1 dir="auto">${esc(title)}</h1>
      <div class="subrow"><span class="sub ell" dir="auto">${esc(sub)}</span></div>
      <div class="acts"><button class="btn dl" onclick="installOnTv()">${ic("dl")}<span class="ell">${t("Install on Apple TV")}</span></button></div></div></div>`;
  return `<div class="dhead ins${lcLink || targets.length ? "" : " solo"}" id="dhead">${iconHtml(app, "i140")}<div class="col"><h1 dir="auto">${esc(title)}</h1>
      <div class="subrow"><span class="sub ell" dir="auto">${esc(sub)}</span></div>
      <div class="acts"><button class="btn dl" onclick="${p.kind === "app" ? "install()" : "installLocal()"}">${ic("dl")}<span class="ell">${label}</span></button>
        ${targets.length ? moduleInstallButton(targets, lcLink) : lcLink ? `<button class="lclink" onclick="${lc}">${lcApp ? iconHtml(lcApp, "i20") : ic("box")}<span class="ell">${t("Install to LiveContainer")}</span></button>` : ""}
      </div></div></div>`;
}
/** An app a module offers for Apple TV: it goes to one, never here. */
const forTv = (app, p) => app.versions?.[p.v]?.platform === "tv";
/** The bar's middle once the head is scrolled away: the icon and Install. */
function installBar(app, p, version) {
  if (forTv(app, p)) return navBar(iconHtml(app, "i30"), `<button class="get fill late" onclick="installOnTv()">${t("Install")}</button>`);
  return navBar(`${iconHtml(app, "i30")}`, `<button class="get fill late" onclick="${p.kind === "app" ? "install()" : "installLocal()"}">${installLabel(app, version, p.opts)}</button>`);
}
/** The screenshots shown on the page, and in the viewer in the same order. */
const appShots = (a) => (a.screenshots || []).map((u) => shotUrl(u, 1100)).filter((u) => !picFailed(u));
/** One of an app page's facts: what it is, its value. */
function showVersion(value, installed) {
  inform({ title: t("Version"), html: `<div class="full-version">${installed ? `<div class="muted small">${t("Installed {0}", ver(installed))}</div>` : ""}${ver(value)}</div>` });
}
function versionFact(value, installed = "") {
  return `<button data-version="${esc(value)}" data-installed="${esc(installed)}" onclick="showVersion(this.dataset.version,this.dataset.installed)">
    <span class="k">${t("Version")}${ic("right", "chev")}</span><span class="v" dir="ltr">${esc(value)}</span></button>`;
}
const factBox = (k, val) => `<div><div class="k">${k}</div><div class="v" dir="auto">${esc(val)}</div></div>`;
VIEWS.app = (p) => {
  let a = appOf(p.key);
  if (!a) return navBar() + `<div class="empty" style="padding-top:20vh">${S.refreshing || C.rev == null || !mods.rev && String(p.key).startsWith("module:") ? t("Loading sources…") : t("This app is no longer in your sources.")}</div>`;
  if (!p.opts) OPEN.app(p);
  if (p.offer && a.versions[p.v]?.offer !== p.offer) p.v = a.versions.findIndex((v) => v.offer === p.offer);
  const v = a.versions[p.v], info = p.info;
  if (!v || !p.offer) return pageHtml(a.name, `<div class="notice">${t("This version is no longer offered.")}</div>` + versionRows(a, p));
  a = asShown(a, p.v);
  const shots = appShots(a);
  const ext = info?.state === "ok" ? (info.extensions ? String(info.extensions) : t("None")) : info?.state === "loading" ? "…" : "—";
  const desc = plain(tr(a.description || "")), notes = plain(v?.notes, v?.version);
  return installBar(a, p, v?.version) + installHead(a, p, { title: v?.app_name || a.name, sub: a.developer || shortText(a), version: v?.version, lc: "installToLc()" })
    + (v?.warning ? `<div class="notice">${esc(tr(v.warning))}</div>` : "")
    + (tooOld(v?.min_os) ? `<div class="notice bad">${t("This version needs iOS {0}; this device has {1}.", esc(v.min_os), esc(S.ios))}</div>` : "")
    + `<div class="facts">${versionFact(v.version || "—", installedOf(idChoice(a, p.opts)?.id)?.version)}${factBox(t("Size"), v?.size ? Math.round(v.size / 1e6) + " MB" : "—")}
      ${factBox(t("Extensions"), ext)}${factBox(a.module?t("Module"):t("Source"), v?.source || "")}</div>`
    + (a.versions.length > 1 ? versionPicker(a, p, v) : "")
    + (shots.length ? `<div class="shots">${shots.map((u, i) => `<button class="pic${shownPics.has(u) ? "" : " loading"}" aria-label="${t("Screenshots")}" onclick="openViewer(${i})">${pic(u, true)}</button>`).join("")}</div>` : "")
    + (desc ? `<div class="desc${p.more ? " open" : ""}"><p dir="auto">${esc(desc.slice(0, 20000))}</p>
      ${!p.more && (desc.length > 150 || desc.includes("\n")) ? `<button class="morebtn" onclick="expandText(this,'more')">${t("more")}</button>` : ""}</div>` : "")
    + (notes ? `<div class="desc${p.notes ? " open" : ""}" style="padding-top:22px"><h3>${t("What's New")}<small>${ver(String(v.date || "").slice(0, 10) || v.version || "")}</small></h3>
      <p dir="auto">${esc(notes.slice(0, 20000))}</p>
      ${!p.notes && (notes.length > 150 || notes.includes("\n")) ? `<button class="morebtn" onclick="expandText(this,'notes')">${t("more")}</button>` : ""}</div>` : "")
    + advanced(a, p);
};
/** What the install sends: the App ID choice (a custom one as typed), "Extensions too" only when it is
 *  allowed; null (and a word why) when the custom App ID is not one. */
function installOpts(app, p) {
  const o = p.opts, c = idChoice(app, o);
  if (c?.custom && !customId(o.custom_id) && !asSigned(installSelection(p))) {
    if (!p.adv) { p.adv = true; render(); }
    toast("Type a custom App ID such as com.example.app.", true);
    return null;
  }
  return { rename: o.rename || "", processors: installSelection(p), remove_extensions: o.remove_extensions, increased_memory: o.increased_memory, icon: o.icon, libraries: o.libraries,
           main_profile: !!o.main_profile && !o.remove_extensions, watch_app: !!o.watch_app && !o.remove_extensions, keep_id: !!o.keep_id,
           reuse_id: c?.custom ? "" : c?.id || "", custom_id: c?.custom ? o.custom_id.trim() : "",
           reuse_extensions: !!(o.reuse_extensions && extensionsToo(c, p)?.ok) };
}
function install() {
  const p = cur(), a = pageApp(p), o = a && installOpts(a, p);
  if (!o) return;
  const { offer, v: version } = p;
  reviewInstall(a, o, async (signer) => {
    haptic();
    const r = await act("install", { key: a.key, version, offer, name: a.name, signer, ...o });
    if (!r.ok) toast(r.message, true);
  });
}
/** With more than one way to sign (the Apple ID, enterprise certificates), Install asks which each time (owner,
 *  1.4.0, issue 41): the Apple ID first, with what it has left (App IDs, ones to reuse, apps on this device), then
 *  each certificate. One way: no question. */
function chooseSigner(app, then) {
  const all = signers();
  if (all.length < 2) return then(all[0] || "");
  loadAppIds(true);
  ask({ title: "Sign with", picks: all.map((s) => () => then(s)), html: () => signerRows(app) });
}
function signerRows(app) {
  const ids = S.app_ids, onDevice = (S.installed || []).filter((i) => !i.signer).length;
  const chosen = idChoice(app, cur().opts || {}), copy = chosen?.replace && (S.installed || []).find((i) => i.bundle_id === chosen.id);
  const by = copy && signedBy(copy);
  const fact = (text, low) => `<span${low ? ' class="low"' : ""}>${esc(text)}</span>`;
  const apple = !S.setup.signed_in ? "" : `<button class="signer" onclick="picked(0)">${sq("person", COLOURS.brand)}<div class="grow">
      <div class="b ell">${t("Apple ID")}</div><div class="muted small ell">${esc(by ? by.email : S.setup.email)}</div>
      <div class="facts2">${by && !by.used ? "" : ids ? (ids.free ? fact(t("{0} of {1} App IDs left", ids.left, ids.max), !ids.left) : "")
        + fact(plural(idChoices(app).filter((c) => c.reused).length, "free App ID")) : fact(t("Loading your App IDs…"))}
        ${fact(freeTeam() ? t("{0} of 3 apps", onDevice) : plural(onDevice, "app"), freeTeam() && onDevice >= 3)}</div></div></button>`;
  const first = S.setup.signed_in ? 1 : 0;
  const certs = S.setup.enterprise.map((c, n) => {
    const apps = (S.installed || []).filter((i) => i.signer === c.serial).length;
    return `<button class="signer" onclick="picked(${n + first})">${sq("cert", COLOURS.purple)}<div class="grow">
      <div class="b ell" dir="auto">${esc(c.team_name)}</div><div class="muted small ell" dir="auto">${esc(c.name)}</div>
      <div class="facts2">${fact(t("until {0}", dateText(c.expires, true)), c.expires * 1000 - Date.now() < 7 * 86400000)}${fact(plural(apps, "app"))}</div></div></button>`;
  }).join("");
  return `<div class="signers">${apple}${certs ? `<div class="lab">${t("Certificates")}</div>${certs}` : ""}</div>`;
}
/** LiveContainer keeps the app in its own container: no App ID, no signing here. An app from one of your sources
 *  goes through LiveContainer's Sources (the source is given to it first when it does not list it). */
function installToLc() {
  const p = cur(), a = pageApp(p);
  if (!a) return;
  const { offer, v: version } = p;
  reviewShared(a, (more) => {
    const args = { key: a.key, version, offer, name: a.name, ...more };
    if (more.processors) actWithPip("lc", "lc_install", args); else actShown("lc_install", args);
  });
}

// ---------------------------------------------------------------- add IPA
/** Add IPA (feature 8): a file from Files, or an address BariStore downloads (a link's `ipa` too); either way the
 *  app's page shows it, its name, icon, version and size, before anything is installed. */
VIEWS.addipa = (p) => pageHtml(t("Add IPA"), `<div class="card ics">${navRow("pickIpa()", sq("folder", COLOURS.blue), t("Choose a file"))}</div>
    ${lab(t("From a link"))}<div class="card addsrc"><input class="field" id="ipaurl" type="url" dir="ltr" autocapitalize="none" spellcheck="false"
      placeholder="https://example.org/app.ipa" value="${esc(p.url || "")}" oninput="cur().url = this.value"
      onkeydown="if(event.key==='Enter')fetchIpa(this.value)">
      <button class="get fill" onclick="fetchIpa($('#ipaurl').value)">${t("Download")}</button></div>
    ${foot(t("BariStore downloads it and shows the app before anything is installed."))}`);
/** The download is a task: its square shows how far it is and has Cancel; once done, the app's page opens. */
async function fetchIpa(url) {
  url = (url || "").trim();
  if (!url) return;
  haptic();
  const r = await act("ipa_fetch", { url });
  if (!r.ok) toast(r.message, true);
  poll();
}
function ipaFromLink(url) {
  linkTo("featured", [{ kind: "addipa", url }]);
  fetchIpa(url);
}
let addedShown = 0;
function checkAdded() {
  const task = S?.task, a = S?.added;
  if (!task?.done || task.error || task.action !== "ipa_fetch" || !a || a.id === addedShown) return;
  addedShown = a.id;
  act("dismiss");
  push({ kind: "local", ipa: a });
}
/** Files' picker. Its input stays in the page until it answers: iOS can drop a detached one, and its change
 *  event with it, while it copies a big file out of Files. The square says what is going on meanwhile. */
function pickIpa() {
  let input = null;
  const waiting = () => adding?.kind === "picking" && adding.input === input;
  input = pickFile(".ipa,application/octet-stream", (file) => { if (waiting()) uploadIpa(file); }, "file");
  input.addEventListener("change", () => { if (!input.files[0] && waiting()) { adding = null; renderOverlay(); } });
  input.addEventListener("cancel", () => { if (waiting()) { adding = null; renderOverlay(); } });
  adding = { kind: "picking", input };
  renderOverlay();
}
/** Sends the file to BariStore, which keeps it on disk and reads the app inside. */
function uploadIpa(file) {
  if(file.size >= 512 * 1024 * 1024) return uploadParts(file);
  const xhr = new XMLHttpRequest();
  adding = { kind: "upload", name: file.name, size: file.size, sent: 0, reading: false, started: Date.now(), xhr };
  renderOverlay();
  const mine = () => adding?.xhr === xhr;
  xhr.upload.onprogress = (e) => { if (mine()) { adding.sent = e.loaded; renderOverlay(); } };
  xhr.upload.onload = () => { if (mine()) { adding.reading = true; renderOverlay(); } };
  xhr.onload = () => {
    if (!mine()) return;
    adding = null;
    renderOverlay();
    let r = {};
    try { r = JSON.parse(xhr.responseText); } catch (e) { r = { ok: false, message: "BariStore did not answer." }; }
    if (!r.ok) { toast(r.message, true); return; }
    push({ kind: "local", ipa: r });
  };
  xhr.onerror = () => { if (mine()) { adding = null; renderOverlay(); toast("Sending failed.", true); } };
  xhr.open("POST", T + "/api/upload");
  xhr.send(file);
}
async function uploadParts(file) {
  const id = [...crypto.getRandomValues(new Uint8Array(16))].map(v=>v.toString(16).padStart(2,"0")).join("");
  const base = T + "/api/part?id=" + id, ctl = new AbortController();
  const a = adding = {kind:"upload", name:file.name, size:file.size, sent:0, reading:false, started:Date.now(), xhr:ctl};
  renderOverlay();
  try {
    let r;
    while (a.sent < file.size) {
      const end = Math.min(a.sent+16*1024*1024,file.size);
      const response = await fetch(base+"&total="+file.size+"&offset="+a.sent,
        {method:"POST",body:file.slice(a.sent,end),signal:ctl.signal});
      r = await response.json();
      if (!r.ok || (end<file.size && r.next!==end)) throw Error(r.message || t("Sending failed."));
      if (adding!==a) throw Error();
      a.sent=end; renderOverlay();
    }
    if (!r.path) throw Error(t("Sending failed."));
    adding=null; renderOverlay(); push({kind:"local",ipa:r});
  } catch(e) {
    fetch(base+"&cancel=1",{method:"POST",body:""}).catch(()=>{});
    if(adding===a){adding=null;renderOverlay();toast(e.message||t("Sending failed."),true);}
  }
}
function cancelUpload() { const xhr = adding?.xhr; adding = null; renderOverlay(); xhr?.abort(); }
OPEN.local = (p) => {
  p.opts = freshOpts();
  p.info = { state: "ok", ...p.ipa.info };
  copyDefaults(p.ipa, p);
  loadAppIds(true);
};
VIEWS.local = (p) => {
  const ipa = p.ipa, app = { name: ipa.name, icon_url: ipa.icon_url, bundle_id: ipa.bundle_id };
  const info = p.info;
  return installBar(app, p, ipa.version) + installHead({ ...ipa, ...app }, p, { title: ipa.name, sub: ipa.bundle_id, version: ipa.version, lc: "installLocalToLc()" })
    + `<div class="facts">${versionFact(ipa.version || "—")}${factBox(t("Size"), Math.round(ipa.size / 1e6) + " MB")}
      ${factBox(t("Extensions"), info?.extensions ? String(info.extensions) : t("None"))}</div>`
    + advanced(ipa, p);
};
function installLocal() {
  const p = cur(), ipa = p.ipa, o = installOpts(ipa, p);
  if (!o) return;
  reviewInstall(ipa, o, async (signer) => {
    haptic();
    taskIpa = { name: ipa.name, icon_url: ipa.icon_url, action: "install_local" };
    const r = await act("install_local", { path: ipa.path, name: ipa.name, url: ipa.url || "", signer, ...o });
    if (!r.ok) toast(r.message, true);
  });
}
/** BariStore hands the IPA to LiveContainer from its own address and waits until it has it all. */
function installLocalToLc() {
  const ipa = cur().ipa;
  reviewShared(ipa, (more) => {
    taskIpa = { name: ipa.name, icon_url: ipa.icon_url, action: "lc_install_local" };
    actWithPip("lc", "lc_install_local", { path: ipa.path, name: ipa.name, ...more });
  });
}

// ---------------------------------------------------------------- news
/** News: what the sources post (AltStore's and SideStore's News), newest first; BariStore's own source too (owner,
 *  1.4.3: BariStore's announcements). Opened from Featured's top (owner, 1.4.0-alpha.2: off the tab bar). A source chosen at the
 *  top shows its own. What was seen is kept on the device: a dot on Featured's button says there is news not seen
 *  yet. */
let newsFilter = "";
const seenNews = new Set((() => { try { return JSON.parse(localStorage.getItem("seen-news") || "[]"); } catch (e) { return []; } })());
/** A story in the page's language, where its source gives it so (BariStore's does). */
function told(n) {
  const l = n?.localized?.[LANG_CODE];
  return l?.title ? { ...n, title: l.title, caption: l.caption || n.caption } : n;
}
/** The news of the sources whose news is on (a source's news turned off keeps the source and its apps). */
function shownNews() {
  const off = new Set(S?.settings?.news_off || []);
  return (C.news || []).filter((n) => !off.has(n.source_url)).map(told);
}
const unseenNews = () => shownNews().some((n) => !seenNews.has(n.id + "|" + n.source_url));
function markNewsSeen() {
  if (!unseenNews()) return;
  for (const n of shownNews()) seenNews.add(n.id + "|" + n.source_url);
  try { localStorage.setItem("seen-news", JSON.stringify([...seenNews].slice(-600))); } catch (e) {}
}
const newsDate = (d) => { const ms = Date.parse(d); return ms ? dateText(ms / 1000, new Date(ms).getFullYear() !== new Date().getFullYear()) : ""; };
const newsTint = (n) => /^[0-9a-f]{6}$/i.test(n.tint || "") ? "#" + n.tint : "#5B6478";
/** The apps a news item is about (their bundle identifiers: an AltSource's appID, and more in BariStore's), those in
 *  the catalog. (`app`: news kept by 1.4.3-alpha.1.) */
let appsSeen = null, appsById = new Map();
function newsApps(n) {
  if (appsSeen !== C.apps) {
    appsSeen = C.apps;
    appsById = new Map();
    for (const a of C.apps) if (!appsById.has(a.bundle_id)) appsById.set(a.bundle_id, a);
  }
  return (n.apps || []).map((id) => appsById.get(id)).filter(Boolean).map((a) => asShown(a));
}
/** A news item's picture; its app's icon is not one (sources often give it): the row shows that icon anyway. */
const newsPic = (n) => n.image && !newsApps(n).some((a) => (a.icon || a.icon_url) === n.image) ? n.image : "";
function newsSource(n) {
  return `<div class="srcl"><i style="background:${newsTint(n)}"></i><span class="ell" dir="auto">${esc(n.source)}</span>${n.date ? `<span>· ${esc(newsDate(n.date))}</span>` : ""}</div>`;
}
/** A news item opens its own page here (owner, 1.4.0-alpha.2: it opened its link, which was often another page or
 *  none that worked, or its app's page): its picture, all of its text, its app, and its link to open in Safari. */
function openNews(i) {
  const n = newsList()[i];
  if (n) push({ kind: "story", id: n.id, src: n.source_url });
}
const storyOf = (p) => told((C.news || []).find((n) => n.id === p.id && n.source_url === p.src));
/** A link worth offering: http(s) to a named host. */
function storyLink(n) {
  try {
    const u = new URL(n.url);
    return /^https?:$/.test(u.protocol) && u.hostname.includes(".") ? u : null;
  } catch (e) { return null; }
}
VIEWS.story = (p) => {
  const n = storyOf(p);
  if (!n) return navBar() + `<div class="empty" style="padding-top:20vh">${S.refreshing ? t("Loading sources…") : t("This story is no longer in your sources.")}</div>`;
  const apps = newsApps(n), link = storyLink(n), picture = newsPic(n);
  return navBar(`<span class="ell" dir="auto">${esc(n.title)}</span>`)
    + `<article class="story">${picture ? `<div class="pic loading">${pic(shotUrl(picture, 1100), true)}</div>` : ""}
      ${newsSource(n)}<h1 dir="auto">${esc(n.title)}</h1>${n.caption ? `<p dir="auto">${esc(plain(n.caption))}</p>` : ""}</article>`
    + (apps.length ? `<div class="card" style="margin-top:18px">${apps.map((app) => `<button class="lock" data-key="${esc(app.key)}" onclick="openApp(this.dataset.key)">${iconHtml(app, "i44")}
        <div class="grow"><div class="nm ell" dir="auto">${esc(app.name)}</div><div class="ds ell" dir="auto">${esc(app.developer || shortText(app))}</div></div>
        ${appMark(app)}</button>`).join("")}</div>` : "")
    + (link ? `<div class="btns"><button class="btn sec" onclick="openStoryLink()">${ic("share")}<span class="ell">${t("Open in Safari")}</span></button>
        <div class="foot center" style="padding:0" dir="ltr">${esc(link.hostname.replace(/^www\./, ""))}</div></div>` : "");
};
function openStoryLink() {
  const link = storyLink(storyOf(cur()) || {});
  if (link) openOut(link.href);
}
function newsList() { return shownNews().filter((n) => !newsFilter || n.source_url === newsFilter); }
OPEN.news = (p) => {
  newsFilter = "";
  const first = shownNews()[0];
  const key = first && first.id + "|" + first.source_url;
  p.feature = key && !seenNews.has(key) ? key : null;
  markNewsSeen();
};
VIEWS.news = (p) => {
  const all = shownNews(), list = newsList();
  const sources = [...new Map(all.map((n) => [n.source_url, n.source])).entries()];
  const head = pageHtml(t("News"), "", `<button class="circ" onclick="push({kind:'newssources'})" aria-label="${t("News sources")}">${ic("layers")}</button>`);
  if (!all.length) {
    if (moduleNews()) return head + moduleNews();
    return head + `<div class="empty" style="padding-top:16vh">${S.refreshing ? t("Loading sources…") : (C.news || []).length
      ? t("News is off for every source that posts it.") : t("No news yet. Sources that post news show it here.")}</div>`;
  }
  const chips = sources.length > 1 ? `<div class="chiprow"><button class="${newsFilter ? "" : "on"}" onclick="newsFilter='';cur().shown=BATCH;render()">${t("All")}</button>
    ${sources.map(([url, name]) => `<button class="${newsFilter === url ? "on" : ""}" data-url="${esc(url)}" onclick="newsFilter=this.dataset.url;cur().shown=BATCH;render()" dir="auto">${esc(name)}</button>`).join("")}</div>` : "";
  // The newest story, large when it has a picture (owner, 1.4.3: the first one with a picture, an old one, stood large
  // over the newer ones).
  const first = list.length && p.feature === list[0].id + "|" + list[0].source_url && newsPic(list[0]) ? 0 : -1;
  const card = first < 0 ? "" : (() => {
    const n = list[first];
    return `<button class="ncard" onclick="openNews(${first})"><div class="pic loading">${pic(shotUrl(newsPic(n), 1100), true)}</div>
      <div class="body">${newsSource(n)}<h3 dir="auto">${esc(n.title)}</h3>${n.caption ? `<p dir="auto">${esc(plain(n.caption))}</p>` : ""}</div></button>`;
  })();
  const rows = list.map((n, i) => ({ n, i })).filter(({ i }) => i !== first);
  return head + moduleNews() + chips + card + (rows.length ? `<div class="card">${batched(rows, p, ({ n, i }) => {
    const app = newsApps(n)[0];
    // Its picture over its colour and its app's icon (or a page), which show when the picture fails.
    const th = `<div class="th" style="background:${newsTint(n)}">${app ? iconHtml(app, "i44") : ic("news")}${newsPic(n) ? pic(iconUrl(newsPic(n))) : ""}</div>`;
    return `<button class="nrow" onclick="openNews(${i})">${th}<div class="grow">${newsSource(n)}<h4 dir="auto">${esc(n.title)}</h4>
      ${n.caption ? `<p dir="auto">${esc(plain(n.caption))}</p>` : ""}</div></button>`;
  })}</div>` : "");
};
/** News › its sources: each source that posts news, with a switch for its news; the sources themselves are the
 *  store's (Featured's), added and removed there. */
VIEWS.newssources = () => {
  const by = new Map();
  for (const n of C.news || []) {
    const c = by.get(n.source_url) || { name: n.source, tint: newsTint(n), count: 0 };
    c.count++;
    by.set(n.source_url, c);
  }
  const off = new Set(S.settings.news_off || []);
  const rows = [...by].map(([url, c]) => `<div class="li">${sq("news", c.tint)}
      <div class="grow"><div class="ell" dir="auto">${esc(c.name)}</div><div class="muted small">${plural(c.count, "story", "stories")}</div></div>
      <label class="switch"><input type="checkbox" switch data-url="${esc(url)}" ${off.has(url) ? "" : "checked"}
        onchange="newsOn(this.dataset.url, this.checked)"><span></span></label></div>`).join("");
  return pageHtml(t("News sources"), `<p class="foot" style="padding-top:0">${t("A source turned off here stays in the store with its apps; only its news is hidden.")}</p>
    <div class="card ics">${rows || `<div class="empty">${S.refreshing ? t("Loading sources…") : t("No source posts news.")}</div>`}</div>
    <div class="card ics">${navRow("push({kind:'sources'})", sq("layers", COLOURS.yellow), t("Sources"), String(C.sources.filter((s) => !s.off).length))}</div>`);
};
function newsOn(url, on) {
  const off = (S.settings.news_off || []).filter((u) => u !== url);
  if (!on) off.push(url);
  if (newsFilter === url) newsFilter = "";
  saveSettings({ news_off: off });
}
