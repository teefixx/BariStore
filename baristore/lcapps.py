"""LiveContainer's apps (My Apps › In LiveContainer), read on the device
through house_arrest as LiveContainer lists them (LiveContainerSwiftUIApp.swift,
LCAppInfo.m; LiveContainer/LiveContainer, read 2026-12-09): each folder
Documents/Applications/*.app, its Info.plist and LCAppInfo.plist, and its icon
(`_icon`). Its hidden and locked apps are
left out (LiveContainer asks for Face ID before it shows or opens them), and so
are the apps it shares with its copies: they are in its app group, which
house_arrest does not open (owner, 1.4.0-alpha.3: not shown unless it can be
done for certain).

An app runs with JIT as LiveContainer's own JIT launch does: LiveContainer
started under the debugger with the app's folder as its `selected` setting,
which LiveContainerMain (LCBootstrap.m) reads before anything else; here the
launch argument `-selected FOLDER` (NSUserDefaults reads its arguments
first). An app LiveContainer never ran gets its data container first, as
LiveContainer's own run does (`give_container`)."""

import base64
import hashlib
import io
import json
import os
import plistlib
import random
import re
import time
import uuid

from . import png, state, store
from .log import line as log

APPS = "/Documents/Applications"
DATA = "/Documents/Data/Application"
KEYCHAIN_GROUPS = 128   # LiveContainer's SharedModel.keychainAccessGroupCount
ICON = "LCAppIconLight.png"
MOST = 4 << 20


def _plist(afc, path):
    from .device import services
    try:
        d = plistlib.loads(afc.read_file(path, MOST))
    except (services.ServiceError, ValueError, plistlib.InvalidFileException):
        return None
    except Exception as e:  # an XML plist that does not parse
        log("livecontainer: %s not read: %s" % (path, e))
        return None
    return d if isinstance(d, dict) else None


def _entry(folder, info, lc):
    """An app as the page gets it, from its Info.plist and LCAppInfo.plist
    (LCAppInfo.m's bundleIdentifier, displayName, version)."""
    s = lambda d, k: d.get(k) if isinstance(d.get(k), str) else ""
    bundle_id = (s(lc, "LCOrignalBundleIdentifier") if lc.get("doUseLCBundleId") is True else "") \
        or s(info, "CFBundleIdentifier")
    return {"folder": folder, "bundle_id": bundle_id,
            "name": s(info, "CFBundleDisplayName") or s(info, "CFBundleName") or s(info, "CFBundleExecutable") or folder,
            "version": s(info, "CFBundleShortVersionString") or s(info, "CFBundleVersion"),
            "jit": lc.get("isJITNeeded") is True, "lc_script": bool(s(lc, "jitLaunchScriptJs")), "icon": ""}


def _shown(lc):
    return lc.get("isHidden") is not True and lc.get("isLocked") is not True


def read(afc, before=()):
    """The apps in LiveContainer's own Documents (`afc` rooted in its
    container). An icon is read again only when its app's version changed."""
    from .device import services
    try:
        folders = afc.read_dir(APPS)
    except services.ServiceError:
        return []
    known = {a["folder"]: a for a in before}
    out = []
    for folder in sorted(folders, key=str.casefold):
        if not folder.endswith(".app"):
            continue
        base = "%s/%s" % (APPS, folder)
        info = _plist(afc, base + "/Info.plist")
        if info is None:
            continue
        lc = _plist(afc, base + "/LCAppInfo.plist") or {}
        if not _shown(lc):
            continue
        a = _entry(folder, info, lc)
        if not a["bundle_id"]:
            continue
        old = known.get(folder)
        if old and old.get("version") == a["version"] and old.get("icon", "").startswith(
                "lc:%s#" % _icon_name(a["bundle_id"])) and _icon_file(old["icon"]):
            a["icon"] = old["icon"]
        else:
            data = _icon(afc, base, info)
            a["icon"] = _keep_icon(a["bundle_id"], data) if data else ""
        out.append(a)
    return out


def _icon(afc, base, info):
    """The app's own icon, the widest of the files its Info.plist names
    (bundle.icon_files), else the one LiveContainer drew for its list
    (LCAppIconLight.png, IconServices' home screen icon: masked, with a
    border, which the page's own shape cut into: owner, 1.4.0-alpha.4, "çok
    kalitesiz"); b"" when neither is there."""
    from .device import services
    from .sign import bundle
    try:
        names = [n for n in afc.read_dir(base) if not n.startswith("LCAppIcon")]
    except services.ServiceError:
        names = []
    best, width = b"", 0
    for name in sorted(bundle.icon_files(info, names), key=lambda n: ("@3x" not in n, "@2x" not in n))[:8]:
        try:
            data = afc.read_file(base + "/" + name, MOST)
        except services.ServiceError:
            continue
        w = (png.size_of(data) or (0, 0))[0]
        if w > width:
            best, width = data, w
    if best:
        return best
    try:
        return afc.read_file(base + "/" + ICON, MOST)
    except services.ServiceError:
        return b""


def find(afc, bundle_id, before=()):
    """The app with `bundle_id` (as LiveContainer names it, in any case) and
    the JIT script LiveContainer keeps for it (its text, or ""), read anew;
    None when LiveContainer does not have it (or hides or locks it)."""
    want = bundle_id.strip().lower()
    hinted = [a["folder"] for a in before if a.get("bundle_id", "").lower() == want]
    for folder in hinted:
        found = _one(afc, folder, want)
        if found:
            return found
    for a in read(afc, before):
        if a["bundle_id"].lower() == want:
            return _one(afc, a["folder"], want)
    return None


def _one(afc, folder, want):
    base = "%s/%s" % (APPS, folder)
    info = _plist(afc, base + "/Info.plist")
    lc = _plist(afc, base + "/LCAppInfo.plist") or {}
    if info is None or not _shown(lc):
        return None
    a = _entry(folder, info, lc)
    if a["bundle_id"].lower() != want:
        return None
    script = ""
    if a["lc_script"]:
        # LiveContainer keeps the script the user chose for the app in base64 (LCAppSettingsView.swift).
        try:
            script = base64.b64decode(lc["jitLaunchScriptJs"]).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            log("livecontainer: %s's JIT script is not readable" % a["name"])
    return a, script


def give_container(afc, folder, bundle_id):
    """A data container for an app LiveContainer never ran, made as its
    runApp makes one before the first run (LCAppModel.swift, LCContainer.swift):
    Data/Application/<UUID> with LCContainerInfo.plist, named in the app's
    LCAppInfo.plist (LCContainers, LCDataUUID). Launched without one,
    LiveContainer stops at "Container not found!" (LCBootstrap.m; owner,
    1.4.0-alpha.4: ARMSX2, installed and opened with JIT at once, crashed; the
    next try worked once LiveContainer had been opened). An app with
    containers but no default one gets its first as the default."""
    from .device import services
    path = "%s/%s/LCAppInfo.plist" % (APPS, folder)
    lc = _plist(afc, path) or {}
    if isinstance(lc.get("LCDataUUID"), str) and lc["LCDataUUID"]:
        return
    names = [c.get("folderName") for c in lc.get("LCContainers") or [] if isinstance(c, dict)]
    names = [n for n in names if isinstance(n, str) and n]
    if names:
        lc["LCDataUUID"] = names[0]
    else:
        name = str(uuid.uuid4()).upper()
        for d in ("/Documents/Data", DATA, DATA + "/" + name):
            try:
                afc.mkdir(d)
            except services.ServiceError:
                pass
        info = {"appIdentifier": bundle_id, "name": name, "keychainGroupId": random.randrange(KEYCHAIN_GROUPS),
                "isolateAppGroup": False, "spoofIdentifierForVendor": False}
        _write(afc, "%s/%s/LCContainerInfo.plist" % (DATA, name), info)
        lc["LCContainers"] = [{"folderName": name, "name": name}]
        lc["LCDataUUID"] = name
    _write(afc, path, lc)
    log("livecontainer: %s had no data container: %s" % (bundle_id, lc["LCDataUUID"]))


def _write(afc, path, d):
    data = plistlib.dumps(d, fmt=plistlib.FMT_BINARY)
    afc.write_file(path, io.BytesIO(data), len(data))


# --- kept between runs -------------------------------------------------------------------

def icon_dir():
    return state.path("lc-icons")


def _icon_name(bundle_id):
    """Its own name since 1.4.0-alpha.5, so the icons alpha.4 kept from
    LiveContainer's list are read again."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", bundle_id)[:120] + ".icon.png"


def _keep_icon(bundle_id, data):
    """Keeps an app's icon; its address for icons.py ("lc:<file>#<its hash>":
    a new picture is a new address, not the old one's cache)."""
    name = _icon_name(bundle_id)
    os.makedirs(icon_dir(), exist_ok=True)
    path = os.path.join(icon_dir(), name)
    with open(path + ".tmp", "wb") as f:
        f.write(data)
    os.replace(path + ".tmp", path)
    return "lc:%s#%s" % (name, hashlib.sha256(data).hexdigest()[:10])


def _icon_file(url):
    name = url[3:].split("#")[0] if url.startswith("lc:") else ""
    if not re.fullmatch(r"[A-Za-z0-9._-]+\.png", name):
        return None
    path = os.path.join(icon_dir(), name)
    return path if os.path.isfile(path) else None


def icon(url):
    """The picture at an "lc:" address, or None."""
    path = _icon_file(url)
    if path is None:
        return None
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return None


def saved():
    """LiveContainer's apps as last read: {"lc", "apps", "at"}, or None."""
    try:
        with open(state.path("lc-apps.json"), "rb") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or not isinstance(d.get("apps"), list):
        return None
    d["apps"] = [a for a in d["apps"] if isinstance(a, dict) and isinstance(a.get("bundle_id"), str)
                 and isinstance(a.get("folder"), str)]
    return d


def saved_apps():
    """The apps last read, or []."""
    return (saved() or {"apps": []})["apps"]


def save(lc, apps):
    d = {"lc": lc, "apps": apps, "at": int(time.time())}
    state.write_private(state.path("lc-apps.json"), json.dumps(d))
    wanted = {_icon_name(a["bundle_id"]) for a in apps}
    try:
        for name in os.listdir(icon_dir()):
            if name not in wanted:
                os.remove(os.path.join(icon_dir(), name))
    except OSError:
        pass
    return d


# --- updates -------------------------------------------------------------------------------

def newer(a, b):
    """Whether version `a` is newer than `b`, as an update is (store.newer: "1.10" after "1.9", "1.0" is "1");
    never when either has no numbers."""
    return store.newer({"version": a}, b)


def with_updates(d, catalog):
    """The saved apps for the page, each with the newest stable version a
    source offers when it is newer than LiveContainer's ("update": {key,
    version (its index), to})."""
    if not d:
        return None
    apps = []
    for a in d["apps"]:
        a = dict(a)
        best = None
        for c in catalog:
            if str(c.get("bundle_id", "")).lower() != a["bundle_id"].lower():
                continue
            for n, v in enumerate(c.get("versions", [])):
                if v.get("channel", "") in ("", "stable") and newer(v.get("version"), a["version"]) \
                        and (best is None or newer(v.get("version"), best["to"])):
                    best = {"key": c["key"], "version": n, "to": v["version"]}
        a["update"] = best
        apps.append(a)
    return {"apps": apps, "at": d.get("at", 0)}
