"use strict";
// ---------------------------------------------------------------- pages
/** Each tab keeps its own pages, as iOS's navigation does: its home and what was opened from it. A page is a plain
 *  object ({kind, …}) and keeps its own state (what it loaded). Setup has pages of its own. News is a page of
 *  Featured. Each page is a layer of its own (`.pg`) that scrolls in its own box: the page under the one shown is
 *  there, drawn, so a swipe back shows it from its first frame, and each keeps its scroll. */
const TABS = ["featured", "apps", "options"];
let tab = "featured", motion = "";
const stacks = { featured: [{ kind: "home" }], apps: [{ kind: "home" }], options: [{ kind: "home" }], setup: [{ kind: "setup" }] };
function needsSetup() { return S && (!S.setup.paired || !signers().length || !S.settings.setup_done); }
const rootName = () => needsSetup() ? "setup" : tab;
const stack = () => stacks[rootName()];
const cur = () => { const s = stack(); return s[s.length - 1]; };
/** The direction a swipe back goes: right, left in a right-to-left language. */
const sign = () => document.documentElement.dir === "rtl" ? -1 : 1;

// ---------------------------------------------------------------- layers
const layers = new WeakMap();
const views = () => $("#views");
/** The layer of page `p`, made the first time. */
function layerOf(p) {
  let el = layers.get(p);
  if (!el) {
    el = document.createElement("section");
    el.className = "pg";
    el.hidden = true;
    el.innerHTML = '<div class="sc"><div class="pc"></div></div><div class="pbar"></div><div class="shade"></div>';
    el.page = p;
    const sc = el.firstChild;
    // Where it is scrolled, kept on the page (a hidden layer's box says 0: saveNav).
    sc.addEventListener("scroll", () => {
      p.y = sc.scrollTop;
      if (!el.frame) el.frame = requestAnimationFrame(() => { el.frame = 0; lineNav(el); });
    }, { passive: true });
    layers.set(p, el);
    views().appendChild(el);
  }
  return el;
}
const scrollerOf = (p) => layerOf(p).firstChild;
const topLayer = () => layerOf(cur());
/** The layers of pages no longer in a stack go; those of the open root are in its order, the top one shown (and
 *  the one under it while a slide shows it). */
function syncLayers() {
  const live = new Set();
  for (const k of [...TABS, "setup"]) stacks[k].forEach((p, i) => { if (k === rootName() || i === 0) live.add(p); });
  for (const el of [...views().children]) if (!live.has(el.page)) el.remove();
  const s = stack();
  let prev = null;
  s.forEach((p) => {
    const el = layerOf(p);
    if (prev && prev.nextSibling !== el) prev.after(el);
    prev = el;
  });
  for (const el of views().children) {
    const shown = el.page === cur() || !!slide && (el === slide.top || el === slide.under);
    if (!shown) el.hidden = true;
    else if (el.hidden) showLayer(el);
  }
  scope = topLayer();
}
/** A layer shown, scrolled where it was kept (a hidden box takes no scroll: restoreScroll). */
function showLayer(el) {
  el.hidden = false;
  // A layer first drawn while hidden had no width to measure.
  if (el.needsFit) {
    el.needsFit = false;
    fitText(el);
    fitBar(el);
  }
  const y = el.page.restoreY;
  if (y) { delete el.page.restoreY; el.firstChild.scrollTop = y; }
}
/** Draws page `p` (at index `i` of the open stack) into its layer: the views read `cur()` and `stack()`, which are
 *  that page's while it is drawn. A layer whose field has the focus is left as it is (what is typed would jump). */
function draw(p, i = stack().length - 1) {
  const el = layerOf(p), s = stack(), cut = s.splice(i + 1);
  const was = scope;
  scope = el;
  try {
    const a = document.activeElement;
    if (!motion && a && el.contains(a) && typable(a)) return;
    const view = p.kind === "home" ? VIEWS["home_" + tab] : VIEWS[p.kind];
    barHtml = "";
    const html = view ? view(p) : "";
    const pc = el.querySelector(".pc"), bar = el.querySelector(".pbar");
    const contentChanged = drawn.get(pc) !== html, barChanged = drawn.get(bar) !== barHtml;
    if (contentChanged) morph(pc, html);
    if (barChanged) morph(bar, barHtml);
    if (el.hidden) el.needsFit = true;
    else {
      if (contentChanged) fitText(el);
      if (barChanged) fitBar(el);
    }
    el.classList.toggle("deep", i > 0);
    el.stale = false;
    lineNav(el);
  } finally {
    s.push(...cut);
    scope = was;
  }
}
/** The page under the top one, drawn if the state changed since (a swipe back shows it). */
function drawUnder() {
  const s = stack();
  if (s.length < 2) return null;
  const p = s[s.length - 2], el = layerOf(p);
  if (el.stale || !drawn.get(el.querySelector(".pc"))) draw(p, s.length - 2);
  return el;
}

// ---------------------------------------------------------------- opening and closing pages
// One short animation per interaction, never per row or per state poll.
// Keep the final layout interactive throughout. A second tap supersedes the first.
let sectionMotion;
function revealSection(el, opening = true) {
  sectionMotion?.cancel();
  sectionMotion = null;
  if (!el?.isConnected || calm.matches || document.hidden || slide || !el.animate) return;
  const animation = el.animate([
    { opacity: opening ? .55 : .8, transform: `translateY(${opening ? -5 : 3}px)` },
    { opacity: 1, transform: "translateY(0)" }
  ], { duration: opening ? 165 : 120, easing: "cubic-bezier(.2,.75,.25,1)" });
  sectionMotion = animation;
  animation.onfinish = animation.oncancel = () => { if (sectionMotion === animation) sectionMotion = null; };
}
function toggleSection(button, field) {
  const p = cur(), group = button.closest(".card") || $(".install-options");
  p[field] = !p[field];
  render();
  revealSection(group?.querySelector(":scope > .open, :scope > .version-list") || group, p[field]);
}
function expandText(button, field) {
  const block = button.closest(".desc");
  cur()[field] = true;
  render();
  revealSection(block);
}

/** Opens a page over the current one (`p.kind` and what it shows): it slides in over the page it came from. */
function push(p) {
  finishSlide();
  letFocusGo();
  const s = stack();
  const under = topLayer();
  s.push(p);
  OPEN[p.kind]?.(p);
  saveNav();
  const el = layerOf(p);
  render();
  scrollerOf(p).scrollTop = 0;
  if (calm.matches) return;
  // Swiped back while it slides in, it closes.
  startSlide("push", el, under, width(), 0, (gone) => { if (gone) popNow(); });
}
function goBack() { leave(1); }
/** Back to a tab's home (its tab tapped again); at the home, to its top. */
function popToHome() {
  if (stack().length < 2) { toTop(); return; }
  leave(stack().length - 1);
}
/** Closes the `k` pages on top: the last of them slides away over the page under it (`at once`: no motion). */
function leave(k, atOnce) {
  finishSlide();
  const s = stack();
  k = Math.min(k, s.length - 1);
  if (k < 1) return;
  letFocusGo();
  if (k > 1) { s.splice(s.length - k, k - 1); render(); }
  if (atOnce || calm.matches) { s.pop(); saveNav(); render(); return; }
  const top = topLayer(), under = drawUnder();
  startSlide("back", top, under, 0, width(), (done) => { if (done) popNow(); });
}
function popNow() {
  stack().pop();
  saveNav();
  render();
}
/** A field that has the focus lets go: a page is changing. */
function letFocusGo() { if (typable(document.activeElement)) document.activeElement.blur(); }
/** The keyboard's Search key: the results are already there, so the keyboard goes (issue 170). */
document.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.isComposing && e.target.matches?.("input[type=search]")) letFocusGo();
});
/** The page's top, from a tap on its title (its own box scrolls: the status bar's tap does not reach it). */
function toTop() { scrollerOf(cur()).scrollTo({ top: 0, behavior: calm.matches ? "auto" : "smooth" }); }
document.addEventListener("click", (e) => {
  if (e.target.closest?.(".pbar .mid, .large h1, h1.ptitle")) toTop();
});
/** What each page does as it opens (also when it comes back after a reload). */
const OPEN = {};

// ---------------------------------------------------------------- slides: one layer over another
/** A page (`top`) moving over the one under it, by transform alone: `x` is how far it is out (0: it covers the
 *  one under, `width()`: gone). A finger moves it frame by frame; let go, or opened or closed by a tap, WebKit
 *  takes it the rest of the way (a Web Animation of its transform, drawn apart from the page's own work: smooth
 *  while the page draws, owner after alpha.1), and a touch catches it again wherever it is. Kinds: push and back
 *  (pages), exit (the store over the exit screen), close (the exit screen going). `dir`: the way it goes out, a
 *  page's toward the back side; the exit screen's to the right, as a-Shell's swipe at the screen's edge, and the
 *  store's from a tab's home toward the back side, where the finger started. */
let slide = null;
const width = () => views().clientWidth || innerWidth;
function startSlide(kind, top, under, from, to, then, dir = kind === "exit" || kind === "close" ? 1 : sign()) {
  finishSlide();
  slide = { kind, top, under, x: from, v: 0, to, then, dir, w: kind === "exit" || kind === "close" ? innerWidth : width(), frame: 0, anims: null };
  top.classList.add("moving");
  top.classList.toggle("west", dir < 0);
  if (under) { if (under.hidden) showLayer(under); under.classList.add("under"); }
  document.body.classList.add("sliding");
  // Between a tab's home and a page over it, the tab bar comes and goes with the page.
  document.body.classList.toggle("tabslide", (kind === "back" || kind === "push") && stack().length === 2 && !needsSetup());
  place();
  if (to !== null) animate();
}
/** Where each moving part is with the top layer `x` out: the one under comes in from a third of the way, a little
 *  darker; the tab bar comes back with a tab's home (it is a tab's home's only). */
function poses(x) {
  const d = slide, k = x / d.w, s = d.dir;
  return { top: `translate3d(${s * x}px,0,0)`, under: `translate3d(${s * (x - d.w) * 0.3}px,0,0)`, shade: String((1 - k) * 0.12),
    tabs: String(k), tabsUp: `translate3d(0,${(1 - k) * 24}px,0)`,
    half: `scale(${1 + 0.22 * (d.kind === "close" ? k : 1 - k)})` };
}
/** The moving parts: [element, {its style property: its pose}]. */
function slideParts() {
  const d = slide, out = [[d.top, { transform: "top" }]];
  if (d.under) {
    out.push([d.under, { transform: "under" }]);
    const shade = d.under.querySelector(":scope > .shade");
    if (shade) out.push([shade, { opacity: "shade" }]);
  }
  // The exit screen's half-circle whose action the swipe is doing grows with it (nothing with Reduce Motion).
  if ((d.kind === "close" || d.kind === "exit") && !calm.matches) {
    const half = $("#exit .half." + (d.kind === "close" ? "quit" : "stay"));
    if (half) out.push([half, { transform: "half" }]);
  }
  if (document.body.classList.contains("tabslide")) out.push([$("#tabs"), { opacity: "tabs", transform: "tabsUp" }]);
  return out;
}
function place() {
  const p = poses(slide.x);
  for (const [el, props] of slideParts()) for (const [prop, pose] of Object.entries(props)) el.style[prop] = p[pose];
}
/** The rest of the way: about a third of a second for a whole width, quicker when the finger let go fast toward
 *  where it goes (the curve starts at the finger's speed: its slope at the start is EASE_START). */
const EASE = "cubic-bezier(0.25, 0.9, 0.3, 1)", EASE_START = 3.6;
function animate() {
  const d = slide;
  if (!d || d.anims) return;
  if (d.frame) { cancelAnimationFrame(d.frame); d.frame = 0; }
  const from = d.x, dist = Math.abs(d.to - from);
  if (dist < 0.5) { d.x = d.to; place(); endSlide(); return; }
  let ms = 140 + 240 * dist / d.w;
  const toward = (d.to - from) * d.v > 0 ? Math.abs(d.v) : 0;
  if (toward > 200) ms = Math.min(ms, EASE_START * dist * 1000 / toward);
  ms = Math.max(150, Math.min(420, ms));
  const a = poses(from), b = poses(d.to);
  d.x = d.to;
  d.anims = slideParts().map(([el, props]) => {
    const k0 = {}, k1 = {};
    for (const [prop, pose] of Object.entries(props)) { k0[prop] = a[pose]; k1[prop] = b[pose]; el.style[prop] = b[pose]; }
    return el.animate([k0, k1], { duration: ms, easing: EASE });
  });
  d.anims[0].onfinish = () => { if (slide === d && d.anims) { d.anims = null; endSlide(); } };
}
/** The slide stopped where it is (a touch caught it): where its animation had taken it. */
function holdSlide() {
  const d = slide;
  if (!d) return;
  if (d.frame) { cancelAnimationFrame(d.frame); d.frame = 0; }
  if (!d.anims) return;
  const x = new DOMMatrixReadOnly(getComputedStyle(d.top).transform).m41 * d.dir;
  for (const a of d.anims) a.cancel();
  d.anims = null;
  d.x = Math.max(0, Math.min(d.w, x));
  place();
}
/** A slide on its way ends at once (a new page or a tab asked meanwhile). */
function finishSlide() {
  const d = slide;
  if (!d) return;
  if (d.frame) { cancelAnimationFrame(d.frame); d.frame = 0; }
  if (d.anims) { for (const a of d.anims) a.cancel(); d.anims = null; }
  if (d.to === null) d.to = 0;
  d.x = d.to;
  endSlide();
}
function endSlide() {
  const d = slide;
  slide = null;
  d.top.classList.remove("moving", "west");
  d.top.style.transform = "";
  if (d.under) {
    d.under.classList.remove("under");
    d.under.style.transform = "";
    const shade = d.under.querySelector(":scope > .shade");
    if (shade) shade.style.opacity = "";
  }
  const tabs = $("#tabs");
  tabs.style.opacity = tabs.style.transform = "";
  if (d.kind === "close" || d.kind === "exit") for (const h of document.querySelectorAll("#exit .half")) h.style.transform = "";
  document.body.classList.remove("sliding", "tabslide");
  d.then(d.to !== 0);
  if (d.kind === "push" || d.kind === "back") syncLayers();
  pumpPics();
  if (lateRender && !slide) { lateRender = false; render(); }
}

// ---------------------------------------------------------------- swipes
/** A swipe toward the back side, from anywhere on a page over a tab's home, goes back a page. At a tab's home one
 *  that starts at the back side's edge slides the store away over the exit screen (with the bridge: WebKit's swipes
 *  are off, `S.bridge.edges`); any other does nothing. On the exit
 *  screen one toward the back side quits, one the other way goes back to the store. A swipe is told sideways once
 *  the finger moved 16 px, twice as far sideways as up or down (owner after alpha.1: a finger a little off went
 *  back a page); up or down is the page's scroll. What moves sideways itself (an open source's row, the tab bar,
 *  sliders, a field being typed in) keeps its swipe; a row that scrolls sideways (screenshots, a shelf, chips)
 *  keeps it unless it is at its start and the swipe goes toward the back. A touch that starts at the screen's
 *  edges is WebKit's, unless the bridge turned WebKit's swipes off; then it is the page's, whatever is under it
 *  (without the bridge, WebKit's swipe at a tab's home brings the exit screen: the history, below). Nothing moves while an alert, a menu, a question, a task's square,
 *  pairing or the screenshots are open (owner, S10): they close with their buttons. */
const OWN_SWIPE = "#tabs, .swipe.open, input[type=range]";
const SCROLLERS = ".carousel, .shelf, .shots, .chiprow";
const EDGE = 24, TELL = 16;
let touch = null, swallow = false;
function blocked() {
  if (document.body.classList.contains("down") || closed) return true;
  return !exitOpen && !!overlayParts();     // the exit screen is over all of them
}
document.addEventListener("touchstart", (e) => {
  touch = null;
  swallow = false;
  if (e.touches.length !== 1 || !S || !booted || blocked()) return;
  const t = e.touches[0], from = sign() > 0 ? t.clientX : innerWidth - t.clientX;
  const edge = from < EDGE || innerWidth - from < EDGE;
  if (edge && !S.bridge?.edges) return;
  // The exit screen's physical left edge is a-Shell's own pan to the terminal, except in BariStore's own view; its
  // right edge is the page's.
  if (exitOpen && t.clientX < EDGE && !S.bridge?.own) return;
  const el = e.target.nodeType === 1 ? e.target : e.target.parentElement;
  if (!edge && (el?.closest(OWN_SWIPE) || (typable(el) && el === document.activeElement))) return;
  touch = { x0: t.clientX, y0: t.clientY, back: from < EDGE, mode: "", caught: null, samples: [], start: 0, scroller: edge ? null : el?.closest(SCROLLERS) };
  // A slide on its way out ends at once, and this swipe is the next one's (ten quick swipes go back ten pages); one
  // on its way in (a page opening, a swipe let go short) is caught where it is.
  if (slide?.anims) {
    if (slide.to === slide.w) finishSlide();
    else { holdSlide(); touch.caught = slide; swallow = true; }
  }
}, { passive: true, capture: true });
document.addEventListener("touchmove", (e) => {
  const g = touch;
  if (!g || e.touches.length !== 1) return;
  const t = e.touches[0];
  let dx = (t.clientX - g.x0) * sign();
  const dy = t.clientY - g.y0;
  if (!g.mode) {
    if (g.caught) {
      // A caught slide follows the finger at once, whichever way.
      if (Math.abs(dx) < 2 && Math.abs(dy) < 2) return;
      g.mode = "follow";
      g.start = slide.x;
    } else {
      if (Math.abs(dx) < TELL && Math.abs(dy) < TELL) return;
      if (Math.abs(dx) < 2 * Math.abs(dy) || sorting) { touch = null; return; }
      if (g.scroller && (dx < 0 || Math.abs(g.scroller.scrollLeft) >= 1)) { touch = null; return; }
      g.mode = pickSwipe(dx);
      if (!g.mode) { touch = null; return; }
      // It moves from here: the 16 px that told it are not a jump.
      g.x0 = t.clientX;
      dx = 0;
    }
    letFocusGo();
    swallow = true;
  }
  e.preventDefault();
  const d = slide;
  if (!d) return;
  if (dx) dx = (t.clientX - g.x0) * d.dir;
  d.x = Math.max(0, Math.min(d.w, g.start + dx));
  g.samples.push([performance.now(), d.x]);
  if (g.samples.length > 6) g.samples.shift();
  if (!d.frame) d.frame = requestAnimationFrame(() => { d.frame = 0; if (slide === d) place(); });
}, { passive: false, capture: true });
/** What a sideways swipe moves, `dx` its way (more than 0: toward the back; on the exit screen, to the right). */
function pickSwipe(dx) {
  if (exitOpen) {
    if (dx * sign() > 0) {
      startSlide("close", $("#exit"), $("#closing"), 0, null, (done) => { if (done) quitStore(); });
      touch.start = 0;
      return "close";
    }
    // The store's entry is taken now, while the exit screen is whole on the screen (WebKit's picture of it).
    if (history.state?.bs === "exit") toStoreEntry();
    startSlide("exit", $("#app"), $("#exit"), innerWidth, null, (out) => { if (!out) hideExit(); });
    touch.start = innerWidth;
    return "exit";
  }
  if (dx < 0) return "";
  if (stack().length < 2) {
    // A tab's home, from the back side's edge: the store slides away over the exit screen, drawn live under it.
    if (!touch.back || !S.bridge?.edges) return "";
    drawExit();
    startSlide("exit", $("#app"), $("#exit"), 0, null, (out) => { if (out) exitByEdge(); }, sign());
    touch.start = 0;
    return "exit";
  }
  const under = drawUnder();
  startSlide("back", topLayer(), under, 0, null, (done) => { if (done) popNow(); });
  touch.start = 0;
  return "back";
}
function endTouch(e) {
  const g = touch;
  touch = null;
  if (!g) return;
  const d = slide;
  if (g.caught && !g.mode) { if (d) animate(); return; }     // a tap on a slide: it goes on
  if (!d || !g.mode) return;
  // A finger let go in the frame of its last move: that move's drawing is not waited for.
  if (d.frame) { cancelAnimationFrame(d.frame); d.frame = 0; }
  // The finger's speed over its last moves (px/s), toward the back side; a finger that stood still before it let go
  // (no move for 80 ms) has none. It goes on past half the way, or let go fast past a tenth of it.
  const [a, b] = [g.samples[0], g.samples[g.samples.length - 1]];
  d.v = a && b && b[0] > a[0] && performance.now() - b[0] < 80 ? (b[1] - a[1]) * 1000 / (b[0] - a[0]) : 0;
  if (e.type === "touchcancel") d.to = d.x > d.w / 2 ? d.w : 0;
  else d.to = (d.v > 700 && d.x > d.w * 0.1) || (d.x > d.w * 0.5 && d.v > -250) ? d.w : 0;
  animate();
}
document.addEventListener("touchend", endTouch, true);
document.addEventListener("touchcancel", endTouch, true);
// The tap a swipe ends with is no tap, nor one that caught a slide.
document.addEventListener("click", (e) => { if (swallow) { e.stopPropagation(); e.preventDefault(); } }, true);
// ---------------------------------------------------------------- the exit screen
/** Behind the store at a tab's home (owner after alpha.1): "Are you sure…?", with no buttons. It comes from a swipe
 *  at the back side's edge (the page's own with the bridge; WebKit's without it) or Options › Quit BariStore. Its
 *  left edge has a red half-circle, Quit, its arrow pointing in; the right one a green one, Go back. A swipe toward
 *  the back side, from the edge (a-Shell's own: the exit screen is the page's first entry; in BariStore's own view
 *  the page's) or anywhere, or a tap on
 *  Quit: BariStore quits and a-Shell's terminal comes back. The other way, or Go back: the store. A task that runs is cancelled by it, and
 *  it says so. */
let exitOpen = false, closed = false;
function drawExit() {
  const task = S?.task && !S.task.done ? S.task : null;
  $("#exit").inert = !exitOpen;
  morph($("#exit"), `<button class="half quit" onclick="quitFromExit()">${ic("right")}<b>${t("Quit")}</b></button>
    <div class="exitbox"><img src="logo.png" alt="" width="64" height="64">
      <h2>${t("Are you sure you want to quit BariStore?")}</h2>${task ? `<p class="warn b">${t("The task will be cancelled.")}</p>` : ""}</div>
    <button class="half stay" onclick="backFromExit()">${ic("left")}<b>${t("Go back")}</b></button>`);
  morph($("#closing"), `<div class="exitbox"><span class="glyph">${ic("terminal")}</span></div>`);
}
function showExit() {
  exitOpen = true;
  $("#exit").inert = false;
  document.body.classList.add("exiting");
  saveNav();
  renderOverlay();
  $("#exit .stay")?.focus({ preventScroll: true });
}
function hideExit() {
  exitOpen = false;
  $("#exit").inert = true;
  document.body.classList.remove("exiting");
  saveNav();
  render();
}
function quitFromExit() {
  finishSlide();
  if (calm.matches) { quitStore(); return; }
  startSlide("close", $("#exit"), $("#closing"), 0, innerWidth, (done) => { if (done) quitStore(); });
}
function backFromExit() {
  finishSlide();
  if (history.state?.bs === "exit") toStoreEntry();
  else slideToStore();
}
function slideToStore() {
  if (calm.matches) { hideExit(); return; }
  startSlide("exit", $("#app"), $("#exit"), innerWidth, 0, (out) => { if (!out) hideExit(); });
}
/** Quits BariStore: a task that runs is cancelled first. BariStore answers, then quits, and with the bridge a-Shell's
 *  terminal comes back (`bridge.py`). Without it, the exit screen's entry: a-Shell's own swipe at the edge leaves
 *  it for the terminal. */
async function quitStore() {
  const alone = !S?.bridge?.on;
  stopPip();
  dropKept();          // opened again later, BariStore starts at Featured
  await act("quit");
  S = null;
  document.body.classList.add("bare", "closed");
  $("#ovl").innerHTML = "";
  morph($("#closing"), `<div class="exitbox"><img src="logo.png" alt="" width="64" height="64">
    <p>${t("BariStore is closed.")}</p><p class="muted">${t("Swipe from the screen's left edge to go back to the terminal.")}</p></div>`);
  if (alone && history.state?.bs === "store") history.back();
}

// ---------------------------------------------------------------- the history
/** The history holds two entries of the page's, the exit screen's and the store's over it, and no more (the
 *  bridge takes away a-Shell's before them: its swipe at the first entry's edge goes to the terminal). With the
 *  bridge WebKit's swipes are off: the entries are made without drawing the exit screen, and the swipe at a tab's
 *  home is the page's own (`exitByEdge`). Without it each comes with WebKit's picture of it, which its swipe at the
 *  edge shows: the exit screen's is taken as the page leaves it with the exit screen whole on the screen, each time
 *  the page comes anew (a run, a link, a reload of a-Shell's: `makeEntries`), so it is there at once and never
 *  white. Pages are not entries (a picture of a page long gone, or none: white). */
const painted = () => new Promise((ok) => requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(ok, 60))));
async function makeEntries() {
  const st = history.state?.bs;
  // Loaded again on the exit screen, or over it (a-Shell came back in front): as it was (`restoreNav`).
  if (st === "store" || st === "exit" && exitOpen) return;
  // The bridge says whether the edges are the page's own (WebKit takes no picture then: nothing is drawn).
  let own = !!S?.bridge?.edges;
  if (st !== "exit") own = !!(await act("history", {}, false)).bridge?.edges;
  if (!own) {
    drawExit();
    document.body.classList.add("exiting");
  }
  if (st !== "exit") history.replaceState({ bs: "exit" }, "");
  if (!own) await painted();
  if (st === "exit") {
    // The exit screen of a run that quit (it forgot its pages): the store's entry after it is this run's.
    await new Promise((ok) => { addEventListener("popstate", ok, { once: true }); history.forward(); setTimeout(ok, 400); });
  }
  if (history.state?.bs !== "store") history.pushState({ bs: "store" }, "");
  document.body.classList.remove("exiting");
}
/** To the store's entry from the exit screen's (shown whole: WebKit takes its picture as it leaves it). */
let wantStore = false, wantExit = false, wantBack = false;
function toStoreEntry() {
  wantStore = true;
  history.forward();
  setTimeout(() => { if (wantStore && history.state?.bs === "exit") { history.pushState({ bs: "store" }, ""); atStore(); } }, 400);
}
function atStore() {
  const ours = wantStore;
  wantStore = false;
  if (!exitOpen) { document.body.classList.remove("exiting"); return; }
  if (slide?.kind === "exit") return;       // a swipe to the store: it says where it ends
  finishSlide();
  if (ours) slideToStore(); else hideExit();
}
/** To the exit screen's entry from the store's (Options › Quit BariStore): it slides in as WebKit's swipe shows it. */
function toExitEntry() {
  if (history.state?.bs !== "store") { drawExit(); showExit(); return; }
  wantExit = true;
  history.back();
}
/** The store slid away at a tab's home (the page's own swipe): the exit screen is shown, and the history goes to its
 *  entry quietly (`popstate` draws nothing then). */
function exitByEdge() {
  showExit();
  if (history.state?.bs !== "store") return;
  wantBack = true;
  history.back();
}
addEventListener("popstate", async (e) => {
  if (!booted || closed) return;
  const st = e.state?.bs;
  if (st === "store") { atStore(); return; }
  if (st === "exit" && wantBack) {
    // Where `exitByEdge` went; the store was swiped back to before it got here: the store's entry again.
    wantBack = false;
    if (!exitOpen) toStoreEntry();
    return;
  }
  if (st !== "exit" || exitOpen) return;
  const ours = wantExit;
  wantExit = false;
  finishSlide();
  drawExit();
  if (ours && !calm.matches) { startSlide("exit", $("#app"), $("#exit"), 0, innerWidth, (out) => { if (out) showExit(); }); return; }
  if (!ours && stack().length > 1) {
    // WebKit's swipe from the edge on a page over a tab's home (no bridge): that page closes, and the store's entry
    // is taken again, the exit screen whole on the screen as it goes.
    leave(1, true);
    document.body.classList.add("exiting");
    await painted();
    toStoreEntry();
    return;
  }
  showExit();
});

// ---------------------------------------------------------------- kept for the session
/** The pages open are kept for the session: a-Shell loads the page again as it comes back in front, and the user
 *  is where they were, scrolled as they were. Only what names a page is kept (an IPA added, a report written, a
 *  typed password are not). */
const KEPT = { app: ["key", "v", "offer"], category: ["cat", "filter"], search: ["q", "filter"], sources: ["q"], source: ["url"],
  srcimport: ["text", "sent", "invalid", "already"], addipa: ["url"], local: ["ipa"], enterprises: [], enterprise: [], certificate: ["serial"],
  updates: [], appids: [], news: [], story: ["id", "src"], newssources: [],
  installed: ["id"], account: [], pairing: [], install: [], appearance: [], language: [], shortcuts: [], help: [], storage: [],
  about: [], certs: [], anisette: [], proxy: [], log: [], home: [], lcapps: [], lcapp: ["id"], scripts: [], loopback: [], endpoint: [], donate: [],
  modules: [], module: ["id"], modfolder: ["id"], modnews: ["id"], modulesource: ["id"], moddevice: ["module", "id"] };
function saveNav() {
  if (closed) return;
  const keep = (s) => s.filter((p) => p.kind in KEPT).map((p) => ({
    ...Object.fromEntries(["kind", ...KEPT[p.kind]].map((k) => [k, p[k]])), y: Math.round(p.y || p.restoreY || 0) }));
  try { sessionStorage.setItem("nav", JSON.stringify({ tab, exit: exitOpen, stacks: { [tab]: keep(stacks[tab]) } })); } catch (e) {}
}
/** After a-Shell's reload: the tab, its pages and where each was scrolled; a page opened anew starts at Featured. */
function restoreNav() {
  try {
    const n = JSON.parse(sessionStorage.getItem("nav") || "null");
    if (!n || !TABS.includes(n.tab)) return;
    const s = (n.stacks?.[n.tab] || []).filter((p) => p && p.kind in KEPT);
    if (s[0]?.kind !== "home") return;
    tab = n.tab;
    stacks[tab] = s;
    restored = s.map((p) => p.y || 0);
    s.forEach((p) => delete p.y);
    if (n.exit) exitOpen = true;
  } catch (e) {}
}
let restored = null;
/** The restored pages made ready as an opened page is (`OPEN`), once BariStore's state is here. */
function reopenPages() {
  for (const p of stacks[tab]) { try { OPEN[p.kind]?.(p); } catch (e) { console.warn(e); } }
}
/** Each page scrolled back to where it was, once it is drawn. */
function restoreScroll() {
  if (!restored) return;
  const s = stacks[tab], ys = restored;
  restored = null;
  s.forEach((p, i) => {
    if (!ys[i]) return;
    const el = layerOf(p);
    if (el.hidden) { p.restoreY = ys[i]; return; }       // scrolled once it is shown (showLayer)
    el.firstChild.scrollTop = ys[i];
  });
}

// ---------------------------------------------------------------- a page's bar
/** A page's bar: ‹ and the page it goes back to, `mid` once scrolled, `end` on the other side. It is drawn over the
 *  page's own box (`.pbar`), which keeps its room (`.navgap`). */
let barHtml = "";
function navBar(mid = "", end = "") {
  const s = stack(), back = s.length > 1 ? s[s.length - 2] : null;
  barHtml = `<div class="nav">${back ? `<button class="back" onclick="goBack()" aria-label="${t("Back")}">${ic("left")}<span>${esc(pageTitle(back))}</span></button>` : ""}
    <div class="mid">${mid}</div>${end ? `<div class="end">${end}</div>` : ""}</div>`;
  return '<div class="navgap"></div>';
}
/** The bar's title centred between ‹ and what is on the other side, cut before it reaches either (owner, 1.4.1: a
 *  source's long name ran over ‹ Sources). Measured without transforms: its buttons scale in once scrolled. */
function fitBar(el) {
  const nav = el.querySelector(".pbar .nav"), mid = nav?.querySelector(".mid");
  if (!mid) return;
  const w = nav.clientWidth;
  if (!w) return;
  const back = nav.querySelector(".back span");
  if (back) {
    back.hidden = false;
    back.hidden = back.scrollWidth > back.clientWidth + 1;
  }
  let side = 0;
  for (const b of nav.querySelectorAll(":scope > .back, :scope > .end"))
    side = Math.max(side, Math.min(b.offsetLeft + b.offsetWidth, w - b.offsetLeft));
  mid.style.width = Math.max(0, w - 2 * (Math.max(side, 8) + 8)) + "px";
}
/** A page's name, for the ‹ of the page over it. */
function pageTitle(p) {
  if (p.kind === "home") return needsSetup() ? "BariStore" : tabName(tab);
  if (p.kind === "setup") return "BariStore";
  if (p.kind === "app") return pageApp(p)?.name || t("Back");
  if (p.kind === "category") return categoryName(p.cat);
  if (p.kind === "source") return C.sources.find((x) => x.url === p.url)?.name || t("Sources");
  if (p.kind === "installed") return (S.installed || []).find((x) => x.bundle_id === p.id)?.name || t("Back");
  if (p.kind === "lcapp") return lcAppOf(p.id)?.name || t("Back");
  if (p.kind === "story") return storyOf(p)?.title || t("News");
  return TITLES[p.kind]?.(p) || t("Back");
}
const TITLES = {
  modules: () => t("Modules"), module: () => t("Module settings"), repositories: () => t("Module repositories"),
  catalogue: p => p.url?t("Module repositories"):t("Community Modules"), modulesource: () => t("Module sources"), modnews: () => t("News"),
  search: () => t("Search"), sources: () => t("Sources"), srcimport: () => t("Import sources"), updates: () => t("Updates"), appids: () => t("App IDs"), local: () => t("Add IPA"), addipa: () => t("Add IPA"), news: () => t("News"),
  account: () => t("Apple ID"), pairing: () => t("Pairing"), install: () => t("Install options"), appearance: () => t("Appearance"),
  language: () => t("Language"), shortcuts: () => t("Shortcuts"), help: () => t("Help"), storage: () => t("Storage"), about: () => t("About"),
  newssources: () => t("News sources"), lcapps: () => t("In LiveContainer"), scripts: () => t("JIT scripts"), enterprises: () => t("Added certificates"), certs: () => t("Apple certificates"), anisette: () => t("Anisette server"), proxy: () => t("Proxy"), log: () => t("Log"), reuse: () => t("Reuse an App ID"),
  enterprise: () => t("Add a certificate"), certificate: (p) => S.setup.enterprise.find((c) => c.serial === p.serial)?.team_name || t("Certificates"),
  report: (p) => p.type === "bug" ? t("Report a problem") : t("Request or suggestion"),
  loopback: () => t("Loopback VPN"), endpoint: () => t("Remote endpoint"), donate: () => t("Support BariStore"),
};
/** The bar's line and title come once the page is scrolled; an app page's icon and Install, once its own are gone. */
function lineNav(el) {
  const nav = el.querySelector(".pbar .nav"), head = el.querySelector("#dhead");
  if (!nav) return;
  const y = el.firstChild.scrollTop;
  nav.classList.toggle("lined", head ? head.getBoundingClientRect().bottom < nav.getBoundingClientRect().bottom : y > 30);
}

// ---------------------------------------------------------------- the shell
const TAB_ICONS = { featured: "star", apps: "grid" };
/** A tab's glyph: Options' is BariStore's own logo (owner after alpha.2), in its colours whether the tab is on or not. */
const tabIcon = (k) => TAB_ICONS[k] ? ic(TAB_ICONS[k]) : '<img class="tabimg" src="logo.png" alt="" width="25" height="25">';
const tabName = (k) => ({ featured: t("Featured"), apps: t("My Apps"), options: t("Options") })[k];
let booted = false, chromeMade = false, selfChecked = false;
/** A row dragged or swiped (Sources) is not drawn again under the finger: once let go, the page is. */
let heldRender = false, lateRender = false;
/** Draws the page open (setup's, or the tab's top page), then the tab bar and what floats over it. A tab's home
 *  comes in rising a little as it fades in (`motion` "tab"); a page slides (above). */
function render() {
  if (!S || !booted || closed) return;
  // Not while a page slides (a finger moving it, or its animation): an app's page asked BariStore for its App IDs and
  // the IPA's files as it opened, and each answer drew the page again in the middle of the slide (three times in the
  // first 110 ms; owner after alpha.2: Featured to an app and back was not smooth). Drawn once, as the slide ends.
  if (slide && (slide.anims || touch?.mode)) { lateRender = true; return; }
  if (sorting || rowSwipe?.on) { heldRender = true; renderOverlay(); return; }
  heldRender = false;
  applyTheme();
  const setup = needsSetup();
  document.body.classList.toggle("bare", setup);
  syncLayers();
  for (const el of views().children) el.stale = true;
  const top = topLayer();
  draw(cur());
  if (motion === "tab" && !calm.matches) {
    top.classList.remove("tabin"); void top.offsetWidth; top.classList.add("tabin");
    setTimeout(() => top.classList.remove("tabin"), 300);
  }
  motion = "";
  document.body.classList.toggle("deep", !setup && stack().length > 1);
  makeChrome();
  renderOverlay();
  loadAppIds();
  checkTyping();
  watchExpiry();
  checkLink();
  showWhatsNew();
  checkAdded();
}
/** The floating tab bar (an iPad's sidebar), made once; a redraw moves its lens and its badges only. */
function makeChrome() {
  const tabs = $("#tabs"), side = $("#side"), setup = needsSetup();
  tabs.hidden = side.hidden = setup;
  if (setup) return;
  if (!chromeMade) {
    tabs.innerHTML = '<span class="lens"></span>' + TABS.map((k) =>
      `<button data-t="${k}" onclick="switchTab(this.dataset.t)" aria-label="${tabName(k)}">${tabIcon(k)}<span>${tabName(k)}</span></button>`).join("");
    side.innerHTML = `<div class="brand"><img src="logo.png" alt="">BariStore</div>
      ${TABS.map((k) => `<button class="it" data-t="${k}" onclick="switchTab(this.dataset.t)">${tabIcon(k)}<span>${tabName(k)}</span></button>`).join("")}
      <div class="ver">BariStore ${ver(S.version)}</div>`;
    chromeMade = true;
    lensX = null;
  }
  const n = updatesCount();
  const mark = (b, cls) => {
    if (b.dataset.t === tab) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    const want = b.dataset.t === "apps" && n ? String(n) : null;
    let m = b.querySelector("." + cls);
    if (want === null) { m?.remove(); return; }
    if (!m) { m = document.createElement("span"); m.className = cls; b.appendChild(m); }
    m.textContent = want;
  };
  tabs.querySelectorAll("button").forEach((b) => { if (!lensDrag?.moved) b.classList.toggle("on", b.dataset.t === tab); mark(b, "badge"); });
  side.querySelectorAll(".it").forEach((b) => { b.classList.toggle("on", b.dataset.t === tab); mark(b, "n"); });
  placeLens();
}
/** A tab's title, smaller until it fits on its line beside the buttons. */
function fitText(el) {
  const labels = el.querySelectorAll(".large h1, h1.ptitle, .thin .grow.t, .shortcut .addhome span, .duo .btn span, .dhead .dl span");
  for (const h of labels) {
    if (!h.clientWidth) continue;
    const title = h.tagName === "H1";
    h.style.fontSize = "";
    h.style.whiteSpace = "nowrap";
    if (h.scrollWidth > h.clientWidth) {
      const css = getComputedStyle(h);
      const padding = parseFloat(css.paddingLeft) + parseFloat(css.paddingRight);
      const ratio = (h.clientWidth - padding) / (h.scrollWidth - padding);
      h.style.fontSize = Math.max(title ? 20 : 14, Math.floor(parseFloat(css.fontSize) * ratio)) + "px";
    }
    if (h.scrollWidth > h.clientWidth + 1) {
      if (h.closest(".large")) h.style.fontSize = "18px";
      else h.style.whiteSpace = "normal";
    }
  }
  // Install to LiveContainer whole on one line, in every language and on every screen (owner, 1.4.0).
  const l = el.querySelector("#dhead .lclink .ell");
  if (l && l.clientWidth) {
    l.style.fontSize = "";
    for (let px = 13; px >= 9 && l.scrollWidth > l.clientWidth; px -= .5) l.style.fontSize = px + "px";
  }
}
/** The lens under the tab that is on: it moves by its transform alone. */
let lensX = null;
function placeLens() {
  const on = $("#tabs button.on"), lens = $("#tabs .lens");
  if (!on || !lens || !on.offsetWidth || lensDrag?.moved) return;
  const x = on.offsetLeft;
  if (x === lensX && lens.style.width === on.offsetWidth + "px") return;
  if (lensX === null) lens.style.transition = "none";
  lens.style.width = on.offsetWidth + "px";
  lens.style.transform = `translateX(${x}px)`;
  if (lensX === null) { void lens.offsetWidth; lens.style.transition = ""; }
  lensX = x;
}
addEventListener("resize", () => {
  lensX = null;
  placeLens();
  if (!S || !booted) return;
  const el = topLayer();
  for (const layer of views().children) if (layer.hidden) layer.needsFit = true;
  fitText(el); fitBar(el);
  checkTyping();
  bridgeAgain();
});
document.fonts?.ready.then(() => { placeLens(); if (S && booted) fitText(topLayer()); });
// The lens can be held and slid to another tab; a tap still taps its button. Where the bar and its tabs are is
// measured once, when the slide starts; each frame it closes on the finger by a part of the way (by time, at any
// frame rate): touches come unevenly, and a lens that followed each one jerked.
let lensDrag = null, dragEndedAt = 0;
$("#tabs").addEventListener("pointerdown", (e) => { lensDrag = { x0: e.clientX, x: e.clientX, id: e.pointerId, moved: false }; });
$("#tabs").addEventListener("pointermove", (e) => {
  const d = lensDrag, bar = $("#tabs"), lens = bar.querySelector(".lens");
  if (!d || e.pointerId !== d.id || !lens) return;
  d.x = e.clientX;
  if (d.moved) { if (!d.frame) { d.at = performance.now(); d.frame = requestAnimationFrame(lensFrame); } return; }
  if (Math.abs(e.clientX - d.x0) < 8) return;
  const r = bar.getBoundingClientRect();
  Object.assign(d, { moved: true, left: r.left, width: r.width, w: lens.offsetWidth, pos: lensX || 0, at: performance.now(), lens, under: null,
    tabs: [...bar.querySelectorAll("button")].map((b) => { const br = b.getBoundingClientRect(); return [b, (br.left + br.right) / 2]; }) });
  bar.setPointerCapture(e.pointerId);
  bar.classList.add("dragging");
  d.frame = requestAnimationFrame(lensFrame);
});
function lensFrame(now) {
  const d = lensDrag;
  if (!d) return;
  const target = Math.max(5, Math.min(d.width - 5 - d.w, d.x - d.left - d.w / 2));
  d.pos += (target - d.pos) * (1 - Math.pow(0.6, Math.min(now - d.at, 50) / 16.7));
  d.at = now;
  d.lens.style.transform = `translateX(${d.pos.toFixed(2)}px)`;
  const under = d.tabs.reduce((best, x) => Math.abs(x[1] - d.x) < Math.abs(best[1] - d.x) ? x : best)[0];
  if (under !== d.under) {
    d.under = under;
    d.tabs.forEach(([b]) => b.classList.toggle("on", b === under));
  }
  d.frame = Math.abs(target - d.pos) > 0.3 ? requestAnimationFrame(lensFrame) : 0;
}
function endLensDrag(e) {
  const d = lensDrag;
  if (!d || e.pointerId !== d.id) return;
  lensDrag = null;
  if (d.frame) cancelAnimationFrame(d.frame);
  if (!d.moved) return;
  $("#tabs").classList.remove("dragging");
  lensX = d.pos;
  const under = d.under || d.tabs[0][0];
  dragEndedAt = Date.now();
  if (under.dataset.t !== tab) { haptic(); switchTab(under.dataset.t, true); } else { lensX = null; render(); }
}
$("#tabs").addEventListener("pointerup", endLensDrag);
$("#tabs").addEventListener("pointercancel", endLensDrag);
/** A tab tapped: its home (the other tabs' pages close); tapped again, back to its home, then its top. */
function switchTab(next, slid) {
  if (!slid && Date.now() - dragEndedAt < 300) return;   // the click a slide leaves behind
  if (next === tab) { popToHome(); return; }
  finishSlide();
  letFocusGo();
  for (const k of TABS) stacks[k].length = 1;
  tab = next;
  // A long list starts again from its first batch, at its top: drawing every row scrolled through before at each
  // return made the page slow to come in (1.3.6-alpha.1).
  const p = cur();
  if (p.shown > BATCH) { p.shown = BATCH; scrollerOf(p).scrollTop = 0; }
  motion = "tab";
  saveNav();
  render();
  if (next === "options") loadCacheSize();
  // Once per page: is a newer BariStore published?
  if (next === "apps" && !selfChecked) { selfChecked = true; act("check_self_update"); }
}

// ---------------------------------------------------------------- typing
/** While a field has the keyboard, the floating tab bar is not drawn (it rode on top of the keyboard). Told from
 *  the field that has the focus as it is, at each change: a field taken out of the page with the focus says
 *  nothing (the tab bar stayed away after setup, E1, M3). */
const ROOM = 24;
let seenH = innerHeight, keyboardH = 0, roomed = null;
const typable = (el) => !!el?.matches?.("input:not([type=checkbox]):not([type=radio]):not([type=file]):not([type=range]), textarea");
function checkTyping() {
  const a = document.activeElement, typing = typable(a) && a.isConnected;
  document.body.classList.toggle("typing", typing);
  if (!typing) unroom();       // the room a field near the bottom was given (below), gone with its focus
  fitView(typing);
}
/** BariStore's own view ends at the keyboard's top. On an iPhone where room stays under it with no field typed in
 *  (issue 185: a bar of a-Shell's keyboard that iOS still counts), the bridge takes it down to the screen's bottom, and
 *  back to the keyboard's top while a field has the focus. */
let fitTimer = 0, fitted = null;      // what the bridge was asked last: typing or not; null: nothing yet
const roomBelow = () => Math.round((innerWidth < innerHeight ? Math.max(screen.width, screen.height) : Math.min(screen.width, screen.height)) - innerHeight);
function fitView(typing) {
  if (!S?.bridge?.own || !/iPhone/.test(navigator.userAgent)) return;
  if (S.bridge.pinned || fitted != null) { if (typing !== (fitted ?? false)) askFit(typing); return; }
  clearTimeout(fitTimer);
  // Not as a keyboard goes or the device turns: room that stays.
  if (!typing && roomBelow() > 20) fitTimer = setTimeout(() => {
    if (!document.hidden && !typable(document.activeElement) && roomBelow() > 20) askFit(false);
  }, 1200);
}
function askFit(typing) {
  const was = fitted;
  fitted = typing;
  act("fit", { typing }).then((r) => { if (!r.ok || !r.message) fitted = was; });
}
document.addEventListener("focusin", checkTyping);
document.addEventListener("focusout", () => setTimeout(checkTyping, 0));
visualViewport?.addEventListener("resize", checkTyping);
// The web view gets smaller over the keyboard: the field typed in stays in sight (the page's own boxes scroll, not the document).
addEventListener("resize", () => requestAnimationFrame(() => {
  const a = document.activeElement;
  if (typable(a)) {
    if (innerHeight < seenH) keyboardH = seenH - innerHeight;
    a.scrollIntoView({ block: "nearest" });
  } else { seenH = innerHeight; fitView(false); }
}));
/** A field near the bottom of a page (Install options' custom bundle ID, `#customid`): at focus the web view is still as
 *  tall as before the keyboard, so the field lies where the keyboard will be and WebKit reveals it by panning the whole
 *  document, a pan that stays once the view has shrunk. So before the keyboard comes, the field's page is scrolled the
 *  least that puts the field's bottom ROOM px above the keyboard's top (the height seen last, else 45 % of the view), and
 *  its content given the room it lacks while the field has the focus: WebKit has nothing to reveal. */
function unroom() {
  if (!roomed) return;
  roomed.pc.style.paddingBottom = roomed.inline;
  roomed = null;
}
document.addEventListener("focusin", (e) => {
  unroom();         // a field before it, focus moved on with the keyboard up: its room is measured anew
  const field = e.target;
  const sc = typable(field) && !field.closest(".ov") ? field.closest(".pg > .sc") : null;
  if (!sc) return;
  const view = Math.max(seenH, innerHeight);
  const lacks = field.getBoundingClientRect().bottom + ROOM - (innerHeight - (innerHeight < seenH ? 0 : keyboardH || view * .45));
  if (lacks <= 0) return;
  const pc = sc.firstElementChild;
  if (!pc) return;
  const to = sc.scrollTop + lacks, more = to + sc.clientHeight - (pc.offsetTop + pc.offsetHeight);
  if (more > 0.5) {
    roomed = { pc, inline: pc.style.paddingBottom };
    pc.style.paddingBottom = `calc(${getComputedStyle(pc).paddingBottom} + ${Math.ceil(more)}px)`;
  }
  sc.scrollTop = to;
});
