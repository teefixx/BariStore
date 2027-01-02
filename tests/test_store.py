"""main 1.2.3's own unit tests for what the a-Shell build shares with it:
sources, their news and the catalog, install's identifiers and LiveContainer's
certificate URL, Use main profile (one App ID for an app and its extensions,
against a portal played here), App ID labels, anisette claims, the developer
portal and its retries, the log's trim, the second factor's menu, the HTTP client.

    python3 -I tests/test_store.py"""

import base64
import datetime
import io
import json
import os
import plistlib
import shutil
import socket
import subprocess
import sys
import threading
import time
import unittest
import urllib.parse
import zipfile
import zlib
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import helpers  # noqa: E402
from baristore import app as app_mod, crypto, http, install, log, state, store  # noqa: E402
from baristore.apple import anisette, gsa, portal  # noqa: E402
from baristore.device import services  # noqa: E402
from baristore.sign import bundle, codesign, p12  # noqa: E402

SRC = {"url": "https://s", "name": "S", "error": ""}


class Missing:
    """An answer of 404 (BariStore's own source, in tests about others)."""
    ok, status = False, 404

    def read(self):
        return b""


class Answer:
    """A source's answer."""
    ok, status = True, 200

    def __init__(self, doc):
        self.doc = doc

    def read(self):
        return b""

    def json(self):
        return self.doc


def clear_sources():
    """No list, no source read yet: as at a first start."""
    for name in ("sources.json", "defaults-seen", "catalog.json", "news.json"):
        try:
            os.remove(store.state.path(name))
        except OSError:
            pass
    shutil.rmtree(store.state.path("sources"), ignore_errors=True)
    store._errors.clear()


class Fetches:
    """`store.get` played: `answer(url)` gives a doc (an Answer), raises, or
    gives None for a 404. Each address asked is kept."""
    def __init__(self, answer):
        self.answer, self.asked, self.lock = answer, [], threading.Lock()

    def __enter__(self):
        self.saved, store.get = store.get, self.get
        return self

    def __exit__(self, *exc):
        store.get = self.saved

    def get(self, c, url, accept):
        with self.lock:
            self.asked.append(url)
        doc = self.answer(url)
        return Missing() if doc is None else Answer(doc)


def doc(name, *apps, identifier=""):
    return {"name": name, "identifier": identifier, "apps": [
        {"bundleIdentifier": b, "name": b.split(".")[-1].title(), "downloadURL": "https://dl.example/%s.ipa" % b,
         "version": "1"} for b in apps]}


class Store(unittest.TestCase):
    def test_parses_versions_and_legacy(self):
        doc = {"name": "Demo", "apps": [
            {"name": "A", "bundleIdentifier": "a.b", "versions": [{"version": "2", "downloadURL": "https://x/a.ipa",
                                                                   "size": 5}]},
            {"name": "B", "bundleIdentifier": "c.d", "version": "1", "downloadURL": "https://x/b.ipa"},
            {"name": "C", "bundleIdentifier": ""}]}
        name, apps = store.parse_source(doc, SRC)
        self.assertEqual(name, "Demo")
        self.assertEqual(len(apps), 2)
        self.assertEqual(apps[0]["versions"][0]["version"], "2")
        self.assertEqual(apps[1]["versions"][0]["url"], "https://x/b.ipa")

    def test_beta_tracks(self):
        doc = {"apps": [{"name": "S", "bundleIdentifier": "s",
                         "versions": [{"version": "0.6.4", "downloadURL": "https://x/s.ipa"}],
                         "releaseChannels": [
                             {"track": "nightly", "releases": [{"version": "0.7.0-2", "downloadURL": "https://x/n.ipa"}]},
                             {"track": "Alpha", "releases": [{"version": "0.7.0-1", "downloadURL": "https://x/a.ipa"}]},
                             {"track": "stable", "releases": [{"version": "0.6.4", "downloadURL": "https://x/s.ipa"}]},
                             {"track": "empty", "releases": []}]},
                        {"name": "T", "bundleIdentifier": "t", "releaseChannels": [
                            {"track": "stable", "releases": [{"version": "1", "downloadURL": "https://x/t.ipa"}]}]}]}
        _, apps = store.parse_source(doc, SRC)
        self.assertEqual([(v["channel"], v["version"]) for v in apps[0]["versions"]],
                         [("", "0.6.4"), ("nightly", "0.7.0-2"), ("alpha", "0.7.0-1")])
        self.assertTrue(not apps[0]["versions"][0]["warning"] and apps[0]["versions"][1]["warning"])
        self.assertEqual(apps[1]["versions"][0]["channel"], "")

    def test_screenshots_in_every_format(self):
        doc = {"apps": [
            {"name": "A", "bundleIdentifier": "a", "downloadURL": "https://x/a.ipa",
             "screenshots": ["https://s/1.png", {"imageURL": "https://s/2.png", "width": 1, "height": 2}]},
            {"name": "B", "bundleIdentifier": "b", "downloadURL": "https://x/b.ipa",
             "screenshots": {"ipad": [{"imageURL": "https://s/pad.png"}], "iphone": ["https://s/phone.png"]}},
            {"name": "C", "bundleIdentifier": "c", "downloadURL": "https://x/c.ipa", "category": "Games",
             "screenshotURLs": ["https://s/old.png", "file:///etc/passwd"]}]}
        _, apps = store.parse_source(doc, SRC)
        self.assertEqual(apps[0]["screenshots"], ["https://s/1.png", "https://s/2.png"])
        self.assertEqual(apps[1]["screenshots"], ["https://s/phone.png", "https://s/pad.png"])
        self.assertEqual(apps[2]["screenshots"], ["https://s/old.png"])
        self.assertEqual(apps[2]["category"], "games")

    def test_reads_the_zip_directory(self):
        # With a comment and without one (most IPAs: 1.3.3 found no end
        # record then, so the install sheet could not count extensions).
        for comment in (b"a comment", b""):
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w") as z:
                for name in ("Payload/A.app/Info.plist", "Payload/A.app/A", "Payload/A.app/PlugIns/W.appex/Info.plist",
                             "Payload/A.app/PlugIns/W.appex/W", "Payload/A.app/Frameworks/F.framework/Info.plist",
                             "Payload/A.app/Watch/B.app/Info.plist"):
                    z.writestr(name, b"x")
                z.comment = comment
            data = out.getvalue()
            found = store.zip_directory(data)
            self.assertIsNotNone(found)
            at, size = found[-2], found[-1]
            names = store.directory_names(data[at:at + size])
            self.assertEqual(len(names), 6)
            self.assertEqual(bundle.extension_counts(names), (2, 2))
            if not comment:
                self.assertIsNone(store.zip_directory(data[:-1]))

    def test_a_lost_connection_is_tried_again(self):
        listener = socket.create_server(("127.0.0.1", 0))
        port = listener.getsockname()[1]

        def serve():
            first, _ = listener.accept()
            first.close()
            second, _ = listener.accept()
            second.recv(1024)
            second.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}")
            second.close()

        t = threading.Thread(target=serve, daemon=True)
        t.start()
        started = time.monotonic()
        r = store.get(http.Client(timeout=10), "http://127.0.0.1:%d/apps.json" % port, "application/json")
        self.assertEqual(r.status, 200)
        r.close()
        self.assertGreaterEqual(time.monotonic() - started, 1)
        t.join(5)
        listener.close()
        # Nothing listening at all: an error with its cause, after the tries.
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            closed = s.getsockname()[1]
        with self.assertRaises(http.HttpError) as e:
            store.get(http.Client(timeout=10), "http://127.0.0.1:%d/" % closed, "application/json")
        self.assertIn("refused", str(e.exception))

    def test_downloads_are_checked_by_what_the_server_sent(self):
        """Issue #23: a source's `size` (160000000) was not the IPA's: it only
        shows progress. Content-Length, the SHA-256 and the zip's end decide."""
        import hashlib
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("Payload/A.app/Info.plist", b"x" * 5000)
        ipa = buf.getvalue()
        listener = socket.create_server(("127.0.0.1", 0))
        port = listener.getsockname()[1]

        pages = {b"/page": b"\n<!DOCTYPE html><html><title>Sign in</title></html>",
                 b"/quota": b"<html><head><title>Google Drive - Quota exceeded</title></head></html>"}

        def serve():
            while True:
                try:
                    conn, _ = listener.accept()
                except OSError:
                    return
                with conn:
                    path = conn.recv(4096).split(b" ")[1]
                    if path == b"/short.ipa":       # says more than it sends, then closes
                        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(ipa) + ipa[:3000])
                    elif path == b"/cut.ipa":       # no length: only the zip's end tells
                        conn.sendall(b"HTTP/1.0 200 OK\r\n\r\n" + ipa[:3000])
                    elif path in pages:             # a file host's page, HTTP 200 (issue 177)
                        conn.sendall(b"HTTP/1.0 200 OK\r\nContent-Type: text/html\r\n\r\n" + pages[path])
                    else:
                        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n"
                                     % len(ipa) + ipa)

        threading.Thread(target=serve, daemon=True).start()
        old = dict(store._clients)
        store._clients[False] = http.Client(timeout=10, fresh=True)
        try:
            v = lambda name, **kw: {"url": "http://127.0.0.1:%d/%s" % (port, name), "version": "1", "date": name,
                                    "size": kw.get("size", 0), "sha256": kw.get("sha256", "")}
            seen = []
            path = store.download(v("a.ipa", size=160000000), lambda done, total: seen.append(total))
            with open(path, "rb") as f:
                self.assertEqual(f.read(), ipa)
            self.assertEqual(seen[-1], len(ipa))
            self.assertEqual(store.download(v("a.ipa", size=160000000), None), path)     # the checked copy again
            good = hashlib.sha256(ipa).hexdigest()
            self.assertTrue(store.download(v("b.ipa", sha256=good.upper()), lambda d, t: None))
            for name, words, kw in (("short.ipa", "broke off", {}), ("cut.ipa", "not a whole IPA", {}),
                                    ("c.ipa", "SHA-256", {"sha256": "00" * 32}),
                                    ("page", "a web page, not an IPA", {"sha256": "00" * 32}),
                                    ("quota", "Google Drive's download limit", {})):
                with self.assertRaisesRegex(RuntimeError, words):
                    store.download(v(name, **kw), lambda d, t: None)
                self.assertFalse(os.path.exists(store.cache_path(v(name, **kw))))
        finally:
            store._clients.clear()
            store._clients.update(old)
            helpers.stop(listener)

    def test_appnest_nightly(self):
        from baristore import update
        self.assertIn("/teefixx/BariStore/main/", update.VERSION_URL)
        self.assertIn("/barismd/BariStore/", store.OWN)
        v = dict(version="4.2.1", downloadURL=store.APPNEST_IPA)
        a = dict(bundleIdentifier="com.kdt.livecontainer", name="LiveContainer", versions=[v],
                 baristore=dict(copy="LiveContainer3", key="ignored"))
        asset = dict(browser_download_url=store.APPNEST_IPA, digest="sha256:" + "a"*64,
                     size=123, updated_at="2026-12-15T10:00:00Z")
        def response(url):
            return {"assets": [asset]} if url == store.APPNEST_RELEASE else {"apps": [a]}
        with Fetches(response):
            apps = store.read_source(store.APPNEST_SOURCE)["apps"]
            self.assertEqual([a["name"] for a in apps], ["AppNest", "AppNest 2", "AppNest 3"])
            self.assertEqual([a["versions"][0]["copy"] for a in apps], ["", "LiveContainer2", "LiveContainer3"])
            for app in apps:
                self.assertEqual(app["key"], "appnest:" + app["bundle_id"])
                version = app["versions"][0]
                self.assertEqual(version["sha256"], "a"*64)
                self.assertEqual(version["url"], store.APPNEST_IPA)
                self.assertTrue(store.newer(version, "4.2.1", "2026-12-01"))
                self.assertFalse(store.newer(version, "4.2.1", asset["updated_at"]))
                self.assertFalse(store.newer(version, "4.2.2", "2026-12-01"))
                self.assertFalse(store.newer(dict(version, source_url=store.OWN), "4.2.1", "2026-12-01"))
            other = store.read_source(store.APPNEST_SOURCE + ".fake")["apps"]
            self.assertEqual(len(other), 1)
            self.assertEqual(other[0]["versions"][0]["copy"], "")
            asset["digest"] = ""
            with self.assertRaises(store.SourceError):
                store.read_source(store.APPNEST_SOURCE)

    def test_a_source_with_one_identifier_many_times(self):
        """Issue 187: each entry is shown; names that differ in version numbers alone are one app, whose newest is its
        update; an app installed before follows its own."""
        def entry(name, version, date, file, id="com.v"):
            return {"name": name, "bundleIdentifier": id, "versions": [
                {"version": version, "date": date, "downloadURL": "https://x/%s.ipa" % file}]}
        src = {"url": "https://s", "name": "S"}
        plus = [entry("Plus (6.0.3) - v21.5", "21.5", "2026-12-22", "p3"), entry("Plus (6.0.2) - v21.4", "21.4", "2026-12-17", "p2")]
        others = [entry("Plus (6.0.2) - iOS 16+", "21.3", "2026-12-20", "p16"), entry("Plus (6.0.2) - iOS 15+", "20.1", "2026-12-20", "p15")]
        _, apps = store.parse_source({"apps": plus + others + [entry("Solo", "1", "2026-01-01", "solo", "com.solo")]}, src)
        keys = [a["key"] for a in apps]
        self.assertEqual(len(set(keys)), 5)
        self.assertEqual((keys[0], keys[2], keys[4]), ("com.v#plus", "com.v#plus-ios-16", "com.solo"))
        self.assertTrue(keys[1].startswith("com.v#plus#"))
        # A newer one: the older takes a key of its own, the app's stays.
        _, later = store.parse_source({"apps": [entry("Plus (6.1) - v21.6", "21.6", "2026-12-30", "p4")] + plus + others}, src)
        self.assertEqual((later[0]["key"], later[1]["key"].startswith("com.v#plus#"), later[2]["key"]),
                         ("com.v#plus", True, keys[1]))
        # One app listed once a version keeps the identifier, as where an app is listed once.
        _, same = store.parse_source({"apps": plus}, src)
        self.assertEqual((same[0]["key"], same[1]["key"].startswith("com.v#")), ("com.v", True))

        def moved(catalog, key, file):
            return store.moved_key(catalog, install.Installed(bundle_id="com.v.T", original_id="com.v", store_key=key,
                                                              source_url="https://x/%s.ipa" % file), "https://s")
        self.assertEqual(moved(apps, "com.v", "p3"), "com.v#plus")
        self.assertEqual(moved(later, "com.v", "p3"), "com.v#plus")         # its newer one is its update
        self.assertEqual(moved(apps, "com.v", "p15"), "com.v#plus-ios-15")
        self.assertIsNone(moved(apps, "com.v", "gone"))                     # not guessed
        self.assertIsNone(moved(apps, "com.v#plus", "p3"))
        self.assertIsNone(moved(apps, "com.v|Own.ipa", "p3"))
        self.assertEqual(moved(same[:1], "com.v#plus", "gone"), "com.v")    # listed once again
        a = app_mod.App()
        a.i["catalog"] = later
        install.save_installed([install.Installed(bundle_id="com.v.T", original_id="com.v", name="Plus", version="21.5",
                                                  store_key="com.v", origin="https://s", source_url="https://x/p3.ipa")])
        self.addCleanup(install.save_installed, [])
        a.move_keys()
        self.assertEqual([u["to"] for u in a.updates()], ["21.6"])

    def test_baristores_own_source(self):
        """BariStore's source (the altsource branch's apps.json, 1.4.3) gives
        its apps as 1.4.2's picks were: their keys, identifiers, copies,
        tracks and warnings."""
        def rel(version, url, **ours):
            v = {"version": version, "date": "2026-12-10", "downloadURL": url, "size": 7, "sha256": "ab"}
            return dict(v, baristore=ours) if ours else v

        stable = rel("3.8.0", "https://x/3.8.0/LiveContainer.ipa",
                     warning="The developers mark this build as outdated and recommend the nightly.")
        nightly = rel("nightly 2026-12-10", "https://x/nightly/LiveContainer.ipa",
                      warning="Nightly builds are pre-release and may be unstable.")
        side = rel("nightly 2026-12-10", "https://x/nightly/SideStore.ipa")
        doc = {"name": "BariStore", "featuredApps": ["com.kdt.livecontainer"], "apps": [
            {"name": "LiveContainer", "bundleIdentifier": "com.kdt.livecontainer", "versions": [stable],
             "releaseChannels": [{"track": "stable", "releases": [stable]}, {"track": "nightly", "releases": [nightly]}],
             "baristore": {"key": "com.kdt.livecontainer|LiveContainer.ipa"}},
            {"name": "LiveContainer + SideStore", "bundleIdentifier": "com.kdt.livecontainer.sidestore",
             "versions": [stable], "baristore": {"key": "com.kdt.livecontainer|LiveContainer+SideStore.ipa",
                                                 "bundleIdentifier": "com.kdt.livecontainer"}},
            {"name": "LiveContainer2", "bundleIdentifier": "com.kdt.LiveContainer2", "versions": [stable],
             "baristore": {"key": "com.kdt.LiveContainer2|LiveContainer.ipa", "copy": "LiveContainer2"}},
            # No stable release: its nightly is AltStore's version, and BariStore's nightly track.
            {"name": "SideStore", "bundleIdentifier": "com.SideStore.SideStore", "versions": [side],
             "releaseChannels": [{"track": "nightly", "releases": [side]}]}]}
        _, apps = store.parse_source(doc, store.source(store.OWN, "BariStore"))
        got = {a["key"]: a for a in apps}
        lc = got["com.kdt.livecontainer|LiveContainer.ipa"]
        self.assertTrue(lc["recommended"])
        self.assertEqual([(v["channel"], v["version"], v["warning"][:16], v["source"], v["source_url"]) for v in lc["versions"]],
                         [("", "3.8.0", "The developers m", "BariStore", store.OWN),
                          ("nightly", "nightly 2026-12-10", "Nightly builds a", "BariStore", store.OWN)])
        self.assertEqual(got["com.kdt.livecontainer|LiveContainer+SideStore.ipa"]["bundle_id"], "com.kdt.livecontainer")
        self.assertFalse(got["com.kdt.livecontainer|LiveContainer+SideStore.ipa"]["recommended"])
        self.assertEqual({v["copy"] for v in got["com.kdt.LiveContainer2|LiveContainer.ipa"]["versions"]}, {"LiveContainer2"})
        self.assertEqual({v["copy"] for v in lc["versions"]}, {""})
        self.assertEqual([(v["channel"], v["warning"][:6]) for v in got["com.SideStore.SideStore"]["versions"]],
                         [("nightly", "A beta")])
        # Another source's `baristore` and featured apps mean nothing.
        _, theirs = store.parse_source(doc, SRC)
        self.assertEqual(sorted(a["key"] for a in theirs), ["com.SideStore.SideStore", "com.kdt.LiveContainer2",
                                                           "com.kdt.livecontainer", "com.kdt.livecontainer.sidestore"])
        self.assertFalse(any(a["recommended"] for a in theirs))

    def test_existing_appnest_badges(self):
        for origin in (store.OLD_APPNEST, store.APPNEST_SOURCE):
            for number, bid in enumerate(("com.kdt.livecontainer", "com.kdt.LiveContainer2", "com.kdt.LiveContainer3"), 1):
                e = install.Installed(original_id=bid, origin=origin)
                self.assertEqual(e.appnest_instance(), number)
                self.assertEqual(e.copy(origin=store.OWN).appnest_instance(), 0)
        e = install.Installed(original_id="com.kdt.livecontainer", source_url=store.APPNEST_IPA,
                              options=install.Options(copy="LiveContainer3"))
        self.assertEqual(e.appnest_instance(), 3)
        self.assertEqual(install.Installed(name="AppNest").appnest_instance(), 0)

    def test_appnest_installed_name_depends_on_source(self):
        bid = "com.kdt.livecontainer"
        old = "LiveContainer (nightly)"
        for origin, url, expected in [(store.APPNEST_SOURCE, "", "AppNest"),
                                      (store.OLD_APPNEST, "", "AppNest"),
                                      ("", store.APPNEST_IPA, "AppNest"),
                                      (store.OWN, "", old), ("", "", old)]:
            entry = install.Installed(bundle_id=bid + ".T", original_id=bid, name=old,
                                      origin=origin, source_url=url)
            install.save_installed([entry])
            try:
                got, = install.installed()
                self.assertEqual((got.name, got.bundle_id), (expected, entry.bundle_id))
            finally:
                os.remove(install.registry_path())

    def test_appnest_existing_installs_follow_official_nightly(self):
        bid = "com.kdt.LiveContainer2"
        install.save_installed([install.Installed(bundle_id=bid + ".T", original_id=bid, store_key=bid,
                                                 origin=store.OLD_APPNEST)])
        try:
            e, = install.installed()
            self.assertEqual((e.origin, e.store_key), (store.APPNEST_SOURCE, "appnest:" + bid))
        finally:
            os.remove(install.registry_path())

    def test_installed_apps_follow_the_picks_to_baristores_source(self):
        entries = [install.Installed(bundle_id="com.kdt.livecontainer.T", store_key="com.kdt.livecontainer|LiveContainer.ipa",
                                     origin="https://github.com/LiveContainer/LiveContainer/releases", channel="stable"),
                   install.Installed(bundle_id="com.kdt.LiveContainer2.T", store_key="com.kdt.LiveContainer2|LiveContainer.ipa",
                                     origin="https://github.com/LiveContainer/LiveContainer/releases", channel="nightly"),
                   install.Installed(bundle_id="com.stremio.pal.T", store_key="com.stremio.pal",
                                     origin="https://gorlev.github.io/stremio-altstore/stremio-ios.json"),
                   install.Installed(bundle_id="com.x.T", store_key="com.x", origin="https://s", channel="stable")]
        install.save_installed(entries)
        try:
            self.assertEqual([(e.origin, e.channel) for e in install.installed()],
                             [(store.OWN, ""), (store.OWN, "nightly"), (store.OWN, ""), ("https://s", "stable")])
        finally:
            os.remove(install.registry_path())


class Sources(unittest.TestCase):
    def test_replace_appnest_fork_once(self):
        old = store.source(store.OLD_APPNEST, "old")
        new = store.source(store.APPNEST_SOURCE, "new")
        for entries in ([old], [old, new], [new, old]):
            store.save_sources(entries)
            urls = [s["url"] for s in store.sources()]
            self.assertEqual(urls.count(store.APPNEST_SOURCE), 1)
            self.assertNotIn(store.OLD_APPNEST, urls)


    def setUp(self):
        clear_sources()

    def tearDown(self):
        clear_sources()

    def test_one_file_under_other_addresses(self):
        raw = "raw.githubusercontent.com/luqmanfadlli/nuviomobile-enhanced/enhanced/store.json"
        for url in ("https://github.com/luqmanfadlli/NuvioMobile-Enhanced/raw/refs/heads/enhanced/store.json",
                    "https://raw.githubusercontent.com/luqmanfadlli/NuvioMobile-Enhanced/refs/heads/enhanced/store.json",
                    "https://raw.githubusercontent.com/LuqmanFadlli/NuvioMobile-Enhanced/enhanced/store.json/",
                    "https://github.com/luqmanfadlli/NuvioMobile-Enhanced/blob/enhanced/store.json?raw=true",
                    " http://raw.githubusercontent.com/luqmanfadlli/NuvioMobile-Enhanced/enhanced/store.json"):
            self.assertEqual(store.address(url), raw, url)
        self.assertEqual(store.address("https://WWW.Example.com/Apps.json/"), "example.com/Apps.json")
        self.assertNotEqual(store.address("https://example.com/apps.json"), store.address("https://example.com/Apps.json"))
        self.assertNotEqual(store.address("https://example.com/a.json?v=1"), store.address("https://example.com/a.json"))

    def test_new_defaults_join_once_and_never_twice(self):
        old = [u for u, _ in store.DEFAULT_SOURCES[1:9]] + store.RETIRED
        mine = [{"url": u, "name": n} for u, n in store.DEFAULT_SOURCES[1:9]] + [
            {"url": "http://ios.armsx2.net/apps.json/", "name": "ARMSX2 iOS"},
            {"url": "https://gorlev.github.io/stremio-altstore/stremio-ios.json", "name": "Stremio"},
            {"url": "https://raw.githubusercontent.com/luqmanfadlli/NuvioMobile-Enhanced/enhanced/store.json",
             "name": "Nuvio Enhanced (Unofficial)"}]
        store.state.write_private(store.state.path("sources.json"), json.dumps(mine))
        store.state.write_private(store.state.path("defaults-seen"), "\n".join(old))
        listed = store.sources()
        # The retired default leaves the list it joined; the new ones join,
        # BariStore's own among them (1.4.3).
        self.assertEqual([s["url"] for s in listed], [store.OWN] + [s["url"] for s in mine if "stremio" not in s["url"]] + [
            "https://raw.githubusercontent.com/NuvioMedia/NuvioMobile/cmp-rewrite/store.json",
            "https://raw.githubusercontent.com/imxieyi/Kernarium/main/sideload/source.json",
            "https://raw.githubusercontent.com/fspecii/LinPad/main/release/source.json"])
        self.assertEqual(store.suggested(listed), [])
        self.assertEqual(store.default_name("https://ios.armsx2.net/apps.json/"), "ARMSX2")
        # BariStore's own is listed first.
        self.assertEqual([(s["url"], s.get("own")) for s in store.sources()][:2],
                         [(store.OWN, True), (mine[0]["url"], None)])
        # Removed, it stays removed, and is suggested; BariStore's too (owner, 1.4.3).
        store.save_sources([s for s in listed if "LinPad" not in s["url"] and not s.get("own")])
        listed = store.sources()
        self.assertFalse(any("LinPad" in s["url"] or s.get("own") for s in listed))
        self.assertEqual([s["name"] for s in store.suggested(listed)], ["BariStore", "LinPad"])
        self.assertEqual([s["url"] for s in store.sources()], [s["url"] for s in listed])
        # Added again by the user, a retired one stays; BariStore's is its own again, first.
        with Fetches(lambda url: doc("Again")):
            store.add(store.RETIRED[0])
            store.add(store.OWN + "/")
        self.assertIn(store.RETIRED[0], [s["url"] for s in store.sources()])
        self.assertTrue(store.sources()[0]["own"])
        self.assertEqual(store.sources()[-1]["url"], store.RETIRED[0])

    def test_one_identifier_is_one_source(self):
        docs = {
            "https://a.example/one.json": {"name": "One", "identifier": "com.one.source", "apps": [
                {"bundleIdentifier": "com.nuvio.media", "name": "Nuvio", "downloadURL": "https://a.example/n.ipa",
                 "version": "1"}]},
            "https://mirror.example/one.json": {"name": "One mirror", "identifier": "com.one.source", "apps": [
                {"bundleIdentifier": "com.nuvio.media", "name": "Nuvio", "downloadURL": "https://m.example/n.ipa",
                 "version": "1"}]},
            "https://b.example/two.json": {"name": "Two", "apps": [
                {"bundleIdentifier": "com.nuvio.media", "name": "Nuvio Enhanced",
                 "downloadURL": "https://b.example/e.ipa", "version": "2"}]},
        }

        with Fetches(docs.get):
            store.save_sources([store.source(u, u, n=k) for k, u in enumerate(docs)])
            catalog, _, listed, _ = store.refresh()
        self.assertEqual([s["url"] for s in listed], ["https://a.example/one.json", "https://b.example/two.json"])
        self.assertEqual(listed[0]["also"], ["https://mirror.example/one.json"])
        self.assertEqual([(v["source"], v.get("app_name")) for v in catalog[0]["versions"]],
                         [("One", None), ("Two", "Nuvio Enhanced")])
        again = store.sources()
        self.assertEqual(store.listed_as(again, "https://mirror.example/one.json/")["url"], "https://a.example/one.json")
        self.assertEqual(again[0]["identifier"], "com.one.source")

    def test_an_app_several_sources_list_keeps_what_each_says(self):
        """One app, a version from each source; each version shows what its own source says (issue 146)."""
        def app(name, version, description, icon, shots=(), **more):
            return dict({"bundleIdentifier": "com.example.app", "name": name, "developerName": name + " team",
                         "localizedDescription": description, "iconURL": icon, "screenshotURLs": list(shots),
                         "versions": [{"version": version, "downloadURL": "https://dl.example/%s.ipa" % version}]}, **more)

        docs = {"https://a.example/s.json": {"name": "A", "apps": [
                    app("Tweak A", "1.0", "Alpha", "https://a.example/i.png", ["https://a.example/1.png"],
                        category="social"),
                    {"bundleIdentifier": "com.only.a", "name": "Only A", "downloadURL": "https://dl.example/o.ipa",
                     "version": "1"}]},
                "https://b.example/s.json": {"name": "B", "apps": [app("Tweak B", "2.0", "Beta", "https://b.example/i.png")]},
                "https://c.example/s.json": {"name": "C", "apps": [app("Tweak C", "1.0", "Gamma", "")]}}
        with Fetches(docs.get):
            store.save_sources([store.source(u, u, n=k) for k, u in enumerate(docs)])
            catalog = {a["key"]: a for a in store.refresh().catalog}
        merged = catalog["com.example.app"]
        # The app itself is still the first source's, as before.
        self.assertEqual((merged["name"], merged["description"], merged["icon"]), ("Tweak A", "Alpha", "https://a.example/i.png"))
        self.assertEqual(sorted(merged["by_source"]), ["https://b.example/s.json", "https://c.example/s.json"])
        shown = {v["source"]: store.as_shown(merged, v) for v in merged["versions"]}
        self.assertEqual({k: (f["name"], f["developer"], f["description"], f["icon"]) for k, f in shown.items()},
                         {"A": ("Tweak A", "Tweak A team", "Alpha", "https://a.example/i.png"),
                          "B": ("Tweak B", "Tweak B team", "Beta", "https://b.example/i.png"),
                          "C": ("Tweak C", "Tweak C team", "Gamma", "https://a.example/i.png")})
        # What a source does not give is the app's: A's screenshots and category for B's version.
        self.assertEqual((shown["B"]["screenshots"], shown["B"]["category"]), (["https://a.example/1.png"], "social"))
        # An app one source lists is as it was, with nothing more kept.
        self.assertNotIn("by_source", catalog["com.only.a"])
        self.assertEqual(store.as_shown(catalog["com.only.a"], catalog["com.only.a"]["versions"][0])["name"], "Only A")
        # A catalog from 1.7.2 has none: each version shows the app's.
        old = {k: x for k, x in merged.items() if k != "by_source"}
        # A source whose own file is gone: what the catalog kept of it, not the first's.
        read = store._from_old_catalog(store.source("https://b.example/s.json", "B"), [merged])["apps"][0]
        self.assertEqual((read["name"], read["description"], len(read["versions"])), ("Tweak B", "Beta", 1))
        self.assertNotIn("by_source", read)
        self.assertEqual(store.as_shown(old, merged["versions"][1])["description"], "Alpha")

    def test_a_source_names_its_icon(self):
        """AltStore's `iconURL`, else ESign's `META.repoIcon`; an https address only."""
        icon = "https://icons.example/s.png"
        for given, wanted in (({"iconURL": icon}, icon), ({"META": {"repoIcon": icon}}, icon),
                              ({"iconURL": "http://icons.example/s.png", "META": {"repoIcon": icon}}, icon),
                              ({}, ""), ({"iconURL": 7}, ""), ({"iconURL": ["x"]}, ""), ({"META": "x"}, ""),
                              ({"iconURL": "http://icons.example/s.png"}, ""), ({"iconURL": "data:image/png,x"}, ""),
                              ({"iconURL": "https://icons.example/a b.png"}, "")):
            self.assertEqual(store.source_icon(given), wanted, given)

        url = "https://a.example/s.json"
        answers = [dict(doc("A", "com.a"), iconURL=icon)]
        # A list and a kept file from 1.7.2 have no icon: none until the source is read again, and no error.
        store.save_sources([store.source(url, "A", n=0)])
        store.keep({"url": url, "name": "A", "identifier": "", "apps": [], "news": [], "at": 0})
        self.assertEqual(store.sources()[0]["icon"], "")
        self.assertEqual(store.build().listed[0]["icon"], "")
        with Fetches(lambda u: answers[0]):
            listed = store.refresh().listed
            self.assertEqual(listed[0]["icon"], icon)
            self.assertEqual(store.sources()[0]["icon"], icon)
            self.assertEqual(store.kept(url)["icon"], icon)
            # A new icon replaces it; one taken away goes.
            answers[0] = dict(doc("A", "com.a"), META={"repoIcon": "https://icons.example/new.png"})
            self.assertEqual(store.refresh().listed[0]["icon"], "https://icons.example/new.png")
            answers[0] = doc("A", "com.a")
            self.assertEqual(store.refresh().listed[0]["icon"], "")
            self.assertNotIn("icon", json.loads(store.state.read_text("sources.json"))[0])
            # Added, imported or turned on again, a source has its icon at once.
            answers[0] = dict(doc("B", "com.b"), iconURL=icon)
            self.assertEqual(store.add("https://b.example/s.json")["icon"], icon)
            store.set_off(url, True)
            store.set_off(url, False, store.read_source(url))
        self.assertEqual(store.sources()[0]["icon"], icon)
        names, _ = store.import_batch([{"url": "https://c.example/s.json", "name": "C", "identifier": "",
                                        "icon": icon, "apps": [], "news": [], "at": 0}])
        self.assertEqual((names, store.sources()[-1]["icon"]), (["C"], icon))

    def test_sources_that_do_not_answer_keep_their_cached_versions(self):
        def version(src, number):
            return {"source": src, "source_url": "https://%s.example/s.json" % src, "channel": "", "version": number,
                    "date": "", "url": "https://%s.example/%s.ipa" % (src, number), "size": 0, "sha256": "",
                    "min_os": "", "notes": "", "warning": ""}

        cached = [{"key": "com.x", "bundle_id": "com.x", "name": "X",
                   "versions": [version("a", "1"), version("b", "1"), version("c", "1")]}]
        store.state.write_private(store.state.path("catalog.json"), json.dumps(cached))

        def answer(url):
            if not url.startswith("https://c."):
                raise http.HttpError("timed out")
            return {"name": "c", "apps": [{"bundleIdentifier": "com.x", "name": "X", "version": "2",
                                           "downloadURL": "https://c.example/2.ipa"}]}

        with Fetches(answer):
            store.save_sources([store.source("https://%s.example/s.json" % n, n, n=k) for k, n in enumerate("abc")])
            catalog, _, listed, _ = store.refresh()
            # Both that did not answer keep theirs; the one that did has only its new one.
            self.assertEqual(sorted((v["source"], v["version"]) for v in catalog[0]["versions"]),
                             [("a", "1"), ("b", "1"), ("c", "2")])
            self.assertEqual([s["error"] for s in listed], ["It did not answer in time."] * 2 + [""])
            # And keep them at the next refresh too, when 1.4.4's catalog is long gone.
            catalog = store.refresh().catalog
        self.assertEqual(sorted((v["source"], v["version"]) for v in catalog[0]["versions"]),
                         [("a", "1"), ("b", "1"), ("c", "2")])

    def test_a_source_is_added_once_it_was_read(self):
        """M2, E9: an address that does not answer, or is no AltSource, is not
        added; why is said in a sentence the page translates."""
        def answer(url):
            if "slow" in url:
                raise http.HttpError("timed out")
            if "nowhere" in url:
                raise http.HttpError("DNS lookup failed for nowhere.example")
            if "page" in url:
                return {"html": True}
            if "gone" in url:
                return None
            return doc("Mine", "com.mine.app", identifier="com.mine.source")

        store.save_sources([])
        with Fetches(answer) as f:
            for url, why in (("http://a.example/s.json", "The address must start with https://"),
                             ("https://a.example/s .json", "The address must start with https://"),
                             ("https://slow.example/s.json", "It did not answer in time."),
                             ("https://nowhere.example/s.json", "Its address could not be found."),
                             ("https://page.example/", "It is not an AltSource."),
                             ("https://gone.example/s.json", "It answered HTTP 404.")):
                with self.assertRaises(store.SourceError, msg=url) as e:
                    store.add(url)
                self.assertEqual(str(e.exception), why)
            self.assertEqual(store.sources(), [])
            s = store.add(" https://mine.example/s.json ")
            self.assertEqual((s["url"], s["name"], s["identifier"]), ("https://mine.example/s.json", "Mine",
                                                                      "com.mine.source"))
            self.assertEqual([x["name"] for x in store.sources()], ["Mine"])
            # Its apps are there before any refresh.
            catalog = store.build().catalog
            self.assertEqual([a["bundle_id"] for a in catalog], ["com.mine.app"])
            asked = len(f.asked)
            for again in ("https://www.mine.example/s.json/", "https://mirror.example/s.json"):
                with self.assertRaises(store.SourceError) as e:
                    store.add(again)
                self.assertEqual(str(e.exception), "You have this source already: Mine.")
            # The same address is not even fetched; another with its identifier is.
            self.assertEqual(len(f.asked), asked + 1)

    def test_the_list_as_a_refresh_ends(self):
        """M1: a source added while a refresh runs stays, with its apps; one
        removed meanwhile does not come back."""
        go, waiting = threading.Event(), threading.Event()

        def answer(url):
            if "slow" in url:
                waiting.set()
                go.wait(10)
            return doc(url.split("//")[1].split(".")[0], "com.%s.app" % url.split("//")[1].split(".")[0])

        with Fetches(answer):
            store.save_sources([store.source("https://slow.example/s.json", "slow", n=0),
                                store.source("https://gone.example/s.json", "gone", n=1)])
            out = []
            t = threading.Thread(target=lambda: out.append(store.refresh()))
            t.start()
            self.assertTrue(waiting.wait(10))
            store.add("https://new.example/s.json")
            store.remove("https://gone.example/s.json")
            go.set()
            t.join(10)
        catalog, _, listed, _ = out[0]
        self.assertEqual([s["url"] for s in listed], ["https://slow.example/s.json", "https://new.example/s.json"])
        self.assertEqual([s["url"] for s in store.sources()], [s["url"] for s in listed])
        self.assertEqual(sorted(a["bundle_id"] for a in catalog), ["com.new.app", "com.slow.app"])
        self.assertEqual(sorted(os.listdir(store.state.path("sources"))),
                         sorted(os.path.basename(store._kept_path(s["url"])) for s in listed))

    def test_off_sources_are_kept_but_not_read_or_shown(self):
        with Fetches(lambda url: doc(url[8], "com.%s.app" % url[8])) as f:
            store.save_sources([store.source("https://%s.example/s.json" % n, n, n=k) for k, n in enumerate("ab")])
            store.refresh()
            off = store.set_off("https://b.example/s.json", True)
            self.assertTrue(off["off"])
            del f.asked[:]
            catalog, _, listed, _ = store.refresh()
            self.assertEqual(f.asked, ["https://a.example/s.json"])
        self.assertEqual([a["bundle_id"] for a in catalog], ["com.a.app"])
        self.assertEqual([(s["name"], s["off"]) for s in store.sources()], [("a", False), ("b", True)])
        store.set_off("https://b.example/s.json", False)
        catalog = store.build().catalog
        self.assertEqual([a["bundle_id"] for a in catalog], ["com.a.app", "com.b.app"])
        with self.assertRaises(store.SourceError):
            store.set_off("https://c.example/s.json", True)

    def test_a_drag_changes_only_the_order_shown(self):
        """The catalog keeps the details of the source added first (its order
        is not the one shown: a drag does not change an app's name)."""
        def answer(url):
            d = doc(url[8], "com.same.app")
            d["apps"][0]["name"] = "Named by " + url[8]
            return d

        with Fetches(answer):
            store.save_sources([store.source("https://%s.example/s.json" % n, n, n=k) for k, n in enumerate("ab")])
            store.refresh()
            store.order(["https://b.example/s.json", "https://a.example/s.json"])
            catalog, _, listed, _ = store.refresh()
        self.assertEqual([s["name"] for s in listed], ["b", "a"])
        self.assertEqual(catalog[0]["name"], "Named by a")
        # One a drag did not name keeps its place after those it did.
        store.order(["https://a.example/s.json"])
        self.assertEqual([s["name"] for s in store.sources()], ["a", "b"])

    def test_a_list_it_cannot_fully_read(self):
        """M11: what it cannot read in the list is left out, the rest kept."""
        store.state.write_private(store.state.path("sources.json"), json.dumps([
            {"url": "https://a.example/s.json", "name": "A", "n": 3, "off": "yes", "also": "x"},
            "https://b.example/s.json", {"url": 7}, {"url": "ftp://c.example/s.json"}, {"name": "D"},
            {"url": "https://e.example/s.json", "n": True}, {"url": "https://A.example/s.json/"}]))
        store.state.write_private(store.state.path("defaults-seen"), "\n".join(u for u, _ in store.DEFAULT_SOURCES))
        self.assertEqual([(s["url"], s["name"], s["n"], s["off"], s["also"]) for s in store.sources()],
                         [("https://a.example/s.json", "A", 3, False, []),
                          ("https://e.example/s.json", "e.example", 5, False, [])])
        store.state.write_private(store.state.path("sources.json"), "{not json")
        self.assertEqual(len(store.sources()), len(store.DEFAULT_SOURCES))


class Install(unittest.TestCase):
    def test_livecontainer_url_round_trips(self):
        url = install.livecontainer_certificate_url(bytes([0xFB, 0xFF, 0xBF, 0x00, 0x3E]), "a b&c")
        self.assertEqual(url, "livecontainer://certificate?cert=%2B%2F%2B%2FAD4%3D&password=a%20b%26c")
        pw = install.p12_password()
        self.assertEqual(len(pw), 10)
        self.assertTrue(all(c.isascii() and c.isalnum() and c not in "lo01i" for c in pw))

    def test_livecontainer_url_carries_a_usable_p12(self):
        d = helpers.scratch("lc")
        key_path, cert_path = os.path.join(d, "k.pem"), os.path.join(d, "c.der")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj",
                        "/CN=Apple Development: Test/OU=TEAMID1234", "-days", "1", "-outform", "DER",
                        "-keyout", key_path, "-out", cert_path], check=True, capture_output=True)
        from cryptography.hazmat.primitives.serialization import load_pem_private_key
        with open(key_path, "rb") as f:
            key = load_pem_private_key(f.read(), None, crypto.BACKEND)
        with open(cert_path, "rb") as f:
            der = f.read()
        password = install.p12_password()
        data = p12.pkcs12(der, key, password, "BariStore")
        url = install.livecontainer_certificate_url(data, password)
        query = url[len("livecontainer://certificate?"):]
        field = lambda name: urllib.parse.unquote(next(kv[len(name) + 1:] for kv in query.split("&")
                                                     if kv.startswith(name + "=")))
        self.assertEqual(field("password"), password)
        self.assertEqual(base64.b64decode(field("cert")), data)
        path = os.path.join(d, "lc.p12")
        with open(path, "wb") as f:
            f.write(data)
        out = subprocess.run(["openssl", "pkcs12", "-in", path, "-passin", "pass:" + password, "-nodes"],
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue("OU = TEAMID1234" in out.stdout or "OU=TEAMID1234" in out.stdout)

    def test_new_app_ids_never_take_an_apps_place(self):
        self.assertEqual(install.fresh_identifier("com.a.b", "T1", []), "com.a.b.T1")
        self.assertEqual(install.fresh_identifier("com.a.b", "T1", ["com.x.y.T1"]), "com.a.b.T1")
        self.assertEqual(install.fresh_identifier("com.a.b", "T1", ["com.a.b.T1"]), "com.a.b2.T1")
        self.assertEqual(install.fresh_identifier("com.a.b.T1", "T1", ["com.a.b.T1", "com.a.b2.T1"]), "com.a.b3.T1")

    def test_custom_app_ids(self):
        self.assertEqual(install.custom_identifier(" com.me.app ", "T1"), "com.me.app.T1")
        self.assertEqual(install.custom_identifier("com.me.app.T1", "T1"), "com.me.app.T1")
        for bad in ("app", ".com.me", "com..me", "com.me.", "com.me/app", "com.me app", ""):
            with self.assertRaises(install.InstallError, msg=bad):
                install.custom_identifier(bad, "T1")

    def test_app_id_names(self):
        name = lambda main, ident=None: install.app_id_name("com.a.b", main, ident or main, "Delta", "T1")
        self.assertEqual(name("com.a.b.T1"), "Delta")
        self.assertEqual(name("com.a.b3.T1"), "Delta")
        self.assertEqual(name("com.a.b.T1", "com.a.b.T1.widget"), "Delta")
        self.assertEqual(name("com.me.x.T1"), "XC com me x")
        self.assertEqual(name("com.a.bc.T1"), "XC com a bc")
        self.assertEqual(name("com.me.x.T1", "com.me.x.T1.widget"), "XC com me x widget")
        self.assertEqual(portal.clean_name(name("com.me-1.x.T1")), "XC com me 1 x")

    def test_copies_share_livecontainers_group(self):
        install.save_installed([])
        with self.assertRaises(install.InstallError):
            install.livecontainer_group("T1")
        install.save_installed([install.Installed(bundle_id="com.kdt.livecontainer.T1", kind=install.LIVECONTAINER)])
        self.assertEqual(install.livecontainer_group("T1"), "group.com.kdt.livecontainer.T1")
        self.assertEqual(install.groups_for("com.kdt.livecontainer", "T1", _Signed()),
                         [install.livecontainer_group("T1")])
        install.save_installed([install.Installed(bundle_id="com.kdt.livecontainer.T1",
                                                  kind=install.LIVECONTAINER_SIDESTORE)])
        self.assertEqual(install.livecontainer_group("T1"), "group.com.SideStore.SideStore.T1")
        # LiveContainer + SideStore came with both stores' (issue 156): the one its apps are in stays first.
        with patch.object(install, "has_sidestore_framework", return_value=True):
            self.assertEqual(install.groups_for("com.kdt.livecontainer", "T1", _Signed()),
                             ["group.com.SideStore.SideStore.T1", "group.com.rileytestut.AltStore.T1"])
        install.save_installed([])

    def test_kinds_of_old_entries(self):
        e = install.Installed(bundle_id="com.kdt.livecontainer.T", original_id="com.kdt.livecontainer",
                              name="LiveContainer", source_url="https://github.com/LiveContainer/LiveContainer/"
                                                               "releases/download/nightly/LiveContainer.ipa")
        self.assertEqual(install.guess_kind(e), install.LIVECONTAINER)
        e.source_url = e.source_url.replace("LiveContainer.ipa", "LiveContainer+SideStore.ipa")
        self.assertEqual(install.guess_kind(e), install.LIVECONTAINER_SIDESTORE)
        e.original_id = "dev.whetstone.jitprobe"
        self.assertEqual(install.guess_kind(e), "")
        e.original_id = "com.rileytestut.AltStore.Beta"
        self.assertEqual(install.guess_kind(e), "")
        self.assertTrue(not install.reads_pairing_file(install.LIVECONTAINER)
                        and install.reads_pairing_file(install.LIVECONTAINER_SIDESTORE))


class FakePortal:
    """The developer portal's answers an install needs: App IDs it adds and
    each one's profile, with Increased Memory Limit once asked for."""

    def __init__(self, cert):
        self.cert, self.added, self.profiles, self.memory, self.groups = cert, [], [], set(), {}
        self.given = {}

    def group_ids(self, team, groups):
        return {g: "grp-" + g for g in groups if "refused" not in g}

    def assign_groups(self, team, app, group_ids):
        self.groups[app.identifier] = [i[4:] for i in group_ids]
        return True

    def add_app_id(self, team, identifier, name):
        self.added.append(identifier)
        return portal.AppId("id-" + identifier, identifier, name, {}, int(time.time()) + 7 * 86400)

    def capabilities(self, team):
        return {"com.apple.developer.healthkit": "HEALTHKIT", "com.apple.developer.healthkit.access": "HEALTHKIT",
                "com.apple.developer.associated-domains": "ASSOCIATED_DOMAINS", bundle.APP_GROUPS: "APP_GROUPS",
                install.INCREASED_MEMORY: "INCREASED_MEMORY_LIMIT"}

    def add_capabilities(self, team, app, names):
        self.given[app.identifier] = list(names)
        if "INCREASED_MEMORY_LIMIT" in names:
            self.memory.add(app.identifier)
        return names

    def profile(self, team, app, watch=False):
        self.profiles.append(app.identifier)
        ents = {"application-identifier": "%s.%s" % (team, app.identifier), "keychain-access-groups": [team + ".*"],
                "get-task-allow": True, "com.apple.developer.team-identifier": team}
        if app.identifier in self.memory:
            ents[install.INCREASED_MEMORY] = True
        if "HEALTHKIT" in self.given.get(app.identifier, ()):
            ents["com.apple.developer.healthkit"] = True
        if "ASSOCIATED_DOMAINS" in self.given.get(app.identifier, ()):
            ents["com.apple.developer.associated-domains"] = "*"
        if app.identifier in self.groups:
            ents[bundle.APP_GROUPS] = self.groups[app.identifier]
        d = {"AppIDName": app.name, "Entitlements": ents, "DeveloperCertificates": [self.cert],
             "ExpirationDate": datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=7)}
        return b"\x30\x80" + plistlib.dumps(d) + b"\x00\x00"


def bundle_of(folder):
    return type("Bundle", (), {"dir": folder})()


class WatchApp(unittest.TestCase):
    """An app with an Apple Watch app: the paired watches are registered before the watch app's profile is asked for,
    as one for watchOS. Without a watch, or a watch app, all is as for any extension."""
    MAIN, WATCH = "Payload/A.app", "Payload/A.app/Watch/W.app"

    def sign(self, dirs, session="session", watches=("W-1",), error=None, main_profile=False, wanted=True, bare=False):
        ident, _, _ = helpers.identity()
        cert = type("Cert", (), {"der": ident.leaf, "key": ident.key, "serial": "5E21A1", "machine_id": ""})()
        path, files = os.path.join(helpers.scratch("watch-app"), "a.ipa"), []
        for d in dirs:
            info = {"CFBundleIdentifier": "com.a" + (".watch" if d == self.WATCH else ""), "CFBundleExecutable": "E"}
            files += [(d + "/Info.plist", plistlib.dumps(info), 0o644), (d + "/E", helpers.macho(0x8000), 0o755)]
        helpers.make_ipa(path, files)
        calls = []

        class Portal(FakePortal):
            def ensure_device(self, team, udid, name, watch=False):
                calls.append(("device", udid, watch))
                if error:
                    raise error
                return True

            def profile(self, team, app, watch=False):
                calls.append(("profile", app.identifier, watch))
                return super().profile(team, app)
        ctx = install.Context(None, None, portal.Team("TEAMID1234", "Team", "Individual", True), "UDID", "Device",
                              session, lambda *a: "Cancel")
        with patch.object(install.portal_mod, "Portal", lambda *a: Portal(cert.der)), \
                patch.object(install, "chain_for", lambda leaf: []), \
                patch.object(install.services, "paired_watches", return_value=list(watches)) as asked:
            got = install.prepare_and_sign(ctx, [install.Shared(cert, [], [])], path,
                                           install.Options(main_profile=main_profile, watch_app=wanted,
                                                           remove_extensions=bare),
                                           lambda s: None, lambda s, p: None)
        return got, calls, asked.call_count

    def test_the_watch_is_registered_first(self):
        widget = self.MAIN + "/PlugIns/P.appex"
        for dirs, main_profile in (([self.MAIN, self.WATCH], False), ([self.MAIN, widget, self.WATCH], True)):
            got, calls, _ = self.sign(dirs, main_profile=main_profile)
            self.assertEqual(calls[0], ("device", "W-1", True))
            self.assertEqual(sorted(calls[1:]), [("profile", "com.a.TEAMID1234", False),
                                                 ("profile", "com.a.TEAMID1234.watch", True)])
            self.assertEqual(got.ids[self.WATCH], "com.a.TEAMID1234.watch")
            self.assertTrue(got.for_watch)
            with zipfile.ZipFile(got.path) as z:
                profile = bundle.profile_plist(z.read(self.WATCH + "/embedded.mobileprovision"))
            self.assertEqual(profile["Entitlements"]["application-identifier"], "TEAMID1234.com.a.TEAMID1234.watch")

    def test_no_watch_app_asks_nothing(self):
        got, calls, asked = self.sign([self.MAIN])
        self.assertEqual((got.for_watch, calls, asked), (None, [("profile", "com.a.TEAMID1234", False)], 0))

    def test_no_watch_takes_no_app_id(self):
        for more in ({"watches": ()}, {"session": ["com.b"]}):
            got, calls, _ = self.sign([self.MAIN, self.WATCH], main_profile=True, **more)
            self.assertEqual((got.for_watch, calls), (False, [("profile", "com.a.TEAMID1234", False)]))

    def test_only_when_asked_for(self):
        """Without Install on Apple Watch an app with a watch app takes no App ID more, and no watch is looked for."""
        got, calls, asked = self.sign([self.MAIN, self.WATCH], main_profile=True, wanted=False)
        self.assertEqual((got.for_watch, calls, asked), (None, [("profile", "com.a.TEAMID1234", False)], 0))
        self.assertTrue(install.Options.of(install.Options(watch_app=True).json()).watch_app)
        self.assertNotIn("watch_app", install.Options().json())

    def test_beside_the_other_options(self):
        """Use main profile keeps the other extensions on one App ID; Remove extensions takes the watch app out, and
        nothing is said or asked about a watch then."""
        widget = self.MAIN + "/PlugIns/P.appex"
        main, watch = ("profile", "com.a.TEAMID1234", False), ("profile", "com.a.TEAMID1234.watch", True)
        for main_profile, profiles in ((True, 2), (False, 3)):
            got, calls, _ = self.sign([self.MAIN, widget, self.WATCH], main_profile=main_profile)
            asked = [c for c in calls if c[0] == "profile"]
            self.assertEqual((len(asked), main in asked, watch in asked), (profiles, True, True))
        for main_profile in (True, False):
            got, calls, asked = self.sign([self.MAIN, widget, self.WATCH], main_profile=main_profile, bare=True)
            self.assertEqual((got.for_watch, calls, asked), (None, [main], 0))

    def test_too_few_app_ids_names_the_watch(self):
        own = [bundle_of(self.MAIN), bundle_of(self.WATCH)]
        self.assertEqual(install.fewer(own, install.Options(watch_app=True, main_profile=True)),
                         " Install on Apple Watch needs more of them.")
        self.assertEqual(install.fewer(own, install.Options()), " Use main profile needs only one.")
        self.assertEqual(install.fewer(own[:1], install.Options()), "")

    def test_a_watch_that_cannot_be_registered(self):
        got, calls, _ = self.sign([self.MAIN, self.WATCH], error=portal.PortalError("full", 35))
        self.assertTrue(got.size)
        self.assertIn(("profile", "com.a.TEAMID1234.watch", True), calls)


class MainProfile(unittest.TestCase):
    """Use main profile (issues 26-28; SideStore's "Keep App Extensions (Use
    Main Profile)", AltSign's signing): the app's App ID alone is registered,
    and its profile signs every extension, each under its identifier, with
    the app's application-identifier."""
    TEAM = "TEAMID1234"
    MAIN, WIDGET, SHARE = "Payload/A.app", "Payload/A.app/PlugIns/W.appex", "Payload/A.app/PlugIns/S.appex"

    @classmethod
    def setUpClass(cls):
        ident, _, _ = helpers.identity()
        cls.cert = type("Cert", (), {"der": ident.leaf, "key": ident.key, "serial": "5E21A1", "machine_id": ""})()
        info = lambda id_, exe: plistlib.dumps({"CFBundleIdentifier": id_, "CFBundleExecutable": exe,
                                                "CFBundleShortVersionString": "1.0"})
        cls.ipa = os.path.join(helpers.scratch("main-profile"), "a.ipa")
        helpers.make_ipa(cls.ipa, [(cls.MAIN + "/Info.plist", info("com.a", "A"), 0o644),
                                   (cls.MAIN + "/A", helpers.macho(0x8000), 0o755),
                                   (cls.WIDGET + "/Info.plist", info("com.a.widget", "W"), 0o644),
                                   (cls.WIDGET + "/W", helpers.macho(0x8000), 0o755),
                                   (cls.SHARE + "/Info.plist", info("com.a.share", "S"), 0o644),
                                   (cls.SHARE + "/S", helpers.macho(0x8000), 0o755)])

    def setUp(self):
        self.portal = FakePortal(self.cert.der)
        saved = install.portal_mod.Portal, install.chain_for
        install.portal_mod.Portal = lambda gs, account, tv=False: self.portal
        install.chain_for = lambda leaf_info: []   # a self-signed certificate: no Apple chain
        self.addCleanup(lambda: (setattr(install.portal_mod, "Portal", saved[0]),
                                 setattr(install, "chain_for", saved[1])))

    def sign(self, opts, existing=(), on_device=(), previous=None, reuse=None):
        team = portal.Team(self.TEAM, "Team", "Individual", True)
        ctx = install.Context(None, None, team, "UDID", "Device", None, lambda *a: "Cancel", reuse, previous)
        holder = [install.Shared(self.cert, list(existing), list(on_device))]
        return install.prepare_and_sign(ctx, holder, self.ipa, opts, lambda s: None, lambda s, p: None)

    def test_an_app_keeps_its_own_groups(self):
        """An app that came signed with app groups gets them all under this
        team, as AltStore and SideStore give them (issue 156), without one
        Apple refuses: iSH and LinPad find their container by the group in
        their own entitlements."""
        ident = helpers.identity()[0]
        came = lambda groups: codesign.sign_macho(helpers.macho(0x8000), codesign.Target(
            "x", {bundle.APP_GROUPS: groups}), ident)
        info = lambda id_, exe: plistlib.dumps({"CFBundleIdentifier": id_, "CFBundleExecutable": exe,
                                                "CFBundleShortVersionString": "1.0"})
        for groups, wanted in ((["group.com.valentinneagu.ish.arm64", "group.b"],
                                ["group.com.valentinneagu.ish.arm64." + self.TEAM, "group.b." + self.TEAM]),
                               (["x", "group.b." + self.TEAM, "group.b"], ["group.b." + self.TEAM]),
                               (["group.refused", "group.b"], ["group.b." + self.TEAM]),
                               (["group.refused"], None), (["x", "group."], None)):
            self.portal = FakePortal(self.cert.der)
            d = helpers.scratch("groups")
            self.addCleanup(helpers.rmtree, d)
            self.ipa = os.path.join(d, "a.ipa")
            helpers.make_ipa(self.ipa, [(self.MAIN + "/Info.plist", info("com.a", "A"), 0o644),
                                        (self.MAIN + "/A", came(groups), 0o755),
                                        (self.WIDGET + "/Info.plist", info("com.a.widget", "W"), 0o644),
                                        (self.WIDGET + "/W", helpers.macho(0x8000), 0o755)])
            prepared = self.sign(install.Options())
            main = "com.a." + self.TEAM
            self.assertEqual(self.portal.groups, {main: wanted, main + ".widget": wanted} if wanted else {})
            with zipfile.ZipFile(prepared.path) as z:
                for d, exe in ((self.MAIN, "A"), (self.WIDGET, "W")):
                    ents = plistlib.loads(helpers.blob_at(z.read(d + "/" + exe), 5)[8:])
                    self.assertEqual(ents.get(bundle.APP_GROUPS), wanted, d)
                    self.assertEqual(plistlib.loads(z.read(d + "/Info.plist")).get("ALTAppGroups"), wanted, d)

    def test_one_app_id_signs_the_extensions(self):
        prepared = self.sign(install.Options(increased_memory=True, main_profile=True))
        main = "com.a." + self.TEAM
        self.assertEqual((self.portal.added, self.portal.profiles), ([main], [main]))
        self.assertEqual(prepared.ids, {self.MAIN: main, self.WIDGET: main + ".widget", self.SHARE: main + ".share"})
        self.assertTrue(prepared.increased_memory)
        with zipfile.ZipFile(prepared.path) as z:
            profile = z.read(self.MAIN + "/embedded.mobileprovision")
            for d, exe, ident in ((self.MAIN, "A", main), (self.WIDGET, "W", main + ".widget"),
                                  (self.SHARE, "S", main + ".share")):
                self.assertEqual(z.read(d + "/embedded.mobileprovision"), profile, d)
                self.assertEqual(plistlib.loads(z.read(d + "/Info.plist"))["CFBundleIdentifier"], ident)
                ents = plistlib.loads(helpers.blob_at(z.read(d + "/" + exe), 5)[8:])
                self.assertEqual(ents["application-identifier"], "%s.%s" % (self.TEAM, main), d)
                self.assertEqual(ents["com.apple.developer.team-identifier"], self.TEAM)
                # Increased Memory Limit is the app's: its extensions do not ask for it.
                self.assertEqual(install.INCREASED_MEMORY in ents, d == self.MAIN, d)

    def test_more_memory_for_the_extension_that_runs_apps(self):
        """An extension with an App ID of its own that came signed with a memory entitlement (LiveContainer's LiveProcess)
        gets it as the app does; another does not, nor does any while the option is off (issue 140)."""
        ident = helpers.identity()[0]
        came = codesign.sign_macho(helpers.macho(0x8000), codesign.Target("x", {install.INCREASED_MEMORY: True}), ident)
        with zipfile.ZipFile(self.ipa) as z:
            files = [(n, came if n == self.SHARE + "/S" else z.read(n), 0o755) for n in z.namelist()]
        d = helpers.scratch("more-memory")
        self.addCleanup(helpers.rmtree, d)
        self.ipa = os.path.join(d, "a.ipa")
        helpers.make_ipa(self.ipa, files)
        main = "com.a." + self.TEAM
        for opts, wanted in ((install.Options(increased_memory=True), {main, main + ".share"}),
                             (install.Options(increased_memory=True, main_profile=True), {main}),
                             (install.Options(), set())):
            self.portal = FakePortal(self.cert.der)
            self.sign(opts)
            self.assertEqual(self.portal.memory, wanted)

    def test_what_it_came_signed_with_is_asked_for(self):
        """The capabilities an app and its extensions came signed with are turned on for the App ID whose profile signs
        them (issue 175: Apple Health); one built unsigned says it in its Info.plist; nothing is asked for the others."""
        ident, health, domains = helpers.identity()[0], "com.apple.developer.healthkit", "com.apple.developer.associated-domains"
        came = lambda ents: codesign.sign_macho(helpers.macho(0x8000), codesign.Target("x", ents), ident)
        info = lambda id_, exe, **more: plistlib.dumps(dict({"CFBundleIdentifier": id_, "CFBundleExecutable": exe}, **more))
        main = "com.a." + self.TEAM
        app = came({domains: ["applinks:a.com"], "get-task-allow": True})
        for binary, more, widget, opts, given in (
                (app, {}, came({health: True}), install.Options(), {main: ["ASSOCIATED_DOMAINS"], main + ".widget": ["HEALTHKIT"]}),
                (app, {}, came({health: True}), install.Options(main_profile=True), {main: ["ASSOCIATED_DOMAINS", "HEALTHKIT"]}),
                (app, {}, came({health: False}), install.Options(increased_memory=True),
                 {main: ["INCREASED_MEMORY_LIMIT", "EXTENDED_VIRTUAL_ADDRESSING", "ASSOCIATED_DOMAINS"]}),
                (helpers.macho(0x8000), {"NSHealthShareUsageDescription": "x"}, helpers.macho(0x8000), install.Options(),
                 {main: ["HEALTHKIT"]}),
                (came({"get-task-allow": True}), {"NSHealthShareUsageDescription": "x"}, helpers.macho(0x8000), install.Options(), {})):
            self.portal = FakePortal(self.cert.der)
            d = helpers.scratch("capabilities")
            self.addCleanup(helpers.rmtree, d)
            self.ipa = os.path.join(d, "a.ipa")
            helpers.make_ipa(self.ipa, [(self.MAIN + "/Info.plist", info("com.a", "A", **more), 0o644), (self.MAIN + "/A", binary, 0o755),
                                        (self.WIDGET + "/Info.plist", info("com.a.widget", "W"), 0o644), (self.WIDGET + "/W", widget, 0o755)])
            prepared = self.sign(opts)
            self.assertEqual(self.portal.given, given)
            with zipfile.ZipFile(prepared.path) as z:
                ents = plistlib.loads(helpers.blob_at(z.read(self.MAIN + "/A"), 5)[8:])
            self.assertEqual(ents.get(health, False), "HEALTHKIT" in given.get(main, []))
            self.assertEqual(ents.get(domains), ["applinks:a.com"] if binary is app else None)
        # Apple's list of capabilities does not come: the app is installed without.
        self.portal = FakePortal(self.cert.der)
        self.portal.capabilities = lambda team: (_ for _ in ()).throw(portal.PortalError("no"))
        self.assertEqual((self.sign(install.Options()).main_id, self.portal.given), (main, {}))

    def test_an_app_id_for_each_without_it(self):
        prepared = self.sign(install.Options())
        main = "com.a." + self.TEAM
        self.assertEqual(sorted(self.portal.added), sorted([main, main + ".widget", main + ".share"]))
        with zipfile.ZipFile(prepared.path) as z:
            ents = plistlib.loads(helpers.blob_at(z.read(self.WIDGET + "/W"), 5)[8:])
        self.assertEqual(ents["application-identifier"], "%s.%s.widget" % (self.TEAM, main))

    def test_a_free_team_with_one_app_id_left(self):
        nine = [portal.AppId("x%d" % n, "com.x%d.%s" % (n, self.TEAM), "X", {}, 1) for n in range(9)]
        apps = [a.identifier for a in nine]
        with self.assertRaises(install.InstallError) as e:
            self.sign(install.Options(), nine, apps)
        self.assertIn("this app needs 3, 1 of 10 are left", str(e.exception))
        self.assertTrue(str(e.exception).endswith(" Use main profile needs only one."))
        self.assertEqual(self.sign(install.Options(main_profile=True), nine, apps).main_id, "com.a." + self.TEAM)
        # A reused App ID: the extensions go under it, on its profile.
        free = portal.AppId("old", "com.old." + self.TEAM, "Old", {}, 1)
        prepared = self.sign(install.Options(main_profile=True), [free], reuse=install.Reuse(free.identifier))
        self.assertEqual(prepared.ids[self.WIDGET], free.identifier + ".widget")
        self.assertEqual(self.portal.profiles[-1], free.identifier)
        self.assertNotIn(free.identifier + ".widget", self.portal.added)

    def test_kept_and_refreshed_with_the_one_profile(self):
        o = install.Options.of(install.Options(main_profile=True).json())
        self.assertTrue(o.main_profile)
        self.assertFalse(install.Options.of({"remove_extensions": False}).main_profile, "installed before 1.3.4")
        main = "com.a." + self.TEAM
        e = install.Installed(bundle_id=main, team=self.TEAM, cert_serial=self.cert.serial, options=o,
                              ids={self.MAIN: main, self.WIDGET: main + ".widget"})
        self.assertTrue(e.signing_options().main_profile)
        sent = []
        saved = services.install_profile
        services.install_profile = lambda session, profile: sent.append(profile)
        self.addCleanup(setattr, services, "install_profile", saved)
        sh = install.Shared(self.cert, [portal.AppId("id", main, "A", {}, 1)], [main])
        out = install.install_profiles(lambda: None, install.fetch_profiles(self.portal, self.TEAM, [e], sh, lambda s: None), lambda s: None, self.TEAM)
        self.assertEqual(out[0][0], "ok")
        self.assertEqual((self.portal.profiles, len(sent)), ([main], 1))
        # Without it each extension's App ID is wanted: one gone needs the full refresh.
        e.options = install.Options()
        self.assertEqual(install.install_profiles(lambda: None, install.fetch_profiles(self.portal, self.TEAM, [e], sh, lambda s: None), lambda s: None, self.TEAM)[0][0], "full")

    def test_expired_local_app_without_ipa(self):
        from unittest.mock import patch
        main = "com.a." + self.TEAM
        entry = install.Installed(bundle_id=main, team=self.TEAM, cert_serial=self.cert.serial,
                                  expires=1, ipa_path="", source_url="")
        sh = install.Shared(self.cert, [portal.AppId("id", main, "A", {}, 1)], [main])
        def refresh():
            fetched = install.fetch_profiles(self.portal, self.TEAM, [entry], sh, lambda s: None)
            return install.install_profiles(lambda: None, fetched, lambda s: None, self.TEAM)[0]
        with patch.object(services, "install_profile") as send:
            self.assertEqual(refresh()[0], "ok")
            send.assert_called_once()
            sh.app_ids.clear()
            self.assertEqual(refresh()[2], install.APP_ID_EXPIRED)
            with self.assertRaisesRegex(app_mod.TaskError, "Add IPA"):
                app_mod.App().resign(app_mod.Job(None, None, None, "", ""), entry)

    def test_the_app_on_the_device_is_looked_at_first(self):
        """Issue 127: new profiles do nothing for an app another tool installed again, or that is signed with what
        they do not have. What the device does not say, or cannot be signed again, stops no refresh."""
        from unittest.mock import patch
        main = "com.a." + self.TEAM
        sh = install.Shared(self.cert, [portal.AppId("id", main, "A", {}, 1)], [main])
        group = {bundle.APP_GROUPS: ["group.x"]}
        vpn = {"com.apple.developer.networking.vpn.api": ["allow-vpn"]}
        there = dict(CFBundleIdentifier=main, CFBundleShortVersionString="1", CFBundleVersion="2", Path="/here")
        full = lambda why: ("full", why)
        for name, app, kept, again, said in (
                ("as BariStore left it", {}, True, True, "ok"), ("no folder known", {"Path": None}, True, True, "ok"),
                ("another tool's", {"Path": "/there"}, True, True, full(install.REPLACED)),
                ("another tool's, no IPA", {"Path": "/there"}, False, True, "ok"),
                ("another tool's, Apple out of reach", {"Path": "/there"}, True, False, "ok"),
                ("another tool's other version", {"Path": "/there", "CFBundleVersion": "3"}, True, True, "ok"),
                ("a group", {"Entitlements": group}, True, True, full(install.INVALID)),
                ("a capability", {"Entitlements": vpn}, False, True, full(install.INVALID)),
                ("nothing more", {"Entitlements": {"get-task-allow": True, "keychain-access-groups": ["x"]}}, True, True, "ok"),
                ("not listed", None, True, True, "ok")):
            entry = install.Installed(bundle_id=main, team=self.TEAM, cert_serial=self.cert.serial, path="/here",
                                      ipa_path=__file__ if kept else "", ipa_version="1", ipa_build="2")
            fetched = install.fetch_profiles(self.portal, self.TEAM, [entry], sh, lambda s: None)
            with self.subTest(name), patch.object(services, "install_profile") as send, \
                    patch.object(services, "installed_apps", return_value=[] if app is None else [dict(there, **app)]):
                out = install.install_profiles(lambda: None, fetched, lambda s: None, self.TEAM, [entry], again)[0]
                self.assertEqual("ok" if out[0] == "ok" else (out[0], out[2]), said)
                self.assertEqual(send.call_count, 1 if said == "ok" else 0)
        with patch.object(services, "install_profile"), \
                patch.object(services, "installed_apps", side_effect=services.ServiceError("no")):
            self.assertEqual(install.install_profiles(lambda: None, fetched, lambda s: None, self.TEAM, [entry])[0][0], "ok")

    def test_restore_local_id_without_ipa(self):
        from unittest.mock import patch
        main = "com.local." + self.TEAM
        group = "group." + main
        entry = install.Installed(bundle_id=main, original_id="com.local", team=self.TEAM, name="A",
                                  expires=1, cert_serial=self.cert.serial, increased_memory=True,
                                  profile_groups={main: [group]})
        sh = install.Shared(self.cert, [], [main])
        def refresh():
            fetched = install.fetch_profiles(self.portal, self.TEAM, [entry], sh, lambda s: None)
            return install.install_profiles(lambda: None, fetched, lambda s: None, self.TEAM)[0]
        with patch.object(services, "install_profile") as send:
            self.assertEqual(refresh()[0], "ok")
            self.assertEqual(self.portal.added, [main])
            self.assertEqual(self.portal.groups, {main: [group]})
            # One of its groups gone from the App ID: given again beside the one it still has.
            entry.profile_groups = {main: [group, "group.b"]}
            self.assertEqual(refresh()[0], "ok")
            self.assertEqual(self.portal.groups, {main: [group, "group.b"]})
            self.assertIn(main, self.portal.memory)
            self.assertEqual(refresh()[0], "ok")
            self.assertEqual(self.portal.added, [main])
            sh.app_ids.clear()
            entry.cert_serial = "revoked"
            self.assertEqual(refresh()[2], install.ANOTHER_CERTIFICATE)
            self.assertEqual(send.call_count, 3)
            entry.cert_serial = self.cert.serial
            with patch.object(self.portal, "add_app_id", side_effect=portal.PortalError("limit")):
                self.assertEqual(refresh()[2], install.APP_ID_EXPIRED)
            self.assertEqual(send.call_count, 3)

    def test_asked_when_ios_refuses_it(self):
        main = "com.a." + self.TEAM
        entry = install.Installed(name="A", bundle_id=main, ids={self.MAIN: main, self.WIDGET: main + ".widget"})
        job = type("Job", (), {"enterprise": None, "cellular": False, "shared": [install.Shared(self.cert, [], [])]})()
        asked = []

        def store(answer):
            def ask(kind, title, message, options):
                asked.append((title, message, options))
                return answer(options)
            return type("Store", (), {"ask": staticmethod(ask)})()

        refused = services.ServiceError("install failed: ApplicationVerificationFailed Failed to verify code "
                                        "signature of A.app/PlugIns/W.appex : 0xe8008016 (The executable was "
                                        "signed with invalid entitlements.)")
        mp = install.Options(increased_memory=True, main_profile=True)
        decide = lambda answer, error=refused, opts=mp: app_mod.App.main_profile_refused(
            store(answer), job, error, opts, entry)
        each = decide(lambda o: o[0])
        self.assertEqual(asked[-1], ("Main profile refused", "iOS refused A with its extensions on the main profile.",
                                     ["An App ID for each extension (1 more)", "Install without extensions",
                                      "Cancel"]))
        self.assertEqual((each.main_profile, each.remove_extensions, each.increased_memory), (False, False, True))
        bare = decide(lambda o: o[1])
        self.assertEqual((bare.main_profile, bare.remove_extensions), (False, True))
        self.assertIsNone(decide(lambda o: None), "no page: the refusal stands")
        self.assertIsNone(decide(lambda o: "Cancel"))
        n = len(asked)
        # Not asked: a refusal of another kind, an upload that failed, no main profile.
        self.assertIsNone(decide(lambda o: o[0], services.ServiceError("install failed: APIInternalError Failed to "
                                                                       "unarchive journal entry data")))
        self.assertIsNone(decide(lambda o: o[0], services.ServiceError("afc: write failed")))
        self.assertIsNone(decide(lambda o: o[0], refused, install.Options(main_profile=False)))
        self.assertEqual(len(asked), n)

        # The next try keeps the App ID and identifiers of the refused one, and a new app stays new.
        tries = []

        def prepare(job_, ipa, opts, reuse, e, new):
            tries.append((opts.main_profile, e.bundle_id, new))
            return app_mod.Ready(e, None, opts, new, None)

        def put(job_, ready):
            if len(tries) == 1:
                fresh.bundle_id, fresh.ids = main, {self.MAIN: main, self.WIDGET: main + ".widget"}
                raise refused
            return "A is installed."

        fresh = install.Installed(name="A")
        me = type("Store", (), {"_prepare": staticmethod(prepare), "_put": staticmethod(put),
                                "install_ready": app_mod.App.install_ready,
                                "beside_refused": staticmethod(lambda *a: None), "main_profile_refused": staticmethod(
            lambda job_, error, opts, e: app_mod.App.main_profile_refused(store(lambda o: o[0]), job_, error, opts,
                                                                          e))})()
        self.assertEqual(app_mod.App.sign_and_install(me, job, self.ipa, mp, install.Reuse(), fresh),
                         "A is installed.")
        self.assertEqual(tries, [(True, "", True), (False, main, True)])

class _Signed:
    """LiveContainer's IPA as it comes signed, without SideStore's framework, for groups_for."""
    files = {}

    def signed_app_groups(self):
        return ["group.com.rileytestut.AltStore", "group.com.SideStore.SideStore"]


class Labels(unittest.TestCase):
    def test_app_id_labels(self):
        ids = [portal.AppId(i, i, n, {}, 0) for i, n in (
            ("com.rileytestut.AltStore.T", "AltStore"), ("com.rileytestut.AltStore.T.Widget", "HuskWidget"),
            ("com.kdt.livecontainer.T", "LiveContainer"), ("com.kdt.livecontainer.T.Share", "LCShare"),
            ("com.SideStore.SideStore.T", "SideStore"), ("com.SideStore.SideStore.T.AltWidget", "AltWidget"))]
        apps = [("com.rileytestut.AltStore.T", "Husk"), ("com.kdt.livecontainer.T", "LiveContainer")]
        entries = [install.Installed(bundle_id="com.rileytestut.AltStore.T", original_id="com.leviidev.Husk")]
        rows = [(r["title"], r["note"], r["app"]) for r in app_mod.label_app_ids(ids, apps, entries)]
        self.assertEqual(rows, [("AltStore", "used by Husk", "Husk"),
                                ("Husk", "created under the AltStore App ID", "Husk"),
                                ("LiveContainer", "", "LiveContainer"),
                                ("LiveContainer", "extension", "LiveContainer"),
                                ("SideStore", "", ""),
                                ("AltWidget", "under SideStore", "")])


OLD_MAC = "<MacBookPro13,3> <Mac OS X;10.12.6;16G29> <com.apple.AuthKit/1 (com.apple.akd/1.0)>"


class Anisette(unittest.TestCase):
    def info(self, c, ua):
        return {"client_info": c, "user_agent": ua}

    def test_claims_on_a_macos_library_server(self):
        adv = self.info(OLD_MAC, "akd/1.0 CFNetwork/811.5.4 Darwin/16.7.0")
        self.assertEqual(anisette.claim_info(anisette.ADVERTISED, adv), adv)
        self.assertEqual(anisette.claim_info(anisette.CURRENT_MAC, adv)["client_info"],
                         anisette.CURRENT_MAC_CLIENT_INFO)
        for c in anisette.CLAIMS:
            self.assertIsNotNone(anisette.Anisette.for_claim("https://example.invalid", adv, c))

    def test_a_windows_server_is_only_itself(self):
        adv = self.info("<PC> <Windows;6.2(0,0);9200> <com.apple.AuthKit/1 (com.apple.iTunes/12.12.4.1)>",
                        "akd/1.0 CFNetwork/808.1.4")
        self.assertIsNotNone(anisette.Anisette.for_claim("https://example.invalid", adv, anisette.ADVERTISED))
        self.assertIsNone(anisette.Anisette.for_claim("https://example.invalid", adv, anisette.CURRENT_MAC))

    def test_android_library_is_recognised(self):
        self.assertTrue(anisette.android_adi(self.info(
            "<MacBookPro13,2> <macOS;13.1;22C65> <com.apple.AuthKit/1 (com.apple.dt.Xcode/3594.4.19)>", "")))
        self.assertTrue(anisette.android_adi(self.info("<Pixel 6> <Android;12;0> <com.apple.AuthKit/1 (com.apple.akd/1.0)>", "")))
        self.assertFalse(anisette.android_adi(self.info(OLD_MAC, "")))

    def test_baristores_source_not_answering_keeps_the_picks(self):
        """The first run of 1.4.3 with BariStore's source not answering: 1.4.2's
        picks, cached, stay, as that source's."""
        clear_sources()
        pick = {"source": "BariStore", "source_url": "https://github.com/LiveContainer/LiveContainer/releases",
                "channel": "stable", "version": "3.8.0", "date": "", "url": "https://x/LiveContainer.ipa", "size": 0,
                "sha256": "", "min_os": "", "notes": "", "warning": "", "copy": ""}
        store.state.write_private(store.state.path("catalog.json"), json.dumps([
            {"key": "com.kdt.livecontainer|LiveContainer.ipa", "bundle_id": "com.kdt.livecontainer",
             "name": "LiveContainer", "featured": True, "recommended": True, "versions": [pick]}]))

        def get(c, url, accept):
            raise http.HttpError("timed out")

        saved = store.get
        store.get = get
        try:
            # 1.4.2's list: BariStore's source joins it, once.
            store.save_sources([])
            store.state.write_private(store.state.path("defaults-seen"),
                                      "\n".join(u for u, _ in store.DEFAULT_SOURCES if u != store.OWN))
            catalog, _, listed, _ = store.refresh()
        finally:
            store.get = saved
            clear_sources()
        self.assertEqual([(a["key"], [v["source_url"] for v in a["versions"]]) for a in catalog],
                         [("com.kdt.livecontainer|LiveContainer.ipa", [store.OWN])])
        self.assertTrue(listed[0]["own"] and listed[0]["error"])


class News(unittest.TestCase):
    """A source's news, as AltStore and SideStore show it (1.4.0)."""

    def test_parsed_newest_first(self):
        doc = {"news": [{"title": "Old", "date": "2026-01-02", "identifier": "o", "url": "javascript:x"},
                        {"title": " ", "date": "2026-12-01"},
                        {"title": "New", "caption": " Out now ", "date": "2026-12-01T10:00:00Z",
                         "tintColor": "#FF8800", "imageURL": "https://i/x.png", "url": "https://n/1",
                         "appID": "com.x", "localized": {"tr": {"title": " Yeni ", "caption": "Çıktı"},
                                                         "ja": {"title": " "}, "es": "Nuevo"}}]
                + [{"title": "N%d" % n, "date": "2025-01-%02d" % (n + 1)} for n in range(12)]}
        out = store.parse_news(doc, "S", "https://s")
        self.assertEqual(len(out), store.NEWS_PER_SOURCE)
        self.assertEqual([n["title"] for n in out[:2]], ["New", "Old"])
        self.assertEqual({k: out[0][k] for k in ("id", "caption", "tint", "url", "apps", "source", "source_url")},
                         {"id": "New", "caption": "Out now", "tint": "FF8800", "url": "https://n/1", "apps": ["com.x"],
                          "source": "S", "source_url": "https://s"})
        self.assertEqual(out[0]["localized"], {"tr": {"title": "Yeni", "caption": "Çıktı"}})
        self.assertEqual((out[1]["id"], out[1]["url"], out[1]["localized"], out[1]["apps"]), ("o", "", {}, []))
        self.assertEqual(store.parse_news({"apps": []}, "S", "https://s"), [])

    def test_baristores_stories_name_more_apps(self):
        """A story of BariStore's source names every app it is about; another
        source's `baristore` is not read."""
        doc = {"news": [{"title": "New apps", "date": "2026-12-11", "appID": "com.a",
                         "baristore": {"apps": ["com.b", "com.a", " ", 3, "com.c"]}}]}
        self.assertEqual(store.parse_news(doc, "BariStore", store.OWN)[0]["apps"], ["com.a", "com.b", "com.c"])
        self.assertEqual(store.parse_news(doc, "S", "https://s")[0]["apps"], ["com.a"])
        doc["news"][0].update(appID="", baristore={"apps": "com.b"})
        self.assertEqual(store.parse_news(doc, "BariStore", store.OWN)[0]["apps"], [])

    def test_a_source_that_does_not_answer_keeps_its_news(self):
        clear_sources()
        store.state.write_private(store.state.path("catalog.json"), "[]")
        store.state.write_private(store.state.path("news.json"), json.dumps([
            {"title": "Kept", "date": "2026-01-01", "source_url": "https://a.example/s.json"},
            {"title": "Gone", "date": "2026-01-01", "source_url": "https://b.example/s.json"}]))

        def answer(url):
            if url.startswith("https://a.") or url == store.OWN:
                raise http.HttpError("timed out")
            return {"name": "b", "apps": [], "news": [{"title": "Fresh", "date": "2026-02-01"}]}

        try:
            with Fetches(answer):
                store.save_sources([store.source("https://%s.example/s.json" % n, n, n=k) for k, n in enumerate("ab")])
                store.refresh()
            self.assertEqual([n["title"] for n in store.cached_news()], ["Fresh", "Kept"])
        finally:
            clear_sources()


class Portal(unittest.TestCase):
    def test_csr_verifies_with_openssl(self):
        path = os.path.join(helpers.scratch("csr"), "csr.pem")
        with open(path, "w") as f:
            f.write(portal.build_csr(crypto.rsa_generate()))
        out = subprocess.run(["openssl", "req", "-in", path, "-noout", "-verify", "-subject"], capture_output=True,
                             text=True)
        text = out.stdout + out.stderr
        self.assertIn("verify OK", text)
        self.assertIn("BariStore", text)

    def test_free_and_paid_teams(self):
        team = lambda kind, ms: {"type": kind, "memberships": [{"name": n} for n in ms]}
        self.assertTrue(portal.is_free(team("Individual", ["Xcode Free Provisioning Program"])))
        self.assertTrue(portal.is_free(team("Individual", [])))
        self.assertFalse(portal.is_free(team("Individual", ["Apple Developer Program"])))
        self.assertFalse(portal.is_free(team("Individual", ["Apple Developer Program", "Xcode Free Provisioning Program"])))
        self.assertFalse(portal.is_free(team("Company/Organization", [])))

    def test_reads_are_asked_again(self):
        # Issue 29: what only reads is asked again when the network or
        # Apple's server fails; what changes something is not.
        answers, slept = [], []

        class Reply:
            def __init__(self, status, text):
                self.status, self.text = status, text

            def read(self):
                return self.text

        class Http:
            def post(self, url, headers, body):
                a = answers.pop(0)
                if isinstance(a, Exception):
                    raise a
                return a

        class Gs:
            http = Http()

            def portal_headers(self):
                return type("H", (), {"pairs": lambda self: []})()

            def base_headers(self, json):
                return {}

        account = type("A", (), {"xcode_token": "t", "adsid": "d"})()
        p = portal.Portal(Gs(), account)
        ok = Reply(200, plistlib.dumps({"resultCode": 0, "appIds": []}))
        saved = portal.time.sleep
        portal.time.sleep = slept.append
        try:
            answers[:] = [http.HttpError("timed out"), Reply(503, b"<html>"), ok]
            self.assertEqual(p.call("listAppIds", "T")["appIds"], [])
            self.assertEqual(slept, list(portal.RETRY_WAITS))
            answers[:] = [http.HttpError("timed out")] * 3
            with self.assertRaises(portal.PortalError):
                p.call("listTeams")
            answers[:] = [http.HttpError("timed out"), ok]
            with self.assertRaises(portal.PortalError):
                p.call("addAppId", "T")
            self.assertEqual(len(answers), 1)
        finally:
            portal.time.sleep = saved

    def test_more_memory_is_one_request(self):
        """Increased Memory Limit alone took Extended Virtual Addressing off an App ID that had it (issue 140): both are
        named at once, and the first alone only where Apple refuses the other (a free team)."""
        sent, answers = [], []

        class Http:
            def patch(self, url, headers, body):
                sent.append([c["relationships"]["capability"]["data"]["id"] for c in
                             json.loads(body)["data"]["relationships"]["bundleIdCapabilities"]["data"]])
                status = answers.pop(0)
                return type("R", (), {"status": status, "ok": status < 300, "read": lambda self: b"no"})()

        p = portal.Portal(type("Gs", (), {"http": Http()})(), None)
        p._headers = dict
        app = portal.AppId("1", "com.a.T", "A", {}, 0)
        both = ["INCREASED_MEMORY_LIMIT", "EXTENDED_VIRTUAL_ADDRESSING"]
        three = both + ["HEALTHKIT"]
        for names, given, asked, taken in (
                (both, [200], [both], both), (both, [403, 200], [both, both[:1]], both[:1]),
                (three, [403, 200, 403, 200], [three, both[:1], both, [both[0], "HEALTHKIT"]], [both[0], "HEALTHKIT"]),
                (both, [403, 409, 409], [both, both[:1], both[1:]], []), (both[:1], [403], [both[:1]], [])):
            answers[:], sent[:] = given, []
            self.assertEqual(p.add_capabilities("T", app, names), taken)
            self.assertEqual((sent, answers), (asked, []))

    def test_the_capabilities_listed(self):
        """Which capability puts an entitlement in the profile, as the developer services list them."""
        asked, reply = [], [json.dumps({"data": [
            {"id": "HEALTHKIT", "attributes": {"entitlements": [{"profileKey": "com.apple.developer.healthkit"}]}},
            {"id": "GAME_CENTER", "attributes": {"entitlements": None}}]}).encode()]

        class Http:
            def post(self, url, headers, body):
                asked.append((url.rsplit("/", 1)[1], headers["X-HTTP-Method-Override"], json.loads(body)["teamId"]))
                return type("R", (), {"status": 200, "read": lambda self: reply[0]})()

        p = portal.Portal(type("Gs", (), {"http": Http()})(), None)
        p._headers = dict
        self.assertEqual(p.capabilities("T"), {"com.apple.developer.healthkit": "HEALTHKIT"})
        self.assertEqual(asked, [("capabilities", "GET", "T")])
        for reply[0] in (b"<html>", b'{"errors": []}', b"[]"):
            with self.assertRaises(portal.PortalError):
                p.capabilities("T")

    def test_an_apple_tv_is_asked_for_as_one(self):
        """What registers a device and makes a profile names tvOS; the list of devices holds every kind."""
        sent = {}

        class Gs:
            class http:
                def post(url, headers, body):
                    sent[url.split("/ios/")[1].split(".")[0]] = plistlib.loads(body).get("subPlatform")
                    return type("Reply", (), {"status": 200, "read": lambda _: plistlib.dumps(
                        {"resultCode": 0, "devices": [], "provisioningProfile": {"encodedProfile": b"p"}})})()

            def portal_headers(self):
                return type("H", (), {"pairs": lambda self: []})()

            def base_headers(self, json):
                return {}
        account = type("A", (), {"xcode_token": "t", "adsid": "d"})()
        for tv, said in ((True, "tvOS"), (False, None)):
            p = portal.Portal(Gs(), account, tv)
            p.ensure_device("T", "UDID", "Living Room")
            p.profile("T", portal.to_app_id({"appIdId": "1", "identifier": "a.b"}))
            self.assertEqual(sent, {"listDevices": None, "addDevice": said, "downloadTeamProvisioningProfile": said})

    def test_an_apple_watch_is_asked_for_as_one(self):
        """The iOS service, told watchOS: a watch is registered once, and its app's profile names it."""
        sent, known = [], []

        class Gs:
            class http:
                def post(url, headers, body):
                    body = plistlib.loads(body)
                    sent.append((url.split("/ios/")[1].split(".")[0], body.get("DTDK_Platform"), body.get("subPlatform")))
                    if "deviceNumber" in body:
                        known.append({"deviceNumber": body["deviceNumber"]})
                    return type("Reply", (), {"status": 200, "read": lambda _: plistlib.dumps(
                        {"resultCode": 0, "devices": known, "provisioningProfile": {"encodedProfile": b"p"}})})()

            def portal_headers(self):
                return type("H", (), {"pairs": lambda self: []})()

            def base_headers(self, json):
                return {}
        p = portal.Portal(Gs(), type("A", (), {"xcode_token": "t", "adsid": "d"})())
        self.assertTrue(p.ensure_device("T", "0000-WATCH", "Watch", watch=True))
        self.assertFalse(p.ensure_device("T", "0000-watch", "Watch", watch=True))
        p.profile("T", portal.to_app_id({"appIdId": "1", "identifier": "a.b"}), watch=True)
        self.assertEqual(sent, [(e, "watchos", None) for e in (
            "listDevices", "addDevice", "listDevices", "downloadTeamProvisioningProfile")])

    def test_names_are_cleaned(self):
        self.assertEqual(portal.clean_name("LiveContainer+SideStore"), "LiveContainer SideStore")
        self.assertEqual(portal.clean_name("!!!"), "BariStore App")


class Small(unittest.TestCase):
    def test_long_logs_keep_their_last_lines(self):
        path = os.path.join(helpers.scratch("log"), "log.txt")
        text = "".join("line %d\n" % n for n in range(300000))
        with open(path, "w") as f:
            f.write(text)
        log.trim(path)
        with open(path) as f:
            kept = f.read()
        self.assertTrue(400000 < len(kept) <= log.TRIMMED)
        self.assertTrue(kept.startswith("line ") and kept.endswith("line 299999\n") and text.endswith(kept))

    def test_second_factor_ways(self):
        listed = {"trustedPhoneNumbers": [{"id": 3, "pushMode": "voice", "numberWithDialCode": "+90 (•••) •••-••12"},
                                          {"id": 2, "pushMode": "sms", "nonFTEU": True}],
                  "authenticationType": "hsa2"}
        ways = gsa.ways_of(listed)
        self.assertEqual(ways.numbers, [(3, "+90 (•••) •••-••12", True), (2, "your trusted number", False)])
        self.assertFalse(ways.no_devices)
        nothing = gsa.ways_of({"noTrustedDevices": True})
        self.assertEqual((nothing.numbers, nothing.no_devices), ([], True))
        menu = gsa.prompt(("phone", 2, False), ways, "That code was wrong. Try again.")
        self.assertEqual(menu.message, "That code was wrong. Try again. Enter the code Apple texted to your trusted number.")
        self.assertEqual([v for v, _ in menu.options], ["call:3", "text:2", "call:2", "devices", "again"])
        self.assertEqual(gsa.answer_of("call:3"), ("way", ("phone", 3, True)))
        self.assertEqual(gsa.answer_of("text:2"), ("way", ("phone", 2, False)))
        self.assertEqual(gsa.answer_of("devices"), ("way", gsa.DEVICES))
        self.assertEqual(gsa.answer_of("again"), ("again",))
        self.assertEqual(gsa.answer_of(" 123-456 "), ("code", "123456"))
        refused = {"serviceErrors": [{"code": "-28248", "title": "Verification Failed",
                                      "message": "Verification codes can't be sent to this phone number at this time."}]}
        self.assertEqual(gsa.service_error(refused), (
            "-28248", "Verification Failed: Verification codes can't be sent to this phone number at this time."))
        self.assertIsNone(gsa.service_error(None))

    def test_redirects_chunks_gzip_and_kept_connections(self):
        import gzip
        listener = socket.create_server(("127.0.0.1", 0))
        port = listener.getsockname()[1]

        def serve():
            for connections in (1, 2):
                conn, _ = listener.accept()
                threading.Thread(target=answer, args=(conn, connections), daemon=True).start()

        def answer(conn, connections):
            with conn:
                f = conn.makefile("rb")
                while True:
                    line = f.readline()
                    if not line:
                        break
                    path, length = line.split(b" ")[1].decode(), 0
                    while True:
                        h = f.readline()
                        if h == b"\r\n":
                            break
                        if h.lower().startswith(b"content-length:"):
                            length = int(h.split(b":")[1])
                    body = f.read(length)
                    if path == "/old":
                        conn.sendall(b"HTTP/1.1 302 Found\r\nLocation: /new\r\nContent-Length: 0\r\n\r\n")
                    elif path == "/new":
                        packed = gzip.compress(b"hello, unpacked")
                        a, b = packed[:len(packed) // 2], packed[len(packed) // 2:]
                        out = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nContent-Encoding: gzip\r\n\r\n"
                        for part in (a, b):
                            out += b"%x\r\n" % len(part) + part + b"\r\n"
                        conn.sendall(out + b"0\r\n\r\n")
                    else:
                        reply = b"%s %d %s" % (body, connections, path.encode())
                        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(reply) + reply)

        t = threading.Thread(target=serve, daemon=True)
        t.start()
        c = http.Client(timeout=10)
        r = c.get("http://127.0.0.1:%d/old" % port)
        self.assertEqual((r.status, r.text()), (200, "hello, unpacked"))
        r = c.post("http://127.0.0.1:%d/echo" % port, body=b"posted")
        self.assertEqual(r.text(), "posted 1 /echo")        # still the first connection
        r = http.Client(timeout=10, fresh=True).get("http://127.0.0.1:%d/x" % port)
        self.assertEqual(r.text(), " 2 /x")
        helpers.done(c)
        t.join(5)
        listener.close()

    def test_a_kept_connection_the_server_dropped(self):
        # One the server (or the network) closed while it was idle is not
        # taken again: a new one is made at once (1.4.0-alpha.5).
        listener = socket.create_server(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        accepted, done = [], threading.Event()

        def serve():
            for n in (1, 2):
                conn, _ = listener.accept()
                accepted.append(n)
                with conn, conn.makefile("rb") as f:
                    while f.readline() not in (b"\r\n", b""):
                        pass
                    reply = b"%d" % n
                    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 1\r\n\r\n" + reply)
                    if n == 2:
                        done.wait(5)

        t = threading.Thread(target=serve, daemon=True)
        t.start()
        c = http.Client(timeout=10)
        self.assertEqual(c.get("http://127.0.0.1:%d/a" % port).text(), "1")
        for _ in range(50):
            if len(accepted) == 1 and http._dropped(c._idle[("http", "127.0.0.1", port, None)][0][0]):
                break
            time.sleep(0.05)
        self.assertTrue(http._dropped(c._idle[("http", "127.0.0.1", port, None)][0][0]))
        self.assertEqual(c.get("http://127.0.0.1:%d/b" % port).text(), "2")
        self.assertFalse(http._dropped(c._idle[("http", "127.0.0.1", port, None)][0][0]))
        helpers.done(c)
        done.set()
        t.join(5)
        listener.close()



class Http(unittest.TestCase):
    """What the client does with answers and proxies that are not as they should be."""

    def server(self, *answers):
        """Its port and the heads it is sent; each connection gets the next answer, then its end."""
        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)
        heads = []

        def serve():
            for answer in answers:
                conn, _ = listener.accept()
                with conn, conn.makefile("rb") as f:
                    head = b""
                    while not head.endswith(b"\r\n\r\n"):
                        head += f.readline()
                    heads.append(head.decode())
                    conn.sendall(answer)
        threading.Thread(target=serve, daemon=True).start()
        return listener.getsockname()[1], heads

    def test_an_answer_cut_short_is_no_answer(self):
        import gzip
        # No more of an answer than asked for is unpacked, however small it was sent.
        bomb = gzip.compress(bytes(50 << 20))
        r = http.Response.__new__(http.Response)
        r.raw = type("Raw", (), {"read1": lambda s, n, d=io.BytesIO(bomb): d.read(n), "length": 0, "will_close": True,
                                 "close": lambda s: None})()
        r._conn, r._release, r._done, r._inflating = None, None, False, False
        r._inflate = zlib.decompressobj(47)
        self.assertLessEqual(len(r.read(3 << 20)), 4 << 20)
        whole = 0
        while piece := r.chunk():
            whole += len(piece)
        self.assertEqual(whole, 47 << 20)
        packed = gzip.compress(b"x" * 1000)
        cut = (b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\nhalf",
               b"HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\n\r\n" + packed[:-9])
        port, _ = self.server(*cut, b"HTTP/1.1 200 OK\r\n\r\nwhole")
        c = http.Client(timeout=5)
        for _ in cut:
            with self.assertRaisesRegex(http.HttpError, "broke off"):
                c.get("http://127.0.0.1:%d/" % port).read()
        self.assertEqual(c.get("http://127.0.0.1:%d/" % port).read(), b"whole", "no length: the end is the end")

    def test_addresses(self):
        port, heads = self.server(
            b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n",
            b"HTTP/1.1 302 Found\r\nLocation: /\xc4\xb1 b\r\nContent-Length: 0\r\n\r\n",
            b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n",
            b"HTTP/1.1 302 Found\r\nLocation: https://host:99999/\r\nContent-Length: 0\r\n\r\n")
        c, at = http.Client(timeout=5, fresh=True), "http://127.0.0.1:%d" % port
        c.get(at + "/My App-ı%20.ipa?a=b&c").read()
        c.get(at + "/moved").read()
        self.assertEqual([h.split()[1] for h in heads], ["/My%20App-%C4%B1%20.ipa?a=b&c", "/moved", "/%C4%B1%20b"])
        for url in (at + "/bad", "https://host:99999/", "https://[bad", "https://host:8a/x"):
            with self.assertRaisesRegex(http.HttpError, "not a web address"):
                c.get(url)

    def test_one_bad_address_does_not_stop_the_others(self):
        from unittest.mock import patch
        self.addCleanup(store.save_sources, store.sources())
        store.save_sources([store.source("https://[bad/a.json", "Bad")])
        with patch.object(store, "client", lambda: http.Client(timeout=5)):
            store.refresh()
        self.assertEqual([s["error"] for s in store.with_errors(store.sources())], ["It could not be reached."])

    def test_a_proxy(self):
        from unittest.mock import patch
        self.assertEqual(http.proxy_address("192.168.1.5:7890"), ("http", "192.168.1.5", 7890, None, None))
        self.assertEqual(http.proxy_address("http://me:p%40ss@host.example:1/"), ("http", "host.example", 1, "me", "p@ss"))
        self.assertEqual(http.proxy_address("socks5h://[::1]"), ("socks5", "::1", 1080, None, None))
        for bad in ("socks4://127.0.0.1:1", "https://host:1", "host:port", "http://", "a b:1", "host:1/path",
                    "socks5://%s:x@host" % ("u" * 256)):
            with self.assertRaises(ValueError):
                http.proxy_address(bad)
        self.addCleanup(state.save_settings, {"proxy": "", "proxy_on": False})
        port, heads = self.server(*[b"HTTP/1.1 407 No\r\n\r\n"] * 2)
        with patch.dict(os.environ, {"https_proxy": "http://127.0.0.1:1"}):
            state.save_settings({"proxy": "me:pw@127.0.0.1:%d" % port, "proxy_on": True})     # before the environment's
            with self.assertRaisesRegex(http.ProxyError, "it refused: HTTP/1.1 407") as e:
                http.Client(timeout=5).get("https://source.example/")
            with self.assertRaisesRegex(http.ProxyError, "it refused"):
                http.websocket("wss://source.example/", 5)
            self.assertEqual(store.why(e.exception), http.PROXY_USER)
            for head in heads:
                self.assertTrue(head.startswith("CONNECT source.example:443 "))
                self.assertIn("Proxy-Authorization: Basic bWU6cHc=\r\n", head)
            self.assertIsNone(http.proxy_for("http", "127.0.0.1"), "the running store is asked straight")
            state.save_settings({"proxy_on": False})
            self.assertEqual(http.proxy_for("https", "source.example"), ("http", "127.0.0.1", 1, None, None))
        with patch.dict(os.environ, {"all_proxy": "socks5://127.0.0.1:2"}):
            self.assertEqual(http.proxy_for("https", "source.example"), ("socks5", "127.0.0.1", 2, None, None))

    def test_through_a_proxy(self):
        """A whole request through each kind, the server's name left to the proxy; a SOCKS5 one with a password."""
        self.addCleanup(state.save_settings, {"proxy": "", "proxy_on": False})
        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)
        asked = []

        def serve():
            for kind in ("http", "socks", "socks+password", "socks refused"):
                conn, _ = listener.accept()
                with conn, conn.makefile("rb") as f:
                    head = lambda: b"".join(iter(f.readline, b"\r\n"))
                    if kind == "http":
                        asked.append(head().split(b"\r\n")[0])
                        conn.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                    else:
                        asked.append(f.read(2 + f.peek(2)[1]))
                        if kind == "socks+password":
                            conn.sendall(b"\5\2")
                            asked.append(f.read(len(b"\1\2me\3p:w")))
                            conn.sendall(b"\1\0")
                        else:
                            conn.sendall(b"\5\0")
                        asked.append(f.read(5 + len("source.example") + 2))
                        if kind == "socks refused":
                            conn.sendall(b"\5\4\0\1" + bytes(6))
                            continue
                        conn.sendall(b"\5\0\0\3\3abc" + bytes(2))
                    asked.append(head().split(b"\r\n")[0])
                    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nhi")
        threading.Thread(target=serve, daemon=True).start()
        at, c = "127.0.0.1:%d" % listener.getsockname()[1], http.Client(timeout=5)
        to, get = b"\5\1\0\3\x0esource.example\0\x50", b"GET /a HTTP/1.1"
        for proxy in (at, "socks5://" + at, "socks5://me:p%3Aw@" + at):
            state.save_settings({"proxy": proxy, "proxy_on": True})
            self.assertEqual(c.get("http://source.example/a").read(), b"hi")
        with self.assertRaisesRegex(http.HttpError, "it refused: host unreachable"):
            c.get("http://source.example/a")
        self.assertEqual(asked, [b"CONNECT source.example:80 HTTP/1.1", get, b"\5\1\0", to, get,
                                 b"\5\2\0\2", b"\1\2me\3p:w", to, get, b"\5\2\0\2", to])

    def test_set_in_options(self):
        from unittest.mock import patch
        a = app_mod.App()
        a.refresh_catalog = lambda: None
        self.addCleanup(state.save_settings, {"proxy": "", "proxy_on": False})
        kept = lambda: (state.settings()["proxy"], state.settings()["proxy_on"])
        invalid = "Enter an HTTP or SOCKS5 proxy"
        with patch.object(http, "try_proxy", return_value=[True, True]) as tried:
            self.assertEqual(a.set_proxy("http", " 10.0.0.2:8080 ", "", ""), "The proxy is connected.")
            tried.assert_called_once_with("http://10.0.0.2:8080")
            self.assertEqual(kept(), ("http://10.0.0.2:8080", True))
            a.set_proxy("socks5", "10.0.0.2:1080", "me", "p:w@")
            self.assertEqual(kept()[0], "socks5://me:p%3Aw%40@10.0.0.2:1080")
            self.assertEqual(a.snapshot()["settings"]["proxy"],
                             {"on": True, "kind": "socks5", "server": "10.0.0.2:1080", "user": "me"})
            a.set_proxy("http", "socks5://you:pw@[fd00::1]:9", "", "")  # a whole address
            self.assertEqual(kept()[0], "socks5://you:pw@[fd00::1]:9")
            for bad in ("", "12345678", "10.0.0.2", "https://10.0.0.2:8080", "10.0.0.2:x"):
                with self.assertRaisesRegex(app_mod.TaskError, invalid):
                    a.set_proxy("http", bad, "", "")
            a.turn_proxy(False)
            self.assertEqual(kept(), ("socks5://you:pw@[fd00::1]:9", False))
            self.assertIsNone(http.proxy_for("https", "source.example"))
            a.turn_proxy(True)
            self.assertTrue(kept()[1])
            tried.return_value = [False, True]
            self.assertIn("GitHub does not answer", a.turn_proxy(True))
            # Turned off while it was tried: it stays off.
            def off(address):
                self.assertEqual((a.i["proxy_check"]["busy"], a.i["proxy_check"]["server"]), (True, "[fd00::1]:9"))
                a.turn_proxy(False)
                return [True, True]
            tried.side_effect = off
            with self.assertRaisesRegex(app_mod.TaskError, "Cancelled"):
                a.turn_proxy(True)
            self.assertFalse(kept()[1])
            self.assertIsNone(a.i["proxy_check"])
        # One that does not connect changes nothing.
        with socket.create_server(("127.0.0.1", 0)) as s:
            closed = "127.0.0.1:%d" % s.getsockname()[1]
        with self.assertRaisesRegex(app_mod.TaskError, "The proxy could not be reached"):
            a.set_proxy("http", closed, "me", "s3cr3t")
        self.assertEqual(kept(), ("socks5://you:pw@[fd00::1]:9", False))
        # Kept for the page opened again; its password is not.
        self.assertEqual(a.snapshot()["proxy_check"], {"on": True, "kind": "http", "server": closed, "user": "me",
                                                       "busy": False, "error": http.PROXY_GONE})
        a.turn_proxy(False, forget=True)
        self.assertEqual((kept(), a.snapshot()["settings"]["proxy"]), (("", False), None))

    def test_a_proxy_is_tried_first(self):
        """Only a TLS answer from the real server counts; what is wrong is said."""
        self.assertEqual(len(http.PROXY_TRIED), 2)
        for answer, said in ((b"HTTP/1.1 407 Who\r\n\r\n", http.PROXY_USER), (b"HTTP/1.1 404 Not Found\r\n\r\n", http.PROXY_KIND),
                             (b"HTTP/1.1 502 Bad\r\n\r\n", http.PROXY_CLOSED), (b"", http.PROXY_KIND),
                             (b"SSH-2.0-x\r\n\r\n", http.PROXY_KIND), (b"HTTP/1.1 200 OK\r\n\r\nnot TLS", http.PROXY_CLOSED)):
            port, heads = self.server(answer, answer)
            with self.assertRaises(http.ProxyError) as e:
                http.try_proxy("http://127.0.0.1:%d" % port, 5)
            self.assertEqual(e.exception.said, said, answer)
            self.assertEqual(sorted(h.split()[1] for h in heads), ["gsa.apple.com:443", "raw.githubusercontent.com:443"])
        listener = socket.create_server(("127.0.0.1", 0))       # accepts and says nothing
        self.addCleanup(listener.close)
        with self.assertRaises(http.ProxyError) as e:
            http.try_proxy("socks5://127.0.0.1:%d" % listener.getsockname()[1], 0.3)
        self.assertEqual(e.exception.said, "It did not answer in time.")

    def test_only_the_real_server_counts(self):
        """TLS through the proxy: a certificate that is not trusted is no
        connection; one of the two hosts is enough, and which one is told."""
        import ssl
        import subprocess
        from unittest.mock import patch
        d = helpers.scratch("tls")
        key, cert = os.path.join(d, "k.pem"), os.path.join(d, "c.pem")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=Test", "-days", "1",
                        "-addext", "subjectAltName=" + ",".join("DNS:" + h for h in http.PROXY_TRIED),
                        "-keyout", key, "-out", cert], check=True, capture_output=True)
        served = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        served.load_cert_chain(cert, key)
        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(helpers.stop, listener)
        blocked = set()

        def one(conn):
            with conn:
                head = b""
                while not head.endswith(b"\r\n\r\n"):
                    head += conn.recv(1)
                if head.split()[1].decode().split(":")[0] in blocked:
                    conn.sendall(b"HTTP/1.1 502 No\r\n\r\n")
                    return
                conn.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
                try:
                    with served.wrap_socket(conn, server_side=True) as tls:
                        tls.recv(1)
                except OSError:
                    pass        # refused by the other side

        def serve():
            while True:
                try:
                    conn, _ = listener.accept()
                except OSError:
                    return
                threading.Thread(target=one, args=(conn,), daemon=True).start()
        threading.Thread(target=serve, daemon=True).start()
        at = "http://127.0.0.1:%d" % listener.getsockname()[1]
        with self.assertRaises(http.ProxyError) as e:
            http.try_proxy(at, 10)
        self.assertEqual(e.exception.said, http.PROXY_CLOSED)
        with patch.object(http, "tls_context", return_value=ssl.create_default_context(cafile=cert)):
            self.assertEqual(http.try_proxy(at, 10), [True, True])
            for n, host in enumerate(http.PROXY_TRIED):
                blocked.add(host)
                self.assertEqual(http.try_proxy(at, 10), [n != 0, n != 1])
                blocked.clear()

    def test_a_kept_connection_is_not_used_after_the_proxy_changed(self):
        """What was asked through one proxy is not asked through it again
        once another is used, or none; what it kept open is closed."""
        self.addCleanup(state.save_settings, {"proxy": "", "proxy_on": False})
        ended = threading.Semaphore(0)

        def proxy():
            listener, heads = socket.create_server(("127.0.0.1", 0)), []
            self.addCleanup(helpers.stop, listener)

            def serve():
                conn, _ = listener.accept()
                with conn, conn.makefile("rb") as f:
                    while head := b"".join(iter(f.readline, b"\r\n")) if f.peek(1) else b"":
                        heads.append(head.split()[0])
                        conn.sendall(b"HTTP/1.1 200 OK\r\n" + (b"" if heads[-1] == b"CONNECT" else
                                                             b"Content-Length: 2\r\n") + b"\r\n" +
                                     (b"" if heads[-1] == b"CONNECT" else b"hi"))
                ended.release()
            threading.Thread(target=serve, daemon=True).start()
            return "http://127.0.0.1:%d" % listener.getsockname()[1], heads
        (first, one), (second, two) = proxy(), proxy()
        c = http.Client(timeout=5)
        for address in (first, first, second):
            state.save_settings({"proxy": address, "proxy_on": True})
            self.assertEqual(c.get("http://source.example/").read(), b"hi")
        self.assertEqual((one, two), ([b"CONNECT", b"GET", b"GET"], [b"CONNECT", b"GET"]))
        self.assertTrue(ended.acquire(timeout=5), "the first one's connection is still open")
        state.save_settings({"proxy_on": False})
        from unittest.mock import patch
        with patch.object(http.socket, "create_connection", side_effect=OSError("straight")) as dialled:
            with self.assertRaisesRegex(http.HttpError, "straight"):
                c.get("http://source.example/")
            self.assertEqual(dialled.call_args.args[0], ("source.example", 80))
        self.assertTrue(ended.acquire(timeout=5), "the second one's connection is still open")
        self.assertEqual(len(two), 2)

    def test_a_socks_proxy_that_ends_the_connection(self):
        """Once it answered as one, its end is not the wrong kind of proxy."""
        for answers, said in (((b"",), http.PROXY_KIND), ((b"\5\0", b""), http.PROXY_CLOSED),
                              ((b"\5\2", b""), http.PROXY_USER), ((b"\5\2", b"\1\0", b""), http.PROXY_CLOSED)):
            ours, theirs = socket.socketpair()
            with ours, theirs:
                theirs.sendall(b"".join(answers))
                theirs.shutdown(socket.SHUT_WR)
                with self.assertRaises(http.ProxyError) as e:
                    http._socks_tunnel(ours, "source.example", 80, "me", "pw")
                self.assertEqual(e.exception.said, said, answers)

    def test_what_is_wrong_at_the_proxy_is_said(self):
        """Whatever was asked through it, and however that was told on."""
        a = app_mod.App()
        wrong = http.ProxyError(http.PROXY_GONE, "connection refused")
        try:
            try:
                raise wrong
            except http.HttpError as e:
                raise RuntimeError("gsa.apple.com: %s" % e) from e
        except RuntimeError as e:
            told = e
        for error in (wrong, told):
            self.assertEqual(app_mod.said(error), http.PROXY_GONE)
        # One server a working proxy does not reach is that server's trouble.
        self.addCleanup(state.save_settings, {"proxy": "", "proxy_on": False})
        for answer in (b"HTTP/1.1 503 No\r\n\r\n", b"HTTP/1.1 404 No such domain\r\n\r\n"):
            port, _ = self.server(*[answer] * 4)        # asked again (store.get)
            state.save_settings({"proxy": "http://127.0.0.1:%d" % port, "proxy_on": True})
            with self.assertRaisesRegex(store.SourceError, r"\AIt could not be reached\.\Z"):
                store.read_source("https://dead.example/apps.json", http.Client(timeout=5))
        self.assertEqual(app_mod.said(http.ProxyError(http.PROXY_CLOSED, "it refused")), "It could not be reached.")

        def job(_):
            raise wrong
        self.assertTrue(a.spawn("Pairing file", None, job, renew=False))
        end = time.monotonic() + 10
        while not (a.i["task"] or {}).get("done") and time.monotonic() < end:
            time.sleep(0.01)
        self.assertEqual(a.i["task"]["error"], http.PROXY_GONE)

    def test_a_code_apple_did_not_look_at(self):
        from unittest.mock import Mock, patch
        gs = Mock()
        for way, method, status, body, right in (
                (gsa.DEVICES, "get", 503, b"<html>", None), (("phone", 1, False), "post", 503, b"<html>", None),
                (("phone", 1, False), "post", 401, b"{}", False), (("phone", 1, False), "post", 200, b"{}", True)):
            getattr(gs.http, method).return_value = Mock(status=status, read=lambda body=body: body)
            with patch.object(gsa, "_second_factor_headers", return_value={}):
                if right is None:
                    with self.assertRaisesRegex(gsa.Other, "HTTP 503"):
                        gsa.check_code(gs, {}, way, "123456")
                else:
                    self.assertIs(gsa.check_code(gs, {}, way, "123456"), right)


class Newer(unittest.TestCase):
    # M4, the owner's S16: only a newer version is an update; by its numbers, else by the sources' dates.
    def test_numbers(self):
        v = lambda version, date="": {"version": version, "date": date}
        self.assertTrue(store.newer(v("1.10"), "1.9"))
        self.assertFalse(store.newer(v("1.9"), "1.10"))           # an older one is no update
        self.assertFalse(store.newer(v("1.2.0"), "1.2"))
        self.assertTrue(store.newer(v("2.0 (45)"), "1.9.9"))
        self.assertFalse(store.newer(v("1.0"), "1.0"))

    def test_dates_when_the_numbers_cannot_tell(self):
        v = lambda version, date="": {"version": version, "date": date}
        self.assertTrue(store.newer(v("1.2b", "2026-12-10"), "1.2", "2026-12-01"))
        self.assertFalse(store.newer(v("1.2b", "2026-11-10"), "1.2", "2026-12-01T10:00:00Z"))
        self.assertTrue(store.newer(v("nightly", "2026-12-10T10:00:00Z"), "nightly-old", "2026-12-09"))
        self.assertFalse(store.newer(v("1.2b"), "1.2", "2026-12-01"))     # no date: not told newer
        self.assertFalse(store.newer(v("1.2b", "2026-12-10"), "1.2"))
        self.assertFalse(store.newer(v("1.2b", "soon"), "1.2", "2026-12-01"))


class Defaults(unittest.TestCase):
    def tearDown(self):
        if os.path.exists(state.path("settings.json")):
            os.remove(state.path("settings.json"))

    def test_use_main_profile_as_the_team_is(self):
        # Feature 14: unset, the page puts it on for a free team, off for a paid one. 1.4.4's on was its
        # default (so a paid team's goes off); its off was the user's, and stays.
        for saved, now in (({"main_profile": True}, ""), ({"main_profile": False}, "off"), ({}, ""),
                           ({"main_profile": False, "install_main_profile": "on"}, "on")):
            state.write_private(state.path("settings.json"), json.dumps(saved))
            self.assertEqual(state.settings()["install_main_profile"], now, saved)
        self.assertTrue(state.settings()["keep_id"])
        state.save_settings({"keep_id": False})
        self.assertFalse(state.settings()["keep_id"])

    def test_an_update_that_fails_keeps_its_ipa(self):
        # Feature 20: the old IPA goes once the new version is installed, not before.
        d = state.path("ipas")
        os.makedirs(d, exist_ok=True)
        old, new = os.path.join(d, "old.ipa"), os.path.join(d, "new.ipa")
        for path in (old, new):
            with open(path, "wb") as f:
                f.write(b"x")
        a = app_mod.App()
        install.save_installed([install.Installed(bundle_id="a.b.TEAM", original_id="a.b", name="A", version="1",
                                                  ipa_path=old)])
        a.offer = lambda e: ("a.b", 0, {"version": "2", "url": "https://x/a.ipa"})
        saved = store.download
        store.download = lambda v, progress: new
        self.addCleanup(lambda: (setattr(store, "download", saved), install.save_installed([])))

        def fails(job, ipa, opts, reuse, e):
            raise app_mod.TaskError("iOS refused it.")
        a.sign_and_install = fails
        with self.assertRaises(app_mod.TaskError):
            a.update_one(None, "a.b.TEAM")
        self.assertTrue(os.path.exists(old))
        self.assertEqual(install.installed()[0].ipa_path, old)

        def works(job, ipa, opts, reuse, e):
            install.save_installed([e])
        a.sign_and_install = works
        self.assertEqual(a.update_one(None, "a.b.TEAM"), "A is updated to 2.")
        self.assertFalse(os.path.exists(old))
        self.assertEqual(install.installed()[0].ipa_path, new)


class Refreshes(unittest.TestCase):
    """A refresh's one line (S31), Cancel between its apps, and the version
    it never changes (issue 56)."""
    DAY = 86400

    def setUp(self):
        self.app = a = app_mod.App()
        now = int(time.time())
        cert = type("Cert", (), {"serial": "C1"})()
        self.job = app_mod.Job(None, (None, None), portal.Team("TEAM", "Me", "free", True), "udid", "iPhone")
        self.job.shared[0] = install.Shared(cert, [], ["a.TEAM", "b.TEAM", "c.TEAM"])
        a.job = lambda signer="", download=False: self.job
        a.finish = lambda job: ""
        a.signer_of = lambda e, certs: "apple"
        install.save_installed([install.Installed(bundle_id=i, original_id=i[:1], name=i[:1].upper(), version="1",
                                                  expires=now + self.DAY // 2) for i in ("a.TEAM", "b.TEAM", "c.TEAM")])
        saved = install.fetch_profiles, install.install_profiles, store.download, portal.Portal
        portal.Portal = lambda *args: None
        plans = [[], ("its App ID b.TEAM expired and is registered again", install.APP_ID_EXPIRED),
                 ("it is signed with another certificate", install.ANOTHER_CERTIFICATE)]
        install.fetch_profiles = lambda portal_, team, entries, sh, status: (cert, plans[:len(entries)], {})
        install.install_profiles = lambda device, fetched, status, team, entries, again: [
            ("ok", now + 6 * self.DAY + 3600, "C1") if p == [] else ("full",) + p for p in fetched[1]]

        def restore():
            install.fetch_profiles, install.install_profiles, store.download, portal.Portal = saved
            install.save_installed([])
        self.addCleanup(restore)

    def resigned(self, fail=None):
        def resign(job, e):
            if e.name == fail:
                raise app_mod.TaskError(app_mod.NOT_LISTED)
            saved = install.installed()
            for x in saved:
                if x.bundle_id == e.bundle_id:
                    x.expires = int(time.time()) + 7 * self.DAY
            install.save_installed(saved)
        return resign

    def run_task(self, job):
        self.assertTrue(self.app.spawn("Refreshing all apps", None, job))
        for _ in range(200):
            task = self.app.snapshot()["task"]
            if task and task["done"]:
                return task
            time.sleep(0.05)
        self.fail("the task did not end")

    def test_one_line(self):
        from baristore import main, texts
        saved = texts.language
        texts.language = lambda: "en"
        self.addCleanup(setattr, texts, "language", saved)
        self.app.resign = self.resigned("C")
        report = "2 apps refreshed, valid for 6 days. Signed again: B (its App ID had expired). " \
                 "Not refreshed: C (The installed version is no longer in its source: update it)."
        with self.assertRaises(app_mod.Summary) as e:
            self.app.refresh_all()
        self.assertEqual(str(e.exception), report)
        task = self.run_task(lambda a: a.refresh_all())
        self.assertEqual((task["error"], task["summary"]), (report, True))
        out = io.StringIO()
        import contextlib
        with contextlib.redirect_stdout(out):
            self.assertFalse(main.ended(task, "Couldn't refresh the apps"))
        self.assertEqual(out.getvalue(), report + "\n", "a Shortcut gets the line alone")
        # In the page's language, each part on its own: a reason in brackets too (S31).
        texts.language = lambda: "tr"
        task = self.run_task(lambda a: a.refresh_all())
        self.assertEqual(task["error"], "2 uygulama yenilendi, 6 gün geçerli. Yeniden imzalanan: B (App ID'sinin süresi "
                                        "dolmuştu). Yenilenemeyen: C (Kurulu sürüm artık kaynakta yok, güncelleyin).")
        texts.language = lambda: "zh"
        self.assertTrue(self.run_task(lambda a: a.refresh_all())["error"].startswith("已刷新 2 个 App，有效期 6 天。"))
        texts.language = lambda: "en"
        self.app.resign = self.resigned()
        task = self.run_task(lambda a: a.refresh_all())
        self.assertEqual((task["error"], task["step"]), ("", "3 apps refreshed, valid for 6 days. Signed again: B (its "
                                                         "App ID had expired); C (it was signed with another "
                                                         "certificate)."))
        install.save_installed([])
        self.assertEqual(self.run_task(lambda a: a.refresh_all())["step"], "No apps to refresh.")

    def test_missing_local_ipa_explains_why_it_was_needed(self):
        from unittest.mock import patch
        from baristore import texts
        with patch.object(texts, "language", return_value="en"), self.assertRaises(app_mod.Summary) as error:
            self.app.refresh_all()
        line = str(error.exception)
        self.assertIn("1 app refreshed", line)
        self.assertIn("B (its App ID had expired", line)
        self.assertIn("C (it was signed with another certificate", line)
        self.assertEqual(line.count("Add IPA"), 2)

    def test_certificate_apps_apart(self):
        """A certificate's apps need no refresh: counted apart (owner), the
        Apple ID's as before; in Arabic and Japanese with their own commas."""
        from baristore import texts
        saved = texts.language
        texts.language = lambda: "en"
        self.addCleanup(setattr, texts, "language", saved)
        ends = [0]
        ent = type("Ent", (), {"serial": "E1", "until": lambda self, main, ids: ends[0]})()
        entries = install.installed()
        entries[1].cert_serial = entries[2].cert_serial = "E1"
        install.save_installed(entries)
        self.app.signer_of = lambda e, certs: "E1" if e.cert_serial == "E1" else "apple"
        jobs = {"E1": app_mod.Job(None, (None, None), None, "udid", "iPhone", enterprise=ent)}
        self.app.job = lambda signer="", download=False: jobs.get(signer, self.job)
        task = self.run_task(lambda a: a.refresh_all())
        self.assertEqual(task["step"], "1 app refreshed, valid for 6 days. 2 apps with a certificate need no refresh.")
        texts.language = lambda: "tr"
        self.assertEqual(self.run_task(lambda a: a.refresh_all())["step"],
                         "1 uygulama yenilendi, 6 gün geçerli. Sertifikalı 2 uygulama yenileme gerektirmez.")
        # Its profile renewed for longer (the certificate added again): signed again with it.
        texts.language, ends[0], signed = lambda: "en", int(time.time()) + 90 * self.DAY, []
        self.app.resign = lambda job, e: signed.append(e.bundle_id)
        self.assertIn("(its certificate's profile was renewed)", self.run_task(lambda a: a.refresh_all())["step"])
        self.assertEqual(signed, ["b.TEAM", "c.TEAM"])
        # One deleted on the device is forgotten, not installed again; another signer's record is not touched by it.
        signed.clear()
        saved_apps = app_mod.services.installed_apps
        self.addCleanup(setattr, app_mod.services, "installed_apps", saved_apps)
        app_mod.services.installed_apps = lambda session: [{"CFBundleIdentifier": "c.TEAM"}]
        jobs["E1"].versions, report = None, app_mod.Report()
        self.app.refresh_enterprise(jobs["E1"], [e for e in install.installed() if e.cert_serial == "E1"], report)
        self.assertEqual((signed, report.gone), (["c.TEAM"], ["B"]))
        self.assertEqual([e.bundle_id for e in install.installed()], ["a.TEAM", "c.TEAM"])
        self.assertEqual(texts.clauses("تم تجديد تطبيق واحد.", "مدة الصلاحية: يومان.", "ar"),
                         "تم تجديد تطبيق واحد، مدة الصلاحية: يومان.")
        self.assertEqual(texts.clauses("1個のAppを更新しました。", "有効期間は1日です。", "ja"), "1個のAppを更新しました、有効期間は1日です。")

    def test_cancel_between_apps(self):
        from baristore import texts
        saved = texts.language
        texts.language = lambda: "en"
        self.addCleanup(setattr, texts, "language", saved)
        asked = []

        def resign(job, e):
            self.app.cancel_task()
            self.assertTrue(self.app.snapshot()["task"]["cancelling"])
            asked.append(self.app.ask("choice", "Asked after Cancel", "", ["Yes"]))     # answered at once
            self.app.step("Signing %s" % e.name)
        self.app.resign = resign
        task = self.run_task(lambda a: a.refresh_all())
        self.assertEqual(task["error"], "1 app refreshed, valid for 6 days. Not refreshed: B, C (Cancelled).")
        self.assertEqual(asked, [None])
        # iOS installing what it was sent: Cancel waits for its end.
        self.app.uncancellable = True
        self.app.cancelled.set()
        task = self.run_task(lambda a: (a.step("Installing 50%"), "installed")[1])
        self.assertEqual((task["error"], task["step"]), ("", "installed"))
        self.app.uncancellable = False
        self.app.cancelled.set()
        self.app.step("Not on the task's thread: no Cancel here")

    def ipa(self, version, build, identifier="a"):
        path = os.path.join(state.path("ipas"), "%s-%s-%s.zip" % (identifier, version, build))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        info = plistlib.dumps({"CFBundleIdentifier": identifier, "CFBundleShortVersionString": version,
                               "CFBundleVersion": build, "CFBundleExecutable": "A", "CFBundleName": "A"})
        helpers.make_ipa(path, [("Payload/A.app/Info.plist", info, 0o644), ("Payload/A.app/A", b"x", 0o755)])
        return path

    def test_the_installed_version_again(self):
        """Issue 56: the stored IPA cleared, a refresh downloads the version
        installed, never another (S23)."""
        got = []
        served = {}

        def download(v, progress):
            got.append(v["url"])
            if v["url"] not in served:
                raise RuntimeError("The IPA could not be downloaded. It answered HTTP 404.")
            path = os.path.join(state.path("ipas"), "dl-%d.ipa" % len(got))
            shutil.copy(served[v["url"]], path)
            return path
        store.download = download
        listed = lambda version, url: {"version": version, "url": url, "source_url": "https://s/x.json",
                                       "channel": "", "date": "", "size": 0, "sha256": ""}
        a = self.app
        a.i["catalog"] = [{"key": "a", "bundle_id": "a", "versions": [listed("2.0", "https://s/2.ipa"),
                                                                     listed("1.0", "https://s/1.ipa")]}]
        e = install.Installed(bundle_id="a.TEAM", original_id="a", name="A", version="1.0", store_key="a",
                              origin="https://s/x.json", source_url="https://s/latest.ipa", ipa_version="1.0",
                              ipa_build="10", ipa_path="/gone.ipa")
        served.update({"https://s/1.ipa": self.ipa("1.0", "10"), "https://s/2.ipa": self.ipa("2.0", "20"),
                       "https://s/latest.ipa": self.ipa("2.0", "20")})
        path = a.same_version(e)
        self.assertEqual((got[-1], bundle.peek(path).version), ("https://s/1.ipa", "1.0"))
        # Not listed now: where it came from, if that still gives it.
        a.i["catalog"][0]["versions"].pop()
        with self.assertRaises(app_mod.TaskError) as no:
            a.same_version(e)
        self.assertEqual((str(no.exception), got[-1]), (app_mod.NOT_LISTED, "https://s/latest.ipa"))
        self.assertEqual([n for n in os.listdir(state.path("ipas")) if n.startswith("dl-")], ["dl-1.ipa"],
                         "the other version is not kept")
        served["https://s/latest.ipa"] = self.ipa("1.0", "11")
        with self.assertRaises(app_mod.TaskError):
            a.same_version(e)                   # another build of 1.0
        served["https://s/latest.ipa"] = self.ipa("1.0", "10")
        self.assertEqual(bundle.peek(a.same_version(e)).build, "10")
        served["https://s/latest.ipa"] = self.ipa("1.0", "10", "b")
        with self.assertRaises(app_mod.TaskError):
            a.same_version(e)                   # another app
        del served["https://s/latest.ipa"]
        with self.assertRaises(app_mod.TaskError) as no:
            a.same_version(e)
        self.assertEqual(str(no.exception), app_mod.NOT_LISTED)
        # Signed by 1.4.4: the version its source listed.
        old = install.Installed(bundle_id="a.TEAM", original_id="a", name="A", version="1.0 (10)", store_key="a",
                                source_url="https://s/old.ipa", ipa_path="/gone.ipa")
        served["https://s/old.ipa"] = self.ipa("1.0", "10")
        self.assertTrue(a.same_version(old))
        # A file the user chose: nothing to download it from.
        e.source_url = ""
        with self.assertRaises(app_mod.TaskError) as no:
            a.same_version(e)
        self.assertIn("Add it again with Add IPA", str(no.exception))

    def test_same_version(self):
        self.assertTrue(store.same_version("1.2", "45", "1.2"))
        self.assertTrue(store.same_version("1.2", "45", "v1.2.0"))
        self.assertTrue(store.same_version("1.2.0", "45", "1.2.0 (45)"))
        self.assertFalse(store.same_version("1.3", "45", "1.2"))
        self.assertFalse(store.same_version("nightly", "", "1.2"))


class RemoteEndpoint(unittest.TestCase):
    def test_kept_once_the_device_is_reached(self):
        from baristore.device import session
        a, tried = app_mod.App(), []
        self.addCleanup(state.save_settings, {"endpoint": ""})

        def try_remote(host, port, record):
            tried.append((host, port))
            if host == "away":
                raise session.OpenError(session.ENDPOINT_TUNNEL)
        with patch.object(session, "try_remote", try_remote):
            for bad, words in (("not a host", "Enter an IPv4 address"), ("away", "every TCP port")):
                with self.assertRaisesRegex(app_mod.TaskError, words):
                    a.set_endpoint(bad)
                self.assertEqual(state.settings()["endpoint"], "")
            a.set_endpoint(" 100.64.0.5:50000 ")
            self.assertEqual(state.settings()["endpoint"], "100.64.0.5:50000")
            self.assertFalse(a.page_task({"action": "install"}))        # no wait for a VPN, no Airplane Mode
            a.set_endpoint("")
            self.assertTrue(a.page_task({"action": "install"}))
        self.assertEqual(tried, [("away", None), ("100.64.0.5", 50000)])


class NetCase(unittest.TestCase):
    """A store off Wi-Fi in a test: the network and the loopback VPN as the test sets them, the question answered as
    the test says, waits the test acts on."""

    def setUp(self):
        from baristore.device import jit, session
        from baristore.pairing import netinfo
        self.net = {"wifi": False, "cellular": True, "vpn": True}
        names = [(netinfo, "wifi_joined", lambda: self.net["wifi"]),
                 (netinfo, "cellular_up", lambda: self.net["cellular"]),
                 (session, "looped", lambda wait: self.net["vpn"]),
                 (app_mod, "WAIT_POLL", 0.01), (app_mod, "VPN_BACK", 0)]
        saved = [(o, n, getattr(o, n)) for o, n, _ in names]
        for o, n, v in names:
            setattr(o, n, v)
        self.addCleanup(lambda: [setattr(o, n, v) for o, n, v in saved])
        self.jit, self.session = jit, session
        self.app = app_mod.App()
        self.app.interruptible_sleep = lambda secs: None
        self.asked = []
        self.replies = []       # (answer, what the user does as they answer)
        self.app.ask = self.ask

    def ask(self, kind, title, message, options=()):
        self.asked.append((title, message, list(options)))
        answer, effect = self.replies.pop(0)
        if effect:
            effect()
        return answer

    def in_task(self, fn, *args, check=None):
        """`fn` on a thread named as the task's; `check(task)` is called with the task's state until it returns
        True (a wait the test acts on), then the thread is joined."""
        out = {}

        def go():
            try:
                out["v"] = fn(*args)
            except BaseException as e:
                out["e"] = e
        t = threading.Thread(target=go, name="task")
        t.start()
        if check:
            end = time.monotonic() + 10
            while not check(self.app.i["task"] or {}) and time.monotonic() < end and t.is_alive():
                time.sleep(0.005)
        t.join(10)
        self.assertFalse(t.is_alive())
        if "e" in out:
            raise out["e"]
        return out.get("v")

    def waiting(self, kind, note=None):
        return lambda task: task.get("wait") == kind and (note is None or task.get("note") == note)


class MobileData(NetCase):
    """S27: off Wi-Fi on mobile data a task the page started asks; Apple
    and downloads first, then the device's part in Airplane Mode, each wait
    one the user acts on (Check)."""

    def test_shortcut_wait_and_recovery(self):
        from unittest.mock import patch
        from baristore import main
        from baristore.pairing import netinfo
        out = []
        with patch.object(main, "say", side_effect=out.append), patch.object(main, "refresh", return_value=0) as run, \
                patch.object(main, "task_store", return_value=(None, False)), patch.object(main.Running, "load"), \
                patch.object(netinfo, "wifi_joined", side_effect=[False, False, True]), patch.object(main.time, "sleep"):
            self.assertEqual(main.refresh_command(["--progress", "--wait-wifi=5"], None, False), 0)
            run.assert_called_once()
            self.assertEqual(out, ["STATUS: " + x for x in
                                   ("STARTED", "NO_WIFI", "WAITING_FOR_NETWORK", "RETRYING", "COMPLETED")])
            self.assertEqual(main.refresh_command(["--wait-wifi=301"], None, False), 2)

    def test_shortcut_timeout_never_starts_a_refresh(self):
        from unittest.mock import patch
        from baristore import main
        from baristore.pairing import netinfo
        with patch.object(main, "say") as say, patch.object(main, "refresh") as run, \
                patch.object(netinfo, "wifi_joined", return_value=False), \
                patch.object(main.time, "monotonic", side_effect=[0, 6]):
            self.assertEqual(main.refresh_command(["--progress", "--wait-wifi=5"], None, False), 1)
            run.assert_not_called()
            say.assert_called_with("STATUS: FAILED")

    def test_unknown_download_size_and_small_files(self):
        show = self.app.downloading()
        show(130000, 0)
        task = self.app.snapshot()["task"]
        self.assertEqual((task["step"], task["progress"]), ("Downloaded 0.13 MB", None))
        show(250000, 500000)
        task = self.app.snapshot()["task"]
        self.assertEqual((task["step"], task["progress"]), ("Downloading 0.25 of 0.5 MB", 50))

    def test_the_question_and_its_answers(self):
        a = self.app
        a.task_request = {"action": "install"}
        self.replies = [("Continue on mobile data", None)]
        self.assertTrue(a.mobile_data())
        self.assertTrue(a.mobile_data())
        self.assertEqual(self.asked, [("No Wi-Fi", "Join Wi-Fi, or continue on mobile data.",
                                       ["Continue on mobile data", "Try again", "Cancel"])])
        for request in ({"action": "refresh_all", "command": True}, {}):     # a Shortcut's; one without a page
            a.on_mobile_data, a.task_request = None, request
            self.assertFalse(a.mobile_data())
        self.assertEqual(len(self.asked), 1)
        # Try again with Wi-Fi joined goes on on Wi-Fi; still none asks again.
        a.on_mobile_data, a.task_request, self.asked = None, {"action": "install"}, []
        self.replies = [("Try again", lambda: self.net.update(wifi=True))]
        self.assertFalse(a.mobile_data())
        self.assertEqual(len(self.asked), 1)
        self.net["wifi"] = False
        a.on_mobile_data, self.asked = None, []
        self.replies = [("Try again", None), ("Try again", None), ("Continue on mobile data", None)]
        self.assertTrue(a.mobile_data())
        self.assertEqual(len(self.asked), 3)
        # Cancel ends the task as Cancel does.
        a.on_mobile_data = None
        self.replies = [("Cancel", None)]
        with self.assertRaises(app_mod.Cancelled):
            a.mobile_data()
        # The same question for JIT, but in Airplane Mode (mobile data off) none: the device as it is.
        a.on_mobile_data, self.asked, self.net["cellular"] = None, [], False
        self.assertFalse(a.mobile_data(near=True))
        self.assertEqual(self.asked, [])
        # Any other task in Airplane Mode needs the internet first: it asks.
        self.replies = [("Continue on mobile data", None)]
        self.assertTrue(a.mobile_data())
        self.assertEqual(len(self.asked), 1)
        self.net["wifi"] = True
        a.on_mobile_data = None
        self.assertFalse(a.mobile_data())

    def test_an_app_is_deleted_in_airplane_mode(self):
        """Only the device is needed (issue 149): on mobile data the question, then Airplane Mode; in Airplane Mode
        nothing is asked. The list is read on the same tunnel."""
        from unittest.mock import patch
        a, gone, listed = self.app, [], []
        a.airplane = lambda: "in airplane mode"
        a.device = lambda wait=True, airplane=False, force=False: "as it is, airplane=%s" % airplane
        a.load_device_apps = listed.append
        with patch.object(app_mod.services, "uninstall", lambda s, b: gone.append((s, b))), \
                patch.object(app_mod.session_mod, "looped", return_value=True):
            self.replies = [("Continue on mobile data", None)]
            task = self.run_task(lambda app: app.delete_app("com.a.T"), {"action": "delete"})
            self.assertFalse(task["error"], task)
            self.assertEqual((gone, len(self.asked)), ([("in airplane mode", "com.a.T")], 1))
            a.on_mobile_data, a.mobile_until, self.net["cellular"] = None, 0, False
            task = self.run_task(lambda app: app.delete_app("com.b.T"), {"action": "delete"})
            self.assertFalse(task["error"], task)
        self.assertEqual((gone[1:], len(self.asked)), ([("as it is, airplane=True", "com.b.T")], 1))
        self.assertEqual(listed, [s for s, _ in gone])

    def run_task(self, job, request):
        a = self.app
        self.assertTrue(a.spawn("Installing A", request, job))
        for _ in range(500):
            task = a.snapshot()["task"]
            if task and task["done"]:
                return task
            time.sleep(0.01)
        self.fail("the task did not end")

    def test_the_answer_is_kept_for_a_follow_up_and_the_end_says_airplane_mode(self):
        a = self.app
        a.dismiss_task()

        def first(app):
            app.on_mobile_data = True
            self.net["cellular"] = False        # the device's step: Airplane Mode is on at the end
            return "A is installed."
        task = self.run_task(first, {"action": "install"})
        self.assertEqual(task["step"], "A is installed. You can turn off Airplane Mode now.")
        seen = []
        a.dismiss_task()
        task = self.run_task(lambda app: seen.append(app.mobile_data()) or "Sent.", {"action": "lc_certificate"})
        self.assertEqual((seen, self.asked), ([True], []), "a follow-up does not ask again")
        self.assertEqual(task["step"], "Sent. You can turn off Airplane Mode now.", "found in Airplane Mode")
        # Not once the ten minutes passed, nor on Wi-Fi, nor for a command, nor with mobile data on at the end.
        a.dismiss_task()
        a.mobile_until = time.monotonic() - 1
        self.replies = [("Continue on mobile data", None)]
        self.run_task(lambda app: seen.append(app.mobile_data()) or "Sent.", {"action": "lc_certificate"})
        self.assertEqual(len(self.asked), 1)
        a.dismiss_task()
        task = self.run_task(lambda app: setattr(app, "on_mobile_data", True) or self.net.update(cellular=True) or "Done.",
                             {"action": "install"})
        self.assertEqual(task["step"], "Done.")
        a.dismiss_task()
        self.net["wifi"] = True
        self.run_task(lambda app: seen.append(app.on_mobile_data) or "Done.", {"action": "install"})
        self.assertEqual(seen[-1], None)

    def test_airplane_mode_then_the_device(self):
        a, calls = self.app, []
        a.device = lambda wait=True, airplane=False, force=False: calls.append((airplane, force)) or "session"
        # Ends by itself when mobile data goes down.
        out = []
        t = threading.Thread(target=lambda: out.append(a.airplane()), name="task")
        t.start()
        while (a.i["task"] or {}).get("wait") != "airplane_on":
            time.sleep(0.005)
        self.assertEqual(a.i["task"]["step"], "Turn on Airplane Mode.")
        self.assertEqual(calls, [])
        self.net["cellular"] = False
        t.join(10)
        self.assertEqual((out, calls), (["session"], [(True, False)]))
        self.assertEqual(a.i["task"]["wait"], "", "the page's Check goes with the wait")
        # Wi-Fi joined meanwhile will do.
        self.net.update(cellular=True, wifi=False)
        out.clear()
        t = threading.Thread(target=lambda: out.append(a.airplane()), name="task")
        t.start()
        while (a.i["task"] or {}).get("wait") != "airplane_on":
            time.sleep(0.005)
        self.net["wifi"] = True
        t.join(10)
        self.assertEqual(out, ["session"])

    def test_mobile_data_returns_during_vpn_reconnect(self):
        a = self.app
        self.net.update(cellular=False, wifi=False)
        calls = []
        def reconnect():
            calls.append("vpn")
            self.net["cellular"] = True
            self.net["wifi"] = len(calls) > 1
        a.vpn_back = reconnect
        a.device = lambda **kw: calls.append("device") or "ok"
        def wait(kind, step, ready, note=""):
            if calls:
                self.assertFalse(ready())
                self.net["wifi"] = True
            self.assertTrue(ready())
            return False
        a.wait_for = wait
        self.assertEqual(self.in_task(a.airplane), "ok")
        self.assertEqual(calls, ["vpn", "vpn", "device"])

    def test_check_ends_a_wait_at_once(self):
        a, calls = self.app, []
        a.device = lambda wait=True, airplane=False, force=False: calls.append(force) or "session"
        # Airplane Mode on: mobile data still looks up, the user says it is on: the device is tried anyway.
        out = []
        t = threading.Thread(target=lambda: out.append(a.airplane()), name="task")
        t.start()
        while (a.i["task"] or {}).get("wait") != "airplane_on":
            time.sleep(0.005)
        a.wait_check()
        t.join(10)
        self.assertEqual((out, calls), (["session"], [True]))
        # Airplane Mode off: the data connection is not waited for after a Check.
        self.net.update(cellular=False)
        a.on_mobile_data, a.task_request = True, {"action": "install"}
        slept = []
        a.interruptible_sleep = slept.append
        t = threading.Thread(target=a.online, name="task")
        t.start()
        while (a.i["task"] or {}).get("wait") != "airplane_off":
            time.sleep(0.005)
        self.assertEqual(a.i["task"]["step"], "Turn off Airplane Mode.")
        a.wait_check()
        t.join(10)
        self.assertEqual(slept, [])
        # By itself: mobile data up, then a moment for the connection.
        t = threading.Thread(target=a.online, name="task")
        t.start()
        while (a.i["task"] or {}).get("wait") != "airplane_off":
            time.sleep(0.005)
        self.net["cellular"] = True
        t.join(10)
        self.assertEqual(slept, [2])
        # Cancel is heard in a wait.
        self.net["cellular"] = False
        errors = []

        def go():
            try:
                a.online()
            except app_mod.Cancelled as e:
                errors.append(e)
        t = threading.Thread(target=go, name="task")
        t.start()
        while (a.i["task"] or {}).get("wait") != "airplane_off":
            time.sleep(0.005)
        a.cancel_task()
        t.join(10)
        self.assertEqual(len(errors), 1)

    def test_online_only_where_it_applies(self):
        a = self.app
        self.net["cellular"] = False
        a.on_mobile_data = True
        a.task_request = {"action": "jit", "command": True}
        self.in_task(a.online, True)        # a Shortcut's command: no page to tap Check on
        a.task_request = {"action": "install"}
        a.online()          # not the task's thread: a page's own check never waits
        a.on_mobile_data = None
        self.in_task(a.online)      # a task that did not go on off Wi-Fi
        self.net.update(wifi=True)
        a.on_mobile_data = True
        self.in_task(a.online)      # Wi-Fi joined
        self.net.update(wifi=False, cellular=True)
        self.in_task(a.online)      # mobile data on: Apple is reachable

    def test_apple_and_downloads_wait_for_the_internet(self):
        a, events = self.app, []
        a.online = lambda need=False: events.append("online")
        a.apple_pair = (None, type("Account", (), {"token_fresh": lambda s: True, "ended": False})())
        a.apple()
        saved = store.download
        self.addCleanup(setattr, store, "download", saved)
        store.download = lambda v, show: events.append("download") or "path"
        self.assertEqual(a.fetch({}), "path")
        self.assertEqual(events, ["online", "online", "download"])

    def test_the_loopback_vpn_after_airplane_mode(self):
        a, calls = self.app, []
        a.device = lambda wait=True, airplane=False, force=False: calls.append(force) or "session"
        self.net["cellular"] = False
        # Connected: nothing is asked of it before Airplane Mode. Back within the silent wait: nothing is shown.
        app_mod.VPN_BACK = 5
        replies = iter([True, False, True])
        self.session.looped = lambda wait: next(replies)
        self.assertEqual(self.in_task(a.airplane), "session")
        self.assertEqual(a.i["task"]["wait"], "")
        # Not back: its own wait, until it answers; a Check that finds it still away stays in it.
        app_mod.VPN_BACK = 0
        self.session.looped = lambda wait: self.net["vpn"]
        self.net["vpn"] = False
        out = []
        t = threading.Thread(target=lambda: out.append(a.airplane()), name="task")
        t.start()
        while (a.i["task"] or {}).get("wait") != "vpn":
            time.sleep(0.005)
        self.assertEqual(a.i["task"]["step"], "Connect the loopback VPN.")
        a.wait_check()
        time.sleep(0.1)
        self.assertEqual((a.i["task"]["wait"], out), ("vpn", []))
        self.net["vpn"] = True
        t.join(10)
        self.assertEqual(out, ["session"])

    def test_the_loopback_vpn_is_asked_for_before_airplane_mode(self):
        a, calls = self.app, []
        a.device = lambda wait=True, airplane=False, force=False: calls.append(force) or "session"
        self.session.looped = lambda wait: self.net["vpn"]
        self.net["vpn"] = False
        out = []
        t = threading.Thread(target=lambda: out.append(a.airplane()), name="task")
        t.start()
        while (a.i["task"] or {}).get("wait") != "vpn":
            time.sleep(0.005)
        self.assertEqual(calls, [])
        self.net.update(vpn=True, cellular=False)
        t.join(10)
        self.assertEqual((out, calls), (["session"], [False]))

    def test_a_jit_the_page_started_waits_for_the_loopback_vpn(self):
        # The page's button or a Home Screen icon: connect it (Clash Mi), come back, and it goes on. Cancel ends the wait.
        a, calls = self.app, []
        self.net.update(wifi=True, vpn=False)
        a.device = lambda wait=True, airplane=False, force=False: calls.append(airplane) or "session"
        a.task_request = {"action": "jit"}
        out = []
        t = threading.Thread(target=lambda: out.append(a.near_device()), name="task")
        t.start()
        while (a.i["task"] or {}).get("wait") != "vpn":
            time.sleep(0.005)
        self.assertEqual((a.i["task"]["step"], calls), ("Connect the loopback VPN.", []))
        self.net["vpn"] = True
        t.join(10)
        self.assertEqual((out, calls), (["session"], [True]))
        self.net["vpn"] = False
        raised = []

        def waits():
            try:
                a.near_device()
            except app_mod.Cancelled as e:
                raised.append(e)
        t = threading.Thread(target=waits, name="task")
        t.start()
        while (a.i["task"] or {}).get("wait") != "vpn":
            time.sleep(0.005)
        a.cancelled.set()
        t.join(10)
        a.cancelled.clear()
        self.assertEqual((len(raised), calls), (1, [True]))

    def test_downloads_and_signs_before_the_loopback_vpn(self):
        """Issue 131: GitHub may only be reached through another VPN, and iOS has one at a time. An install the page
        started on Wi-Fi takes what it needs from the internet first; a Shortcut's, a refresh, a device that is not
        paired or whose UDID is not known fail as they did."""
        a, events = self.app, []
        self.net.update(wifi=True, vpn=False)
        self.addCleanup(setattr, app_mod.flow, "load_record", app_mod.flow.load_record)
        app_mod.flow.load_record = lambda: "record"
        self.session.VPN_WAIT = 0.01
        self.addCleanup(setattr, self.session, "VPN_WAIT", 5)
        self.session.looped = lambda wait: self.net["vpn"]
        a.i["setup"].update(udid="U", device_name="iPhone", devmode=True)
        a.i["device_apps"] = [{"bundle_id": "x.y", "version": "1"}]
        a.apple = lambda: ("gs", "account")
        a.team_checked = lambda apple: portal.Team("TEAM", "Me", "free", True)
        live = type("Session", (), {"udid": "U"})()

        def device(wait=True, airplane=False, force=False):
            a.check_route(airplane, force)
            events.append("device")
            return live
        a.device = device

        def go(**kw):
            job = a.job("apple", **kw)
            events.append("downloads and signs")
            self.assertEqual((job.later, job.cellular, job.device_ids(a.i["device_apps"])), (True, False, ["x.y"]))
            self.assertIs(job.session, live)
            self.assertIs(job.device_ids([]), live)
        a.task_request = {"action": "install"}
        t = threading.Thread(target=go, kwargs={"download": True}, name="task")
        t.start()
        end = time.monotonic() + 10
        while (a.i["task"] or {}).get("wait") != "vpn" and time.monotonic() < end:
            time.sleep(0.005)
        self.assertEqual((events, a.i["task"]["step"]), (["downloads and signs"], "Connect the loopback VPN."))
        self.net["vpn"] = True
        t.join(10)
        self.assertEqual(events, ["downloads and signs", "device"])
        # Connected from the start: the device first, as ever.
        job = self.in_task(lambda: a.job("apple", download=True))
        self.assertEqual((job.later, job.device_ids(None)), (False, live))
        self.net["vpn"] = False
        for changed, kw in (({}, {}), ({"request": {"action": "install", "command": True}}, {"download": True}),
                            ({"udid": ""}, {"download": True}), ({"devmode": False}, {"download": True}),
                            ({"record": None}, {"download": True})):
            a.task_request = changed.get("request", {"action": "install"})
            a.i["setup"].update(udid=changed.get("udid", "U"), devmode=changed.get("devmode", True))
            app_mod.flow.load_record = lambda: changed.get("record", "record")
            with self.subTest(changed), self.assertRaises(app_mod.TaskError) as e:
                self.in_task(lambda: a.job("apple", **kw))
            self.assertEqual(str(e.exception), self.session.NO_VPN)

    def test_a_shortcuts_jit_fails_at_once_without_the_loopback_vpn(self):
        self.net.update(wifi=True, vpn=False)
        self.session.VPN_WAIT = 0.01
        self.addCleanup(setattr, self.session, "VPN_WAIT", 5)
        self.app.task_request = {"action": "jit", "command": True}
        self.app.wait_for = lambda *args: self.fail("a Shortcut's command does not wait")
        with self.assertRaises(app_mod.TaskError) as e:
            self.in_task(self.app.near_device)
        self.assertEqual(str(e.exception), self.session.NO_VPN)

    def test_a_check_that_fails_stays_waiting(self):
        a, calls = self.app, []

        def device(wait=True, airplane=False, force=False):
            calls.append(force)
            if len(calls) == 1:
                raise app_mod.TaskError("The loopback VPN is not connected. Connect it and try again.")
            return "session"
        a.device = device
        out = []
        t = threading.Thread(target=lambda: out.append(a.airplane()), name="task")
        t.start()
        while (a.i["task"] or {}).get("wait") != "airplane_on":
            time.sleep(0.005)
        a.wait_check()
        end = time.monotonic() + 10
        while (a.i["task"] or {}).get("note") != "Not reachable yet." and time.monotonic() < end:
            time.sleep(0.005)
        self.assertEqual((a.i["task"]["wait"], a.i["task"]["note"], out), ("airplane_on", "Not reachable yet.", []))
        a.wait_check()
        t.join(10)
        self.assertEqual((out, calls), (["session"], [True, True]))
        # Without a Check an error is the task's.
        calls.clear()
        self.net["cellular"] = False
        a.device = lambda **k: (_ for _ in ()).throw(app_mod.TaskError("no"))
        with self.assertRaises(app_mod.TaskError):
            self.in_task(a.airplane)

    def test_the_certificate_given_right_after_an_install(self):
        a = self.app
        cert = type("Cert", (), {"serial": "C1"})()
        job = app_mod.Job(None, (None, None), portal.Team("TEAM", "Me", "free", True), "udid", "iPhone")
        saved = install.shared
        self.addCleanup(setattr, install, "shared", saved)
        install.shared = lambda *args: install.Shared(cert, [], [])
        saved_portal = portal.Portal
        self.addCleanup(setattr, portal, "Portal", saved_portal)
        portal.Portal = lambda *args: None
        a.i["setup"]["signed_in"] = True
        a.ensure_shared(job)
        a.team = lambda: portal.Team("TEAM", "Me", "free", True)
        a.apple = lambda: self.fail("no Apple for the certificate the install verified")
        self.assertIs(a.signing_cert(), cert)
        # Another team: asked from Apple.
        a.team = lambda: portal.Team("OTHER", "Me", "free", True)
        a.apple = lambda: (None, None)
        saved_cert = install.certificate
        self.addCleanup(setattr, install, "certificate", saved_cert)
        other = type("Cert", (), {"serial": "C2"})()
        install.certificate = lambda p, team, ask: other
        a.step = lambda text: None
        self.assertIs(a.signing_cert(), other)

    def test_pairing_needs_wi_fi(self):
        a = self.app
        with self.assertRaises(app_mod.TaskError) as e:
            a.pair()
        self.assertEqual(str(e.exception), "Pairing needs Wi-Fi. Join Wi-Fi and try again.")

    def test_what_sidestore_hands_over_is_taken_once(self):
        """Only the answer to BariStore's own question, and nothing of it on the page or in the log."""
        a, opened, tasks, ok = self.app, [], [], [True]
        a.open_app = lambda url: opened.append(url) or ok[0]
        a.spawn = lambda title, retry, job, renew=True: tasks.append((title, retry, job)) or True
        a.import_certificate = lambda data, password: (data, password)
        a.import_pairing = lambda data: data
        link = lambda what, key: {"kind": "sidestore", "parts": [what, key, "c2VjcmV0", "12AB"]}
        with self.assertRaisesRegex(app_mod.TaskError, "Sign in to Apple first"):
            a.ask_sidestore("certificate")
        a.team = lambda: "team"
        lines = []
        self.addCleanup(setattr, app_mod, "log", app_mod.log)
        app_mod.log = lines.append
        for what, title, got in (("certificate", "Importing a certificate", ("c2VjcmV0", "12AB")), ("pairing", "Pairing", b"secret")):
            a.ask_sidestore(what)
            self.assertTrue(opened[-1].startswith("sidestore://%s?" % what))
            key = a.sidestore[1]
            self.assertIsNone(a.open_link(link(what, key)))
            self.assertIsNone(a.i["link"])
            self.assertEqual((tasks[-1][0], tasks[-1][1], tasks[-1][2](a)), (title, None, got))
            for bad in (link(what, key), link(what, "0" * 16)):        # again, or never asked for
                a.open_link(bad)
                self.assertEqual((a.i["link"]["error"], a.i["link"]["parts"]), ("This link cannot be opened.", []))
            a.i["link"] = None
        a.ask_sidestore("pairing")
        a.sidestore = a.sidestore[:2] + (0,)
        a.open_link(link("pairing", a.sidestore[1]))
        self.assertEqual((a.i["link"]["error"], len(tasks)), ("This link cannot be opened.", 2))
        self.assertNotIn("c2VjcmV0", "".join(lines))
        ok[0] = False
        with self.assertRaisesRegex(app_mod.TaskError, "SideStore did not open"):
            a.ask_sidestore("pairing")
        self.assertIsNone(a.sidestore)

    def test_a_pairing_file(self):
        """Taken once the device took it; one it refuses leaves the pairing there was."""
        from baristore.pairing import flow, identity
        a = self.app
        self.net.update(wifi=True, vpn=True)
        path = flow.record_path()
        before = state.read_text("pairing.plist")
        self.addCleanup(lambda: state.write_private(path, before) if before else os.remove(path))
        state.write_private(path, "")
        host = identity.HostIdentity.generate()
        data = identity.PairingRecord(host, identity.Peer()).remote_only_xml()
        closed = []
        reached = type("S", (), {"udid": "UDID", "close": lambda s: closed.append(1), "properties": {
            "DeviceName": "My iPhone", "ProductType": "iPhone12,1", "OSVersion": "18.7"}})()

        def refuse(record, wait=True):
            raise self.session.NotPaired()
        a.device = lambda *args, **more: None
        a._open_session = refuse
        with self.assertRaisesRegex(app_mod.TaskError, "does not accept this pairing file"):
            a.import_pairing(data)
        self.assertIsNone(flow.load_record())
        with self.assertRaisesRegex(app_mod.TaskError, "not a pairing file"):
            a.import_pairing(b"hello")
        a._open_session = lambda record, wait=True: reached
        self.assertEqual(a.import_pairing(data), "Paired with My iPhone.")
        kept = flow.load_record()
        self.assertEqual((kept.host.identifier, kept.host.seed, kept.peer.udid, kept.peer.model, closed),
                         (host.identifier, host.seed, "UDID", "iPhone12,1", [1]))
        self.assertTrue(a.i["setup"]["paired"])

    def test_apple_first_then_airplane_mode(self):
        a, events = self.app, []
        cert = type("Cert", (), {"serial": "C1"})()
        job = app_mod.Job(None, (None, None), portal.Team("TEAM", "Me", "free", True), "udid", "iPhone",
                          reach=lambda: events.append("Airplane Mode") or "session")
        job.shared[0] = install.Shared(cert, [], [])
        entries = [install.Installed(bundle_id=i, name=i[0].upper()) for i in ("a.TEAM", "b.TEAM")]
        saved = install.fetch_profiles, install.install_profiles, portal.Portal
        self.addCleanup(lambda: (setattr(install, "fetch_profiles", saved[0]),
                                 setattr(install, "install_profiles", saved[1]), setattr(portal, "Portal", saved[2])))
        portal.Portal = lambda *args: None
        a.forget_missing = lambda on: self.fail("nothing is forgotten by the list last read")
        install.fetch_profiles = lambda p, team, es, sh, status: events.append("profiles from Apple") or (
            cert, [[], ("signed with another", install.ANOTHER_CERTIFICATE)], {})

        def put_profiles(device, fetched, status, team, there, again):
            self.assertEqual((there, again), (entries, False))
            events.append("profiles on the device: %s" % device())
            return [("ok", 0, "C1"), ("full", "signed with another", install.ANOTHER_CERTIFICATE)]
        install.install_profiles = put_profiles
        a.resign = lambda job_, e, later=False: events.append("%s signed, later: %s" % (e.name, later)) or e.name
        a.install_ready = lambda job_, ready: events.append("%s installed on %s" % (ready, job_.session))
        report = app_mod.Report()
        a.refresh_apple(job, entries, report)
        self.assertEqual(events, ["profiles from Apple", "B signed, later: True", "Airplane Mode",
                                  "profiles on the device: session", "B installed on session"])
        self.assertEqual((report.ok, report.again), (["a.TEAM", "b.TEAM"], [("B", install.ANOTHER_CERTIFICATE)]))
        job = app_mod.Job(None, None, None, "udid", "iPhone", reach=lambda: "reached")
        self.assertTrue(job.cellular)
        self.assertEqual(job.device_ids([{"bundle_id": "a.b"}, {}]), ["a.b"], "the list last read")
        self.assertEqual((job.session, job.session), ("reached", "reached"))


class DiskImage(NetCase):
    """JIT's disk image: Wi-Fi as 1.4.4, in Airplane Mode as it is, on mobile data with the waits; Apple's ticket
    kept with what it was made for and used again when it fits."""

    def setUp(self):
        super().setUp()
        jit = self.jit
        names = ("ddi_kept", "ddi_download_size", "ddi_files", "ddi_installed", "ddi_nonce", "cryptex_ticket",
                 "ddi_install")
        saved = {k: getattr(jit, k) for k in names}
        self.addCleanup(lambda: [setattr(jit, k, v) for k, v in saved.items()])
        jit.forget_ticket()
        self.addCleanup(jit.forget_ticket)
        self.events = []
        self.kept = [False]
        self.nonce = [b"nonce-1"]
        self.refuse = [False]
        self.identity = {"Cryptex1,Version": "26.4", "Manifest": {"Cryptex1,GenericDmg": {"Digest": b"\x01\x02"}}}
        self.chip = {"img4_chip_ecid": 77}
        jit.ddi_kept = lambda image: self.kept[0]
        jit.ddi_download_size = lambda client, image: 0 if self.kept[0] else 21_000_000

        def files(client, progress, image):
            if not self.kept[0]:
                self.events.append("files on %s" % ("mobile data" if self.net["cellular"] else "nothing"))
            self.kept[0] = True
            return self.identity, ["p"] * 4
        jit.ddi_files = files
        jit.ddi_installed = lambda s: False
        jit.ddi_nonce = lambda s, identity: self.events.append("nonce from %s" % s) or (self.chip, self.nonce[0])
        jit.cryptex_ticket = lambda client, identity, chip, nonce: self.events.append(
            "Apple on %s" % ("Wi-Fi" if self.net["wifi"] else "mobile data" if self.net["cellular"] else "nothing")) or \
            b"ticket-" + nonce

        def install_(s, identity, payloads, ticket):
            if self.refuse[0] and ticket.startswith(b"kept"):
                raise jit.JitError("the device refused it")
            self.events.append("installed on %s with %s" % (s, ticket.decode()))
        jit.ddi_install = install_
        a = self.app
        a.task_request = {"action": "jit"}
        self.sessions = iter(range(1, 99))
        a.device = lambda wait=True, airplane=False, force=False: "session %d" % next(self.sessions)
        a.ask = lambda kind, title, message, options=(): self.events.append(title) or options[0]
        a.i["setup"]["devmode"] = True
        a._drop_session = lambda wait=True: None

        def wait_for(kind, step, ready, note=""):
            # The user toggles Airplane Mode as each step asks.
            self.events.append(kind)
            self.net["cellular"] = kind == "airplane_off"
            return False
        a.wait_for = wait_for

    def keep(self, nonce=b"nonce-1"):
        self.jit.keep_ticket(self.identity, self.chip, nonce, b"kept-" + nonce)

    def test_wifi_uses_the_ticket_kept(self):
        self.net["wifi"] = True
        self.keep()
        self.assertEqual(self.in_task(self.app.jit_device), "session 2")
        self.assertEqual(self.events[-1], "installed on session 1 with kept-nonce-1")
        self.assertNotIn("Apple on Wi-Fi", self.events)
        self.assertEqual(self.events[:2], ["Developer disk image", "files on mobile data"])

    def test_the_nonce_changed(self):
        self.net["wifi"] = True
        self.keep(b"older")
        self.assertEqual(self.in_task(self.app.jit_device), "session 2")
        self.assertEqual(self.events[-2:], ["Apple on Wi-Fi", "installed on session 1 with ticket-nonce-1"])
        # What Apple signed is kept: a second install with the same nonce needs no Apple.
        self.events.clear()
        self.in_task(self.app.jit_device)
        self.assertEqual([e for e in self.events if e.startswith("Apple")], [])
        self.assertEqual(self.jit.kept_ticket(self.identity, self.chip, b"nonce-1")[0], b"ticket-nonce-1")
        # Another device, another image: no.
        self.assertIsNone(self.jit.kept_ticket(self.identity, {"img4_chip_ecid": 1}, b"nonce-1"))
        self.assertIsNone(self.jit.kept_ticket(dict(self.identity, **{"Cryptex1,Version": "27"}), self.chip, b"nonce-1"))

    def test_the_kept_ticket_refused(self):
        self.net["wifi"] = True
        self.keep()
        self.refuse[0] = True
        self.in_task(self.app.jit_device)
        self.assertEqual(self.events[-2:], ["Apple on Wi-Fi", "installed on session 1 with ticket-nonce-1"])
        self.assertEqual(self.jit.kept_ticket(self.identity, self.chip, b"nonce-1")[0], b"ticket-nonce-1")

    def test_before_ios_26_4_the_image_mounter_takes_it(self):
        from baristore.device import mounter
        stored = [None]
        for name, fake in (("mounted", lambda s: False), ("kept_ticket", lambda s, image: stored[0]),
                           ("signing", lambda s: self.events.append("asked %s" % s) or ("about", 77, b"nonce")),
                           ("ticket", lambda client, *about: self.events.append("Apple signs") or b"new"),
                           ("mount", lambda s, image, trust, ticket: self.events.append((image, trust, ticket)))):
            self.addCleanup(setattr, mounter, name, getattr(mounter, name))
            setattr(mounter, name, fake)
        self.jit.ddi_files = lambda client, progress, image: (None, ["image", "trust"])
        self.net["wifi"] = self.kept[0] = True
        self.app.facts = {"ProductType": "iPhone12,1", "OSVersion": "18.7"}
        self.assertEqual(self.in_task(self.app.jit_device), "session 2")
        self.assertEqual(self.events, ["asked session 1", "Apple signs", ("image", "trust", b"new")])
        # The ticket the device kept: no Apple.
        self.events.clear()
        stored[0] = b"kept"
        self.in_task(self.app.jit_device)
        self.assertEqual(self.events, [("image", "trust", b"kept")])
        self.app.facts["OSVersion"] = "26.4"
        self.assertIs(self.app.disk_image(), self.jit.CRYPTEX)

    def test_airplane_mode_asks_nothing_and_goes_to_the_device(self):
        self.net["cellular"] = False
        self.kept[0] = True
        self.keep()
        self.assertEqual(self.in_task(self.app.jit_device), "session 2")
        self.assertEqual(self.events, ["nonce from session 1", "installed on session 1 with kept-nonce-1"])
        self.assertEqual(self.asked, [])

    def test_mobile_data_in_the_waits_airplane_mode_asks_for(self):
        self.assertEqual(self.in_task(self.app.jit_device), "session 3")
        # The question, the files on mobile data, Airplane Mode on for the nonce, off for Apple, on for the install.
        self.assertEqual(self.events, ["No Wi-Fi", "Developer disk image", "files on mobile data", "airplane_on",
                                       "nonce from session 1", "airplane_off", "Apple on mobile data", "airplane_on",
                                       "installed on session 2 with ticket-nonce-1", "airplane_on"])

    def test_the_kept_ticket_saves_the_apple_step_in_airplane_mode(self):
        a = self.app
        a.on_mobile_data = True
        self.kept[0] = True
        self.net["cellular"] = False
        self.keep()
        self.in_task(a.jit_device)
        self.assertEqual(self.events, ["airplane_on", "nonce from session 1", "installed on session 1 with kept-nonce-1",
                                       "airplane_on"])

    def test_airplane_mode_without_the_files(self):
        # The first JIT, in Airplane Mode: off for the files, on again for a session of its own (the first one was
        # dropped as Airplane Mode went off), off for Apple, on for the install.
        self.net["cellular"] = False
        self.in_task(self.app.jit_device)
        self.assertEqual(self.events, ["airplane_off", "Developer disk image", "files on mobile data", "airplane_on",
                                       "nonce from session 2", "airplane_off", "Apple on mobile data", "airplane_on",
                                       "installed on session 3 with ticket-nonce-1", "airplane_on"])


class AppIdHolders(unittest.TestCase):
    def test_an_app_store_app_does_not_hold_baristores_app_id(self):
        # Issue 63: YouTube from the App Store (com.google.ios.youtube) on the device, BariStore's own App ID for the
        # IPA under it.
        ids = [type("Id", (), {"identifier": i, "name": n, "expires": ""})()
               for i, n in (("com.google.ios.youtube.TEAM1", "YouTube"), ("com.google.ios.youtube.TEAM1.share", "Share"),
                            ("com.google.ios.youtube.widget", "Widget"))]
        apps = [("com.google.ios.youtube", "YouTube")]
        rows = {r["identifier"]: (r["app"], r["note"]) for r in app_mod.label_app_ids(ids, apps, [], "TEAM1")}
        self.assertEqual(rows["com.google.ios.youtube.TEAM1"][0], "")
        self.assertEqual(rows["com.google.ios.youtube.TEAM1.share"][0], "")
        self.assertEqual(rows["com.google.ios.youtube.widget"], ("YouTube", "extension"))
        # BariStore's own app under its App ID is still the holder, with its extension.
        own = [("com.google.ios.youtube.TEAM1", "YouTube")]
        rows = {r["identifier"]: r["app"] for r in app_mod.label_app_ids(ids, own, [], "TEAM1")}
        self.assertEqual((rows["com.google.ios.youtube.TEAM1"], rows["com.google.ios.youtube.TEAM1.share"]),
                         ("YouTube", "YouTube"))


class Offline(unittest.TestCase):
    def setUp(self):
        clear_sources()

    def tearDown(self):
        clear_sources()

    def test_one_warning_when_no_address_is_found(self):
        # Issue 60 (S26): every source's address not found is a-Shell off the internet; one source that answers
        # is not.
        saved = store.read_source
        self.addCleanup(setattr, store, "read_source", saved)
        store.save_sources([store.source("https://a.example/s.json", "A", n=0),
                            store.source("https://b.example/s.json", "B", n=1)])
        found = {}

        def read(url, c=None):
            if url not in found:
                raise store.SourceError(store.why(http.HttpError("DNS lookup failed (nodename nor servname provided)")))
            return found[url]
        store.read_source = read
        store.refresh()
        self.assertTrue(store.offline())
        found["https://a.example/s.json"] = {"url": "https://a.example/s.json", "name": "A", "identifier": "a",
                                             "apps": [], "news": []}
        store.refresh()
        self.assertFalse(store.offline())


class SelfUpdate(unittest.TestCase):
    def test_the_version_updates_shows(self):
        # E21: Updates shows BariStore as the other apps: the version the branch holds, and Now (its own).
        from baristore import update
        saved = update.published
        self.addCleanup(setattr, update, "published", saved)
        a = app_mod.App()
        for published, shown in (("99.0.0", "99.0.0"), (update.VERSION, None), ("0.1.0", None)):
            update.published = lambda: published
            a.check_self_update()
            self.assertEqual(a.snapshot()["self_update"], shown)

    def test_what_is_new(self):
        """Shown once after an update, with the news of every version in between; never at a first start (issue 111)."""
        from unittest.mock import patch
        from baristore import update
        news = update.listed_changes({"9.0.0": {"en": ["c", 1], "tr": ["ç"]}, "9.1.0": {"en": ["d"]}, "8.0.0": {"en": ["b"]},
                                      "x": {"en": ["?"]}, "6.0.0": {"tr": ["?"]}, "5.0.0": 1})
        self.assertEqual([c["version"] for c in news], ["9.1.0", "9.0.0", "8.0.0"])
        self.assertEqual(news[1]["notes"], {"en": ["c"], "tr": ["ç"]})
        self.assertEqual(update.listed_changes([1]), [])
        self.addCleanup(state.save_settings, {"version_seen": "", "setup_done": False})
        for version, seen, done, shown in (
                ("9.1.0", "8.0.0", True, ["9.1.0", "9.0.0"]), ("9.1.0", "9.1.0", True, []),
                ("9.1.0", "", True, ["9.1.0"]),                       # updated from one that kept no version
                ("9.1.0-alpha.2", "9.1.0-alpha.1", True, ["9.1.0"]),  # each test build
                ("9.2.0", "9.1.0", True, []), ("9.1.0", "", False, [])):
            state.save_settings({"version_seen": seen, "setup_done": done})
            with patch.object(update, "VERSION", version), patch.object(update, "listed_changes", return_value=news):
                self.assertEqual([c["version"] for c in update.unseen() or []], shown, (version, seen))
        self.assertEqual(state.settings()["version_seen"], "9.1.0", "a first start has seen its own")

    def test_when_the_apps_expire(self):
        """`baristore expiry`, for a widget or a Shortcut (issue 65): the first to expire first, no network."""
        import json
        from unittest.mock import patch
        from baristore import main
        self.addCleanup(install.save_installed, [])
        now, out = int(time.time()), []
        install.save_installed([install.Installed(bundle_id="b", name="B", expires=now + 3 * 86400 + 60),
                                install.Installed(bundle_id="a", name="A", expires=now + 60),
                                install.Installed(bundle_id="n", name="N")])
        with patch.object(main, "say", out.append):
            self.assertEqual((main.expiry(False), main.expiry(True)), (0, 0))
            install.save_installed([])
            main.expiry(False)
            main.expiry(True)
        at = time.strftime("%Y-%m-%d %H:%M", time.localtime(now + 60))
        self.assertEqual(out[0], "A: " + at)
        self.assertTrue(out[1].startswith("B: "))
        self.assertEqual([(x["name"], x["device"], x["days"]) for x in json.loads(out[2])], [("A", "", 0), ("B", "", 3)])
        self.assertEqual(json.loads(out[4]), [])


class ReadJson(unittest.TestCase):
    # The page asks for the state every 0.9 s: settings and installed apps are read again only when they changed.
    def test_read_again_once_changed(self):
        state.save_settings({"theme": "dark"})
        self.assertEqual(state.settings()["theme"], "dark")
        state.settings()["anisette_servers"].append("https://x")      # a caller's change stays its own
        self.assertEqual(state.settings()["anisette_servers"], [])
        state.save_settings({"theme": "light"})
        self.assertEqual(state.settings()["theme"], "light")
        install.save_installed([install.Installed(bundle_id="a.b.TEAM", name="A", version="1")])
        e = install.installed()[0]
        e.ids["x"] = "y"
        self.assertEqual(install.installed()[0].ids, {})
        install.save_installed([install.Installed(bundle_id="a.b.TEAM", name="A", version="2")])
        self.assertEqual(install.installed()[0].version, "2")
        install.save_installed([])
        state.save_settings({"theme": "system"})

    def test_what_another_build_left(self):
        """M11: settings and installed apps another build wrote (keys this one does not know, values of another
        type, entries that are no record) are read for what they hold of this one's; the page's state is made."""
        settings_path, registry = state.path("settings.json"), install.registry_path()
        self.addCleanup(lambda: (install.save_installed([]), state.write_private(settings_path, "{}")))
        state.write_private(settings_path, json.dumps({
            "theme": "dark", "swipe": "bridge", "keep_id": "yes", "news_off": "all", "jit_scripts": [],
            "anisette_servers": [7, "https://a.example"], "language": None, "setup_done": True}))
        s = state.settings()
        self.assertEqual((s["theme"], s["keep_id"], s["news_off"], s["jit_scripts"], s["language"], s["setup_done"]),
                         ("dark", True, [], {}, "", True))
        self.assertNotIn("swipe", s)
        state.write_private(registry, json.dumps([
            1, "com.a", None, {"bundle_id": 5, "name": ["x"], "ids": [], "options": "bad", "expires": "soon"},
            {"bundle_id": "com.b.TEAM", "name": "B", "version": "2", "ipa_build": 3, "shelf": {"x": 1}}]))
        entries = install.installed()
        self.assertEqual([(e.bundle_id, e.name, e.ids, e.expires, e.ipa_build) for e in entries],
                         [("com.b.TEAM", "B", {}, 0, "")])
        self.assertNotIn("shelf", entries[0].json())
        a = app_mod.App()
        self.assertEqual([x["name"] for x in a.snapshot()["installed"]], ["B"])
        state.write_private(registry, "[{broken")
        self.assertEqual(install.installed(), [])
        state.write_private(settings_path, "\x00")
        self.assertEqual(state.settings()["theme"], "system")

if __name__ == "__main__":
    unittest.main()
