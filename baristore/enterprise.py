"""Signing with a certificate of the user's own instead of an Apple ID
(setup's "Use an enterprise certificate", owner, 1.2.4-alpha.2): a .p12 (its
certificate and key) and the .mobileprovision made for it, usually an
enterprise (in-house) profile for every device and every App ID of the team
(`TEAM.*`). Nothing is asked of Apple: the profile gives the team, the
entitlements and how long the apps last, so there is nothing to refresh until
it expires. Several can be kept beside an Apple ID (1.4.0, issue 41), each in
~/Documents/.baristore/enterprise/<its serial>/, readable by this app only;
the install asks which signs when there is more than one way."""

import os
import time

from . import crypto, der, state
from .log import line as log
from .sign import bundle, codesign, p12

DIR = "enterprise"
FILES = ("cert.der", "key.der", "profile.mobileprovision")
CERT = FILES[0]
EXTENSIONS = "extensions"     # a certificate's extension profiles (feature 12), each <its App ID>.mobileprovision


class EnterpriseError(Exception):
    pass


class Profile:
    """A provisioning profile: made for a team, for an App ID (one, or a
    wildcard; `no_app_id` when it names none) and for certificates. An
    extension profile is one made for the certificate's team and certificate,
    for an extension's App ID; one for tvOS (`tv`) signs the apps of an Apple
    TV (issue 129)."""

    def __init__(self, data, no_app_id=""):
        self.data = data
        self.plist = bundle.profile_plist(data)
        ents = self.plist.get("Entitlements")
        self.entitlements = dict(ents) if isinstance(ents, dict) else {}
        teams = self.plist.get("TeamIdentifier")
        self.team = teams[0] if isinstance(teams, list) and teams and isinstance(teams[0], str) else ""
        app_id = self.entitlements.get("application-identifier")
        prefix = self.team + "."
        self.app_id = app_id[len(prefix):] if isinstance(app_id, str) and app_id.startswith(prefix) else no_app_id
        self.name = self.plist.get("Name") if isinstance(self.plist.get("Name"), str) else self.app_id
        self.expires = der.unix(self.plist.get("ExpirationDate"))
        platforms = self.plist.get("Platform")
        platforms = platforms if isinstance(platforms, list) else []
        self.tv = "tvOS" in platforms and "iOS" not in platforms
        self.other_platform = bool(platforms) and "tvOS" not in platforms

    def covers(self, udid):
        """Whether it is for every device, or lists this one."""
        listed = self.plist.get("ProvisionedDevices")
        return self.plist.get("ProvisionsAllDevices") is True or isinstance(listed, list) and any(
            isinstance(d, str) and d.lower() == udid.lower() for d in listed)


class Enterprise(Profile):
    """The certificate, its key and its own profile (`TEAM.*` when it names
    no one App ID); `name` is the certificate's."""

    def __init__(self, cert_der, key, profile):
        super().__init__(profile, "*")
        self.cert_der, self.key = cert_der, key
        self.team_name = self.plist.get("TeamName") if isinstance(self.plist.get("TeamName"), str) else self.team
        self.info = der.cert_info(cert_der)
        self.name = der.name_value(self.info.subject, "2.5.4.3") or "certificate"
        self.serial = self.info.serial.hex()
        self.extensions = []        # Profile each, the most particular App ID first (`for_extension`)
        self.tv_profiles = []       # those for tvOS, in the same order (`for_tv`)

    def one_app(self):
        """A profile for one App ID (not `TEAM.*` or `TEAM.prefix.*`): every
        app is signed with that App ID's application-identifier, as Feather
        and zsign sign, each under an identifier of its own (iOS tells apps
        apart by CFBundleIdentifier, so they stay side by side)."""
        return not self.app_id.endswith("*")

    def for_extension(self, identifier):
        """The extension profile for an extension under `identifier`: its own
        App ID's, else the wildcard one with the longest prefix; None (the
        certificate's own profile signs it)."""
        for p in self.extensions:
            if p.app_id == identifier or p.app_id.endswith("*") and identifier.startswith(p.app_id[:-1]):
                return p
        return None

    def for_tv(self, udid):
        """This certificate as it signs for the Apple TV `udid`: with the
        tvOS profile of the most App IDs that covers it, the others for their
        extensions; else with its own profile, where that may cover it."""
        fit = [p for p in self.tv_profiles if p.covers(udid) and not 0 < p.expires < time.time()]
        if fit:
            tv = Enterprise(self.cert_der, self.key, fit[-1].data)
            tv.extensions = fit[:-1]
            return tv
        if self.other_platform or not self.covers(udid):
            raise EnterpriseError("This certificate has no profile for this Apple TV. Add one in Options › Added certificates.")
        return self

    def until(self, main, ids):
        """When an app signed now, `main` with the identifiers `ids` of its
        bundles, would end (0: no end)."""
        own = [self.for_extension(i) for i in ids if i != main]
        return min([x for x in [self.expires, self.info.not_after] + [p.expires for p in own if p] if x]) \
            if self.expires else 0

    def json(self):
        ends = [x for x in [self.expires, self.info.not_after] + [p.expires for p in self.extensions] if x]
        return {"memory": self.entitlements.get("com.apple.developer.kernel.increased-memory-limit") is True, "serial": self.serial, "name": self.name, "team": self.team, "team_name": self.team_name, "app_id": self.app_id,
                # The first of them to end: the certificate, its profile or an extension profile (feature 12).
                "expires": min(ends) if self.expires and ends else 0,
                "extensions": [{"app_id": p.app_id, "name": p.name, "expires": p.expires, "tv": p.tv}
                               for p in self.extensions + self.tv_profiles]}


def _specific(p):
    """Its App ID's own first, then the wildcards, the longest first."""
    return (p.app_id.endswith("*"), -len(p.app_id))


def _read(folder):
    kept = []
    for name in FILES:
        with open(os.path.join(folder, name), "rb") as f:
            kept.append(f.read())
    cert, key, profile = kept
    ent = Enterprise(cert, crypto.rsa_from_der(key), profile)
    try:
        names = sorted(os.listdir(os.path.join(folder, EXTENSIONS)))
    except OSError:
        names = []
    for name in names:
        try:
            with open(os.path.join(folder, EXTENSIONS, name), "rb") as f:
                p = Profile(f.read())
        except (OSError, bundle.BundleError):
            continue
        (ent.tv_profiles if p.tv else ent.extensions).append(p)
    ent.extensions.sort(key=_specific)
    ent.tv_profiles.sort(key=_specific)
    return ent


def _moved_in():
    """1.3.x kept its one certificate in enterprise/ itself: it goes into a
    folder of its own, as every certificate is kept now."""
    root = state.path(DIR)
    if not os.path.isfile(os.path.join(root, CERT)):
        return
    try:
        ent = _read(root)
    except (OSError, ValueError, bundle.BundleError):
        return
    os.makedirs(os.path.join(root, ent.serial), exist_ok=True)
    for name in FILES:
        os.replace(os.path.join(root, name), os.path.join(root, ent.serial, name))


def load_all():
    """The certificates the user added, the first added first."""
    _moved_in()
    root = state.path(DIR)
    try:
        names = os.listdir(root)
    except OSError:
        return []
    found = []
    for name in names:
        folder = os.path.join(root, name)
        try:
            found.append((os.stat(os.path.join(folder, CERT)).st_mtime, name, _read(folder)))
        except (OSError, ValueError, bundle.BundleError):
            continue
    return [e for _, _, e in sorted(found, key=lambda x: x[:2])]


def load(serial):
    """The certificate with this serial, or None."""
    return next((e for e in load_all() if e.serial == serial), None)


def checked_file(kind, data):
    """A file picked for a certificate, looked at before any password is
    asked (E10): a .p12 ("p12") or a provisioning profile ("profile")."""
    if kind == "p12":
        if not p12.is_p12(data):
            raise EnterpriseError("The certificate's file is not a .p12.")
        return
    try:
        plist = bundle.profile_plist(data)
    except bundle.BundleError:
        plist = None
    if not plist or not isinstance(plist.get("TeamIdentifier"), list):
        raise EnterpriseError("The profile's file is not a provisioning profile.")


def _fits(p, cert):
    """A profile made for `cert`, not expired."""
    listed = p.plist.get("DeveloperCertificates")
    if not isinstance(listed, list) or not any(bytes(c) == cert for c in listed if isinstance(c, (bytes, bytearray))):
        raise EnterpriseError("The profile was not made for this certificate.")
    if p.expires and p.expires < time.time():
        raise EnterpriseError("The profile has expired.")


def save(p12_data, password, profile, udid):
    """Checks the .p12 and the profile belong together, are not expired and
    cover this device, then keeps them; the Enterprise."""
    checked_file("p12", p12_data)
    checked_file("profile", profile)
    try:
        cert, key = p12.open_p12(p12_data, password)
    except p12.P12Error as e:
        raise EnterpriseError(str(e))
    try:
        ent = Enterprise(cert, key, profile)
    except (ValueError, bundle.BundleError) as e:
        raise EnterpriseError("That is not a provisioning profile (%s)." % e)
    if ent.info.not_after and ent.info.not_after < time.time():
        raise EnterpriseError("The certificate has expired.")
    _fits(ent, cert)
    if ent.tv:
        raise EnterpriseError("This profile is for an Apple TV. Add this device's first, then this one on the certificate's page.")
    if not ent.covers(udid):
        raise EnterpriseError("The profile does not include this device.")
    if not ent.team:
        raise EnterpriseError("The profile names no team.")
    _moved_in()
    folder = os.path.join(state.path(DIR), ent.serial)
    os.makedirs(folder, exist_ok=True)
    for name, data in zip(FILES, (cert, crypto.rsa_to_der(key), profile)):
        state.write_private(os.path.join(folder, name), data)
    log("enterprise: a certificate added, for %s" % ("one App ID" if ent.one_app() else "any App ID"))
    return ent


def add_extension_profile(serial, data, udid, tvs=()):
    """An extension profile (feature 12) or a tvOS one (issue 129) kept with
    its certificate, in place of one for the same App ID; the Profile.
    `udid`: this device's; `tvs`: those of the Apple TVs paired here."""
    ent = load(serial)
    if ent is None:
        raise EnterpriseError("That certificate is no longer in BariStore.")
    checked_file("profile", data)
    try:
        p = Profile(data)
    except bundle.BundleError as e:
        raise EnterpriseError("That is not a provisioning profile (%s)." % e)
    if p.team != ent.team or not p.app_id:
        raise EnterpriseError("The profile is for another team.")
    _fits(p, ent.cert_der)
    if p.tv and tvs and not any(p.covers(u) for u in tvs):
        raise EnterpriseError("The profile does not include your Apple TV.")
    if not p.tv and not p.covers(udid):
        raise EnterpriseError("The profile does not include this device.")
    folder = os.path.join(state.path(DIR), serial, EXTENSIONS)
    os.makedirs(folder, exist_ok=True)
    state.write_private(os.path.join(folder, _file_of(p.app_id, p.tv)), data)
    log("enterprise: %s profile for %s added" % ("a tvOS" if p.tv else "an extension", p.app_id))
    return p


def remove_extension_profile(serial, app_id, tv=False):
    try:
        os.remove(os.path.join(state.path(DIR), serial, EXTENSIONS, _file_of(app_id, tv)))
    except OSError:
        pass


def _file_of(app_id, tv=False):
    # No App ID has an @.
    return app_id.replace("*", "_wildcard_").replace("/", "_") + ("@tv" if tv else "") + ".mobileprovision"


def forget(serial=""):
    """One certificate (its serial), or every one."""
    state.remove_tree(os.path.join(state.path(DIR), serial) if serial else state.path(DIR))


def custom_identifier(ent, typed):
    """An identifier typed for an app `ent` signs (issue 173): as typed, where its profile allows it."""
    from . import install
    i = install.custom_identifier(typed)
    if not ent.one_app() and not i.startswith(ent.app_id[:-1]):
        raise EnterpriseError("This certificate only signs App IDs that start with %s" % ent.app_id[:-1])
    return i


def prepare_and_sign(ent, ipa_path, opts, previous, status, progress, custom=""):
    """install.prepare_and_sign for the enterprise certificate: the same
    reading and signing, every bundle with the one profile and its
    entitlements. Every app takes BariStore's usual identifier (the original
    with the team appended, so no store app is replaced; under its prefix for
    a `TEAM.prefix.*` profile), or the one it had (`previous`, signed by this
    team: an app signed again by another team could not replace it, as its
    application-identifier would change). A profile for a single App ID gives
    every bundle, extensions included, that App ID's application-identifier,
    as Feather and zsign sign (1.3.2 gave every app its identifier: each
    install replaced the last app). A new app takes the identifier typed
    for it (`custom`, checked by `custom_identifier`). With Keep the original identifier
    (`opts.keep_id`, issue 57) a new app takes its own identifier, where the
    profile allows it."""
    from . import install
    ipa, main = install.read_ipa(ipa_path, opts, ent.team, status, progress)
    apps = sorted((b for b in ipa.bundles() if b.kind != bundle.FRAMEWORK), key=lambda b: b.depth())
    prefix = "" if ent.one_app() else ent.app_id[:-1]
    kept = previous and (previous[1].get(main.dir) or previous[0])
    if kept and kept.startswith(prefix):
        main_new = kept
    elif custom:
        main_new = custom
    elif opts.keep_id and main.id.startswith(prefix) and not opts.copy:
        main_new = main.id
    else:
        main_new = prefix + install.new_identifier(main.id, ent.team)
    ids = install.identifiers(apps, main, main_new, previous[1] if previous else None)
    plan_bundles, ends = {}, [x for x in (ent.expires, ent.info.not_after) if x]
    for b in apps:
        own = ent.for_extension(ids[b.dir]) if b.dir != main.dir else None
        if own is not None:
            # Its own profile (feature 12): its App ID's entitlements.
            entitlements = dict(own.entitlements)
            entitlements["application-identifier"] = "%s.%s" % (ent.team, ids[b.dir] if own.app_id.endswith("*")
                                                                 else own.app_id)
            ends.append(own.expires)
            log("enterprise: %s signed with its profile for %s" % (ids[b.dir], own.app_id))
            profile = own.data
        else:
            entitlements = dict(ent.entitlements)
            entitlements["application-identifier"] = "%s.%s" % (ent.team, ent.app_id if ent.one_app() else ids[b.dir])
            profile = ent.data
        entitlements["com.apple.developer.team-identifier"] = ent.team
        if b.dir == main.dir:
            install.wanted_entitlements(opts, entitlements)
        plan_bundles[b.dir] = bundle.Signing(ids[b.dir], profile, entitlements)
    try:
        chain = install.chain_for(ent.info)
    except install.InstallError:
        log("enterprise: the certificate's issuer is no Apple CA BariStore knows; signing without a chain")
        chain = []
    plan = bundle.Plan(codesign.Identity(ent.cert_der, chain, ent.key, ent.team, ent.name), plan_bundles, {}, [])
    status("Signing")
    started = time.monotonic()
    kind = "" if opts.copy else install.kind_for(main.id, install.has_sidestore_framework(ipa))
    packing = bundle.sign(ipa, plan, install.signed_path(),
                          lambda n, t: progress("Signing %d of %d" % (n, t), n * 100 // max(t, 1)))
    status("Packing the app")
    size = ipa.write(packing)
    log("install: signed with the enterprise certificate and packed in %.1f s" % (time.monotonic() - started))
    memory = ent.entitlements.get(install.INCREASED_MEMORY) is True
    return install.Prepared(install.signed_path(), size, ids[main.dir], min(x for x in ends if x) if ent.expires else 0,
                            main.version, ids, memory, kind, ent.serial, packing.requests)
