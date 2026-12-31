# Pairing in a-Shell

How BariStore pairs an iPhone or iPad with itself from a-Shell, everything we
learned to get there, and the code that does it. Device-proven on the owner's
iPhone 14 (iOS 27.2.1, a-Shell with Python 3.13, 2026-11-30): twelve different
ways listed "Pair with BariStore …" in Settings and paired at full speed, one
after another.

The code is in `baristore/pairing/` (`flow.py` runs one pairing for the
store's Pair task, `baristore/app.py` shows it, `baristore/page/dialogs.js` draws the Picture in
Picture). The Pairing Lab that found all this (every way tried side by side,
checks, reports) is in main's history: commit `94f8072`,
`ashell/pairlab/`; the page that proved it (`ashell/pair.py`, `page.html`)
up to commit `4e12d4e`.

```
curl -fsSL https://barismd.github.io/BariStore/install.sh | sh
```

## 1. What happens

The device (Settings › Privacy & Security › Developer Mode) looks for
*pairable hosts*: Bonjour services of type `_remotepairing-pairable-host._tcp`.
Each one it finds is listed as "Pair with <name>". A tap makes the device
connect to the host's TCP port and run pair-setup; the host shows a six-digit
code, the user types it on the device, and both sides end up holding each
other's Ed25519 keys. That pairing record is what SideStore, StikDebug and
BariStore itself later use (pair-verify, then the tunnel to the device's
services through the loopback VPN).

Here the host is this program, on the same device:

```
page (a-Shell's web view)       app.py / pairing/flow.py            the device (Settings)
 Start pairing ── tap ─────────▶ Announcer.start()
  Picture in Picture             fresh identity, TCP listener
                                 announcement every 1 s ──UDP:5353──▶ mDNSResponder (cache)
                                                                     Developer Mode page lists
                                                                     "Pair with BariStore"
                                                          ◀── TCP ── tap: connect to SRV port
                                 handshake ◀────────────────────────▶
                                 pair-setup M1 ◀────────────────────
 PiP shows the code ◀────────── code made now
                                 M2 (salt, B) ──────────────────────▶ user types the code
                                 M3/M4, M5/M6 ◀─────────────────────▶
                                 pairing.plist written, goodbyes sent
                                 first session (pair-verify) checked
```

## 2. Before it can work

* **Wi-Fi joined.** Every way that works goes through the Wi-Fi interface (its
  broadcast address or its own addresses). On mobile data there is nothing to
  announce through.
* **Developer Mode on** (Settings › Privacy & Security › Developer Mode). If it
  is not listed, a pairable host being announced makes iOS show it.
* **a-Shell may use the local network** (Settings › Privacy & Security › Local
  Network › a-Shell). iOS asks the first time a-Shell sends to the local network,
  and only while a-Shell is in front, so the first send must happen with a-Shell
  in front: `baristore` sends one mDNS question to the device's own Wi-Fi
  address before the first pairing, and the tap on Start pairing is in a-Shell
  too. Nothing sent 20 s into a pairing means it was refused: the task says
  where to allow it.
* **a-Shell keeps running while Settings is in front**: §8.
* LocalDevVPN was connected in every successful try. Pairing itself goes over
  Wi-Fi and does not use it (the device connected from 192.168.1.127, never from
  10.7.0.1), but pairing without it has not been tried. BariStore needs it
  afterwards anyway.

## 3. The announcement (`baristore/pairing/mdns.py`, `identity.py`)

One mDNS response datagram, port 5353: header `id 0, flags 0x8400` (response,
authoritative), no questions, and these answers:

| record | owner | data | class |
|---|---|---|---|
| PTR | `_remotepairing-pairable-host._tcp.local` | `<identifier>._remotepairing-pairable-host._tcp.local` | IN |
| SRV | `<identifier>._remotepairing-pairable-host._tcp.local` | priority 0, weight 0, the TCP port, target `baristore-<8 hex>.local` | IN + cache-flush |
| TXT | same | the keys below | IN + cache-flush |
| A | `baristore-<8 hex>.local` | the Wi-Fi IPv4 address | IN + cache-flush |

`<identifier>` is the host identity's UUID, upper case. TXT keys, in this order
(what idevice's pairable host publishes):

| key | value |
|---|---|
| `name` | what Settings shows after "Pair with" ("BariStore") |
| `identifier` | the identity's UUID |
| `authTag` | base64 of 6 bytes: SipHash-2-4 keyed with the identity's 16-byte `altIRK` over the identifier's UTF-8; of its 8 little-endian bytes, the first six in reverse order (`HostIdentity.auth_tag`) |
| `model` | `Mac17,7` |
| `flags` | `1` |
| `ver` | `26` (wire protocol) |
| `minVer` | `17` |

TTL 120 s. Sent every second for the first 30 s, then every 3 s; at the end the
same datagram with TTL 0 (the goodbye), twice, through every way.

**Why every second, and why 120 s.** mDNSResponder takes a response that did not
arrive as a multicast only while it has a question of its own open for those
records. The lab measured it for every way: announce a made-up host, then ask the
system to resolve it: never answered ("unasked"); ask first and announce while the
question is open: answered at once ("asked"). Settings' Developer Mode page has
its browse question open while it is shown, so an announcement sent every second
makes the entry appear within a second of the page opening. (With an announcement
every 5 s, the owner saw the entry only after leaving Settings and coming back.)
A short TTL means an entry that a stopped a-Shell could not withdraw dies within
two minutes (with 75 minutes, a dead entry pointed at a closed port and "did
nothing when tapped").

## 4. The ways (`baristore/pairing/ways.py`)

a-Shell has no `com.apple.developer.networking.multicast` entitlement and lists
no `NSBonjourServices`, so the usual way, a datagram to 224.0.0.251:5353, is
refused. Everything tried (Check, device, 2026-11-30):

| way | what it is | send | listed in Settings | tap → paired |
|---|---|---|---|---|
| `uni-wifi` | to the device's own Wi-Fi IPv4 address :5353 | ok | yes | **yes** |
| `uni-wifi-5353` | same, from a socket bound to 5353 (SO_REUSEADDR/PORT) | ok | yes | **yes** |
| `uni-wifi-srcbound` | same, socket bound to the Wi-Fi address | ok | yes | **yes** |
| `uni-wifi-connect` | same, connected socket, `send()` | ok | yes | **yes** |
| `bc-subnet` | to the Wi-Fi subnet's broadcast address (e.g. 192.168.1.255) :5353, SO_BROADCAST | ok | yes | **yes** |
| `bc-5353` | same, from a socket bound to 5353 | ok | yes | **yes** |
| `bc-subnet-srcbound` | same, bound to the Wi-Fi address | ok | yes | **yes** |
| `bc-subnet-connect` | same, connected socket | ok | yes | **yes** |
| `bc-subnet-boundif` | same, `IP_BOUND_IF` (25) = en0's index | ok | yes | **yes** |
| `uni6` | to en0's own IPv6 link-local address (scope = en0) | ok | yes | **yes** |
| `uni6-global` | to each of en0's own other IPv6 addresses | ok | yes | **yes** (both) |
| `uni-lo` | to 127.0.0.1 | ok | yes | no reaction |
| `u6 lo` | to ::1 | ok | yes | no reaction |
| `u6 lo0` | to fe80::1%lo0 | ok | yes | no reaction |
| `vpn`, `vpn-5353` | to 10.7.0.1 (LocalDevVPN reflects it back) | ok | no | – |
| cellular, ipsec, utun, awdl addresses | unicast to each | ok (two ipsec ULAs and nan0 refused) | no | – |
| `mc4`, `mc4-bound`, `mc4-boundif`, `mc4-pktinfo`, `mc4-allhosts` (224.0.0.1) | IPv4 multicast in every set-up | EHOSTUNREACH | – | – |
| `mc6` | ff02::fb on en0 | EHOSTUNREACH | – | – |
| `bc-limited` (+ boundif, pktinfo) | 255.255.255.255 | EHOSTUNREACH | – | – |
| `rawip` | SOCK_RAW with own IP/UDP headers | EPERM | – | – |
| `dnssd` | `DNSServiceRegister` through ctypes | NoAuth (-65555) | – | – |

Reading it: iOS refuses multicast and the limited broadcast to an app without the
multicast entitlement; it lets a datagram to the subnet's broadcast address or
to this device's own addresses go, and mDNSResponder (bound to *:5353) gets it.
Records are tied to the interface they arrive on: what arrives on en0 can be
connected to; what arrives on lo0 (127.0.0.1, ::1, fe80::1%lo0) is listed but
Settings cannot reach a host there, whatever address the A record gives (the
loopback ways were tried with the Wi-Fi address and with loopback addresses).
Nothing arriving through LocalDevVPN's utun or the cellular interfaces is taken.

BariStore uses `uni-wifi`, `bc-subnet` and `uni6` together (`ways.WAYS`, the only ones left): one
name, one identity, the same datagram through three independent paths.

## 5. The TCP side (`baristore/pairing/announcer.py` `listen`)

A listener on a random port from 49200 to 61199 (not 62078), IPv6 dual-stack
(`::`, IPV6_V6ONLY 0) so it takes IPv4 too; the SRV record names this port. The
device connects to the A record's address: every pairing came from
`::ffff:192.168.1.127`, the device's own Wi-Fi address. A connection is handled on
a thread of its own, the listener stays open for a retry.

## 6. The conversation (`baristore/pairing/host.py`)

The device drives; the host answers. Frames both ways:

```
b"RPPairing" + u16 big-endian length + JSON
{"message": {"plain": {"_0": VALUE}}, "originatedBy": "device", "sequenceNumber": n}
```

(the host's frames say `"originatedBy": "device"`, as BariStore's device-proven
host does; `n` counts the host's frames from 0).

1. **Handshake.** The device sends
   `{"request": {"_0": {"handshake": {"_0": {"wireProtocolVersion": 26, "hostOptions": {"attemptPairVerify": false}}}}}}`.
   `attemptPairVerify: true` means the device already holds a pairing with this
   identity: a pairable host cannot do pair-verify, so `host.VerifyAsked` ends the
   connection (this is why every pairing uses a new identity, §7). The host
   answers:
   ```json
   {"response": {"forRequestIdentifier": 0, "_1": {"handshake": {"_0": {
     "wireProtocolVersion": 26, "minimumSupportedWireProtocolVersion": 8,
     "deviceOptions": {"allowsPairSetup": true, "allowsPinlessPairing": false,
       "allowsIncomingTunnelConnections": false, "allowsUpgradeOfLockdownPairings": false,
       "allowsSharingSensitiveInfo": false},
     "peerDeviceInfo": {"udid": "", "deviceKVSIncludesSensitiveInfo": false,
       "identifier": "<identifier>", "name": "BariStore", "model": "Mac17,7"}}}}}}
   ```
2. **Pair-setup** travels as events:
   `{"event": {"_0": {"pairingData": {"_0": {"data": "<base64 TLV8>", "startNewSession": false, "kind": "setupManualPairing"}}}}}`.
   TLV8: type byte, length byte, values over 255 bytes split into fragments of
   the same type (`baristore/pairing/tlv8.py`). Types: 0 method, 1 identifier, 2 salt, 3
   public key, 4 proof, 5 encrypted data, 6 state, 7 error, 10 signature, 17 info.
   A TLV error, or an event with `pairingRejectedWithError`, ends it.
3. **M1** (device): state 1. *Now* the code is made (six random digits, shown in
   the Picture in Picture; `Announcer._issue`).
4. **M2** (host): state 2, salt (16 random bytes), B. SRP-6a (`baristore/srp.py`, `PAIR_SETUP`):
   the RFC 5054 3072-bit group, g = 5, SHA-512, user `Pair-Setup`, password the
   code; x = H(salt | H("Pair-Setup:" code)); k = H(N | PAD(g)); v = g^x;
   B = k·v + g^b mod N with b 32 random bytes, chosen again until B is a full 384
   bytes (the device expects it).
5. **M3** (device): state 3, A, proof M1. u = H(PAD(A) | PAD(B)),
   S = (A·v^u)^b mod N, K = H(S) (S as minimal bytes),
   M1 = H(H(N) xor H(g) | H("Pair-Setup") | salt | A | B | K) with N, g, A, B as
   minimal bytes (g unpadded: device-proven; padded g is GrandSlam's, not this).
   A wrong proof: the host sends state 4 + error 2 and the device says the code
   was wrong; the next tap gets a new code.
6. **M4** (host): state 4, proof M2 = H(A | M1 | K).
7. **M5** (device): state 5, encrypted data. Key = HKDF-SHA512(K, salt
   "Pair-Setup-Encrypt-Salt", info "Pair-Setup-Encrypt-Info", 32 bytes);
   ChaCha20-Poly1305, nonce `00 00 00 00` + `PS-Msg05`, no AAD. Inside, TLV8:
   identifier, public key (the device's Ed25519 key), signature, info: an OPACK
   dictionary (`baristore/pairing/opack.py`) with `name`, `model`, `accountID`,
   `remotepairing_udid`, `altIRK`… (OPACK back-references: a device sends one when
   its name equals its model).
8. **M6** (host): state 6, encrypted data (nonce `PS-Msg06`) of TLV8: identifier,
   public key, signature = Ed25519 over HKDF-SHA512(K, "Pair-Setup-Accessory-Sign-Salt",
   "Pair-Setup-Accessory-Sign-Info") | identifier | public key, and info = OPACK
   `{altIRK, btAddr "11:22:33:44:55:66", mac (6 bytes 11 22 33 44 55 66), remotepairing_serial_number
   "AAAAAAAAAAAA", accountID = identifier, remotepairing_udid "", model "Mac17,7",
   name}`. Paired.

Crypto: a-Shell's Python has `cryptography` 3.4.8 (ChaCha20-Poly1305,
Ed25519, X25519); `baristore/crypto.py` uses only what that version has, and
the tests run against it.

## 7. The pairing file (`baristore/pairing/identity.py`)

`~/Documents/.baristore/pairing.plist`, XML: `public_key` (32), `private_key` (the 32-byte Ed25519
seed), `identifier`, `alt_irk` (16): the layout idevice reads, which SideStore,
StikDebug and BariStore import; plus `peer_udid`, `peer_identifier`,
`peer_name`, `peer_model`, `peer_alt_irk`, `peer_public_key` about the device
(readers skip unknown keys). Options › Pairing › Export pairing file, and the
copies BariStore puts in other apps' folders, have only the first four
(SideStore rejects a file that looks like it also holds a lockdown record).

### Below iOS 27: a file from a computer

Settings pairs with an app only since iOS 27. The rest is the same from iOS 17.4 on (RemotePairing on the device,
pair-verify, the TCP tunnel with TLS-PSK), so there a computer makes the same file once, over a cable:

1. On the computer, open [idevice_pair](https://github.com/jkcoxson/idevice_pair) and connect the device by cable. It
   also turns on the device's wireless debugging and shows whether Developer Mode is on (it has to be).
2. Under **Remote pairing**, click **Create**, then **Save to file**.
3. Send the file to the device (AirDrop, iCloud Drive…) and choose it in BariStore: the pairing step of setup, or
   Options › Pairing.

A file StikDebug or SideStore already uses works too, when it is of this kind, on iOS 27 as well (setup's **Continue
with an existing pairing file**). **Import from SideStore** (0.6.4 or newer) opens SideStore, which hands its file over
and opens BariStore again (`links.sidestore_url`; `App.from_sidestore` takes one answer, to its own question, within 10
minutes). A *lockdown* file (with `HostID` and
`DeviceCertificate`) is of another one and is refused (`flow.read_file`). BariStore keeps the file only once the device
took it (`App.import_pairing`). It is lost when the device is erased, its
pairings are reset or its passcode is removed: make a new one then. Below iOS 17.4 the
device has no such tunnel, and BariStore does not run there. Untested on a device so far.

## 8. Rules, and the failure each one fixed

| rule | what went wrong without it |
|---|---|
| **A new host identity for every pairing** (`HostIdentity.generate()` in `Announcer.start`) | The old lab kept one identity (host.plist). The device, already paired with it, did not list it again, or its entry asked for pair-verify: "tapping does nothing", "ways that paired before do not show". |
| **TTL 120 s, every second for 30 s, then every 3 s** | §3: late entries (only after re-entering Settings); dead entries for 75 minutes. |
| **Goodbyes through every way at the end; `live.json` withdrawn at the next start** (`Announcer.sweep`) | An entry left by a closed or suspended a-Shell pointed at a closed port until its TTL ran out ("close a-Shell and Settings and wait"). |
| **One way that is refused does not stop the others** | – (three ways, each opened on its own). |
| **The code is made at M1**, a wrong one replaced at the next try (three tries) | BariStore's rule: the code exists only while the device asks for it. |
| **a-Shell kept running: Picture in Picture**; after a second that took over 3.5 s (a suspension) the sockets and the listener are opened again on the same port, the announcement starts over, and silent audio is held until this pairing ends | A suspended a-Shell announces nothing and accepts no connection: the entry is missing, or a tap does nothing. iOS takes a suspended app's sockets for good: before 1.6.4 every later announcement failed with "Broken pipe" and only a new start helped (issue 95). |
| **Wi-Fi addresses only** in the A record | Loopback ways list but cannot be connected to (§4). |

## 9. Picture in Picture, and keeping a-Shell running

a-Shell cannot post notifications, and while the user types the code a-Shell is
in the background behind Settings. The Picture in Picture solves both
(`baristore/page/dialogs.js`); BariStore plays no sound for it (owner,
2026-12-01). The same Picture in Picture keeps a-Shell running behind
LiveContainer (Install to LiveContainer of an added IPA). On the owner's device
(alpha.1) it paused as a-Shell left the front, a tap on play went on, and the
pairing finished; back in a-Shell iOS closes it, and the task's square offers to
show it again. Its playing on by itself (item 9) is untested on device.

**The Picture in Picture.** The code has to be visible over Settings the moment it
is made. The page draws the current state on a `<canvas>` (dark background,
"WAITING FOR SETTINGS", then "PAIRING CODE" and the digits) every 250 ms, and
plays `canvas.captureStream(8)` in a `<video>` that goes to Picture in Picture.
Because the page keeps polling the state, the window shows the code the second
the device sends M1. How it must be done, and why:

1. **The video never plays on its own.** a-Shell's WKWebView does not set
   `allowsInlineMediaPlayback`, so on an iPhone every `video.play()` opens the
   full-screen player (on an iPad video plays inline). The lab's first page played
   the video at load and on every tap: "a video pops up whenever I touch
   anything". No `autoplay` attribute, no `play()` outside the Start tap.
2. **Attach the stream at load, play nothing.** `vid.srcObject =
   cv.captureStream(8)` when the page loads, so the video has metadata by the
   time Start is tapped.
3. **Inside the tap: Picture in Picture first, then play.**
   `vid.webkitSetPresentationMode("picture-in-picture")` (when
   `webkitSupportsPresentationMode("picture-in-picture")`), else
   `vid.requestPictureInPicture()`; then `vid.play()`. The paused video enters
   Picture in Picture and plays there, never full screen. The other order (play,
   then Picture in Picture) is what opened the full-screen video on the iPhone;
   the user had to push it into Picture in Picture by hand. Both calls must be in
   the tap's own handler (a user activation): after an `await` WebKit says "The
   request is not triggered by a user activation".
4. **If it still goes full screen**, move it on: on
   `webkitpresentationmodechanged` with `webkitPresentationMode === "fullscreen"`,
   call `webkitSetPresentationMode("picture-in-picture")` again.
5. **The video element stays rendered.** It sits in a 2 × 2 px fixed box at
   opacity 0.02, outside anything that is ever hidden. In a `display: none`
   container (a hidden tab) WebKit stops its frames and the Picture in Picture
   goes blank or black.
6. **A new frame every time.** A canvas stream sends a frame only when the canvas
   changes: one pixel alternates between two near-black values each draw, so the
   window keeps updating.
7. **Background timers.** While media plays (the sound, the Picture in Picture),
   a-Shell's web view keeps running its timers and fetches, so the page's 1 s
   state poll and 250 ms drawing go on behind Settings.
8. **Its end.** A few seconds after its task ends the video is paused and leaves
   Picture in Picture (paused first, so an iPhone opens no player).
9. **Paused behind other apps.** Without the sound, WebKit paused the video as
   a-Shell left the front: the Picture in Picture stayed, paused, until the
   owner tapped play (the owner's device). A muted video may play without a tap, so
   the page plays it again on `pause`, on leaving the front and every second
   while it is in Picture in Picture (never outside it). Back in a-Shell, iOS
   may close the Picture in Picture: the task's square then offers **Show Picture
   in Picture**, a tap that starts it again. Where iOS keeps it paused, its play
   button starts it (setup says so); a-Shell suspended meanwhile goes on as §8
   says (untested on device).
10. **Its look.** BariStore's blue, its logo and name at the top left, the system
    font; before the code, where to go in Settings.

Device results: with play-first the iPhone opened the video full screen (iPad
went straight to Picture in Picture); with Picture-in-Picture-first the iPhone
goes straight to Picture in Picture (owner, 2026-11-30: "direk PiP açılıyor").

## 10. LocalDevVPN and the device's own pairing service

Measured from a-Shell (Check, 2026-11-30; LocalDevVPN's interface was `utun3`
with 10.7.1.1):

* A UDP datagram from port P to 10.7.0.1:P comes back to the same socket ("echo
  from 10.7.0.1"), and a TCP connect to 10.7.0.1:P reaches a listener of ours on
  P: LocalDevVPN swaps the addresses of every IPv4 packet to and from 10.7.0.1.
* The device's RemotePairing service answers at **10.7.0.1:49152** only; at the
  Wi-Fi address and 127.0.0.1 it resets the connection. To a host's handshake
  (`attemptPairVerify: false`) it answers `deviceOptions`: `allowsPairSetup:
  false`, `allowsPinlessPairing: false`, `allowsIncomingTunnelConnections: true`,
  `allowsSharingSensitiveInfo: true`. So a host cannot dial the device and pair:
  pairing must be device-initiated, through the announcement. That service is
  where pair-verify and the tunnel go afterwards (`baristore/device/`).

## 11. a-Shell facts this relies on

* `sh` without `-c` is dash: `curl … | sh` runs the script. `sh -c` is
  ios_system's own small `sh`, which does no `$(…)`.
* `$HOME` is the app container and cannot be written; Documents (where the
  terminal starts), Library and tmp can. Everything lives in Documents/.baristore.
* **Do not `cd` in the install script**: the script runs in the terminal's own
  shell, so its directory stays where the script left it (the owner's prompt
  stayed in BariStore). The command is `~/Documents/bin/baristore`; it finds
  its files from `__file__`.
* **Broken pipes in the terminal**: a-Shell's web view drops a request it no
  longer needs (a poll cut short when a-Shell goes to the background), and
  Python's `http.server` prints the BrokenPipeError traceback. Catch it in the
  handler's writes and in the server's `handle_error` (`baristore/web.py`).
* Python 3.13 with `socket` (every option), `ssl`, `ctypes`, `cryptography`,
  threads; `subprocess.run(["ifconfig"], capture_output=True)` runs a-Shell's
  own command (so do `internalbrowser`, `openurl`, `isForeground`).
* `openurl URL` opens Safari (a-Shell is then in the background).
* A socket may bind 5353 (SO_REUSEPORT), join 224.0.0.251 and ff02::fb, and
  **receive** multicast: the lab heard 72 mDNS packets in 3.5 s, other hosts'
  and the device's own questions. Only sending multicast is refused. (Not needed:
  a responder answering Settings' questions could be built on it.)
* `ifconfig` output: `baristore/pairing/netinfo.py` (Wi-Fi is an `en` interface with an
  IPv4 address, en0 on the lab's device and en2 on some others; LocalDevVPN is a utun
  with a 10.7.x address).

## 12. Files

| file | |
|---|---|
| `baristore/pairing/flow.py` | one pairing for the store: events, three tries, the record saved |
| `baristore/pairing/announcer.py` | one pairing: identity, listener, announcement loop, session, record, goodbyes, sweep |
| `baristore/pairing/ways.py` | the working ways and their sockets |
| `baristore/pairing/mdns.py` | the announcement datagram and a parser |
| `baristore/pairing/host.py` | the pairable host's conversation (handshake, M1–M6) |
| `baristore/pairing/identity.py` | host identity, TXT keys, authTag, the pairing record |
| `baristore/srp.py`, `crypto.py`, `pairing/tlv8.py`, `opack.py`, `siphash.py` | the primitives |
| `baristore/pairing/netinfo.py` | this device's interfaces from `ifconfig` |
| `baristore/app.py` (`pair`), `baristore/page/dialogs.js` | the Pair task, the page, the Picture in Picture |
| `tests/test_pairing.py`, `tests/mock_pairing_device.py` | the protocol, a whole pairing against a mock device, the store's Pair task |
