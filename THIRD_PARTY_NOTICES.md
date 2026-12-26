# Third-party notices

BariStore's code is MIT and written for this project. No third-party source
code is copied into it.

## What it runs on

The a-Shell build (`baristore/`) runs on a-Shell's own Python 3.13 and uses
its standard library and two packages a-Shell ships, neither carried here:
`cryptography` (Apache-2.0 OR BSD-3-Clause; a-Shell has 3.4.8) and Pillow
(MIT-CMU; icon and screenshot thumbnails, app icons the user picks). TLS to
the web is Python's `ssl` with a-Shell's certificates; the tunnel's TLS-PSK is
BariStore's own.

Test-only (not installed): `tests/peers/smolpeer` uses `smoltcp` (0BSD) as a
TCP peer; `tests/peers/oracle` builds main's own SRP, SipHash and OPACK code
with `num-bigint`, `sha2`, `rand`, `plist` (MIT OR Apache-2.0). OpenSSL checks
the TLS-PSK client, the PKCS#12 files, the CSR and the signatures.

## Apple certificates (`baristore/certs/`)

Apple Root CA, Apple Root CA - G3 and the Apple Worldwide Developer Relations
intermediates G2-G6: Apple's public CA certificates. Each intermediate verifies
against one of the two roots; Apple Root CA matches the fingerprint Apple
publishes. Used to complete code-signing chains and to trust Apple's servers.

## Protocol references (read, not copied)

| Project | Licence | Used for |
|---|---|---|
| [holzschu/a-shell](https://github.com/holzschu/a-shell), [holzschu/ios_system](https://github.com/holzschu/ios_system) | BSD-3-Clause | a-Shell's entitlements and Info.plist (no multicast, Local Network, background modes), its commands (`internalbrowser`, `openurl`, `isForeground`, `ifconfig`, bsdtar), its `sh` (dash) and how it runs a `#!` file from `~/Documents/bin`, its browser's toolbar, Shortcuts' Execute Command, the Python it ships (read 2026-11-29 to 2026-12-01) |
| [FrizzleM/siboot](https://github.com/FrizzleM/siboot) (as kept MIT in [Thanking157/SideNeko](https://github.com/Thanking157/SideNeko)'s SideNekoBootstrap) | MIT | the pairable host's raw mDNS announcement: PTR, SRV, TXT and an A record with the Wi-Fi address from `ifconfig`, sent more than once; sent here as unicast datagrams (docs/pairing.md, device-proven) |
| [seomin0610/LocalDevVPN](https://github.com/seomin0610/LocalDevVPN) | StosVPN License (SideStore Team) | behaviour only: its PacketTunnelProvider swaps source and destination address of every IPv4 packet for 10.7.0.1, ports unchanged, so a datagram from a port to 10.7.0.1 at that same port comes back to its socket (the VPN check) |
| [jkcoxson/idevice](https://github.com/jkcoxson/idevice) | MIT | RemotePairing (pairable host, pair-setup, pair-verify), TLS-PSK tunnel, RemoteXPC (file transfers, flow control), services, misagent, cryptexd, TSS, CoreDevice app service, debugserver; its TCP stack `jktcp` for MSS/window choices |
| [nab138/isideload](https://github.com/nab138/isideload) | MIT | anisette v3, GrandSlam (text-message codes: Apple's serviceErrors, -22979/-22981, a 412 for a code already sent), developer services, app groups, Increased Memory Limit, ALTCertificate.p12 placement |
| [nab138/iloader](https://github.com/nab138/iloader) | MIT | the advertised client info fallback (2.4.2); from its issues (#1203, #1205, #1304), that Apple refuses a client info spelt `<macOS;` with HTTP 503 and takes a current Mac spelt `<Mac OS X;`, and -22410 for an identity provisioned under another client info |
| [xtool-org/xtool](https://github.com/xtool-org/xtool) | MIT | behaviour only, from its issues: Apple refusing the text-message code with a bare 403 (#345), and a 412 that names the trusted phone number's id when it is not 1 (#424) |
| [SideStore/SideStore](https://github.com/SideStore/SideStore) | AGPL-3.0 | behaviour only: how it finds its signing certificate (ALTCertificateID, ALTCertificate.p12), that it asks before revoking a certificate and imports a .p12, its refresh (new profiles through misagent), how it registers App IDs, its source format's beta tracks (`releaseChannels`), `au=repair` meaning no second factor |
| [altstoreio/AltStore](https://github.com/altstoreio/AltStore) | AGPL-3.0 | behaviour only: App IDs (the app's identifier + team, registered only when missing, extensions' profiles side by side), forgetting apps deleted on the device, the free team's limits, how it picks and replaces a certificate |
| [LiveContainer/LiveContainer](https://github.com/LiveContainer/LiveContainer) | AGPL-3.0 | behaviour only: its `livecontainer://certificate?cert=…&password=…` import, its `livecontainer://install?url=…` and `livecontainer://source?url=…` links, where it keeps its sources (`LCAltStoreSourceURLs`), that plain LiveContainer reads no pairing file, that its ZSign opens a .p12 with OpenSSL 3, and how it makes its copies LiveContainer2/3 and when it offers them (LCUtils.m, LCSharedUtils.m, read 2026-12-01) |
| [nanofuxion/Whetstone](https://github.com/nanofuxion/Whetstone) | MIT | what its JITProbe tests (RWX, RW→RX, MAP_JIT), to explain its result after JIT |
| FrizzleM/SideInstaller | non-commercial | documented behaviour only: where SideStore / LiveContainer / AltStore read a pairing file; which client info Apple accepts (Oct–Nov 2026) |
| StikDebug/StikDebug | AGPL-3.0 | behaviour only: pairing-file destination, which DDI and where from, the JIT flow and what Scripts/universal.js / legacy.js do, which app gets which script (SUPPORTED_APPS.md, read 2026-12-01), LiveContainer's apps served through its process (reimplemented, not copied) |
| [doronz88/DeveloperDiskImage](https://github.com/doronz88/DeveloperDiskImage) | Apple's images | downloaded at use time, not redistributed |
| RFC 6762/6763, 5054, 5869, 8439, 8032, 5246, 4279, 9293, 9113 | | mDNS and DNS-SD, SRP, HKDF, ChaCha20-Poly1305, Ed25519, TLS 1.2 and its PSK suites, TCP, HTTP/2 |

The apps BariStore offers (AltStore, SideStore, LiveContainer and every app in a
user's AltSources) are downloaded from their publishers at install time; none
is redistributed here.

## Logo

`baristore/logo.svg`: BariStore's logo, provided by the project owner.

Featured shows SideStore's and AltStore's app icons by linking to them in
their projects' GitHub repositories; they are not copied here.
