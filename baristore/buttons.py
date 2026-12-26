"""The buttons a module puts on its apps (`appActions`): one opens the app by a URL scheme of its own, the other runs the
module's program for that app, on this device or on one the module is paired with. A module's apps are those it
installed or changed. With the `documents` access the program reads and changes files in that one app's Documents,
once the user allowed it."""

import io
import struct

from . import install, modules, package, programs
from .device import services, session
from .sign import bundle

DOCUMENTS_WHY = "Read and change the documents of its own apps?"
READ = 1 << 30              # the most one run of a program reads: its answers are kept on the disk (programs.Journal)


def find(app, mid, action, bundle_id, device=""):
    """(the module's record, the button, the app, the other device it is on or None), each checked again."""
    from . import devices
    r = modules.active(mid)
    m = r["manifest"]
    d = devices.find(mid, device) if device else None
    e = next((e for e in (d.apps() if d else install.installed()) if e.bundle_id == bundle_id), None)
    a = next((a for a in m.get("appActions", []) if a["id"] == action), None)
    modules.require(e and a and modules.own(e, m) and modules.matches(a, modules.app_id(e)) and not (d and "open" in a),
                    "Module disabled.")
    return r, a, e, d


def run(app, mid, action, bundle_id, device=""):
    """A button of the module `mid` pressed: its answer."""
    r, a, e, d = find(app, mid, action, bundle_id, device)
    if "open" in a:
        return open_app(app, a["open"], e)
    m = r["manifest"]
    app.step("%s: %s" % (m["name"], a["title"]))
    ops = programs.common(app, m["name"])
    access = m["runtime"]["access"]
    if "devices" in access:
        from . import devices
        ops.update(devices.asked_by(app, mid))
    held = []
    if "documents" in access:
        ops.update(documents(app, mid, e, d, held))
    try:
        out = modules.run(app, r, {
            "event": "action", "action": a["id"], "preferences": r["preferences"], "app": {
                "bundleID": e.bundle_id, "originalID": modules.app_id(e), "name": e.name, "version": e.version,
                "expires": e.expires, "device": device}}, ops)
    finally:
        for close in held:
            close()
    return programs.text(out.get("message", "Done"), 2000)


def open_app(app, url, e):
    """Opens the app `e` by its own URL scheme: one it does not declare could belong to another app."""
    scheme = url.split(":")[0]
    try:
        with bundle.archive(e.ipa_path) as z:
            types = bundle.main_info(z).get("CFBundleURLTypes")
    except (OSError, bundle.BundleError):       # its IPA was cleared: the device knows
        types = next((x.get("CFBundleURLTypes") for x in services.installed_apps(app.device(), "CFBundleURLTypes")
                      if x.get("CFBundleIdentifier") == e.bundle_id), None)
    declared = [s for t in types or [] if isinstance(t, dict) for s in t.get("CFBundleURLSchemes") or []]
    modules.require(any(isinstance(s, str) and modules.same(s, scheme) for s in declared),
                    "%s does not open links of this kind." % e.name)
    modules.require(app.open_app(url), "Cannot open the app.")
    return "%s is open." % e.name


def documents(app, mid, e, d, held):
    """What a program with the `documents` access may ask of the app it was started for. `held` gets what closes the
    connection."""
    from . import devices
    left, afc, refused = [READ], [], []

    def there():
        if refused:
            raise ValueError(refused[0])
        try:
            modules.permit(app, mid, "documents", DOCUMENTS_WHY)
        except ValueError as why:
            refused.append(str(why))
            raise
        if not afc:
            s = devices.connect(app, d) if d else app.device()
            if d:
                held.append(s.close)
            # iOS opens the whole container of an app signed for development, of any other only its shared documents.
            afc.append(services.app_container(s, e.bundle_id, e.options.keep_signature))
            held.insert(0, afc[0].close)
        return afc[0]

    def asked(f):
        def do(r, data):
            path = package.clean(r["path"]) if r.get("path") else ""
            try:
                return f(there(), ("/Documents/" + path).rstrip("/"), path, r, data)
            except devices.DeviceError as why:
                raise ValueError(str(why)) from None
            except (services.ServiceError, session.OpenError, OSError, struct.error) as why:
                raise package.PackageError("The app's documents: %s" % why) from None
        return do

    def named(path):
        if not path:
            raise package.PackageError("Name a file.")

    def listing(at, full, path, *_):
        return {"names": sorted(n for n in at.read_dir(full) if n not in (".", ".."))}

    def read(at, full, path, r, _):
        named(path)
        whole = "at" not in r and "length" not in r
        length = min(programs.number(r.get("length"), package.PIECE), package.PIECE)
        data = at.read_file(full, length + whole, programs.number(r.get("at")))
        if len(data) > length:
            raise package.PackageError("Read it in pieces of 4 MB.")
        left[0] -= len(data)
        if left[0] < 0:
            raise package.PackageError("Too much to read: 1 GB in all.")
        return data

    def write(at, full, path, r, data):
        named(path)
        if len(data) > package.PIECE:
            raise package.PackageError("Write it in pieces of 4 MB.")
        if "at" in r:
            at.write_file(full, io.BytesIO(data), len(data), at=programs.number(r["at"]))
            return {}
        folder = "/Documents"
        for part in path.split("/")[:-1]:
            folder += "/" + part
            at.mkdir(folder)
        at.write_file(full, io.BytesIO(data), len(data))
        return {}

    def remove(at, full, path, *_):
        named(path)
        at.remove(full)
        return {}
    return {"documents": asked(listing), "document_read": asked(read), "document_write": asked(write),
            "document_remove": asked(remove)}
