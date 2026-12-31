"""From an IPA to an app on the device: App IDs (one per app/extension), app
groups for the apps that need one, optional Increased Memory Limit,
profiles, signing, the loopback install, the pairing file written into the
apps that refresh themselves, and our record of what is installed."""

import base64
import io
import json
import os
import pkgutil
import plistlib
import re
import secrets
import shutil
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from . import der, icons, package, state, store
from .apple import portal as portal_mod
from .device import services
from .device.session import OpenError
from .log import line as log
from .sign import bundle, codesign, p12

# What an app does with BariStore's files (`kind_for`), from its IPA, never
# from the identifier it was installed under: an App ID can be reused for
# any app.
SIDESTORE = "sidestore"                       # reads the pairing file and ALTCertificate.p12
ALTSTORE = "altstore"                         # the same, its own file names
LIVECONTAINER = "livecontainer"               # takes the certificate through its URL scheme
LIVECONTAINER_SIDESTORE = "livecontainer+sidestore"   # SideStore's files inside it
STIKDEBUG = "stikdebug"                       # reads the pairing file

INCREASED_MEMORY = "com.apple.developer.kernel.increased-memory-limit"
EXTENDED_ADDRESSING = "com.apple.developer.kernel.extended-virtual-addressing"
IMPORT_INSTEAD = "Import that device's certificate instead"


class InstallError(Exception):
    pass


class RegistryError(InstallError):
    """iOS finished installation. Only the local record needs retrying."""



LIVECONTAINER_COPIES = ("LiveContainer2", "LiveContainer3")


def clean_name(value):
    if not isinstance(value, str) or len(value) > 80 or any(
            not ch.isprintable() and ch not in ("\u200d", "\u00a0") for ch in value):
        raise ValueError("Invalid app name.")
    return value.strip()


class Options:
    """remove_extensions: leave app extensions and the watch app out (saves
    App IDs: a free team gets 10 a week); increased_memory: ask Apple for Increased Memory
    Limit on the main App ID; icon: a picture of the user's as the app's icon
    (a file in app-icons/), "" keeps the app's own; copy: "LiveContainer2" or
    "LiveContainer3", made from LiveContainer as LiveContainer makes them
    (bundle.livecontainer_copy), "" for the app as it is; main_profile: the
    extensions are signed with the app's profile, as SideStore's "Keep App
    Extensions (Use Main Profile)" signs them: one App ID for the whole app
    (an app installed before 1.3.4 has an App ID for each); keep_id: signed
    with a certificate, the app keeps its own identifier, so the
    notifications sent to it reach it (issue 57; an app installed before
    keeps the identifier it has); entitlements: what a module asks of the main
    app's profile (True: it must grant it, False: it is left out);
    watch_app: its Apple Watch app is signed for the paired watch and
    installed on it; keep_signature: a module's app installed as it is signed, by whom it is,
    with nothing of BariStore's in it; effects: 1.6's modules (modules.settle);
    libraries: the .dylib files added to it, by their names in libraries/ (libraries.py)."""

    def __init__(self, remove_extensions=False, increased_memory=False, icon="", copy="", main_profile=False,
                 keep_id=False, rename="", effects=None, entitlements=None, keep_signature=False,
                 watch_app=False, libraries=()):
        self.libraries = [n for n in libraries if isinstance(n, str)] if isinstance(libraries, (list, tuple)) else []
        self.remove_extensions, self.increased_memory, self.icon = remove_extensions, increased_memory, icon
        self.rename = clean_name(rename)
        self.effects = dict(effects) if isinstance(effects, dict) else {}
        self.entitlements = {k: v for k, v in entitlements.items() if isinstance(k, str) and isinstance(v, bool)} \
            if isinstance(entitlements, dict) else {}
        self.keep_signature, self.watch_app = keep_signature, watch_app
        self.copy = copy if copy in LIVECONTAINER_COPIES else ""
        self.main_profile, self.keep_id = main_profile, keep_id

    def json(self):
        return {"remove_extensions": self.remove_extensions, "increased_memory": self.increased_memory,
                "icon": self.icon, "copy": self.copy, "main_profile": self.main_profile, "keep_id": self.keep_id, "rename": self.rename,
                **{k: getattr(self, k) for k in ("effects", "entitlements", "keep_signature", "watch_app", "libraries") if getattr(self, k)}}

    def but(self, **changes):
        """These options with `changes`."""
        return Options.of({**self.json(), **changes})

    @classmethod
    def of(cls, d):
        d = d if isinstance(d, dict) else {}
        text = lambda k: d.get(k) if isinstance(d.get(k), str) else ""
        return cls(d.get("remove_extensions") is True, d.get("increased_memory") is True, text("icon"), text("copy"),
                   d.get("main_profile") is True, d.get("keep_id") is True, text("rename"), d.get("effects"), d.get("entitlements"),
                   d.get("keep_signature") is True, d.get("watch_app") is True, d.get("libraries"))


# Installed: what BariStore keeps of an app it installed (installed.json).
FIELDS = {"bundle_id": "", "original_id": "", "name": "", "version": "", "source_url": "", "ipa_path": "",
          "team": "", "expires": 0, "installed_at": 0, "icon_url": "", "ids": {}, "increased_memory": False,
          "kind": "", "cert_serial": "", "store_key": "", "origin": "", "channel": "", "custom_icon": "",
          "lc_cert": "", "jit_requests": [], "jit_read": False, "version_date": "", "ipa_version": "",
          "ipa_build": "", "ipa_id": "", "profile_groups": {}, "modules": {}, "path": "", "watch_until": 0}


class Installed:
    """bundle_id as installed (with .TEAM); ids: the identifier each
    app/extension bundle was installed under (bundle dir -> identifier), so
    a refresh keeps them; increased_memory: as found in the installed
    profile; cert_serial: the certificate it was signed with (while BariStore
    signs with it, a refresh only needs new profiles); store_key, origin,
    channel: where in the catalog it came from, to offer its updates;
    custom_icon: the user's picture it was signed with ("" its own);
    lc_cert: LiveContainer's certificate for its JIT-less mode;
    version: as its source lists it (store.newer: its updates); version_date:
    its version's date as its source gave it; ipa_version, ipa_build: what
    the IPA it was signed from says (CFBundleShortVersionString,
    CFBundleVersion), written at every signing: a refresh never changes them
    (issue 56);
    modules: what changed it before it was signed (modules.remembered);
    path: its folder on the device since BariStore installed it, "" when not
    known: another one means that another tool installed it again (issue 127);
    watch_until: when its app on the Apple Watch ends;
    jit_requests: the kinds of JIT request found in its code when it was
    signed (codesign.jit_requests), or since (`jit_read`: whether its code
    was read; apps 1.3.2 and older signed were not)."""

    def __init__(self, **kw):
        for k, default in FIELDS.items():
            v = kw.get(k)
            if isinstance(default, bool):
                ok = isinstance(v, bool)
            elif isinstance(default, int):
                ok = isinstance(v, int) and not isinstance(v, bool)
            else:
                ok = isinstance(v, type(default))
            setattr(self, k, v if ok else type(default)(default))
        self.options = kw.get("options") if isinstance(kw.get("options"), Options) else Options.of(kw.get("options"))

    def json(self):
        d = {k: getattr(self, k) for k in FIELDS}
        d["options"] = self.options.json()
        return d

    def copy(self, **changes):
        d = self.json()
        d.update(changes)
        d["options"] = changes.get("options", self.options)
        return Installed(**d)

    def appnest_instance(self):
        """Identify installed AppNest copies without relying on their display names."""
        if self.origin not in (store.OLD_APPNEST, store.APPNEST_SOURCE) and self.source_url != store.APPNEST_IPA:
            return 0
        if self.options.copy:
            return {"LiveContainer2": 2, "LiveContainer3": 3}.get(self.options.copy, 0)
        return {"com.kdt.livecontainer": 1, "com.kdt.livecontainer2": 2,
                "com.kdt.livecontainer3": 3}.get(self.original_id.lower(), 0)

    def shown_icon(self):
        """The icon My Apps shows: the one the app on the device has."""
        return icons.custom_icon_url(self.custom_icon) if self.custom_icon else self.icon_url

    def signing_options(self):
        """The options the app is signed with again (an update, a full
        refresh): its own, and Increased Memory Limit kept once it has it."""
        return self.options.but(increased_memory=self.options.increased_memory or self.increased_memory)


def custom_identifier(typed, team=""):
    """An identifier typed for a custom App ID: letters, digits, '-' and '.',
    with the team appended as BariStore's own are (an App ID belongs to one
    team everywhere); as typed for a certificate (no `team`)."""
    i = typed.strip()
    ok = "." in i and not i.startswith(".") and not i.endswith(".") and ".." not in i and \
        all(c.isascii() and (c.isalnum() or c in ".-") for c in i)
    if not ok:
        raise InstallError("A custom App ID looks like com.example.app: letters, digits, '-' and dots.")
    full = new_identifier(i, team) if team else i
    if len(full) > 155:
        raise InstallError("That App ID is too long.")
    return full


def kind_for(original_id, sidestore_inside):
    """What an app is, from its original identifier and whether SideStore is
    built in. Beta builds of the stores read none of our files."""
    if ".Beta" in original_id:
        return ""
    if original_id.startswith("com.SideStore.SideStore"):
        return SIDESTORE
    if original_id.startswith("com.rileytestut.AltStore"):
        return ALTSTORE
    if original_id.startswith("com.kdt.livecontainer"):
        return LIVECONTAINER_SIDESTORE if sidestore_inside else LIVECONTAINER
    if original_id.startswith("com.stik."):
        return STIKDEBUG
    return ""


def has_sidestore_framework(ipa):
    return any("/Frameworks/SideStoreApp.framework/" in p or "/Frameworks/SideStore.framework/" in p
               for p in ipa.files)


def guess_kind(e):
    """The kind of an entry recorded before kinds were."""
    return kind_for(e.original_id, "SideStore" in e.name or "SideStore" in e.source_url)


def takes_certificate(kind):
    """Whether apps of `kind` keep a certificate of their own for JIT-less
    mode (given through livecontainer://certificate)."""
    return kind in (LIVECONTAINER, LIVECONTAINER_SIDESTORE)


def reads_pairing_file(kind):
    return kind in (SIDESTORE, ALTSTORE, LIVECONTAINER_SIDESTORE, STIKDEBUG)


def registry_path():
    return state.path("installed.json")


def installed():
    raw = state.read_json(registry_path())
    out = []
    for d in raw if isinstance(raw, list) else []:
        if isinstance(d, dict):
            e = Installed(**json.loads(json.dumps(d)))      # its own copy: the file's value is kept (state.read_json)
            if not e.bundle_id:
                continue                                    # no record of an app (M11: another build's file)
            if e.ipa_path and not os.path.isfile(e.ipa_path):
                # An update of a-Shell or a restore can give its folder another path.
                here = os.path.join(state.path("ipas"), os.path.basename(e.ipa_path))
                e.ipa_path = here if os.path.isfile(here) else e.ipa_path
            if not e.kind:
                e.kind = guess_kind(e)
            # The original LiveContainer uses the same ID. Only rename verified AppNest sources.
            appnest = e.origin in (store.OLD_APPNEST, store.APPNEST_SOURCE)
            instance = e.appnest_instance()
            if instance:
                e.name = "AppNest" if instance == 1 else "AppNest %d" % instance
            if appnest and e.original_id in (
                    "com.kdt.livecontainer", "com.kdt.LiveContainer2", "com.kdt.LiveContainer3"):
                e.origin = store.APPNEST_SOURCE
                e.store_key = "appnest:" + e.original_id
                e.channel = ""
            # BariStore's source offers what came from its picks and from a retired default (1.4.3): their updates
            # come from there, its stable releases as a source's ("stable" was the picks').
            if e.origin and (store.is_own(e.origin) or store.address(e.origin) in map(store.address, store.RETIRED)):
                e.origin = store.OWN
                e.channel = "" if e.channel == "stable" else e.channel
            out.append(e)
    return out


def save_installed(entries):
    try:
        state.write_private(registry_path(), json.dumps([e.json() for e in entries], indent=2))
    except OSError as e:
        raise InstallError("Could not save the app list. Check free space and try again.") from e


def now():
    return int(time.time())


def livecontainer_group(team):
    """The app group of the LiveContainer BariStore installed, which its copies
    share (LCSharedUtils.appGroupID): SideStore's for LiveContainer+SideStore."""
    lc = next((e for e in installed() if e.kind in (LIVECONTAINER, LIVECONTAINER_SIDESTORE)), None)
    if lc is None:
        raise InstallError("Install LiveContainer first: its copies share its apps.")
    if lc.kind == LIVECONTAINER_SIDESTORE:
        return "group.com.SideStore.SideStore.%s" % team
    return "group.com.kdt.livecontainer.%s" % team


def groups_for(original_main, team, ipa):
    """The app groups an app is given: for apps whose own code reads
    ALTAppGroups, the group id each looks up (behaviour as documented by
    nab138/isideload); for any other app that came signed with app groups,
    all of them under this team, as AltStore and SideStore give an
    app its groups (FetchProvisioningProfilesOperation: the group's
    identifier, a dot, the team's). An app that finds its group in its own
    entitlements has no container without one: iSH's AppGroup.m, and LinPad
    after it, whose Linux system lives there (a user, on 1.4.0: LinPad
    failed at its file system, Feather's copy did not). Only the first was
    given before 1.7.4 (issue 156): an app found no container for its others.
    LiveContainer + SideStore gets its own (SideStore's, AltStore's) behind
    the one its apps are in: LiveContainer looks at SideStore's first."""
    signed = [g if g.endswith("." + team) else "%s.%s" % (g, team) for g in ipa.signed_app_groups()]
    base = original_main.removesuffix(".Beta")
    if base == "com.kdt.livecontainer" and has_sidestore_framework(ipa):
        return list(dict.fromkeys(["group.com.SideStore.SideStore.%s" % team] + signed))
    if base in ("com.SideStore.SideStore", "com.rileytestut.AltStore", "com.kdt.livecontainer"):
        return ["group.%s.%s" % (original_main, team)]
    return list(dict.fromkeys(signed))


def new_identifier(original, team):
    return original if original.endswith("." + team) else "%s.%s" % (original, team)


def app_id_name(original, main_identifier, identifier, name, team):
    """The name the App ID `identifier` of a bundle called `name` is
    registered with, for an app first `original` installed as
    `main_identifier`: the bundle's name under the app's own identifier
    (`new_identifier`, `fresh_identifier`), else the identifier as Xcode
    names its App IDs ("XC com example app"): an app under a custom or
    random identifier is not named to Apple (issue #22: a custom App ID
    still sent the app's name)."""
    plain = lambda i: ".".join(p for p in i.split(".") if p != team)
    base, own = plain(main_identifier), plain(original)
    if base == own or (base.startswith(own) and base[len(own):].isdigit()):
        return name
    return "XC " + plain(identifier).replace(".", " ")


def fresh_identifier(original, team, on_device):
    """"New App ID": the app's own identifier (when its App ID is left from an
    earlier install, that one is taken again), unless an app on the device is
    installed under it: then the first of `original`2, 3… that none is, so a
    new install never takes another app's place."""
    own = new_identifier(original, team)
    if own not in on_device:
        return own
    base = own.removesuffix("." + team)
    n = 2
    while "%s%d.%s" % (base, n, team) in on_device:
        n += 1
    return "%s%d.%s" % (base, n, team)


def device_ids(session):
    """The identifiers of the apps on the device."""
    return [a["CFBundleIdentifier"] for a in services.installed_apps(session)
            if isinstance(a.get("CFBundleIdentifier"), str)]


class Reuse:
    """App IDs chosen on the install sheet: `pick` the App ID the app takes
    (an app the device has under it is replaced), None a new one
    (`fresh_identifier`); `extensions`: extensions also take unused App IDs
    under the app's; `typed`: `pick` is a custom one, which a certificate
    signs under too (issue 173; the Apple ID's App IDs are none of its)."""

    def __init__(self, pick=None, extensions=False, typed=False):
        self.pick, self.extensions, self.typed = pick, extensions, typed


class Context:
    """What one install needs: the signed-in GrandSlam and account, the team,
    the device (udid, name, session), `ask(title, message, options)` for the
    user's choice (None: cancelled), the App ID choice, and on a refresh the
    app's identifier and its bundles' identifiers (`previous`)."""

    def __init__(self, gs, account, team, udid, device_name, session, ask, reuse=None, previous=None, tv=False):
        self.tv = tv
        self.gs, self.account, self.team = gs, account, team
        self.udid, self.device_name, self.session, self.ask = udid, device_name, session, ask
        self.reuse, self.previous = reuse or Reuse(), previous

    def authorize(self, kind, bid, serial):
        if self.ask("Send the signing key and certificate?", bid, ["Allow once", "Cancel"]) != "Allow once":
            raise InstallError("Cancelled.")


class Shared:
    """What every app of one task shares, asked for once: the certificate,
    the team's App IDs (App IDs the task adds join them) and the device's
    apps (the device registered too)."""

    def __init__(self, cert, app_ids, on_device):
        self.cert, self.app_ids, self.on_device = cert, app_ids, on_device


def shared(portal, team, udid, device_name, session, ask):
    """The four requests behind Shared, at the same time; the device's apps
    from `session`, or as a list read before (on mobile data, the device
    not reached yet: S27)."""
    with ThreadPoolExecutor(4) as pool:
        cert = pool.submit(certificate, portal, team, ask)
        device = pool.submit(portal.ensure_device, team, udid, device_name)
        app_ids = pool.submit(portal.app_ids, team)
        on_device = None if isinstance(session, list) else pool.submit(device_ids, session)
        device.result()
        return Shared(cert.result(), app_ids.result(), list(session) if on_device is None else on_device.result())


def in_watch(dir):
    """Whether the bundle in this folder of an app runs on the Apple Watch."""
    return "/Watch/" in dir + "/"


def paired_watches(session):
    """The UDIDs of the Apple Watches paired with the device; none when it does not say (an iPad has none)."""
    if session is None or isinstance(session, list):
        log("install: the device is not reached yet: its watches are not known")
        return []
    try:
        watches = services.paired_watches(session)
    except (services.ServiceError, OpenError, OSError, ValueError) as e:
        log("install: the paired watches could not be read: %s" % e)
        return []
    log("install: %d paired watch%s" % (len(watches), "" if len(watches) == 1 else "es"))
    return watches


def register_watches(portal, team, watches):
    """Registers the paired Apple Watches with the team: watchOS refuses a watch app whose profile does not list the
    watch ("its integrity could not be verified"). The device's own app installs without them, so what fails here is
    only logged."""
    for udid in watches:
        try:
            new = portal.ensure_device(team, udid, "Apple Watch", watch=True)
            log("install: a watch %s" % ("is registered now" if new else "was registered already"))
        except portal_mod.SessionEnded:
            raise
        except portal_mod.PortalError as e:
            log("install: a watch could not be registered: %s" % e)


def date(unix):
    return time.strftime("%Y-%m-%d", time.gmtime(unix))


def identifiers(apps, main, main_new, previous=None):
    """The identifier each app/extension bundle gets: the previous install's,
    else the original with the team appended; extensions stay under the app."""
    out = {}
    for b in apps:
        kept = (previous or {}).get(b.dir)
        if b.dir == main.dir:
            out[b.dir] = main_new
        elif kept and kept.startswith(main_new + "."):
            out[b.dir] = kept
        elif b.id.startswith(main.id + "."):
            out[b.dir] = "%s.%s" % (main_new, b.id[len(main.id) + 1:])
        else:
            name = "%s.%s" % (main_new, b.id.rsplit(".", 1)[-1] or "extension")
            out[b.dir] = next(i for i in [name] + ["%s%d" % (name, n) for n in range(2, len(apps) + 2)]
                              if i not in out.values())
    return out


def fewer(own, opts):
    """What makes an app need fewer App IDs, said when Apple has too few."""
    if opts.watch_app and any(in_watch(b.dir) for b in own):
        return " Install on Apple Watch needs more of them."
    return " Use main profile needs only one." if len(own) > 1 else ""


def fit_app_ids(ctx, apps, own, main, ids, sh, status, opts):
    """Makes the App IDs fit a free team's 10: when more are needed than are
    left, App IDs of apps no longer on the device are reused (asking first).
    `own`: the bundles that get an App ID of their own (with Use main profile
    the app alone). The app takes one whole; its extensions take unused App
    IDs under it when the settings allow, else new ones. A paid team has no
    such limit."""
    existing = sh.app_ids
    known = lambda i: any(a.identifier == i for a in existing)
    missing = lambda: sum(1 for b in own if not known(ids[b.dir]))
    left = max(portal_mod.FREE_APP_IDS - len(existing), 0) if ctx.team.free else 1 << 30
    wants_extensions = ctx.reuse.extensions and len(own) > 1
    if missing() <= left and not wants_extensions:
        return
    status("Looking for App IDs to reuse")
    in_use = lambda i: any(i == d or i.startswith(d + ".") for d in sh.on_device)
    taken = set(ids.values())
    free = [a for a in existing if not in_use(a.identifier) and a.identifier not in taken]
    nxt = min((a.expires for a in existing if a.expires > 0), default=None)

    def out_of_ids():
        when = " The next one frees up on %s." % date(nxt) if nxt else ""
        return InstallError("Not enough App IDs: this app needs %d, %d of %d are left.%s%s"
                            % (missing(), left, portal_mod.FREE_APP_IDS, when, fewer(own, opts)))

    if missing() > left and not known(ids[main.dir]):
        if not free:
            raise out_of_ids()
        # Ask which App ID of an app that is gone the new one takes.
        labels = ["%s (%s)" % (a.name, a.identifier) for a in free]
        message = ("This app needs %d new App IDs; %d of %d are left. Reuse one of an app not on this device:"
                   % (missing(), left, portal_mod.FREE_APP_IDS))
        pick = ctx.ask("Not enough App IDs", message, labels + ["Cancel"])
        if pick not in labels:
            raise InstallError("Cancelled")
        chosen = free.pop(labels.index(pick))
        log("install: reusing App ID %s for %s" % (chosen.identifier, main.name))
        ids.clear()
        ids.update(identifiers(apps, main, chosen.identifier))
    if wants_extensions or missing() > left:
        main_new = ids[main.dir]
        for b in own:
            if b.dir == main.dir or known(ids[b.dir]):
                continue
            at = next((i for i, a in enumerate(free) if a.identifier.startswith(main_new + ".")), None)
            if at is not None:
                pick = free.pop(at)
                log("install: reusing App ID %s for %s" % (pick.identifier, b.name))
                ids[b.dir] = pick.identifier
    if missing() > left:
        raise out_of_ids()


def certificate(portal, team, ask):
    """The signing certificate. When the Apple ID has no room for a new one,
    the user picks one to revoke: nothing is revoked without asking (a
    BariStore certificate this device cannot sign with is most likely
    BariStore's on another device with the same Apple ID)."""
    try:
        return portal.certificate(team)
    except portal_mod.PortalError as e:
        if e.code != portal_mod.CERTS_FULL:
            raise
    certs = portal.certificate_list(team)
    labels = ["Revoke %s%s (%s)" % (c.name, ", until %s" % date(c.expires) if c.expires else "", c.serial[-6:])
              for c in certs]
    another = any(c.name == portal_mod.MACHINE_NAME for c in certs)
    options = labels + ([IMPORT_INSTEAD] if another else []) + ["Cancel"]
    if another:
        message = ("No room for another certificate. BariStore's is another device's: revoking it stops that "
                   "device's apps. To share it, export it there (Certificates › Export) and import it here.")
    else:
        message = ("Your Apple ID has %d certificates, the most Apple allows. Revoke one? Its apps stop opening "
                   "until installed again." % len(certs))
    pick = ask("No room for a certificate", message, options)
    if pick == IMPORT_INSTEAD:
        raise InstallError("Nothing was revoked. Export the certificate on the other device and import it here "
                           "(Options › Apple ID › Certificates).")
    if pick not in labels:
        raise InstallError("Cancelled: no certificate was revoked.")
    c = certs[labels.index(pick)]
    log("install: revoking a certificate")
    portal.revoke(team, c.serial)
    return portal.certificate(team)


class Prepared:
    def __init__(self, path, size, main_id, expires, version, ids, increased_memory, kind, cert_serial, requests):
        self.path, self.size, self.main_id, self.expires, self.version = path, size, main_id, expires, version
        self.ids, self.increased_memory, self.kind, self.cert_serial = ids, increased_memory, kind, cert_serial
        self.requests = sorted(requests)
        self.profile_groups = {}
        self.for_watch = None       # its watch app signed for a paired watch; False: none is paired; None: not wanted


INTERMEDIATES = ("AppleWWDRCAG3.cer", "AppleWWDRCAG4.cer", "AppleWWDRCAG5.cer", "AppleWWDRCAG6.cer",
                 "AppleWWDRCAG2.cer")
ROOTS = ("AppleRootCA.cer", "AppleRootCAG3.cer")


def _cert(name):
    return pkgutil.get_data(__package__, "certs/" + name)


def chain_for(leaf_info):
    """The leaf's Apple intermediate and root, from the ones BariStore knows."""
    for name in INTERMEDIATES:
        cert = _cert(name)
        info = der.cert_info(cert)
        if info.subject != leaf_info.issuer:
            continue
        chain = [cert]
        for root in ROOTS:
            r = _cert(root)
            if der.cert_info(r).subject == info.issuer:
                chain.append(r)
                break
        return chain
    raise InstallError("BariStore does not know the Apple CA that issued the certificate.")


def read_ipa(ipa_path, opts, team, status, progress):
    """The IPA read and changed as the options say (extensions removed, a
    LiveContainer copy, the user's icon): it and its main app. Shared with
    the enterprise certificate's signing."""
    started = time.monotonic()
    status("Reading the app")
    shown = [-1]

    def reading(done, total):
        pct = done * 100 // max(total, 1)
        if pct != shown[0]:
            shown[0] = pct
            progress("Reading the app", pct)

    ipa = bundle.Ipa(ipa_path, reading)
    log("install: read in %.1f s%s" % (time.monotonic() - started, "; %d files that are not the app's left out"
                                         % ipa.left_out if ipa.left_out else ""))
    if opts.remove_extensions:
        log("install: removed %d extension files" % ipa.drop_extensions())
    for watch in ipa.drop_unmatched_watch_siri():
        log("install: %s: its Siri extension is left out, as the app has none for it" % watch.rsplit("/", 1)[-1])
    if opts.copy:
        bundle.livecontainer_copy(ipa, opts.copy, team)
    main = ipa.main_app()
    if opts.rename:
        bundle.rename_app(ipa, main, opts.rename)
    if opts.icon:
        picture = icons.custom_icon(opts.icon)
        if picture is None:
            raise InstallError("The icon you chose is gone: choose it again.")
        try:
            bundle.replace_icon(ipa, main, picture)
        except ValueError as e:
            log("install: the icon cannot be used: %s" % e)
            raise InstallError("The icon you chose cannot be used: choose another.")
    return ipa, main


def wanted_entitlements(opts, entitlements):
    """What a module asked of the main app's profile (`Options.entitlements`)."""
    for key, on in opts.entitlements.items():
        if not on:
            entitlements.pop(key, None)
        elif entitlements.get(key) is not True:
            raise InstallError("The signing profile does not allow %s." % key)


NOT_FOR_TV, FOR_TV = "This app is not made for Apple TV.", "This app is for Apple TV."


def fits(ipa_path, facts, tv=False):
    """Raises InstallError when the app in `ipa_path` is not for the device it would go to: another kind of device, an
    iPad's app on an iPhone, a newer system. Asked before anything is signed: iOS says it only after all of it was
    sent. `facts`: the device's ProductType and OSVersion, as far as they are known; `tv`: it is an Apple TV."""
    pack = package.Package(ipa_path)
    try:
        info = pack.info()
    finally:
        pack.close()
    platforms = info.get("CFBundleSupportedPlatforms")
    if isinstance(platforms, list) and platforms and ("AppleTVOS" if tv else "iPhoneOS") not in platforms:
        raise InstallError(NOT_FOR_TV if tv else FOR_TV if "AppleTVOS" in platforms else
                           "This app is not made for iPhone and iPad.")
    families = info.get("UIDeviceFamily")
    families = [str(f) for f in (families if isinstance(families, list) else [families]) if f]
    if families and "3" in families and len(families) == 1 and not tv:
        raise InstallError(FOR_TV)
    if families == ["2"] and str(facts.get("ProductType") or "").startswith(("iPhone", "iPod")):
        raise InstallError("This app is for iPad only.")

    def number(v):
        parts = [int(n) for n in re.findall(r"\d+", str(v or ""))[:3]]
        return parts + [0] * (3 - len(parts)) if parts else None
    wants, has = number(info.get("MinimumOSVersion")), number(facts.get("OSVersion"))
    if wants and has and wants > has:
        raise InstallError("This app needs %s %s; the device has %s." % (
            "tvOS" if tv else "iOS", info["MinimumOSVersion"], facts["OSVersion"]))


# What an app that came with no entitlements (built unsigned) still says it uses, in its Info.plist.
USES = {"NSHealthShareUsageDescription": "com.apple.developer.healthkit",
        "NSHealthUpdateUsageDescription": "com.apple.developer.healthkit",
        "NSHomeKitUsageDescription": "com.apple.developer.homekit"}
# Not turned on for an app: App Groups have a way of their own (`groups_for`), memory is an option, and the others need
# something set up for them, or a free team never has them (Impactor's list).
NOT_ASKED = {"APP_GROUPS", *portal_mod.MEMORY, "AUTOFILL_CREDENTIAL_PROVIDER", "APPLE_ID_AUTH", "NETWORK_SLICING",
             "MERCHANT_ACCESSIBILITY_CONTROL", "ICLOUD", "ICLOUD_EXTENDED_SHARE_ACCESS", "IN_APP_PURCHASE", "JOURNALING_SUGGESTIONS",
             "MDM_MANAGED_ASSOCIATED_DOMAINS"}


def came_with(ipa, apps, own, main):
    """The entitlements each bundle of `own` came signed with: {its folder: {key: value}}. The app's has those of the
    extensions that go on its profile too."""
    out = {b.dir: {} for b in own}
    with bundle.archive(ipa.path) as reader:
        for b in apps:
            if b.dir not in out and in_watch(b.dir):
                continue
            signed = ipa.signed_entitlements(b.dir + "/" + b.executable, reader)
            if not signed:
                signed = {key: True for said, key in USES.items() if b.info.get(said)}
            for key, value in signed.items():
                if value:
                    out[b.dir if b.dir in out else main.dir].setdefault(key, value)
    return out


def wanted_capabilities(portal, team, came):
    """The capabilities the App ID of each bundle needs for what it came signed with (issue 175: HealthKit was in no
    profile, so the app had no Apple Health): {its folder: [capability]}. Nothing is asked for apps that need none."""
    special = {k for keys in came.values() for k in keys if k.startswith("com.apple.") and k not in (
        bundle.APP_GROUPS, INCREASED_MEMORY, EXTENDED_ADDRESSING, "com.apple.developer.team-identifier")}
    if not special:
        return {}
    try:
        by_key = portal.capabilities(team)
    except portal_mod.PortalError as e:
        log("install: the capabilities could not be read: %s" % e)
        return {}
    return {d: sorted({by_key[k] for k in keys if k in special and k in by_key} - NOT_ASKED) for d, keys in came.items()}


def with_more_memory(ipa, main, own, for_watch):
    """The bundles Increased Memory Limit is for: the app, and an extension with an App ID of its own that came signed
    with a memory entitlement (LiveContainer's LiveProcess, which runs apps in windows of their own; issue 140)."""
    with bundle.archive(ipa.path) as reader:
        return {main.dir} | {b.dir for b in own if b.dir != main.dir and not for_watch(b) and any(
            ipa.signed_entitlements(b.dir + "/" + b.executable, reader).get(k) is True
            for k in (INCREASED_MEMORY, EXTENDED_ADDRESSING))}


def as_signed(ipa_path, udid):
    """An IPA installed as whoever made it signed it (`Options.keep_signature`): what is looked at is whether iOS can
    take it at all, so a wrong one is said here and not after it was sent. No profile inside is an App Store app:
    it does not expire, and runs where its licence (SC_Info) is this device's Apple ID's."""
    pack = package.Package(ipa_path)
    try:
        info = pack.info()
        executable, main_id = info.get("CFBundleExecutable"), info.get("CFBundleIdentifier")
        if not isinstance(executable, str) or not isinstance(main_id, str):
            raise InstallError("The app's Info.plist cannot be read.")
        signed, encrypted = pack.signature(executable)
        if not signed:
            raise InstallError("This app is not signed: it cannot be installed as it is.")
        files = {p.casefold() for p, _ in pack.list()}
        if encrypted and "sc_info/%s.sinf" % executable.casefold() not in files:
            raise InstallError("This App Store app has no licence in its IPA: iOS would not open it.")
        expires = 0
        if "embedded.mobileprovision" in files:
            p = bundle.profile_plist(pack.read("embedded.mobileprovision"))
            expires = der.unix(p.get("ExpirationDate")) or 0
            devices = p.get("ProvisionedDevices")
            if 0 < expires <= now():
                raise InstallError("This app's signature has expired.")
            if isinstance(devices, list) and udid and udid not in devices:
                raise InstallError("This app is signed for other devices.")
        version = info.get("CFBundleShortVersionString") or info.get("CFBundleVersion") or ""
        ids = {pack.root.rstrip("/") + ("/" + d if d else ""): i for d, i, _ in pack.bundles()
               if i and (not d or d.endswith(".appex"))}
    finally:
        pack.close()
    with open(ipa_path, "rb") as src, open(signed_path(), "wb") as out:
        shutil.copyfileobj(src, out, 1 << 20)
    return Prepared(signed_path(), os.path.getsize(ipa_path), main_id, expires, str(version), ids, False, "", "", [])


def prepare_and_sign(ctx, holder, ipa_path, opts, status, progress):
    """Prepares App IDs/profiles and signs. First Apple is asked what every
    app needs (`holder[0]`, the task's Shared, unless it has it already),
    then the IPA is read; the profiles of an app and its extensions are asked
    for at the same time. With Use main profile only the app's App ID and
    profile are: every extension keeps its identifier under the app's and is
    signed with the app's profile and its application-identifier, as
    SideStore's Use Main Profile and AltSign sign them (an extension's
    identifier need not match its profile's App ID; LiveContainer's own
    guide installs it so)."""
    portal = portal_mod.Portal(ctx.gs, ctx.account, ctx.tv)
    team = ctx.team.id
    if holder[0] is None:
        holder[0] = shared(portal, team, ctx.udid, ctx.device_name, ctx.session, ctx.ask)
    sh = holder[0]
    ipa, main = read_ipa(ipa_path, opts, team, status, progress)
    bundles = ipa.bundles()
    apps = sorted((b for b in bundles if b.kind != bundle.FRAMEWORK), key=lambda b: b.depth())
    watch_app = opts.watch_app and any(in_watch(b.dir) for b in apps)
    watches = paired_watches(ctx.session) if watch_app else []
    for_watch = lambda b: bool(watches) and in_watch(b.dir)
    # With a watch to install on, its app never takes the main profile: watchOS wants its own App ID's, for the watch.
    own = [b for b in apps if b.dir == main.dir or not opts.main_profile or for_watch(b)]
    if ctx.previous:
        main_new = ctx.previous[1].get(main.dir) or ctx.previous[0]
    else:
        main_new = ctx.reuse.pick or new_identifier(main.id, team)
    ids = identifiers(apps, main, main_new, ctx.previous[1] if ctx.previous else None)
    # A new App ID whose identifier exists: is an app installed under it?
    if not ctx.previous and not ctx.reuse.pick and any(a.identifier == main_new for a in sh.app_ids):
        fresh = fresh_identifier(main.id, team, sh.on_device)
        if fresh != main_new:
            log("install: an app on the device is installed under %s; %s gets %s" % (main_new, main.name, fresh))
            main_new = fresh
            ids = identifiers(apps, main, main_new)
    fit_app_ids(ctx, apps, own, main, ids, sh, status, opts)
    cert = sh.cert
    leaf_info = der.cert_info(cert.der)
    common_name = der.name_value(leaf_info.subject, "2.5.4.3") or ""

    # App IDs: the ones the team has, new ones only for what is missing.
    app_ids = {}
    for b in own:
        new_id = ids[b.dir]
        found = next((a for a in sh.app_ids if a.identifier == new_id), None)
        if found is None:
            status("New App ID for %s" % b.name)
            try:
                found = portal.add_app_id(team, new_id, app_id_name(main.id, main_new, new_id, b.name, team))
            except portal_mod.PortalError as e:
                if e.code == 9401 or "maximum" in e.message:
                    raise InstallError("Apple has no App ID left for %s (%s).%s" % (b.name, e, fewer(own, opts)))
                if ctx.reuse.pick and b.dir == main.dir:
                    raise InstallError("Apple refused the App ID %s (%s). An App ID belongs to one developer "
                                       "everywhere: choose another." % (new_id, e))
                raise
            log("install: new App ID %s for %s" % (found.identifier, b.name))
            sh.app_ids.append(found)
        app_ids[b.dir] = found
    if ids[main.dir] not in sh.on_device:
        sh.on_device.append(ids[main.dir])
    groups = [livecontainer_group(team)] if opts.copy else groups_for(main.id, team, ipa)
    group_ids = portal.group_ids(team, groups) if groups else {}
    for group in groups:
        log("install: app group %s%s" % (group, "" if group in group_ids else " refused"))
    register_watches(portal, team, watches)
    more_memory = with_more_memory(ipa, main, own, for_watch) if opts.increased_memory else ()
    came = came_with(ipa, apps, own, main)
    capabilities = wanted_capabilities(portal, team, came)
    status("Profile%s for %s" % ("" if len(own) == 1 else "s", main.name))

    def profile_for(b):
        app_id = app_ids[b.dir]
        grouped = portal.assign_groups(team, app_id, group_ids.values()) if group_ids else False
        wanted = (list(portal_mod.MEMORY) if b.dir in more_memory else []) + \
            capabilities.get(b.dir, [])
        if wanted:
            try:
                taken = portal.add_capabilities(team, app_id, wanted)
                log("install: %s: Apple gave %s" % (app_id.identifier, ", ".join(taken) or "no capability"))
            except portal_mod.PortalError as e:
                log("install: the capabilities could not be asked for: %s" % e)
        return grouped, portal.profile(team, app_id, watch=for_watch(b))

    with ThreadPoolExecutor(min(len(own), 8)) as pool:
        answers = [f.result() for f in [pool.submit(profile_for, b) for b in own]]
    profiles = {}
    expires = None
    for b, (grouped, profile) in zip(own, answers):
        p = bundle.profile_plist(profile)
        until = der.unix(p.get("ExpirationDate"))
        if until:
            expires = until if expires is None else min(expires, until)
        entitlements = p.get("Entitlements")
        if not isinstance(entitlements, dict):
            raise InstallError("the profile has no entitlements")
        if for_watch(b):
            listed = p.get("ProvisionedDevices") or []
            log("install: the profile of %s lists %d of %d paired watches" % (
                ids[b.dir], sum(1 for w in watches if w in listed), len(watches)))
        profiles[b.dir] = (grouped, profile, entitlements, ids[b.dir])
    increased_memory = profiles[main.dir][2].get(INCREASED_MEMORY) is True
    if opts.increased_memory and not increased_memory:
        log("install: Apple's profile for %s has no Increased Memory Limit" % main.name)
    if len(own) < len(apps):
        log("install: %d extension%s signed with the profile of %s" % (
            len(apps) - len(own), "" if len(apps) - len(own) == 1 else "s", ids[main.dir]))
    plan_bundles, info_edits = {}, {}
    for b in apps:
        # An extension of Use main profile: the app's profile, App ID and groups; Increased Memory Limit is the app's.
        grouped, profile, entitlements, app_id = profiles.get(b.dir) or profiles[main.dir]
        if grouped:
            info_edits[b.dir] = {"ALTAppGroups": list(group_ids)}
        # A profile allows any value where it says "*" (Associated Domains): the app's own is what it is signed with.
        own_values = came.get(b.dir) or came[main.dir]
        entitlements = {k: own_values.get(k, v) if v == "*" else v for k, v in entitlements.items()}
        if b.dir not in profiles:
            entitlements.pop(INCREASED_MEMORY, None)
        entitlements["application-identifier"] = "%s.%s" % (team, app_id)
        entitlements["com.apple.developer.team-identifier"] = team
        if b.dir == main.dir:
            wanted_entitlements(opts, entitlements)
        plan_bundles[b.dir] = bundle.Signing(ids[b.dir], profile, entitlements)
    # Bundle names alone are not proof of origin. Before embedding the
    # private key, let the host check the user's grant for this exact IPA.
    needs_key = main.id.startswith(("com.SideStore.SideStore", "com.rileytestut.AltStore")) or any(
        b.kind == bundle.FRAMEWORK and b.id == "com.SideStore.SideStore" for b in bundles)
    if needs_key and cert.machine_id and cert.serial:
        ctx.authorize("certificate", ids[main.dir], cert.serial)
    add_files = alt_certificate(bundles, main, cert, ctx.udid, info_edits)
    plan = bundle.Plan(codesign.Identity(cert.der, chain_for(leaf_info), cert.key, team, common_name),
                       plan_bundles, info_edits, add_files)
    status("Signing")
    started = time.monotonic()
    kind = "" if opts.copy else kind_for(main.id, has_sidestore_framework(ipa))
    packing = bundle.sign(ipa, plan, signed_path(),
                          lambda n, t: progress("Signing %d of %d" % (n, t), n * 100 // max(t, 1)))
    log("install: signed in %.1f s" % (time.monotonic() - started))
    status("Packing the app")
    size = ipa.write(packing)
    log("install: signed and packed in %.1f s" % (time.monotonic() - started))
    prepared = Prepared(signed_path(), size, ids[main.dir], expires or 0, main.version, ids, increased_memory, kind,
                        cert.serial, packing.requests)
    prepared.for_watch = bool(watches) if watch_app else None
    prepared.profile_groups = {ids[d]: list(p[2].get(bundle.APP_GROUPS) or []) for d, p in profiles.items()}
    return prepared


def alt_certificate(bundles, main, cert, udid, info_edits):
    """AltStore-family apps refresh themselves with the certificate they were
    signed with: SideStore and AltStore read ALTCertificate.p12 from their
    bundle, the certificate named by ALTCertificateID, opened with the
    certificate's machine identifier (SideStore's
    CertificateProvisioningFlow; isideload does the same). In
    LiveContainer+SideStore the target is the embedded SideStore framework.
    AltStore also learns this device's UDID (ALTDeviceID)."""
    target = next((b for b in bundles if b.kind == bundle.FRAMEWORK and b.id == "com.SideStore.SideStore"), None)
    if target is None and main.id.startswith(("com.SideStore.SideStore", "com.rileytestut.AltStore")):
        target = main
    if target is None:
        return []
    if not cert.machine_id or not cert.serial:
        log("install: the portal did not list the certificate's serial or machine id; no ALTCertificate.p12")
        return []
    data = p12.pkcs12(cert.der, cert.key, cert.machine_id, "BariStore")
    info_edits.setdefault(target.dir, {})["ALTCertificateID"] = cert.serial
    if main.id.startswith("com.rileytestut.AltStore"):
        info_edits.setdefault(main.dir, {})["ALTDeviceID"] = udid
    log("install: ALTCertificate.p12 for %s" % target.name)
    return [(target.dir + "/ALTCertificate.p12", data)]


def signed_with(entry, cert, team):
    """Whether `entry` is signed with `cert`. Records from before cert_serial
    are when the certificate already existed at the install: BariStore signs
    only with the certificate of its own key, and a new key comes only with a
    reset, which also forgets the records."""
    if entry.cert_serial:
        return entry.cert_serial == cert.serial
    try:
        made = der.cert_info(cert.der).not_before
    except ValueError:
        made = 0
    return entry.team == team and 0 < made <= entry.installed_at


# Why a refresh signed an app again, in short for its answer (issue 56): its
# own words in the catalogs (lang/).
ANOTHER_CERTIFICATE = "it was signed with another certificate"
APP_ID_EXPIRED = "its App ID had expired"
NO_NEW_PROFILE = "its new profile could not be installed"
PROFILE_RENEWED = "its certificate's profile was renewed"
REPLACED = "another tool had installed it"
INVALID = "its signature was no longer valid"


def unfit(entry, app, given, again):
    """Why a new profile, whose entitlements are `given`, would not keep `entry` running, as the device has it now
    (`app`, of installation_proxy): (for the log, in short), else None. A refresh took every app for the one BariStore
    signed, and said "refreshed" of one that no longer opened (issue 127). `again`: it can be signed again now; where
    it cannot, only what is sure to fail counts."""
    moved = bool(entry.path and app.get("Path") and app["Path"] != entry.path)
    signed = app.get("Entitlements")
    if not moved and isinstance(signed, dict):
        groups = signed.get(bundle.APP_GROUPS)
        lost = [k for k, v in signed.items() if k.startswith("com.apple.developer.") and v and k not in given] + [
            g for g in (groups if isinstance(groups, list) else []) if g not in (given.get(bundle.APP_GROUPS) or [])]
        if lost:
            return "the new profile lacks %s" % ", ".join(lost), INVALID
    log("refresh: %s: on the device%s, profile validated: %s" % (
        entry.name, ", installed again by another tool" if moved else "", app.get("ProfileValidated")))
    if not again or not os.path.isfile(entry.ipa_path) or not entry.ipa_version or \
            (app.get("CFBundleShortVersionString"), app.get("CFBundleVersion")) != (entry.ipa_version, entry.ipa_build):
        return None
    return ("another tool installed it again", REPLACED) if moved else None


def fetch_profiles(portal, team, entries, sh, status):
    """The quick refresh, as AltStore and SideStore do it: an app on the
    device, signed with the certificate BariStore still signs with, only
    needs fresh profiles for its App IDs; misagent installs them and nothing
    is signed or sent. This is its part with Apple: every profile asked for
    at the same time. What install_profiles takes."""
    cert, existing = sh.cert, sh.app_ids
    required = {}
    plans = []
    for e in entries:
        if not signed_with(e, cert, team):
            plans.append(("it is signed with another certificate", ANOTHER_CERTIFICATE))
            continue
        # Use main profile: the extensions' identifiers are no App IDs; the app's profile is theirs.
        wanted_ids = [e.bundle_id] if e.options.main_profile else list(e.ids.values()) or [e.bundle_id]
        apps = []
        for i in wanted_ids:
            a = next((x for x in existing if x.identifier == i), None)
            if (a is None and e.team == team and e.bundle_id in sh.on_device and e.original_id
                    and "*" not in i and i and not e.source_url and not os.path.isfile(e.ipa_path)
                    and (i == e.bundle_id or i.startswith(e.bundle_id + "."))):
                # A local IPA may be gone. Register only the exact identifier
                # already signed by this team, never a replacement or a wildcard.
                try:
                    name = app_id_name(e.original_id, e.bundle_id, i, e.name, team)
                    restored = portal.add_app_id(team, i, name)
                    if restored.identifier == i and restored.id:
                        existing.append(restored)
                        a = restored
                        log("refresh: restored App ID %s without an IPA" % i)
                except portal_mod.SessionEnded:
                    raise
                except portal_mod.PortalError as err:
                    log("refresh: could not restore %s: %s" % (i, err))
            if a is None:
                apps = ("its App ID %s expired and is registered again" % i, APP_ID_EXPIRED)
                break
            required[a.id] = (e.profile_groups.get(i, []), i == e.bundle_id and e.increased_memory)
            apps.append(a)
        plans.append(apps)
    wanted = {a.id: a for p in plans if isinstance(p, list) for a in p}
    if not wanted:
        return cert, plans, {}
    status("Getting %d new profile%s" % (len(wanted), "" if len(wanted) == 1 else "s"))

    def fetch(app):
        try:
            groups, memory = required[app.id]
            profile = portal.profile(team, app)
            p = bundle.profile_plist(profile)
            ent = p.get("Entitlements") or {}
            has = ent.get(bundle.APP_GROUPS) or []
            missing = [g for g in groups if g not in has]
            increase = memory and not ent.get(INCREASED_MEMORY)
            if missing or increase:
                if missing:
                    ids = portal.group_ids(team, list(dict.fromkeys(groups + has)))
                    if any(g not in ids for g in groups) or not portal.assign_groups(team, app, ids.values()):
                        return None, "could not restore the app groups"
                if increase:
                    portal.add_capabilities(team, app, portal_mod.MEMORY)
                profile = portal.profile(team, app)
                p = bundle.profile_plist(profile)
                ent = p.get("Entitlements") or {}
            if (ent.get("application-identifier") != team + "." + app.identifier or
                    der.unix(p.get("ExpirationDate")) <= now() or
                    any(g not in (ent.get(bundle.APP_GROUPS) or []) for g in groups) or
                    (memory and not ent.get(INCREASED_MEMORY))):
                return None, "profile does not match the installed app"
        except portal_mod.SessionEnded:
            raise
        except (portal_mod.PortalError, bundle.BundleError) as e:
            return None, str(e)
        if not any(c == cert.der for c in p.get("DeveloperCertificates") or []):
            return None, "the new profile does not list the app's certificate"
        return (profile, der.unix(p.get("ExpirationDate"))), None

    with ThreadPoolExecutor(min(len(wanted), 8)) as pool:
        return cert, plans, dict(zip(wanted, pool.map(fetch, wanted.values())))


def install_profiles(device, fetched, status, team, entries=(), again=True):
    """The quick refresh's part on the device (fetch_profiles' `fetched`). Per app: ("ok", expires, cert serial)
    or ("full", why it needs a full refresh, for the log; why in short, for the answer: ANOTHER_CERTIFICATE,
    APP_ID_EXPIRED, NO_NEW_PROFILE, REPLACED or INVALID). `device()`: the session, asked for once the profiles came (on
    mobile data: in Airplane Mode, S27). `team`: whose old profiles are removed then. `entries`: the apps the plans are
    for, looked at on the device first (`unfit`, with `again`)."""
    cert, plans, profiles = fetched
    done, out, session, there = {}, [], None, {}
    if entries and any(isinstance(p, list) and all(profiles[a.id][0] for a in p) for p in plans):
        session = device()
        status("Installing the new profiles")
        try:
            there = {a.get("CFBundleIdentifier"): a for a in services.installed_apps(session, "Entitlements")}
        except Exception as e:
            log("refresh: the apps on the device could not be looked at: %s" % e)
    for n, plan in enumerate(plans):
        if not isinstance(plan, list):
            out.append(("full",) + plan)
            continue
        own = next((profiles[a.id][0] for a in plan if there and a.identifier == entries[n].bundle_id), None)
        why = own and entries[n].bundle_id in there and unfit(
            entries[n], there[entries[n].bundle_id], bundle.profile_plist(own[0]).get("Entitlements") or {}, again)
        if why:
            out.append(("full",) + why)
            continue
        until, failed = None, None
        for app in plan:
            if app.id not in done:
                got, why = profiles[app.id]
                if got:
                    if session is None:
                        session = device()
                        status("Installing the new profiles")
                    try:
                        services.install_profile(session, got[0])
                        done[app.id] = (got[1], None)
                    except Exception as e:
                        done[app.id] = (None, str(e))
                else:
                    done[app.id] = (None, why)
            t, why = done[app.id]
            if why:
                failed = why
            elif t:
                until = t if until is None else min(until, t)
        out.append(("full", failed, NO_NEW_PROFILE) if failed else ("ok", until or 0, cert.serial))
    if session is not None:
        tidy_profiles(session, team)
    return out


def superseded(profiles, team):
    """The UUIDs of the free profiles of `team` a newer one on the device replaces whole: the same App ID, every
    certificate and every entitlement of the old one in it. iOS keeps them until they expire, and dozens make
    Settings › VPN & Device Management slow to open (issue 117)."""
    def within(old, new):
        return set(map(str, old)) <= set(map(str, new)) if isinstance(old, list) and isinstance(new, list) else old == new

    newest, out = {}, []
    for data in profiles:
        try:
            p = bundle.profile_plist(data)
            ents, certs = p["Entitlements"], set(p["DeveloperCertificates"])
            app_id, at = ents["application-identifier"], (der.unix(p["ExpirationDate"]), der.unix(p["CreationDate"]))
            if p.get("LocalProvision") is not True or not app_id.startswith(team + ".") or not isinstance(p["UUID"], str):
                continue
        except (bundle.BundleError, KeyError, ValueError, TypeError, AttributeError):
            continue
        newest.setdefault(app_id, []).append((at, p["UUID"], certs, ents))
    for same in newest.values():
        same.sort(key=lambda x: x[0])
        _, kept, certs, ents = same.pop()
        out += [u for _, u, c, e in same if u != kept and c <= certs and all(
            k in ents and within(v, ents[k]) for k, v in e.items())]
    return out


def tidy_profiles(session, team):
    """Removes what is `superseded`, once the new profile is in place. Never fails the task."""
    if not team:
        return
    try:
        old = superseded(services.installed_profiles(session), team)
        for ident in old:
            services.remove_profile(session, ident)
        if old:
            log("profiles: %d old one%s removed" % (len(old), "" if len(old) == 1 else "s"))
    except Exception as e:
        log("profiles: the old ones were not removed: %s" % e)


def renewed_elsewhere(entries, profiles):
    """`entries` whose profiles another tool renewed (issue 89: iLoader X, SideStore), with the date that is true now;
    `profiles`: the device's. An app runs while each of its App IDs has a profile that names the certificate it is
    signed with. Only a later date is taken: iOS may keep an app's own profile out of this list. It is the app's own
    profile's, as the other tool shows it: an extension left out, renewed on another day or signed with the app's own
    profile does not hold the app back (issue 116)."""
    number = lambda cert: int.from_bytes(der.read(der.cert_info(cert).serial)[0].content, "big")
    until = {}
    for data in profiles:
        try:
            p = bundle.profile_plist(data)
            app_id = (p.get("Entitlements") or {}).get("application-identifier")
            serials = {number(c) for c in p.get("DeveloperCertificates") or []}
            end = der.unix(p.get("ExpirationDate"))
        except (bundle.BundleError, ValueError, TypeError, AttributeError, IndexError):
            continue
        for serial in serials:
            until[app_id, serial] = max(end, until.get((app_id, serial), 0))
    out = []
    for e in entries:
        try:
            serial = int(e.cert_serial, 16)
        except ValueError:
            continue
        end = until.get(("%s.%s" % (e.team, e.bundle_id), serial), 0)
        if end > e.expires:
            out.append(e.copy(expires=end))
    return out


def p12_password():
    """A password for an exported .p12: short enough to type, from letters and
    digits that cannot be mistaken for each other."""
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    return "".join(secrets.choice(alphabet) for _ in range(10))


def livecontainer_certificate_url(data, password):
    """LiveContainer's certificate import (LCSettingsView.handleURL, the
    callback SideStore's certificate export calls): the p12 in base64 and its
    password; LiveContainer stores both in its app group for JIT-less mode."""
    return "livecontainer://certificate?cert=%s&password=%s" % (
        urllib.parse.quote(base64.b64encode(data).decode(), safe=""), urllib.parse.quote(password, safe=""))


def place_pairing_file(session, installed_id, kind, record):
    """Writes the pairing record into apps that refresh themselves over the
    loopback. Destinations as SideInstaller and StikDebug document them:
    SideStore nightlies read Documents/PairingFile_RemoteRP.plist once their
    preferences say isPairingReset = false and activePairingProtocol =
    rppairing; older SideStore and LiveContainer's built-in one read
    ALTPairingFile.mobiledevicepairing; AltStore Classic 2.3.1+ reads
    Documents/ALTPairingFile.plist (not the Beta); StikDebug reads
    Documents/pairingFile.plist. LiveContainer without SideStore reads none."""
    if kind == SIDESTORE:
        files = ("/Documents/ALTPairingFile.mobiledevicepairing", "/Documents/PairingFile_RemoteRP.plist")
        prefs = "/Library/Preferences/%s.plist" % installed_id
    elif kind == LIVECONTAINER_SIDESTORE:
        files = ("/Documents/SideStore/Documents/ALTPairingFile.mobiledevicepairing",
                 "/Documents/SideStore/Documents/PairingFile_RemoteRP.plist")
        prefs = "/Documents/SideStore/Library/Preferences/com.SideStore.SideStore.plist"
    elif kind == ALTSTORE:
        files, prefs = ("/Documents/ALTPairingFile.plist",), None
    elif kind == STIKDEBUG:
        # StikDebug copies Documents/pairingFile.plist into its own store.
        files, prefs = ("/Documents/pairingFile.plist",), None
    else:
        return False
    afc = services.app_container(session, installed_id, False)
    try:
        def mkdirs(path):
            current = ""
            for part in [p for p in path.rsplit("/", 1)[0].split("/") if p]:
                current += "/" + part
                try:
                    afc.mkdir(current)
                except services.ServiceError:
                    pass

        xml = record.remote_only_xml()
        for path in files:
            mkdirs(path)
            afc.write_file(path, io.BytesIO(xml), len(xml))
        if prefs:
            mkdirs(prefs)
            try:
                existing = afc.read_file(prefs, 1 << 20)
            except services.ServiceError:
                existing = b""
            try:
                d = plistlib.loads(existing) if existing else {}
            except Exception:
                d = {}
            d = d if isinstance(d, dict) else {}
            d["isPairingReset"] = False
            d["activePairingProtocol"] = "rppairing"
            xml = plistlib.dumps(d, fmt=plistlib.FMT_XML)
            afc.write_file(prefs, io.BytesIO(xml), len(xml))
    finally:
        afc.close()
    log("install: pairing file written into %s" % installed_id)
    return True


def signed_path():
    """Where a task's signed IPA is written, to be sent from (one task at a
    time): removed once sent, a leftover removed with the others."""
    return state.path("signed.ipa")


def landed(entry, before, apps):
    """Whether `apps` (the device's, now) has the build `entry` was signed from, put there since `before` (the apps
    just before the install). The version alone does not tell a reinstall or a refresh from the copy that was there;
    its folder does: iOS gives an app a new one at every install."""
    app = lambda listed: next((a for a in listed if a.get("CFBundleIdentifier") == entry.bundle_id), None)
    old, new = app(before), app(apps)
    return bool(new and entry.ipa_build and entry.ipa_version and new.get("CFBundleVersion") == entry.ipa_build and
                new.get("CFBundleShortVersionString") == entry.ipa_version and
                (new.get("ProfileValidated") is True or entry.options.keep_signature) and
                (old is None or bool(old.get("Path") and new.get("Path")) and old["Path"] != new["Path"]))


def store_licence(ipa_path):
    """What iOS is told of an App Store app beside its IPA: its iTunesMetadata.plist and its licence, as the App Store's
    own tools send them. None for an app with a profile."""
    with bundle.archive(ipa_path) as z:
        names = z.namelist()
        if any(n.count("/") == 2 and n.endswith("/embedded.mobileprovision") for n in names):
            return None
        out = {}
        if "iTunesMetadata.plist" in names:
            out["iTunesMetadata"] = z.read("iTunesMetadata.plist")
        sinf = next((n for n in names if n.count("/") == 3 and "/SC_Info/" in n and n.endswith(".sinf")), None)
        if sinf:
            out["ApplicationSINF"] = z.read(sinf)
        return out


def install_signed(session, signed, entry, status, confirm=None, to_watch=None):
    """Installs the signed IPA, removes it, and remembers the app. `confirm`: asks the device whether the app is
    there after all when the answer to the install was lost. `to_watch`: given the IPA once the app is in place and
    remembered."""
    try:
        try:
            services.install(session, signed, status,
                             store_licence(signed) if entry.options.keep_signature else None)
        except services.InstallUnconfirmed:
            # A lost reply is not permission to send the package twice.
            if confirm is None or not confirm():
                raise
            log("install: confirmed the new build on device after a lost reply")
        entry.installed_at, entry.path = now(), ""
        try:
            save_installed([e for e in installed() if e.bundle_id != entry.bundle_id] + [entry])
        except InstallError as e:
            raise RegistryError("Installed, but the app list could not be saved. Check free space.") from e
        if to_watch:
            to_watch(signed)
    finally:
        try:
            os.remove(signed)
        except OSError:
            pass
