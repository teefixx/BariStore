"""BSM v1. Packages are data, never Python packages or web pages.

A signature binds the entire manifest including its inline assets. No archive
member is extracted. The page gets a revision number on each poll and asks
for the model only when it changes. Scripts never receive this model.
"""
import base64
import hashlib
import http.client
import io
import ipaddress
import json
import os
import re
import socket
import ssl
import threading
import time
import urllib.parse
import zipfile

from . import links, state
from .http import dial, proxy_for
from .log import line as log

LIMIT = 512 << 10
ID = r"[a-z][a-z0-9]*(?:[.-][a-z0-9]+){1,12}"
KEY = r"[a-z][a-z0-9_]{0,31}"
COMMUNITY = "https://raw.githubusercontent.com/barismd/BariStore-Modules/main/catalog.json"
SUPPORT = "https://raw.githubusercontent.com/barismd/BariStore/lists/supporters.json"
FIELDS = {"apiVersion", "id", "name", "author", "version", "updateURL", "icon", "sources", "featured", "news",
          "settings", "runtime", "preferences", "ownAppsOnly", "targets", "installOptions", "processor", "renameChoices", "conflicts", "destination", "folder", "commands", "language", "wasm", "requests"}
OPS = {"rename", "increased_memory", "remove_extensions", "icon"}
FEATURES = {"sources", "featured", "news", "processor", "destination", "folder", "commands", "language", "requests"}
LOCK = threading.RLock()


def require(ok, reason="Invalid module."):
    if not ok:
        raise ValueError(reason)


def label(s, size=80):
    require(isinstance(s, str) and 0 < len(s) <= size and s.strip() and s.isprintable())
    return s


def check_id(s):
    require(re.fullmatch(ID, label(s)) and s != "manager.json")
    return s


def version(s):
    require(re.fullmatch(r"(?:0|[1-9][0-9]{0,7})(?:\.(?:0|[1-9][0-9]{0,7})){2}", label(s)))
    return tuple(map(int, s.split(".")))


def address(s):
    url = links.url(label(s, 2048))
    u = urllib.parse.urlsplit(url)
    require(u.port in (None, 443) and u.hostname and "." in u.hostname and not u.hostname.endswith(".local"))
    return url


def download(url, limit=LIMIT):
    """HTTPS, public addresses only, with DNS pinned for this request, through the proxy too."""
    for _ in range(5):
        u = urllib.parse.urlsplit(address(url))
        ips = socket.getaddrinfo(u.hostname, 443, type=socket.SOCK_STREAM)
        require(ips and all(ipaddress.ip_address(a[4][0]).is_global for a in ips))
        c = http.client.HTTPSConnection(u.hostname, timeout=10, context=ssl.create_default_context())
        c._create_connection = lambda *args, **kw: dial(u.hostname, 443, 10, proxy_for("https", u.hostname), ips[0][4][0])
        try:
            c.request("GET", urllib.parse.urlunsplit(("", "", u.path or "/", u.query, "")),
                      headers={"User-Agent": "BariStore", "Accept-Encoding": "identity"})
            res = c.getresponse()
            if res.status in (301, 302, 303, 307, 308):
                url = urllib.parse.urljoin(url, res.getheader("Location") or "")
                continue
            require(res.status == 200, "Download failed.")
            data = res.read(limit + 1)
            require(len(data) <= limit)
            return data
        finally:
            c.close()
    raise ValueError("Too many redirects.")


def unique(items):
    out = dict(items)
    require(len(out) == len(items))
    return out


MEMORY = "com.apple.developer.kernel.increased-memory-limit"


def targets(obj):
    if "targets" in obj:
        values = obj["targets"]
        require(isinstance(values, list) and 0 < len(values) <= 64)
        for v in values:
            links.identifier(label(v, 180))


# Developer programs propose data. Only the host edits the package or signs it.
EFFECTS = {"resources", "info", "entitlements"}
OUTPUTS = OPS | EFFECTS | {"build"}
PROFILE_FLAGS = {"com.apple.developer.kernel.extended-virtual-addressing", "com.apple.developer.game-center",
                 "com.apple.developer.networking.wifi-info", "com.apple.developer.networking.multicast"}


def validate_effect(k, value):
    require(isinstance(value, dict) and 0 < len(value) <= 16)
    if k == "info":
        for key, v in value.items():
            if key == "UIUserInterfaceStyle":
                require(v in ("Light", "Dark", "Automatic"))
            else:
                require(key in ("UIFileSharingEnabled", "LSSupportsOpeningDocumentsInPlace",
                                "UIRequiresFullScreen", "UIStatusBarHidden", "UISupportsDocumentBrowser")
                        and type(v) is bool)
    elif k == "resources":
        require(sum(len(v.encode()) for v in value.values() if isinstance(v, str)) <= 32768)
        for name, text in value.items():
            require(re.fullmatch(r"(?:[A-Za-z0-9_-]{1,32}\.lproj/)?[A-Za-z0-9_-]{1,64}\.(?:txt|json|csv|strings)", name)
                    and not name.lower().endswith("infoplist.strings") and isinstance(text, str) and "\0" not in text)
            if name.endswith(".json"):
                json.loads(text, object_pairs_hook=unique)
        require(len(set(x.casefold() for x in value)) == len(value))
    else:
        require(k == "entitlements" and value.keys() <= PROFILE_FLAGS and all(type(v) is bool for v in value.values()))


def patch_options(m, changes):
    """Resolve only signing operations the host knows how to verify."""
    require(isinstance(changes, dict) and changes)
    result = dict(changes)
    if "entitlements" in result:
        ent = result.pop("entitlements")
        require(isinstance(ent, dict) and ent)
        ent = dict(ent)
        if MEMORY in ent:
            require(ent.pop(MEMORY) is True and "increased_memory" not in result)
            result["increased_memory"] = True
        if ent:
            result["entitlements"] = ent
    for k, v in result.items():
        if k == "build":
            require(m.get("ownAppsOnly") and label(v, 40))
            continue
        if k in EFFECTS:
            validate_effect(k, v)
            continue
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
    require(isinstance(options, list) and len(options) <= 16)
    for opt in options:
        require(isinstance(opt, dict) and set(opt) <= {"id", "title", "default", "choices", "changes", "targets"})
        key = label(opt.get("id"))
        require(re.fullmatch(KEY, key) and key not in ("constructor", "prototype") and all(c["id"] != key for c in result))
        targets(opt)
        choices = []
        if "changes" in opt:
            require("choices" not in opt)
            changes = opt["changes"]
            if changes == {} and m.get("runtime", {}).get("outputs"):
                choices.append(dict(label="", changes={}))
            else:
                choices.append(dict(label="", changes=patch_options(m, changes)))
        else:
            rows = opt.get("choices")
            require(isinstance(rows, list) and 2 <= len(rows) <= 12)
            for row in rows:
                require(isinstance(row, dict) and set(row) == {"label", "changes"})
                choices.append(dict(label=label(row["label"]), changes=patch_options(m, row["changes"])))
        default = opt.get("default", 0)
        if type(default) is bool and len(choices) == 1:
            default = int(default)
        require(type(default) is int and 0 <= default <= len(choices))
        result.append(dict(id=key, title=label(opt.get("title")), choices=choices, default=default, targets=opt.get("targets")))
    return result


def matches(obj, original):
    return not obj.get("targets") or original in obj["targets"]


def applies(record, original, origin):
    manifest = record["manifest"]
    if not matches(manifest, original):
        return False
    if not manifest.get("ownAppsOnly"):
        return True
    return enabled(record, "featured") and any(
        a["key"] == origin and a["bundle_id"] == original for a in offers(manifest))


def folder_matches(entry, ids):
    return (entry.ipa_id or entry.original_id or entry.bundle_id) in ids


def validate(m):
    require(isinstance(m, dict) and not set(m) - FIELDS and type(m.get("apiVersion")) is int and m["apiVersion"] == 1)
    check_id(m.get("id"))
    label(m.get("name"))
    label(m.get("author"))
    version(m.get("version"))
    if "updateURL" in m:
        address(m["updateURL"])
    for key in ("sources", "featured", "folder", "news", "conflicts", "requests"):
        items = m.get(key, [])
        require(isinstance(items, list) and len(items) <= (100 if key == "sources" else 24))
        for item in items:
            if key == "sources":
                address(item)
            elif key == "news":
                require(isinstance(item, dict) and set(item) == {"title", "body"})
                label(item["title"])
                label(item["body"], 1500)
            elif key == "conflicts":
                check_id(item)
            elif key == "requests":
                require(item in ("pairing", "certificate", "apps"))
            elif isinstance(item, dict) and key == "featured":
                require({"name", "ipa"} <= set(item) <= {"name", "ipa", "category", "bundleID", "version", "account", "sha256", "builds"})
                if "builds" in item:
                    builds = item["builds"]
                    require("bundleID" in item and isinstance(builds, list) and 1 <= len(builds) <= 12)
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
                if "category" in item:
                    label(item["category"], 32)
                if "version" in item:
                    label(item["version"], 32)
                label(item["name"])
                address(item["ipa"])
            else:
                links.identifier(label(item, 180))
    if "icon" in m:
        raw = base64.b64decode(m["icon"], validate=True)
        require(len(raw) <= 65536 and raw.startswith(b"\x89PNG\r\n\x1a\n") and
                all(0 < int.from_bytes(raw[i:i+4], "big") <= 1024 for i in (16, 20)))
    if "destination" in m:
        d = m["destination"]
        require(isinstance(d, dict) and set(d) <= {"mode", "scheme", "all", "any", "absent"})
        require(d.get("mode") in ("to", "with"))
        scheme = label(d.get("scheme"))
        require(re.fullmatch("[a-z][a-z0-9.-]{1,47}", scheme) and not scheme.startswith(
            ("ashell", "file", "http", "javascript", "data", "shortcuts", "baristore", "x-apple", "itms")))
        for k in ("all", "any", "absent"):
            require(isinstance(d.get(k, []), list) and len(d.get(k, [])) <= 12)
            for bid in d.get(k, []):
                links.identifier(label(bid, 180))
    for k in ("processor", "settings", "commands"):
        require(isinstance(m.get(k, {}), dict) and len(m.get(k, {})) <= 20)
    require(m.get("processor", {}).keys() <= OPS)
    if "renameChoices" in m:
        choices = m["renameChoices"]
        require(isinstance(choices, list) and 1 <= len(choices) <= 12 and m.get("processor", {}).get("rename") in choices)
        for text in choices:
            label(text)
    ids = [entry["bundleID"] for entry in m.get("featured", []) if isinstance(entry, dict) and "bundleID" in entry]
    require(len(set(ids)) == len(ids))
    require(type(m.get("ownAppsOnly", False)) is bool and (not m.get("ownAppsOnly") or ids))
    options = controls(m)
    for k, v in m.get("settings", {}).items():
        require((k in FEATURES and k in m or k == "processor" and options or k in m.get("processor", {})) and type(v) is bool)
    for k, v in m.get("commands", {}).items():
        require(k not in ("constructor", "prototype") and re.fullmatch(KEY, k) and v in ("settings", "sources", "featured", "folder", "news", "requests", "run"))
        require(v == "settings" or v in m or v == "run" and "runtime" in m)
    if "language" in m:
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
        prefs = m["preferences"]
        require("runtime" in m and isinstance(prefs, dict) and 1 <= len(prefs) <= 16)
        for key, pref in prefs.items():
            require(re.fullmatch(KEY, key) and key not in ("constructor", "prototype") and
                    isinstance(pref, dict) and set(pref) == {"title", "default"})
            label(pref["title"])
            require(type(pref["default"]) is bool)
    if "runtime" in m:
        runtime = m["runtime"]
        require(isinstance(runtime, dict) and set(runtime) == {"abi", "outputs"} and "wasm" in m)
        require(runtime["abi"] == "json-1" and isinstance(runtime["outputs"], list)
                and len(runtime["outputs"]) <= len(OUTPUTS) and set(runtime["outputs"]) <= OUTPUTS)
        require(options and runtime["outputs"] or "run" in m.get("commands", {}).values())
    if "wasm" in m:
        raw = base64.b64decode(m["wasm"], validate=True)
        require((options or m.get("runtime")) and len(raw) <= (131072 if m.get("runtime") else 32768) and raw.startswith(b"\0asm\1\0\0\0"))
        # The JSON ABI can have one bounded, non-shared memory. No imports or start section.
        def number(pos):
            n = 0
            for shift in range(0, 35, 7):
                require(pos < len(raw))
                octet = raw[pos]
                pos += 1
                n |= (octet & 127) << shift
                if octet < 128:
                    return n, pos
            raise ValueError("Invalid program.")
        memory = False
        p = 8
        while p < len(raw):
            kind = raw[p]
            require(kind in (1, 3, 7, 10) or "runtime" in m and kind in (0, 5, 6, 11, 12))
            size, p = number(p + 1)
            if kind == 5:
                require(not memory and raw[p:p+2] == bytes([1, 1]))
                initial, pos = number(p + 2)
                maximum, end = number(pos)
                require(end == p + size and 1 <= initial <= maximum <= 16)
                memory = True
            p += size
        require(p == len(raw) and memory == ("runtime" in m))
    return m


def unpack(data):
    require(len(data) <= LIMIT)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        require(sorted(names) in (["module.json"], ["module.json", "signature.json"]))
        require(all(i.file_size <= LIMIT and i.compress_type in (0, 8) for i in z.infolist()))
        raw = z.read("module.json")
        key = ""
        if "signature.json" in names:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
            sig = json.loads(z.read("signature.json"), object_pairs_hook=unique)
            public = base64.b64decode(sig["key"], validate=True)
            Ed25519PublicKey.from_public_bytes(public).verify(base64.b64decode(sig["signature"], validate=True), raw)
            key = hashlib.sha256(public).hexdigest()
        return validate(json.loads(raw.decode(), object_pairs_hook=unique)), key


def path(*parts):
    return state.path(os.path.join("modules", *parts))


def config():
    return dict(state.read_json(path("manager.json")) or {"enabled": True, "repos": []})


def write(target, value):
    state.write_private(target, json.dumps(value, ensure_ascii=False))


def record(mid):
    file = path(check_id(mid), "module.json")
    require(not os.path.islink(path(mid)) and not os.path.islink(file))
    r = state.read_json(file)
    if r is not None:
        require(isinstance(r, dict) and isinstance(r.get("manifest"), dict) and
                r["manifest"].get("id") == mid and isinstance(r.get("settings"), dict) and
                type(r.get("enabled")) is bool and isinstance(r.get("key"), str) and isinstance(r.get("hash"), str))
        validate(r["manifest"])
    return r


def listed():
    try:
        names = sorted(os.listdir(path()))
    except FileNotFoundError:
        return []
    result = []
    for mid in names:
        if mid == "manager.json" or not re.fullmatch(ID, mid):
            continue
        try:
            r = record(mid)
        except (TypeError, KeyError, ValueError, RecursionError, OSError, links.LinkError):
            continue
        if r:
            result.append(r)
    return result


def enabled(r, key):
    return key in r["manifest"] and r["settings"].get(key, True)


def active(mid):
    r = record(mid)
    require(config()["enabled"] and r and r["enabled"], "Module disabled.")
    return r


def safe_mode():
    with LOCK:
        write(path("manager.json"), dict(config(), enabled=False, safe=True))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def inspect(data, old=None):
    try:
        m, key = unpack(data)
        require(key or not any(isinstance(x, dict) and x.get("account") for x in m.get("featured", [])))
        require(key or ("build" not in m.get("runtime", {}).get("outputs", []) and not any(
            "build" in choice["changes"] for field in controls(m) for choice in field["choices"])))
    except Exception:
        raise ValueError("Invalid module or signature.") from None
    if old:
        prev = old["manifest"]
        require(m["id"] == prev["id"] and version(m["version"]) > version(prev["version"]), "Not a newer version.")
        require(key == old["key"], "The signing key changed.")
    settings = {k:v for k,v in m.get("settings", {}).items() if k in FEATURES and k != "requests"}
    preferences = {k: (old or {}).get("preferences", {}).get(k, v["default"])
                   for k, v in m.get("preferences", {}).items()}
    return {"manifest": m, "key": key, "hash": digest(data), "settings": settings, "preferences": preferences,
            "revoked": m.get("settings", {}).get("requests") is False, "enabled": True}


def offers(m):
    """Module offers share BariStore's version picker and download checks, never its source files."""
    result = []
    for item in m.get("featured", []):
        if not isinstance(item, dict) or not item.get("bundleID"):
            continue
        bid = item["bundleID"]
        key = "module:" + m["id"] + ":" + bid
        v = dict(source_url="module:" + m["id"], source=m["name"], app_name=item["name"],
                 version=item.get("version",""), channel="", date="", size=0, url=item["ipa"], sha256=item.get("sha256", ""))
        from . import store
        if item.get("account"):
            v.update(account=True, sha256=item["sha256"])
        versions = [v] + [dict(v, channel=x["label"], url=x["ipa"], sha256=x["sha256"])
                          for x in item.get("builds", [])]
        for release in versions:
            release["offer"] = store.offer_id(key, release)
        result.append(dict(key=key, bundle_id=bid, name=item["name"], category=item.get("category", "other"),
                           developer=m["author"], icon="", module=m["id"], versions=versions))
    return result


def offered(key):
    parts = key.split(":")
    require(len(parts) == 3 and parts[0] == "module")
    r = active(parts[1])
    require(enabled(r, "featured"))
    return next((a for a in offers(r["manifest"]) if a["key"] == key), None)


def public(r):
    return {**r, "offers": offers(r["manifest"]), "controls": controls(r["manifest"]), "manifest": {k: v for k, v in r["manifest"].items() if k != "wasm"},
            "sandbox": "wasm" in r["manifest"]}


def model():
    with LOCK:
        items = [public(r) for r in listed()]
        return {**config(), "items": items}


def catalogue(url):
    data = json.loads(download(url))
    require(data.get("schema") == 1 and isinstance(data.get("modules"), list) and len(data["modules"]) <= 100)
    result = []
    for x in data["modules"]:
        require(re.fullmatch("[0-9a-f]{64}", x["sha256"]))
        result.append(dict(id=check_id(x["id"]), name=label(x["name"]), url=address(x["url"]), sha256=x["sha256"]))
    return result


def supporters():
    try:
        data = json.loads(download(SUPPORT, 8192))
        require(data["schema"] == 1)
        out = {k: [label(n) for n in data[k][:10]] for k in ("month", "all")}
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

    def change(self):
        self.rev = os.urandom(8).hex()

    def preview(self, data, mid="", expected=""):
        with LOCK:
            require(not expected or digest(data) == expected, "The file changed.")
            candidate = inspect(data)
            ident = candidate["manifest"]["id"]
            require(not mid or ident == mid)
            old = record(ident)
            if old:
                candidate = inspect(data, old)
            token = os.urandom(16).hex()
            self.pending = {k: v for k, v in list(self.pending.items())[-3:] if v[0] > time.monotonic()}
            self.pending[token] = (time.monotonic()+600, candidate, old)
            return {"preview": public(candidate), "token": token, "update": bool(old)}

    def commit(self, token):
        until, new, old = self.pending.pop(token, (0, None, None))
        require(until > time.monotonic(), "Review the module again.")
        mid = new["manifest"]["id"]
        require(record(mid) == old and not os.path.islink(path(mid)))
        require(old or len(listed()) < 64)
        if old:
            new["enabled"] = old["enabled"]
            new["revoked"] = old.get("revoked", False)
            for k in new["settings"]:
                if k in old["settings"]:
                    new["settings"][k] = old["settings"][k]
        write(path(mid, "module.json"), new)
        self.updates.pop(mid, None)
        self.change()

    def check(self):
        from concurrent.futures import ThreadPoolExecutor
        def fetch(r):
            m = r["manifest"]
            if not (r["enabled"] and m.get("updateURL")):
                return
            try:
                data = download(m["updateURL"])
                new = inspect(data, r)
                def changed(manifest):
                    # Already-approved news text may change. New features,
                    # program bytes, endpoints and identity always need review.
                    return {k: (True if k == "news" else v) for k, v in manifest.items() if k != "version"}
                return m["id"], {"version": new["manifest"]["version"], "hash": new["hash"],
                                 "old": r["hash"], "auto": bool(r["key"] and changed(m) == changed(new["manifest"]))}
            except Exception:
                return
        with ThreadPoolExecutor(3) as pool:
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
        data = download(old["manifest"]["updateURL"])
        with LOCK:
            require(active(mid) == old)
            result = self.preview(data, mid, item["hash"])
            self.commit(result["token"])

    def request(self, app, req):
        op, mid = req.get("op"), req.get("id", "")
        if op == "supporters":
            return {"list": supporters()}
        if op == "preview":
            data = base64.b64decode(req["data"], validate=True) if "data" in req else download(req["url"])
            return self.preview(data, mid, req.get("hash"))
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
                    require(len(c["repos"]) < 20)
                    c["repos"].append(url)
                write(path("manager.json"), c)
            else:
                r = record(mid)
                require(r)
                if op == "remove":
                    state.remove_tree(path(mid))
                    if c.get("language") == mid:
                        write(path("manager.json"), dict(c, language=""))
                    require(not os.path.exists(path(mid)))
                    self.updates.pop(mid, None)
                    self.pending.clear()
                elif op == "toggle":
                    require(type(val) is bool)
                    write(path(mid, "module.json"), dict(r, enabled=val))
                elif op == "disconnect":
                    disconnect(mid)
                elif op == "preference":
                    k = req["key"]
                    require(k in r.get("preferences", {}) and type(val) is bool)
                    write(path(mid, "module.json"), dict(r, preferences={**r["preferences"], k: val}))
                elif op == "setting":
                    k = req["key"]
                    require(k in r["settings"] and type(val) is bool)
                    write(path(mid, "module.json"), dict(r, settings={**r["settings"], k: val}))
                elif op == "revoke":
                    require(r["manifest"].get("requests") and type(val) is bool)
                    write(path(mid, "module.json"), dict(r, revoked=val))
                elif op == "program":
                    active(mid)
                    require((r["settings"].get("processor", True) and controls(r["manifest"])) or
                            (enabled(r, "commands") and "runtime" in r["manifest"]))
                    return {"program": r["manifest"]["wasm"]}
                elif op == "plan":
                    return {"plan": self.plan(req["selected"], req["original"], req.get("origin", ""))}
                else:
                    raise ValueError("Unknown module operation.")
            if op != "model":
                self.change()
            return {"model": model(), "rev": self.rev, "updates": dict(self.updates)}

    def plan(self, selected, original, origin=""):
        links.identifier(label(original, 180))
        require(isinstance(selected, list) and 0 < len(selected) <= 64 and len(json.dumps(selected)) <= 160000)
        ids = [row["id"] for row in selected]
        require(len(set(ids)) == len(ids))
        changes, owners = {}, {}
        for row in selected:
            mid, values = row["id"], row["values"]
            r = active(mid)
            m = r["manifest"]
            require(applies(r, original, origin) and r["settings"].get("processor", True))
            require(not set(ids).intersection(m.get("conflicts", [])), "These modules cannot run together.")
            fields = {c["id"]: c for c in controls(m) if matches(c, original)}
            require(isinstance(values, dict) and values and values.keys() <= fields.keys())
            if "runtime" in m:
                output = row.get("output", {})
                require(isinstance(output, dict) and output.keys() <= set(m["runtime"]["outputs"]))
                require(output or any(fields[k]["choices"][v-1]["changes"] for k,v in values.items()
                                      if type(v) is int and 0 < v <= len(fields[k]["choices"])))
                require(len(json.dumps(output).encode()) <= 65536)
                for k, v in (patch_options(m, output) if output else {}).items():
                    require(k not in changes, "These modules change the same option.")
                    changes[k], owners[k] = v, mid
            else:
                require("output" not in row)
            for key, index in values.items():
                variants = fields[key]["choices"]
                require(type(index) is int and 0 < index <= len(variants))
                for k, v in variants[index-1]["changes"].items():
                    require(k not in changes, "These modules change the same option.")
                    changes[k], owners[k] = v, mid
        if "build" in changes:
            release = build_offer(origin, owners["build"], changes["build"])
            changes["build"] = dict(label=release["channel"], host=urllib.parse.urlsplit(release["url"]).hostname,
                                    sha256=release["sha256"], offer=release["offer"])
        require(changes and len(json.dumps(changes)) <= 160000, "Module stopped.")
        return {"changes": changes, "owners": owners, "rev": self.rev, "origin": origin, "original": original, "selected": selected}


def build_offer(origin, owner, name):
    require(origin.startswith("module:" + owner + ":"))
    app = offered(origin)
    require(app and active(owner)["key"] and active(owner)["manifest"].get("ownAppsOnly"))
    release = next((v for v in app["versions"] if v["channel"] == name), None)
    require(release and release["sha256"], "This version is no longer offered.")
    return release


def selected_build(manager, req, entry, version):
    """Recompute the provider selection before any network request, then again before signing."""
    if not req or not req.get("processors"):
        return version
    with LOCK:
        plan = manager.plan(req["processors"], entry["bundle_id"], entry["key"] if entry.get("module") else "")
        require(plan == req.get("approval"), "Review the module changes again.")
        build = plan["changes"].get("build")
        if not build:
            return version
        release = build_offer(entry["key"], plan["owners"]["build"], build["label"])
        require(release["offer"] == build["offer"])
        return dict(release)


def approved_options(manager, req, opts, original, origin=""):
    """Bind the approved patch to the actual IPA before signing changes its ID."""
    if not req or not req.get("processors"):
        return opts
    from . import icons
    with LOCK:
        plan = manager.plan(req["processors"], original, origin)
        require(req.get("approval") == plan, "Review the module changes again.")
        for k, v in plan["changes"].items():
            if k == "icon":
                r = active(plan["owners"][k])
                v = icons.save_custom_icon(base64.b64decode(r["manifest"]["icon"]))
            if k == "build":
                continue
            if k in EFFECTS:
                mid = plan["owners"][k]
                record_data = dict(field=k, value=v, original=original, origin=origin, package=active(mid)["hash"])
                token = digest(json.dumps(record_data, sort_keys=True).encode())
                write(path(mid, "approved", token + ".json"), record_data)
                opts.effects[k] = [mid, token]
            else:
                setattr(opts, k, v)
    return opts


def effects(opts, original):
    """Reload reviewed data, never a program, when refreshing. Missing/disabled modules contribute nothing."""
    result = {}
    with LOCK:
        if not config()["enabled"]:
            return result
        for k, ref in opts.effects.items():
            require(k in EFFECTS and isinstance(ref, list) and len(ref) == 2)
            mid, token = ref
            require(re.fullmatch("[a-f0-9]{64}", token))
            r = record(mid)
            if not r or not r["enabled"] or not r["settings"].get("processor", True):
                continue
            data = state.read_json(path(mid, "approved", token + ".json"))
            if not data or data["package"] != r["hash"]:
                continue
            require(digest(json.dumps(data, sort_keys=True).encode()) == token and data["field"] == k
                    and data["original"] == original and applies(r, original, data["origin"]))
            validate_effect(k, data["value"])
            result[k] = data["value"]
    return result


def apply_resources(ipa, main, opts):
    patches = effects(opts, main.id)
    if "info" in patches:
        main.info = {**main.info, **patches["info"]}
        ipa.write_info(main.dir, main.info)
    if not patches.get("resources"):
        return
    paths = {p.casefold(): p for p in ipa.files}
    for name, text in patches.get("resources", {}).items():
        target = main.dir + "/" + name
        require(paths.get(target.casefold(), target) == target and name.casefold() != main.executable.casefold())
        if "/" in name:
            require(target.rsplit("/", 1)[0].casefold() not in paths)
        old = ipa.files.get(target)
        require(not old or not (old.symlink or old.mode & 0o111 or old.streamed))
        ipa.put(target, text.encode())


def profile_effects(opts, original, entitlements):
    if opts.effects:
        for key, enabled_flag in effects(opts, original).get("entitlements", {}).items():
            if enabled_flag:
                require(entitlements.get(key) is True, "Signing profile does not grant " + key)
            else:
                entitlements.pop(key, None)


def disconnect(mid):
    try:
        os.unlink(path(check_id(mid), "provider.json"))
    except FileNotFoundError:
        pass


def private_download(app, key, v):
    """Authorize one signed catalog release in the browser. Never receive account credentials."""
    import tempfile
    from . import store
    revision = app.modules.rev
    mid = key.split(":")[1]
    def check():
        require(not app.cancelled.is_set() and app.modules.rev == revision and
                v in (offered(key) or {}).get("versions", []) and active(mid)["key"], "Review the module changes again.")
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
    ips = socket.getaddrinfo(u.hostname, 443, type=socket.SOCK_STREAM)
    require(ips and all(ipaddress.ip_address(a[4][0]).is_global and not ipaddress.ip_address(a[4][0]).is_multicast for a in ips))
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
    c._create_connection = lambda *args, **kw: dial(u.hostname, 443, 60, proxy_for("https", u.hostname), ips[0][4][0])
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
            require(0 < size <= 16 << 30 and not res.getheader("Transfer-Encoding"), "Invalid download size.")
            h, done = hashlib.sha256(), 0
            with tempfile.NamedTemporaryFile(dir=directory, suffix=".part", delete=False) as f:
                temp = f.name
                while done < size:
                    require(not app.cancelled.is_set() and revision == app.modules.rev, "Cancelled.")
                    chunk = res.read(min(1 << 20, size - done))
                    require(chunk, "Incomplete download.")
                    f.write(chunk)
                    h.update(chunk)
                    done += len(chunk)
                    progress(done, size)
        require(h.hexdigest() == v["sha256"] and store.whole_zip(temp), "Invalid provider download.")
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
    mid = req["id"]
    r = active(mid)
    require(enabled(r, "destination") and req.get("rev") == app.modules.rev)
    d = r["manifest"]["destination"]
    ids = {bid for i in install.installed() for bid in (i.bundle_id, i.ipa_id or i.original_id)}
    ids.update(i["bundle_id"] for i in (app.i["device_apps"] or []))
    require(set(d.get("all", [])) <= ids and not set(d.get("absent", [])) & ids and
            (not d.get("any") or set(d["any"]) & ids))
    share = None
    try:
        if req.get("path"):
            require(not r["manifest"].get("ownAppsOnly"))
            app._received(req["path"])
            require(os.path.isfile(req["path"]) and not os.path.islink(req["path"]) and req["path"].endswith(".ipa"))
            if m_targets := r["manifest"].get("targets"):
                from .sign import bundle
                require(bundle.peek(req["path"]).id in m_targets)
            share = web.Share(req["path"])
            url = share.url()
        else:
            source, item = app.selected(req["key"], req["version"], req["offer"])
            require(applies(r, (source or {}).get("bundle_id"), source["key"] if source and source.get("module") else ""))
            require(not item.get("account"))
            url = address(item["url"])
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
    require(target and target.cert_serial and req["rev"] == app.modules.rev)
    description = m["name"] + " (" + mid + ") → " + target.name + " (" + bid + ")"
    password = ""
    scope = []
    if kind == "apps":
        scope = sorted(set(req["scope"]))
        require(scope and set(scope) <= {bid for bid, entry in entries.items() if folder_matches(entry, m.get("folder", []))})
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
    require(recipient() == fingerprint and active(mid) == r and req["rev"] == app.modules.rev and not app.cancelled.is_set(), "Cannot verify the receiving app.")
    afc = services.app_container(session, bid, False)
    try:
        afc.write_file("/Documents/" + name, io.BytesIO(data), len(data))
    finally:
        afc.close()
    if password:
        app.ask("choice", "Certificate password", password, ["Done"])
    return "Sent."
