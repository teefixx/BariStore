"use strict";
// ---------------------------------------------------------------- BariStore's state
/** `boot` is BariStore's run this page knows; kept for the session with the tab, its pages, the exit screen and the
 *  last state (`nav`, `last`), so what is kept belongs to its run: a new run (BariStore quit and was started again at the
 *  same address) finds a page of the old one, drops them and starts at Featured's home, never at an exit screen. */
let rev = "", failures = 0, polling = false, boot = null;
try { boot = sessionStorage.getItem("boot"); } catch (e) {}
function dropKept() {
  closed = true;      // nothing is kept again, and the page going away tells BariStore nothing
  try { for (const k of ["nav", "last", "boot"]) sessionStorage.removeItem(k); } catch (e) {}
}
async function poll() {
  if (polling) return;
  polling = true;
  try {
    // Hidden (a Picture in Picture keeps the page asking): BariStore knows it is not in front (web.py, front).
    // BariStore answers only `rev` while nothing changed since.
    const s = await api("/api/state?rev=" + rev + (document.hidden ? "&hidden" : ""));
    if (failures) { failures = 0; stopped(false); }
    if (!s.setup) return;
    // A restarted server (after an update, or BariStore opened again after it quit): start the page over.
    if (boot && s.boot !== boot) { dropKept(); location.reload(); return; }
    boot = s.boot;
    try { sessionStorage.setItem("boot", boot); } catch (e) {}
    if (closed) return;
    rev = s.rev;
    for (const [k, v] of Object.entries(pendingSettings)) {
      if (JSON.stringify(s.settings?.[k]) === JSON.stringify(v)) delete pendingSettings[k]; else if (s.settings) s.settings[k] = v;
    }
    const wasSetup = S && needsSetup(), before = S;
    S = s;
    if (C.rev !== s.catalog_rev && !catalogAsk) loadCatalog();
    if (s.app_name) APP = s.app_name;
    const want = wantedLanguage();
    if (want !== LANG_CODE) await useLanguage(want);
    if (wasSetup && !needsSetup()) { stacks.setup = [{ kind: "setup" }]; motion = "tab"; }
    // Only what shows over the page changed (a task's step, its progress): that alone is drawn again (M15).
    if (booted && before && !motion && overOnly(before, s)) { renderOverlay(); if (exitOpen) drawExit(); return; }
    render();
  } catch (e) {
    // Starting again into a new build (after an update), making its listener again (after iOS took it), or gone.
    failures++;
    if (failures >= 2 && !closed) stopped(true);
  } finally { polling = false; pipFollow(); }
}
const OVER = new Set(["task", "question", "pairing_code", "pairing_waiting", "rev"]);
function overOnly(a, b) {
  return Object.keys(b).every((k) => OVER.has(k) || a[k] === b[k] || JSON.stringify(a[k]) === JSON.stringify(b[k]));
}
/** Over everything while BariStore does not answer; it goes once BariStore answers again (polling goes on). */
function stopped(on) {
  let el = $("#stopped");
  document.body.classList.toggle("down", on);
  if (!on) { if (el) el.remove(); return; }
  if (!el) { el = document.createElement("div"); el.id = "stopped"; el.className = "ov"; el.style.zIndex = 70; document.body.appendChild(el); }
  const long = failures > 15, updated = S?.updated;
  if (long) stopPip();
  const key = long ? "long" : updated ? "updated" : "short";
  if (el.dataset.key === key) return;
  el.dataset.key = key;
  el.innerHTML = `<div class="hud wide">${long ? `<span class="glyph">${ic("warn")}</span>`
      : taskRing({ progress: null }, 76, `<span class="glyph">${ic(updated ? "update" : "refresh")}</span>`)}
    <b>${long ? t("BariStore stopped") : updated ? t("Updated to {0}", esc(updated)) : t("Reconnecting…")}</b>
    <div class="msg">${long ? startAgain() : updated ? t("Starting the new build.") : t("One moment.")}</div>
    ${long ? `<div class="acts"><button class="btn" onclick="tryAgain()">${t("Try again")}</button></div>` : ""}</div>`;
}
/** The page keeps asking while BariStore does not answer (a new run answers at the same address): Try again only
 *  asks at once. A reload would show a blank page while nothing answers. */
function tryAgain() {
  failures = 2;
  stopped(true);
  poll();
}
/** The catalog, asked again whenever BariStore's changed (`catalog_rev`: a refresh, a source added, turned off,
 *  moved, an import); one ask at a time. */
let catalogAsk = null;
function loadCatalog() {
  if (!catalogAsk) {
    catalogAsk = (async () => {
      try { C = await api("/api/catalog", 15000); } catch (e) { return; } finally { catalogAsk = null; }
      if (booted) render();
    })();
  }
  return catalogAsk;
}
/** The bridge hides a-Shell's navigator bar again when SwiftUI showed it (the page's size changed with it). */
let bridgeTimer = 0;
function bridgeAgain() {
  if (!S?.bridge?.on || S.bridge.own) return;
  clearTimeout(bridgeTimer);
  bridgeTimer = setTimeout(() => act("bridge_bar"), 250);
}

// ---------------------------------------------------------------- the page comes
/** The last state, catalog and language, kept for the session as the page goes hidden or away: a-Shell loads
 *  the page again each time it comes back in front, and the screen is drawn as it was at once, from them, then
 *  brought up to date (M6). A catalog too big to keep is loaded instead. */
function keepLast() {
  if (!S || closed) return;
  const last = (c) => JSON.stringify({ S, C: c, lang: [LANG_CODE, LANG] });
  try { sessionStorage.setItem("last", last(C)); }
  catch (e) { try { sessionStorage.setItem("last", last(null)); } catch (e2) {} }
}
function readLast() {
  try {
    const last = JSON.parse(sessionStorage.getItem("last") || "null");
    return last && last.S && last.S.setup && last.S.settings ? last : null;
  } catch (e) { return null; }
}
/** The same each time the page comes, the first time and after every reload of a-Shell's (the one protection):
 *  the screen as it was (the tab, its pages and their scroll, the exit screen if it was open) from what was kept,
 *  else once BariStore's state and catalog are here (index.html paints the background first: nothing white
 *  shows). Coming back in front, the page tells BariStore (`front`: a window that shows it, a link opened
 *  meanwhile, the catalog when it is old). */
(async () => {
  restoreNav();
  const last = readLast();
  if (last) {
    S = last.S;
    if (last.C) C = last.C;
    if (Array.isArray(last.lang) && last.lang[0] !== "en") applyLanguage(last.lang[0], last.lang[1] || {});
  }
  const asked = poll(), fresh = Promise.all([asked, loadCatalog()]);
  if (!last || !last.C) await fresh;
  // What was kept may be of another run: BariStore's first answer says so (a moment's wait; else it is drawn).
  else if (boot) await Promise.race([asked, new Promise((ok) => setTimeout(ok, 300))]);
  if (closed) return;
  await makeEntries();
  reopenPages();
  booted = true;
  render();
  restoreScroll();
  if (exitOpen) { drawExit(); showExit(); }
  await fresh;
  check();
  act("front");
  setInterval(() => { if (S || failures || closed) poll(); }, 900);
  // Hidden: another app came in front (BariStore knows then that LiveContainer or Shortcuts opened). Left: for
  // a-Shell's terminal or a reload. From the exit screen: BariStore quits if a-Shell's terminal took its place
  // (a-Shell's own swipe at the edge; web.py, quit_if_left).
  const hidden = (left) => {
    try { navigator.sendBeacon(T + "/api/hidden" + (exitOpen && !closed ? "?quit" : left ? "?left" : "")); } catch (e) {}
  };
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) { saveNav(); keepLast(); hidden(); return; }
    poll();
    act("front");
  });
  addEventListener("pagehide", () => { saveNav(); keepLast(); hidden(true); });
  // Setup's first step moves on by itself once the loopback VPN answers.
  setInterval(() => {
    if (S && needsSetup() && !S.setup.paired && S.setup.vpn !== true && !S.task) check();
  }, 4000);
})();
