# AGENTS.md: BariStore (a-Shell)

## Goal

BariStore is an app store for iPhone and iPad that pairs with the device, signs apps with a free Apple ID (or a
certificate) and installs them, with no computer. It runs in **a-Shell** or **a-Shell mini** (holzschu/a-shell,
App Store) since 1.3.0 (owner, 2026-12-01: "Her şey a-shell üzerine olacak"). How it works:
`docs/how-it-works.md`; pairing: `docs/pairing.md`; Shortcuts: `docs/shortcut.md`; links: `docs/links.md`.

BariStore's first platforms, before 1.3.0, are gone from it whole: code, texts, documents (owner, 2026-12-26). Only
their tags stay on GitHub.

## Rules

- This file is the instructions of both agents the owner works with, Claude Code and Codex, one or the other
  (owner, 2026-12-13): what an agent must know of the project is written here. Work locally, one agent on a branch at a
  time: always pull before, push after, and look at what changed meanwhile (owner, 2026-12-23). The owner writes
  Turkish; code, comments and commits are English.
- Every test passes on Linux, with a-Shell's `cryptography` 3.4.8 too:
  `for t in tests/test_*.py; do python3 -I "$t"; done`, as `test.yml` runs them (each file puts `tests/` on its path
  and imports `helpers`; `python3 -m unittest discover -s tests` does not show a file that misses it); Debian:
  `python3-cryptography python3-pil`, and `libjavascriptcoregtk-4.1-0` for the imported JIT scripts,
  whose tests skip without it. They open sockets on 127.0.0.1. No test may depend on timing it does not wait
  for. Optional: `SMOLPEER=<binary>` (`tests/peers/smolpeer`) runs the TCP
  stack against smoltcp.
- Check the page in Chromium after changing it (every page touched, light and dark, 390 px and an iPad's
  1180 px, Arabic), and its motion in WebKit too, which Chromium does not show: `apt-get install
  webkit2gtk-driver xvfb`, then WebKitWebDriver drives `/usr/lib/x86_64-linux-gnu/webkit2gtk-4.1/MiniBrowser`
  (`--automation`) under `xvfb-run`; count requestAnimationFrame frames (a tab's entrance: about 55 in 0.9 s).
  WebKit has no `Touch` constructor: a plain `Event` of a touch type with `touches` and `changedTouches` defined
  drives the swipes (it makes no pointer events: the Sources handle's drag is checked in Chromium). Check ten
  quick swipes, one held then let go, one caught as it slides, the exit screen (`history.back()` stands for
  WebKit's edge swipe), RTL, 1180 px and Reduce Motion (`gtk-enable-animations=0` in
  `$XDG_CONFIG_HOME/gtk-3.0/settings.ini`).
- No dead code, no extra files. Never commit secrets, pairing records, keys, profiles or IPAs.
- Bump `VERSION` in `baristore/__init__.py` on every functional change: the installed stores update to what
  their branch's `__init__.py` says.
- Say "untested on device" until the owner confirms. Device tests come in batches the owner runs; keep their
  effort low.
- Commits are the owner's alone (author `barismd <76644603+barismd@users.noreply.github.com>`): **no agent as
  co-author** (owner, 2026-12-23), no chat or session links. Someone whose pull request was taken is credited.
- Branches: `main` holds the stable releases (`v<VERSION>` tags, `.github/workflows/release.yml` publishes them);
  `test` the alphas (`X.Y.Z-alpha.N`), which the owner runs; `altsource` BariStore's source (below). A release
  is its own commit on main, not a merge of test, so the two histories differ (owner, 2026-12-14: leave them so):
  compare their content, not their commits. Test's own files: `BRANCH = "test"` in `baristore/__init__.py`, its
  tarball in `docs/install.sh`, `.github/workflows/test.yml` (the tests on every push to test) and `docs/dev/`
  (the link test page). Its install line:
  `curl -fsSL https://raw.githubusercontent.com/barismd/BariStore/test/docs/install.sh | sh`. Push to
  main only when the owner says so; ask first (a push there publishes a release when `VERSION` is new).
- GitHub issues and pull requests are the owner's: write there only when asked, in the owner's name, in English, never
  inviting to an alpha.

## Layout

`baristore/` the package: `command.py` (the `baristore` command, copied to `~/Documents/bin`), `launcher.py` (runs it
again into a new build), `main.py` (the commands, the window, `baristore open` for links), `app.py` (the store's state
and its tasks), `web.py` (the page's server, its watch, shares), `page/` (the page: `index.html`, `base.css`,
`screens.css` and classic scripts sharing one scope, loaded in order: `core.js`, `nav.js`, `dialogs.js`, `setup.js`,
`store.js`, `sources.js`, `mine.js`, `options.js`, `links.js`, `modules.js`, `boot.js`; no build step), `bridge.py`
(a-Shell's web view and windows, from inside its process), `links.py` (the `ashell://` links), `home.py` (Home Screen
profiles), `ashell.py` (a-Shell's commands), `held.py` (iOS stopping a-Shell), `awake.py` (silent audio while JIT is
served), `update.py`, `store.py` (sources, catalog, downloads), `install.py` (signing plans, the installed apps),
`enterprise.py` (certificates), `accounts.py` (the Apple IDs), `modules.py`, `package.py`, `programs.py`, `devices.py`, `buttons.py` (§ Modules), `libraries.py` (Add .dylib), `icons.py`,
`png.py` (PNGs without Pillow), `lcapps.py` (LiveContainer's apps), `doctor.py` (the report), `texts.py` (answers in
the page's language), `state.py`, `log.py`, `http.py`, `der.py`, `crypto.py`, `srp.py`; `apple/`
(anisette, GrandSlam, developer portal); `sign/` (code signature, bundles, zip, PKCS#12); `device/` (RemotePairing,
TLS-PSK, TCP, RemoteXPC, session, services, JIT, the disk image before iOS 26.4 (`mounter.py`), the Apple Watch (`watch.py`), imported JIT
scripts); `pairing/` (the pairable host, its ways, the Pair flow, `netinfo.py`); `lang/` (the page's languages); `changes.json` (What's New); `certs/`, `logo.svg`, `logo.png`, `icon.png`. `tests/`
(Linux), `tests/peers/` (smoltcp). `docs/`: the website (`index.html`, `news.html`, `docs.html` the Documents page, all three
on `site.css` and `site.js`; `links.html` the link maker, `news/` old addresses that lead to news.html, `lang/`,
`strait.svg`, `screens/`, `readme/`, `logo.png`, `icon.png`), `install.sh`, `loopback.yaml` (Clash Mi's profile), the
guides, and on test only `dev/`. `.github/workflows/`: `release.yml`, `altsource.yml` (BariStore's source every hour),
`test.yml` (test only).

## Decisions (owner)

### Platform

- **Python** (a-Shell's 3.13): its only runtimes with sockets are Python and Node; its WebAssembly has none. Only
  the standard library, `cryptography` (3.4.8, no API newer) and Pillow, which a-Shell ships; nothing from pip.
  **a-Shell mini** has no Pillow: pictures are kept as they are and the page shrinks big ones once
  (`icons.keep_small`), CgBI icons are made plain (`icons.plain`), the user's icon goes through `png.py`. The page
  names the app as the device does (`ashell.app_name()`).
- **Installed with one line**: `curl -fsSL https://barismd.github.io/BariStore/install.sh | sh` (main's;
  `docs/install.sh`): the code in `~/Documents/.baristore/app`, the command in `~/Documents/bin/baristore`; no
  `cd`, `exit` or `python3 -c` in the script (§ a-Shell). It installs only where `TERM_PROGRAM` is `a-Shell`,
  else it says where BariStore went. It does not start the store: it says to type `baristore`.
- **No audio** but for JIT: pairing and Install to LiveContainer of an added IPA run behind another app with a Picture
  in Picture (a canvas played as a muted video, asked for inside the tap); serving JIT on a TXM device keeps a-Shell
  running with silent audio named "BariStore JIT", only while an app is served (`awake.py`), and, since 1.6.4, a
  pairing iOS suspended until it ends (issue 95). Every other task needs a-Shell in front; a stop is noticed and said
  (`held.py`).
- **Messages short and plain** (owner: "kısa ve öz olmalı. Lazımda logdan bakar zaten"): what happened and what to
  do; the log has the rest. A command's answer (`refresh`, `openjit`) is one plain line: a Shortcut shows it.
  The page and messages say "device", never "iPhone". What goes to the device is "Sending", never "Uploading".
- **Languages** (owner, 2026-12-04): English, Spanish, Portuguese, French, Italian (1.7.0), Dutch (1.6.8,
  Rudi Timmermans), Turkish, Vietnamese (1.7.4, nhphuc09), Russian, Arabic, Chinese (Simplified, and Traditional
  `zh-Hant`, Taiwan's iOS words), Japanese, on the page and the website. The page's in `baristore/lang/<code>.json`,
  keyed by the English text: `t()`, `plural()` (each language's forms; a count in Spanish, Portuguese, French,
  Italian, Dutch, Russian and Arabic is always a set of forms) and `tr()` for what BariStore
  says (the whole text, else a key with {0}…, else sentence by sentence); `texts.py` the same for commands.
  **Every message the page or a command shows is in the chosen language, whole** (E14): an error is made of
  whole sentences that are keys (`store.why`: "It answered HTTP 404."), never a lower-case English cause after
  a translated text; `tests/test_lang.py` checks the page, the task titles (`app.ENDS`) and every error a task
  raises. Only Apple's, the device's and the protocols' own causes stay English, in parentheses. Each language
  uses iOS's own words; names (BariStore, a-Shell, Clash Mi, loopback VPN, LiveContainer, App ID, JIT scripts,
  Nightly, Execute Command, Execute Long Command, Buy me a coffee, GitHub Sponsors) stay English. Arabic right to
  left, a version or an identifier in its own direction (`ver()`: `<bdi dir="ltr">`). The website's in
  `docs/lang/<code>.json`.

### The page

- **Drawn as iOS draws its apps** (1.4.0, "iOS Klasik"): grouped lists on grey, large titles, a floating tab bar
  (Featured, My Apps, Options with BariStore's logo; on a tab's home only; 900 px and wider a sidebar), pages that
  slide in (nothing drawn again while one slides), alerts centred above the keyboard (one taller scrolls, never cut),
  the task as a square with the app's icon in a ring (its title says how it ended, `app.ENDS`). BariStore's navy
  (#15337F), round cards with a hairline and **no blur and no blurred shadow anywhere** (WebKit paints them again at
  every frame: 1.3.6's stutter). Dark mode as the system's, a black option (OLED), on by default (1.5.1). Glyphs
  centred in their 24-unit box. While a field has the keyboard the tab bar is hidden (`typing`, told from the focused
  field at every change and redraw, E1).
- **Changed only where it differs** (`morph`): a redraw keeps nodes, pictures, scroll, focus and typed text, and a
  switch moves with its transition. Long lists show 30 rows, 30 more as scrolled (`batched`); pictures load as
  they come near; one that failed is not asked again for two minutes; a host that answered 429 waits.
- **Every press is felt** (`.press`, a sink and a bounce; switches spring; alerts pop over a dim). Reduce Motion
  makes it instant.
- **BariStore's own view** (1.5.1; untested on iPad): a-Shell lays its browser out itself on an iPhone (a height at
  each keyboard note, never at a turn): the page jumped with the keyboard and kept its size after a turn. So the page
  is always in a web view of BariStore's, in a view controller presented full screen over a-Shell's root
  (`bridge.present`, public API, iPhone and iPad, no setting), pinned above the `keyboardLayoutGuide`; a-Shell's
  browsers that show the page are blanked. The page keeps out of the safe-area sides. a-Shell's browser (bar hidden, as
  1.5.0) only where that cannot be (no runtime, a failed step). Presented at every start, an update too; closed with
  the terminal at every end, handed to the next build at an update. The tab bar is at `max(12px, inset - 20px)`: low,
  not where a home swipe starts. A field near a page's bottom (`#customid`) gets its scroll and room before the
  keyboard comes (`nav.js`): WebKit pans the document else.
- **Options**: no two rows the same colour (M18); Sources yellow, above Pairing; Loopback VPN under Install
  options. Featured's top: Search, News, Add IPA (no Sources button: S12, Sources is in Options).
- **Each page is a layer** (`.pg`) that scrolls in its own box, so the page under the one shown is drawn and a
  swipe back shows it from its first frame; a tap on a page's title scrolls it to the top (S8). The bar (‹, the
  title once scrolled) is drawn over the page (`#bar`, `fitBar`).

### Swipes, the exit screen and the one protection (1.5.0)

- **The bridge** (`bridge.py`, S1): Python runs inside a-Shell's process, so it reaches the WKWebView that shows the
  page through the Objective-C runtime (ctypes, UIKit and WebKit on the main thread, each call timed). iOS keeps
  libobjc in the shared cache: it is opened, never looked for as a file. In its fallback it hides a-Shell's navigator
  bar (S6), clears a-Shell's history entries before the page's as the page comes (WKBackForwardList's `_clear`, which
  keeps the current entry), turns WebKit's swipes off as it takes each web view (the edges are the page's), shows
  a-Shell's terminal on Quit (`hideWebView`), takes links on an iPhone (S28), and puts it all back when BariStore quits
  (a-Shell's link handler first). A step that fails undoes what was done; the page then goes on without it. Its own
  view is the exception that must outlive a build and never outlive BariStore (`stop`, `hand_over`).
- **The history** (owner): two entries of the page's, the exit screen's and the
  store's over it, nothing more (pages are no entries). With the bridge's
  `_clear` the exit screen's is the first entry, whose left edge a-Shell takes to its terminal, and `makeEntries`
  draws nothing (the page's own swipe at a tab's home slides the store away, then goes back to it
  quietly: `exitByEdge`). Without it WebKit's swipe is on, with its stored
  picture of the exit screen, taken as the page comes anew.
- **Every swipe toward the back goes back one page** (S5) on a page over a tab's home, from anywhere, the screen's
  edges too (WebKit's are off), however the page was opened (a tap, a link, a Shortcut): the page's own
  code (`nav.js`). It is told sideways once the finger moved 16 px, twice as far sideways as up or down; let go,
  it goes back past half the way, or past a tenth of it let go fast (owner: too easy before). At a
  tab's home one from the back side's edge slides the store away to the exit screen, any other does
  nothing. What moves sideways itself keeps its swipe (a source's row, the tab
  bar, sliders, a row that scrolls sideways unless it is at its start); a source's handle drags only up or down.
  The finger moves a page frame by frame; the rest of the way, and a tap's push or back, is a Web Animation of
  its transform , caught by a touch where it
  is. Nothing moves while an alert, a menu, a question, a task's square, pairing or the screenshots are open (S10).
- **The exit screen** (S2-S4, owners after alpha.1 and alpha.2): "Are you sure you want to quit BariStore?" red Quit at
  the left edge, green Go back at the right, in every language as a-Shell's swipe; the one a swipe goes toward grows. A
  swipe to the right (from the left edge: a-Shell's own pan), or a tap on Quit: BariStore quits whole (S3) and
  a-Shell's terminal comes back; hidden by a-Shell's own swipe, it quits too (`Web.quit_if_left`; not for a reload or
  a-Shell going away). A swipe to the left from anywhere, the right edge too (the page's own: WebKit's forward swipe
  did nothing on the device), or Go back: the store. A task that runs is said ("The task will be cancelled.") and
  cancelled. Options › Quit BariStore goes to the same entry. Without the bridge it says how to go back to the
  terminal.
- **The one protection** (E17: every earlier white-page fix was taken out): a-Shell reloads the page each time it
  comes in front (`reloadFromOrigin`) and has no handler for a web process iOS ended. The page paints its
  background first (`index.html`), then draws at once what it kept for the session (`sessionStorage`: the tab,
  its pages and their scroll, the exit screen, BariStore's last state, catalog and modules; `KEPT` names what a page
  keeps, E12) before it asks anything; what is kept belongs to its run (`boot`): a new
  run at the same address opens at Featured. `Web.watch`
  makes the listener again at once after a stop (M9) and loads a page again that asks nothing within 1.5 s (M16).

### Tasks

- **One task at a time**, on a thread named "task" (`App.spawn`); a Shortcut's command takes the running store's
  page only while it is in front (`main.task_store`), else does the task itself. A command run by a Shortcut
  reports progress to Execute Long Command once a second (`main.Progress`).
- **Every task has Cancel** (item 23): cooperative, at the next step (`App.check_cancel` in `step` and
  `progress`); the install itself is not cut (`uncancellable`); a question asked after Cancel answers None.
- **Refresh** never changes an app's version (issue 56, S23): the quick refresh renews profiles only; an app
  signed again uses its kept IPA, and one cleared is downloaded again only when its source still lists the
  version installed, checked against the version and build it was signed from (`ipa_version`, `ipa_build`);
  else it is not refreshed: "The installed version is no longer in its source: update it." Its answer is one
  line (S31): "3 apps refreshed, valid for 6 days. Not refreshed: X (why)." (`app.Report`, `texts.clauses`);
  a certificate's apps need no refresh and are counted apart (owner). A refresh that stops logs the step it
  stopped at.
- **Off Wi-Fi** (S27; device-proven in Airplane Mode): a task the page started asks once (`App.mobile_data`): "No
  Wi-Fi. Join Wi-Fi, or continue on mobile data." with Continue on mobile data, Try again (Wi-Fi looked for again) and
  Cancel; the answer holds for follow-ups for 10 minutes. Then Apple and downloads go on mobile data, several apps are
  signed first (`Ready`), the device's step asks for the loopback VPN if it is off, then "Turn on Airplane Mode."
  (`App.airplane`), a step that needs the internet in Airplane Mode for "Turn off Airplane Mode." (`App.online`), and
  the answer says Airplane Mode can go off. Each wait (`App.wait_for`) pulses and has Check (the interfaces are not
  believed then), and waits for the loopback VPN, which reconnects after Airplane Mode changes. JIT asks the same
  question; in Airplane Mode it asks nothing. The disk image's ticket from Apple is kept and used again while its
  nonce, device and image match (`jit.kept_ticket`); only without one, off Wi-Fi, Airplane Mode goes off for Apple and
  on again. LiveContainer's certificate is the one the run got from Apple (no Apple right after an install). Shortcuts,
  the page's own checks and pairing ask for Wi-Fi (`session.NO_WIFI`; pairing cannot work without it, docs/pairing.md §
  4).
- **No internet at all** (issue 60, S26): when every source's address cannot be found, Sources and Featured say
  once "a-Shell cannot reach the internet. Check Wi-Fi and the VPN." (`store.offline`), and the log gets the
  interfaces, tunnels and a DNS check (`netinfo.summary`, `doctor.dns`).
- **The saved sign-in** (1.4.4): no password is kept; the session is the Xcode token, renewed with the anisette
  identity that signed in (another server gives its headers when its own does not answer). When Apple ends the
  session, or no server takes the identity (asked twice), the task asks for the password and runs once more.

### Sources, links, apps

- **Sources** (Options › Sources): an address is read before it is added (one that does not answer or is no
  AltSource is not, E9), named as it names itself; one source is never listed twice (`store.address`, its
  `identifier`). Import up to 500 at once (pasted, TXT or JSON; "Add N sources?", read 8 at a time, those not read
  listed at the end: S13, E22), export, drag into order, swipe to turn off (kept, not read, apps hidden) or remove,
  Suggested to add the defaults again. Import and Export are two buttons with icons side by side (E4).
- **BariStore's source** (1.4.3): the `altsource` branch's `apps.json`, made every hour by `altsource.yml` from
  `config.json` and the projects' releases (GitHub's API from Actions only). The first default source, removable.
  Its `featuredApps` are the recommended ones; its news has `localized` texts.
- **News**: the sources' `news`, newest first, a page of Featured; each story a page of its own; each source's
  news on or off.
- **Updates**: only a newer version is an update (S16, `store.newer`); the first row is BariStore itself when a
  newer build is out, as the apps show theirs (E21).
- **Links** (`links.py`, `links.js`): the form is the website's link maker's (`docs/links.html`, Codex's, kept as it
  is): `{ashell|ashellmini|ashellplus}://baristore%20open%20<kind>%20<parts>` or `<kind>.<base64url>`, kinds `source`,
  `app`, `sourceapp`, `ipa`, `certificate`, `sendcertificate`, `sendpairing`, `sendboth` (1.7.6), and those of modules and
  Home Screen icons (`links.KINDS`, `docs/links.md`); addresses https:// only. Nothing is added or installed without a question that names
  it; a link waits for the catalog before it asks (E5); apps that share the link's identifier, or sources that list it,
  are not guessed between: the question names each with its source (owner, LiveContainer + SideStore, Nuvio Enhanced);
  errors show on the page, never in the terminal (E7). On an iPhone a link's command waits behind BariStore's, so the
  bridge replaces a-Shell's `scene:openURLContexts:` while BariStore runs: it takes a set of BariStore's links, or
  `baristore` alone (its Home Screen icon: the store is in front), to the store at once (no command queued) and hands
  anything else to a-Shell's own (S28). On an iPad a link opens a new window: the store brings its window in front and
  closes the new one when it can, else shows the link in the new one (S29).
- **Add IPA** from Files or from a link (downloaded first, then shown).
- **Certificates** (.p12 + .mobileprovision; named "certificates", not "enterprise"): beside an Apple ID or
  instead, several; Install asks which signs. Checked before any password (E10), from a link too. Each profile
  signs every app under its own identifier with the profile's application-identifier, as Feather and zsign do.
  **Keep the original identifier (for notifications)**, on by default (issue 57, S24): the app keeps its own
  identifier; iOS refuses it beside its App Store copy, and the install then offers Install beside it.
  **Extension profiles** of the same team sign the extensions they are for.
- **Use main profile** (issues 26-28): one App ID and profile for an app and its extensions; on at first for a
  free Apple ID, off for a paid one. A refusal by iOS asks: an App ID for each extension, without them, or Cancel.
  App IDs can be reused or typed (an app's Advanced › Reuse an App ID).
- **LiveContainer**: an app or an added IPA sent with `livecontainer://`; LiveContainer2 and 3 made from its IPA
  as LiveContainer makes them (`bundle.livecontainer_copy`). **My Apps › In LiveContainer** reads its apps through
  house_arrest, shows their updates, opens one with JIT (`-selected`).
- **JIT** as StikDebug (`device/jit.py`): without TXM attach and detach; with TXM the app is served by its
  script (universal, legacy, Geode, maciOS, or a .js imported in Options › JIT scripts, run in JavaScriptCore
  through ctypes) until it lets go. `baristore openjit APP` and `baristore openjit lc APP` for Shortcuts.
- **Help**: a report opens a GitHub issue to check and submit, with the log. The log as shown or sent (Log page,
  `baristore log`, report) has no password, token or key; Apple ID, names, team, device's name and UDID, certificates,
  emails, URL queries and home paths are taken out (`doctor.public`). Send logs is on at first; a report then says
  "Logs are being sent" with Continue or Cancel; off, it says the logs are off and offers to turn them on (S32).

### The loopback VPN and the Shortcuts

- **Any loopback VPN** that hands what is sent to 10.7.0.1 back to the device; the website offers **Clash Mi**
  with `docs/loopback.yaml` (mihomo's `tun.loopback-address: [10.7.0.1]`, TCP only, `proxies: []` as Clash Mi
  checks the text for that word, `MATCH,DIRECT`), added with `clashmi://install-config?url=…&name=BariStore`;
  **Add manually ›**, closed, holds the link to paste and the one sentence that LocalDevVPN or another works too.
  Clash and sing-box's App Store builds do not have it.
- **The Shortcuts** begin with iOS's **Set VPN: Connect, Clash Mi** (no Wait: a task asks the loopback for up to 5 s,
  `session.VPN_WAIT`). Refresh all is Execute Long Command `baristore refresh` and Show Notification; Open an app with
  JIT and the Home Screen one are Execute Command with Open the app: Yes.  **Add to Home Screen** (1.5.1, untested on
  device; setup's last screen, in a box with the logo, and those cards; the Shortcut's steps wait under "Show the
  Shortcut"; Refresh stays a Shortcut) is a profile with a Web Clip to `ashellplus://baristore` (mini: `ashellmini`;
  both take `ashell`) or the link `baristore open jit|lcjit ID` (JIT from the page at once; it waits for the loopback
  VPN, a command fails: NO_VPN), given to Safari from a share while a background task (`bridge.keep_running`) keeps
  a-Shell on. Full screen, as LiveContainer's: no Safari prompt. A JIT icon is the app's with a navy bolt in a white
  circle at its top right (`home.badge`).

## a-Shell (facts we rely on)

- No multicast entitlement, no NSBonjourServices; NSLocalNetworkUsageDescription; background audio. No
  notification API for scripts.
- `sh` without `-c` is dash; `sh -c` is ios_system's toy `sh` (no `$(…)`). ios_system joins a command's arguments
  and splits them again: no multi-line `python3 -c`. `tar` is bsdtar. A script piped to `sh` runs in the
  terminal's own shell (a `cd` stays).
- `$HOME` is read-only; Documents, Library and tmp are writable; `~/Documents/bin` is on PATH and a file there
  starting with `#!/usr/bin/env python3` runs through Python. `/var` is a link to `/private/var`: compare paths
  resolved.
- The page lives in a-Shell's own WKWebView ("a-Shell navigator", `internalbrowser URL`), which allows every
  navigation: other apps are opened with `openurl`. It sets `allowsBackForwardNavigationGestures`, adds a left
  edge pan that posts `hideWebView` only where the page cannot go back, reloads the page from its origin every
  time a-Shell comes in front, has no handler for an ended web process, and its navigation delegate no didFail
  (a failed reload leaves the old page). `showWebView` is one global; `hideWebView` hides every window's browser
  (M19). On an iPhone, `ashell://` links queue behind the window's running command (its scene delegate's
  `scene:openURLContexts:`); on an iPad they open a new window.
- `isForeground` from a Python thread always answers 0: after `openurl`, the page's beacon on going hidden says
  that the other app opened. Its web view drops requests it no longer needs: ignore BrokenPipeError and
  ConnectionResetError in the server. On an iPhone a video's `play()` opens the full-screen player unless Picture
  in Picture was asked for first.
- Shortcuts: Execute Command (a SiriKit intent, 10 s, launch included; with Open the app: No it runs while the
  device is locked, issue 33) and Execute Long Command (iOS 27, runs in a-Shell itself as long as it reports
  progress with `progress N/M text`).
- Never `shutil.rmtree` or `tempfile.TemporaryDirectory` in the running store: it hung the whole process on the
  device; `state.remove_tree` deletes name by name, and an update compiles the new build in memory.
- Python 3.13 with every socket option, threads, `http.server`, `ssl`, `ctypes`. UDP to own addresses and the
  subnet broadcast goes; multicast and 255.255.255.255 sends fail; raw IP EPERM. A loopback VPN's utun reflects
  to 10.7.0.1; the device's RemotePairing answers there (usually port 49152, the first free dynamic port at boot)
  with `allowsPairSetup: false`, so the device must tap. A TCP connect through the reflection can reach itself:
  only the device's answer to the handshake counts. iOS answers a few hundred connections to closed ports a
  second: the port search sends at most 250 a second.
- Wi-Fi is any `en` interface with a routable IPv4 address (en2 on some devices; `netinfo._lan`); any utun or
  ipsec interface with an address is a VPN's. Off Wi-Fi the device's lockdown takes no new connection on mobile
  data; it does in Airplane Mode.
- On an iPhone ContentView sets the browser's `frameHeight` at keyboard notes only; `sceneDidBecomeActive` gives the
  terminal the keyboard only if `presentedViewController == nil`.
- WebKit paints in tiles and may leave some unpainted back in front: nothing with a backdrop filter or a blurred
  shadow, and the page is repainted once on its return.

## Pairing (device-proven, iPhone 14, iOS 27.2.1, 2026-11-30)

`docs/pairing.md` explains it with the code; read it before touching `baristore/pairing/`. In short: a DNS-SD
announcement of `_remotepairing-pairable-host._tcp` is sent as unicast datagrams to port 5353 of the device's own
Wi-Fi addresses and the subnet's broadcast, every second while Settings' Developer Mode page is shown
(mDNSResponder takes it only while its own question is open); a new host identity per pairing, goodbyes at the
end and for leftovers at the next start. Pairing needs Wi-Fi and the loopback VPN. The first connection after
pairing is tried three times (a device restored from another one needs it).

## Modules (1.6.6, issue 102; 1.6.8's memory and end untested on device)

`docs/modules/`: the authors' guide, keep it true. One way each:

- **What a module changes of an app** goes through `package.py`: the manifest's (`changes`) and its program's. A
  program with `runtime.access` works inside the task (`programs.py`), in a worker of the page with one door
  (`/api/program`); it has no network, path or key. Two modules at one file, key or option: refused (`Conflict`).
- **No count is limited** (owner, 1.6.8: "24 uygulama limitini kaldır"): only sizes are, for what is held in memory
  (`modules.LIMIT`, `PACK`, `PROGRAM`). A module may be a whole store: long lists are `batched`, an app it offers goes
  to the page once.
- **Memory is BariStore's to manage** (owner, 1.6.8), never the author's: the maximum a program declares is rewritten
  to what the device has (`programs.room`: RAM/8, 256 to 768 MiB, 1 GiB on an iPad; iOS ends a page's process from
  about 1.5 GB on), so `memory.grow` fails and iOS does not. However a run ends, its sandbox ends at once: the worker
  is told so at its next request (410) and closes. WebKit's `Worker.terminate` does not stop a loop inside a program
  (WebKit bug 328618, measured on WebKitGTK 2.52): one that asks nothing within `LET_GO` is ended with the page's
  process (`Bridge.end_page`, WebKit's own `_killWebContentProcessAndResetState`; untested on device), and the page is
  loaded again. A page iOS ended as a program worked ends the task (`Run.lost`), not started over and over.
- **After a reload** the program starts anew; what was asked or done before is answered from the
  journal (`programs.ONCE`).
- **`handles`** leaves out BariStore's own step (rename, icon, extensions). Identifiers, signing and `install.fits`
  (Apple TV, iPad only, the system's version) are never a module's.
- **Its own apps** (`modules.own`): `appActions` are buttons that open the app by a scheme it declares or run the program
  (`buttons.py`; `documents` access: that app's alone, asked once). An option may be `required` there. Where a module
  that changes an app is not its only source, the page asks whose (`askWhere`).
- **`keep_signature`**: installed as it is signed, not refreshed, no Apple ID. App Store IPAs only with their own
  licence: no FairPlay circumvention, ever.
- **Other devices** (`devices.py`): asked once per module, turned off in its settings. Only a paired device on this
  Wi-Fi (`netinfo.beside`) is reached; one that moved is looked for by mDNS and proves its identity first
  (Derrors/iphone-control measured the same check on iOS 27.2.1 and iPadOS 26.7.3; an Apple TV's is unproven, the log
  says "its identity"). An Apple TV takes a new pairing only after it refused
  pair-verify on the same connection (1.6.7; 1.6.6 left that out and none paired). No polling. Their names and UDIDs
  stay out of the log.
- **A module's server is looked up twice at most** (1.6.9, untested on device): Clash Mi's DNS answers with its own
  addresses (fake-ip, 172.19.x.x, on by default over the profile's `dns`), which `http.public_address` took for the
  Wi-Fi's and refused. The real one is then asked over HTTPS (`http.DNS_SERVERS`), must be public too, and is kept for
  five minutes.
- **A repository's module that is here** says Installed and opens its settings; one added from there has to be
  the file whose SHA-256 the repository lists (1.6.9).
- A row's words wrap before they are cut (owner, 2026-12-23): check long names at 320 px.

## 1.7.7 (signing in confirmed on a device, the rest untested)

- **Each anisette identity has a serial number of its own** (issues 188, 190; `anisette.new_serial`): since 2027-01-01 Apple
  answers the number every sideloader shared (`SHARED`) with -20970 for every address. Measured at Apple that day on three
  servers: ten characters of Apple's alphabet 12 of 12 taken, the shared one 0, none -29004. An identity made with the shared
  one goes on with another (`renew_serial`), so nobody signs in again. BariStore's own app name is taken: it stays (pull
  request 189 put it down to the name, and had iLoader's next shared number). The requests say what Apple's own say (`gsa.cpd`), but for the
  routing info (-22405 where it is not the identity's). How to tell a refused client from an unknown address without an account:
  `NOBODY` gets -1 once Apple looks for the account, -20970 before (`refuses_all`); a made-up `@icloud.com` shows -29004.
  The owner signed in with it on 2027-01-01.
- **One identifier many times in a source** (issue 187; `store._tell_apart`): each is an app of its own; names that differ in
  version numbers alone are one app, whose newest is its update. Installed ones move to their key once (`moved_key`).
- **A page that went black** (issue 186; `Web.watch`): the own view is looked at with no stop seen too, once it asks nothing for
  8 s with a-Shell in front (`Bridge.active`).
- **Room under the page** (issue 185, iOS 18.7; `Bridge.fit`): measured 84 pt, most likely a bar of a-Shell's keyboard in the
  `keyboardLayoutGuide`; not proven. Only a page that finds the room asks for it.
- **A VPN whose own address is 10.7.0.1** (issue 184) is said, in place of "Restart the device". **A web page in place of an IPA**
  (issue 177: Google Drive's limit, HTTP 200) too.
- **Remote endpoint** (issue 179; owner; `session.remote`): tried before it is kept; its dynamic ports are never searched. Wi-Fi only.
- **Wi-Fi on en2** (issues 30, 180; owner, 2027-01-01): not planned. Pair-verify works and the device opens its tunnel's port, and no
  connection to it arrives ("Did not receive a connection from host within 15 seconds"), with SideStore too. No project has a
  fix that was proven.

## 1.7.6 (Open with a-Shell confirmed, the rest untested on device)

- **Open with a-Shell** (issue 168; Options, off at first; owner: a switch, never a command to type): `baristore --opening` in
  a-Shell's `.profile` (`ashell.set_opens_store`, that line alone). a-Shell runs `.profile` before a window's own command, so
  the store must not run inside it: `main.opening` gives the window `baristore` through the bridge (`Bridge.run_command`,
  a-Shell's own ExecuteCommand activity) and ends; in a Shortcut's or a link's window (told by the App Group folder it starts
  in) and beside a running store it does nothing.
- **Links that send** (`links.SENDS`, `App.link_send`): another app's address with SideStore's placeholders, to an app's own
  scheme only (`NOT_APPS`). Always asked, the scheme named; what goes is in neither the page nor the log.
- **A capability an app came signed with is asked for** (issue 175; `install.came_with`, `wanted_capabilities`,
  `portal.add_capabilities`): Apple's own list says which entitlement each stands for; one it refuses leaves the others.
  `NOT_ASKED` are those that need something set up, or that free teams never get.
- **A custom App ID for a certificate** (issue 173; `Reuse.typed`), used as typed. **Refresh sources** in Sources and All apps
  (issue 171). **Search on the keyboard hides it** (issue 170).
- **listTeams' HTTP 403** (issue 176): Apple's, for the account; iLoader (713, 1034, 313) and siboot (11) get the same with
  every anisette server. No cure is known; the page says to try another Apple ID.
- **The website** (owner, 2026-12-31): What's new holds 1.7 and later only, older things belong in What it does; News lists the
  releases from main's `changes.json`; Documents links every guide. Keep both short.

## 1.7.5 (untested on device)

- **A new anisette identity is made with a serial number** (issue 167; SideInstaller 2.7.3 and iLoader 2.4.7 found it): Apple
  refuses those made without one with -29004. It is kept with the identity; one from before goes on without. Ten identities
  in all (`gsa.IDENTITIES`). Which number: § 1.7.7.
- **Top supporters** lists 20 (owner). Its Worker is `barismd-supporters`: it and the Buy Me a Coffee levels are for all of the
  owner's projects.
- A right password refused with -22406 (SideInstaller 282) is something else; its cause is not known.

## 1.7.4 (untested on device)

- **Pictures are looked at again** (issue 159; `icons._look_again`): a source changes an icon and keeps its address, and
  both BariStore and the web view kept the old one. One that is shown and whose address last answered a day ago is asked
  for again behind the one kept (ETag, else its SHA-256, in `<picture>.seen`), one at a time. The page's addresses have
  `icons.changes()` in them (the run's stamp, how often that picture changed): without it WebKit shows its own copy,
  after Clear cache too.
- **A copy replaced is signed by the Apple ID that signed it** (issue 160; `App.work_for`), as an update from My Apps is;
  `replacing` forgot its team, so another Apple ID asked for its App ID, and a certificate's app replaced by itself
  left My Apps. One whose Apple ID is not here is installed beside it, and the page says so. That issue's
  "Failed to make staged background update live" is, most likely, iOS's limit of 3 apps by free Apple IDs, its words lost: installd (read
  in 26.1's decompiled code, not on a device) counts the apps it marked (`com.apple.installd.validatedByFreeProfile`) again
  as it puts an update in place, refuses one that is not marked when 3 are, and answers with that text alone. Any
  other failure of that step has the same text, but the reporter had 11 such apps and lara-f2, which takes the marks off
  with an exploit. Not BariStore's to fix.
- **No itms-services for certificates** (issue 161; owner, 2026-12-29): the device is needed for everything else anyway,
  and a second way to install is complexity. Not planned for now.
- **Every app group an app came signed with** (issue 156; `install.groups_for`), as SideStore gives them; only the first was
  before. LiveContainer + SideStore gets AltStore's beside SideStore's, which stays first: LiveContainer's apps are in it.
  Plain LiveContainer keeps its own alone: another would move its apps. Apple's assignment replaces what the App ID had, so
  all go in one request. The issue wants it for GestaltX, which uses an exploit; BariStore does nothing for that itself.
- **Each source's own icon** (issue 154, pull request 155, AadityaJain-Dev): `iconURL`, else ESign's `META.repoIcon`.
- **Top supporters** (Options › Support BariStore): "Anonymous" is in the page's language, and a name stays beside its
  number in Arabic. The list is made on the `lists` branch, whose README says how; Buy Me a Coffee's monthly levels ($3,
  $5, $10; owner, 2026-12-29) have no rewards. The order is by everything one gave, monthly support too (owner, 2026-12-29), and it is
  made again every two hours: a run starts the next one after the environment `every-two-hours`' wait timer, as GitHub's
  schedule comes 4 to 20 hours late.
- **Vietnamese** (pull request 151, nhphuc09): checked for its keys, placeholders and names, not by a second native speaker.
- Refused: YTKACE in BariStore's source (issue 157; owner, 2026-12-29): only the tweak is open source, not the YouTube app in
  its IPA. A refresh without the loopback (issue 158), as 97: no exploits.

## 1.7.3 (untested on device)

- **Add .dylib** (issue 144; Advanced; `libraries.py`): for an Apple ID and a certificate alike, kept in the app's options
  (`Options.libraries`), so an update adds them again; the kept IPA stays without them. An app never goes out with one
  that would end it as it opens: what each needs is looked for among those added, in the app and in iOS (dyld asked:
  `in_system`), else the install says what is missing. BariStore ships no hooking library: the user adds one (ElleKit).
  The load command asks for no version: before iOS 12's SDK dyld refuses a tweak's 0. Not for Install to LiveContainer.
- **An app several sources list shows what each version's source says** (issue 146, pull request 147, AadityaJain-Dev;
  `store.as_shown`, `asShown`): the catalog's app is the first source's, `by_source` holds only what another says
  differently. An installed app's page opens on its own source's version.
- **Increased Memory Limit asks for Extended Virtual Addressing too** (issue 140), in one request: naming one alone can
  take the other off the App ID. Apple refuses the second to a free team (others measured HTTP 403), then the first
  goes alone. An extension with an App ID of its own that came signed with either (LiveContainer's LiveProcess) gets
  them as well.
- **A nightly without its IPA is kept in BariStore's source for two days** (issue 141, `build.py` on `altsource`): on
  2026-12-27 LiveContainer's upload failed halfway and the next run of the schedule came seven hours later (GitHub
  delays it by 3 to 7 hours). A nightly has no SHA-256 there, as its file changes at the same address in between.
- **Deleting off Wi-Fi** (issue 149): only the device is needed, so it goes JIT's way (`App.near_device`): asked for
  Airplane Mode on mobile data, nothing asked in Airplane Mode.
- Refused: watch-only IPAs (pull request 137): BariStore's list, refresh and profiles are of apps on the device. A
  module cannot do it either: none reaches the watch.

## 1.7.2 (untested on device)

- **A library whose signature is not its end is signed** (issue 133, `codesign.code_end`): what stands behind the last
  piece a load command names is dropped; a file cut before it is refused.
- **A Mac's "._" files are left out** (issue 135, `bundle._of_a_mac`, told by their content): iOS takes `PlugIns/._X.appex`
  for an extension, and BariStore then asked about the main profile.
- **arm64_32 is kept and signed** (pull request 134, nuan4q; 4 KiB pages): a watch from Series 4 on takes an app whose own
  program has it (`watch.oldest_model`). Install on Apple Watch stays off at first; the pull request's on was not taken.
- **A quick refresh looks at the device's app first** (issue 127, `install.unfit`): another folder than BariStore's
  install left (`Installed.path`), or a signed capability or app group the new profile lacks, means signing again. What
  the device does not say changes nothing. `ProfileValidated` is only logged: what it means of an app whose profile
  was renewed is not known.
- **The watch app is renewed by a refresh** (`App.refresh_watches`): signed again, sent to the watch alone; a failure is
  a note, never a failed refresh.
- **My Apps' date is the app's own profile's** (issue 116), not the earliest of its extensions'.
- **Without the loopback VPN** (issue 131) an install or an update from the page downloads and signs first
  (`Job.later`, `Job.vpn`, `App.after_vpn`); `Job.cellular` is mobile data alone. A refresh, a Shortcut and an unpaired
  device fail at once, as before.
- **Anisette errors are whole sentences** (issue 132, `anisette.words`); each server's own words are in the log. A chosen
  server is asked twice, the second time for twice as long.
- **tvOS profiles** of a certificate (issue 129, `Enterprise.for_tv`) sign for a module's Apple TVs.
- Refused: a refresh on mobile data by a Shortcut (issue 128, as 67): the device takes no new connection there.

## 1.7.1

- **Install on Apple Watch** (pull request 115, ivan-leschinsky; `device/watch.py`): an install option, and its default in Options ›
  Install options, off at first (owner, 2026-12-26: shown on an app's page only where the app has a watch app), as a watch
  app takes App IDs of its own. The way to the watch is proven on an Apple
  Watch Ultra 2 by its author; the option, the model check and the messages are untested on device. A watch that does not
  run the app's code is told so before it is asked to trust.
- **`tests/test_regressions.py` looks up every name taken from a module** (issue 124: 1.7.0 shipped without
  `crypto.aes_gcm_open`; the tests had replaced `gsa.app_token`). A step only Apple can end gets a test of its own.

## 1.7.0 (untested on device)

- **Apple's sign-in** (issues 118, 121): since 2026-12-25 GrandSlam answers a password exchange that names no app with
  -20970, so BariStore names one (`gsa.APP`); most new anisette identities then get -29004 (§ 1.7.5).
- **Several Apple IDs** (`accounts.py`): settings' `account` is the one in use; a task works as the one whose team
  signed the app (`App.account_of`, `work_as`), in memory only, and `spawn` goes back to the one in use however it ends.
  What an Apple ID keeps is named by `state.mine`, never `state.path`.
- **A Shortcut on a module's devices**: `baristore refresh MODULE` is BariStore's own work, none of the module's program
  (programs need the page, which iOS does not run while locked). Only with the module's Run without asking, off at first
  and kept over its updates; that switch also skips Review actions for a Shortcut's `baristore module ID COMMAND`, never
  for a link.
- **Old profiles** (issue 117): once new ones are installed, the same App ID's older ones of that team are removed
  (`install.tidy_profiles`).
- **iOS 17.4 to 26** (issues 16, 59, 92, 120; owner, 2026-12-26: asked for, no longer later work). Only the pairing
  differs: Settings pairs with an app since iOS 27, so below it a computer makes the remote pairing file (idevice_pair)
  and `App.import_pairing` keeps it once the device took it. A lockdown file is refused, never converted. Below 26.4 the
  JIT disk image is the personalised one (`mounter.py`; its ticket is proven at Apple's server for A10 to A16 with a
  made-up ECID, the mounting is not). Execute Long Command is iOS 27's: below it the Shortcuts are Execute Command with
  Open the app: Yes. Below 17.4 setup refuses. A new pairing is still the first thing offered on iOS 27; a file that is
  there already is a small link under it (owner).
- **From SideStore** (`links.sidestore_url`, `App.ask_sidestore`): its certificate (Options › Apple certificates; the
  Apple ID in use has to list it) and its pairing file (0.6.4 or newer; older ones do not read `urlname`), handed over by
  SideStore opening a `baristore open sidestore …` link with a one-time key. Neither goes to the page or the log.
- **Sign in again** is offered (a task's button, `SignInNeeded`) only when the saved sign-in is over: Apple ended it, or
  servers that answer refuse its identity; never for a server, a network or an HTTP 503 (owner, 2026-12-26).
- **`baristore/switch.py` is an empty file kept for one release**: the stores of 1.5.2 to 1.6.9 refuse an update without
  it (their own `validate.REQUIRED`). 1.7.0 no longer asks for it: delete it, and its line in `test_regressions.py`, in
  the release after 1.7.2 (1.7.1 and 1.7.2 came within days, before most had 1.7.0). Any file taken out of the package needs such a release first.
- **No Telegram community** (issue 114; owner, 2026-12-26): no time to moderate one. Do not propose it.
- **What's New** (issue 111): `changes.json` holds each version's news in every language, one plain sentence each: write
  it with every release, under the base version (its alphas show it too).
- `baristore expiry [--json]` (issue 65) is all a widget can have: a-Shell gives scripts none.
- The keyboard's layout (issue 104) is iOS's choice: a page cannot set it.

## 1.6.4-1.6.5 (87 and 89 confirmed, the rest untested on device)

- **Remove extensions takes the watch app too** (`bundle.REMOVABLE`): iOS refuses its Siri without the app's.
- **The TCP stack answers keepalives** (issues 87, 94). An install whose answer was lost is looked for on the device
  (`install.landed`) before it is called failed.
- **Profiles are read from the device** (issue 89): another tool's refresh changes the date My Apps shows.
- **Proxy** (issue 98; `http.dial`): kept only once it connects (`http.try_proxy`).
- **No loopback-free mode** (issue 97, owner, 2026-12-23): it needs an exploit, and BariStore uses none. Do not work on
  it.
- `hideWebView` takes every window back to its terminal; accepted (S20, M19). No fullscreen API (S7).
