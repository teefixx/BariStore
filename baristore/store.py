"""The catalog: BariStore's own AltSource (OWN: AltStore, SideStore,
LiveContainer and its copies, and the apps that have no source of their
own, stable and nightly) first, then every app from the user's AltSources.
An app offered by several sources keeps one entry with one version per
source, so the user picks where it comes from. What BariStore's source
recommends (its `featuredApps`) leads Featured.

Shapes (as the page reads them): a source {url, name, error, identifier,
also, own (BariStore's: listed first)}; a version {source,
source_url, channel, version, date, url, size, sha256, min_os, notes,
warning, copy, app_name (when its source names the app otherwise)}; an app
{key, bundle_id, name, developer, subtitle, description, icon, tint,
category, recommended, screenshots, versions}; a news item as parse_news
gives it."""

import hashlib
import json
import os
import collections
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import REPOSITORY, VERSION, http, state
from .log import line as log

# BariStore's own AltSource (owner, 1.4.3: GitHub's API refused the store at
# times, HTTP 403 past its rate limit): the altsource branch's apps.json,
# made every hour by .github/workflows/altsource.yml from each project's
# GitHub releases, so no store asks GitHub's API. A default source, listed
# first, removed as any other (owner, 1.4.3).
OWN = "https://raw.githubusercontent.com/%s/altsource/apps.json" % REPOSITORY


def is_own(url):
    """Whether a version or an installed app came from BariStore's source: its
    address, or one of 1.4.2's picks, whose versions named their project's
    GitHub releases."""
    return url == OWN or url.startswith("https://github.com/") and url.endswith("/releases")


# Open-source, widely used AltSources, each the project's own: preloaded on
# first run, and offered again under Sources › Suggested once removed.
DEFAULT_SOURCES = [
    (OWN, "BariStore"),
    ("https://community-apps.sidestore.io/sidecommunity.json", "SideStore Community"),
    ("https://stikdebug.xyz/index.json", "StikDebug"),
    ("https://alt.getutm.app", "UTM"),
    ("https://provenance-emu.com/apps.json", "Provenance"),
    ("https://raw.githubusercontent.com/Aidoku/Aidoku/altstore/apps.json", "Aidoku"),
    ("https://xitrix.github.io/iTorrent/AltStore.json", "iTorrent"),
    ("https://raw.githubusercontent.com/chachillie/Flycast-iOS/main/flycast-ios.json", "Flycast"),
    # Husk, AetherPS4, Utsuro, Henge… (the source Leviidev's README names).
    ("https://raw.githubusercontent.com/Leviidev/Husk/main/altsource.json", "Leviidev"),
    # 1.3.4 (owner): the addresses their READMEs and site give.
    ("https://ios.armsx2.net/apps.json", "ARMSX2"),
    ("https://raw.githubusercontent.com/NuvioMedia/NuvioMobile/cmp-rewrite/store.json", "Nuvio"),
    ("https://github.com/luqmanfadlli/NuvioMobile-Enhanced/raw/refs/heads/enhanced/store.json", "Nuvio Enhanced"),
    # 1.4.3 (owner): new and talked about, each with a source of its own.
    ("https://raw.githubusercontent.com/imxieyi/Kernarium/main/sideload/source.json", "Andarium"),
    ("https://raw.githubusercontent.com/fspecii/LinPad/main/release/source.json", "LinPad"),
]

# Defaults that were no project's own source (owner, 1.4.3), taken out of the
# lists they joined: BariStore's source has their apps. Stremio's own source
# is for AltStore PAL (Apple's encrypted packages); BariStore's points at
# Stremio's own IPA on dl.strem.io, as this one did.
RETIRED = ["https://gorlev.github.io/stremio-altstore/stremio-ios.json"]


def source(url, name, identifier="", also=(), off=False, n=0, icon=""):
    """A source as listed: `off` a disabled one (kept, not read, its apps not
    shown), `n` the order it was added in (the catalog's: a drag changes
    only the order shown), `icon` the picture it names for itself."""
    s = {"url": url, "name": name, "error": "", "identifier": identifier, "also": list(also), "off": off, "n": n,
         "icon": icon}
    if address(url) == address(OWN):
        s["own"] = True
    return s


def address(url):
    """A source's address as compared: the same file under another spelling
    (http or https, www., a trailing slash, the letters of a host or of a
    GitHub owner and repository, GitHub's raw, blob and refs/heads forms of
    one file) is the same source."""
    u = url.strip()
    scheme, sep, rest = u.partition("://")
    if not sep:
        rest = u
    host, _, path = rest.partition("/")
    host = host.lower().removeprefix("www.")
    path, _, query = path.partition("?")
    parts = [p for p in path.split("/") if p]
    if host == "github.com" and len(parts) > 3 and parts[2] in ("raw", "blob"):
        host, parts = "raw.githubusercontent.com", parts[:2] + parts[3:]
        query = "" if query == "raw=true" else query
    if host == "raw.githubusercontent.com" and len(parts) > 2:
        parts[:2] = [parts[0].lower(), parts[1].lower()]
        if parts[2:4] == ["refs", "heads"]:
            del parts[2:4]
    return host + "/" + "/".join(parts) + ("?" + query if query else "")


def listed_as(listed, url):
    """The source of `listed` that `url` is (its address, or one found to be
    the same source: `also`), or None."""
    a = address(url)
    return next((s for s in listed if a == address(s["url"]) or any(a == address(u) for u in s["also"])), None)


# The list is changed in one place (`change`, under this lock), and a refresh
# writes into the list as it is when it ends: before, a refresh saved the
# list it read at its start, so a source added meanwhile went and one removed
# came back (M1).
_lock = threading.RLock()
_epoch = 0
_replaced = {}     # refresh results belong to a particular addition, not just its URL
_errors = {}        # why each source could not be read at its last try (not saved: owner, 1.1.0)
_offline = [False]  # every source's address could not be found at the last refresh (offline)
_gen = [0]          # the list's changes, counted: what was built from an older list is not shown over a newer

# A catalog as built: from the list as it was at its `gen`.
Built = collections.namedtuple("Built", "catalog news listed gen")


def sources():
    """The user's sources, in the order shown. A default source added in a
    later version joins an existing list once (`defaults-seen` records which
    were offered), so one the user removed stays removed (BariStore's too);
    one the list has under another address does not join. A retired default
    leaves a list it joined, once. What it cannot read it leaves out (M11)."""
    with _lock:
        raw = state.read_json(state.path("sources.json"))
        if not isinstance(raw, list):
            return [dict(source(u, nm, n=k), error=_errors.get(u, "")) for k, (u, nm) in enumerate(DEFAULT_SOURCES)]
        listed, have = [], set()
        # A list from before 1.5.0 had BariStore's source shown first wherever it was.
        old = not any(isinstance(d, dict) and "n" in d for d in raw)
        if old:
            raw = sorted(raw, key=lambda d: not (isinstance(d, dict) and address(str(d.get("url"))) == address(OWN)))
        for k, d in enumerate(raw):
            if not (isinstance(d, dict) and isinstance(d.get("url"), str)
                    and d["url"].startswith(("https://", "http://"))) or address(d["url"]) in have:
                continue
            n = d.get("n")
            s = source(d["url"], _text(d, "name") or default_name(d["url"]) or _host(d["url"]),
                       _text(d, "identifier"), [u for u in _list(d, "also") if isinstance(u, str)],
                       d.get("off") is True, n if isinstance(n, int) and not isinstance(n, bool) else k,
                       _https(_text(d, "icon")))
            listed.append(s)
            have.update(address(u) for u in [s["url"]] + s["also"])
        legacy = next((x for x in listed if x["url"] == OLD_APPNEST), None)
        if legacy:
            if any(x["url"] == APPNEST_SOURCE for x in listed):
                listed.remove(legacy)
            else:
                legacy.update(url=APPNEST_SOURCE, name="AppNest Nightly", identifier="", also=[])
            save_sources(listed)
        seen = state.read_text("defaults-seen").splitlines()
        new = [(u, nm) for u, nm in DEFAULT_SOURCES if u not in seen]
        retired = [address(u) for u in RETIRED if u in seen]
        if new or retired:
            listed = [x for x in listed if address(x["url"]) not in retired]
            for u, nm in new:
                if listed_as(listed, u) is None:
                    put(listed, source(u, nm, n=_next_n(listed)))
            try:
                save_sources(listed)
            except SourceError as e:
                # A read-only home should not prevent startup. Mutations still report failure.
                log("store: %s" % e)
        for x in listed:
            x["error"] = _errors.get(x["url"], "")
        return listed


def _host(url):
    return url.split("://", 1)[-1].split("/", 1)[0]


def _next_n(listed):
    return max([x["n"] for x in listed] + [-1]) + 1


def put(listed, s):
    """`s` joins `listed`: at its end, BariStore's own at its top (1.4.3)."""
    if s.get("own"):
        listed.insert(0, s)
    else:
        listed.append(s)


def change(fn):
    """`fn(list)` changes the user's list in place, the one way it changes;
    its answer."""
    with _lock:
        listed = sources()
        out = fn(listed)
        save_sources(listed)
        _gen[0] += 1
        return out


def current():
    """The list as it is now, with its errors, and its `gen`."""
    with _lock:
        return with_errors(sources()), _gen[0]


def suggested(listed):
    """Default sources the user's list does not have (on or off)."""
    return [source(u, n) for u, n in DEFAULT_SOURCES if listed_as(listed, u) is None]


def default_name(url):
    return next((n for u, n in DEFAULT_SOURCES if address(u) == address(url)), None)


def save_sources(listed):
    """The user's sources. Errors are not kept: an error saved by an earlier
    run showed as soon as the page opened, before the new fetch had even
    started (owner, 1.1.0)."""
    def saved(s):
        d = {"url": s["url"], "name": s["name"], "n": s["n"]}
        d.update({k: s[k] for k in ("identifier", "also", "off", "icon") if s.get(k)})
        return d

    with _lock:
        seen = "\n".join(u for u, _ in DEFAULT_SOURCES)
        previous = state.read_text("defaults-seen")
        try:
            if previous != seen:
                state.write_private(state.path("defaults-seen"), seen)
            state.write_private(state.path("sources.json"), json.dumps([saved(s) for s in listed], indent=2))
        except OSError as e:
            if previous != seen and state.read_text("defaults-seen") == seen:
                try:
                    state.write_private(state.path("defaults-seen"), previous)
                except OSError:
                    pass
            raise SourceError("Could not save sources. Check free space and try again.") from e


_clients = {}
_client_lock = threading.Lock()


def client(url="", public=False):
    """One client for the whole store: it keeps connections for the next
    request to the same host. Another for an address a module names (`url`,
    `public`): it reaches the internet alone, nothing on the Wi-Fi."""
    from . import modules
    public = public or bool(url) and modules.names(url)
    with _client_lock:
        if public not in _clients:
            _clients[public] = http.Client(timeout=30, user_agent="BariStore/" + VERSION, public=public)
        return _clients[public]


def get(c, url, accept, headers=None):
    """A GET tried again (after 1 s, then 3 s) when it got no answer at all or
    a server error: a connection can get lost (back from the background
    especially), and a source that failed at once answered a moment later
    (owner, 1.1.0). A request that timed out is not tried again. Raises
    HttpError naming the cause."""
    for wait in (1, 3, None):
        try:
            r = c.get(url, headers=dict(headers or {}, Accept=accept))
            if r.status < 500 or wait is None:
                return r
            r.read()
            why = "HTTP %d" % r.status
        except http.HttpError as e:
            if e.timeout or wait is None:
                raise
            why = str(e)
        log("store: %s: %s; trying again in %d s" % (url, why, wait))
        time.sleep(wait)


def _text(v, k):
    x = v.get(k) if isinstance(v, dict) else None
    if isinstance(x, str):
        return x
    if isinstance(x, (int, float)) and not isinstance(x, bool):
        return str(x)
    return ""


def _https(u):
    """`u` if it is an https address, else ""."""
    u = u.strip()
    return u if u.startswith("https://") and not any(ch.isspace() for ch in u) else ""


def source_icon(doc):
    """The picture a source names for itself: AltStore's `iconURL`, else
    ESign's `META.repoIcon`; an https address only, else ""."""
    return _https(_text(doc, "iconURL")) or _https(_text(doc.get("META"), "repoIcon"))


def _size(v, k="size"):
    x = v.get(k) if isinstance(v, dict) else None
    return x if isinstance(x, int) and not isinstance(x, bool) and x >= 0 else 0


def _list(v, k):
    x = v.get(k) if isinstance(v, dict) else None
    return x if isinstance(x, list) else []


def screenshots(a):
    """Screenshots as AltSources give them: `screenshots` as URLs, as
    {imageURL, width, height} objects, or as {iphone: […], ipad: […]}; or
    the legacy `screenshotURLs`."""
    def url(v):
        if isinstance(v, str):
            return v
        if isinstance(v, dict) and isinstance(v.get("imageURL"), str):
            return v["imageURL"]
        return None

    def urls(v):
        return [u for u in (url(x) for x in (v if isinstance(v, list) else [])) if u]

    s = a.get("screenshots")
    out = urls(s.get("iphone")) + urls(s.get("ipad")) if isinstance(s, dict) else urls(s)
    if not out:
        out = urls(a.get("screenshotURLs"))
    return [u for u in out if u.startswith(("https://", "http://"))][:12]


def _numbers(version):
    n = [int(x) for x in re.findall(r"\d+", version or "")]
    while n and n[-1] == 0:
        n.pop()                 # 1.2 is 1.2.0
    return n if re.search(r"\d", version or "") else None


def same_version(ipa_version, ipa_build, listed):
    """Whether an IPA (its CFBundleShortVersionString and CFBundleVersion)
    is the version a source listed as `listed`: the same text or numbers
    ("v1.2" is 1.2.0), or those of both ("1.2 (45)"). For an app signed
    before BariStore kept the IPA's own (1.4.4)."""
    if ipa_version == listed:
        return True
    a, b = _numbers(listed), _numbers(ipa_version)
    return a is not None and b is not None and (a == b or a == _numbers("%s.%s" % (ipa_version, ipa_build)))


def _when(date):
    """A source's date ("2026-12-01", "2026-12-01T10:00:00Z") as wall time, or None."""
    import datetime
    try:
        d = datetime.datetime.fromisoformat(str(date).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=datetime.timezone.utc)
    return d.timestamp()


def _semver(text):
    """Compare strict semantic versions, ignoring build metadata."""
    m = re.fullmatch(r"v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
                     r"(?:-([a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*))?"
                     r"(?:\+[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*)?", text or "")
    if not m:
        return None
    pre = []
    for part in m[4].split(".") if m[4] else ():
        if part.isdigit() and len(part) > 1 and part.startswith("0"):
            return None
        pre.append((0, len(part), part) if part.isdigit() else (1, 0, part))
    return tuple((len(x), x) for x in m.groups()[:3]), not pre, pre


def newer(offered, installed_version, installed_date=""):
    """Whether a source's version (`offered`: its version and date) is newer
    than an installed app's: by their numbers ("1.10" after "1.9"), else, as
    they cannot tell (no numbers, the same ones), by their dates as the
    sources gave them (M4, the owner's S16). An older version, or one that
    cannot be told newer, is no update."""
    proposed, current = _semver(offered.get("version")), _semver(installed_version)
    # AppNest republishes the same version for different Nightly builds.
    if offered.get("source_url") == APPNEST_SOURCE and offered.get("version") == installed_version:
        when, then = _when(offered.get("date", "")), _when(installed_date)
        return bool(when and then) and when > then
    if proposed and current:
        return proposed > current
    a, b = _numbers(offered.get("version")), _numbers(installed_version)
    if offered.get("version") == installed_version:
        return False
    if a is not None and b is not None and a != b:
        return a > b
    when, then = _when(offered.get("date", "")), _when(installed_date)
    return bool(when and then) and when > then


OLD_APPNEST = "https://raw.githubusercontent.com/teefixx/AppNest/altstore/apps.json"
APPNEST_SOURCE = "https://github.com/SideloadLabs/AppNest/releases/download/nightly/apps_nightly.json"
APPNEST_IPA = "https://github.com/SideloadLabs/AppNest/releases/download/nightly/LiveContainer.ipa"
APPNEST_RELEASE = "https://api.github.com/repos/SideloadLabs/AppNest/releases/tags/nightly"


def appnest_apps(apps, c):
    # The feed still calls itself LiveContainer. Isolate its entries from
    # BariStore's built-ins, which use the same original bundle identifiers.
    main = next((a for a in apps if a["bundle_id"] == "com.kdt.livecontainer" and
                 a["versions"][0]["url"] == APPNEST_IPA), None)
    if not main:
        raise SourceError("Could not verify the AppNest Nightly release.")
    try:
        r = get(c or client(), APPNEST_RELEASE, "application/json")
        if not r.ok:
            r.read()
            raise SourceError("It answered HTTP %d." % r.status)
        release = r.json()
    except http.HttpError as e:
        raise SourceError(why(e))
    asset = next((a for a in _list(release, "assets") if _text(a, "browser_download_url") == APPNEST_IPA), {})
    digest = _text(asset, "digest").removeprefix("sha256:")
    date = _text(asset, "updated_at")
    if not re.fullmatch("[0-9a-f]{64}", digest) or not _size(asset) or not _when(date):
        raise SourceError("Could not verify the AppNest Nightly release.")
    v = dict(main["versions"][0], source="AppNest Nightly", date=date,
             sha256=digest, size=_size(asset), channel="")
    result = []
    for suffix in ("", "2", "3"):
        copy = "LiveContainer" + suffix if suffix else ""
        bid = "com.kdt." + copy if copy else main["bundle_id"]
        result.append(dict(main, key="appnest:" + bid, bundle_id=bid,
                           name=("AppNest " + suffix).strip(), developer="SideloadLabs",
                           versions=[dict(v, copy=copy)]))
    return result


def parse_source(doc, source):
    """Parses an AltSource document (versions[] or the legacy flat fields),
    with the beta tracks of SideStore's format (`releaseChannels`: a track
    name and its releases, newest first); a track's release that is the
    app's version too (no stable one offered) is that track's. BariStore's
    own source names, beside an app (`baristore`), the key it keeps in the
    catalog, its identifier where the source's must differ (one source has
    one app per identifier: LiveContainer + SideStore is LiveContainer's),
    and the LiveContainer copy it is made into (install.Options.copy); beside
    a version, a warning. (name, apps)."""
    name = _text(doc, "name") or source["name"]
    own = source.get("own") is True
    recommended = {x for x in _list(doc, "featuredApps") if isinstance(x, str)} if own else set()

    def ours(v):
        x = v.get("baristore") if own and isinstance(v, dict) else None
        return x if isinstance(x, dict) else {}

    def version(v, channel):
        return {"source": name, "source_url": source["url"], "channel": channel, "version": _text(v, "version"),
                "date": _text(v, "date"), "url": _text(v, "downloadURL"), "size": _size(v),
                "sha256": _text(v, "sha256"), "min_os": _text(v, "minOSVersion"),
                "notes": _text(v, "localizedDescription"),
                "warning": _text(ours(v), "warning") or
                ("A beta track (%s): pre-release builds may be unstable." % channel if channel else "")}

    apps, same_id = [], {}
    for a in _list(doc, "apps"):
        listed_id = _text(a, "bundleIdentifier")
        bundle_id = _text(ours(a), "bundleIdentifier") or listed_id
        if not bundle_id:
            continue
        tracks = []
        for t in _list(a, "releaseChannels"):
            track = _text(t, "track").strip().lower()
            releases = _list(t, "releases")
            if track and releases:
                tracks.append((track, releases[0]))
        versions = [version(v, "") for v in _list(a, "versions")[:1]]
        if not versions:
            versions = [version(v, "") for t, v in tracks if t == "stable"]
        if not versions and _text(a, "downloadURL"):
            versions.append({"source": name, "source_url": source["url"], "channel": "", "version": _text(a, "version"),
                             "date": _text(a, "versionDate"), "url": _text(a, "downloadURL"), "size": _size(a),
                             "sha256": "", "min_os": _text(a, "minOSVersion"),
                             "notes": _text(a, "versionDescription"), "warning": ""})
        for track, v in tracks:
            if track == "stable" or any(x["channel"] == track for x in versions):
                continue
            same = next((x for x in versions if not x["channel"] and x["url"] and x["url"] == _text(v, "downloadURL")),
                        None)
            if same is not None:
                versions.remove(same)
            versions.append(version(v, track))
        versions = [v for v in versions if v["url"]]
        if not versions:
            continue
        copy = _text(ours(a), "copy")
        for v in versions:
            v["copy"] = copy
        key = _text(ours(a), "key")
        if not key:
            same_id.setdefault(bundle_id, []).append(len(apps))
        apps.append({"key": key or bundle_id, "bundle_id": bundle_id, "name": _text(a, "name"),
                     "developer": _text(a, "developerName"), "subtitle": _text(a, "subtitle"),
                     "description": _text(a, "localizedDescription"), "icon": _text(a, "iconURL"),
                     "tint": _text(a, "tintColor"), "category": _text(a, "category").lower(),
                     "recommended": listed_id in recommended, "screenshots": screenshots(a), "versions": versions})
    for at in same_id.values():
        if len(at) > 1:
            _tell_apart([apps[i] for i in at])
    return name, apps


VARIANT = "#"


def _tell_apart(apps):
    """Keys for one source's entries of the same identifier (issue 187: a source of 251 apps had 125 YouTubes, of which
    one was shown). Those whose names differ in version numbers alone are one app: its newest has the key an update is
    looked for under, the older ones a key of their own, which offers only themselves. Where every entry is one app,
    that key is the identifier, as in the sources that list an app once."""
    variants = {}
    for a in apps:
        name = re.sub(r"\bv?\d+(?:\.\d+)+\b", " ", a["name"].lower())
        variants.setdefault("-".join(re.findall(r"\w+", name)), []).append(a)
    for name, same in variants.items():
        newest = max(same, key=lambda a: _when(a["versions"][0]["date"]) or 0)
        for a in same:
            if len(variants) > 1:
                a["key"] += VARIANT + name
            if a is not newest:
                a["key"] += VARIANT + hashlib.sha256(a["versions"][0]["url"].encode()).hexdigest()[:12]


def moved_key(catalog, e, origin):
    """The key an installed app (`e`, from the source `origin`) has in the catalog now, where its source lists its
    identifier otherwise than when it was installed (_tell_apart): the entry it was downloaded from, else the only one.
    None when its key is there, or it cannot be told."""
    if e.store_key.split(VARIANT)[0] != e.original_id:
        return None
    here = [a for a in catalog if a["bundle_id"] == e.original_id and a["key"].split(VARIANT)[0] == e.original_id and
            any(v["source_url"] == origin for v in a["versions"])]
    if any(a["key"] == e.store_key for a in here):
        return None
    from_it = [a for a in here if any(v["source_url"] == origin and v["url"] == e.source_url for v in a["versions"])]
    if from_it:
        key, keys = from_it[0]["key"], {a["key"] for a in here}
        newest = key.rpartition(VARIANT)[0]     # an older entry's app, where its updates are
        return newest if newest in keys else key
    return here[0]["key"] if len(here) == 1 else None


NEWS_PER_SOURCE = 10


def parse_news(doc, name, url):
    """A source's news as AltStore and SideStore show it in their News tab
    (`news`: title, caption, date, tintColor, imageURL, url, appID), its
    newest first; with its title and caption in other languages where the
    source gives them (`localized`: a language's code and its {title,
    caption}; BariStore's source does). A story of BariStore's source can be
    about more apps than its appID (`baristore`: {"apps": [identifiers]})."""
    out = []
    for n in _list(doc, "news"):
        title = _text(n, "title").strip()
        if not title:
            continue
        link = _text(n, "url").strip()
        given = n.get("localized") if isinstance(n.get("localized"), dict) else {}
        localized = {k: {"title": _text(v, "title").strip(), "caption": _text(v, "caption").strip()}
                     for k, v in given.items() if isinstance(k, str) and isinstance(v, dict) and _text(v, "title").strip()}
        ours = n.get("baristore") if is_own(url) and isinstance(n.get("baristore"), dict) else {}
        more = [a for a in _list(ours, "apps") if isinstance(a, str)]
        apps = list(dict.fromkeys(a.strip() for a in [_text(n, "appID")] + more if a.strip()))
        out.append({"id": _text(n, "identifier") or title, "source": name, "source_url": url, "title": title,
                    "caption": _text(n, "caption").strip(), "date": _text(n, "date")[:40],
                    "tint": _text(n, "tintColor").lstrip("#")[:8], "image": _text(n, "imageURL"),
                    "url": link if link.startswith(("https://", "http://")) else "", "apps": apps,
                    "localized": localized})
    out.sort(key=news_time, reverse=True)
    return out[:NEWS_PER_SOURCE]


def news_time(n):
    stamp = _when(n.get("date", ""))
    return stamp if stamp is not None else float("-inf")


def cached_news():
    n = state.read_json(state.path("news.json"), keep=False)
    return [x for x in n if isinstance(x, dict) and "title" in x] if isinstance(n, list) else []


def cached_catalog():
    c = state.read_json(state.path("catalog.json"), keep=False)
    return [a for a in c if isinstance(a, dict) and "key" in a] if isinstance(c, list) else []


class SourceError(Exception):
    """Why a source could not be read, in a sentence the page translates (E14)."""


NOT_FOUND = "Its address could not be found."


def offline():
    """No source's address could be found at the last refresh: a-Shell
    cannot reach the internet (issue 60: one warning, not one a source)."""
    return _offline[0]


def why(e):
    """A sentence for what went wrong reaching a source; the log keeps the cause."""
    if isinstance(e, http.ProxyError) and e.own:
        return e.said
    text = str(e)
    if text.startswith("DNS lookup failed"):
        return NOT_FOUND
    if getattr(e, "timeout", False) or "did not answer in time" in text or "timed out" in text:
        return "It did not answer in time."
    if text.startswith(("TLS", "the answer broke off")) and "TLS" in text:
        return "Its secure connection failed."
    if "not JSON" in text:
        return "It is not an AltSource."
    return "It could not be reached."


def read_source(url, c=None):
    """Fetches and reads one source: {"name", "identifier", "icon", "apps", "news"},
    or SourceError. One that does not answer, or is no AltSource, is no
    source (M2, E9). Named as it names itself."""
    try:
        r = get(c or client(), url, "application/json")
        if not r.ok:
            r.read()
            raise SourceError("It answered HTTP %d." % r.status)
        doc = r.json()
    except http.HttpError as e:
        log("store: %s: %s" % (url, e))
        raise SourceError(why(e))
    if not isinstance(doc, dict) or not isinstance(doc.get("apps"), list):
        log("store: %s: not an AltSource" % url)
        raise SourceError("It is not an AltSource.")
    s = source(url, _text(doc, "name") or default_name(url) or _host(url))
    name, apps = parse_source(doc, s)
    identifier = _text(doc, "identifier")
    if url == APPNEST_SOURCE:
        name, identifier = "AppNest Nightly", "io.github.sideloadlabs.appnest.nightly"
        apps = appnest_apps(apps, c)
    return {"url": url, "name": name, "identifier": identifier, "icon": source_icon(doc), "apps": apps,
            "news": parse_news(doc, name, url), "at": time.time()}


def _kept_path(url):
    return os.path.join(state.path("sources"), hashlib.sha256(address(url).encode()).hexdigest()[:24] + ".json")


def kept(url):
    """What a source gave when it was last read, or None (read from its file
    each time: hundreds of sources are not kept in memory twice)."""
    d = state.read_json(_kept_path(url), keep=False)
    return d if isinstance(d, dict) and isinstance(d.get("apps"), list) and isinstance(d.get("news"), list) else None


def keep(read, required=False):
    try:
        state.write_private(_kept_path(read["url"]), json.dumps(read))
    except OSError as e:
        if required:
            raise SourceError("Could not save sources. Check free space and try again.") from e
        log("store: could not keep %s: %s" % (read["url"], e))


def forget(url):
    try:
        os.remove(_kept_path(url))
    except OSError:
        pass


def _from_old_catalog(s, cached):
    """A source 1.4.4 read, which does not answer at the first refresh after
    the update: its own versions in 1.4.4's catalog, in copies (another
    source's would keep that source's newer ones out). BariStore's are 1.4.2's
    picks too, until its source has answered once ("stable" theirs)."""
    mine = is_own if s.get("own") else (lambda u: address(u) == address(s["url"]))

    def kept_version(v):
        return dict(v, source_url=s["url"], channel="" if v.get("channel") == "stable" else v.get("channel", ""))
    apps = []
    for a in cached:
        versions = [v for v in a.get("versions", []) if mine(v.get("source_url", ""))]
        if versions:
            a = dict(a, **as_shown(a, versions[0]), versions=[kept_version(v) for v in versions])
            a.pop("by_source", None)
            apps.append(a)
    news = [n for n in cached_news() if n.get("source_url") == s["url"]]
    return {"url": s["url"], "name": s["name"], "identifier": s["identifier"], "icon": s.get("icon", ""),
            "apps": apps, "news": news, "at": 0}


def build(listed=None):
    """The catalog and the news of the sources that are on, from what each
    gave when last read, in the order they were added (a drag changes only
    the order shown); an app two sources have keeps the first's details and
    both's versions, and what the others say of it differently (`by_source`).
    Written for the next start. A Built of the list as it is now (`listed`:
    as the caller has it, else read)."""
    with _lock:
        listed = with_errors(listed if listed is not None else sources())
        catalog, news = _build(listed)
        return Built(catalog, news, listed, _gen[0])


# What a source says of an app; of one several sources list, each source's is shown with its versions (issue 146).
SOURCE_FIELDS = ("name", "developer", "subtitle", "description", "icon", "tint", "screenshots", "category")


def as_shown(app, v):
    """What the source of `app`'s version `v` says of the app (SOURCE_FIELDS),
    each the app's own where that source says nothing."""
    said = (app.get("by_source") or {}).get(v.get("source_url")) or {}
    return {k: said.get(k) or app.get(k) for k in SOURCE_FIELDS}


def _build(listed):
    news, merged, old = [], {}, None
    for s in sorted((x for x in listed if not x["off"]), key=lambda x: (not x.get("own"), x["n"])):
        read = kept(s["url"])
        if read is None:
            # Not read yet since the update (or its file could not be written): what the catalog has of it.
            old = cached_catalog() if old is None else old
            read = _from_old_catalog(s, old)
        s["cached_at"] = read.get("at", 0)
        news += read["news"]
        for app in read["apps"]:
            existing = merged.get(app["key"])
            if existing is None:
                merged[app["key"]] = dict(app, versions=list(app["versions"]))
                continue
            for v in app["versions"]:
                if not any(x["source_url"] == v["source_url"] and x["channel"] == v["channel"]
                           for x in existing["versions"]):
                    # The name this source gives it, when it is another (Nuvio Enhanced has Nuvio's identifier).
                    v = dict(v)
                    name = v.pop("app_name", None) or app["name"]
                    if name and name != existing["name"]:
                        v["app_name"] = name
                    existing["versions"].append(v)
            said = {k: app[k] for k in SOURCE_FIELDS if app.get(k) and app[k] != existing.get(k)}
            if said:
                existing.setdefault("by_source", {})[s["url"]] = said
            for k in ("icon", "screenshots", "category"):
                if not existing.get(k):
                    existing[k] = app.get(k)
    catalog = [merged[k] for k in sorted(merged)]
    news.sort(key=news_time, reverse=True)
    for name, value in (("catalog.json", catalog), ("news.json", news)):
        try:
            state.write_private(state.path(name), json.dumps(value))
        except OSError:
            pass
    return catalog, news


def refresh(on_progress=None):
    """Reads every source that is on again (eight at a time); one that does
    not answer keeps what it gave last. Its name, identifier and icon go into the
    list as the list is when it ends (M1); one identifier is one source
    (AltStore adds a source once by it: a second address of it is kept as
    the first's, `also`). A Built."""
    c = client()
    with _lock:
        epoch = _epoch
        wanted = [s for s in sources() if not s["off"]]
        tokens = dict(_replaced)
    done = [0]

    def fetch(s):
        try:
            return read_source(s["url"], c)
        except SourceError as e:
            return str(e)
        finally:
            done[0] += 1
            if on_progress:
                on_progress(done[0], len(wanted))

    with ThreadPoolExecutor(8) as pool:
        results = dict(zip([s["url"] for s in wanted], pool.map(fetch, wanted)))
    def named(listed):
        firsts = {}
        for s in sorted(listed, key=lambda x: x["n"]):
            r = results.get(s["url"])
            if not isinstance(r, dict):
                continue
            s["name"], s["identifier"], s["icon"] = r["name"], r["identifier"], r.get("icon", "")
            first = firsts.setdefault(s["identifier"], s) if s["identifier"] else s
            if first is not s:
                log("store: %s is %s (%s): left out" % (s["url"], first["url"], s["identifier"]))
                first["also"] = list(dict.fromkeys(first["also"] + [s["url"]] + s["also"]))
                s["gone"] = True
        listed[:] = [s for s in listed if not s.pop("gone", False)]
        return listed

    with _lock:
        if epoch != _epoch:
            return None
        active = {s["url"] for s in sources() if not s["off"]}
        for url in list(results):
            if url not in active or tokens.get(url) != _replaced.get(url):
                del results[url]
                continue
            r = results[url]
            if isinstance(r, dict):
                keep(r)
                _errors.pop(url, None)
            else:
                _errors[url] = r
                if kept(url) is None:
                    keep(_from_old_catalog(next(s for s in wanted if s["url"] == url), cached_catalog()))
        _offline[0] = bool(active) and all(_errors.get(u) == NOT_FOUND for u in active)
        listed = change(named)
        # What sources no longer listed gave goes (removed meanwhile, or found to be another's).
        every = {os.path.basename(_kept_path(s["url"])) for s in listed}
        try:
            for name in os.listdir(state.path("sources")):
                if name not in every:
                    os.remove(os.path.join(state.path("sources"), name))
        except OSError:
            pass
        return build(listed)


def add(url, c=None, read=None):
    """Adds the source at `url` once it was read (M2, E9; `read`: read just
    now, by a link's question): its list entry, or SourceError (a source the
    list has already under any of its addresses, or its identifier, is said
    so)."""
    url = url.strip()
    if not url.startswith("https://") or any(ch.isspace() for ch in url):
        raise SourceError("The address must start with https://")
    have = listed_as(sources(), url)
    if have is not None:
        raise SourceError("You have this source already: %s." % have["name"])
    read = read or read_source(url, c)

    def join(listed):
        same = listed_as(listed, url) or next((x for x in listed if read["identifier"]
                                               and x["identifier"] == read["identifier"]), None)
        if same is not None:
            raise SourceError("You have this source already: %s." % same["name"])
        s = source(url, read["name"], read["identifier"], n=_next_n(listed), icon=read.get("icon", ""))
        put(listed, s)
        keep(read, required=True)
        return s

    with _lock:
        try:
            s = change(join)
        except SourceError:
            if listed_as(sources(), url) is None:
                forget(url)
            raise
        _errors.pop(url, None)
        _offline[0] = False
        _replaced[url] = object()
    return s


def remove(url):
    def drop(listed):
        listed[:] = [s for s in listed if s["url"] != url]
    with _lock:
        change(drop)
        _replaced.pop(url, None)
        forget(url)
        _errors.pop(url, None)


def set_off(url, off, read=None):
    """A source turned off (kept, not read, its apps not shown) or on (`read`:
    what it gave just now, kept with the change)."""
    def turn(listed):
        for s in listed:
            if s["url"] == url:
                s["off"] = off
                if read is not None:
                    s["icon"] = read.get("icon", "")
                return s
        raise SourceError("This source is no longer in your list.")
    with _lock:
        s = change(turn)
        _replaced[url] = object()
        _offline[0] = False
        if read is not None:
            keep(read)
            _errors.pop(url, None)
        return s


def clear_catalog():
    """Discard an old refresh too, even if its network reads finish after a reset."""
    global _epoch
    with _lock:
        _epoch += 1
        _gen[0] += 1
        _replaced.clear()
        _errors.clear()
        _offline[0] = False
        state.remove_tree(state.path("sources"))
        for name in ("catalog.json", "news.json"):
            try:
                os.remove(state.path(name))
            except FileNotFoundError:
                pass
        if os.path.exists(state.path("sources")):
            raise SourceError("Could not clear offline sources.")
        return _gen[0]


def import_batch(reads):
    """Commit a bounded group under the list lock. Count only saved entries."""
    with _lock:
        listed = sources()
        addresses = {address(u): x for x in listed for u in [x["url"]] + x["also"]}
        ids = {x["identifier"]: x for x in listed if x["identifier"]}
        first = _next_n(listed)
        accepted, duplicates = [], []
        for r in reads:
            u = r["url"]
            if address(u) in addresses or r["identifier"] in ids:
                duplicates.append({"url": u})
                continue
            entry = source(u, r["name"], r["identifier"], n=first + len(accepted), icon=r.get("icon", ""))
            put(listed, entry)
            addresses[address(u)] = entry
            if r["identifier"]:
                ids[r["identifier"]] = entry
            accepted.append(r)
        if accepted:
            try:
                for r in accepted:
                    keep(r, required=True)
                save_sources(listed)
            except SourceError:
                for r in accepted:
                    forget(r["url"])
                raise
            _gen[0] += 1
            for r in accepted:
                _replaced[r["url"]] = object()
                _errors.pop(r["url"], None)
            _offline[0] = False
        return [r["name"] for r in accepted], duplicates


def order(urls):
    """The order the list is shown in (a drag): the sources named, then any
    other as it was."""
    def put(listed):
        at = {u: k for k, u in enumerate(urls)}
        listed.sort(key=lambda s: at.get(s["url"], len(at)))
    change(put)


def with_errors(listed):
    for s in listed:
        s["error"] = _errors.get(s["url"], "")
    return listed


def offer_id(key, v):
    """The displayed download, independent of its position in the list."""
    fields = [key] + [v.get(k, "") for k in ("source_url", "channel", "version", "date", "url", "sha256", "copy")]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()[:32]


def cache_path(v):
    """Where `download` keeps `v`."""
    identity = [v["url"], v["version"], v["date"], v.get("sha256", "").lower()]
    name = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:24]
    return os.path.join(state.path("ipas"), name + ".ipa")


def _le(b, at, n):
    return int.from_bytes(b[at:at + n], "little") if len(b) >= at + n else None


def zip_directory(tail):
    """("found", at, size) or ("zip64", record offset) from the end of a zip
    file, or None."""
    # The record is 22 bytes and a comment: its signature starts 22 or more
    # bytes before the end.
    end = tail.rfind(b"PK\x05\x06", 0, max(len(tail) - 18, 0))
    if end < 0:
        return None
    entries, size, at = _le(tail, end + 10, 2), _le(tail, end + 12, 4), _le(tail, end + 16, 4)
    if None in (entries, size, at):
        return None
    if entries == 0xFFFF or size == 0xFFFFFFFF or at == 0xFFFFFFFF:
        locator = end - 20
        if locator < 0 or tail[locator:locator + 4] != b"PK\x06\x07":
            return None
        return ("zip64", _le(tail, locator + 8, 8))
    return ("found", at, size)


def zip64_directory(record):
    if record[:4] != b"PK\x06\x06":
        return None
    at, size = _le(record, 48, 8), _le(record, 40, 8)
    return None if at is None or size is None else (at, size)


def directory_names(d):
    """The names of a central directory's entries."""
    names, i = [], 0
    while d[i:i + 4] == b"PK\x01\x02":
        n, extra, comment = _le(d, i + 28, 2), _le(d, i + 30, 2), _le(d, i + 32, 2)
        if None in (n, extra, comment) or len(d) < i + 46 + n:
            break
        names.append(d[i + 46:i + 46 + n].decode("utf-8", "replace"))
        i += 46 + n + extra + comment
    return names


def ipa_names(v):
    """The file names inside the IPA of `v`: from the downloaded copy when
    there is one, else from its zip directory, read with range requests (two
    or three small ones instead of the whole download)."""
    from .sign import bundle
    path = cache_path(v)
    if os.path.isfile(path):
        return bundle.names(path)
    c = client()

    def ranged(rng):
        r = c.get(v["url"], headers={"Range": rng})
        # A host that ignores ranges would send the whole IPA: stop.
        if r.status != 206:
            r.close()
            raise RuntimeError("the host does not answer range requests (HTTP %d)" % r.status)
        total = (r.headers.get("Content-Range") or "").rsplit("/", 1)[-1]
        return r.read(), int(total) if total.isdigit() else 0

    # The size first: GitHub's release storage refuses suffix ranges
    # ("bytes=-N", HTTP 501). The end record is within the last 22 bytes and
    # a comment of up to 64 KiB.
    _, total = ranged("bytes=0-0")
    if total < 22:
        raise RuntimeError("the host did not say how large the IPA is")
    tail_start = max(total - 65578, 0)
    tail, _ = ranged("bytes=%d-%d" % (tail_start, total - 1))
    found = zip_directory(tail)
    if found is None:
        raise RuntimeError("the IPA's zip directory cannot be read")
    if found[0] == "zip64":
        record = found[1]
        data = tail[record - tail_start:] if record >= tail_start else ranged("bytes=%d-%d" % (record, record + 55))[0]
        found = zip64_directory(data)
        if found is None:
            raise RuntimeError("the IPA's ZIP64 directory cannot be read")
        at, size = found
    else:
        at, size = found[1], found[2]
    if size > 64 << 20:
        raise RuntimeError("the IPA's zip directory is too large")
    if at >= tail_start:
        d = tail[at - tail_start:at - tail_start + size]
    else:
        d = ranged("bytes=%d-%d" % (at, at + size - 1))[0]
    return directory_names(d)


def file_sha256(path):
    """SHA-256 of a file in hex, read 1 MiB at a time."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for piece in iter(lambda: f.read(1 << 20), b""):
            h.update(piece)
    return h.hexdigest()


def whole_zip(path):
    """Whether the file ends as a whole zip does: its end record there, and
    its directory inside the file (a download cut short has neither)."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if f.read(2) != b"PK":
                return False
            f.seek(max(size - 65578, 0))
            found = zip_directory(f.read())
    except OSError:
        return False
    if found is None:
        return False
    return found[1] < size if found[0] == "zip64" else found[1] + found[2] <= size


def _web_page(path):
    """What to say of a download that is a web page: a file host answers its limits and its questions with one, HTTP
    200 (issue 177). None for anything else."""
    with open(path, "rb") as f:
        head = f.read(65536).lstrip(b"\xef\xbb\xbf \t\r\n")
    if not re.match(rb"<(!doctype html|html|head|!--)", head, re.I):
        return None
    if b"Google Drive - Quota exceeded" in head:
        return "Google Drive's download limit for this file is reached. Try again in a day."
    return "The download is a web page, not an IPA. Tell the source's owner."


def download(v, progress):
    """Downloads `v` into ~/.baristore/ipas/, reusing a complete earlier
    copy; streamed to disk a mebibyte at a time, never whole in memory.
    Whole when it has the length the server said (Content-Length), its
    published SHA-256 if any, and the end of a zip. A source's `size` only
    shows progress: some sources' are wrong (issue #23: 160000000 for an IPA
    of 143420947 bytes, refused as "download incomplete" by 1.3.3)."""
    d = state.path("ipas")
    os.makedirs(d, exist_ok=True)
    path = cache_path(v)
    # Only a checked download is ever put there.
    if os.path.exists(path) and (not v["sha256"] or file_sha256(path) == v["sha256"].lower()) and whole_zip(path):
        return path
    try:
        r = client(v["url"], v.get("public", False)).get(v["url"])
    except http.HttpError as e:
        log("store: %s: %s" % (v["url"], e))
        raise RuntimeError("The IPA could not be downloaded. %s" % why(e)) from e
    if not r.ok:
        r.read()
        raise RuntimeError("The IPA could not be downloaded. It answered HTTP %d." % r.status)
    length = r.content_length()
    total = length or v["size"]
    partial = path[:-len(".ipa")] + ".part"
    h, done = hashlib.sha256(), 0
    try:
        with open(partial, "wb", buffering=1 << 20) as f:
            while True:
                try:
                    piece = r.chunk()
                except http.HttpError as e:
                    log("store: %s: %s" % (v["url"], e))
                    raise RuntimeError("The download broke off (%d of %d MB)." % (
                        done // 1000000, max(total or 0, done) // 1000000)) from e
                if not piece:
                    break
                h.update(piece)
                f.write(piece)
                done += len(piece)
                progress(done, total)
        if length is not None and done != length:
            log("store: %s: %d of %d bytes" % (v["url"], done, length))
            raise RuntimeError("The download broke off (%d of %d MB)." % (done // 1000000, length // 1000000))
        page = _web_page(partial)
        if page:
            log("store: %s: a web page of %d bytes, not an IPA" % (v["url"], done))
            raise RuntimeError(page)
        if v["sha256"] and h.hexdigest() != v["sha256"].lower():
            raise RuntimeError("The download does not match its published SHA-256.")
        if not whole_zip(partial):
            raise RuntimeError("The download is not a whole IPA.")
        if v["size"] and done != v["size"]:
            log("store: %s is %d bytes; its source says %d" % (v["url"], done, v["size"]))
    except BaseException:
        r.close()
        try:
            os.remove(partial)
        except OSError:
            pass
        raise
    os.replace(partial, path)
    return path
