"""BSM v1. Packages are data, never Python packages or web pages.

A signature binds the manifest, which names its assets by their SHA-256. The
page gets a revision number on each poll and asks for the model only when it
changes. Scripts never receive this model.

What modules change of an app has one way: the plan (`Manager.plan`) says it,
the user approves it, and `process` makes one new IPA of it before anything is
signed (package.py). That IPA is the app's stored one from then on: a refresh
signs it as it is, and no module runs again. A plan names each module's package
by its hash: an approval holds while they are the same, whatever else changed.
"""
import base64
import contextlib
import copy
import functools
import hashlib
import http.client
import io
import json
import os
import re
import ssl
import threading
import time
import urllib.parse
import zipfile

from . import VERSION, links, package, programs, state
from .http import HttpError, dial, proxy_for, public_address
from .log import line as log

# Sizes bound what is held in memory; how many apps, options or files a module has is bounded by them alone.
LIMIT = 4 << 20             # module.json
PACK = 64 << 20             # the whole package, its assets with it
LISTING = 1 << 20           # a repository's list
PROGRAM = 16 << 20          # a program with access to an app or a device; its memory: programs.room
CALM = 4 << 20              # one the page runs by itself, and the pages of memory it gets
CALM_PAGES = 1024
ID = r"[a-z][a-z0-9]*(?:[.-][a-z0-9]+){1,12}"
KEY = r"[a-z][a-z0-9_]{0,31}"
COMMUNITY = "https://raw.githubusercontent.com/barismd/BariStore-Modules/main/catalog.json"
SUPPORT = "https://raw.githubusercontent.com/barismd/BariStore/lists/supporters.json"
FIELDS = {"apiVersion", "id", "name", "author", "version", "updateURL", "icon", "sources", "featured", "news",
          "settings", "runtime", "preferences", "ownAppsOnly", "targets", "installOptions", "processor", "renameChoices", "conflicts", "destination", "folder", "commands", "language", "wasm", "requests", "assets", "devices", "minBariStore",
          "appActions"}
OPS = {"rename", "increased_memory", "remove_extensions", "icon"}
FEATURES = {"sources", "featured", "news", "processor", "destination", "folder", "commands", "language", "requests", "devices"}
PERMITS = {"devices", "documents"}        # asked for at their first use, a switch in Module settings
STUCK = 2                   # seconds the page has to say so, before a program that does not stop ends with it
LOCK = threading.RLock()


def require(ok, reason="Invalid module."):
    if not ok:
        raise ValueError(reason)


def label(s, size=80):
    require(isinstance(s, str) and 0 < len(s) <= size and package.readable(s) and
            any(c.isprintable() and not c.isspace() for c in s))
    return s


def printable(s, size=80):
    """A label of plain characters alone: an address."""
    require(label(s, size).isprintable())
    return s


def check_id(s):
    require(re.fullmatch(ID, label(s)) and s != "manager.json")
    return s


def version(s):
    require(re.fullmatch(r"(?:0|[1-9][0-9]{0,7})(?:\.(?:0|[1-9][0-9]{0,7})){2}", label(s)))
    return tuple(map(int, s.split(".")))


def address(s):
    try:
        url = links.url(printable(s, 4096))
    except links.LinkError as e:
        raise ValueError(str(e)) from None
    u = urllib.parse.urlsplit(url)
    require(u.port in (None, 443) and u.hostname and "." in u.hostname and not u.hostname.endswith(".local") and
            not re.fullmatch(r"[0-9.]+|.*:.*", u.hostname))
    return url


def on_the_internet(host):
    try:
        return public_address(host, 443)
    except HttpError as e:
        log("modules: %s" % e)
        raise ValueError("A module may only use addresses on the internet.") from None


def download(url, limit=LISTING, etag=None):
    """HTTPS, public addresses only, with DNS pinned for this request, through the proxy too. `etag`: a list with the
    answer's ETag of the last time, or nothing: None when the file is still that one, else its new one is put there."""
    for _ in range(5):
        u = urllib.parse.urlsplit(address(url))
        ip = on_the_internet(u.hostname)
        c = http.client.HTTPSConnection(u.hostname, timeout=30, context=ssl.create_default_context())
        c._create_connection = lambda *args, **kw: dial(u.hostname, 443, 30, proxy_for("https", u.hostname), ip)
        headers = {"User-Agent": "BariStore", "Accept-Encoding": "identity"}
        if etag:
            headers["If-None-Match"] = etag[0]
        try:
            c.request("GET", urllib.parse.urlunsplit(("", "", u.path or "/", u.query, "")), headers=headers)
            res = c.getresponse()
            if etag and res.status == 304:
                return None
            if res.status in (301, 302, 303, 307, 308):
                url = urllib.parse.urljoin(url, res.getheader("Location") or "")
                continue
            require(res.status == 200, "Download failed.")
            data = res.read(limit + 1)
            require(len(data) <= limit, TOO_BIG)
            if etag is not None:
                etag[:] = [t for t in [res.getheader("ETag")] if t and t.isascii() and t.isprintable()]
            return data
        finally:
            c.close()
    raise ValueError("Download failed.")


TOO_BIG = "This module is too big."


def unique(items):
    out = dict(items)
    require(len(out) == len(items))
    return out


MEMORY = "com.apple.developer.kernel.increased-memory-limit"


def targets(obj):
    if "targets" in obj:
        values = obj["targets"]
        require(isinstance(values, list) and values)
        for v in values:
            links.identifier(label(v, 180))


# What a module may change. Those of BAKED are written into the IPA; the others are how it is signed.
BAKED = {"resources", "info", "libraries"}
GROUPS = BAKED | {"entitlements"}
OUTPUTS = OPS | GROUPS | {"build"}
HANDLES = {"rename", "icon", "remove_extensions"}
CONFLICT = "These modules change the same option."
AGAIN = "Review the module changes again."
OLD = "Not a newer version."
REFUSED = "Not allowed. You can allow it in the module's settings."
PROFILE_FLAGS = {"com.apple.developer.kernel.extended-virtual-addressing", "com.apple.developer.game-center",
                 "com.apple.developer.networking.wifi-info", "com.apple.developer.networking.multicast"}


def asset_name(m, name):
    require(isinstance(name, str) and name in m.get("assets", {}))
    return name


def group(m, k, value):
    """One of GROUPS checked, as {what it changes: how}."""
    if k == "libraries":
        require(isinstance(value, list) and len(set(map(str, value))) == len(value))
        value = {asset_name(m, name): True for name in value}
    require(isinstance(value, dict) and value)
    if k == "info":
        return package.info_changes(value)
    if k == "resources":
        for name, content in value.items():
            require(package.clean(name).casefold().rsplit("/", 1)[-1] != "info.plist")
            if isinstance(content, dict):
                require(set(content) == {"asset"})
                asset_name(m, content["asset"])
            else:
                require(isinstance(content, str))
        require(len({name.casefold() for name in value}) == len(value))
    if k == "entitlements":
        require(value.keys() <= PROFILE_FLAGS and all(type(v) is bool for v in value.values()))
    return dict(value)


def patch_options(m, changes):
    """A module's changes, checked, in one form: GROUPS by what they change, the others by their value."""
    require(isinstance(changes, dict) and changes)
    result = dict(changes)
    if isinstance(result.get("entitlements"), dict) and MEMORY in result["entitlements"]:
        ent = dict(result.pop("entitlements"))
        require(ent.pop(MEMORY) is True and "increased_memory" not in result)
        result["increased_memory"] = True
        if ent:
            result["entitlements"] = ent
    for k, v in result.items():
        if k in GROUPS:
            result[k] = group(m, k, v)
        elif k == "build":
            require(m.get("ownAppsOnly") and label(v, 40))
        elif k == "keep_signature":
            # Installed as it is signed: nothing BariStore would have to sign for.
            require(v is True and set(result) <= {"keep_signature", "build"})
        else:
            require(k in OPS)
            if k == "rename":
                require(label(v).strip() == v)
            else:
                require(type(v) is bool and (k != "icon" or v and "icon" in m))
    return result


def controls(m):
    """Zero always means off. Positive values index the declared alternatives."""
    targets(m)
    result = []
    for field, value in m.get("processor", {}).items():
        values = m.get("renameChoices", [value]) if field == "rename" else [value]
        choices = [{"label": v if len(values) > 1 else "", "changes": patch_options(m, {field:v})} for v in values]
        result.append(dict(id=field, title="", choices=choices, default=0))
    options = m.get("installOptions", [])
    require(isinstance(options, list))
    seen = {c["id"] for c in result}
    for opt in options:
        require(isinstance(opt, dict) and set(opt) <= {"id", "title", "default", "choices", "changes", "targets", "required"})
        key = label(opt.get("id"))
        require(re.fullmatch(KEY, key) and key not in ("constructor", "prototype") and key not in seen)
        seen.add(key)
        targets(opt)
        choices = []
        if "changes" in opt:
            require("choices" not in opt)
            changes = opt["changes"]
            runtime = m.get("runtime", {})
            if changes == {} and (runtime.get("outputs") or "ipa" in runtime.get("access", [])):
                choices.append(dict(label="", changes={}))
            else:
                choices.append(dict(label="", changes=patch_options(m, changes)))
        else:
            rows = opt.get("choices")
            require(isinstance(rows, list) and len(rows) >= 2)
            for row in rows:
                require(isinstance(row, dict) and set(row) == {"label", "changes"})
                choices.append(dict(label=label(row["label"]), changes=patch_options(m, row["changes"])))
        default = opt.get("default", 0)
        if type(default) is bool and len(choices) == 1:
            default = int(default)
        require(type(default) is int and 0 <= default <= len(choices))
        needed = opt.get("required", False)
        # Only of the module's own apps, on from the start, and not to be turned off elsewhere (`processor`).
        require(type(needed) is bool and (not needed or m.get("ownAppsOnly") is True and default and
                                          "processor" not in m.get("settings", {})))
        result.append(dict(id=key, title=label(opt.get("title")), choices=choices, default=default,
                           targets=opt.get("targets"), required=needed))
    return result


def same(a, b):
    """Whether two identifiers are one: Apple tells no upper from lower case in them, and sources write both."""
    return a.casefold() == b.casefold()


def matches(obj, original):
    return not obj.get("targets") or any(same(original, t) for t in obj["targets"])


def applies(record, original, origin):
    manifest = record["manifest"]
    if not matches(manifest, original):
        return False
    if not manifest.get("ownAppsOnly"):
        return True
    return enabled(record, "featured") and any(
        isinstance(a, dict) and a.get("bundleID") and offer_key(manifest, a) == origin and same(a["bundleID"], original)
        for a in manifest["featured"])


def app_id(entry):
    """The identifier modules know an installed app by: its IPA's own, or for a copy of LiveContainer the copy's."""
    if entry.options.copy:
        return "com.kdt." + entry.options.copy
    return entry.ipa_id or entry.original_id or entry.bundle_id


def own(entry, m):
    """Whether `entry` is an app of this module's: one it offers, or one it changed."""
    return entry.store_key.startswith("module:%s:" % m["id"]) or m["id"] in entry.modules.get("packages", {})


def in_folder(entry, m):
    """Whether My Apps lists `entry` under this module: `folder` names it, or is true for what the module installs."""
    if m.get("folder") is True:
        return own(entry, m)
    return any(same(app_id(entry), i) for i in m.get("folder", []))


@contextlib.contextmanager
def part(name):
    """What is wrong with a manifest is said by its field."""
    try:
        yield
    except Exception as e:
        log("modules: %s: %s" % (name, str(e) or type(e).__name__))
        raise ValueError("Invalid module: %s." % name) from None


SCHEMES = {"ashell", "ashellmini", "ashellplus", "file", "http", "https", "javascript", "data", "blob", "about", "shortcuts",
           "workflow", "baristore", "itms", "itms-apps", "itms-appss", "itms-services", "app-settings", "prefs", "tel",
           "sms", "mailto", "facetime", "facetime-audio"}


def featured(item):
    require({"name", "ipa"} <= set(item) <= {
        "name", "ipa", "category", "bundleID", "version", "account", "sha256", "builds", "icon", "description",
        "screenshots", "size", "date", "minOS", "notes", "platform"})
    require(item.get("platform", "tv") == "tv")
    if "builds" in item:
        builds = item["builds"]
        require("bundleID" in item and isinstance(builds, list) and builds)
        for build in builds:
            require(isinstance(build, dict) and set(build) == {"label", "ipa", "sha256"})
            label(build["label"], 40)
            address(build["ipa"])
            require(re.fullmatch(r"[0-9a-f]{64}", build["sha256"]))
        require(len({x["label"].casefold() for x in builds}) == len(builds))
    if "sha256" in item:
        require("bundleID" in item and re.fullmatch("[0-9a-f]{64}", item["sha256"]))
    if "account" in item:
        require(item.get("account") is True and "bundleID" in item and
                re.fullmatch("[0-9a-f]{64}", item.get("sha256", "")))
        u = urllib.parse.urlsplit(address(item["ipa"]))
        require(u.geturl() == item["ipa"] and not u.query and
                re.fullmatch(r"[a-z0-9.-]+", u.hostname) and re.fullmatch(r"/[A-Za-z0-9_./-]+", u.path))
        for build in item.get("builds", []):
            b = urllib.parse.urlsplit(address(build["ipa"]))
            require(b.geturl() == build["ipa"] and not b.query and b.netloc == u.netloc and
                    re.fullmatch(r"/[A-Za-z0-9_./-]+", b.path))
    if "bundleID" in item:
        links.identifier(label(item["bundleID"], 180))
    for key in ("category", "version", "minOS"):
        if key in item:
            label(item[key])
    if "date" in item:
        date(item["date"])
    if "size" in item:
        require(type(item["size"]) is int and 0 < item["size"] < 1 << 40)
    if "icon" in item:
        address(item["icon"])
    for key in ("description", "notes"):
        if key in item:
            text(item[key], 20000)
    shots = item.get("screenshots", [])
    require(isinstance(shots, list))
    for shot in shots:
        address(shot)
    label(item["name"])
    address(item["ipa"])


def date(value):
    require(re.fullmatch(r"20[0-9]{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12][0-9]|3[01])", label(value)))


def text(value, size):
    require(isinstance(value, str) and 0 < len(value.strip()) <= size and package.readable(value, "\n\r\t"))
    return value


def preference(pref):
    """A setting of the module's own: a switch, one of its `choices`, or a line of text."""
    require(isinstance(pref, dict) and {"title", "default"} <= set(pref) <= {"title", "default", "choices"})
    label(pref["title"])
    if "choices" in pref:
        choices = pref["choices"]
        require(isinstance(choices, list) and len(choices) >= 2)
        for choice in choices:
            label(choice)
        require(len(set(choices)) == len(choices))
    preference_value(pref, pref["default"])


def preference_value(pref, value):
    if "choices" in pref:
        require(value in pref["choices"])
    elif type(pref["default"]) is bool:
        require(type(value) is bool)
    else:
        require(isinstance(value, str) and len(value) <= 4000 and package.readable(value))
    return value


def app_actions(m):
    """The buttons on the module's own apps (buttons.py)."""
    items = m["appActions"]
    require(isinstance(items, list) and items)
    for a in items:
        require(isinstance(a, dict) and {"id", "title"} <= set(a) <= {"id", "title", "open", "targets"})
        require(re.fullmatch(KEY, label(a["id"])))
        label(a["title"], 40)
        targets(a)
        if "open" in a:
            url = printable(a["open"], 2000)
            scheme = url.split(":")[0]
            require(":" in url and re.fullmatch("[a-z][a-z0-9.+-]{1,47}", scheme) and scheme not in SCHEMES and
                    not scheme.startswith(("x-apple", "com.apple.")) and not set(' "<>\\') & set(url))
        else:
            require(has_access(m))
    require(len({a["id"] for a in items}) == len(items))


def runtime(m, options):
    run = m["runtime"]
    require(isinstance(run, dict) and {"abi"} <= set(run) <= {"abi", "outputs", "access", "handles"} and "wasm" in m)
    require(run["abi"] == "json-1")
    access = run.get("access", [])
    for key, allowed in (("outputs", OUTPUTS), ("access", {"ipa", "devices", "documents"}), ("handles", HANDLES)):
        values = run.get(key, [])
        require(isinstance(values, list) and set(values) <= allowed and len(set(values)) == len(values))
    if "ipa" in access:
        # It writes files itself: what is left to ask for is how the app is signed.
        require(options and set(run.get("outputs", [])) <= OPS | {"entitlements"})
    else:
        require("handles" not in run)
    require("devices" not in access or "devices" in m)
    buttons = [a for a in m.get("appActions", []) if "open" not in a]
    require("documents" not in access or buttons)       # it is a button that says which app
    require(options and (run.get("outputs") or "ipa" in access) or "run" in m.get("commands", {}).values() or buttons)


def program(raw, m):
    """The WebAssembly's outline: one memory, whose most is declared, nothing imported but BariStore's own two calls (and
    these only with `access`), nothing that starts by itself. Where its memory's section is (its start, its end) and the
    pages it asks for (at first, at most), or None without one."""
    run = m.get("runtime")
    access = bool(run and run.get("access"))
    require(len(raw) <= (PROGRAM if access else CALM), "The program is too big.")
    require(raw.startswith(b"\0asm\1\0\0\0"))

    def number(pos):
        n = 0
        for shift in range(0, 35, 7):
            require(pos < len(raw))
            octet = raw[pos]
            pos += 1
            n |= (octet & 127) << shift
            if octet < 128:
                return n, pos
        raise ValueError("Invalid module.")

    def name(pos):
        size, pos = number(pos)
        require(pos + size <= len(raw))
        return raw[pos:pos + size], pos + size

    allowed = {1, 3, 7, 10} | ({0, 4, 5, 6, 9, 11, 12} if run else set()) | ({2} if access else set())
    memory = None
    p = 8
    while p < len(raw):
        kind, start = raw[p], p
        require(kind in allowed)
        size, p = number(p + 1)
        if kind == 2:
            count, pos = number(p)
            require(count <= 2)
            for _ in range(count):
                home, pos = name(pos)
                what, pos = name(pos)
                require(home == b"baristore" and what in (b"call", b"take") and pos < len(raw) and raw[pos] == 0)
                _, pos = number(pos + 1)
            require(pos == p + size)
        if kind == 5:
            require(not memory and raw[p:p+2] == bytes([1, 1]), "The program must declare its most memory.")
            initial, pos = number(p + 2)
            maximum, end = number(pos)
            require(end == p + size and 1 <= initial <= maximum <= 65536)
            require(initial <= (16384 if access else CALM_PAGES), "The program starts with too much memory.")
            memory = (start, end, initial, maximum)
        p += size
    require(p == len(raw) and bool(memory) == bool(run))
    return memory


def validate(m, assets=None):
    """The manifest, checked field by field; `assets`: the package's other files, when it is one being read, each by what
    opens it."""
    require(isinstance(m, dict))
    if "minBariStore" in m:
        with part("minBariStore"):
            wanted = version(m["minBariStore"])
        require(wanted <= version(VERSION.split("-")[0]), "This module needs BariStore %s or newer." % m["minBariStore"])
    for key in m:
        require(key in FIELDS, "Invalid module: %s." % str(key)[:40])
    with part("apiVersion"):
        require(type(m.get("apiVersion")) is int and m["apiVersion"] == 1)
    with part("id"):
        check_id(m.get("id"))
    for key in ("name", "author"):
        with part(key):
            label(m.get(key))
    with part("version"):
        version(m.get("version"))
    if "updateURL" in m:
        with part("updateURL"):
            address(m["updateURL"])
    with part("assets"):
        listing = m.get("assets", {})
        require(isinstance(listing, dict))
        for name, sha in listing.items():
            require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,79}", name) and
                    isinstance(sha, str) and re.fullmatch("[0-9a-f]{64}", sha))
        require(len({name.casefold() for name in listing}) == len(listing))
        if assets is not None:
            require(assets.keys() == listing.keys() and all(file_digest(assets[n]) == sha for n, sha in listing.items()))
    for key in ("sources", "featured", "folder", "news", "conflicts", "requests"):
        with part(key):
            items = m.get(key, [])
            if key == "folder" and items is True:
                continue
            require(isinstance(items, list))
            if key == "sources":
                require(len(items) <= 500)      # one import's most (App.import_sources)
            for item in items:
                if key == "sources":
                    address(item)
                elif key == "news":
                    require(isinstance(item, dict) and {"title", "body"} <= set(item) <= {"title", "body", "date", "url"})
                    label(item["title"])
                    text(item["body"], 20000)
                    if "date" in item:
                        date(item["date"])
                    if "url" in item:
                        address(item["url"])
                elif key == "conflicts":
                    check_id(item)
                elif key == "requests":
                    require(item in ("pairing", "certificate", "apps"))
                elif isinstance(item, dict) and key == "featured":
                    featured(item)
                else:
                    links.identifier(label(item, 180))
            if key == "featured":
                ids = [x["bundleID"].casefold() for x in items if isinstance(x, dict) and "bundleID" in x]
                require(len(set(ids)) == len(ids))
    with part("devices"):
        kinds = m.get("devices", [])
        require(isinstance(kinds, list) and set(kinds) <= {"tv", "mobile"} and ("devices" not in m or kinds))
    if "icon" in m:
        with part("icon"):
            raw = base64.b64decode(m["icon"], validate=True)
            require(len(raw) <= 256 << 10 and raw.startswith(b"\x89PNG\r\n\x1a\n") and
                    all(0 < int.from_bytes(raw[i:i+4], "big") <= 1024 for i in (16, 20)))
    if "destination" in m:
        with part("destination"):
            d = m["destination"]
            require(isinstance(d, dict) and set(d) <= {"mode", "scheme", "all", "any", "absent"})
            require(d.get("mode") in ("to", "with"))
            scheme = label(d.get("scheme"))
            require(re.fullmatch("[a-z][a-z0-9.+-]{1,47}", scheme) and scheme not in SCHEMES and
                    not scheme.startswith(("x-apple", "com.apple.")))
            for k in ("all", "any", "absent"):
                require(isinstance(d.get(k, []), list))
                for bid in d.get(k, []):
                    links.identifier(label(bid, 180))
    for k in ("processor", "settings", "commands"):
        with part(k):
            require(isinstance(m.get(k, {}), dict))
    with part("processor"):
        require(m.get("processor", {}).keys() <= OPS)
    if "renameChoices" in m:
        with part("renameChoices"):
            choices = m["renameChoices"]
            require(isinstance(choices, list) and m.get("processor", {}).get("rename") in choices)
            for choice in choices:
                label(choice)
    with part("ownAppsOnly"):
        require(type(m.get("ownAppsOnly", False)) is bool and (not m.get("ownAppsOnly") or ids))
    with part("runtime"):
        require("runtime" not in m or isinstance(m["runtime"], dict))
    with part("installOptions"):
        options = controls(m)
    if "appActions" in m:
        with part("appActions"):
            app_actions(m)
    with part("settings"):
        for k, v in m.get("settings", {}).items():
            require((k in FEATURES and k in m or k == "processor" and options or k in m.get("processor", {})) and type(v) is bool)
    with part("commands"):
        for k, v in m.get("commands", {}).items():
            require(k not in ("constructor", "prototype") and re.fullmatch(KEY, k) and v in ("settings", "sources", "featured", "folder", "news", "requests", "run"))
            require(v == "settings" or v in m or v == "run" and "runtime" in m)
    if "language" in m:
        with part("language"):
            lang = m["language"]
            require(isinstance(lang, dict) and set(lang) == {"name", "strings"})
            label(lang["name"])
            require(isinstance(lang["strings"], dict))
            # Modules may translate navigation. Never override consent or security wording.
            for k, v in lang["strings"].items():
                require(k in ("Featured", "My Apps", "Options", "News", "Search", "Sources", "Updates", "All apps",
                              "Shortcuts", "Settings", "Language", "About", "See all", "Recommended", "Back", "Games"))
                label(v, 48)
                # The page puts these into its HTML and its attributes as they are: a quote would end one.
                require(not set('<>&"') & set(v))
    if "preferences" in m:
        with part("preferences"):
            prefs = m["preferences"]
            require("runtime" in m and isinstance(prefs, dict) and prefs)
            for key, pref in prefs.items():
                require(re.fullmatch(KEY, key) and key not in ("constructor", "prototype"))
                preference(pref)
    if "runtime" in m:
        with part("runtime"):
            runtime(m, options)
    if "wasm" in m:
        with part("wasm"):
            require(options or "runtime" in m)
            if m["wasm"] in listing:
                if assets is not None:
                    with assets[m["wasm"]]() as f:
                        program(f.read(PROGRAM + 1), m)
            else:
                program(base64.b64decode(m["wasm"], validate=True), m)
    return m


def unpack(data):
    """A package's (manifest, its key's fingerprint or "", its assets, each by what opens it: only the package itself is
    held in memory)."""
    require(len(data) <= PACK, TOO_BIG)
    # The archive's list is read whole before anything else can be looked at: only one of a manifest's size, and none
    # with a second, bigger list (zip64). Its end is found as zipfile finds it: a comment may follow it.
    end = len(data) - 22
    if not (data[end:end + 4] == b"PK\5\6" and data[-2:] == b"\0\0"):
        end = data.rfind(b"PK\5\6", max(end - 65535, 0))
    require(0 <= end <= len(data) - 22 and data[max(end - 20, 0):end][:4] != b"PK\6\7")
    require(int.from_bytes(data[end + 12:end + 16], "little") <= LIMIT, TOO_BIG)
    z = zipfile.ZipFile(io.BytesIO(data))
    names = z.namelist()
    assets = [n for n in names if n.startswith("assets/") and n != "assets/"]
    plain = sorted(set(names) - set(assets) - {"assets/"})
    require(plain in (["module.json"], ["module.json", "signature.json"]) and len(set(names)) == len(names))
    infos = {i.filename: i for i in z.infolist()}
    require(all(i.compress_type in (0, 8) for i in infos.values()))
    require(all(infos[n].file_size <= LIMIT for n in plain) and sum(i.file_size for i in infos.values()) <= 4 * PACK, TOO_BIG)

    def plain_file(name):
        # Never z.read(name): it unpacks everything there is, whatever size the archive's list says.
        with z.open(name) as f:
            return f.read(LIMIT + 1)
    raw = plain_file("module.json")
    key = ""
    if "signature.json" in names:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        sig = json.loads(plain_file("signature.json"), object_pairs_hook=unique)
        public = base64.b64decode(sig["key"], validate=True)
        Ed25519PublicKey.from_public_bytes(public).verify(base64.b64decode(sig["signature"], validate=True), raw)
        key = hashlib.sha256(public).hexdigest()
    files = {n[len("assets/"):]: functools.partial(z.open, n) for n in assets}
    return validate(json.loads(raw.decode(), object_pairs_hook=unique), files), key, files


def path(*parts):
    return state.path(os.path.join("modules", *parts))


def config():
    return dict(state.read_json(path("manager.json")) or {"enabled": True, "repos": []})


def write(target, value):
    state.write_private(target, json.dumps(value, ensure_ascii=False))
    _kept[0] = None


_checked = {}       # the records checked, by their file: state.read_json gives the same one until its file changes


def record(mid):
    file = path(check_id(mid), "module.json")
    require(not os.path.islink(path(mid)) and not os.path.islink(file))
    r = state.read_json(file)
    if r is None:
        _checked.pop(file, None)
    elif _checked.get(file) is not r:
        require(isinstance(r, dict) and isinstance(r.get("manifest"), dict) and
                r["manifest"].get("id") == mid and isinstance(r.get("settings"), dict) and
                type(r.get("enabled")) is bool and isinstance(r.get("key"), str) and isinstance(r.get("hash"), str))
        validate(r["manifest"])
        _checked[file] = r
    return r


_kept = [None, ([], [])]        # records()' answer, until something is written


def records():
    """records_now(), read again only once something changed: the page's state asks at every poll."""
    with LOCK:
        if _kept[0] != path():
            _kept[:] = path(), records_now()
        return _kept[1]


def names(url):
    """Whether a module here names `url`: such an address is asked on the internet alone (http.Client's `public`)."""
    return any(url in (x["ipa"], x.get("icon"), *x.get("screenshots", []), *(b["ipa"] for b in x.get("builds", [])))
               for r in listed() for x in r["manifest"].get("featured", []) if isinstance(x, dict))


def records_now():
    """The modules here, and [(id, why)] of those this BariStore cannot use: they are listed too, to be removed."""
    try:
        names = sorted(os.listdir(path()))
    except FileNotFoundError:
        return [], []
    good, bad = [], []
    for mid in names:
        if mid == "manager.json" or not re.fullmatch(ID, mid):
            continue
        try:
            r = record(mid)
        except (TypeError, KeyError, ValueError, RecursionError, OSError, links.LinkError) as e:
            bad.append((mid, str(e) if type(e) is ValueError else "Invalid module."))
            continue
        if r:
            good.append(r)
    return good, bad


def listed():
    return records()[0]


def asset_folder(mid, package_hash):
    return path(mid, "assets-" + package_hash[:16])


def asset(r, name):
    """A file the module `r` came with, open to be read."""
    try:
        return open(os.path.join(asset_folder(r["manifest"]["id"], r["hash"]), asset_name(r["manifest"], name)), "rb")
    except FileNotFoundError:
        raise ValueError(AGAIN) from None       # the module was removed or updated meanwhile


def code_of(r):
    """The module's program."""
    wasm = r["manifest"]["wasm"]
    if wasm not in r["manifest"].get("assets", {}):
        return base64.b64decode(wasm)
    with asset(r, wasm) as f:
        return f.read()


def run(app, r, given, ops, begin=lambda: None):
    """The program of the module `r` at work in a task (programs.run), with the memory this device has for it."""
    code, name = code_of(r), r["manifest"]["name"]
    fits = programs.fitted(code, program(code, r["manifest"]))
    log("modules: %s: its program starts, with up to %d MB" % (name, programs.room() >> 20))
    return programs.run(app, name, fits, given, ops, begin)


def enabled(r, key):
    return key in r["manifest"] and r["settings"].get(key, True)


def active(mid):
    r = record(mid)
    require(config()["enabled"] and r and r["enabled"], "Module disabled.")
    return r


UNASKED = "Turn on Run without asking in the module's settings first."


def unasked(mid):
    """Whether Shortcuts may use the module `mid` with no question: its switch in Module settings, off at first."""
    return any(r["manifest"]["id"] == mid and r.get("unasked") is True for r in listed())


def permit(app, mid, key, why):
    """Asks once for the module `mid` before it uses what `key` (one of PERMITS) names: `why`. ValueError
    when the user says no; Module settings holds the answer as a switch."""
    r = active(mid)
    require(key in r["settings"], "Module disabled.")
    if r["settings"][key]:
        return
    answer = app.ask("choice", r["manifest"]["name"], why, ["Allow", "Don't allow"])
    app.check_cancel()
    with LOCK:
        require(answer == "Allow" and active(mid) == r, REFUSED)
        write(path(mid, "module.json"), dict(r, settings=dict(r["settings"], **{key: True})))
        app.modules.change()
    log("modules: %s allowed for %s" % (key, mid))


def safe_mode():
    with LOCK:
        write(path("manager.json"), dict(config(), enabled=False, safe=True))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def file_digest(opened):
    h = hashlib.sha256()
    with opened() as f:
        for piece in iter(lambda: f.read(1 << 20), b""):
            h.update(piece)
    return h.hexdigest()


def inspect(data, before=lambda mid: None):
    """(the record of the module in the package `data`, its assets, the record it takes the place of: `before`)."""
    try:
        m, key, assets = unpack(data)
    except ValueError as e:
        raise ValueError(str(e) if type(e) is ValueError else "Invalid module or signature.") from None
    except Exception:
        raise ValueError("Invalid module or signature.") from None
    # What goes to the user's account, or picks another IPA, comes from a known publisher.
    require(key or not (any(isinstance(x, dict) and x.get("account") for x in m.get("featured", [])) or
                        "build" in m.get("runtime", {}).get("outputs", []) or any(
                            "build" in choice["changes"] for field in controls(m) for choice in field["choices"])),
            "This module must be signed by its publisher.")
    old = before(m["id"])
    if old:
        prev = old["manifest"]
        require(m["id"] == prev["id"] and version(m["version"]) > version(prev["version"]), OLD)
        require(key == old["key"], "The signing key changed.")
    settings = {k:v for k,v in m.get("settings", {}).items() if k in FEATURES and k != "requests"}
    for k in PERMITS:
        settings.pop(k, None)
        if k in m or k in m.get("runtime", {}).get("access", []):
            settings[k] = False         # the user is asked at its first use (permit)
    preferences = {}
    for k, pref in m.get("preferences", {}).items():
        try:
            preferences[k] = preference_value(pref, (old or {}).get("preferences", {})[k])
        except (KeyError, ValueError):
            preferences[k] = pref["default"]
    return {"manifest": m, "key": key, "hash": digest(data), "settings": settings, "preferences": preferences,
            "revoked": m.get("settings", {}).get("requests") is False, "enabled": True}, assets, old


def offer_key(m, item):
    return "module:" + m["id"] + ":" + item["bundleID"]


def offers(m):
    """Module offers share BariStore's version picker and download checks, never its source files."""
    from . import store
    result = []
    for item in m.get("featured", []):
        if not isinstance(item, dict) or not item.get("bundleID"):
            continue
        bid = item["bundleID"]
        key = offer_key(m, item)
        v = dict(source_url="module:" + m["id"], source=m["name"], app_name=item["name"],
                 version=item.get("version",""), channel="", date=item.get("date", ""), size=item.get("size", 0),
                 url=item["ipa"], sha256=item.get("sha256", ""), min_os=item.get("minOS", ""), notes=item.get("notes", ""),
                 platform=item.get("platform", ""))
        if item.get("account"):
            v.update(account=True, sha256=item["sha256"])
        versions = [v] + [dict(v, channel=x["label"], url=x["ipa"], sha256=x["sha256"])
                          for x in item.get("builds", [])]
        for release in versions:
            release["offer"] = store.offer_id(key, release)
        result.append(dict(key=key, bundle_id=bid, name=item["name"], category=item.get("category", "other"),
                           developer=m["author"], icon=item.get("icon", ""), description=item.get("description", ""),
                           screenshots=item.get("screenshots", [])[:12], module=m["id"], versions=versions))
    return result


_offered = [None, {}]           # on_offer()'s answer, for the records it was made of


def on_offer():
    """Every app the modules in use offer, by its key (App.offer: their updates, asked at every poll)."""
    with LOCK:
        now = records()
        if _offered[0] is not now:
            _offered[:] = now, {a["key"]: a for r in now[0] if r["enabled"] and enabled(r, "featured")
                                for a in offers(r["manifest"])} if config()["enabled"] else {}
        return _offered[1]


def offered(key):
    parts = key.split(":")
    require(len(parts) == 3 and parts[0] == "module")
    require(enabled(active(parts[1]), "featured"))
    return on_offer().get(key)


def public(r):
    """A module as the page gets it: an app it offers is whole in `offers` alone."""
    m = {k: v for k, v in r["manifest"].items() if k != "wasm"}
    if "featured" in m:
        m["featured"] = [{k: x[k] for k in ("bundleID", "ipa", "account") if k in x}
                         if isinstance(x, dict) and "bundleID" in x else x for x in m["featured"]]
    return {**r, "offers": offers(r["manifest"]), "controls": controls(r["manifest"]), "manifest": m,
            "sandbox": "wasm" in r["manifest"]}


def model():
    with LOCK:
        good, bad = records()
        return {**config(), "most": PACK, "items": [public(r) for r in good], "broken": [{"id": i, "why": why} for i, why in bad]}


def catalogue(url):
    """The modules a repository lists, each as the page asks for its `preview`: `hash`, what its package has to be."""
    data = json.loads(download(url))
    require(data.get("schema") == 1 and isinstance(data.get("modules"), list))
    result = []
    for x in data["modules"]:
        require(re.fullmatch("[0-9a-f]{64}", x["sha256"]))
        result.append(dict(id=check_id(x["id"]), name=label(x["name"]), url=address(x["url"]), hash=x["sha256"]))
    return result


def supporters():
    try:
        data = json.loads(download(SUPPORT, 16384))
        require(data["schema"] == 1)
        out = {k: [label(n) for n in data[k][:20]] for k in ("month", "all")}
        out["period"] = label(data["period"], 7)
        write(state.path("supporters.json"), out)
    except Exception:
        out = state.read_json(state.path("supporters.json")) or {}
    if out.get("period") != time.strftime("%Y-%m", time.gmtime()):
        out = dict(out, month=[])
    return out


class Manager:
    def __init__(self):
        self.pending = {}
        self.rev = os.urandom(8).hex()
        self.updates = {}
        self.asked = {}         # {a module: (its package's hash, its update's ETag, what check found of it)}

    def change(self):
        _kept[0] = None
        self.rev = os.urandom(8).hex()

    def preview(self, data, mid="", expected=""):
        with LOCK:
            require(not expected or digest(data) == expected, "The file changed.")
            candidate, assets, old = inspect(data, record)
            require(not mid or candidate["manifest"]["id"] == mid)
            token = os.urandom(16).hex()
            # One is reviewed at a time: its package is held in memory until it is added, or another comes.
            self.pending = {token: (time.monotonic()+600, candidate, old, assets)}
            return {"preview": public(candidate), "token": token, "update": bool(old)}

    def commit(self, token):
        until, new, old, assets = self.pending.pop(token, (0, None, None, None))
        require(until > time.monotonic(), "Review the module again.")
        mid = new["manifest"]["id"]
        require(record(mid) == old and not os.path.islink(path(mid)))
        if old:
            new["enabled"] = old["enabled"]
            new["revoked"] = old.get("revoked", False)
            new["unasked"] = old.get("unasked", False)
            for k in new["settings"]:
                if k in old["settings"]:
                    new["settings"][k] = old["settings"][k]
        # Its files first, in a folder of their own: the record names them, so a stop here leaves the old version whole.
        folder = asset_folder(mid, new["hash"])
        for name, opened in assets.items():
            with opened() as f:
                state.write_private(os.path.join(folder, name), f, sync=False)
        write(path(mid, "module.json"), new)
        for name in os.listdir(path(mid)):
            if name.startswith("assets-") and path(mid, name) != folder:
                state.remove_tree(path(mid, name))
        self.updates.pop(mid, None)
        self.change()

    def check(self):
        from concurrent.futures import ThreadPoolExecutor
        def fetch(r):
            m = r["manifest"]
            if not (r["enabled"] and m.get("updateURL")):
                return
            of, etag, found = self.asked.get(m["id"], ("", [], None))
            etag = list(etag) if of == r["hash"] else []
            try:
                data = download(m["updateURL"], PACK, etag)
                if data is None:
                    return found
                new, _, _ = inspect(data, lambda mid: r)
                def changed(manifest):
                    # Already-approved news text may change. New features,
                    # program bytes, endpoints and identity always need review.
                    return {k: (True if k == "news" else v) for k, v in manifest.items() if k != "version"}
                found = m["id"], {"version": new["manifest"]["version"], "hash": new["hash"],
                                  "old": r["hash"], "auto": bool(r["key"] and changed(m) == changed(new["manifest"]))}
                self.asked[m["id"]] = r["hash"], etag, found
                return found
            except Exception as e:
                if str(e) == OLD:
                    self.asked[m["id"]] = r["hash"], etag, None
                else:
                    log("modules: %s: no update: %s" % (m["id"], str(e) or type(e).__name__))
                return
        with ThreadPoolExecutor(2) as pool:
            found = dict(x for x in pool.map(fetch, listed() if config()["enabled"] else []) if x)
        with LOCK:
            self.updates = found
            self.change()

    def update_all(self):
        """Every module's automatic update; one that fails keeps none of the others from theirs."""
        failed = None
        on = {r["manifest"]["id"] for r in listed() if r["enabled"]}
        for mid, item in list(self.updates.items()):
            if not item["auto"] or mid not in on:
                continue
            try:
                self.update_one(mid, item)
            except Exception as e:
                log("modules: %s was not updated: %s" % (mid, e))
                failed = failed or e
        if failed:
            raise failed

    def update_one(self, mid, item):
        with LOCK:
            old = active(mid)
            require(old["key"] and old["hash"] == item["old"])
        data = download(old["manifest"]["updateURL"], PACK)
        with LOCK:
            require(active(mid) == old)
            result = self.preview(data, mid, item["hash"])
            self.commit(result["token"])

    def request(self, app, req):
        op, mid = req.get("op"), req.get("id", "")
        if op == "supporters":
            return {"list": supporters()}
        if op == "stuck":
            # A program the page runs by itself does not stop. The page says so first, then its process ends.
            log("modules: a program the page ran does not stop: ending the page's process")
            timer = threading.Timer(STUCK, app.page_stuck)
            timer.daemon = True
            timer.start()
            return {}
        if op == "drop":
            self.pending.clear()        # its review was cancelled
            return {}
        if op == "preview":
            return self.preview(download(req["url"], PACK), mid, req.get("hash"))
        if op == "catalog":
            url = req.get("url") or COMMUNITY
            require(url == COMMUNITY or url in config()["repos"])
            return {"items": catalogue(url)}
        if op == "check":
            self.check()
        if op == "update_all":
            self.update_all()
        with LOCK:
            c = config()
            val = req.get("value")
            if op == "model" or op in ("check", "update_all"):
                pass
            elif op == "commit":
                self.commit(req["token"])
            elif op == "language":
                require(not mid or enabled(active(mid), "language"))
                write(path("manager.json"), dict(c, language=mid))
            elif op == "master":
                require(type(val) is bool)
                write(path("manager.json"), dict(c, enabled=val, safe=not val and req.get("safe") is True))
            elif op in ("repo", "forget"):
                url = address(val)
                c["repos"] = [u for u in c["repos"] if u != url]
                if op == "repo":
                    c["repos"].append(url)
                write(path("manager.json"), c)
            elif op == "remove":
                # One this BariStore cannot read goes as well.
                require(os.path.isdir(path(check_id(mid))) and not os.path.islink(path(mid)))
                if os.path.isdir(path(mid, "devices")):
                    app.hide_names()
                state.remove_tree(path(mid))
                if c.get("language") == mid:
                    write(path("manager.json"), dict(c, language=""))
                require(not os.path.exists(path(mid)))
                self.updates.pop(mid, None)
                self.pending.clear()
            else:
                r = record(mid)
                require(r)
                if op == "toggle":
                    require(type(val) is bool)
                    write(path(mid, "module.json"), dict(r, enabled=val))
                elif op == "disconnect":
                    disconnect(mid)
                elif op == "preference":
                    k = req["key"]
                    require(k in r.get("preferences", {}))
                    preference_value(r["manifest"]["preferences"][k], val)
                    write(path(mid, "module.json"), dict(r, preferences={**r["preferences"], k: val}))
                elif op == "setting":
                    k = req["key"]
                    require(k in r["settings"] and type(val) is bool)
                    write(path(mid, "module.json"), dict(r, settings={**r["settings"], k: val}))
                elif op == "unasked":
                    require(r["manifest"].keys() & {"commands", "devices"} and type(val) is bool)
                    write(path(mid, "module.json"), dict(r, unasked=val))
                elif op == "revoke":
                    require(r["manifest"].get("requests") and type(val) is bool)
                    write(path(mid, "module.json"), dict(r, revoked=val))
                elif op == "program":
                    active(mid)
                    require("wasm" in r["manifest"] and not has_access(r["manifest"]) and (
                        (r["settings"].get("processor", True) and controls(r["manifest"])) or
                        (enabled(r, "commands") and "runtime" in r["manifest"])))
                    code = code_of(r)
                    memory = program(code, r["manifest"])
                    return {"program": base64.b64encode(memory and programs.fitted(code, memory, CALM_PAGES) or code).decode()}
                elif op == "plan":
                    return {"plan": self.plan(req["selected"], req["original"], req.get("origin", ""))}
                else:
                    raise ValueError("Module disabled.")
            if op != "model":
                self.change()
            return {"model": model(), "rev": self.rev, "updates": dict(self.updates)}

    def plan(self, selected, original, origin=""):
        """What the chosen modules change of the app `original`, for the user to approve and `process` to make:
        {changes, owners (who changes what), programs (the modules whose program works on the IPA), handles, packages
        (their hashes)}. Two modules may ask for the same thing only when they ask for the same value of it."""
        links.identifier(label(original, 180))
        require(isinstance(selected, list) and selected and len(json.dumps(selected)) <= 8 << 20)
        ids = [row["id"] for row in selected]
        require(len(set(ids)) == len(ids))
        changes, owners, chosen, handles, packages, named = {}, {}, [], {}, {}, {}
        for row in selected:
            mid, values = row["id"], row["values"]
            r = active(mid)
            m = r["manifest"]
            packages[mid] = r["hash"]
            require(applies(r, original, origin) and r["settings"].get("processor", True), "Module disabled.")
            require(not set(ids).intersection(m.get("conflicts", [])), "These modules cannot run together.")
            fields = {c["id"]: c for c in controls(m) if matches(c, original)}
            require(isinstance(values, dict) and values and values.keys() <= fields.keys())
            for key, index in values.items():
                require(type(index) is int and 0 < index <= len(fields[key]["choices"]))
                merge(changes, owners, mid, fields[key]["choices"][index-1]["changes"], named)
            if has_access(m):
                if "ipa" in m["runtime"]["access"]:
                    chosen.append(mid)
                    for k in m["runtime"].get("handles", []):
                        require(handles.setdefault(k, mid) == mid, CONFLICT)
            elif "runtime" in m:
                output = row.get("output", {})
                require(isinstance(output, dict) and output.keys() <= set(m["runtime"].get("outputs", [])))
                merge(changes, owners, mid, patch_options(m, output) if output else {}, named)
            else:
                require("output" not in row)
        require(all(owners.get(k, mid) == mid for k, mid in handles.items()), CONFLICT)
        if changes.get("keep_signature"):
            require(set(changes) <= {"keep_signature", "build"}, "An app installed as it is signed cannot be changed.")
        if "build" in changes:
            release = build_offer(origin, owners["build"], changes["build"])
            changes["build"] = dict(label=release["channel"], host=urllib.parse.urlsplit(release["url"]).hostname,
                                    sha256=release["sha256"], offer=release["offer"])
        require(changes or chosen, "Module stopped.")
        check_required(original, origin, selected)
        return {"changes": changes, "owners": owners, "programs": chosen, "handles": handles, "packages": packages,
                "origin": origin, "original": original, "selected": selected}


def has_access(m):
    """Its program works in a task, through programs.py, not on the page alone."""
    return bool(m.get("runtime", {}).get("access"))


def base(k, name):
    """What `name` of the group `k` is to iOS: "Theme.json" is "theme.json", and KEY~ipad is KEY on an iPad."""
    return k, name.split("~")[0] if k == "info" else name.casefold()


def note(named, k, name, mid):
    """`named`: {base: [the one module that named it so far, by how many names]}."""
    named.setdefault(base(k, name), [mid, 0])[1] += 1


def merge(changes, owners, mid, more, named):
    """`mid`'s changes into the plan's. A file, a key or an option has one value, whoever asks for it."""
    for k, value in more.items():
        if k not in GROUPS:
            require(k not in changes or changes[k] == value and k != "icon", CONFLICT)
            changes[k] = value
            owners.setdefault(k, mid)
            continue
        mine, whose = changes.setdefault(k, {}), owners.setdefault(k, {})
        for name, v in value.items():
            if isinstance(v, dict) and k == "resources" or k == "libraries":
                v = dict(module=mid, asset=v["asset"] if k == "resources" else name)
            owner, names = named.get(base(k, name), (mid, 0))
            require((name not in mine or mine[name] == v) and (owner == mid or names == 1 and name in mine), CONFLICT)
            if name not in mine:
                note(named, k, name, mid)
            mine[name] = v
            whose.setdefault(name, mid)


def build_offer(origin, owner, name):
    require(origin.startswith("module:" + owner + ":"))
    app = offered(origin)
    require(app and active(owner)["key"] and active(owner)["manifest"].get("ownAppsOnly"))
    release = next((v for v in app["versions"] if v["channel"] == name), None)
    require(release and release["sha256"], "This version is no longer offered.")
    return release


def release_of(plan, release):
    """The release an approved plan installs: the build a module picked, else the one chosen on the page."""
    if not plan or "build" not in plan["changes"]:
        return release
    return build_offer(plan["origin"], plan["owners"]["build"], plan["changes"]["build"]["label"])


def check_required(original, origin, selected):
    """ValueError when the app `origin` offers lacks an option its module made part of it."""
    if not origin.startswith("module:"):
        return
    mid = origin.split(":")[1]
    chosen = next((row["values"] for row in selected if row["id"] == mid), {})
    require(all(c["id"] in chosen for c in controls(active(mid)["manifest"])
                if c.get("required") and matches(c, original)), AGAIN)


def approved(manager, req, original="", origin=""):
    """The plan the user approved on the page, while it is still what the modules ask for. `original`: the IPA's own
    identifier once it is here; the page knew the app by the store's, which may be written differently."""
    if not req or not req.get("processors"):
        check_required(original, origin, [])
        return None
    with LOCK:
        shown = req.get("approval")
        require(isinstance(shown, dict) and isinstance(shown.get("original"), str), AGAIN)
        require(not original or same(original, shown["original"]), AGAIN)
        require(shown.get("origin", "") == origin and manager.plan(req["processors"], shown["original"], origin) == shown,
                AGAIN)
        return shown


def again(manager, entry):
    """The plan of an installed app for its new version: the one the user approved, as long as every module in it is
    the package it was. None for an app no module changed."""
    kept = entry.modules
    try:
        with LOCK:
            if not kept:
                check_required(app_id(entry), entry.store_key, [])
                return None
            plan = manager.plan(kept["selected"], kept["original"], kept["origin"])
            require(plan["packages"] == kept["packages"])
            return plan
    except (ValueError, KeyError, TypeError):
        raise ValueError("Its modules changed: install it again from its page.") from None


def remembered(plan, changed):
    """What an installed app keeps of its plan: `again` makes it anew, the page shows its choices, and `changed` says
    that its stored IPA is not its source's."""
    return {**{k: plan[k] for k in ("selected", "original", "origin", "packages")}, "changed": changed}


def process(app, plan, path_, opts):
    """Makes the approved `plan`: (the IPA to go on with, the options to sign it with)."""
    from . import icons
    changes, owners, opts = plan["changes"], plan["owners"], opts.but()
    if plan["programs"] or changes.keys() & BAKED:
        app.step("Preparing the app")
        path_, changes, owners = bake(app, plan, path_)
    if changes.get("keep_signature"):
        return path_, type(opts)(keep_signature=True)
    for k in plan["handles"]:
        setattr(opts, k, type(getattr(opts, k))())
    for k in OPS & changes.keys():
        setattr(opts, k, icons.save_custom_icon(base64.b64decode(active(owners[k])["manifest"]["icon"]))
                if k == "icon" else changes[k])
    opts.entitlements = dict(changes.get("entitlements", {}))
    return path_, opts


def bake(app, plan, path_):
    """What a plan changes inside the app, as a new IPA: (its path, the changes and their owners with what the
    programs asked for at their end). The IPA at `path_` stays as it is; a module that stops, a conflict or Cancel
    leaves nothing behind."""
    from .sign import bundle
    changes, owners = copy.deepcopy(plan["changes"]), copy.deepcopy(plan["owners"])
    named = {}
    for k in GROUPS & owners.keys():
        for name, mid in owners[k].items():
            note(named, k, name, mid)
    out = os.path.join(state.path("ipas"), "module-%s.ipa" % os.urandom(6).hex())
    done, work = False, package.Package(path_)
    try:
        file = lambda c: asset(active(c["module"]), c["asset"])
        for name, content in changes.get("resources", {}).items():
            with file(content) if isinstance(content, dict) else io.BytesIO(content.encode()) as data:
                work.write(owners["resources"][name], name, data)
        for mid in dict.fromkeys(owners.get("info", {}).values()):
            work.set_info(mid, {k: v for k, v in changes["info"].items() if owners["info"][k] == mid})
        for name, content in changes.get("libraries", {}).items():
            with file(content) as data:
                work.write(owners["libraries"][name], "Frameworks/" + name, data)
            work.load(owners["libraries"][name], "Frameworks/" + name)
        for mid in plan["programs"]:
            wanted = work_on(app, plan, mid, work)
            require(all(plan["handles"].get(k, mid) == mid for k in wanted), CONFLICT)
            merge(changes, owners, mid, wanted, named)
        if app:
            app.step("Packing the app")
        os.makedirs(state.path("ipas"), exist_ok=True)
        work.save(out)
        bundle.peek(out)
        if app:
            app.check_cancel()
        done = True
    except package.Conflict:
        raise ValueError(CONFLICT) from None
    except OSError as e:
        log("modules: the changed app could not be written: %s" % e)
        raise ValueError("Cannot save the file (is the device full?).") from None
    finally:
        work.close()
        if not done and os.path.exists(out):
            os.remove(out)
    return out, changes, owners


def work_on(app, plan, mid, work):
    """A module's program at work on the app: what it asks for of the signing."""
    from . import ashell
    r = active(mid)
    m = r["manifest"]
    row = next(x for x in plan["selected"] if x["id"] == mid)
    info = work.info()
    said = lambda k: info.get(k) if isinstance(info.get(k), str) else ""
    given = {"event": "process", "bundleID": plan["original"], "version": said("CFBundleShortVersionString"),
             "build": said("CFBundleVersion"), "values": row["values"], "preferences": r["preferences"],
             "ios": ashell.ios_version()}
    before = work.snapshot()
    ops = {**programs.common(app, m["name"]), **programs.editing(work, mid, lambda name: asset(r, name))}
    if "devices" in m["runtime"]["access"]:
        from . import devices
        ops.update(devices.asked_by(app, mid))
    app.step("%s: %s" % (m["name"], "Working on the app"))
    out = run(app, r, given, ops, lambda: work.restore(before))
    wanted = out.get("changes") or {}
    require(isinstance(wanted, dict) and wanted.keys() <= set(m["runtime"].get("outputs", [])), "Bad answer.")
    return patch_options(m, wanted) if wanted else {}


def command(app, mid, name):
    """A module's own command, for a program that works in a task: its message ends it."""
    r = active(mid)
    m = r["manifest"]
    require(enabled(r, "commands") and m["commands"].get(name) == "run" and has_access(m), "Module disabled.")
    ops = programs.common(app, m["name"])
    if "devices" in m["runtime"]["access"]:
        from . import devices
        ops.update(devices.asked_by(app, mid))
    app.step("%s: %s" % (m["name"], name))
    out = run(app, r, {"event": "command", "command": name, "preferences": r["preferences"]}, ops)
    return programs.text(out.get("message", "Done"), 2000)


def for_elsewhere(app, plan, path_):
    """The IPA as an app that signs it itself gets it (LiveContainer, a destination): with what modules change inside
    it. How it is signed is not theirs to change there, which is said first."""
    from . import install
    from .sign import bundle
    require(same(bundle.peek(path_).id, plan["original"]), AGAIN)
    left = sorted((OPS | {"entitlements", "keep_signature"}) & plan["changes"].keys())
    if left and app.ask("choice", "Some changes are left out", "The other app signs it itself.", ["Continue", "Cancel"]) != "Continue":
        raise ValueError("Cancelled.")
    return process(app, dict(plan, changes={k: v for k, v in plan["changes"].items() if k in BAKED}), path_,
                   install.Options())[0]


def settle(path_, opts, original):
    """An app installed before 1.6.6 kept its modules' changes as references (`opts.effects`), put in at each signing.
    Here they become what they are now, once: (its IPA with them in it, its options)."""
    kept = {}
    with LOCK:
        for k, ref in opts.effects.items():
            try:
                mid, token = ref
                require(re.fullmatch("[a-f0-9]{64}", token))
                r = active(mid)
                data = state.read_json(path(mid, "approved", token + ".json"))
                require(data and data["package"] == r["hash"] and data["field"] == k and same(data["original"], original))
                kept[k] = data["value"]
            except (ValueError, TypeError, KeyError):
                log("modules: %s's changes of %s are gone with its module" % (k, original))
    opts = opts.but(effects=None, entitlements=kept.pop("entitlements", {}))
    if kept:
        plan = {"changes": kept, "owners": {k: dict.fromkeys(v, "") for k, v in kept.items()}, "programs": []}
        path_ = bake(None, plan, path_)[0]
    return path_, opts


def disconnect(mid):
    try:
        os.unlink(path(check_id(mid), "provider.json"))
    except FileNotFoundError:
        pass


def private_download(app, key, v):
    """Authorize one signed catalog release in the browser. Never receive account credentials."""
    import tempfile
    from . import store
    mid = key.split(":")[1]
    revision = active(mid)["hash"]
    def check():
        require(not app.cancelled.is_set() and active(mid)["hash"] == revision and
                v in (offered(key) or {}).get("versions", []) and active(mid)["key"], AGAIN)
    check()
    url = address(v["url"])
    u = urllib.parse.urlsplit(url)
    identity = active(mid)["key"]
    session_path = path(mid, "provider.json")
    saved = state.read_json(session_path, keep=False) or {}
    session = saved.get("token") if (saved.get("host") == u.hostname and saved.get("key") == identity
                                     and saved.get("expires", 0) > time.time()) else None
    if session:
        require(re.fullmatch("[A-Za-z0-9_-]{32,256}", session))
        answer = app.ask("choice", "Provider sign-in", mid + " · " + u.hostname,
                         ["Download", "Sign in again", "Cancel"])
        if answer == "Sign in again":
            disconnect(mid)
            session = None
        else:
            require(answer == "Download", "Cancelled.")
    remember = False
    if not session:
        answer = app.ask("choice", "Provider sign-in", mid + "\n" + u.hostname +
                         "\nSign in on this site to authorize a download. Never enter your Apple ID.",
                         ["Open website", "Sign in and remember", "Cancel"])
        require(answer in ("Open website", "Sign in and remember"), "Cancelled.")
        remember = answer == "Sign in and remember"
    check()
    ip = on_the_internet(u.hostname)
    headers = {"Content-Type": "application/json"}
    payload = {}
    if session:
        headers["Authorization"] = "Bearer " + session
    else:
        verifier = os.urandom(32).hex()
        expires = time.monotonic() + 600
        require(app.open_app(url + "?challenge=" + digest(verifier.encode())), "Cannot open the website.")
        require(app.ask("choice", "Provider sign-in", "Finish signing in at " + u.hostname +
                        ". Return here to download the app.", ["Download", "Cancel"]) == "Download", "Cancelled.")
        check()
        require(time.monotonic() < expires, "Authorization expired.")
        payload["verifier"] = verifier
        if remember:
            payload["remember"] = True
    grant = None
    c = http.client.HTTPSConnection(u.hostname, timeout=60, context=ssl.create_default_context())
    c._create_connection = lambda *args, **kw: dial(u.hostname, 443, 60, proxy_for("https", u.hostname), ip)
    directory = state.path("ipas")
    os.makedirs(directory, exist_ok=True)
    progress = app.downloading()
    temp = None
    try:
        check()
        c.request("POST", u.path, json.dumps(payload), headers)
        with c.getresponse() as res:
            if session and res.status in (401, 403):
                disconnect(mid)
            if remember:
                grant = res.getheader("BariStore-Session")
                require(not grant or re.fullmatch("[A-Za-z0-9_-]{32,256}", grant))
            require(res.status == 200, "The provider did not authorize the download.")
            size = int(res.getheader("Content-Length") or 0)
            require(0 < size <= 16 << 30 and not res.getheader("Transfer-Encoding"), "Download failed.")
            h, done = hashlib.sha256(), 0
            with tempfile.NamedTemporaryFile(dir=directory, suffix=".part", delete=False) as f:
                temp = f.name
                while done < size:
                    require(not app.cancelled.is_set() and active(mid)["hash"] == revision, "Cancelled.")
                    chunk = res.read(min(1 << 20, size - done))
                    require(chunk, "Download failed.")
                    f.write(chunk)
                    h.update(chunk)
                    done += len(chunk)
                    progress(done, size)
        require(h.hexdigest() == v["sha256"] and store.whole_zip(temp), "The file changed.")
        with LOCK:
            check()
            if grant:
                write(session_path, dict(token=grant, host=u.hostname, key=identity, expires=time.time()+2592000))
            final = temp[:-5] + ".ipa"
            os.replace(temp, final)
            temp = None
            return final
    finally:
        c.close()
        if temp:
            os.unlink(temp)


def destination(app, req):
    from . import install, web
    from .sign import bundle
    mid = req["id"]
    r = active(mid)
    require(enabled(r, "destination") and req.get("hash") == r["hash"], AGAIN)
    d = r["manifest"]["destination"]
    ids = {bid.casefold() for i in install.installed() for bid in (i.bundle_id, app_id(i))}
    ids.update(i["bundle_id"].casefold() for i in (app.i["device_apps"] or []))
    wanted = {k: {bid.casefold() for bid in d.get(k, [])} for k in ("all", "any", "absent")}
    require(wanted["all"] <= ids and not wanted["absent"] & ids and
            (not wanted["any"] or wanted["any"] & ids), "Install the app that receives it first.")
    share, changed = None, ""
    try:
        if req.get("path"):
            require(not r["manifest"].get("ownAppsOnly"))
            app._received(req["path"])
            file = req["path"]
            require(os.path.isfile(file) and not os.path.islink(file) and file.endswith(".ipa"))
            original, origin = bundle.peek(file).id, ""
            require(matches(r["manifest"], original))
        else:
            source, item = app.selected(req["key"], req["version"], req["offer"])
            require(source and not item.get("account"))
            require(item.get("platform") != "tv", install.FOR_TV)
            original, origin, file = source["bundle_id"], source["key"] if source.get("module") else "", ""
            require(applies(r, original, origin))
        plan = approved(app.modules, req, original, origin)
        if not file:
            item = release_of(plan, item)
            url = address(item["url"])
        if plan:
            file = changed = for_elsewhere(app, plan, file or app.fetch(item))
        if file:
            share = web.Share(file)
            url = share.url()
        require(app.open_app(d["scheme"] + "://install?url=" + urllib.parse.quote(url, safe="")), "Cannot open the app.")
        if share:
            deadline = time.monotonic()+90
            sent = 0
            while not share.done():
                if share.sent() != sent:
                    sent, deadline = share.sent(), time.monotonic()+60
                    app.progress("Sending", sent*100//max(1, share.size))
                require(time.monotonic() < deadline and not app.cancelled.wait(.3), "Sending stopped before the end.")
        return "Sent."
    finally:
        if share:
            share.close()
        if changed and changed != req.get("path"):
            os.remove(changed)


def transfer(app, req):
    """The user chooses a recipient from installed apps. Deliver through
    the paired device's container service, never to a module URL or callback."""
    from . import install
    from .device import services
    from .pairing import flow
    from .sign import p12
    mid, kind, bid = req["id"], req["kind"], req["recipient"]
    r = active(mid)
    m = r["manifest"]
    require(enabled(r, "requests") and not r.get("revoked") and kind in m["requests"])
    entries = {e.bundle_id: e for e in install.installed()}
    target = entries.get(bid)
    require(target and target.cert_serial and req["hash"] == r["hash"], AGAIN)
    description = m["name"] + " (" + mid + ") → " + target.name + " (" + bid + ")"
    password = ""
    scope = []
    if kind == "apps":
        scope = sorted(set(req["scope"]))
        require(scope and set(scope) <= {bid for bid, entry in entries.items() if in_folder(entry, m)})
        description += "\n" + "\n".join(scope)
    session = app.device()
    def recipient():
        matches = [e for e in services.installed_apps(session) if e.get("CFBundleIdentifier") == bid]
        require(len(matches) == 1 and matches[0].get("Path") and matches[0].get("SignerIdentity")
                and matches[0].get("ProfileValidated") is not False, "Cannot verify the receiving app.")
        return digest(json.dumps([matches[0][k] for k in ("Path", "SignerIdentity")]).encode())
    fingerprint = recipient()
    answer = app.ask("choice", {"apps": "Share app names and IDs?", "pairing": "Send the pairing file?",
                               "certificate": "Send the signing key and certificate?"}[kind], description, ["Share", "Cancel"])
    require(answer == "Share", "Cancelled.")
    require(active(mid) == r and not app.cancelled.is_set())
    if kind == "certificate":
        app.work_as(app.account_of(target))
        cert = app.signing_cert(target.cert_serial)
        require(cert.serial == target.cert_serial, "The signing certificate is unavailable.")
        password = install.p12_password()
        data = p12.pkcs12(cert.der, cert.key, password, "BariStore")
        name = "BariStore-Certificate.p12"
    elif kind == "pairing":
        record_data = flow.load_record()
        require(record_data is not None)
        data, name = record_data.remote_only_xml(), "BariStore-Pairing.plist"
    else:
        data = json.dumps([{"id": b, "name": entries[b].name} for b in scope]).encode()
        name = "BariStore-Apps.json"
    require(recipient() == fingerprint and active(mid) == r and not app.cancelled.is_set(), "Cannot verify the receiving app.")
    afc = services.app_container(session, bid, False)
    try:
        afc.write_file("/Documents/" + name, io.BytesIO(data), len(data))
    finally:
        afc.close()
    if password:
        app.ask("choice", "Certificate password", password, ["Done"])
    return "Sent."
