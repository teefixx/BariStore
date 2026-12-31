"use strict";
/** Every press is felt (owner, 1.3.4-alpha.3): what can be tapped sinks while held and springs back when let go,
 *  a quick tap too (:active lasts as long as the finger, too short to see on a tap); a press that turns into a
 *  scroll lets go at once. */
const PRESSABLE = ".btn, .get, .circ, .li.tap, .lock, .hero, .choice, .seg button, .chiprow button, .menu button, .alert .acts button, "
  + ".back, .lclink, .banner, .shots .pic, .ncard, .nrow, .textbtn, select.pick, .langpick, .acct, #side .it, "
  + ".viewer .x, .desc .morebtn, .switch, #tabs button, #exit .half";
let pressed = null;
function letGo(now) {
  const p = pressed;
  if (!p) return;
  pressed = null;
  setTimeout(() => p.el.classList.remove("press"), now ? 0 : Math.max(0, 120 - (performance.now() - p.at)));
}
document.addEventListener("pointerdown", (e) => {
  const el = e.target.closest?.(PRESSABLE);
  letGo(true);
  if (!el || el.disabled || el.querySelector?.("input:disabled")) return;
  pressed = { el, x: e.clientX, y: e.clientY, at: performance.now() };
  el.classList.add("press");
}, { passive: true });
document.addEventListener("pointermove", (e) => {
  if (pressed && Math.hypot(e.clientX - pressed.x, e.clientY - pressed.y) > 10) letGo(true);
}, { passive: true });
document.addEventListener("pointerup", () => letGo(), { passive: true });
document.addEventListener("pointercancel", () => letGo(true), { passive: true });
/** A tap the device feels, where WebKit gives its switch one (iOS 18): the hidden switch is toggled by the page.
 *  Untested on device in a-Shell's web view; nothing happens where it has none. */
function haptic() { try { $("#haptic").click(); } catch (e) {} }

const T = location.pathname.replace(/\/$/, "");
let S = null, C = { apps: [], sources: [], news: [], suggested: [], refreshing: false };
/** The app BariStore runs in, as the device names it (Files, Settings, Shortcuts): a-Shell or a-Shell mini. */
let APP = "a-Shell";
/** What to do when BariStore stopped (HTML). */
const startAgain = () => t("Type <b>baristore</b> in {0}, or tap the BariStore Shortcut.", APP);
const notAnswering = () => t("BariStore does not answer.") + " " + startAgain().replace(/<\/?b>/g, "");
/** An element by its selector: in the page shown first (each page is a layer of its own, `nav.js`; one page's ids
 *  may be in a page under it too), else anywhere. */
let scope = null;
const $ = (s) => scope?.querySelector(s) || document.querySelector(s);
/** Reduce Motion: what moves by script (the Shortcuts' cards, a scroll) moves at once. */
const calm = matchMedia("(prefers-reduced-motion: reduce)");
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
/** A version, escaped, read left to right also in Arabic ("1.5.0-alpha.1" would show "alpha.1-1.5.0" there). */
const ver = (v) => `<bdi dir="ltr">${esc(v)}</bdi>`;
/** A source's text as it reads: its Markdown marks taken off (headings, bold, code, links), list items as bullets;
 *  `drop`: a first line that only repeats it (the version heading of release notes). */
function plain(text, drop) {
  const out = String(text || "").replace(/^#{1,6}\s+/gm, "").replace(/(\*\*|__)(.+?)\1/g, "$2").replace(/`([^`\n]+)`/g, "$1")
    .replace(/!?\[([^\]\n]*)\]\([^)\s]+\)/g, "$1").replace(/^\s*[-*+]\s+/gm, "• ").replace(/\n{3,}/g, "\n\n").trim();
  const first = out.split("\n", 1)[0].trim().replace(/^v/i, "");
  return drop && first === drop ? out.slice(out.indexOf("\n") + 1).trim() : out;
}

/** fetch with a deadline: a server that hangs must not leave the page waiting forever. */
async function timed(url, init, ms) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), ms);
  try { return await fetch(url, { cache: "no-store", ...init, signal: ctl.signal }); }
  finally { clearTimeout(timer); }
}
async function api(path, ms = 5000) { const r = await timed(T + path, {}, ms); return r.json(); }
/** One of BariStore's actions; the state asked again after it, unless `after` is false (what changes no state). `ms`:
 *  how long its answer is waited for. */
async function act(action, extra = {}, after = true, ms = 120000) {
  try {
    // Some answers wait for the device or Apple (connection check, App IDs).
    const r = await timed(T + "/api/action", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, ...extra }) }, ms);
    const j = await r.json();
    if (after) await poll();
    return j;
  } catch (e) {
    if (after) poll();
    return { ok: false, message: notAnswering() };
  }
}
/** An action whose refusal (BariStore busy, not answering) is shown at the top; the answer comes back. */
async function actShown(action, extra, after) {
  const r = await act(action, extra, after);
  if (!r.ok) toast(r.message, true);
  return r;
}
/** A word at the top: `bad` for what went wrong. */
function toast(msg, bad) {
  document.querySelectorAll(".toast").forEach((el) => el.remove());
  const el = document.createElement("div");
  el.className = "toast";
  el.setAttribute("role", bad ? "alert" : "status");
  el.innerHTML = `<span class="ok${bad ? " bad" : ""}">${ic(bad ? "x" : "check")}</span><span></span>`;
  el.lastChild.textContent = tr(msg);
  document.body.appendChild(el);
  setTimeout(() => el.classList.add("out"), bad ? 4500 : 2800);
  setTimeout(() => el.remove(), bad ? 4800 : 3100);
}

// ---------------------------------------------------------------- icons (line icons, drawn here)
const P = {
  search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.6-3.6"/>',
  dl: '<circle cx="12" cy="12" r="9"/><path d="M12 7.5v8.5M8.4 12.6 12 16.2l3.6-3.6"/>',
  ipa: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M12 11v6M9 14h6"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  bell: '<path d="M6 14.5v-5a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 19a2 2 0 0 0 4 0"/>',
  layers: '<path d="M12 4.5l9 5-9 5-9-5z"/><path d="M3 14.5l9 5 9-5"/>',
  star: '<path d="M12 3.85l2.6 5.6 6.1.6-4.6 4.1 1.3 6-5.4-3.1-5.4 3.1 1.3-6-4.6-4.1 6.1-.6z"/>',
  news: '<rect x="3" y="4" width="14" height="16" rx="2.5"/><path d="M17 8h2a2 2 0 0 1 2 2v7.5a2.5 2.5 0 0 1-2.5 2.5H7"/><path d="M7 8.5h6M7 12h6M7 15.5h4"/>',
  grid: '<rect x="3.5" y="3.5" width="7" height="7" rx="2"/><rect x="13.5" y="3.5" width="7" height="7" rx="2"/><rect x="3.5" y="13.5" width="7" height="7" rx="2"/><rect x="13.5" y="13.5" width="7" height="7" rx="2"/>',
  refresh: '<path d="M20 11.78A8 8 0 1 1 17.6 6.28"/><path d="M20 4.28v5h-5"/>',
  right: '<path d="M9 6l6 6-6 6"/>', left: '<path d="M15 5l-7 7 7 7"/>', down: '<path d="M6 9l6 6 6-6"/>',
  bolt: '<path d="M13 2.5L4.5 14H11l-1 7.5L19.5 10H13z"/>',
  trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
  image: '<rect x="3" y="4" width="18" height="16" rx="3"/><circle cx="9" cy="10" r="2"/><path d="M21 16l-5-5-9 9"/>',
  link: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
  sliders: '<path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h11M19 18h1"/><circle cx="15" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="17" cy="18" r="2"/>',
  moon: '<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>',
  globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>',
  cmd: '<path d="M9 6a3 3 0 1 0-3 3h12a3 3 0 1 0-3-3v12a3 3 0 1 0 3-3H6a3 3 0 1 0 3 3z"/>',
  help: '<circle cx="12" cy="12" r="9"/><path d="M9.5 9.2a2.5 2.5 0 0 1 5 .3c0 1.7-2.5 2-2.5 3.8"/><path d="M12 17h.01"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5h.01"/>',
  term: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M7 9l3 3-3 3M13 15h4"/>',
  update: '<circle cx="12" cy="12" r="9"/><path d="M12 7v9M8 12.5l4 4 4-4"/>',
  box: '<rect x="3" y="4" width="18" height="5" rx="1.5"/><path d="M5 9v9a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V9M10 13h4"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  terminal: '<rect x="3" y="4.5" width="18" height="15" rx="2.5"/><path d="M7 9.5l3 2.5-3 2.5M12.5 15h4.5"/>',
  cert: '<circle cx="12" cy="8.5" r="5"/><path d="M9 13L8 20.5l4-2 4 2-1-7.5"/>',
  game: '<rect x="2.5" y="6.5" width="19" height="11" rx="5.5"/><path d="M7.5 10.5v3M6 12h3"/><path d="M15.5 11h.01M17.5 13h.01"/>',
  wrench: '<path d="M15.82 5.18a4 4 0 0 0-5.4 5.1L4.82 15.88l3.3 3.3 5.6-5.6a4 4 0 0 0 5.1-5.4l-2.6 2.6-2.4-.6-.6-2.4z"/>',
  film: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M7.5 4v16M16.5 4v16M3 9h4.5M3 15h4.5M16.5 9H21M16.5 15H21"/>',
  code: '<path d="M8 8l-4 4 4 4M16 8l4 4-4 4M13.5 5l-3 14"/>',
  bag: '<path d="M5 7.5h14l-1 12H6z"/><path d="M9 7.5a3 3 0 0 1 6 0"/>',
  camera: '<path d="M4 8h3l2-3h6l2 3h3a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1z"/><circle cx="12" cy="13" r="3.5"/>',
  chat: '<path d="M4 4.5h16v11H9l-5 4z"/>',
  heart: '<path d="M12 18.98s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 8.98c0 5.6-7 10-7 10z"/>',
  cup: '<path d="M4.75 9.75h11v4.5a5.5 5.5 0 0 1-5.5 5.5h0A5.5 5.5 0 0 1 4.75 14.25z"/><path d="M15.75 11.25h1.2a2.3 2.3 0 0 1 0 4.6H15.35M8.25 4.25v2.5M12.25 4.25v2.5"/>',
  phone: '<rect x="6.5" y="2.5" width="11" height="19" rx="3"/><path d="M11 18.5h2"/>',
  idc: '<rect x="3" y="5" width="18" height="14" rx="3"/><circle cx="9" cy="11" r="2"/><path d="M6 16a3 3 0 0 1 6 0M15 10h3M15 13h3"/>',
  cpu: '<rect x="6" y="6" width="12" height="12" rx="2.5"/><path d="M9.5 2.5v3.5M14.5 2.5v3.5M9.5 18v3.5M14.5 18v3.5M2.5 9.5H6M2.5 14.5H6M18 9.5h3.5M18 14.5h3.5"/>',
  puzzle: '<path d="M10 6.25a2 2 0 0 1 4 0V7.75h4v4h-1.5a2 2 0 0 0 0 4H18v4h-4v-1.5a2 2 0 0 0-4 0V19.75H6v-4h1.5a2 2 0 0 0 0-4H6V7.75h4z"/>',
  watch: '<rect x="6.5" y="6.5" width="11" height="11" rx="3"/><path d="M9 6.5l.6-4h4.8l.6 4M9 17.5l.6 4h4.8l.6-4M12 9.5V12l1.8 1.2"/>',
  share: '<path d="M12 3v12M8 7l4-4 4 4"/><path d="M5 12v7a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-7"/>',
  sparkle: '<path d="M10.5 3l1.8 5.2L17.5 10l-5.2 1.8L10.5 17l-1.8-5.2L3.5 10l5.2-1.8z"/><path d="M17.5 15l.8 2.2L20.5 18l-2.2.8L17.5 21l-.8-2.2L14.5 18l2.2-.8z"/>',
  wifi: '<path d="M2.5 8.61a14 14 0 0 1 19 0M5.5 12.11a9.5 9.5 0 0 1 13 0M8.8 15.61a5 5 0 0 1 6.4 0"/><path d="M12 19.11h.01"/>',
  shield: '<path d="M12 3l8 3v6c0 4.5-3.4 8-8 9-4.6-1-8-4.5-8-9V6z"/>',
  warn: '<path d="M12 3.75l9.5 16.5h-19z"/><path d="M12 10.25v4.5M12 17.75h.01"/>',
  server: '<rect x="3.5" y="4" width="17" height="7" rx="2"/><rect x="3.5" y="13" width="17" height="7" rx="2"/><path d="M7.5 7.5h.01M7.5 16.5h.01"/>',
  person: '<circle cx="12" cy="7.5" r="4"/><path d="M4 20.5a8 8 0 0 1 16 0"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  grip: '<path d="M5 8h14M5 12h14M5 16h14"/>',
  import: '<path d="M12 3v12M8 11l4 4 4-4"/><path d="M5 12v7a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-7"/>',
};
const ic = (n, cls = "") => `<svg class="i ${cls}" viewBox="0 0 24 24" aria-hidden="true">${P[n] || ""}</svg>`;
const chev = () => ic("right", "chev");
/** A coloured square with an icon, as Settings has by each row. */
const sq = (name, colour) => `<span class="sq" style="background:${colour}">${ic(name)}</span>`;
const COLOURS = { blue: "#0A84FF", green: "#30B158", orange: "#FF9500", red: "#FF3B30", purple: "#AF52DE", indigo: "#5856D6",
  pink: "#FF2D55", teal: "#30A8C2", yellow: "#F2B300", grey: "#8E8E93", brand: "#15337F", mint: "#00C7BE", brown: "#A2845E", slate: "#4F6D8A", cyan: "#32ADE6" };

// ---------------------------------------------------------------- helpers
function applyTheme() {
  const theme = S?.settings?.theme || "system";
  const r = document.documentElement;
  if (theme === "system") r.removeAttribute("data-theme");
  else r.setAttribute("data-theme", theme);
  if (S?.settings?.oled) r.setAttribute("data-oled", ""); else r.removeAttribute("data-oled");
  // For the next load's first frame (index.html).
  try { localStorage.setItem("look", JSON.stringify({ theme, oled: !!S?.settings?.oled })); } catch (e) {}
}
/** A picture's address at BariStore, fitted into 120 px, or 360 px when `big` (icons drawn 64 px and more: 120
 *  enlarged was blurry). */
function iconUrl(u, big) { return u ? "icon?" + (big ? "s=360&" : "") + picStamp(u) + "u=" + encodeURIComponent(u) : ""; }
/** What makes WebKit ask for a picture again that it keeps under its address: BariStore's run, and how often the
 *  picture changed in it (icons.changes; issue 159). */
function picStamp(u) { const p = S?.pictures; return p ? `v=${p.v}.${p.new[u] || 0}&` : ""; }
/** An app's icon (`size`: i20, i30, i44, i64, i120, i140; 56 px without). Its first letter until its picture comes. */
function iconHtml(app, size = "") {
  const letter = esc((app.name || "?").trim().charAt(0).toUpperCase());
  const img = iconUrl(app.icon || app.icon_url, ["i64", "i120", "i140"].includes(size));
  const has = img && !picFailed(img);
  return `<div class="icon ${size}${has && !shownPics.has(img) ? " loading" : ""}">${letter}${has ? pic(img) : ""}</div>`;
}
/** An image the loader fills in once it comes near the screen; `dropBox`: remove its box when it fails. One shown
 *  before is drawn shown (no spinner, no fade): it comes from the browser's cache. */
function pic(url, dropBox) {
  return `<img class="fade${shownPics.has(url) ? " ok" : ""}" data-src="${esc(url)}" alt="" decoding="async"${dropBox ? ' data-drop="1"' : ""}>`;
}
/** A few pictures at a time, those near the screen first: BariStore makes each one ready on the device, and
 *  dozens at once only made every one of them slow. Icons have a wider lane of their own. */
const LANES = { icon: { max: 8, busy: 0, queue: [] }, shot: { max: 3, busy: 0, queue: [] } };
const laneOf = (img) => img.closest(".icon, .srcpic") ? LANES.icon : LANES.shot;
const picObserver = new IntersectionObserver((entries) => {
  for (const e of entries) if (e.isIntersecting) { picObserver.unobserve(e.target); laneOf(e.target).queue.push(e.target); }
  pumpPics();
}, { rootMargin: "300px 300px" });
/** Pictures shown once already come straight from the browser's cache at the next redraw. One that failed is not
 *  asked for again for two minutes (BariStore waits longer itself): every redraw asked for it again. */
const shownPics = new Set(), failedPics = new Map();
const picFailed = (url) => Date.now() - (failedPics.get(url) || 0) < 120000;
function pumpPics() {
  for (const lane of Object.values(LANES)) {
    // Screenshots wait while a page slides: each is megapixels to fetch and decode, and the slide is smoother
    // without (Featured to an app's page, owner after alpha.2); `endSlide` pumps again.
    if (lane === LANES.shot && slide) continue;
    while (lane.busy < lane.max && lane.queue.length) {
      const img = lane.queue.shift();
      if (!img.isConnected) continue;
      lane.busy++;
      loadPic(img, () => { lane.busy--; pumpPics(); });
    }
  }
}
/** Loads one picture into its box; `then` once it is there or failed. One that never answers is let go after 30 s;
 *  that wait ends when it answers (it kept the picture, and the view it was in, 30 s after the view was left). */
function loadPic(img, then) {
  let finished = false, wait = 0;
  const done = (ok) => {
    if (finished) return;
    finished = true;
    clearTimeout(wait);
    const box = img.parentNode;
    if (box) box.classList.remove("loading");
    if (ok) { img.classList.add("ok"); shownPics.add(img.dataset.src); shrinkPic(img); }
    else {
      failedPics.set(img.dataset.src, Date.now());
      if (img.dataset.drop && box) box.remove(); else img.remove();
    }
    if (then) then();
  };
  img.onload = () => done(true);
  img.onerror = () => done(false);
  wait = setTimeout(() => done(img.complete && img.naturalWidth > 0), 30000);
  img.src = img.dataset.src;
}
/** A picture BariStore served bigger than it asked for (a-Shell mini has no Pillow to shrink it): drawn smaller
 *  here, shown so, and given back to BariStore to keep in its place. A source's 1024 px icons and 1290×2796
 *  screenshots, each 4 to 14 MB once decoded, filled the web view's memory as a big source was looked through. */
function shrinkPic(img) {
  const query = img.dataset.src.split("?")[1] || "", size = +(new URLSearchParams(query).get("s") || 120);
  const w = img.naturalWidth, h = img.naturalHeight, k = size / Math.max(w, h);
  if (!(k < 1) || img.src.startsWith("blob:")) return;
  const c = document.createElement("canvas");
  c.width = Math.max(1, Math.round(w * k)); c.height = Math.max(1, Math.round(h * k));
  try { c.getContext("2d").drawImage(img, 0, 0, c.width, c.height); } catch (e) { return; }
  c.toBlob((blob) => {
    if (!blob) return;
    const small = URL.createObjectURL(blob);
    img.addEventListener("load", () => URL.revokeObjectURL(small), { once: true });
    img.src = small;
    fetch(T + "/api/picture?" + query, { method: "POST", body: blob }).catch(() => {});
  }, size <= 360 ? "image/png" : "image/jpeg", 0.8);
}
/** Hands the new pictures in `root` to the loader, and watches the "more" rows of long lists. */
function hydrate(root) {
  root.querySelectorAll("img[data-src]:not([data-seen])").forEach((i) => {
    i.dataset.seen = "1";
    if (shownPics.has(i.dataset.src)) loadPic(i); else picObserver.observe(i);
  });
  root.querySelectorAll(".more").forEach((more) => moreObserver.observe(more));
}
/** Draws `html` into `el` by changing only what differs (owner, 1.3.4-alpha.3: a tap brought every icon back, as
 *  innerHTML made every node again). A node that stays keeps its picture, its scroll and its focus, and a switch, a
 *  choice or a button goes to its new look with its transition. Nodes are matched in order and by tag, and by id,
 *  data-key or an image's data-src where they have one; a picture with the same source is left as it is. */
function morph(el, html) {
  const tpl = document.createElement("template");
  tpl.innerHTML = html;
  morphChildren(el, tpl.content);
  drawn.set(el, html);
  hydrate(el);
}
/** The HTML each view was last drawn from: the same again changes nothing. */
const drawn = new WeakMap();
const keyOf = (n) => n.nodeType !== 1 ? "" : n.id || n.getAttribute("data-key") || (n.tagName === "IMG" ? n.getAttribute("data-src") || "" : "");
function morphChildren(from, to) {
  let a = from.firstChild;
  for (let b = to.firstChild; b;) {
    const next = b.nextSibling, key = keyOf(b);
    let match = a && a.nodeType === b.nodeType && a.nodeName === b.nodeName && keyOf(a) === key ? a : null;
    if (!match && key) {
      for (let c = a?.nextSibling; c && !match; c = c.nextSibling) if (c.nodeName === b.nodeName && keyOf(c) === key) match = c;
      if (match) from.insertBefore(match, a);
    }
    if (match) { morphNode(match, b); a = match.nextSibling; }
    else from.insertBefore(b, a);
    b = next;
  }
  while (a) { const n = a.nextSibling; a.remove(); a = n; }
}
function morphNode(a, b) {
  if (a.nodeType !== 1) { if (a.nodeValue !== b.nodeValue) a.nodeValue = b.nodeValue; return; }
  if (a.tagName === "IMG") return;
  const was = a.tagName === "TEXTAREA" ? a.defaultValue : a.getAttribute("value");
  for (const { name, value } of b.attributes) {
    const v = name === "class" && a.classList.contains("press") ? value + " press" : value;   // held: it stays down
    if (a.getAttribute(name) !== v) a.setAttribute(name, v);
  }
  for (const { name } of [...a.attributes]) if (!b.hasAttribute(name)) a.removeAttribute(name);
  morphChildren(a, b);
  // What a tap or typing changed lives in properties. A switch or a choice follows the new page; a field keeps
  // what was typed in it unless the page gives it another value (never while it is typed in).
  if (a.tagName === "INPUT" && (a.type === "checkbox" || a.type === "radio")) a.checked = b.hasAttribute("checked");
  else if (a.tagName === "INPUT" || a.tagName === "TEXTAREA") {
    const now = a.tagName === "TEXTAREA" ? b.defaultValue : b.getAttribute("value");
    if (now !== was && a !== document.activeElement) a.value = b.value;
  } else if (a.tagName === "OPTION") a.selected = b.hasAttribute("selected");
}

// ---------------------------------------------------------------- languages
/** The page speaks the language chosen in Options (Automatic: the device's first one BariStore has). A catalog,
 *  lang/<code>.json, maps the English text to its translation: English is the text itself, and what a catalog
 *  lacks stays English. `t` for the page's own text ({0}, {1}… stand for what is put in); `tr` for what BariStore
 *  says (messages, task steps, errors), which comes in English: a key with {0}… matches any text in its place, and a
 *  message made of several sentences is translated a sentence at a time. A count ("{0} app", or a message whose {0}
 *  is a number) has a translation for each of the language's plural forms. What a catalog lacks stays English, as
 *  do the log, the terminal and the Shortcuts' answers. */
const LANGUAGES = [["en", "English"], ["es", "Español"], ["pt", "Português (Brasil)"], ["fr", "Français"],
  ["it", "Italiano"], ["nl", "Nederlands"], ["tr", "Türkçe"], ["vi", "Tiếng Việt"], ["ru", "Русский"], ["ar", "العربية"], ["zh", "简体中文"], ["zh-Hant", "繁體中文"], ["ja", "日本語"]];
let LANG = {}, LANG_CODE = "en", LANG_PATTERNS = [], pluralRules = new Intl.PluralRules("en");
/** The first of `list` (BCP 47 tags, best first) that BariStore speaks; English when none. Chinese written in
 *  Taiwan, Hong Kong and Macau, or marked Hant, is Traditional (issue 42); other Chinese is Simplified. */
function languageOf(list) {
  for (const tag of list || []) {
    const low = String(tag).toLowerCase().replace(/_/g, "-");
    if (/^zh-(hant|tw|hk|mo)(-|$)/.test(low)) return "zh-Hant";
    const code = low.split("-")[0];
    if (LANGUAGES.some(([c]) => c === code)) return code;
  }
  return "en";
}
/** The language the settings ask for: theirs, else the device's (CoreFoundation's list, which BariStore reads; the
 *  web view's own when there is none). */
function wantedLanguage() {
  const set = S?.settings?.language;
  return set && LANGUAGES.some(([c]) => c === set) ? set : languageOf([...(S?.languages || []), ...(navigator.languages || [navigator.language])]);
}
/** Loads the catalog of `code` (once it changed) and draws the page again. */
let languageRequest = 0, retryLanguage = 0;
async function useLanguage(code, attempt = 0) {
  const request = ++languageRequest;
  clearTimeout(retryLanguage);
  if (code === LANG_CODE) return;
  let catalog = {};
  if (code !== "en") {
    try {
      const response = await timed(T + "/lang/" + code + ".json", {}, 10000);
      if (!response.ok) throw new Error("language");
      catalog = await response.json();
      if (!catalog || typeof catalog.Done !== "string") throw new Error("language");
    }
    catch (e) {
      if (request === languageRequest && attempt < 3)
        retryLanguage = setTimeout(() => useLanguage(wantedLanguage(), attempt + 1), 600 * 2 ** attempt);
      return;
    }
  }
  if (request !== languageRequest || code !== wantedLanguage()) return;
  applyLanguage(code, catalog);
  if (S) render();
}
function applyLanguage(code, catalog) {
  translations.clear();
  LANG = catalog; LANG_CODE = code;
  pluralRules = new Intl.PluralRules(locale());
  LANG_PATTERNS = Object.keys(catalog).filter((k) => /\{\d\}/.test(k)).map((k) => {
    const order = [];
    const re = k.split(/(\{\d\})/).map((part) => {
      const m = /^\{(\d)\}$/.exec(part);
      if (m) { order.push(+m[1]); return "([\\s\\S]+?)"; }
      return part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    }).join("");
    return { re: new RegExp("^" + re + "$"), order, key: k, fixed: k.replace(/\{\d\}/g, "").length };
  }).sort((a, b) => b.fixed - a.fixed);    // the most particular first
  document.documentElement.lang = code === "zh" ? "zh-Hans" : code === "pt" ? "pt-BR" : code;
  document.documentElement.dir = code === "ar" ? "rtl" : "ltr";
  chromeMade = false;
}
function fill(text, args) { return args.length ? text.replace(/\{(\d)\}/g, (m, i) => args[+i] ?? m) : text; }
function t(text, ...args) {
  const v = moduleText(text) || LANG[text];
  return fill(typeof v === "string" && v ? v : text, args);
}
/** What BariStore says, translated: the whole text, else its pattern, else sentence by sentence. */
const translations = new Map();
function tr(text) {
  if (!text || LANG_CODE === "en" || typeof text !== "string" || text.length < 80 || text.length > 12000)
    return translateText(text);
  if (translations.has(text)) return translations.get(text);
  const translated = translateText(text);
  if (translations.size >= 128) translations.delete(translations.keys().next().value);
  translations.set(text, translated);
  return translated;
}
function translateText(text) {
  if (!text || LANG_CODE === "en") return text || "";
  text = String(text);
  const whole = trOne(text);
  if (whole !== null) return whole;
  // Sentences and the spaces between them (a blank line stays; Chinese and Japanese put no space after their 。): from
  // each sentence the longest run of sentences that is a key, else the sentence alone.
  const bits = text.split(/(?<=[.!?])(\s+)(?=[A-Z"(])/), parts = [];
  for (let i = 0; i < bits.length; i += 2) {
    let end = bits.length - 1 - ((bits.length - 1 - i) % 2), found = null;
    for (; end >= i && found === null; end -= 2) found = trOne(bits.slice(i, end + 1).join(""));
    end += 2;
    parts.push(found ?? bits[i]);
    if (end + 1 < bits.length) parts.push(bits[end + 1]);
    i = end;
  }
  return parts.map((p, i) => i % 2 && p === " " && /[。！？]$/.test(parts[i - 1]) ? "" : p).join("");
}
function trOne(text) {
  const v = moduleText(text) || LANG[text];
  if (typeof v === "string" && v) return v;
  if (text.length > 1000) return null;      // no message of BariStore's: a source's text, slow to try every pattern on
  for (const p of LANG_PATTERNS) {
    const m = p.re.exec(text);
    const to = LANG[p.key];
    // What stands for {0}… is a name or a number, never a sentence: a key cannot swallow the sentences around it.
    if (m && to && !m.slice(1).some((a) => /[.!?]\s+[A-Z"(]/.test(a))) {
      const args = [];
      p.order.forEach((n, i) => { args[n] = m[i + 1]; });
      const form = typeof to === "object" ? to[pluralRules.select(+args[0])] || to.other : to;
      if (typeof form === "string" && form) return fill(form, args);
    }
  }
  return null;
}
/** A count with its noun: `one` is the English for 1 ("app"), `many` for more ("apps", else `one` + "s"); a catalog
 *  gives "{0} app" a translation for each plural form of its language (one text where the language has one form). */
function plural(n, one, many) {
  const v = LANG["{0} " + one];
  const form = v && typeof v === "object" ? v[pluralRules.select(n)] || v.other : v;
  if (typeof form === "string" && form) return fill(form, [n]);
  return `${n} ${n === 1 ? one : many || one + "s"}`;
}
/** Dates and numbers: Chinese as written, Portuguese Brazil's; Arabic with the digits every other number on the page has. */
function locale() {
  return { zh: "zh-Hans", "zh-Hant": "zh-Hant", pt: "pt-BR", ar: "ar-u-nu-latn" }[LANG_CODE] || LANG_CODE;
}
/** "6 days, 4 hours left", in short "7 days left" (My Apps' row: one line; days rounded, so a fresh 7-day
 *  app says 7), its colour and how much of its time is left (`part`, for its ring); null without an expiry. */
function timeLeft(expires, free = freeTeam()) {
  if (!expires) return null;
  const ms = expires * 1000 - Date.now();
  if (ms <= 0) return { text: t("Expired"), short: t("Expired"), cls: "bad", part: 0 };
  const hours = Math.floor(ms / 3600000), days = Math.floor(hours / 24), rest = hours % 24;
  const left = (n, unit) => plural(n, unit + " left", unit + "s left");
  const text = days && rest ? t("{0}, {1} left", plural(days, "day"), plural(rest, "hour"))
    : days ? left(days, "day") : hours ? left(hours, "hour") : t("Less than an hour left");
  const short = days ? left(Math.round(ms / 86400000), "day") : hours ? left(hours, "hour") : t("Under an hour left");
  // A free team's apps last 7 days; a paid team's and an enterprise profile's, a year at most.
  const span = (free ? 7 : 365) * 86400000;
  return { text, short, cls: days < 1 ? "bad" : days < 3 ? "warn" : "good", part: Math.max(0.04, Math.min(1, ms / span)) };
}
function dateText(unix, year) {
  return unix ? new Date(unix * 1000).toLocaleDateString(locale(), { month: "short", day: "numeric", ...(year ? { year: "numeric" } : {}) }) : "";
}
/** A free Apple ID's team (10 App IDs a week, 7-day apps, 3 apps on a device); a paid one has none of these
 *  limits. Unknown until BariStore asked Apple: free. None without an Apple ID. */
function freeTeam() { return !!S.setup.signed_in && S.setup.free !== false; }
/** Use main profile for a new install: as chosen in Install options, else as the team is (feature 14: on for a
 *  free one, whose App IDs are few; off for a paid one). */
function mainProfileOn() {
  const v = S.settings.install_main_profile;
  return v === "on" || v !== "off" && freeTeam();
}
/** An installed app's time left: an app an enterprise certificate signed lasts as its profile does. */
const appLeft = (i) => timeLeft(i.expires, !i.signer && freeTeam());
/** What can sign an install: the Apple ID when one is signed in, then each enterprise certificate (issue 41). */
const signers = () => [...(S.setup.signed_in ? ["apple"] : []), ...S.setup.enterprise.map((c) => c.serial)];
/** Apps that read BariStore's pairing file (install.rs reads_pairing_file). */
const PAIRING_KINDS = ["sidestore", "altstore", "livecontainer+sidestore", "stikdebug"];
/** The icon in a frame of its own shape, a little outside it, that shows how much time it has left: full when the
 *  app was just signed, emptying clockwise from the top. */
function ringIcon(app, left, size = "i44") {
  // i120: 140 px with its ring, as an app's page in Featured has its icon.
  const [icon, radius, gap, sw] = size === "i120" ? [120, 27, 5, 5] : [44, 10, 3, 3];
  const px = icon + 2 * (gap + sw), a = sw / 2, b = px - a, m = px / 2, r = radius + gap + sw / 2;
  const d = `M${m} ${a}H${b - r}A${r} ${r} 0 0 1 ${b} ${a + r}V${b - r}A${r} ${r} 0 0 1 ${b - r} ${b}H${a + r}A${r} ${r} 0 0 1 ${a} ${b - r}V${a + r}A${r} ${r} 0 0 1 ${a + r} ${a}Z`;
  const length = 4 * (b - a - 2 * r) + 2 * Math.PI * r, part = left ? left.part : 1;
  const instance = app.appnest_instance;
  const badge = [1, 2, 3].includes(instance)
    ? `<span aria-hidden="true" class="nest-badge ${size} ${instance === 1 ? "primary" : "copy"}">${instance === 1 ? "★" : instance}</span>` : "";
  return `<div class="ring sq" style="width:${px}px;height:${px}px"><svg viewBox="0 0 ${px} ${px}" width="${px}" height="${px}">
    <path class="trk" d="${d}" stroke-width="${sw}"/><path class="vl" d="${d}" stroke-width="${sw}" stroke="${left ? `var(--${left.cls})` : "var(--track)"}"
      stroke-dasharray="${length.toFixed(1)}" stroke-dashoffset="${(length * (1 - part)).toFixed(1)}"/></svg>${badge}${iconHtml(app, size)}</div>`;
}
function toggleRow(id, label, note, on, disabled, icon = "") {
  return `<div class="li">${icon}<div class="grow"><div>${label}</div>${note ? `<div class="muted small">${note}</div>` : ""}</div>
    <label class="switch"><input type="checkbox" switch aria-label="${esc(label)}" data-id="${id}" ${on ? "checked" : ""} ${disabled ? "disabled" : ""}
      onchange="toggled(this.dataset.id, this.checked)"><span></span></label></div>`;
}
/** A row that opens a page. */
function navRow(onclick, icon, label, value = "") {
  return `<button class="li tap" onclick="${onclick}">${icon}<span class="grow t">${label}</span>${value !== "" ? `<span class="val">${value}</span>` : ""}${chev()}</button>`;
}
/** A setting tapped and not saved yet: the state a poll brings meanwhile keeps it, so its switch does not slide
 *  back and forth. */
const pendingSettings = {};
function toggled(id, value) {
  if (id === "proxy") return askProxy("proxy_on", { on: value });
  if (id === "opens") { S.opens = value; return actShown("open_with_ashell", { on: value }); }
  if (id.startsWith("mod:")) return moduleToggle(id.split(":"), value);
  if (id.startsWith("opt:")) { cur().opts[id.slice(4)] = value; render(); return; }
  if (id.startsWith("draft:")) { cur().draft[id.slice(6)] = value; return; }
  if (!S?.settings) return;
  if (id === "install_main_profile") value = value ? "on" : "off";
  saveSettings({ [id]: value });
  applyTheme();
}
/** Settings changed on the page at once, kept over the polls until BariStore has them; put back if it refused. */
let saving = Promise.resolve(), settingSeq = 0;
const lastWrite = {};
function saveSettings(patch) {
  const seq = ++settingSeq;
  Object.assign(S.settings, patch);
  Object.assign(pendingSettings, patch);
  for (const k of Object.keys(patch)) lastWrite[k] = seq;
  saving = saving.then(async () => {
    const settings = Object.fromEntries(Object.entries(patch).filter(([k]) => lastWrite[k] === seq));
    if (!Object.keys(settings).length) return { ok: true };
    const r = await act("settings", { settings }, false);
    for (const k of Object.keys(settings)) {
      if (lastWrite[k] === seq) delete pendingSettings[k];
    }
    if (!r.ok) toast(r.message, true);
    rev = "";
    await poll();
    return r;
  });
  return saving;
}
/** A file picker. Its input stays in the page until it answers: iOS can drop a detached one, and its change event
 *  with it, while it copies a big file out of Files. */
function pickFile(accept, then, asText) {
  document.querySelectorAll("input.picker").forEach((i) => i.remove());
  const input = document.createElement("input");
  input.type = "file"; input.className = "picker";
  if (accept) input.accept = accept;
  document.body.appendChild(input);
  input.addEventListener("change", () => {
    const file = input.files[0];
    input.remove();
    if (!file) return;
    if (asText === "file") { then(file); return; }
    const reader = new FileReader();
    reader.onload = () => then(file.name, asText ? String(reader.result) : String(reader.result).split(",")[1] || "", file);
    reader.onerror = () => toast("That file cannot be read.", true);
    if (asText) reader.readAsText(file); else reader.readAsDataURL(file);
  });
  input.addEventListener("cancel", () => input.remove());
  input.click();
  return input;
}


// ---------------------------------------------------------------- pages and their views
/** A page's view by its kind: `VIEWS[kind](page)` gives its HTML. */
const VIEWS = {};
/** A page opened from another: the bar with ‹, its large title, then `body`. */
function pageHtml(title, body, end = "") {
  return navBar(`<span class="ell">${esc(title)}</span>`, end) + `<h1 class="ptitle" dir="auto">${esc(title)}</h1>` + body;
}
const lab = (text) => `<div class="lab">${text}</div>`;
const foot = (text) => `<div class="foot">${text}</div>`;
