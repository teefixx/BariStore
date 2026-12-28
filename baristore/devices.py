"""Other devices on the same Wi-Fi (an Apple TV, another iPhone or iPad), for a module that has `devices`: BariStore
pairs with one, keeps its record for that module alone, and installs, refreshes and removes apps on it as it does
here. The user allows it once for each module and can take it back in the module's settings, or forget one device: a
module that is not allowed makes nothing go out (`permit`, `find`). The module may ask for these from its program
(`asked_by`), a device by its name here; it never sees or gives a record, an address or a connection. BariStore looks
for a device only while a task of the user's needs it, only on the Wi-Fi's own network, and goes on only with one that
proves with its key that it is the one paired (rppairing.Stranger): its address may change, another device cannot take
its place. Everything is under the module's folder, and goes with it:

    modules/<module>/devices/<device>/device.json    its name, kind, last address
                                      pairing.plist  the pairing record
                                      apps.json      what BariStore installed there

An Apple TV shows a code on its Remote App and Devices page, which its user types here; an iPhone or iPad pairs as this
one does, from its own Settings. Untested on device."""

import json
import os
import re
import threading
import time

from . import install, state, store
from .apple import gsa, portal as portal_mod
from .device import rppairing, services, session
from .log import line as log
from .pairing import identity, netinfo
from .sign import bundle

TV_SERVICE = "_remotepairing-manual-pairing._tcp.local"
LOOK = 4                # seconds a device has to answer who is there
KINDS = ("tv", "mobile")
DEVICES_WHY = "Pair with other devices on this Wi-Fi and install apps on them? Only devices you pair are used."
ITSELF = "That was this device. Open Settings on the other one, then pair again."
REFUSED = "%s no longer accepts this pairing. Pair it again."
SAME_WIFI = "%s does not answer. Turn it on, on the same Wi-Fi as this device."


_lock = threading.Lock()
_kept = [None, []]      # listed()'s answer, until something changes


def _changed():
    with _lock:
        _kept[0] = None


class DeviceError(RuntimeError):
    """What went wrong with another device, for the page."""


class Device:
    def __init__(self, module, ident, about):
        self.module, self.id, self.about = module, ident, about
        self.name, self.kind = about["name"], about["kind"]
        self.tv = self.kind == "tv"

    def path(self, name):
        return state.path(os.path.join("modules", self.module, "devices", self.id, name))

    def save(self, **changes):
        self.about.update(changes)
        state.write_private(self.path("device.json"), json.dumps(self.about))
        _changed()

    def apps(self):
        raw = state.read_json(self.path("apps.json"))
        entries = [install.Installed(**json.loads(json.dumps(d))) for d in raw if isinstance(d, dict)] \
            if isinstance(raw, list) else []
        for e in entries:
            if e.ipa_path and not os.path.isfile(e.ipa_path):
                e.ipa_path = os.path.join(state.path("ipas"), os.path.basename(e.ipa_path))
        return [e for e in entries if e.bundle_id]

    def save_apps(self, entries):
        state.write_private(self.path("apps.json"), json.dumps([e.json() for e in entries]))
        _changed()

    def record(self):
        try:
            with open(self.path("pairing.plist"), "rb") as f:
                return identity.PairingRecord.from_bytes(f.read())
        except OSError:
            return None


def of_module(mid):
    """The devices the module `mid` is paired with."""
    root = state.path(os.path.join("modules", mid, "devices"))
    out = []
    for ident in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        about = state.read_json(os.path.join(root, ident, "device.json"))
        if re.fullmatch("[0-9a-f]{16}", ident) and isinstance(about, dict) and about.get("kind") in KINDS and \
                isinstance(about.get("name"), str):
            out.append(Device(mid, ident, dict(about)))
    return out


def allowed(mid):
    """Whether the module `mid` is in use and may work with other devices now."""
    from . import modules
    try:
        return modules.enabled(modules.active(mid), "devices")
    except ValueError:
        return False


def permit(app, mid):
    """Asks once for the module `mid`, before anything goes out for it; Module settings holds the answer as a switch."""
    from . import modules
    try:
        modules.permit(app, mid, "devices", DEVICES_WHY)
    except ValueError as e:
        raise DeviceError(str(e)) from None


def listed(rev):
    """What the page shows: each module's devices with their apps, a row of My Apps each. Read again only when one
    changed, or a module (`rev`): the page asks at every poll."""
    with _lock:
        if _kept[0] == (state.path("modules"), rev):
            return _kept[1]
        _kept[:] = (state.path("modules"), rev), _listed()
        return _kept[1]


def _listed():
    from . import modules
    out = []
    for r in modules.listed():
        for d in of_module(r["manifest"]["id"]):
            out.append({"id": d.id, "on": allowed(d.module), "module": d.module, "name": d.name, "kind": d.kind, "apps": [
                {"bundle_id": e.bundle_id, "name": e.name, "version": e.version, "icon_url": e.shown_icon(),
                 "expires": e.expires, "signed": e.options.keep_signature,
                 "original_id": modules.app_id(e), "store_key": e.store_key, "modules": e.modules} for e in d.apps()]})
    return out


def everyone():
    """Every module's devices, in use or not."""
    root = state.path("modules")
    return [d for mid in (os.listdir(root) if os.path.isdir(root) else []) for d in of_module(mid)]


def all_apps():
    """The apps on them: their IPAs are kept (app.stored_ipas)."""
    return [e for d in everyone() for e in d.apps()]


def find(mid, ident):
    d = next((d for d in of_module(mid) if d.id == ident), None)
    if d is None:
        raise DeviceError("This device is no longer paired.")
    return d


# --- the network --------------------------------------------------------------------

def around():
    """(the Wi-Fi, where its devices are asked: its broadcast address, and each address of the /24 this one is in, for
    a network that does not carry broadcasts)."""
    wifi = netinfo.discover()["wifi"]
    if not wifi:
        raise DeviceError(session.NO_WIFI)
    net = wifi["addr"].rsplit(".", 1)[0]
    asked = [wifi["broadcast"]] * bool(wifi["broadcast"]) + ["%s.%d" % (net, n) for n in range(1, 255)]
    return wifi, [a for a in asked if a == wifi["broadcast"] or netinfo.beside(wifi, a)]


def answering(service, wifi, asked):
    """[(address, port, name)] of the devices that offer `service` on this Wi-Fi."""
    return [x for x in session.advertised(service, asked, LOOK, every=True) if netinfo.beside(wifi, x[0])]


def connect(app, d):
    """A session with `d`, for its module while it is allowed: where it was last, else wherever on this Wi-Fi a device
    answers that proves it is this one."""
    permit(app, d.module)
    record = d.record()
    if record is None:
        raise DeviceError("This device is no longer paired.")
    app.step("Connecting to %s" % d.name)
    wifi, asked = around()
    last = d.about.get("host") or ""
    last = last if netinfo.beside(wifi, last) else ""

    def places():
        if last and d.about.get("port"):
            yield last, d.about["port"]
        for host, port, _ in answering(session.SERVICE, wifi, asked):
            yield host, port
        if last:
            yield last, session.PAIRING_PORT
    refused, tried = False, set()
    for where in places():
        app.check_cancel()
        if where in tried:
            continue
        tried.add(where)
        try:
            s = session.Session(record, where, identified=True)
        except session.NotPaired:
            refused = refused or where[0] == last
            continue
        except session.OpenError as e:
            log("devices: %s: %s" % (netinfo.shown(where[0]), e))
            continue
        d.save(host=where[0], port=where[1])
        return s
    raise DeviceError((REFUSED if refused else SAME_WIFI) % d.name)


# --- pairing --------------------------------------------------------------------------

def pair(app, mid, kind):
    """Pairs the module `mid` with a device of `kind`, chosen and confirmed on that device."""
    from . import modules
    m = modules.active(mid)["manifest"]
    if kind not in m.get("devices", []):
        raise DeviceError("Module disabled.")
    permit(app, mid)
    if netinfo.wifi_joined() is False:
        raise DeviceError(session.NO_WIFI)
    if kind == "tv":
        record, host = pair_tv(app)
    else:
        record, host = app.pair_here(lambda r: None), ""
    peer = record.peer
    if peer.udid and peer.udid == app.i["setup"]["udid"]:
        raise DeviceError(ITSELF)
    # The same device again: its new record, with the apps it has.
    known = next((d for d in of_module(mid) if peer.udid and d.about.get("udid") == peer.udid), None)
    name = " ".join((peer.name or peer.model or "").split())[:60]
    d = known or Device(mid, os.urandom(8).hex(), {"kind": kind, "name": ""})
    d.name = name or d.name or ("Apple TV" if d.tv else "iPhone or iPad")
    state.write_private(d.path("pairing.plist"), record.to_xml())
    d.save(name=d.name, udid=peer.udid, model=peer.model, host=host, port=0)
    # Just after pairing a device may not take the new record at once (App.pair).
    for wait in (2, 4, None):
        try:
            s = connect(app, d)
            break
        except DeviceError as e:
            if wait is None:
                return "Paired with %s, but not connected yet. %s" % (d.name, e)
        for _ in range(wait * 4):
            app.check_cancel()
            time.sleep(0.25)
    try:
        if s.udid and s.udid == app.i["setup"]["udid"]:
            forget(mid, d.id)
            raise DeviceError(ITSELF)
        for twin in of_module(mid):
            if twin.id != d.id and s.udid and twin.about.get("udid") == s.udid:
                d.save_apps(twin.apps())
                forget(mid, twin.id)
        d.save(udid=s.udid or peer.udid)
        ready = services.developer_mode(s)
    except (services.ServiceError, session.OpenError, OSError, ValueError) as e:
        log("devices: Developer Mode is unknown: %s" % e)
        ready = None
    finally:
        s.close()
    return "Paired with %s." % d.name if ready is not False else \
        "Paired with %s. Turn on Developer Mode there before installing." % d.name


def pair_tv(app):
    app.step("Looking for an Apple TV")
    found = answering(TV_SERVICE, *around())
    if not found:
        raise DeviceError("No Apple TV is ready to pair. On it, open Settings › Remotes and Devices › Remote App and "
                          "Devices, then try again.")
    at = found[0]
    if len(found) > 1:
        names = ["%s (%s)" % (name, host) for host, _, name in found]
        picked = app.ask("choice", "Apple TV", "Which one?", names + ["Cancel"])
        app.check_cancel()
        if picked not in names:
            raise DeviceError("Cancelled.")
        at = found[names.index(picked)]
    host, port, name = at
    app.step("Pairing")
    for left in (True, True, False):
        stopped = []

        def pin(said):
            code = app.ask("text", said or name, "Type the code the Apple TV shows.")
            app.check_cancel()
            if code is None:
                stopped.append(True)
                return None
            return re.sub(r"\s", "", code)
        try:
            return rppairing.Control.pair(host, port, "BariStore", pin), host
        except rppairing.WrongPin:
            if not left:
                raise DeviceError("Pairing failed after three tries") from None
            app.step("Wrong code. The Apple TV shows a new one.")
        except rppairing.VerifyError as e:
            if stopped:
                raise DeviceError("Cancelled.") from None
            log("devices: pairing: %s" % e)
            raise DeviceError("The Apple TV did not finish pairing. Open its Remote App and Devices page again, then "
                              "try again.") from None


def forget(mid, ident):
    d = find(mid, ident)
    state.remove_tree(os.path.dirname(d.path("device.json")))
    _changed()
    return "%s is forgotten. Its apps stay on it." % d.name


# --- apps ------------------------------------------------------------------------------

def put(app, job, d, entry, opts, new):
    """Signs `entry`'s IPA for `d`, sends it there and remembers it. A lost answer is looked up on the device, never
    sent twice."""
    ready = app._prepare(job, entry.ipa_path, opts, install.Reuse(), entry, new)
    before = services.installed_apps(job.session)
    app.check_cancel()
    says = {"Sending": "Sending", "Preparing": "Preparing installation", "Finishing": "Finishing installation",
            "Extracting": "Unpacking the app", "Verifying": "Verifying the app", "Registering": "Registering the app"}
    app.uncancellable = True
    try:
        try:
            services.install(job.session, ready.prepared.path,
                             lambda stage, pct: app.progress(says.get(stage, "Installing"), pct),
                             install.store_licence(ready.prepared.path) if opts.keep_signature else None)
        except services.InstallUnconfirmed:
            job.session.close()
            job._session = connect(app, d)
            if not install.landed(entry, before, services.installed_apps(job.session)):
                raise
        entry.installed_at = install.now()
        if job.enterprise is None:
            install.tidy_profiles(job.session, entry.team)
        d.save_apps([e for e in d.apps() if e.bundle_id != entry.bundle_id] + [entry])
    finally:
        app.uncancellable = False
        try:
            os.remove(ready.prepared.path)
        except OSError:
            pass


def install_on(app, d, entry, opts, signer="", plan=None):
    """Installs the IPA of `entry` on `d`, over the copy BariStore put there before."""
    from . import modules
    install.fits(entry.ipa_path, {}, d.tv)
    copy = next((e for e in d.apps() if modules.same(e.original_id, entry.original_id)), None)
    if copy:
        entry.bundle_id, entry.ids, entry.team = copy.bundle_id, dict(copy.ids), copy.team
        app.work_as(app.account_of(copy))
    opts = app.with_modules(plan, entry, opts)
    s = connect(app, d)
    job = None
    try:
        job = app.job("none" if opts.keep_signature else signer, d, s)
        put(app, job, d, entry, opts, copy is None)
    finally:
        (job.session if job else s).close()
    return "%s is installed on %s." % (entry.name, d.name)


def refresh(app, d, only=""):
    """The apps of `d`, or the one `only` names, for seven more days: the answer."""
    from .app import Report, Summary
    report = Report(d.apps)
    renew(app, d, report, only)
    if report.failed:
        raise Summary(report.line())
    return report.line()


def refresh_all(app, mid):
    """The apps on every device of the module `mid`, for a Shortcut (`baristore refresh MODULE`): BariStore's own
    work, none of the module's program, so it needs no page and goes on while this device is locked. Only once the user
    let Shortcuts use the module. A device that does not answer is named and stops none of the others."""
    from . import modules
    from .app import Cancelled, Report, Summary, said
    modules.active(mid)
    if not modules.unasked(mid):
        raise DeviceError(modules.UNASKED)
    permit(app, mid)
    found = of_module(mid)
    if not found:
        raise DeviceError("Pair a device first.")
    report = Report(lambda: [e for d in found for e in d.apps()])
    for d in found:
        if not d.apps():
            continue
        try:
            renew(app, d, report)
        except (Cancelled, gsa.SessionEnded, portal_mod.SessionEnded):
            raise
        except Exception as e:
            log("devices: refresh: %s: %s" % (type(e).__name__, e))
            report.failed.append((d.name, said(e)))
    if report.failed:
        raise Summary(report.line())
    return report.line()


def renew(app, d, report, only=""):
    """The apps of `d`, or the one `only` names, for seven more days, into `report`: new profiles alone where that
    will do, else signed and sent again. One a certificate signed, or that is installed as it came signed, needs none."""
    entries = d.apps()
    s = connect(app, d)
    jobs = []
    try:
        there = {a.get("CFBundleIdentifier") for a in services.installed_apps(s)}
        if there:
            gone = [e for e in entries if e.bundle_id not in there]
            report.gone += [e.name for e in gone if only in ("", e.bundle_id)]
            entries = [e for e in entries if e.bundle_id in there]
            d.save_apps(entries)
        entries = [e for e in entries if only in ("", e.bundle_id)]
        certs = {c["serial"] for c in app.i["setup"]["enterprise"]}
        report.kept += [e.bundle_id for e in entries if e.cert_serial in certs]
        mine = [e for e in entries if e.cert_serial not in certs and not e.options.keep_signature]
        if not mine:
            return
        groups = {}
        for e in mine:
            groups.setdefault(app.account_of(e), []).append(e)
        for account, group in groups.items():
            app.work_as(account)
            jobs.append(app.job("apple", d, jobs[-1].session if jobs else s))
            if not renew_with(app, d, jobs[-1], group, report):
                break
    finally:
        (jobs[-1].session if jobs else s).close()


def renew_with(app, d, job, mine, report):
    """`renew`'s part for the apps of one Apple ID (`job`'s); False when it was cancelled."""
    from .app import Cancelled, said
    app.ensure_shared(job)
    fetched = install.fetch_profiles(app.portal(job), job.team.id, mine, job.shared[0], app.step)
    again = []
    for e, r in zip(mine, install.install_profiles(lambda: job.session, fetched, app.step, job.team.id, mine)):
        if r[0] == "ok":
            e.expires, e.cert_serial = r[1], r[2]
            d.save_apps([e if x.bundle_id == e.bundle_id else x for x in d.apps()])
            report.done(e)
        else:
            again.append((e, r[2]))
    for n, (e, why) in enumerate(again):
        try:
            if not os.path.isfile(e.ipa_path):
                raise DeviceError("The IPA this app was installed from is gone. Add it again with Add IPA.")
            put(app, job, d, e, e.signing_options(), False)
            report.done(e, why)
        except Cancelled:
            report.left([x for x, _ in again[n:]], "Cancelled.")
            return False
        except (gsa.SessionEnded, portal_mod.SessionEnded):
            raise
        except Exception as err:
            log("devices: refresh: %s: %s" % (type(err).__name__, err))
            report.failed.append((e.name, said(err)))
    return True


def remove(app, d, bundle_id):
    e = next((e for e in d.apps() if e.bundle_id == bundle_id), None)
    if e is None:
        raise DeviceError("BariStore did not install this app.")
    s = connect(app, d)
    try:
        app.step("Deleting")
        services.uninstall(s, bundle_id)
    finally:
        s.close()
    d.save_apps([x for x in d.apps() if x.bundle_id != bundle_id])
    return "Deleted."


def asked_by(app, mid):
    """What the program of the module `mid` may ask about its own devices. What installs or deletes is asked of the
    user first; refreshing is what they are there for."""
    from . import modules
    refused = []

    def sure(d, text, name):
        # One sentence and what it is about: each translated, or shown, as it is.
        if app.ask("choice", d.name, "%s\n%s" % (text, name), ["Continue", "Cancel"]) != "Continue":
            app.check_cancel()
            raise ValueError("Cancelled.")

    def told(f):
        def do(r, data):
            if refused:
                raise ValueError(refused[0])        # the user said no: this program is not asked for again
            try:
                permit(app, mid)
            except DeviceError as e:
                refused.append(str(e))
                raise ValueError(str(e)) from None
            try:
                return f(r, data)
            except (DeviceError, session.OpenError, services.ServiceError, install.InstallError) as e:
                raise ValueError(str(e)) from None
        return do

    def devices(r, _):
        return {"devices": [{"id": d.id, "name": d.name, "kind": d.kind, "apps": [
            {"bundleID": e.bundle_id, "name": e.name, "version": e.version, "expires": e.expires} for e in d.apps()]}
            for d in of_module(mid)]}

    def device_refresh(r, _):
        from .app import Summary
        try:
            return {"message": refresh(app, find(mid, r.get("device")))}
        except Summary as e:
            return {"message": str(e)}

    def device_remove(r, _):
        d = find(mid, r.get("device"))
        e = next((e for e in d.apps() if e.bundle_id == r.get("bundleID")), None)
        if e is None:
            raise ValueError("BariStore did not install this app.")
        sure(d, "Delete this app?", e.name)
        return {"message": remove(app, d, e.bundle_id)}

    def device_install(r, _):
        d = find(mid, r.get("device"))
        url = modules.address(r.get("ipa"))
        sure(d, "Install this app?", url)
        path = app.fetch({"url": url, "version": "", "date": str(time.time()), "sha256": "", "source": "", "source_url": "",
                          "public": True, "channel": "", "size": 0, "min_os": "", "notes": "", "warning": ""})
        return {"message": install_file(app, d, path)}
    ops = {"devices": devices, "device_refresh": device_refresh, "device_remove": device_remove,
           "device_install": device_install}
    return {k: told(f) for k, f in ops.items()}


def install_file(app, d, path, opts=None, signer="", review=None, url=""):
    from . import icons, modules
    info = bundle.peek(path)
    plan = modules.approved(app.modules, review, info.id)
    e = install.Installed(original_id=info.id, name=info.name, version=info.version, ipa_path=path,
                          icon_url=icons.ipa_icon_url(path), source_url=url)
    return install_on(app, d, e, opts or install.Options(main_profile=True), signer, plan)


def install_version(app, d, key, index, expected, opts, signer="", review=None):
    """A store's app on `d`: what App.install_version does here."""
    from . import modules
    entry, v = app.selected(key, index, expected)
    origin = key if entry.get("module") else ""
    plan = modules.approved(app.modules, review, entry["bundle_id"], origin)
    if v.get("copy"):
        raise DeviceError("LiveContainer's copies are for this device only.")
    if v.get("platform") == "tv" and not d.tv:
        raise DeviceError(install.FOR_TV)
    v = modules.release_of(plan, v)
    path = modules.private_download(app, key, v) if v.get("account") else app.fetch(v)
    info = bundle.peek(path)
    if (plan or entry.get("module")) and not modules.same(info.id, entry["bundle_id"]):
        raise DeviceError("The IPA is another app: %s." % info.id)
    e = install.Installed(original_id=info.id, name=v.get("app_name") or entry["name"], version=v["version"],
                          ipa_path=path, icon_url=store.as_shown(entry, v)["icon"], store_key=entry["key"], origin=v["source_url"],
                          channel=v["channel"], source_url=v["url"], version_date=v.get("date", ""))
    return install_on(app, d, e, opts, signer, plan)
