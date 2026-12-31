"use strict";
/** Options › Sources: the user's AltSources (searched by name or address, dragged by their handle into the order
 *  shown, swiped to turn one off or remove it), those turned off, those BariStore suggests, one added by its
 *  address, many imported at once and all exported as a list. */
const srcHost = (url) => url.replace(/^https?:\/\//, "");
/** No source's address could be found (issue 60, the owner's S26): a-Shell is not on the internet; one warning
 *  says so instead of each source's error. */
const offlineText = () => t("a-Shell cannot reach the internet. Check Wi-Fi and the VPN.");
const offlineNow = () => !S?.refreshing && C.offline === true;
const srcHit = (s, q) => !q || s.name.toLowerCase().includes(q) || s.url.toLowerCase().includes(q);
/** A source's icon: BariStore's logo for its own; else the picture the source names, over the glyph tile that shows
 *  while it loads and stays when it fails or there is none. Greyed when turned off, marked when in error. */
function srcIcon(s) {
  if (s.own) return `<img class="sq" src="logo.png" alt="">`;
  const tile = sq("layers", s.off ? COLOURS.grey : s.error ? COLOURS.orange : COLOURS.indigo), img = iconUrl(s.icon);
  if (!img || picFailed(img)) return tile;
  return `<span class="sq srcpic${s.off ? " off" : ""}">${tile}${pic(img)}${!s.off && s.error ? `<span class="srcwarn">${ic("warn")}</span>` : ""}</span>`;
}
/** A source's row: its handle (to drag it) when `grip`, swiped toward its start for its buttons. */
function srcRow(s, grip) {
  const acts = s.off ? [["del", "Remove"]] : [["off", "Disable"], ["del", "Remove"]];
  return `<div class="swipe${openSwipe === s.url ? " open" : ""}" data-key="src:${esc(s.url)}" data-url="${esc(s.url)}" style="--aw:${acts.length * 88}px">
    <div class="rowacts">${acts.map(([k, label]) => `<button class="${k}" tabindex="-1" aria-label="${t(label)}" onclick="srcAct('${k}', this)"><span>${t(label)}</span></button>`).join("")}</div>
    <div class="li tap">${grip ? `<span class="grip" aria-label="${t("Move")}" onpointerdown="gripDown(event)" onclick="event.stopPropagation()">${ic("grip")}</span>` : ""}
      <button class="rowopen" onclick="push({kind:'source',url:this.closest('.swipe').dataset.url})">${srcIcon(s)}<div class="grow"><div class="ell" dir="auto">${esc(s.name)}</div>
      <div class="ell muted small">${esc(srcHost(s.url).split("/")[0])}</div>${s.error && !offlineNow() ? `<div class="note ell">${esc(tr(s.error))}</div>` : ""}</div>
      ${s.off ? "" : chev()}</button>${s.off ? `<button class="get" onclick="event.stopPropagation(); srcOn(this.closest('.swipe').dataset.url)" aria-label="${t("Enable")}">${ic("plus")}</button>` : ""}</div></div>`;
}
function srcList(p) {
  const q = (p.q || "").trim().toLowerCase();
  const on = C.sources.filter((s) => !s.off), off = C.sources.filter((s) => s.off);
  const onShown = on.filter((s) => srcHit(s, q)), offShown = off.filter((s) => srcHit(s, q));
  const grip = !q && on.length > 1;
  const suggested = (C.suggested || []).filter((s) => srcHit(s, q)).map((s) => `<div class="li" data-key="sug:${esc(s.url)}">${sq("plus", COLOURS.green)}<div class="grow"><div class="ell" dir="auto">${esc(s.name)}</div>
      <div class="ell muted small">${esc(srcHost(s.url).split("/")[0])}</div></div>
      <button class="get${p.adding === s.url ? " loading" : ""}" data-url="${esc(s.url)}" ${p.adding ? "disabled" : ""} onclick="addSource(this.dataset.url)">${p.adding === s.url ? "" : t("Add")}</button></div>`).join("");
  return `${offlineNow() ? `<div class="notice" style="margin-top:14px">${offlineText()}</div>` : ""}${lab(t("Your sources") + (on.length ? " · " + on.length : ""))}<div class="card ics${grip ? " grips" : ""}" id="srcon">${onShown.map((s) => srcRow(s, grip)).join("")
      || `<div class="empty">${q ? t("No sources match.") : t("No sources.")}</div>`}</div>
    ${moduleSourceRows(q)}
    ${offShown.length ? `${lab(t("Disabled sources") + " · " + off.length)}<div class="card ics">${offShown.map((s) => srcRow(s, false)).join("")}</div>
      ${foot(t("A disabled source stays here: it is not read and its apps are not shown. + enables it again."))}` : ""}
    ${suggested ? `${lab(t("Suggested"))}<div class="card ics">${suggested}</div>` : ""}`;
}
/** Why no source could be read, each reason once with the sources it is for. */
function srcErrors() {
  if (offlineNow()) return offlineText();
  const by = new Map();
  for (const s of C.sources) if (!s.off && s.error) by.set(s.error, [...(by.get(s.error) || []), s.name]);
  return [...by].map(([error, names]) => `${names.map(esc).join(", ")}: ${esc(tr(error))}`).join("<br>");
}
VIEWS.sources = (p) => pageHtml(t("Sources"), `
    ${C.sources.length + activeModules("featured").length > 1 ? `<label class="searchbox">${ic("search")}<input type="search" enterkeyhint="search" autocomplete="off" autocorrect="off" spellcheck="false"
      placeholder="${t("Search sources")}" value="${esc(p.q || "")}" oninput="cur().q = this.value; morph($('#srclist'), srcList(cur()))"></label>` : ""}
    <div class="duo"><button class="btn sec" onclick="push({kind:'srcimport'})">${ic("import")}<span>${t("Import")}</span></button>
      <button class="btn sec" onclick="exportSources()" ${C.sources.length ? "" : "disabled"}>${ic("share")}<span>${t("Export")}</span></button></div>
    ${lab(t("Add a source"))}<div class="card addsrc"><input class="field" id="srcurl" type="url" dir="ltr" autocapitalize="none" spellcheck="false"
      placeholder="https://example.com/apps.json" ${p.adding ? "disabled" : ""} onkeydown="if(event.key==='Enter')addSource(this.value)">
      <button class="get fill${p.adding && p.adding === p.typed ? " loading" : ""}" ${p.adding ? "disabled" : ""} onclick="addSource($('#srcurl').value)">${p.adding && p.adding === p.typed ? "" : t("Add")}</button></div>
    <div id="srclist">${srcList(p)}</div>`, refreshSources());
/** Every source read again (issue 171), in the bar of Sources and All apps; it turns while they are. */
const refreshSources = () => !C.sources.some((s) => !s.off) ? "" : `<button class="circ${S.refreshing ? " loading" : ""}" ${S.refreshing ? "disabled" : ""}
  onclick="actShown('catalog_refresh')" aria-label="${t("Refresh sources")}">${S.refreshing ? "" : ic("refresh")}</button>`;
/** Sources › a source: its apps alone, each as this source gives it (its name, its version), a batch at a time. */
function sourceApps(url) {
  return C.apps.flatMap((a) => {
    const i = a.versions.findIndex((v) => v.source_url === url);
    return i < 0 ? [] : [{ a, i, name: a.versions[i].app_name || a.name }];
  }).sort((x, y) => x.name.localeCompare(y.name));
}
function sourceRows(p) {
  const found = sourceApps(p.url).filter((x) => matches(x.a, p.q));
  return found.length ? `<div class="card">${batched(found, p, ({ a, i, name }) => lockup(a, { i, name,
      sub: [a.versions[i].version, asShown(a, i).developer].filter(Boolean).join(" · ") }))}</div>`
    : `<div class="empty">${S.refreshing ? t("Loading sources…") : p.q ? t("No apps match.") : t("No apps.")}</div>`;
}
async function moveSource(delta) {
  const urls = C.sources.map((s) => s.url);
  const from = urls.indexOf(cur().url);
  const active = C.sources.filter((s) => !s.off).map((s) => s.url);
  const to = urls.indexOf(active[active.indexOf(cur().url) + delta]);
  if (from < 0 || to < 0) return;
  [urls[from], urls[to]] = [urls[to], urls[from]];
  if ((await actShown("sources_order", { urls })).ok) await loadCatalog();
}
VIEWS.source = (p) => {
  const s = C.sources.find((x) => x.url === p.url);
  if (!s) return pageHtml(t("Sources"), `<div class="empty">${t("This source is no longer in your list.")}</div>`);
  const count = sourceApps(p.url).length;
  const turn = `<button class="li tap" data-url="${esc(s.url)}" onclick="${s.off ? "srcOn" : "srcOff"}(this.dataset.url)"><span class="grow t center">${s.off ? t("Enable") : t("Disable")}</span></button>`;
  const active = C.sources.filter((x) => !x.off), i = active.indexOf(s);
  return pageHtml(s.name, `<div class="foot address" dir="ltr">${esc(s.url)}</div>
    ${s.error && !s.off ? `<div class="notice">${esc(tr(s.error))}
      ${s.cached_at ? `<div>${t("Last saved")} · ${esc(new Date(s.cached_at * 1000).toLocaleString())}</div>` : ""}
      <button class="textbtn" onclick="actShown('catalog_refresh')" ${S.refreshing ? "disabled" : ""}>${t("Try again")}</button></div>` : ""}
    <div class="card source-actions">${turn}${i >= 0 && active.length > 1 ? `
      <button aria-label="${t("Move up")}" onclick="moveSource(-1)" ${i ? "" : "disabled"}>↑</button>
      <span class="small muted">${i + 1}/${active.length}</span>
      <button aria-label="${t("Move down")}" onclick="moveSource(1)" ${i + 1 < active.length ? "" : "disabled"}>↓</button>` : ""}</div>
    ${s.off ? `<div class="empty">${t("This source is disabled: it is not read and its apps are not shown.")}</div>` : `
    ${count > 8 ? `<label class="searchbox" style="margin-top:12px">${ic("search")}<input type="search" enterkeyhint="search" autocomplete="off" autocorrect="off" spellcheck="false"
      placeholder="${t("Search apps")}" value="${esc(p.q || "")}" oninput="const q = cur(); q.q = this.value; q.shown = BATCH; morph($('#srcapps'), sourceRows(q))"></label>` : ""}
    ${lab(plural(count, "app"))}<div id="srcapps">${sourceRows(p)}</div>`}
    <div class="card" style="margin-top:22px"><button class="li tap danger" data-url="${esc(s.url)}" data-name="${esc(s.name)}"
      onclick="removeSource(this.dataset.url, this.dataset.name)"><span class="grow t center">${t("Remove source")}</span></button></div>`);
};
/** Added once BariStore has read it (one that does not answer, or is no AltSource, is not: M2, E9). */
async function addSource(url) {
  url = (url || "").trim();
  const p = cur();
  if (!url || p.adding) return;
  p.adding = url;
  p.typed = $("#srcurl")?.value.trim() || "";
  render();
  const r = await act("source_add", { url });
  delete p.adding;
  delete p.typed;
  if (!r.ok) { render(); toast(r.message, true); return; }
  const field = $("#srcurl");
  if (field && field.value.trim() === url) field.value = "";
  await loadCatalog();
  toast(t("{0} added.", r.message));
}
function removeSource(url, name) {
  ask({ title: t("Remove {0}?", name), message: "Its apps leave Featured. Installed apps stay.", ok: "Remove", danger: true,
    run: async () => {
      const r = await act("source_remove", { url });
      if (!r.ok) { toast(r.message, true); return; }
      await loadCatalog();
      if (cur().kind === "source" && cur().url === url) goBack();
    } });
}
/** Turned off or on at once on the page, then as BariStore has it (one enabled is read, if it never was). */
async function srcTurn(url, off) {
  closeSwipe();
  const s = C.sources.find((x) => x.url === url);
  const before = s?.off;
  if (s) { s.off = off; render(); }
  const r = await act("source_off", { url, off });
  if (!r.ok) { if (s) s.off = before; render(); toast(r.message, true); }
  await loadCatalog();
}
const srcOff = (url) => srcTurn(url, true);
const srcOn = (url) => srcTurn(url, false);
function srcAct(kind, button) {
  const wrap = button.closest(".swipe"), s = C.sources.find((x) => x.url === wrap.dataset.url);
  if (!s) return;
  if (kind === "off") srcOff(s.url);
  else removeSource(s.url, s.name);
}
/** Every source's address, a line each (those turned off too): the share sheet, else copied. */
function exportSources() {
  const text = C.sources.map((s) => s.url).join("\n") + "\n";
  ask({ title: t("Export"), ok: t("Export"), html: `<pre class="preview" dir="ltr">${esc(text)}</pre>`,
    run: () => shareSources(text) });
}
async function shareSources(text) {
  if (navigator.share) {
    try { await navigator.share({ text }); return; } catch (e) { if (e.name === "AbortError") return; }
  }
  copyText(text);
}

// ---------------------------------------------------------------- import
/** A source's address as BariStore compares it (store.address): the same file under another spelling is the same
 *  source. */
function srcAddress(url) {
  let u = String(url).trim();
  const at = u.indexOf("://");
  if (at >= 0) u = u.slice(at + 3);
  let [host, ...rest] = u.split("/");
  host = host.toLowerCase().replace(/^www\./, "");
  let path = rest.join("/"), query = "";
  const qm = path.indexOf("?");
  if (qm >= 0) { query = path.slice(qm + 1); path = path.slice(0, qm); }
  let parts = path.split("/").filter(Boolean);
  if (host === "github.com" && parts.length > 3 && (parts[2] === "raw" || parts[2] === "blob")) {
    host = "raw.githubusercontent.com";
    parts = [...parts.slice(0, 2), ...parts.slice(3)];
    if (query === "raw=true") query = "";
  }
  if (host === "raw.githubusercontent.com" && parts.length > 2) {
    parts[0] = parts[0].toLowerCase(); parts[1] = parts[1].toLowerCase();
    if (parts[2] === "refs" && parts[3] === "heads") parts.splice(2, 2);
  }
  return host + "/" + parts.join("/") + (query ? "?" + query : "");
}
const IMPORT_MOST = 500;
/** The addresses in what was pasted or picked: each line's (a list of links, a page of them), or a JSON file's list
 *  (of addresses, or of objects with one: url, sourceURL, source) or its `sources`. What is no https:// address is
 *  invalid; one given twice, or under another spelling, counts once; one the list has already, as already there. */
function sourcesIn(text) {
  const found = [], invalid = [];
  const take = (u) => {
    u = String(u).trim();
    let ok = false;
    try { const x = new URL(u); ok = x.protocol === "https:" && x.hostname.includes(".") && !/\s/.test(u); } catch (e) {}
    (ok ? found : invalid).push(u);
  };
  let json;
  if (/^\s*[[{]/.test(text)) { try { json = JSON.parse(text); } catch (e) {} }
  if (json !== undefined) {
    const list = Array.isArray(json) ? json : Array.isArray(json?.sources) ? json.sources : null;
    for (const x of list || []) {
      const u = typeof x === "string" ? x : x && typeof x === "object" ? x.url || x.sourceURL || x.sourceUrl || x.source || "" : "";
      if (typeof u === "string" && u.trim()) take(u); else invalid.push(JSON.stringify(x).slice(0, 120));
    }
    if (!list) invalid.push(t("This file is no list of sources."));
  } else {
    for (const line of text.split(/\r?\n/)) {
      const l = line.trim();
      if (!l || l.startsWith("#")) continue;
      if (/^https?:\/\/[^\s"<>]+$/i.test(l) && !/[,;]https?:\/\//i.test(l)) { take(l); continue; }
      const urls = [...l.matchAll(/[a-z][a-z0-9+.-]*:\/\/[^\s"'<>]+/gi)];
      if (!urls.length) invalid.push(l);
      for (const m of urls) {
        const end = { "(": ")", "[": "]" }[l[m.index - 1]];
        let url = m[0];
        if (end && url.endsWith(end)) url = url.slice(0, -1);
        url.split(/[,;](?=https?:\/\/)/i).forEach(take);
      }
    }
  }
  const have = new Set(C.sources.flatMap((s) => [s.url, ...(s.also || [])].map(srcAddress)));
  const seen = new Set(), fresh = [], already = [];
  for (const u of found) {
    const a = srcAddress(u);
    if (seen.has(a)) continue;
    seen.add(a);
    (have.has(a) ? already : fresh).push(u);
  }
  return { fresh, already, invalid };
}
function importSummary(p) {
  const got = sourcesIn(p.text || "");
  const much = got.fresh.length > IMPORT_MOST;
  return `<div class="foot" id="impsum">${t("New: {0} · Already there: {1} · Invalid: {2}", got.fresh.length, got.already.length, got.invalid.length)}
      ${much ? `<div class="bad">${t("Up to {0} sources can be imported at a time.", IMPORT_MOST)}</div>` : ""}</div>
    ${got.fresh.length && !much ? `<pre class="preview" dir="ltr">${esc(got.fresh.join("\n"))}</pre>` : ""}
    <div class="btns"><button class="btn" id="impgo" ${!got.fresh.length || much || busyTask() ? "disabled" : ""} onclick="importSources()">${got.fresh.length > 1 ? t("Add {0}", plural(got.fresh.length, "source")) : t("Add")}</button></div>`;
}
const busyTask = () => !!S.task && !S.task.done;
/** What the import that this page started ended with (BariStore's `imported`), and what the page left out. */
function importDone(p) {
  const r = C.imported;
  if (!p.sent || !r || !(r.at >= p.sent - 2)) return "";
  const row = (label, n) => `<div class="li"><span class="grow t">${label}</span><span class="val">${n}</span></div>`;
  const list = (title, items) => items.length ? `${lab(title)}<div class="card">${items.map(([a, b]) => `<div class="li"><div class="grow">
      <div class="ell" dir="auto">${esc(a)}</div>${b ? `<div class="note">${esc(b)}</div>` : ""}</div></div>`).join("")}</div>` : "";
  return `${lab(t("Imported"))}<div class="card">${row(t("Added"), r.added.length)}${row(t("Already there"), r.already.length + (p.already || 0))}
      ${row(t("Not read"), r.failed.length)}${row(t("Invalid"), (p.invalid || []).length)}</div>
    ${list(t("Not read"), r.failed.map((f) => [srcHost(f.url), tr(f.why)]))}
    ${list(t("Invalid"), (p.invalid || []).map((x) => [x, ""]))}
    <div class="btns"><button class="btn" onclick="goBack()">${t("Done")}</button>
      <button class="btn sec" onclick="importAgain()">${t("Import more")}</button></div>`;
}
VIEWS.srcimport = (p) => {
  const done = importDone(p);
  return pageHtml(t("Import sources"), done || `<p class="foot" style="padding-top:0">${t("Paste addresses, one per line, or choose a TXT or JSON file. Up to {0} at a time. Each is read first: those that cannot be read are not added.", IMPORT_MOST)}</p>
    <div class="card"><textarea class="field" id="imptext" autocapitalize="none" autocorrect="off" spellcheck="false" dir="ltr"
      placeholder="https://example.com/apps.json" oninput="cur().text = this.value; morph($('#impbox'), importSummary(cur()))">${esc(p.text || "")}</textarea></div>
    <div class="btns"><button class="btn sec" onclick="importFile()">${ic("ipa")}<span>${t("Choose a file")}</span></button></div>
    <div id="impbox">${importSummary(p)}</div>`);
};
function importFile() {
  pickFile(".txt,.json,text/plain,application/json", (name, text) => {
    const p = cur();
    if (p.kind !== "srcimport") return;
    p.text = text;
    render();
  }, true);
}
/** E22: asked once ("Add 12 sources?"); BariStore reads them eight at a time, adds those it could read, and says
 *  which it could not, and why. */
function importSources() {
  const p = cur(), got = sourcesIn(p.text || "");
  if (!got.fresh.length || got.fresh.length > IMPORT_MOST) return;
  ask({ title: t("Add {0}?", plural(got.fresh.length, "source")), message: "Each is read first. Those that cannot be read are not added.", ok: "Add",
    run: async () => {
      p.sent = Date.now() / 1000;
      p.invalid = got.invalid;
      p.already = got.already.length;
      const r = await act("sources_import", { urls: got.fresh });
      if (!r.ok) { delete p.sent; toast(r.message, true); }
      render();
    } });
}
function importAgain() {
  const p = cur();
  for (const k of ["sent", "invalid", "already", "text"]) delete p[k];
  render();
}

// ---------------------------------------------------------------- moving a row
/** A source dragged by its handle: it follows the finger, the others make room, the page scrolls near its top and
 *  bottom; let go, the list keeps the new order (the order shown only: the catalog's is the order added). While one
 *  is dragged, the page is not drawn again (its rows would jump back). The handle tells by the first 6 px: up or
 *  down drags the row; sideways is the page's swipe (back) or the row's (its buttons), as anywhere on the page. */
let sorting = null, gripTouch = null;
function gripDown(e) {
  if (sorting || e.button > 0 || !e.isPrimary) return;
  e.preventDefault();
  gripTouch = { grip: e.currentTarget, id: e.pointerId, x0: e.clientX, y0: e.clientY };
}
function startSort(g, e) {
  gripTouch = null;
  closeSwipe();
  const grip = g.grip, wrap = grip.closest(".swipe"), list = wrap.parentNode, rows = [...list.querySelectorAll(":scope > .swipe")];
  const sc = wrap.closest(".sc"), layer = wrap.closest(".pg");
  sorting = { wrap, list, rows, sc, id: g.id, from: rows.indexOf(wrap), to: rows.indexOf(wrap), y0: g.y0, y: e.clientY,
    s0: sc.scrollTop, tops: rows.map((r) => r.offsetTop), mids: rows.map((r) => r.offsetTop + r.offsetHeight / 2), h: wrap.offsetHeight,
    bar: layer?.querySelector(".pbar")?.offsetHeight || 0, tabs: $("#tabs")?.hidden ? 0 : $("#tabs")?.offsetHeight || 0 };
  try { grip.setPointerCapture(g.id); } catch (err) {}
  list.classList.add("sorting");
  wrap.classList.add("lifted");
  haptic();
  sorting.frame = requestAnimationFrame(sortFrame);
}
function sortFrame() {
  const d = sorting;
  if (!d) return;
  const r = d.sc.getBoundingClientRect(), zone = 70, top = r.top + d.bar + zone, bottom = r.bottom - d.tabs - zone;
  const v = d.y < top ? -Math.min(1, (top - d.y) / zone) : d.y > bottom ? Math.min(1, (d.y - bottom) / zone) : 0;
  if (v) d.sc.scrollTop += v * 16;
  placeSort();
  d.frame = requestAnimationFrame(sortFrame);
}
function placeSort() {
  const d = sorting, last = d.rows.length - 1;
  const dy = Math.max(d.tops[0] - d.tops[d.from], Math.min(d.tops[last] + d.rows[last].offsetHeight - d.h - d.tops[d.from],
    d.y - d.y0 + d.sc.scrollTop - d.s0));
  const mid = d.mids[d.from] + dy;
  let to = d.from;
  d.rows.forEach((row, i) => {
    let shift = 0;
    if (i > d.from && mid > d.mids[i]) { shift = -d.h; to++; }
    else if (i < d.from && mid < d.mids[i]) { shift = d.h; to--; }
    if (i !== d.from) row.style.translate = shift ? `0 ${shift}px` : "";
  });
  d.wrap.style.translate = `0 ${dy}px`;
  d.to = to;
}
document.addEventListener("pointermove", (e) => {
  const g = gripTouch;
  if (g && e.pointerId === g.id) {
    const dx = Math.abs(e.clientX - g.x0), dy = Math.abs(e.clientY - g.y0);
    if (Math.max(dx, dy) < 6) return;
    if (dy > dx && !slide) startSort(g, e); else gripTouch = null;
    return;
  }
  if (!sorting || e.pointerId !== sorting.id) return;
  sorting.y = e.clientY;
}, { passive: true });
function sortEnd(e) {
  if (gripTouch?.id === e.pointerId) gripTouch = null;
  const d = sorting;
  if (!d || e.pointerId !== d.id) return;
  cancelAnimationFrame(d.frame);
  sorting = null;
  if (e.type === "pointercancel") d.to = d.from;
  const moved = d.to > d.from ? d.rows.slice(d.from + 1, d.to + 1) : d.rows.slice(d.to, d.from);
  const by = moved.reduce((n, r) => n + r.offsetHeight, 0) * (d.to > d.from ? 1 : -1);
  d.wrap.classList.add("drop");
  d.wrap.style.translate = `0 ${by}px`;
  d.rows.forEach((row, i) => { if (i !== d.from && !moved.includes(row)) row.style.translate = ""; });
  setTimeout(() => {
    d.list.classList.remove("sorting");
    d.wrap.classList.remove("lifted", "drop");
    d.rows.forEach((row) => { row.style.translate = ""; });
    if (d.to !== d.from) {
      const urls = d.rows.map((row) => row.dataset.url);
      urls.splice(d.to, 0, ...urls.splice(d.from, 1));
      const at = new Map(urls.map((u, i) => [u, i]));
      // Those turned off keep their place after them.
      C.sources = [...C.sources].sort((a, b) => (at.get(a.url) ?? urls.length) - (at.get(b.url) ?? urls.length));
      act("sources_order", { urls: C.sources.map((s) => s.url) }).then((r) => { if (!r.ok) { toast(r.message, true); loadCatalog(); } });
    }
    render();
  }, calm.matches ? 0 : 200);
}
document.addEventListener("pointerup", sortEnd);
document.addEventListener("pointercancel", sortEnd);

// ---------------------------------------------------------------- swiping a row
/** A row swiped toward its start stays open on its buttons (Disable, Remove; a disabled source has Remove);
 *  swiped most of the way, it asks to remove the source at once (owner, 1.4.0-alpha.4). A tap elsewhere, or on the
 *  open row, closes it. Swiped toward the back it is the page's swipe (back), as from the screen's edge. */
let openSwipe = null, rowSwipe = null;
function closeSwipe() {
  openSwipe = null;
  document.querySelectorAll(".swipe.open").forEach((w) => w.classList.remove("open"));
}
document.addEventListener("touchstart", (e) => {
  const row = e.target.closest?.(".swipe > .li");
  if (openSwipe && !e.target.closest?.(".swipe.open")) closeSwipe();
  const x = e.touches[0]?.clientX ?? 0;
  rowSwipe = row && e.touches.length === 1 && !sorting && (sign() > 0 ? x : innerWidth - x) >= EDGE
    ? { row, x0: x, y0: e.touches[0].clientY, x: 0, on: false, open: row.parentNode.classList.contains("open") } : null;
}, { passive: true });
document.addEventListener("touchmove", (e) => {
  const d = rowSwipe;
  if (!d || e.touches.length !== 1) return;
  if (sorting) { rowSwipe = null; return; }       // its handle took it up or down
  const dx = (e.touches[0].clientX - d.x0) * sign(), dy = e.touches[0].clientY - d.y0;
  if (!d.on) {
    if (Math.abs(dy) > 8 && Math.abs(dy) > Math.abs(dx)) { rowSwipe = null; return; }
    if (Math.abs(dx) < 8) return;
    if (dx > 0 && !d.open) { rowSwipe = null; return; }
    // From where it turned into a swipe: the row does not jump by the slop. Its sizes are read once: a read at
    // every move made the page lay itself out again.
    const wrap = d.row.parentNode;
    d.on = true;
    d.x0 = e.touches[0].clientX;
    d.w = d.row.offsetWidth;
    d.aw = parseFloat(wrap.style.getPropertyValue("--aw")) || 88;
    d.base = d.open ? -d.aw : 0;
    d.row.classList.remove("press");
    clearTimeout(wrap.settled);
    wrap.classList.remove("settle");
    wrap.classList.add("drag");
  }
  e.preventDefault();
  const x = Math.min(0, d.base + (e.touches[0].clientX - d.x0) * sign()), full = -x > d.w * 0.6;
  if (full !== d.full) { d.full = full; d.row.parentNode.classList.toggle("full", full); if (full) haptic(); }
  d.x = x;
  d.row.style.translate = `${sign() * x}px 0`;
}, { passive: false });
const endRowSwipe = () => {
  const d = rowSwipe;
  rowSwipe = null;
  if (!d?.on) return;
  const wrap = d.row.parentNode;
  wrap.classList.remove("drag", "full");
  wrap.classList.add("settle");
  wrap.settled = setTimeout(() => wrap.classList.remove("settle"), 350);
  d.row.style.translate = "";
  d.row.dataset.swiped = Date.now();
  if (d.full) { openSwipe = wrap.dataset.url; wrap.classList.add("open"); wrap.querySelector(".rowacts .del").click(); }
  else if (-d.x > 44) { openSwipe = wrap.dataset.url; wrap.classList.add("open"); }
  else if (wrap.classList.contains("open")) closeSwipe();
  if (heldRender) render();
};
document.addEventListener("touchend", endRowSwipe);
document.addEventListener("touchcancel", endRowSwipe);
document.addEventListener("click", (e) => {
  const row = e.target.closest?.(".swipe > .li");
  if (row && (row.parentNode.classList.contains("open") || Date.now() - (+row.dataset.swiped || 0) < 500)) {
    e.stopPropagation(); e.preventDefault(); closeSwipe();
  }
}, true);
