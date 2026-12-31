"use strict";
/** A BariStore link (links.py): shown once BariStore made it ready (a source read, an app found in the catalog the
 *  page has, a certificate's files checked: E5, E9, E10), in this window only (an iPad's other window has its own
 *  page, `?w=`), over nothing else that asks. Nothing is added or installed without a tap that names it (feature 9);
 *  a link that cannot be opened says why here, never in the terminal (E7), its address wrapped (E8). */
const WINDOW = new URLSearchParams(location.search).get("w") || "";
let linkShown = 0;
function checkLink() {
  const l = S?.link;
  if (!l || l.window !== WINDOW || needsSetup() || closed) return;
  if (S.task || S.question || adding || viewer || menu || exitOpen || alertBox && alertBox.link !== l.id) return;
  if (l.step !== "ready") {
    if (!alertBox) {
      alertBox = { link: l.id, title: "Opening the link…", html: `<div class="linkwait"><span class="spin"></span></div>${linkText(l)}`,
        only: true, ok: "Cancel", run: () => linkDone(l.id) };
      renderOverlay();
    }
    return;
  }
  if (linkShown === l.id || C.rev !== S.catalog_rev) return;      // the catalog it opens in is on its way
  linkShown = l.id;
  if (alertBox?.link === l.id) closeAlert();
  openLink(l);
}
/** The link's addresses, whole, broken where they must be (E8). */
const linkText = (l) => l.parts.length && l.kind !== "app" && !l.kind.startsWith("send") ? `<div class="linkurl" dir="ltr">${l.parts.map(esc).join("<br>")}</div>` : "";
function linkDone(id) { act("link_done", { id }); }
/** A page of a tab, from its home: an app's (Featured), a source's (Options › Sources). */
function linkTo(tabName, pages) {
  if (tab !== tabName) switchTab(tabName);
  else if (stack().length > 1) leave(stack().length - 1, true);
  for (const p of pages) push(p);
}
const appPage = (key, v, offer) => ({ kind: "app", key, offer, v: v ?? null });
function openLink(l) {
  const done = () => linkDone(l.id);
  if (l.error) {
    inform({ link: l.id, title: "This link cannot be opened.", message: l.error, html: linkText(l), run: done });
    return;
  }
  if (l.steps) { done(); moduleSteps(l.steps, l.unasked); return; }
  if (l.kind === "jit" || l.kind === "lcjit") {       // a Home Screen icon: the tap was the ask
    done();
    act("jit", { bundle_id: l.bundle_id, name: l.name, lc: l.kind === "lcjit" }).then((r) => { if (!r.ok) toast(r.message, true); });
    return;
  }
  if (l.kind.startsWith("send")) { askSend(l); return; }
  if (l.choices) { chooseApp(l); return; }
  if (l.kind === "app") { done(); linkTo("featured", [appPage(l.key, l.version, l.offer)]); return; }
  if (l.kind === "ipa") { done(); ipaFromLink(l.url); return; }
  if (l.kind === "certificate") {
    done();
    linkTo("options", [{ kind: "enterprises" }, { kind: "enterprise", p12: l.p12, p12Name: l.p12_name, profile: l.profile,
      profileName: l.profile_name, team: l.team }]);
    return;
  }
  if (l.have) {
    done();
    if (l.kind === "sourceapp") linkTo("featured", [appPage(l.key, l.version, l.offer)]);
    else linkTo("options", [{ kind: "sources" }, { kind: "source", url: l.have }]);
    return;
  }
  // A source not in the list: read already, asked for by its own name (E9); with its app's name (E13), or which of
  // its apps that share the identifier opens.
  const add = async (app) => {
    const r = await act("link_add", { id: l.id, app });
    done();
    if (!r.ok) { toast(r.message, true); return; }
    await loadCatalog();
    toast(t("{0} added.", r.message));
    if (l.kind === "sourceapp" && r.key) linkTo("featured", [appPage(r.key, r.version, r.offer)]);
    else linkTo("options", [{ kind: "sources" }, { kind: "source", url: r.url }]);
  };
  if (l.names) {
    ask({ link: l.id, title: t("Add {0}?", l.name), message: t("It has more than one app with this identifier. Which one should open?"),
      cancel: done, picks: l.names.map((n) => () => add(n)),
      html: () => `<div class="signers">${l.names.map((n, i) => `<button class="signer" onclick="picked(${i})">${iconHtml({ name: n })}
        <div class="grow"><div class="b ell" dir="auto">${esc(n)}</div><div class="muted small ell" dir="auto">${esc(l.name)}</div></div></button>`).join("")}</div>` });
    return;
  }
  ask({ link: l.id, title: l.kind === "sourceapp" ? t("Add {0} and open {1}?", l.name, l.app) : t("Add {0}?", l.name),
    message: plural(l.apps, "app"), html: linkText(l), ok: "Add", cancel: done, run: () => add("") });
}
/** What another app asked for (its link's kind): who gets it is all iOS tells, the scheme. */
function askSend(l) {
  const what = [];
  if (l.kind !== "sendpairing") what.push(t("Your signing certificate and its password: it can sign apps as you."));
  if (l.kind !== "sendcertificate") what.push(t("Your pairing file: it can install, open and delete apps on this device."));
  ask({ link: l.id, title: t("Send to {0}?", "\u2066" + l.to + "://\u2069"), message: t("The app that opens this address gets:"),
    html: `<div class="gets">${what.map((x) => `<p>${x}</p>`).join("")}<p class="muted small">${t("Continue only if you asked that app for it.")}</p></div>`,
    ok: "Send", cancel: () => linkDone(l.id),
    run: () => act("link_send", { id: l.id }).then((r) => { if (!r.ok) { linkDone(l.id); toast(r.message, true); } }) });
}
/** Apps that share the link's identifier, or sources that list it: not guessed between (owner); each named with
 *  its source. */
function chooseApp(l) {
  const done = () => linkDone(l.id);
  ask({ link: l.id, title: t("Which app?"), message: t("More than one app has this identifier."), cancel: done,
    picks: l.choices.map((c) => () => { done(); linkTo("featured", [appPage(c.key, c.version, c.offer)]); }),
    html: () => `<div class="signers">${l.choices.map((c, i) => `<button class="signer" onclick="picked(${i})">${iconHtml(appOf(c.key) ? asShown(appOf(c.key), c.version) : { name: c.app })}
      <div class="grow"><div class="b ell" dir="auto">${esc(c.app)}</div><div class="muted small ell" dir="auto">${esc(c.source)}</div></div></button>`).join("")}</div>` });
}
