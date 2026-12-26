"""JIT for apps signed with get-task-allow (every app BariStore installs),
the way StikDebug does it over the same pairing and loopback VPN:

1. The Developer Disk Image: on iOS 26.4+ a cryptex, installed through
   cryptexd (`com.apple.security.cryptexd.remote`) with a Cryptex1 ticket
   Apple's TSS signs for this device; before it the image the image mounter
   takes (mounter.py). The files come from doronz88/DeveloperDiskImage, as
   StikDebug downloads them.
2. The app is launched (stopped, when it asks for JIT itself) through
   CoreDevice's app service.
3. debugserver (`com.apple.internal.dt.remote.debugproxy`, there once the
   image is installed) attaches. On a device with TXM, apps that ask for
   their JIT memory (`brk #0xf00d`, StikDebug's universal.js; `brk #0x69`,
   legacy.js and maciOS.js; Geode's) are served as StikDebug's scripts serve
   them, until they let go; any other app, and every app without TXM, is
   detached at once, which is all JIT needs there.

Protocols read from jkcoxson/idevice (MIT): cryptexd, tss, core_device
app_service, debug_proxy. Script behaviour from StikDebug (AGPL), not code."""

import base64
import hashlib
import json
import os
import plistlib
import re
import threading
import time
import unicodedata
import uuid
from xml.parsers.expat import ExpatError

from .. import ashell, awake, http, state
from ..log import line as log
from .xpc import I64, FileTransfer, RemoteXpc

DDI_BASE = "https://raw.githubusercontent.com/doronz88/DeveloperDiskImage/main/PersonalizedImages/"
TSS_URL = "http://gs.apple.com/TSS/controller?action=2"
CRYPTEXD = "com.apple.security.cryptexd.remote"
APP_SERVICE = "com.apple.coredevice.appservice"
DEBUG_PROXY = "com.apple.internal.dt.remote.debugproxy"
DDI_IDENTIFIER = "com.apple.MobileAsset.DDI"
TICKET = "ddi-ticket.json"      # Apple's ticket for the image, kept with what it was made for (keep_ticket)
# The four payloads a cryptex install pushes besides the ticket.
PAYLOADS = ("Cryptex1,GenericDmg", "Cryptex1,GenericTrustCache", "Cryptex1,CryptexInfoPlist",
            "Cryptex1,GenericVolume")


class JitError(Exception):
    pass


def _d(v, *path):
    for p in path:
        v = v.get(p) if isinstance(v, dict) else None
    return v


# --- cryptexd -----------------------------------------------------------------------

def cryptexd(session, routine, argv, files=()):
    """One cryptexd routine on its own connection (the daemon serves one each)."""
    conn = session.connect((CRYPTEXD,))
    try:
        x = RemoteXpc.connect(conn)
        x.send({"routine": routine, "argv": argv}, True)
        for id, data in files:
            x.send_file(id, data)
        reply = x.recv()
    finally:
        conn.close()
    if not isinstance(reply, dict):
        raise JitError("cryptexd answered without a dictionary")
    err = reply.get("cferr")
    if isinstance(err, dict):
        raise JitError("cryptexd %s: %s" % (routine, _d(err, "cferr_userinfo", "NSLocalizedDescription") or "error"))
    code = reply.get("error")
    if code not in (0, None):
        raise JitError("cryptexd %s failed (errno %s)" % (routine, code))
    return reply.get("argv")


def ddi_installed(session):
    argv = cryptexd(session, "copy-installed", {})
    listed = _d(argv, "remote-cryptex-array")
    return any(_d(c, "remote-cryptex-identifier") == DDI_IDENTIFIER for c in listed or [])


def cryptex_identity(manifest):
    """The build identity whose variant is the developer disk image cryptex."""
    for i in manifest.get("BuildIdentities") or []:
        variant = _d(i, "Info", "Variant")
        if isinstance(variant, str) and variant.endswith("Developer Disk Image Cryptex"):
            return i
    raise JitError("the disk image's BuildManifest has no cryptex identity")


def _payload_name(identity, key):
    name = _d(identity, "Manifest", key, "Info", "Path")
    return name if isinstance(name, str) else None


def _number(v, key):
    if isinstance(v, bool):
        raise JitError("%s is not a number" % key)
    if isinstance(v, int):
        if v < 0:
            raise JitError("%s is negative" % key)
        return v
    if isinstance(v, str):
        try:
            return int(v[2:], 16) if v.startswith("0x") else int(v)
        except ValueError:
            raise JitError("%s: %s" % (key, v))
    raise JitError("the cryptex identity has no %s" % key)


MANIFEST = "BuildManifest.plist"


class Image:
    """A disk image to download: its folder in the repository, where its files are kept in ~/.baristore, the build
    identity of its manifest that names them (`identity(manifest)`), and their keys there."""

    def __init__(self, remote, folder, identity, keys):
        self.base, self.folder, self.identity, self.keys = DDI_BASE + remote, folder, identity, keys


CRYPTEX = Image("Xcode_iOS_DDI_Cryptex", "ddi", cryptex_identity, PAYLOADS)


def kept_file(image, name, digest=None):
    """A disk image file kept in ~/.baristore, else None; a payload only
    while it is what the manifest signs (`digest`, SHA-384): a download cut
    short was kept for good before 1.6.4, and JIT failed at every try."""
    try:
        with open(os.path.join(state.path(image.folder), name), "rb") as f:
            data = f.read()
    except OSError:
        return None
    return data if digest is None or hashlib.sha384(data).digest() == digest else None


def _kept_identity(image):
    """The identity of the manifest kept, None without a whole one."""
    try:
        return image.identity(plistlib.loads(kept_file(image, MANIFEST) or b""))
    except (ValueError, ExpatError, JitError):
        return None


def _new_identity(client, image):
    data = _fetch(client, image, MANIFEST)
    try:
        return image.identity(plistlib.loads(data))
    except (ValueError, ExpatError) as e:
        raise JitError("the disk image's BuildManifest cannot be read: %s" % e) from e


def _payloads(image, identity):
    """[(file name, SHA-384)] of the image's files."""
    out = []
    for key in image.keys:
        name, digest = _payload_name(identity, key), _d(identity, "Manifest", key, "Digest")
        if not name or not isinstance(digest, bytes):
            raise JitError("the manifest names no file for %s" % key)
        out.append((name, digest))
    return out


def ddi_download_size(client, image):
    """How many bytes the disk image still needs to download (0 when it is
    kept already): the manifest, then the size each payload's server gives."""
    total = 0
    for name, digest in _payloads(image, _kept_identity(image) or _new_identity(client, image)):
        if kept_file(image, name, digest) is not None:
            continue
        try:
            r = client.head("%s/%s" % (image.base, name))
            r.read()
            total += r.content_length() or 0
        except http.HttpError:
            pass
    return total


def _fetch(client, image, name):
    """A disk image file downloaded, and kept in ~/.baristore."""
    path = os.path.join(state.path(image.folder), name)
    os.makedirs(state.path(image.folder), exist_ok=True)
    try:
        r = client.get("%s/%s" % (image.base, name), timeout=60)
        if not r.ok:
            r.read()
            raise JitError("disk image download failed: HTTP %d" % r.status)
        data = r.read()
    except http.HttpError as e:
        raise JitError("disk image download failed: %s" % e) from e
    tmp = path + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, path)
    return data


def ddi_kept(image):
    """Whether the disk image's files are all downloaded already: nothing
    more is downloaded for them."""
    identity = _kept_identity(image)
    return identity is not None and all(kept_file(image, *p) is not None for p in _payloads(image, identity))


def ddi_files(client, progress, image):
    """The disk image's identity and payloads (downloaded once). A payload
    that is not the kept manifest's (a newer image is out): the manifest
    again, once."""
    progress("Downloading the developer disk image")
    identity = _kept_identity(image)
    for fresh in ((False, True) if identity else (True,)):
        if fresh:
            identity = _new_identity(client, image)
        payloads = []
        for name, digest in _payloads(image, identity):
            data = kept_file(image, name, digest)
            if data is None:
                data = _fetch(client, image, name)
                if hashlib.sha384(data).digest() != digest:
                    log("jit: %s is not the manifest's" % name)
                    break
            payloads.append(data)
        else:
            return identity, payloads
    raise JitError("The disk image's files do not match. Try again later.")


def tss_request(**fields):
    """What every request to Apple's signing server (TSS) says, and `fields`."""
    return {"@HostPlatformInfo": "mac", "@VersionInfo": "libauthinstall-1033.0.2",
            "@UUID": str(uuid.uuid4()).upper(), **fields}


def tss_ticket(client, req, *names):
    """The ticket Apple's signing server answers `req` with, under the first of `names` it has."""
    try:
        r = client.post(TSS_URL, headers={"Cache-Control": "no-cache", "Content-type": 'text/xml; charset="utf-8"',
                                          "User-Agent": "InetURL/1.0"},
                        body=plistlib.dumps(req, fmt=plistlib.FMT_XML), timeout=60)
        text = r.text()
    except http.HttpError as e:
        raise JitError("Apple's signing server: %s" % e) from e
    if "REQUEST_STRING=" not in text:
        raise JitError("Apple's signing server refused the disk image (%s)" % text.split("&REQUEST_STRING=")[0][:200])
    try:
        reply = plistlib.loads(text.split("REQUEST_STRING=", 1)[1].encode())
    except Exception as e:
        raise JitError("TSS answer: %s" % e) from e
    for name in names:
        if isinstance(reply.get(name), bytes):
            return reply[name]
    raise JitError("Apple's answer has no ticket")


def cryptex_ticket(client, identity, chip, nonce):
    """Apple's Cryptex1 ticket for this device and nonce (TSS)."""
    req = tss_request(**{
        "@Cryptex1,Ticket": True, "Cryptex1,ChipID": _number(identity.get("Cryptex1,ChipID"), "Cryptex1,ChipID"),
        "Cryptex1,ProductClass": _number(identity.get("Cryptex1,ProductClass"), "Cryptex1,ProductClass")})
    for key in ("Cryptex1,Type", "Cryptex1,SubType", "Cryptex1,UseProductClass", "Cryptex1,NonceDomain",
                "Cryptex1,Version", "Cryptex1,PreauthorizationVersion"):
        if key not in identity:
            raise JitError("the cryptex identity has no %s" % key)
        req[key] = identity[key]
    req["Cryptex1,Nonce"] = nonce
    production = chip.get("img4_chip_cpro")
    if not isinstance(production, (bool, int)):
        raise JitError("the device did not say whether it is a production device")
    req["Cryptex1,ProductionMode"] = bool(production)

    def field(k):
        v = chip.get(k)
        if not isinstance(v, int):
            raise JitError("the device sent no %s" % k)
        return v

    req["Cryptex1,UDID"] = field("img4_chip_chip").to_bytes(8, "big") + field("img4_chip_ecid").to_bytes(8, "big")
    req["Cryptex1,UniqueTagList"] = b""
    for key, entry in (identity.get("Manifest") or {}).items():
        if key.startswith("Cryptex1,") and isinstance(entry, dict) and _d(entry, "Info", "Personalize") is True \
                and "Digest" in entry:
            req[key] = {"Digest": entry["Digest"]}
    return tss_ticket(client, req, "Cryptex1,Ticket", "ApImg4Ticket")


def image_id(identity):
    """What a ticket is for besides the device: this cryptex's version and
    the digest of its disk image."""
    digest = _d(identity, "Manifest", "Cryptex1,GenericDmg", "Digest")
    return "%s %s" % (identity.get("Cryptex1,Version"), digest.hex() if isinstance(digest, bytes) else "")


def keep_ticket(identity, chip, nonce, ticket):
    """Apple's ticket kept with what it was made for (the nonce, the device's
    ECID, the image): once on the device the signature may outlive its
    restart (Kobiton's air-gapped guide mounts the image with no internet),
    and the install sends the nonce as persistent."""
    data = {"ticket": base64.b64encode(ticket).decode(), "nonce": nonce.hex(), "ecid": chip.get("img4_chip_ecid"),
            "image": image_id(identity), "at": time.strftime("%Y-%m-%d", time.gmtime())}
    try:
        state.write_private(state.path(TICKET), json.dumps(data))
    except OSError as e:
        log("jit: the ticket could not be kept: %s" % e)


def kept_ticket(identity, chip, nonce):
    """(ticket, the day it was kept) when the ticket kept is for this nonce,
    this device and this image, else None; each case logged (the owner's
    restart test proves which one a restart makes)."""
    try:
        data = json.loads(state.read_text(TICKET) or "null")
        ticket = base64.b64decode(data["ticket"], validate=True)
        want = (data["nonce"], data["ecid"], data["image"], str(data["at"]))
    except (ValueError, KeyError, TypeError):
        return None
    if want[1] is None or want[1] != chip.get("img4_chip_ecid"):
        log("jit: the kept ticket is for another device: Apple signs again")
    elif want[2] != image_id(identity):
        log("jit: the disk image changed since the kept ticket: Apple signs again")
    elif want[0] != nonce.hex():
        log("jit: the nonce changed since the kept ticket (%s): Apple signs again" % want[3])
    else:
        return ticket, want[3]
    return None


def forget_ticket():
    try:
        os.remove(state.path(TICKET))
    except OSError:
        pass


def ddi_nonce(session, identity):
    """What Apple signs the image for: the device's personalization
    identifiers and its nonce for this restart (cryptexd)."""
    chip = cryptexd(session, "read-personalization-id", {})
    if not isinstance(chip, dict):
        raise JitError("cryptexd sent no personalization identifiers")
    domain = _number(identity.get("Cryptex1,NonceDomain"), "Cryptex1,NonceDomain")
    blob = _d(cryptexd(session, "get-nonce", {"nonce-domain-handle": domain}), "nonce")
    # A 2-byte lead, the nonce, then its length as little-endian u32.
    if not isinstance(blob, bytes) or len(blob) < 6:
        raise JitError("cryptexd sent a malformed nonce")
    n = int.from_bytes(blob[-4:], "little")
    if 2 + n > len(blob):
        raise JitError("cryptexd sent a malformed nonce")
    return chip, blob[2:2 + n]


def ddi_install(session, identity, payloads, ticket):
    """The image installed with Apple's ticket (cryptexd)."""
    def need(k):
        if k not in identity:
            raise JitError("the cryptex identity has no %s" % k)
        return identity[k]

    properties = {"Cryptex1,UseProductClass": need("Cryptex1,UseProductClass"), "MountedCryptex": False,
                  "Cryptex1,SubType": _number(need("Cryptex1,SubType"), "Cryptex1,SubType"),
                  "Cryptex1,NonceDomain": _number(identity.get("Cryptex1,NonceDomain"), "Cryptex1,NonceDomain"),
                  "Cryptex1,Version": need("Cryptex1,Version"),
                  "Cryptex1,PreauthVersion": need("Cryptex1,PreauthorizationVersion")}
    # image, trustcache, ticket, info, volume hash: transfer ids 1-5.
    files = [payloads[0], payloads[1], ticket, payloads[2], payloads[3]]
    argv = {"auth": 0, "client-version": 3, "cryptex1-properties": properties, "image-type-index": I64(10),
            "nonce-persistence": 1, "persistence": 2}
    for i, key in enumerate(("image", "trustcache", "im4m", "info", "volumehash")):
        argv[key] = FileTransfer(i + 1, len(files[i]))
    cryptexd(session, "install", argv, [(i + 1, f) for i, f in enumerate(files)])
    log("jit: developer disk image installed")


# --- app service ----------------------------------------------------------------------

def launch(session, bundle_id, stopped, arguments=()):
    """Launches the app, stopped at its first instruction when `stopped`
    (apps served through brk must not run before the debugger is there), with
    `arguments` (LiveContainer's `-selected FOLDER`: the app it runs); its
    pid."""
    conn = session.connect((APP_SERVICE,))
    try:
        x = RemoteXpc.connect(conn)
        version = {"originalComponentsCount": I64(2), "components": [629, 3], "stringValue": "629.3"}
        request = {
            "CoreDevice.CoreDeviceDDIProtocolVersion": I64(0),
            "CoreDevice.action": {},
            "CoreDevice.coreDeviceVersion": version,
            "CoreDevice.deviceIdentifier": str(uuid.uuid4()),
            "CoreDevice.featureIdentifier": "com.apple.coredevice.feature.launchapplication",
            "CoreDevice.input": {
                "applicationSpecifier": {"bundleIdentifier": {"_0": bundle_id}},
                "options": {"arguments": list(arguments), "environmentVariables": {}, "standardIOUsesPseudoterminals": True,
                            "startStopped": stopped, "terminateExisting": True, "user": {"active": True},
                            "platformSpecificOptions": plistlib.dumps({}, fmt=plistlib.FMT_XML)},
                "standardIOIdentifiers": {}},
            "CoreDevice.invocationIdentifier": str(uuid.uuid4()),
        }
        x.send(request, True)
        reply = x.recv()
    finally:
        conn.close()
    output = _d(reply, "CoreDevice.output")
    if not isinstance(output, dict):
        raise JitError("the device did not launch the app: %r" % (_d(reply, "CoreDevice.error"),))
    pid = _d(output, "processToken", "processIdentifier")
    if not isinstance(pid, int):
        raise JitError("the launch answer has no process id")
    return pid


# --- debugserver -------------------------------------------------------------------------

class Gdb:
    """GDB remote serial protocol to debugserver, acknowledgements off."""

    def __init__(self, conn):
        self.conn, self.ack = conn, True

    def _byte(self, timeout=20):
        return self.conn.read_exact(1, timeout)[0]

    def send_raw(self, data):
        self.conn.write_all(data)

    def command(self, packet, timeout=20):
        self.send_raw(b"$%s#%02x" % (packet.encode(), sum(packet.encode()) & 0xFF))
        return self.response(timeout)

    def response(self, timeout=20):
        """One reply packet, with run-length encoding and escapes undone."""
        while self._byte(timeout) != ord("$"):
            pass
        out = bytearray()
        while True:
            b = self._byte(timeout)
            if b == ord("#"):
                break
            if b == ord("}"):
                out.append(self._byte(timeout) ^ 0x20)
            elif b == ord("*"):
                n = max(self._byte(timeout) - 29, 0)
                if out:
                    out += bytes((out[-1],)) * n
            else:
                out.append(b)
        self._byte(timeout)
        self._byte(timeout)
        if self.ack:
            self.send_raw(b"+")
        return out.decode("utf-8", "replace")


def register(stop, number):
    """A register from a stop reply ("…;10:0011223344556677;…"), little-endian hex."""
    key = ";%s:" % number
    at = stop.find(key)
    if at >= 0:
        at += len(key)
    elif stop.startswith(number + ":"):
        at = len(number) + 1
    else:
        return None
    try:
        return int.from_bytes(bytes.fromhex(stop[at:at + 16]), "little") if len(stop) >= at + 16 else None
    except ValueError:
        return None


def thread_of(stop):
    at = stop.find("thread:")
    return stop[at + 7:].split(";")[0] if at >= 0 else None


def le_hex(v):
    return (v & 0xFFFFFFFFFFFFFFFF).to_bytes(8, "little").hex()


def prepare_region(gdb, start, size):
    """Writes one byte to every 16 KiB page of the region, which makes the
    pages usable for JIT (StikDebug's prepare_memory_region)."""
    page = 16384
    pages = list(range((size + page - 1) // page))
    for at in range(0, len(pages), 128):
        batch = pages[at:at + 128]
        out = b""
        for p in batch:
            packet = ("M%x,1:69" % (start + p * page)).encode()
            out += b"$%s#%02x" % (packet, sum(packet) & 0xFF)
        gdb.send_raw(out)
        for _ in batch:
            gdb.response()


def copy_memory(gdb, dest, src, size):
    """Geode's `brk #0x70`: `size` bytes copied from `src` to `dest` in the
    app's memory, 16 KiB at a time (Geode.js)."""
    if size > 0x400000:
        log("jit: a copy of %d bytes asked for: too big, skipped" % size)
        return
    for at in range(0, size, 0x4000):
        n = min(0x4000, size - at)
        data = gdb.command("m%x,%x" % (src + at, n))
        if not data or data.startswith("E") or gdb.command("M%x,%x:%s" % (dest + at, n, data)) != "OK":
            log("jit: the copy stopped at %#x" % at)
            return


# StikDebug's scripts (StikDebug/Scripts, read 2026-12-03) and "attach only";
# a script the user imported is "js:<its name>" (jsjit.py).
DETACH, UNIVERSAL_JS, LEGACY_JS, GEODE_JS, MACIOS_JS = "detach", "universal", "legacy", "geode", "macios"
SCRIPTS = (DETACH, UNIVERSAL_JS, LEGACY_JS, GEODE_JS, MACIOS_JS)
# The apps StikDebug gives each script (AutoScriptAssignments.swift, the
# same day), by their name on the device.
ASSIGNED = (
    (UNIVERSAL_JS, ("Amethyst", "Andarium", "MeloNX", "XeniOS", "MeloCafe", "Manic EMU", "DukeX", "TachyonU",
                    "touchHLE", "HyperHLE", "Applesauce", "RPCS3", "AetherPS4", "Husk", "Utsuro", "Henge")),
    (GEODE_JS, ("Geode",)),
    (LEGACY_JS, ("UTM", "DolphiniOS", "Flycast", "ARMSX2 iOS")),
    (MACIOS_JS, ("maciOS",)))
# LiveContainer runs its apps in its own process: they ask through it, legacy
# ones and universal ones alike (StikDebug serves it with the script the user
# gave the app inside LiveContainer, which BariStore cannot see). Its copies
# too: com.kdt.LiveContainer2, 3 (compared without case).
SERVED_HOSTS = ("com.kdt.livecontainer",)
# The requests: `brk #0xf00d` with a command in x16 (universal.js), `brk
# #0x69` for one region (legacy.js, maciOS.js, Geode.js), `brk #0x68` with a
# script for StikDebug's JavaScript engine, Geode's `brk #0x70` (copy) and
# `brk #0x71` (let go).
UNIVERSAL_BRK, LEGACY_BRK, SCRIPT_BRK, COPY_BRK, LET_GO_BRK = 0xF00D, 0x69, 0x68, 0x70, 0x71
# Legacy requests a script answers before it lets go (legacy.js one, maciOS.js three).
LEGACY_REQUESTS = {LEGACY_JS: 1, MACIOS_JS: 3}
FOREVER = 24 * 3600


def _plain(name):
    """A name compared without case and accents ("MeloCafé" is "melocafe")."""
    return "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c)).casefold().strip()


def has_txm(facts):
    """Whether the device has TXM, which makes executable memory only through
    a debugger that answers the app's requests (plain attach and detach is
    enough without it): StikDebug's rule (ProcessInfo+TXM.swift), from the
    device's model and iOS (`facts`: RSD's ProductType and OSVersion). From
    iOS 27 every device but iPad8,11 and iPad8,12; on iOS 26 an iPhone from
    14,2 and an iPad from 14,5 (its numbers read as StikDebug does: 14,10 is
    14.1); before iOS 26 none."""
    product = str(facts.get("ProductType") or "")
    try:
        major = int(str(facts.get("OSVersion") or "").split(".")[0])
    except ValueError:
        return False
    if major >= 27:
        return product not in ("iPad8,11", "iPad8,12")
    m = re.match(r"(iPhone|iPad)(\d+),(\d+)$", product)
    if major < 26 or not m:
        return False
    version = int(m.group(2)) + int(m.group(3)) / 10 ** len(str(int(m.group(3))))
    return version >= (14.5 if m.group(1) == "iPad" else 14.2)


def known(script):
    """A script BariStore has: its own, or one the user imported."""
    from . import jsjit
    return script in SCRIPTS or jsjit.source(script) is not None


def choose(name, bundle_id, requests, facts, chosen=None, read=True):
    """The script for an app: the user's (`chosen`), else StikDebug's choice:
    none without TXM, its lists by name, LiveContainer served; for apps it
    does not list (StikDebug runs no script for them), what BariStore found
    in the app's code when it signed it (`requests`, codesign.jit_requests),
    so that any app made to ask is answered. An app whose code asks nothing
    is attached only: on TXM an app gets JIT memory only by asking, and kept
    attached for nothing, every signal it takes (an emulator's fault
    handlers) would go through the debugger. Code not read (`read` False):
    universal.js, which answers either kind of request. `facts` None (no
    connection yet): as with TXM."""
    if chosen and known(chosen):
        return chosen
    if facts is not None and not has_txm(facts):
        return DETACH
    if bundle_id.lower().startswith(SERVED_HOSTS):
        return UNIVERSAL_JS
    for script, names in ASSIGNED:
        if _plain(name) in {_plain(n) for n in names}:
            return script
    if not read:
        return UNIVERSAL_JS
    for script in (UNIVERSAL_JS, LEGACY_JS):
        if script in requests:
            return script
    return DETACH


def serve(gdb, script):
    """Answers the app's JIT requests until `script` lets go: "detached", or
    "ended" when the app quit meanwhile. Every script answers a universal and
    a legacy request alike (an app's universal request under legacy.js, a
    legacy app inside LiveContainer); what differs is when it lets go, as
    StikDebug's scripts do: universal.js when the app says so (and, as
    legacy.js, after a legacy request that came first), legacy.js after one
    legacy request, maciOS.js after three, Geode.js when Geode says so.
    Anything else that stops the app goes back to it, as without a debugger
    (a brk of its own included: kept, it would trap again at once, forever)."""
    left = LEGACY_REQUESTS.get(script)
    universal = False
    stop = gdb.command("c", timeout=FOREVER)
    while True:
        tid, pc = thread_of(stop), register(stop, "20")
        if tid is None or pc is None:
            if stop.startswith(("W", "X")):
                return "ended"
            stop = gdb.command("c", timeout=FOREVER)
            continue
        word = gdb.command("m%x,4" % pc)
        try:
            insn = int.from_bytes(bytes.fromhex(word[:8]), "little")
        except ValueError:
            insn = 0
        immediate = (insn >> 5) & 0xFFFF
        if insn & 0xFFE0001F != 0xD4200000 or not (
                immediate in (UNIVERSAL_BRK, LEGACY_BRK, SCRIPT_BRK)
                or (script == GEODE_JS and immediate in (COPY_BRK, LET_GO_BRK))):
            # The stop's own reply is the next stop: none is lost (a signal
            # sent to a thread included).
            stop = gdb.command("vCont;S%s:%s" % (stop[1:3], tid), timeout=FOREVER)
            continue
        x0, x1, x2, x16 = (register(stop, r) or 0 for r in ("00", "01", "02", "10"))
        gdb.command("P20=%s;thread:%s;" % (le_hex(pc + 4), tid))     # past the brk
        if immediate == UNIVERSAL_BRK:
            universal = True
            if x16 == 0:
                return "detached"
            if x16 == 1 and (x0 or x1):
                page = x0
                if page == 0:
                    r = gdb.command("_M%x,rx" % x1)
                    try:
                        page = int(r.strip(), 16)
                    except ValueError:
                        raise JitError("no RX memory: %s" % r)
                prepare_region(gdb, page, x1)
                gdb.command("P0=%s;thread:%s;" % (le_hex(page), tid))
                log("jit: region ready at %#x (%d bytes)" % (page, x1))
            elif x16 == 2:
                log("jit: the app sent a script for StikDebug's script engine: not run")
            elif x16 != 1:
                log("jit: command %d is unknown" % x16)
        elif immediate == LEGACY_BRK:
            size = x1 or (0x10000 if script == GEODE_JS else 0)
            prepare_region(gdb, x0, size)
            log("jit: legacy region ready at %#x (%d bytes)" % (x0, size))
            if left is not None:
                left -= 1
                if left == 0:
                    return "detached"
            elif script == UNIVERSAL_JS and not universal:
                return "detached"
        elif immediate == SCRIPT_BRK:
            log("jit: the app sent a script for StikDebug's script engine: not run")
        elif immediate == COPY_BRK:
            copy_memory(gdb, x0, x1, x2)
        else:
            return "detached"
        stop = gdb.command("c", timeout=FOREVER)


_serving = []
_serving_lock = threading.Lock()


def serving():
    """The apps BariStore serves now: threads that end when theirs lets go or
    quits (`baristore openjit` waits for them before it exits)."""
    with _serving_lock:
        _serving[:] = [t for t in _serving if t.is_alive()]
        return list(_serving)


def _served(gdb, script):
    how = serve(gdb, script)
    if how != "ended":
        gdb.command("D")
    return how


def _serve_on(own, conn, name, serving):
    """Serves on the app's own tunnel (`own`), with what StikDebug keeps for a
    debug session: a-Shell kept running
    behind the app (silent audio): a request that comes while a-Shell is
    stopped is never answered. `serving()` answers until the app is let go
    of; "detached" or "ended"."""
    release = awake.hold()
    try:
        how = serving()
        log("jit: %s %s" % (name, how))
    except Exception as e:
        # The tunnel went (a-Shell stopped, the device locked and slept): the
        # app runs on with what it was given.
        log("jit: serving %s ended: %s" % (name, e))
    finally:
        release()
        conn.close()
        own.close()


def enable(session, open_own, bundle_id, name, progress, script, arguments=(), js=None):
    """Enables JIT for `bundle_id` (`name`: its display name) with `script`
    (`choose`) and starts it with `arguments`. A served app is served on a
    thread of its own and its own tunnel (`open_own()`, as StikDebug's debug
    sessions have): the store's tasks may close theirs meanwhile. `js`: a
    script's (title, text, whether the device has TXM), run as StikDebug
    runs it (jsjit.py), which attaches by itself. The task ends once the app
    runs (owner, 1.2.4-alpha.2: "JIT aktifleştirilsin yeter")."""
    # Geode checks JIT in the process that runs the game. Starting its
    # menu and then relaunching loses the debugger attached to the first PID.
    if script == GEODE_JS and not arguments and (_plain(name) == "geode" or
                                                bundle_id.lower().startswith("com.geode.launcher.")):
        arguments = ("-selected", "com.robtop.geometryjump.app", "-selectedContainer", "GeometryDash")
    log("jit: %s with %s" % (bundle_id, js[0] + ".js" if js else script))
    served = js is not None or script != DETACH
    own = None
    if served:
        progress("Connecting for %s" % name)
        own = open_own()
    try:
        progress("Starting %s" % name)
        # An app that is only attached and detached starts running: one started
        # stopped stayed frozen after the detach (owner: JITProbe hung).
        pid = launch(own or session, bundle_id, served, arguments)
        log("jit: %s launched as pid %d" % (bundle_id, pid))
        progress("Attaching the debugger")
        conn = (own or session).connect((DEBUG_PROXY,))
    except BaseException:
        if own is not None:
            own.close()
        raise
    handed = False
    try:
        gdb = Gdb(conn)
        try:
            gdb.send_raw(b"++")
            if gdb.command("QStartNoAckMode") == "OK":
                gdb.ack = False
            attach = "" if js else gdb.command("vAttach;%x" % pid)
        except TimeoutError:
            raise JitError("debugserver did not answer")
        if attach.startswith("E"):
            raise JitError("debugserver could not attach (%s)." % attach)
        if not js and not re.match(r"^[TS][0-9a-fA-F]{2}", attach):
            raise JitError("debugserver did not confirm attachment to pid %d" % pid)
        if not served:
            # All JIT takes without TXM (StikDebug runs no script there): the
            # app is marked as debugged and makes its pages itself.
            try:
                gdb.command("D")
            except (TimeoutError, OSError):
                pass
            return "%s started with JIT." % name
        if js:
            from . import jsjit
            serving = lambda: jsjit.run(gdb, pid, js[1], js[0], js[2])
        else:
            serving = lambda: _served(gdb, script)
        t = threading.Thread(target=_serve_on, args=(own, conn, name, serving), daemon=True,
                             name="jit-%s" % bundle_id)
        with _serving_lock:
            _serving.append(t)
        t.start()
        handed = True
    finally:
        if not handed:
            conn.close()
            if own is not None:
                own.close()
    return "%s started with JIT. Keep %s open in the background." % (name, ashell.app_name())
