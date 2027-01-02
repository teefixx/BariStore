# How BariStore works (a-Shell)

BariStore does on one iPhone or iPad what sideloading tools do from a computer: it pairs with the device, signs
apps with your Apple ID and installs them. This build runs in [a-Shell](https://apps.apple.com/app/id1473805438)'s
own Python 3.13. Pairing in detail: [pairing.md](pairing.md); the Shortcuts: [shortcut.md](shortcut.md).

- [The pieces](#the-pieces)
- [Install and start](#install-and-start)
- [The store page](#the-store-page)
- [Behind other apps: Picture in Picture](#behind-other-apps-picture-in-picture)
- [Reaching the device: a loopback VPN](#reaching-the-device-a-loopback-vpn)
- [Pairing](#pairing)
- [A session with the device](#a-session-with-the-device)
- [Apple ID and certificates](#apple-id-and-certificates)
- [Installing an app](#installing-an-app)
- [Refreshing](#refreshing)
- [Sources, updates and other apps](#sources-updates-and-other-apps)
- [Links](#links)
- [JIT](#jit)
- [Where things are kept](#where-things-are-kept)
- [Safe by design](#safe-by-design)
- [Free Apple ID limits](#free-apple-id-limits)
- [Tests](#tests)

## The pieces

| Piece | What it is | What BariStore uses it for |
|---|---|---|
| a-Shell or a-Shell mini | A terminal app on the App Store (holzschu/a-shell), and its smaller build | Runs BariStore's Python, shows its page in a web view of BariStore's own, opens other apps' links |
| A loopback VPN: [Clash Mi](https://apps.apple.com/app/id6744321968) with BariStore's profile, or LocalDevVPN | A VPN that hands `10.7.0.1` back to the device | Lets BariStore reach the device's own developer services |
| Apple's servers | Sign-in and developer services, as Xcode uses them | Certificates, App IDs and profiles for your apps |
| An anisette server | Device-identity data Apple's sign-in asks for | Signing in with your Apple ID |

a-Shell's Python has threads, every socket option, `http.server`, `ssl`, `cryptography` (3.4.8) and Pillow, and
it runs a-Shell's own commands for `subprocess` (`ifconfig`, `internalbrowser`, `openurl`, `isForeground`).
BariStore uses nothing else: no package is installed with pip.

**a-Shell mini** is the same app without the big extras (TeX, Node, clang, the science packages). Read in
holzschu/a-shell (2026-12-01): the same code sets `TERM_PROGRAM=a-Shell` and runs `internalbrowser`, `openurl`,
`isForeground` and the Shortcuts' Execute Command; its Python is the same 3.13 with `cryptography`, but without
Pillow. There BariStore keeps pictures as they are (screenshots too), makes Apple's CgBI icons plain itself, and
reads and sizes the icon you choose with `png.py` (its own PNG code). It names the app as the device does
(`APPNAME`): "On My iPhone › a-Shell mini" in Files, for one.

## Install and start

```sh
curl -fsSL https://barismd.github.io/BariStore/install.sh | sh
```

`docs/install.sh` (the website serves it) downloads main's tarball, puts the `baristore` package in
`~/Documents/.baristore/app` (in one move: a failed download leaves the installed one as it was) and the
`baristore` command in `~/Documents/bin`, where a-Shell looks for commands; a file there that starts with
`#!/usr/bin/env python3` runs through Python. Then `baristore` opens the store. Outside a-Shell
it installs nothing and says where BariStore runs.

| Command | |
|---|---|
| `baristore` | the store (or, when one runs, its page) |
| `baristore refresh` | Refresh all, without the page (or in the running store); one line of answer |
| `baristore refresh MODULE` | the apps on a module's devices |
| `baristore expiry [--json]` | when each app expires |
| `baristore openjit APP [script]` | an app with JIT |
| `baristore openjit lc APP [script]` | an app inside LiveContainer with JIT |
| `baristore update` | the newest build |
| `baristore log` | the log and a short report, for help |
| `baristore --version` | |

Before the first pairing the first start sends one mDNS question to this device's own Wi-Fi address, so iOS asks
for Local Network access while a-Shell is in front; refused, the terminal says where to allow it.

## The store page

`baristore` runs the store in its a-Shell window: a small HTTP server on a port of `127.0.0.1`, under an address
with a random key, shown in a web view of BariStore's own, over a-Shell's window (iPhone and iPad; untested on an iPad), which UIKit
sizes above the keyboard and turns with the device. a-Shell's own web view (`internalbrowser`, its navigator bar
hidden) shows it only where the own view cannot be presented. The page asks for the store's state about
once a second and sends what you tap as actions. Long work runs as the one task at a time, on a thread of its own;
the page shows its steps in a square in the middle and asks its questions (a code, a choice) in alerts, and keeps
answering meanwhile. Every task has **Cancel**: the task stops at its next step, and what it already did stays
(an app that was being installed when Cancel came is installed to the end, as a half-sent install would be
worse).

- **Open with a-Shell** (Options, off at first): `baristore --opening` in `~/Documents/.profile`, which a-Shell runs in each
  new window. It starts the store in the first one, and does nothing in a window a Shortcut or a link opened or beside a
  running store.
- **Quit:** Options › Quit BariStore, or `quit` typed in its window, or a swipe to the right on the exit screen (below); `log` prints the log. An empty line does nothing: a Shortcut can send one
  after its command.
- **Typed again** (in another window, or from the Shortcut), `baristore` only shows the running store's page.
  `~/Documents/.baristore/running` says where it answers, and the next run answers there too: a page left open, or
  one a-Shell restores after iOS ended it, finds it again.
- **The listener is made again** when it stops answering (iOS takes a suspended app's sockets): the store asks its
  own address every 3 s, and two misses in a row make a new listener on the same port. A check that hung counts
  as a miss, not as a suspension. The page shows "Reconnecting…" meanwhile and goes on by itself.
- **After an update** the store starts again into the new build, in the same Python, at the same address
  (`launcher.py`): the page says "Updated to …" and reloads. If the new build cannot start, the log says why;
  typing `baristore` starts it.
- **Its look** is iOS's own: grouped lists, large titles, a tab bar that floats on a tab's home (a sidebar on an
  iPad), pages that slide in. A tab tapped opens at its home. Nothing is blurred (WebKit draws a blur again at
  every frame). A press sinks what is tapped; the tab bar's lens can be held and slid to another tab. Options ›
  Appearance › Black background puts dark mode on pure black (OLED). The logo is a PNG (`logo.png`, 512 px, made
  from `logo.svg`); `icon.png` is the same without its rounded corners (iOS rounds it), the icon of a Home Screen Shortcut and of the profile's Web Clip.
- **Swipes.** On a page, a swipe toward the back from anywhere, the screen's edges too, goes back one page,
  however the page was opened (a tap, a link, a Shortcut), with the page under it drawn from the first frame
  (each page is a layer of its own, kept with its scroll). A finger a little off, up or down, does not move it.
  At a tab's home only a swipe from the back side's edge does something: the page's own code slides the store
  away to the exit screen ("Are you sure you want to quit BariStore?"); any other swipe there does nothing. On the exit
  screen, a red half-circle, Quit, at the screen's left edge (swipe to the right, or tap): BariStore quits and
  a-Shell's terminal comes back; a green one, Go back, at the right edge (swipe to the left from anywhere, the edge
  too, or tap): the store. Nothing moves while an alert, a menu, a question, a task's square, pairing or the
  screenshots are open. What moves sideways itself (a source's row, the tab bar, a slider) keeps its swipe. BariStore's
  Python runs inside a-Shell's process, so `bridge.py` presents the page's web view over a-Shell's window through the
  Objective-C runtime (ctypes, on the main thread), with WebKit's own swipes off (the edges are the page's). Only where
  that cannot be (no runtime, a failed step) the page is shown in a-Shell's browser: the bridge then hides its bar,
  clears its history before the page so that the exit screen is the first entry (whose edge swipe a-Shell takes to its
  terminal), and with it WebKit's swipe brings the exit screen at a tab's home. It puts all of it
  back when BariStore quits. What the page keeps for the session belongs to its run: BariStore started again
  opens at Featured, never at an exit screen left from the run before.
- **Coming back is the same every time** (the one protection against a white page): a-Shell loads the page again
  each time it comes in front. The page paints its background first, then draws what it kept for the session
  (the tab, its pages, where each was scrolled, BariStore's last state and catalog) before it asks BariStore for
  anything; the store makes its listener again at once after a stop, and loads a page that asks nothing within
  1.5 s again.
- **Help** (Options › Help): a report opens on GitHub with the log. The log (Log page, `baristore log`, report) leaves out
  passwords, tokens, keys, the Apple ID, names, team, device's name and UDID, certificates, emails, URL queries and home paths; before it goes the page says "Logs are being sent" (Continue or Cancel),
  and with Send logs off it says the logs are off and offers to turn them on.

## Behind other apps: Picture in Picture

iOS stops a-Shell seconds after it leaves the screen unless it plays something. Two tasks go on behind another
app: **pairing** (Settings is in front) and **Install to LiveContainer** of an IPA you added (LiveContainer
downloads it from BariStore). Their tap starts a Picture in Picture: a canvas drawn by the page, played as a muted
video. It keeps a-Shell running and shows how the task goes: where to go in Settings, the pairing code, "Paired";
LiveContainer receiving the app with a progress bar. It closes a few seconds after the task ends; Cancel ends the wait. No sound is played for them. WebKit pauses the video when a-Shell
leaves the front: a muted video may play again without a tap, and the page plays it again at once. When iOS closes
the Picture in Picture (back in a-Shell), the task's square offers **Show Picture in Picture** to start it again.
Serving an app's JIT on a device with TXM goes on behind that app too, after its task: silent audio keeps a-Shell
running then, with no Picture in Picture ([JIT](#jit)).

a-Shell's web view plays video only full screen on an iPhone, so Picture in Picture is asked for on the paused
video first and then it plays, both inside the tap ([pairing.md §9](pairing.md#9-picture-in-picture-and-keeping-a-shell-running)).

Every other task needs a-Shell in front. BariStore notices a stop afterwards (a one-second ticker whose second took
5 s or more): the log says so, and a task that failed meanwhile says why. A stop with no task cut short needs no
notice.

## Reaching the device: a loopback VPN

An app cannot talk to its own device's developer services directly: they listen on the device's network side.
A loopback VPN hands every packet for `10.7.0.1` straight back to the device with source and destination swapped.
So a connection to `10.7.0.1` reaches the device's own services as if from another computer on the network.

LocalDevVPN did only this; it left the App Store on 2026-12-10 (who has it keeps it). Proxy apps do it with a rule
for `10.7.0.1`: [Clash Mi](https://apps.apple.com/app/id6744321968) (free, open source, the mihomo core) with
BariStore's profile, [`docs/loopback.yaml`](loopback.yaml): mihomo's `tun.loopback-address`, which hands back TCP
for `10.7.0.1`, and no proxy (BariStore's page and website add it with Clash Mi's `clashmi://install-config` link).
Karing and sing-box have the same `loopback-address`; Surge, Shadowrocket and Quantumult X reflect every
packet. Clash, which BariStore used before, took its loopback out on 2026-12-11.

**The reflector need not run on the device.** What counts is that the packet itself comes back into iOS's own network
stack: sent to `10.7.0.1`, returned with source and destination swapped (or, as the device's pairing service
refuses its own address as a source, with the destination changed to the device's address and the source to
another one). A router can do that, and so can another machine behind a VPN that carries packets as they are, such as
Tailscale's or WireGuard's own app ([a GL.iNet router](https://github.com/PatrickPro/glinet-app-sidestore-loopback) and
[a small server](https://github.com/huchunju1/baristore-loopback) are such setups by others). A proxy app that ends the TCP
connection in a stack of its own and opens another one from there cannot: the device never sees the packet. Loon
does so with a remote node, and without its IP rewrite.

A reflector that answers at an address of its own, rather than at `10.7.0.1`, is named in **Options › Loopback VPN ›
Remote endpoint**: an IPv4 address or a name, with the RemotePairing port if it is known. BariStore then uses it in place
of the loopback VPN, for the pairing service and for the tunnel. Each session's tunnel has a port the device picks anew,
so the endpoint must carry every TCP port unchanged: one forwarded port is not enough. It is kept only once the device
was reached through it. The device still needs Wi-Fi.

A VPN must not give the device `10.7.0.1` as its **own** address: what is sent there then never leaves the device, and its
services refuse it. LocalDevVPN's tunnel IP is `10.7.1.1`, its device IP `10.7.0.1`.

Before each connection BariStore checks both: Wi-Fi from `ifconfig` (an `en` interface with an IPv4 address: usually
en0, on some devices en2; a-Shell can run it at any time, so joining Wi-Fi later needs no restart), then, at once,
a datagram from a port of its own to that same port at `10.7.0.1` and a TCP connection to `10.7.0.1` on the port
of a listener of its own: either comes back only through a loopback VPN.

**Off Wi-Fi.** On mobile data the VPN answers but the device takes no new connection; in Airplane Mode it does,
and Apple cannot be reached. A task started on the page asks once: **No Wi-Fi**, join Wi-Fi or **Continue on
mobile data** (Try again looks for Wi-Fi again). Then BariStore does everything with Apple and the downloads on
mobile data (several apps are all signed first), asks you to **turn on Airplane Mode** for the step on the device
(the loopback VPN still carries it there), and waits for it (or for **Check**, if it is not noticed).
After the IPA transfer and the Install command, **turn off Airplane Mode** so iOS can finish online.
BariStore keeps listening for the result and checks the connection again before sending the next app. A step that needs the internet again in Airplane Mode (a follow-up such as giving
LiveContainer its certificate, when Apple must be asked) asks you to **turn off Airplane Mode** first. JIT and
deleting an app need only the device: in Airplane Mode they ask nothing. Pairing, the Shortcuts and BariStore's own checks ask
for Wi-Fi (pairing cannot work without it: § Pairing).

**On Wi-Fi without the loopback VPN** an install or an update started on the page does not stop: iOS runs one VPN at a
time, and some reach GitHub only through another. It downloads and signs first, then waits at **Connect the loopback
VPN** and goes on once it answers. With the loopback VPN on from the start the device is reached first, as always. A
proxy (Options › Proxy, HTTP or SOCKS5) needs no change of VPN at all.

## Pairing

a-Shell has no multicast entitlement. BariStore announces itself as a pairable host
(`_remotepairing-pairable-host._tcp`) with unicast datagrams to port 5353 of this device's own Wi-Fi address, the
Wi-Fi subnet's broadcast address and the Wi-Fi interface's IPv6 addresses, every second while Settings looks: mDNSResponder takes
them into its cache and Settings › Privacy & Security › Developer Mode lists **Pair with BariStore**. You tap it and
enter the passcode; the device connects, and BariStore makes a 6-digit code (shown in the Picture in Picture and on
the page). Both sides run SRP pair-setup with it and keep each other's Ed25519 keys. Three tries, each with a new
code. Below iOS 27 Settings pairs with no app: there a computer makes the pairing file, once
([how](pairing.md#below-ios-27-a-file-from-a-computer)). Everything about it: [pairing.md](pairing.md).

## A session with the device

Each time BariStore needs the device (install, refresh, the app list, JIT), it opens a session:

1. **Pair-verify** with the RemotePairing service at `10.7.0.1`: usually port 49152; otherwise the port found last
   time, then the port the device's mDNSResponder gives for `_remotepairing._tcp` (as StikDebug finds it), then
   (on Wi-Fi only, where a closed port refuses at once) every other dynamic port, as fast as iOS answers (a minute
   or two; the task shows how far). Only an answer to the handshake counts: the loopback VPN hands a connection
   to 10.7.0.1:P back to the device's own port P, so a socket can reach itself. A knock nothing answers means
   the VPN is not carrying it and ends the search at once. Restarting the device gives the service 49152
   again.
2. **The tunnel:** the device opens a listener; BariStore connects and speaks TLS 1.2 with the pair-verify secret
   as its pre-shared key (its own TLS-PSK, `device/tls_psk.py`: Python's `ssl` has no PSK client), then the
   CDTunnel handshake. Inside the tunnel travel raw IPv6 packets.
3. **TCP inside the tunnel:** BariStore's own TCP stack (`device/tcp.py`, window scaling, retransmission) opens
   connections to the device's services through those packets.
4. **RemoteServiceDiscovery:** over RemoteXPC (XPC messages over HTTP/2) the device lists its services.
5. **Services:** AFC (files; the IPA to install, 1 MiB at a time), installation_proxy (installs, the app list),
   misagent (profiles), house_arrest (an app's folder: pairing files for other tools, LiveContainer's sources),
   lockdown (Developer Mode), CoreDevice's app service, debugserver and cryptexd (JIT).

A session stays open while BariStore runs and is checked before it is used again.

## Apple ID and certificates

- **Sign-in** with Apple's GrandSlam service: an SRP proof made from your password, so the password itself is never
  sent, then the two-factor code. The code goes to your Apple devices or a trusted number; the page offers every
  other way (each number texted or called, the devices, the same way again). An Apple ID with no second factor
  (`au=repair`) is signed in at once. Apple also asks for anisette data, the identity of the "computer" signing in,
  which an anisette server makes from a random identifier; it never sees your Apple ID. The sign-in names the app it
  is for, as Xcode's does: since 2026-12-25 Apple answers one that names none with -20970. Apple refuses identities
  that come without a serial number (-29004), and since the turn of 2027 the one number most sideloading tools shared
  (-20970), so each identity has a made-up one of its own.
- **More than one Apple ID** (Options › Apple ID › Add another Apple ID; `accounts.py`): each keeps its own session,
  team, key and identity. The one in use signs what you install; every app is refreshed, updated and replaced with the one that signed it.
- **Developer services**, the free provisioning Xcode uses: BariStore registers the device, gets a development
  certificate (the key is made on the device and never leaves it), registers App IDs and app groups, and gets
  provisioning profiles.
- A free Apple ID has room for one development certificate. To use BariStore on a second device with the same
  Apple ID, export the certificate there and import it here (Options › Apple ID › Certificates). **Export to
  BariStore on another device** makes it a `.bscert`, the same file: sent by AirDrop, a `.p12` opens in Settings as
  a profile to install, a `.bscert` stays in Files.
- **A certificate instead** (setup's last link, Options › Certificates, or a link): a .p12 and its
  .mobileprovision, an enterprise one or another.
  BariStore checks they belong together, are not expired and cover this device, then signs every app with that
  profile and its entitlements, asking Apple nothing (`enterprise.py`). Apps keep BariStore's identifiers (under its prefix for a
  `TEAM.prefix.*` profile); a profile for a single App ID signs every app and its extensions with that App ID, as
  Feather does. Apps last as long as the profile; Refresh all only signs again apps that an Apple ID's
  certificate signed before: they are installed anew beside their old copy, which you delete.
  - **Keep the original identifier (for notifications)**, on at first: an app a certificate signs keeps its own
    identifier, so its push notifications come. iOS lets no copy of it in beside its App Store copy; when that is
    on the device, the install says so and offers **Install beside it** (under BariStore's identifier).
  - **Extension profiles:** a certificate's page takes more profiles of the same team; an extension whose App ID
    one of them is for is signed with it, the others with the certificate's own profile.
  - **Apple TV:** the same page takes tvOS profiles of the same team and certificate. The apps of an Apple TV a module
    pairs are signed with the one that lists it, a wildcard's before one App ID's, and last as long as it does. This
    device need not be in them.

## Installing an app

1. **The IPA:** downloaded from its source, added from Files (the page sends it; BariStore writes it as it
   comes) or from an https:// link (downloaded first and shown before anything is installed), and kept in
   `~/Documents/.baristore/ipas`. A download is whole by its length, its published SHA-256 and the end of its zip.
2. **Apple, once per task:** the certificate, the device registration, the team's App IDs and the device's apps,
   asked at the same time.
3. **Reading:** the IPA stays in its file; BariStore reads its zip directory and each file of `Payload/` once (the
   app; an App Store IPA's metadata stays out, as other installers leave it).
4. **App IDs and profiles:** with **Use main profile** (on at first) one App ID for the app, whose profile also signs
   its extensions, each under its own identifier, as SideStore's "Keep App Extensions (Use Main Profile)" does;
   without it one App ID per app and per extension. Your team's identifier is appended; an App ID is reused when it
   exists, new when not; the app groups it came signed with, all of them, and Increased Memory Limit (with Extended Virtual Addressing, which Apple
   refuses a free team) when needed, and the other capabilities the app came signed with, where Apple allows them; then a
   profile for each. If iOS refuses the extensions on the app's profile,
   BariStore asks: an App ID for each, without extensions, or cancel.
5. **Added libraries:** Advanced › **Add .dylib** puts your own arm64 libraries in the app's `Frameworks` and makes the
   app load them, with an Apple ID or a certificate alike (`libraries.py`). iOS closes an app at once when a library, or
   one that library needs, is missing, so BariStore looks for each first: among those you added, in the app, in iOS. What
   it finds in the app is named where it is (a tweak names a jailbreak's folders; CydiaSubstrate, libsubstrate.dylib and
   ElleKit's libellekit.dylib stand for each other); what it finds nowhere it asks you to add. They are kept, so an
   update adds them again.
6. **Signing,** deepest bundle first: identifiers, Info.plists and profiles; each binary's 16 KB pages hashed into a
   CodeDirectory, with requirements, entitlements and a CMS signature made with your certificate's key; each
   bundle's `_CodeSignature/CodeResources`. A binary goes straight from the original IPA into the signed one as it
   is signed, so a big app needs little memory.
7. **Packing:** changed files are compressed into the signed IPA; the others are copied over still compressed.
8. **Installing:** AFC sends it to the device and installation_proxy installs it over the app that was there, so its data stays.
9. **Its Apple Watch app,** with Install on Apple Watch on in the app's options (off at first, as it takes App IDs):
   the watch is registered with your team, and the watch app gets an App ID and a watchOS profile of its own, with Use
   main profile too. watchOS does not take a free Apple ID's app from the device's Watch app, so BariStore sends it to
   the watch itself (`device/watch.py`): companion_proxy forwards the watch's lockdown, you tap **Trust** on the watch
   once, and its streaming_zip_conduit installs the app. Series 9, Ultra 2, SE 3 and newer run its arm64 code; Series 4
   to 8 and the older SE only arm64_32, which not every app has: then the answer says so.
10. **Afterwards:** SideStore, AltStore and StikDebug get the pairing file in their folder, and LiveContainer can get
   the certificate for its JIT-less mode.

## Refreshing

A free Apple ID's profiles last 7 days. **Refresh all** (My Apps, `baristore refresh`, or the Shortcut):

- An app signed with the certificate BariStore still has only needs new profiles: Apple makes them and misagent
  installs them. Nothing is downloaded, signed or sent, and it takes seconds. BariStore looks at the app on the device
  first: one that another tool installed again, or that is signed with an app group or a capability the new profile does
  not have, is signed again instead.
- An app whose App ID expired, or that is signed with another certificate, is signed and installed again over
  itself from the kept IPA. Its data stays. A refresh never changes an app's version: an IPA that was cleared is
  downloaded again only when its source still lists the version installed, and the download is checked against
  the version and build the app was signed from (an address whose file changed, as a nightly's does, gives
  another version). When the version is gone, the app is left as it is and the answer says to update it.
- A free Apple ID's Apple Watch app has its profile inside, on the watch: once it has less than four days left it is
  signed and sent to the watch again. The device's app is left alone; a watch that is locked or away is said, and
  the app counts as refreshed.
- **Sign again** (My Apps › an app) signs and installs the whole app from the kept IPA at any time.
- Apps deleted on the device are forgotten.
- Once the new profiles are there, the same App ID's older ones of your team are removed from the device: iOS never does
  it, and they add up in Settings.
- The answer is one line, in the page's language, as a Shortcut shows it: "3 apps refreshed, valid for 6 days.
  Not refreshed: X (why)." Apps signed with a certificate need no refresh (they last as long as its profile) and
  are counted apart.

## Sources, updates and other apps

- **Sources** are AltStore-format JSON files, beta tracks included. BariStore's own source (the `altsource`
  branch's `apps.json`, made again every hour by GitHub Actions from the projects' GitHub releases, so the store
  never asks GitHub's API) has LiveContainer and its copies, SideStore, AltStore, the apps without a source of
  their own, and BariStore's news. Icons and screenshots are made small (Pillow) and kept.
- **Options › Sources:** add one (it is read first: one that does not answer or is no AltSource is not added),
  import up to 500 at once (pasted, or a TXT or JSON file; each read first), export them as a list, drag them into
  your order, swipe one to turn it off (kept, not read, its apps hidden) or remove it,
  and add the suggested ones again. When a-Shell cannot reach the internet at all, Sources and Featured say so
  once, instead of an error under every source.
- **Updates** compare each installed app with its source and its track: only a newer version is an update. The
  first row is BariStore itself when a newer build is out.
- **The update's own check** compares resolved paths: on iOS `/var` is a link to `/private/var`, and 1.2.4-alpha.1
  and alpha.2 refused to update themselves because the command and `$HOME` spelt the same folder each their way.
- **BariStore updates itself** from main: it reads the version in `baristore/__init__.py`, downloads the
  branch's tarball, checks that it is that version and that every file compiles, and puts it in place of the
  installed one in one rename (the `baristore` command too). The running store then starts again into it.
- **LiveContainer2 and LiveContainer3** are LiveContainer's own copies, to run more apps at once. LiveContainer
  offers them only when SideStore or AltStore installed it, so BariStore makes them from LiveContainer.ipa as
  LiveContainer does: identifier `com.kdt.LiveContainerN`, its own URL scheme (`livecontainerN`, which the copies
  find each other by), the executable renamed with a new Mach-O UUID, the grey icon, its team in
  `PrimaryLiveContainerTeamId`, no extensions, SideStore frameworks or intents, and the app group of the
  LiveContainer installed (it must be installed first).
- **LiveContainer:** an app is handed over with `livecontainer://` links, opened with a-Shell's `openurl`. That
  it opened, BariStore learns from the page: it tells BariStore when it goes hidden (a beacon), since a-Shell's
  `isForeground` cannot tell a command run from Python. An app
  from one of your sources goes through LiveContainer's own Sources (added there when it does not list that source
  yet); an IPA you added is served to LiveContainer from BariStore's port, at an address made for that one file,
  while the Picture in Picture keeps a-Shell running.

**Options › Proxy** is for networks where these servers cannot be reached straight: an HTTP or a SOCKS5 proxy, with a
user name and password or without. It is kept only once GitHub or Apple answered through it (`http.try_proxy`), and its
switch turns it off without forgetting it. Sources, modules, downloads and Apple go through it (`http.dial`), the device
never does. The proxy is given the server's name, so a blocked DNS does not matter (a module's server is looked up here
as well: only public addresses are allowed; where a VPN's DNS gives one of its own, as Clash Mi's fake-ip does, the real
one is asked of 1.1.1.1, else 8.8.8.8, over HTTPS). The password is kept in `settings.json` and not sent back to the page. With
none on, `https_proxy` or `all_proxy` set in a-Shell is used, as `curl` does for the install line.

## Links

A link opens something in BariStore from Safari, Notes, a message or another app. The website's
[link maker](https://barismd.github.io/BariStore/links.html) makes them; [links.md](links.md) lists every link. The form is

```
{ashell|ashellmini|ashellplus}://baristore%20open%20<kind>%20<part>[%20<part>]
{ashell|ashellmini|ashellplus}://baristore%20open%20<kind>.<base64url>[.<base64url>]
```

with the kinds `source` (an AltSource's address), `app` (an app's identifier, in any of your sources),
`sourceapp` (both), `ipa` (an IPA's address), `certificate` (a .p12's address and its profile's), `action` (several of
them) and `jit` and `lcjit` (an installed app, opened with JIT). Addresses are https:// only. `sendcertificate`,
`sendpairing` and `sendboth` hold another app's address: once you agree, BariStore opens it with the certificate, the
pairing file or both filled in; neither goes to the page or the log. a-Shell runs the link as the command `baristore open …` (`links.py`): with no store running, the
store opens on it; with one running, the command hands the link over and ends. Nothing is added or installed
from a link without a question that names it. When several apps share the link's identifier (LiveContainer and
LiveContainer + SideStore, Nuvio and Nuvio Enhanced) or several sources list it, the question names each app with
its source, and the one tapped opens.

On an iPhone a-Shell runs a link's command only after the command running in that window (BariStore itself).
While BariStore runs, the bridge takes the link from a-Shell's own handler (put back as BariStore quits), so the
link opens at once and no command is queued; without the bridge it opens once BariStore is quit. The commands of a
Home Screen profile (`baristore`, `baristore open jit|lcjit ID`) are taken the same way. On an iPad a link opens a new window: the store brings its own window in front, shows the link there and
closes the new one. The `test` branch alone has a page of test links, `docs/dev/links.html`.

## JIT

1. The Developer Disk Image is installed as a cryptex (iOS 26.4 and later): downloaded once, personalised for the
   device by Apple's signing server (its nonce), installed by cryptexd. iOS forgets it at each restart. BariStore
   keeps Apple's ticket with the nonce, the device and the image it was made for, and installs the image again
   with it while they are the same, with no Apple (untested on device: whether the nonce stays across restarts;
   the log says which). Else Apple signs it anew: off Wi-Fi that is Airplane Mode off for Apple and on again.
   Before iOS 26.4 (`device/mounter.py`, untested on device) it is the personalised image of iOS 17, given to the
   device's image mounter; the device itself keeps the ticket it was mounted with.
2. CoreDevice's app service launches the app.
3. debugserver attaches. Without TXM (before iOS 26, and older devices on iOS 26) that is all JIT needs: it
   detaches at once and the app makes its pages itself. With TXM the app asks the debugger for every region of
   JIT memory, as it starts and later (a game it opens), and goes on only once it is answered: BariStore serves
   it as StikDebug's scripts do, on a thread and a tunnel of its own, and keeps
   a-Shell running behind the app with silent audio, mixed with the app's own sound, only while it serves. The
   task ends once the app runs; keep a-Shell open in the background until you are done with the app.
   - **universal**: `brk #0xf00d` with a command in x16 (1: make a region executable, writing a byte to each of
     its 16 KB pages through the debugger; 0: let go). Served until the app lets go or quits.
   - **legacy**: one `brk #0x69` region, then let go; **maciOS** three; **Geode** its own (copy, let go).
   - **attach only**: attached and detached at once.

   Every script answers both kinds of request (a legacy app inside LiveContainer, which is served universal; an
   app that asks the other way than its list says); any other stop goes back to the app as its signal. The
   script comes from StikDebug's lists (Henge, Husk, MeloNX, UTM, DolphiniOS, ARMSX2, Geode, maciOS, …); an app
   they do not name is served as the requests BariStore found in its code when it signed it. **LiveContainer
   gets universal**, since the apps it runs ask through its process. My Apps › the app › JIT script changes it.
   A script an app sends for StikDebug's script engine (`brk #0x68`) is logged, not run: no app is known to send
   one.
   - **Imported scripts** (Options › JIT scripts): a .js made for StikDebug runs as StikDebug runs it, in
     JavaScriptCore (iOS's own, through ctypes), with the same functions: `get_pid`, `send_command` (the
     debugger's answer), `prepare_memory_region`, `hasTXM`, `resume_app`, `log`. It attaches by itself, as
     StikDebug's do; a script still running when the app quits is stopped, and an app it leaves attached is let
     go.
4. `baristore openjit APP` does the same from a Shortcut; with no store running, the command stays while it
   serves the app.
5. **An app inside LiveContainer** (My Apps › In LiveContainer, `baristore openjit lc APP`): LiveContainer's
   apps are read in its own Documents through house_arrest (`Applications/*.app`, their Info.plist and
   LCAppInfo.plist, the icon it keeps), each with the newest stable version your sources offer. JIT starts
   LiveContainer under the debugger with the launch argument `-selected` and the app's folder: `selected` is the
   setting LiveContainer reads at start to know which app to run (its own JIT launch saves it), and a launch
   argument comes first in what NSUserDefaults reads, so the app opens at once, with no LiveContainer screen in
   between. The script: yours for
   that app, else the one LiveContainer keeps for it (on a device with TXM), else universal. Its hidden and locked
   apps are left out (LiveContainer asks for Face ID first), and so are the apps it shares with LiveContainer2
   and 3: they are in its app group, which house_arrest does not open.

## Where things are kept

Everything stays in a-Shell's Documents folder, in `~/Documents/.baristore`, which the Files app does not show: the
pairing record, the Apple session, the signing key and certificate (or the enterprise certificate and profile,
in `enterprise/`), other Apple IDs (`accounts/`), the pairing with your Apple Watch (`watches/`), the list of
installed apps and their App IDs,
the sources, the settings, the kept IPAs, the picture cache, LiveContainer's apps as last read (`lc-apps.json`,
their icons in `lc-icons/`), your imported JIT scripts (`jit-scripts/`), the libraries you added to apps (`libraries/`), the log, and BariStore itself (`app/`). The command
is `~/Documents/bin/baristore`. Files you export (the pairing file, the certificate) go to the share sheet, or, when
a-Shell's browser gives none, to `~/Documents/BariStore`, which Files shows under a-Shell.

## Safe by design

- **Your password never leaves your device** and is never saved: Apple's sign-in turns it into a one-time proof on
  the device.
- **No BariStore account is needed.** Optional providers handle sign-in on their own sites. The catalog stays public. BariStore can remember a limited download grant when you opt in. Disconnect provider clears the local grant.
- **The anisette server never sees your Apple ID.** Options › Anisette server lets you pick one or add your own.
  Try other servers starts enabled in Automatic and disabled in Manual. Each mode remembers its own choice.
  When enabled, other listed servers can receive the random identifier and Anisette provisioning data.
  A metadata check cannot tell whether a server can use your saved identity. A failed check does not sign you out.
- **Modules request changes.** BariStore validates each supported change and signs the app. Review the publisher, permissions, build and any overrides. A signature identifies the signing key and does not guarantee a safe app. Unsigned packages require manual updates.
- **Choose recipients carefully.** Modules cannot read your Apple ID, signing keys or pairing file. Each module transfer requires approval. The recipient of a pairing file can access paired device services. A recipient with the exported certificate and its password can use the signing key. Revoking permission cannot recall files already sent.
- **Check install destinations.** Multiple apps can register the same URL scheme. Only send an IPA to an app you trust. See [module permissions](modules/README.md#before-you-install).
- **The page answers only on the device**, under an address with a random key that other apps cannot guess, and
  only to requests for `127.0.0.1` (no DNS rebinding).

## Free Apple ID limits

Apple's, not BariStore's: apps last **7 days** (Refresh all renews them), **3** apps at a time (BariStore itself
does not count; LiveContainer runs many apps inside one), **10** App IDs per 7 days (with Use main profile one per
app; without it each extension needs one too). A paid developer account has none of these limits, and BariStore
notices it.

## Tests

On Linux, with Python 3.13 and `cryptography` (any version from a-Shell's 3.4.8 on) and Pillow:

```sh
for t in tests/test_*.py; do python3 -I "$t"; done
```

With `SMOLPEER` set, smoltcp plays the device's TCP (`tests/peers/smolpeer`, `cargo build --release`); without it
those tests skip.

OpenSSL checks the TLS-PSK client, the PKCS#12 files, the CSR and the CMS signatures. A stand-in for the device's
RemotePairing service runs pair-verify, the tunnel and the first packet of a connection through it; a stand-in for
Settings pairs with the whole store task. The install line, the installed command, an update and the restart into
it run against local copies of the branch.
