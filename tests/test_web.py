"""The page's server on Linux, with the real App: the key and the Host it
answers to, Add IPA's upload, a file shared with LiveContainer, a task
refused while another runs, exports saved when the page has no share
sheet, Install to LiveContainer without the device, the iOS version, a
Shortcut's task taken by the running store only while it is in front.

    python3 -I tests/test_web.py"""

import http.client
import json
import os
import plistlib
import socket
import sys
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import helpers  # noqa: E402
from baristore import app as app_mod, bridge as bridge_mod, state, web  # noqa: E402

KEY = "a" * 32


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Web(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.makedirs(state.home(), exist_ok=True)
        cls.app = app_mod.App()
        cls.port = free_port()
        cls.quit = threading.Event()
        cls.web = web.Web(cls.app, cls.port, KEY, cls.quit.set)
        cls.web.start()

    @classmethod
    def tearDownClass(cls):
        cls.web.stop()

    def request(self, method, path, body=None, host=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        h = {"Host": host or "127.0.0.1:%d" % self.port}
        h.update(headers or {})
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r, data

    def action(self, **request):
        r, data = self.request("POST", "/%s/api/action" % KEY, json.dumps(request).encode(),
                               headers={"Content-Type": "application/json"})
        return json.loads(data)

    def test_the_log_keeps_to_what_changes_something(self):
        said = []
        real, web.log = web.log, said.append
        self.addCleanup(lambda: setattr(web, "log", real))
        for name in ("check", "cache_size", "front", "history", "bridge_bar", "catalog_refresh", "dismiss", "answer"):
            self.action(action=name)
        self.assertEqual([x for x in said if x.startswith("page:")], [])
        self.action(action="source_off", url="https://example.invalid/a.json", off=True)
        self.assertIn("page: source_off", said)

    def test_a_library_for_an_app(self):
        from baristore import libraries
        post = lambda name, data: json.loads(self.request("POST", "/%s/api/library?name=%s" % (KEY, name), data)[1])
        got = post("My%20Tweak%2B.dylib", helpers.library())
        self.assertTrue(got["ok"], got)
        self.assertEqual(libraries.shown(got["library"]), "My Tweak+.dylib")
        self.assertEqual(web._options({"libraries": [got["library"], 5]}).libraries, [got["library"]])
        self.assertEqual(web._options({"libraries": "x"}).libraries, [])
        self.assertEqual(post("a.dylib", b"PK"), {"ok": False, "message": "a.dylib is not a .dylib for this device."})

    def test_key_and_host(self):
        r, data = self.request("GET", "/%s/" % KEY)
        self.assertEqual(r.status, 200)
        self.assertIn(b'src="page/core.js"', data)
        # Each of the page's files, and nothing else under page/.
        from baristore import web
        for name, kind in web.PAGE_FILES.items():
            r, body = self.request("GET", "/%s/page/%s" % (KEY, name))
            self.assertEqual((r.status, r.getheader("Content-Type")), (200, kind))
            self.assertTrue(body)
        self.assertEqual(self.request("GET", "/%s/page/../web.py" % KEY)[0].status, 404)
        self.assertEqual(self.request("GET", "/%s/page/index.html" % KEY)[0].status, 404)
        self.assertEqual(self.request("GET", "/%s/" % KEY, host="localhost:%d" % self.port)[0].status, 200)
        self.assertEqual(self.request("GET", "/%s/" % KEY, host="evil.example:%d" % self.port)[0].status, 403)
        self.assertEqual(self.request("GET", "/%s/" % ("b" * 32))[0].status, 404)
        r, _ = self.request("GET", "/%s" % KEY)
        self.assertEqual((r.status, r.getheader("Location")), (301, "/%s/" % KEY))
        r, data = self.request("GET", "/%s/api/ping" % KEY)
        self.assertEqual(json.loads(data)["busy"], False)
        self.assertTrue(self.web.answers())

    def test_file_chunks(self):
        src = os.path.join(helpers.scratch("web"), "A.ipa")
        info = plistlib.dumps({"CFBundleIdentifier":"com.example.a","CFBundleExecutable":"A"})
        helpers.make_ipa(src,[("Payload/A.app/Info.plist",info,0o644)])
        with open(src,"rb") as f:
            data = f.read()
        def send(offset, part, cancel=False):
            route = "/%s/api/part?id=%s&total=%d&offset=%d" % (KEY,"d"*32,len(data),offset)
            if cancel:
                route += "&cancel=1"
            return json.loads(self.request("POST",route,part)[1])
        self.assertEqual(send(0,data[:30])["next"],30)
        self.assertFalse(send(31,data[31:])["ok"])
        self.assertTrue(send(0,b"",True)["ok"])
        self.assertFalse(send(30,data[30:])["ok"])
        self.assertTrue(send(0,data[:30])["ok"])
        result = send(30,data[30:])
        self.assertEqual(result["size"],len(data))
        with open(result["path"],"rb") as f:
            self.assertEqual(f.read(),data)
        os.remove(result["path"])

    def test_upload_and_share(self):
        src = os.path.join(helpers.scratch("web"), "A.ipa")
        info = plistlib.dumps({"CFBundleIdentifier": "com.example.a", "CFBundleExecutable": "A",
                               "CFBundleDisplayName": "Example", "CFBundleShortVersionString": "1.0"})
        helpers.make_ipa(src, [("Payload/A.app/Info.plist", info, 0o644),
                               ("Payload/A.app/A", helpers.macho(0x4000), 0o755),
                               ("Payload/A.app/big.bin", os.urandom(5 << 20), 0o644)])
        with open(src, "rb") as f:
            data = f.read()
        r, body = self.request("POST", "/%s/api/upload" % KEY, data)
        got = json.loads(body)
        self.assertTrue(got["ok"], got)
        self.assertEqual((got["name"], got["bundle_id"], got["version"], got["size"]),
                         ("Example", "com.example.a", "1.0", len(data)))
        self.assertTrue(os.path.isfile(got["path"]))
        # Install to LiveContainer of an added IPA: LiveContainer downloads it from this address.
        share = web.Share(got["path"])
        try:
            url = share.url()
            self.assertTrue(url.startswith("http://127.0.0.1:%d/share/" % self.port))
            r, served = self.request("GET", url[len("http://127.0.0.1:%d" % self.port):])
            self.assertEqual((r.status, served), (200, data))
            # The server's thread marks it done after its last write, which the client may read first.
            until = time.monotonic() + 5
            while not share.done() and time.monotonic() < until:
                time.sleep(0.01)
            self.assertTrue(share.done())
            self.assertEqual(share.sent(), len(data))
        finally:
            share.close()
        self.assertEqual(self.request("GET", url[len("http://127.0.0.1:%d" % self.port):])[0].status, 404)

    def test_a_share_has_its_content_type(self):
        path = os.path.join(helpers.scratch("web"), "My App.mobileconfig")
        with open(path, "wb") as f:
            f.write(b"profile")
        plain, typed = web.Share(path), web.Share(path, "application/x-apple-aspen-config")
        try:
            for share, kind in ((plain, "application/octet-stream"), (typed, "application/x-apple-aspen-config")):
                self.assertTrue(share.url().endswith("/My%20App.mobileconfig"))
                r, served = self.request("GET", share.url()[len("http://127.0.0.1:%d" % self.port):])
                self.assertEqual((r.status, r.getheader("Content-Type"), served), (200, kind, b"profile"))
        finally:
            plain.close()
            typed.close()

    def test_not_an_ipa(self):
        before = set(os.listdir(state.path("ipas"))) if os.path.isdir(state.path("ipas")) else set()
        r, body = self.request("POST", "/%s/api/upload" % KEY, b"not a zip" * 100)
        self.assertFalse(json.loads(body)["ok"])
        self.assertEqual(set(os.listdir(state.path("ipas"))), before)

    def test_one_task_at_a_time(self):
        release = threading.Event()
        self.assertTrue(self.app.spawn("Holding", {"action": "update", "bundle_id": "com.x"},
                                       lambda a: release.wait(10) and "held"))
        try:
            # The app it is about, whose icon the page shows with the task.
            self.assertEqual({k: self.app.snapshot()["task"][k] for k in ("action", "app")},
                             {"action": "update", "app": "com.x"})
            got = self.action(action="refresh_all")
            self.assertEqual(got, {"ok": False, "message": web.BUSY})
            got = self.action(action="app_options", bundle_id="x", name="X", increased_memory=True)
            self.assertFalse(got["ok"])
        finally:
            release.set()
        for _ in range(100):
            if not self.app.busy():
                break
            threading.Event().wait(0.05)
        self.action(action="dismiss")
        self.assertEqual(self.action(action="nonsense")["ok"], False)

    def wait_task(self):
        until = time.monotonic() + 20
        while self.app.busy() and time.monotonic() < until:
            time.sleep(0.02)
        task = self.app.snapshot()["task"]
        self.action(action="dismiss")
        return task

    def test_an_error_a_new_sign_in_helps_says_so(self):
        from baristore.apple import gsa, portal
        for error, signin in ((gsa.SignInLost("refused"), True), (portal.SessionEnded(gsa.SIGN_IN_LOST), True),
                              (portal.PortalError("developer services: no answer"), False)):
            for action, name in (("app_ids", "load_app_ids"), ("certificates", "certificates")):
                with patch.object(self.app, name, side_effect=error):
                    r = self.action(action=action)
                self.assertEqual((r["ok"], r["message"], r.get("signin", False)), (False, str(error), signin))

    def test_sources(self):
        """Sources' actions: added once read, turned off and on, imported
        (E22), dragged, removed; the page sees each by `catalog_rev`."""
        import shutil
        from baristore import http as http_mod, store
        for name in ("sources.json", "defaults-seen", "catalog.json", "news.json"):
            if os.path.exists(state.path(name)):
                os.remove(state.path(name))
        shutil.rmtree(state.path("sources"), ignore_errors=True)
        store.save_sources([])

        class Answer:
            ok, status = True, 200

            def __init__(self, letter):
                self.letter = letter

            def json(self):
                return {"name": self.letter.upper(), "apps": [{"bundleIdentifier": "com.%s.app" % self.letter,
                                                              "name": self.letter, "version": "1",
                                                              "downloadURL": "https://dl.example/x.ipa"}]}

        def get(c, url, accept):
            if "slow" in url:
                raise http_mod.HttpError("it did not answer in time", True)
            return Answer(url[8])

        saved = store.get
        store.get = get
        self.addCleanup(lambda: setattr(store, "get", saved))
        catalog = lambda: json.loads(self.request("GET", "/%s/api/catalog" % KEY)[1])
        rev = self.app.snapshot()["catalog_rev"]
        a, b = "https://a.example/s.json", "https://b.example/s.json"
        self.assertEqual(self.action(action="source_add", url=a), {"ok": True, "message": "A"})
        self.assertEqual(self.action(action="source_add", url=a + "/"),
                         {"ok": False, "message": "You have this source already: A."})
        self.assertEqual([x["bundle_id"] for x in catalog()["apps"]], ["com.a.app"])
        self.assertGreater(self.app.snapshot()["catalog_rev"], rev)
        self.action(action="source_off", url=a, off=True)
        got = catalog()
        self.assertEqual((got["apps"], got["sources"][0]["off"]), ([], True))
        self.action(action="source_off", url=a, off=False)
        self.assertEqual([x["bundle_id"] for x in catalog()["apps"]], ["com.a.app"])
        # Import: each read, eight at a time; those that cannot be read are not added, and said why.
        self.assertEqual(self.action(action="sources_import", urls=[b, "https://slow.example/s.json", a, b + " ", 7]),
                         {"ok": True, "message": "started"})
        task = self.wait_task()
        self.assertEqual((task["title"], task["step"]), ("Sources added", "Added: 1 · Already there: 1 · Not read: 1."))
        got = catalog()
        self.assertLess(time.time() - got["imported"].pop("at"), 10)
        self.assertEqual(got["imported"], {"added": ["B"], "already": [a], "failed": [
            {"url": "https://slow.example/s.json", "why": "It did not answer in time."}]})
        self.assertEqual([x["name"] for x in got["sources"]], ["A", "B"])
        self.assertEqual([x["bundle_id"] for x in got["apps"]], ["com.a.app", "com.b.app"])
        self.action(action="sources_import", urls=[" "])
        self.assertEqual(self.wait_task()["error"], "No source addresses to import.")
        self.action(action="sources_import", urls=["https://x%d.example/s.json" % n for n in range(501)])
        self.assertEqual(self.wait_task()["error"], "Up to 500 sources can be imported at a time.")
        # A drag changes the order shown only.
        self.action(action="sources_order", urls=[b, a])
        self.assertEqual([x["name"] for x in catalog()["sources"]], ["B", "A"])
        self.assertEqual([x["name"] for x in store.sources()], ["B", "A"])
        self.assertEqual(self.action(action="source_remove", url=a), {"ok": True, "message": "removed"})
        got = catalog()
        self.assertEqual(([x["name"] for x in got["sources"]], [x["bundle_id"] for x in got["apps"]]),
                         (["B"], ["com.b.app"]))
        self.assertIsNone(store.kept(a))
        # A catalog built from an older list (a refresh ending as a source is added) is not shown over a newer.
        older = store.build()
        self.action(action="source_add", url=a)
        self.app.show_built(older)
        self.assertEqual([x["name"] for x in catalog()["sources"]], ["B", "A"])
        self.assertEqual(len(catalog()["apps"]), 2)

    def test_a_link_to_the_running_store(self):
        """`baristore open …` while a store runs: the page shows the link, in the command's own window when no
        other shows the page (an iPad's new window), and the command says where it opened."""
        from baristore import bridge as bridge_mod, main
        said, shown = [], []
        saved = main.say, main.show_page, bridge_mod.context
        main.say, main.show_page = said.append, shown.append
        self.addCleanup(lambda: (setattr(main, "say", saved[0]), setattr(main, "show_page", saved[1]),
                                 setattr(bridge_mod, "context", saved[2])))
        running = main.Running(self.port, KEY)
        bridge_mod.context = lambda: ""
        self.assertEqual(main.open_link(["ipa", "https://example.org/a.ipa"], running, {}), 0)
        self.assertEqual(said, ["The link opened in BariStore."])
        link = self.app.snapshot()["link"]
        self.assertEqual((link["kind"], link["parts"], link["window"]), ("ipa", ["https://example.org/a.ipa"], ""))
        bridge_mod.context = lambda: "W 1"
        self.assertEqual(main.open_link(["thing"], running, {}), 0)
        self.assertEqual(shown, [running.url() + "?w=W%201"])
        link = self.app.snapshot()["link"]
        self.assertEqual((link["error"], link["window"]), ("This link's kind is not known: thing.", "W 1"))
        # What another process sends is read again here.
        self.assertEqual(self.action(action="link", link={"kind": "app", "parts": ["a/b"]}, window=""),
                         {"ok": True, "message": "there"})
        self.assertEqual(self.app.snapshot()["link"]["error"], "This is not an app's identifier: a/b.")
        self.action(action="link_done", id=self.app.snapshot()["link"]["id"])
        self.assertIsNone(self.app.snapshot()["link"])

    def test_livecontainer_without_the_device(self):
        # Off Wi-Fi or without LocalDevVPN LiveContainer's sources cannot be
        # read: it downloads the app itself (1.4.0).
        from baristore import store
        from baristore.device import session
        app = {"name": "X", "bundle_id": "x.y"}
        version = {"url": "https://s.example/x.ipa", "source_url": "https://s.example/s.json"}
        opened = []
        saved = store.sources, self.app._version, self.app.lc_sources, self.app.open_livecontainer
        self.addCleanup(lambda: (setattr(store, "sources", saved[0]), setattr(self.app, "_version", saved[1]),
                                 setattr(self.app, "lc_sources", saved[2]),
                                 setattr(self.app, "open_livecontainer", saved[3])))
        store.sources = lambda: [{"url": "https://s.example/s.json", "name": "S"}]
        self.app._version = lambda key, index: (app, version)

        def unreachable():
            raise session.NoRoute(session.NO_VPN)
        self.app.lc_sources = unreachable
        self.app.open_livecontainer = opened.append
        self.assertEqual(self.app.lc_install("x", 0), "LiveContainer downloads and installs X.")
        self.app.lc_sources = lambda: []
        self.assertIn("in its Sources now", self.app.lc_install("x", 0))
        self.assertEqual(opened, ["livecontainer://install?url=https%3A%2F%2Fs.example%2Fx.ipa",
                                  "livecontainer://source?url=https%3A%2F%2Fs.example%2Fs.json"])

    def test_check_wakes_a_wait(self):
        # The task square's Check wakes the wait the task is in.
        self.assertFalse(self.app.checked.is_set())
        self.assertTrue(self.action(action="wait_check")["ok"])
        self.assertTrue(self.app.checked.is_set())
        self.app.checked.clear()

    def test_certificates_kept_for_offline(self):
        # The list Apple gave last shows off Wi-Fi too (1.4.0-alpha.5); signing
        # out forgets it.
        from baristore.apple import portal
        listed = [{"serial": "AB12", "name": "iPhone Developer"}]

        class Cert:
            def __init__(self, d):
                self.d = d

            def json(self):
                return self.d

        class FakePortal:
            def __init__(self, *a):
                pass

            def certificate_list(self, team):
                return [Cert(d) for d in listed]
        saved = portal.Portal, self.app.apple, self.app.team
        self.addCleanup(lambda: (setattr(portal, "Portal", saved[0]), setattr(self.app, "apple", saved[1]),
                                 setattr(self.app, "team", saved[2])))
        portal.Portal = FakePortal
        self.app.apple = lambda: (None, None)
        self.app.team = lambda: type("Team", (), {"id": "TEAM"})()
        self.assertEqual(self.action(action="kept_certificates"), {"ok": True})
        self.assertEqual(self.action(action="certificates")["list"], listed)
        kept = self.action(action="kept_certificates")
        self.assertEqual(kept["list"], listed)
        self.assertLessEqual(abs(kept["at"] - time.time()), 5)
        self.app.sign_out()
        self.assertEqual(self.app.kept_certificates(), {})

    def test_ios_version(self):
        # Setup refuses below iOS 27: SystemVersion.plist, else the Darwin version.
        import io
        from baristore import ashell
        real_open, real_uname = getattr(ashell, "open", None), ashell.os.uname
        term = os.environ.get("TERM_PROGRAM")

        def restore():
            if real_open is None:
                del ashell.open
            else:
                ashell.open = real_open
            ashell.os.uname = real_uname
            os.environ.pop("TERM_PROGRAM", None)
            if term is not None:
                os.environ["TERM_PROGRAM"] = term
            ashell.ios_version.cache_clear()
        self.addCleanup(restore)

        def version(plist, darwin="26.2.0", term="a-Shell"):
            def fake_open(path, mode="r"):
                if plist is None:
                    raise FileNotFoundError(path)
                return io.BytesIO(plistlib.dumps(plist))
            ashell.open = fake_open
            ashell.os.uname = lambda: type("U", (), {"release": darwin})()
            os.environ["TERM_PROGRAM"] = term
            ashell.ios_version.cache_clear()
            return ashell.ios_version()
        self.assertEqual(version({"ProductName": "iPhone OS", "ProductVersion": "27.2.1"}), "27.2.1")
        self.assertEqual(version({"ProductName": "iPadOS", "ProductVersion": "26.4"}), "26.4")
        self.assertIsNone(version({"ProductName": "macOS", "ProductVersion": "27.0"}))
        self.assertEqual(version(None, "26.2.0"), "27")
        self.assertEqual(version(None, "25.0.0"), "26")
        self.assertEqual(version(None, "24.1.0"), "18")
        self.assertIsNone(version(None, term="xterm"))

    def test_hidden_and_cancel(self):
        before = self.app.hidden_at
        r, _ = self.request("POST", "/%s/api/hidden" % KEY, b"")
        self.assertEqual(r.status, 204)
        self.assertGreater(self.app.hidden_at, before)
        self.assertTrue(self.action(action="cancel")["ok"])
        self.assertTrue(self.app.cancelled.is_set())
        self.app.cancelled.clear()

    def test_opened_when_the_page_went_hidden(self):
        # isForeground run from Python's thread answers 0 (in front) every time: the page's beacon decides.
        from baristore import ashell
        saved = ashell._run
        ashell._run = lambda args, timeout=10, data=None: 0
        try:
            sent = time.time()
            hidden = lambda: sent + 1 if time.time() > sent + 0.6 else 0.0
            self.assertTrue(ashell.open_url("livecontainer://x", hidden))
            started = time.monotonic()
            self.assertFalse(ashell.open_url("livecontainer://x", lambda: 0.0))
            self.assertGreater(time.monotonic() - started, 3.5)
        finally:
            ashell._run = saved

    def test_reports_open_as_github_issues(self):
        import urllib.parse
        from types import SimpleNamespace
        from baristore import ashell, doctor
        from baristore.apple import gsa
        gsa.Account(email="jane.doe@example.com", first_name="Jane", last_name="Doe").save()
        state.write_private(state.path("team"), "ABCDE12345\nJane Doe\nfree")
        saved = doctor.flow.load_record, self.app.open_app, ashell.copy
        doctor.flow.load_record = lambda: SimpleNamespace(peer=SimpleNamespace(name="Jane's iPhone", model="iPhone14,5",
                                                                               udid="0000"))
        opened, copied = [], []
        self.app.open_app = lambda url: opened.append(url) or True
        ashell.copy = lambda text: copied.append(text) or True
        try:
            with open(state.path("baristore.log"), "w") as f:
                f.write("".join("line %d: paired with Jane's iPhone, jane.doe@example.com; Developer Mode on\n" % i
                                for i in range(400)))

            def parts(url):
                self.assertTrue(url.startswith(doctor.ISSUES + "?"))
                self.assertLessEqual(len(url), doctor.URL_LIMIT)
                return dict(urllib.parse.parse_qsl(url.split("?", 1)[1]))

            url, whole, cut = doctor.issue(self.app, "bug", "  It  stops ", "Pairing stops at 3 of 5.", True)
            q = parts(url)
            self.assertEqual((q["title"], q["labels"]), ("[Bug] It stops", "bug"))
            self.assertEqual(cut, doctor.LOG)
            self.assertNotIn("photo", q["body"])
            for text in (q["body"], whole):
                self.assertNotIn("jane.doe@example.com", text)
                self.assertNotIn("Jane's iPhone", text)
                self.assertIn("Developer Mode", text)
            self.assertIn("line 399: paired with [hidden]", q["body"])
            self.assertNotIn("line 210:", q["body"])
            self.assertTrue("line 210:" in whole, "the whole report has the lines the link left out")
            self.assertIn("BariStore %s" % doctor.VERSION, q["body"].split("<details>")[0])
            url, _, cut = doctor.issue(self.app, "bug", "", "It stops.", False)
            self.assertFalse(cut)
            self.assertNotIn("<details>", parts(url)["body"])
            self.assertEqual(parts(url)["title"], "[Bug] It stops.")
            url, _, cut = doctor.issue(self.app, "idea", "Dark icons", "Please " + "很" * 3000, True)
            self.assertEqual(cut, doctor.ALL)
            self.assertEqual(parts(url), {"title": "[Feature Request] Dark icons", "body": doctor.PASTE,
                                          "labels": "enhancement"})
            got = self.action(action="report", kind="bug", title="It stops", text="At 3 of 5.", logs=True)
            self.assertEqual((got["ok"], got["opened"]), (True, True))
            self.assertIn("too long", got["message"])
            self.assertTrue("line 210:" in copied[-1])
            # Photos the page copied: the issue says to paste them, and a cut log does not go over them.
            copied.clear()
            got = self.action(action="report", kind="bug", title="It stops", text="At 3 of 5.", logs=True, photos=2)
            self.assertEqual((got["opened"], got["copied"], copied), (True, False, []))
            self.assertNotIn("too long", got["message"])
            self.assertIn("the 2 photos side by side.", parts(opened[-1])["body"].split("<details>")[0])
            got = self.action(action="report", kind="idea", title="Dark icons", text="Please " + "很" * 3000, photos=1)
            self.assertTrue(got["copied"] and "Paste the photo BariStore copied here." in copied[-1])
            self.assertFalse(self.action(action="report", kind="idea", title=" ", text="")["ok"])
        finally:
            doctor.flow.load_record, self.app.open_app, ashell.copy = saved
            for name in ("account.plist", "team", "baristore.log"):
                os.remove(state.path(name))

    def test_log_is_public(self):
        from types import SimpleNamespace
        from baristore import doctor
        from baristore.apple import gsa
        gsa.Account(email="Jane.Doe@Example.com", first_name="Jane", last_name="Doe").save()
        state.write_private(state.path("team"), "ABCDE12345\nAcme Studio\nfree")
        udid = "00008110-001A2B3C4D5E6F78"
        saved = doctor.flow.load_record, doctor.enterprise.load_all
        doctor.flow.load_record = lambda: SimpleNamespace(peer=SimpleNamespace(name="Kitchen Phone", model="iPhone14,5",
                                                                               udid=udid))
        doctor.enterprise.load_all = lambda: [SimpleNamespace(name="Big Corp Distribution", team="ZZZZZ99999",
                                                              team_name="Big Corp Ltd")]
        home = os.path.expanduser("~")
        secrets = ["jane.doe@example.com", "Jane", "ABCDE12345", "Acme Studio", "Kitchen Phone", udid, "stranger@mail.org",
                   "user:pass", "token=abc123", home + "/Documents", "Big Corp", "ZZZZZ99999"]
        try:
            with open(state.path("baristore.log"), "w") as f:
                f.write("pair: JANE.DOE@EXAMPLE.COM is Jane of Acme Studio\n"
                        "install: com.example.app.ABCDE12345 on Kitchen Phone %s\n"
                        "cert: Big Corp Distribution of Big Corp Ltd, ZZZZZ99999\n"
                        "mail stranger@mail.org\n"
                        "store: https://user:pass@example.com/apps/list.json?token=abc123#frag\n"
                        "Traceback: File \"%s/Documents/x.py\", line 3; Developer Mode\n" % (udid, home))
            for text in (doctor.report(self.app, False), doctor.issue(self.app, "bug", "It stops", "Jane", True)[1]):
                for secret in secrets:
                    self.assertNotIn(secret, text.replace("[hidden]", ""))
                    self.assertNotIn(secret.lower(), text.lower().replace("[hidden]", ""))
                self.assertIn("https://example.com/…", text)
                self.assertNotIn("list.json", text)
                self.assertIn("[hidden]", text)
                self.assertIn("[email]", text)
                self.assertIn("~/Documents/x.py", text)
                self.assertIn("Developer Mode", text)
        finally:
            doctor.flow.load_record, doctor.enterprise.load_all = saved
            for name in ("account.plist", "team", "baristore.log"):
                os.remove(state.path(name))

    def test_languages(self):
        # The page's catalogs, under the key like the page; no other file of the package.
        r, data = self.request("GET", "/%s/lang/tr.json" % KEY)
        self.assertEqual((r.status, r.getheader("Content-Type")), (200, "application/json; charset=utf-8"))
        self.assertEqual(json.loads(data)["Language"], "Dil")
        self.assertEqual(self.request("GET", "/%s/lang/xx.json" % KEY)[0].status, 404)
        self.assertEqual(self.request("GET", "/%s/lang/../web.py" % KEY)[0].status, 404)
        self.assertEqual(self.request("GET", "/lang/tr.json")[0].status, 404)

    def test_pictures_too_big_come_back_smaller(self):
        """Without Pillow (a-Shell mini) a picture is served as it is, not kept by the browser, until the page sends
        a copy that fits back (/api/picture); then that copy is served, kept by the browser."""
        import urllib.parse
        from baristore import icons, png
        url = "https://example.com/icon.png"
        path = icons._path(url, icons.ICON)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        big, small = png.encode(512, 512, bytes(512 * 512 * 3)), png.encode(120, 120, bytes(120 * 120 * 3))
        with open(path, "wb") as f:
            f.write(big)
        icon = "/%s/icon?u=%s" % (KEY, urllib.parse.quote(url, safe=""))
        r, data = self.request("GET", icon)
        self.assertEqual((r.status, data, r.getheader("Cache-Control")), (200, big, "no-store"))
        picture = "/%s/api/picture?u=%s&s=%d" % (KEY, urllib.parse.quote(url, safe=""), icons.ICON)
        self.assertEqual(self.request("POST", picture, big)[0].status, 400)
        self.assertEqual(self.request("POST", "/%s/api/picture?u=x&s=120" % KEY, small)[0].status, 400)
        self.assertEqual(self.request("POST", picture, small)[0].status, 204)
        r, data = self.request("GET", icon)
        self.assertEqual((data, r.getheader("Cache-Control")), (small, "private, max-age=86400"))
        self.assertEqual(self.request("POST", picture, small)[0].status, 400)    # it fits already

    def test_save_export(self):
        import base64
        got = self.action(action="save_export", name="BariStore-Pairing.plist",
                          base64=base64.b64encode(b"<plist/>").decode())
        self.assertTrue(got["ok"])
        self.assertIn("a-Shell › BariStore › BariStore-Pairing.plist", got["message"])
        with open(os.path.join(state.exports(), "BariStore-Pairing.plist"), "rb") as f:
            self.assertEqual(f.read(), b"<plist/>")
        self.assertFalse(self.action(action="save_export", name="../evil.txt", base64="AA==")["ok"])

    def test_certificate_for_another_baristore(self):
        # Export to BariStore on another device: the same .p12 named .bscert, which AirDrop does not hand to
        # Settings as a profile (owner, 1.4.3); saved where Files shows it when the page has no share sheet.
        import base64
        from baristore.apple import portal as portal_mod
        from baristore.sign import p12
        ident, _, _ = helpers.identity()
        self.app.signing_cert = lambda serial="": portal_mod.DevCert(ident.leaf, ident.key, "1A2B", "")
        try:
            f = self.app.export_certificate(True)
            plain = self.app.export_certificate()
        finally:
            del self.app.signing_cert
        self.assertEqual((f["name"], f["type"]), ("BariStore-Certificate.bscert", "application/octet-stream"))
        self.assertEqual((plain["name"], plain["type"]), ("BariStore-Certificate.p12", "application/x-pkcs12"))
        self.assertEqual(p12.open_p12(base64.b64decode(f["base64"]), f["password"])[0], ident.leaf)
        got = self.action(action="save_export", name=f["name"], base64=f["base64"])
        self.assertTrue(got["ok"])
        self.assertIn("BariStore-Certificate.bscert", got["message"])

    def test_the_bridge(self):
        # The page's load finds its web view; it asks again as it comes in front and as its size changes; it clears
        # a-Shell's history and turns WebKit's swipes on and off; quitting cancels the task, puts a-Shell back and
        # shows its terminal.
        class Bridge:
            on = True

            def __init__(self):
                self.calls = []

            def start(self, url):
                self.calls.append(("start", url))
                return True

            def state(self):
                return {"on": True, "edges": True}

            def hide_nav(self):
                self.calls.append(("bar",))
                return True

            def window_shows(self, window, url):
                return window == "w1" and url == web_url

            own = None

            def own_shows(self, window):
                return bool(self.own) and window == self.own.window

            def to_window(self, show, close):
                self.calls.append(("to_window", show, close))

            def stop(self, to_terminal=False):
                self.calls.append(("stop", to_terminal))

            def ipad(self):
                return False

            def clear_history(self):
                self.calls.append(("history",))
                return True

            def shown(self):
                return self.terminal_away

            terminal_away = True
        saved, b = self.web.bridge, Bridge()
        web_url = self.web.url()
        self.web.bridge = b
        try:
            self.request("GET", "/%s/" % KEY)
            self.assertEqual(b.calls, [("start", web_url)])
            _, data = self.request("GET", "/%s/api/state" % KEY)
            self.assertEqual(json.loads(data)["bridge"], {"on": True, "edges": True})
            self.assertTrue(self.action(action="front")["ok"])
            self.assertEqual(self.action(action="bridge_bar")["message"], "hidden")
            self.assertEqual(b.calls[1:], [("start", web_url), ("bar",)])
            self.assertEqual(self.action(action="window_shows", window="w1")["message"], "yes")
            self.assertEqual(self.action(action="window_shows", window="w2")["message"], "")
            # BariStore's own view in window w3: that window needs nothing; another is closed for it, after 0.6 s,
            # and a-Shell's browser is never opened.
            b.own = bridge_mod.Own(None, None, "w3")
            self.assertEqual(self.action(action="window_shows", window="w3")["message"], "own")
            self.assertEqual(self.action(action="window_shows", window="")["message"], "own")
            before = len(b.calls)
            self.assertEqual(self.action(action="window_shows", window="w1")["message"], "other")
            until = time.monotonic() + 5
            while len(b.calls) == before and time.monotonic() < until:
                time.sleep(0.01)
            self.assertEqual(b.calls[before:], [("to_window", "w3", "w1")])
            b.own = None
            # The page comes anew: a-Shell's entries before it go, and it is told whether the edges are its own.
            got = self.action(action="history")
            self.assertEqual((got["message"], got["bridge"]["edges"]), ("cleared", True))
            self.assertEqual(b.calls[-2:], [("start", web_url), ("history",)])
            # The exit screen hidden: a reload (the page asks again) or a-Shell going away (its window keeps the
            # web view) does not quit; the terminal in front of it does.
            self.quit.clear()
            self.web.left_look = 0.05
            # A reload: the page asks for the state while shown.
            self.request("POST", "/%s/api/hidden?quit" % KEY, b"")
            self.request("GET", "/%s/api/state" % KEY)
            time.sleep(0.5)
            self.assertFalse(self.quit.is_set())
            # a-Shell went away: its window keeps the web view, in its window.
            self.request("POST", "/%s/api/hidden?quit" % KEY, b"")
            time.sleep(0.6)
            self.assertFalse(self.quit.is_set())
            # The terminal in front: out of its window, and the hidden page goes on polling every 0.9 s.
            b.terminal_away = False
            self.request("POST", "/%s/api/hidden?quit" % KEY, b"")
            for _ in range(3):
                self.request("GET", "/%s/api/state?hidden" % KEY)
                time.sleep(0.02)
            self.assertTrue(self.quit.wait(10))
            self.assertEqual(b.calls[-1], ("stop", True))
            self.web.quitting = False
            self.quit.clear()
            self.assertEqual(self.action(action="quit")["message"], "bye")
            self.assertTrue(self.quit.wait(10))
            self.assertEqual(b.calls[-1], ("stop", True))
        finally:
            self.web.bridge = saved
            self.quit.clear()

    def test_the_theme_reaches_the_bridge(self):
        # The theme changes what BariStore's own view shows, once the page has its answer; nothing else does.
        done, calls = threading.Event(), []

        class Bridge(bridge_mod.Bridge):
            def look(self, theme):
                calls.append(theme)
                done.set()

        saved = self.web.bridge
        self.web.bridge = Bridge()
        self.addCleanup(lambda: setattr(self.web, "bridge", saved))
        self.addCleanup(state.save_settings, {"theme": "system"})
        self.assertEqual(self.action(action="settings", settings={"oled": True})["message"], "saved")
        self.assertEqual(self.action(action="settings", settings={"theme": "dark"})["message"], "saved")
        self.assertTrue(done.wait(10))
        self.assertEqual(calls, ["dark"])
        self.assertNotIn("hide" + "_bar", state.settings())

    def test_the_store_presents_its_own_view_whenever_it_can(self):
        """main.serving: BariStore's own view at every start, an update from a build without one too; a-Shell's
        browser only where it cannot be presented (the way 1.5.0 opened the page)."""
        import queue
        from baristore import ashell, main
        said, shown, front = [], [], []

        class Store:
            def refresh_catalog(self):
                pass

            def _drop_session(self, wait):
                pass

        class Server:
            def watch(self):
                pass

            def stop(self):
                pass

        class Bridge:
            def __init__(self, own=None, presents=True):
                self.own, self.presents, self.presented, self.loaded, self.asked = own, presents, [], [], []

            def present(self, url, window, theme):
                self.presented.append(url)
                return self.presents

            def load(self, url):
                self.loaded.append(url)

            def window_shows(self, window, url):
                self.asked.append(url)
                return False

        saved = main.say, main.show_page, ashell.show_browser
        main.say, main.show_page, ashell.show_browser = said.append, shown.append, lambda: front.append(1) or False
        self.addCleanup(lambda: (setattr(main, "say", saved[0]), setattr(main, "show_page", saved[1]),
                                 setattr(ashell, "show_browser", saved[2])))
        old = main.Running(50001, KEY)
        new = main.Running(50002, KEY)

        def serve(bridge, running, restarted, last=None):
            events = queue.Queue()
            events.put("quit")
            shown.clear()
            front.clear()
            main.serving(Store(), Server(), bridge, running, last, restarted, {"lines": queue.Queue()}, events)
            return bridge

        b = serve(Bridge(), new, False)                                 # a start
        self.assertEqual((b.presented, shown), ([new.url()], []))
        b = serve(Bridge(), new, True, new)                             # after an update, from a build with none
        self.assertEqual((b.presented, shown), ([new.url()], []))
        b = serve(Bridge(presents=False), new, True, new)               # cannot, and the page waits at this address
        self.assertEqual((b.presented, shown, b.asked), ([new.url()], [], []))
        b = serve(Bridge(presents=False), new, True, old)               # cannot, and the port moved
        self.assertEqual(shown, [new.url()])
        b = serve(Bridge(presents=False), new, False)                   # cannot, a start: a-Shell's browser
        self.assertEqual((b.asked, shown), ([new.url()], [new.url()]))
        b = serve(Bridge(own=object()), new, True, new)                 # an own view an update handed over
        self.assertEqual((b.presented, b.loaded, shown), ([], [], []))
        b = serve(Bridge(own=object()), new, True, old)
        self.assertEqual((b.presented, b.loaded, shown), ([], [new.url()], []))

    def test_a_second_run_in_another_window_while_the_own_view_is_open(self):
        from baristore import main
        said, shown = [], []
        saved = main.say, main.show_page, bridge_mod.context
        main.say, main.show_page = said.append, shown.append
        self.addCleanup(lambda: (setattr(main, "say", saved[0]), setattr(main, "show_page", saved[1]),
                                 setattr(bridge_mod, "context", saved[2])))
        running = main.Running(self.port, KEY)
        calls = []

        class Bridge:
            own = bridge_mod.Own(None, None, "w1")

            def own_shows(self, window):
                return window == "w1"

            def to_window(self, show, close):
                calls.append((show, close))

        saved_bridge = self.web.bridge
        self.web.bridge = Bridge()
        self.addCleanup(lambda: setattr(self.web, "bridge", saved_bridge))
        bridge_mod.context = lambda: "w1"
        main.show_again(running)
        self.assertEqual((said, shown), ([], []))                      # its own window: nothing to do
        bridge_mod.context = lambda: "w2"
        main.show_again(running)
        self.assertEqual((said, shown), (["BariStore is open in its other window."], []))
        until = time.monotonic() + 5
        while not calls and time.monotonic() < until:
            time.sleep(0.01)
        self.assertEqual(calls, [("w1", "w2")])                        # that window in front, this one closed
        bridge_mod.context = lambda: ""
        main.show_again(running)
        self.assertEqual((len(said), shown), (1, []))                  # never a-Shell's browser with an own view

    def test_add_home_checks_the_app_itself(self):
        # The page names the app; the store finds it, and never takes an address or an icon from the page.
        from baristore import install, lcapps
        started = []
        real = self.app.spawn
        self.app.spawn = lambda title, retry, job, renew=True: started.append((title, retry)) or True
        self.addCleanup(lambda: setattr(self.app, "spawn", real))
        saved = install.installed()
        self.addCleanup(install.save_installed, saved)
        install.save_installed([install.Installed(bundle_id="com.a.b.TEAM", original_id="com.a.b", name="Ab", icon_url="https://x.example/i.png")])
        lcapps.save("com.lc", [{"bundle_id": "com.c.d", "folder": "D.app", "name": "Dee", "icon": ""}])
        self.addCleanup(lambda: os.remove(state.path("lc-apps.json")))
        self.assertEqual(self.action(action="add_home", app="")["message"], "started")
        self.assertEqual(self.action(action="add_home", app="com.a.b", url="https://evil.example/", icon="x")["message"], "started")
        self.assertEqual(self.action(action="add_home", app="lc com.c.d")["message"], "started")
        self.assertEqual([t for t, _ in started],
                         ["Adding BariStore to the Home Screen", "Adding Ab to the Home Screen", "Adding Dee to the Home Screen"])
        self.assertEqual(started[1][1]["action"], "add_home")           # Try again asks the same again
        for bad, why in (("com.nope", "BariStore did not install com.nope."), ("lc com.nope", "LiveContainer does not have com.nope, "
                         "or hides or locks it."), ("a b c", "BariStore did not install a b c."), ("../x", "BariStore did not install ../x."),
                         ("lc a/b", "BariStore did not install lc a/b."), ("lc  com.c.d", "BariStore did not install lc  com.c.d.")):
            self.assertEqual(self.action(action="add_home", app=bad), {"ok": False, "message": why}, bad)
        self.assertEqual(len(started), 3)

    def test_leaving_the_exit_screen_without_certainty_or_with_a_failure(self):
        class Bridge:
            on = True
            answer = None
            calls = []

            def shown(self):
                return self.answer

            def stop(self, to_terminal=False):
                raise RuntimeError("the main thread")
        w = web.Web(self.app, 0, KEY, threading.Event().set, Bridge())
        w.left_look = 0.01
        done = threading.Event()
        w.quit = done.set
        w.quit_if_left(time.time())                     # the bridge cannot tell: stays
        self.assertFalse(w.quitting)
        w.bridge.answer = True
        w.quit_if_left(time.time())                     # in a window all along: stays
        self.assertFalse(w.quitting)
        w.bridge.answer = False
        w.quit_if_left(time.time())
        self.assertTrue(w.quitting)
        self.assertTrue(done.wait(10))                  # the bridge failed meanwhile: the command still ends
        w.bridge.on = False
        w.quitting = False
        w.quit_if_left(time.time())                     # no bridge: runs on
        self.assertFalse(w.quitting)

    def test_watch_makes_a_hung_listener_again(self):
        # A listener that takes connections but never answers (each check hangs until its timeout).
        w = web.Web(self.app, free_port(), KEY, lambda: None)
        w.tick, w.every, w.gap = 0.05, 0.2, 0.6
        made = []
        w.server = type("S", (), {"shutdown": lambda s: None, "server_close": lambda s: None})()
        w.answers = lambda timeout=3: threading.Event().wait(0.4)
        w.start = lambda: (made.append(1), w.stopped.set())
        t = threading.Thread(target=w.watch, daemon=True)
        t.start()
        t.join(10)
        web.Share.port = self.port
        self.assertEqual(made, [1])

    def test_no_listener_made_again_once_stopped(self):
        # An update stops the listener: a check making it again then would keep the next build off the port.
        w = web.Web(self.app, free_port(), KEY, lambda: None)
        w.start()
        w.stop()
        w.make_again()
        web.Share.port = self.port
        self.assertFalse(w.answers())

    def watch_through(self, waits, answers, asked=0.0, left=0.0, bridge=None):
        """Web.watch over a fake listener: its waits last as `waits` says (a long one is a-Shell stopped), then
        it ends. How often it made the listener again, the pages it opened, the page's address."""
        w = web.Web(self.app, free_port(), KEY, lambda: None, bridge)
        w.every, w.gap, w.wait_page = 0.1, 0.3, 0.1
        w.asked_at, w.left_at = asked, left
        made, opened, lasting = [], [], iter(waits)
        w.server = type("S", (), {"shutdown": lambda s: None, "server_close": lambda s: None})()
        w.answers = lambda timeout=3: answers(w)
        w.start = lambda: made.append(1)

        class Waits:
            def is_set(self):
                return False

            def wait(self, _):
                d = next(lasting, None)
                if d is not None:
                    time.sleep(d)
                return d is None
        w.stopped = Waits()
        saved = web.ashell.show_page
        web.ashell.show_page = opened.append
        try:
            w.watch()
        finally:
            web.ashell.show_page = saved
            web.Share.port = self.port
        return len(made), opened, w.url()

    def test_listener_made_again_at_once_after_a_stop(self):
        # iOS took the listener while a-Shell was stopped: made again as a-Shell comes back, not checks later.
        self.assertEqual(self.watch_through([0.5], lambda w: False)[0], 1)
        # One that still answers is kept.
        self.assertEqual(self.watch_through([0.5], lambda w: True)[0], 0)
        # Otherwise two misses in a row, a check every 0.1 s.
        self.assertEqual(self.watch_through([0.06, 0.06], lambda w: False)[0], 0)
        self.assertEqual(self.watch_through([0.06] * 6, lambda w: False)[0], 1)

    def test_a_blank_page_opened_again(self):
        # Back in front, a-Shell reloads the page before the listener answers: a page iOS ended stays blank,
        # and asks for nothing. Opened again once.
        now = time.time()
        _, opened, url = self.watch_through([0.5, 0.06, 0.06], lambda w: True, asked=now)
        self.assertEqual(opened, [url])
        # Stopped again before it was judged: judged after the last stop.
        _, opened, url = self.watch_through([0.5, 0.5, 0.06, 0.06], lambda w: True, asked=now)
        self.assertEqual(opened, [url])
        # Not yet: the page has 0.1 s.
        self.assertEqual(self.watch_through([0.5, 0.03], lambda w: True, asked=now)[1], [])

        # The page asks for something after a-Shell came back: it is there.
        def asks(w):
            w.asked_at = time.time()
            return True
        self.assertEqual(self.watch_through([0.5, 0.06, 0.06], asks, asked=now)[1], [])
        # It was left before a-Shell was stopped, or never there.
        self.assertEqual(self.watch_through([0.5, 0.06, 0.06], lambda w: True, asked=now, left=now + 0.01)[1], [])
        self.assertEqual(self.watch_through([0.5, 0.06, 0.06], lambda w: True)[1], [])
        # No stop, no page opened.
        self.assertEqual(self.watch_through([0.06, 0.06], lambda w: True, asked=now - 60)[1], [])

    def test_a_page_its_module_ended(self):
        # A shown page that falls silent as a program works is gone, and is loaded again once; one in the background
        # is only stopped, and one with no program is left alone.
        now = time.time()
        for program, hidden, silent, lost in ((True, 0, 0.1, True), (True, now + 9, 0.1, False), (True, 0, 60, False),
                                              (False, 0, 0.1, False)):
            at = type("Run", (), {"lost": False})() if program else None
            with patch.object(self.app, "program", at), patch.object(self.app, "hidden_at", hidden), \
                    patch.object(web.Web, "silent", silent), patch.object(web.Web, "shown_at", now, create=True):
                shown = lambda w: setattr(w, "shown_at", now) or True
                opened = self.watch_through([0.12] * 4, shown, asked=now)[1]
            self.assertEqual((len(opened), bool(at and at.lost)), (int(lost), lost))

    def test_a_module_from_files(self):
        from baristore import modules
        import test_modules
        post = lambda body: self.request("POST", "/%s/api/module" % KEY, body)
        r, data = post(test_modules.package(news=[{"title": "x", "body": "y"}]))
        answer = json.loads(data)
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(answer["preview"]["manifest"]["name"], "Notes")
        self.assertEqual(json.loads(post(b"not a zip")[1])["ok"], False)
        with patch.object(modules, "PACK", 100):
            self.assertEqual(post(bytes(200))[0].status, 413)
        self.app.modules.pending.clear()

    def test_a_blank_page_loaded_again_by_the_bridge(self):
        # With the bridge, in its own web view (no history entry), and only while a-Shell shows it.
        class Bridge:
            on, shows, reloaded, own = True, True, 0, None

            def active(self):
                return False

            def shown(self):
                return self.shows

            def reload(self):
                self.reloaded += 1
                return True

            def ipad(self):
                return True         # nothing caught: an iPad's links come in windows of their own
        now = time.time()
        b = Bridge()
        self.assertEqual(self.watch_through([0.5, 0.06, 0.06], lambda w: True, asked=now, bridge=b)[1], [])
        self.assertEqual(b.reloaded, 1)
        b.shows = False
        self.watch_through([0.5, 0.06, 0.06], lambda w: True, asked=now, bridge=b)
        self.assertEqual(b.reloaded, 1)

    def test_the_own_view_s_page_that_went_black(self):
        """Issue 186: iOS ends the page's process, and nothing loads BariStore's own view again. After a stop whatever
        the page said before it; with no stop, once it asks nothing with a-Shell in front."""
        class Bridge:
            on, own, front, reloaded = True, object(), True, 0

            def shown(self):
                return True

            def active(self):
                return self.front

            def reload(self):
                self.reloaded += 1
        now = time.time()
        b = Bridge()
        self.watch_through([0.5, 0.06, 0.06], lambda w: True, asked=now, left=now + 0.01, bridge=b)
        self.assertEqual(b.reloaded, 1)
        alive = lambda w: setattr(w, "asked_at", time.time()) or True
        for front, answers, silent, reloads in ((True, lambda w: True, 0.2, 1), (False, lambda w: True, 0.2, 0),
                                                (True, alive, 0.3, 0), (True, lambda w: True, 60, 0)):
            b = Bridge()
            b.front = front
            with patch.object(web.Web, "lost", silent), patch.object(web.Web, "shown", 1):
                self.watch_through([0.1] * 26, answers, asked=now, bridge=b)
            self.assertEqual(b.reloaded, reloads, (front, silent))

    def test_the_page_there_or_left(self):
        before = time.time()
        self.request("GET", "/%s/api/ping" % KEY)
        self.request("POST", "/%s/api/hidden" % KEY, b"")
        self.assertLess(self.web.asked_at, before)          # the watch's checks and a beacon are not the page
        self.request("GET", "/%s/api/state" % KEY)
        self.assertGreaterEqual(self.web.asked_at, before)
        self.assertLess(self.web.left_at, self.web.asked_at)
        r, _ = self.request("POST", "/%s/api/hidden?left" % KEY, b"")
        self.assertEqual(r.status, 204)
        self.assertGreaterEqual(self.web.left_at, self.web.asked_at)

    def test_front_while_the_page_is_shown(self):
        # Shown, the page asks for the state every 0.9 s; hidden (a Picture in Picture) it says so, and the beacon
        # on going hidden ends it at once.
        ping = lambda: json.loads(self.request("GET", "/%s/api/ping" % KEY)[1])["front"]
        self.request("POST", "/%s/api/hidden" % KEY, b"")
        self.request("GET", "/%s/api/state?hidden" % KEY)
        self.assertFalse(ping())
        self.request("GET", "/%s/api/state" % KEY)
        self.assertTrue(ping())
        self.request("POST", "/%s/api/hidden" % KEY, b"")
        self.assertFalse(ping())
        self.request("GET", "/%s/api/state" % KEY)
        self.web.shown_at -= 3.5            # no ask for 3.5 s: a-Shell is not in front
        self.assertFalse(ping())

    def test_guest_commands_while_running(self):
        from unittest.mock import patch
        from baristore import main
        running = main.Running(self.port, KEY)
        with patch.object(main.Running, "load", return_value=running), patch.object(
                self.app, "enable_jit_lc", return_value="Opened") as start:
            self.assertEqual(main.main(["openlc", "org.example.Reader"]), 0)
            start.assert_called_once_with("org.example.Reader", with_jit=False)
            self.wait_task()
            self.assertEqual(main.main(["openjit", "lc", "net.example.Music"]), 0)
            start.assert_called_with("net.example.Music", None)
            self.wait_task()
            for line in ["baristore openlc org.other.App", "baristore openjit lc io.example.Video"]:
                self.assertTrue(main.guest_line(self.app, line))
                self.assertFalse(self.wait_task()["error"])
            self.assertEqual(start.call_count, 4)
            self.assertFalse(main.guest_line(self.app, "baristore openlc"))
            self.assertFalse(main.guest_line(self.app, "baristore openlc guest extra"))
            self.assertFalse(main.guest_line(self.app, "baristore openjit lc"))
            self.assertFalse(main.guest_line(self.app, "baristore update"))

    def test_guest_urls_without_page_polling(self):
        from unittest.mock import patch
        from baristore import links
        with patch.object(self.app, "enable_jit_lc", return_value="Opened") as start:
            for address, kind in [
                    ("ashellplus://baristore%20openlc%20org.demo.App", "lcstart"),
                    ("ashellmini://baristore%20open%20lcstart%20org.demo.App", "lcstart"),
                    ("ashell://baristore%20openjit%20lc%20org.demo.App", "lcjit"),
                    ("ashellplus://baristore%20open%20lcjit%20org.demo.App", "lcjit")]:
                link = links.read(links.from_url(address))
                self.assertEqual(link["kind"], kind)
                self.web.receive_link(link)
                self.assertFalse(self.wait_task()["error"])
                if kind == "lcstart":
                    start.assert_called_once_with("org.demo.App", with_jit=False)
                else:
                    start.assert_called_once_with("org.demo.App", None)
                start.reset_mock()
            self.assertTrue(self.action(action="link", link=link, window="other")["ok"])
            self.assertFalse(self.wait_task()["error"])
            start.assert_called_once_with("org.demo.App", None)

    def test_guest_cold_start(self):
        from unittest.mock import patch
        from baristore import main
        with patch.object(main.Running, "load", return_value=None), patch.object(
                app_mod.App, "enable_jit_lc", return_value="Opened") as start, patch.object(main.held, "start"):
            self.assertEqual(main.main(["openlc", "org.example.Cold"]), 0)
            start.assert_called_once_with("org.example.Cold", with_jit=False)

    def test_guest_restart_without_debugger(self):
        from unittest.mock import patch
        guest = {"name": "Reader", "bundle_id": "org.example.Reader", "folder": "Reader-2.app"}
        with patch.object(self.app, "jit_device", return_value="session"), patch.object(
                self.app, "lc_id", return_value="host"), patch.object(app_mod.services, "app_container"), patch.object(
                app_mod.lcapps, "find", return_value=(guest, "unused")) as find, patch.object(
                app_mod.lcapps, "give_container"), patch.object(app_mod.jit, "launch") as launch, patch.object(
                self.app, "_start_jit") as attach:
            self.assertTrue(self.action(action="openlc", bundle_id=guest["bundle_id"])["ok"])
            self.assertFalse(self.wait_task()["error"])
            launch.assert_called_once_with("session", "host", False, ["-selected", guest["folder"]])
            find.return_value = None
            self.assertTrue(self.action(action="openlc", bundle_id="unknown")["ok"])
            self.assertTrue(self.wait_task()["error"])
            self.assertEqual(launch.call_count, 1)
            attach.assert_not_called()

    def test_a_shortcut_task_goes_to_the_store_only_in_front(self):
        # owner, 1.4.1: a-Shell mini left in the app switcher, its store took the Refresh all Shortcut's task, iOS
        # stopped it, and the Shortcut said "The operation took too long"; the store refreshed once opened again.
        import contextlib
        import io
        from baristore import main

        class Elsewhere(main.Running):
            """The store as a-Shell's extension sees it: in another process."""
            def ask(self, path, body=None, timeout=4):
                answer = super().ask(path, body, timeout)
                if path == "api/ping" and answer:
                    answer["pid"] = -1
                return answer
        running = Elsewhere(self.port, KEY)
        saved = app_mod.App.refresh_all
        app_mod.App.refresh_all = lambda a: "Refreshed there." if a is self.app else "Refreshed here."

        def refresh():
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = main.refresh(*main.task_store(running))
            return code, out.getvalue().strip()
        try:
            self.request("POST", "/%s/api/hidden" % KEY, b"")
            self.assertEqual(main.task_store(running), (None, False))
            self.assertEqual(refresh(), (0, "Refreshed here."))
            self.request("GET", "/%s/api/state" % KEY)
            self.assertEqual(main.task_store(running), (running, False))
            self.assertEqual(refresh(), (0, "Refreshed there."))
            self.app.dismiss_task()
            # Execute Long Command runs the command in a-Shell itself: a store there runs as long as it does.
            self.request("POST", "/%s/api/hidden" % KEY, b"")
            here = main.Running(self.port, KEY)
            self.assertEqual(main.task_store(here), (here, False))
            self.assertEqual(refresh(), (0, "Refreshed here."))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main.refresh(*main.task_store(here)), 0)
            self.assertEqual(self.app.snapshot()["task"]["step"], "Refreshed there.")
            self.app.dismiss_task()
            self.assertTrue(self.app.busy_lock.acquire(blocking=False))
            try:
                for shown in (True, False):
                    if not shown:
                        self.request("POST", "/%s/api/hidden" % KEY, b"")
                    self.assertTrue(main.task_store(running)[1])
                    self.assertEqual(refresh(), (1, "Couldn't refresh the apps. BariStore is busy with another task."))
            finally:
                self.app.busy_lock.release()
        finally:
            app_mod.App.refresh_all = saved

    def test_progress_for_execute_long_command(self):
        # owner, 1.4.1: Execute Long Command took too long as well; iOS may end one that reports no progress.
        import contextlib
        import io
        from baristore import ashell, main
        sent, answer = [], [True]
        saved = ashell.progress, app_mod.App.refresh_all, main.progress

        def refresh_all(a):
            for n in range(3):
                a.step("Signing again: %d of 3" % (n + 1))
                time.sleep(1.1)
            return "Apps refreshed."
        ashell.progress = lambda done, total, text="": sent.append((done, total, text)) or answer[0]
        app_mod.App.refresh_all = refresh_all
        try:
            main.progress = main.Progress(True)
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main.refresh(None, False), 0)
            self.assertEqual(out.getvalue().strip(), "Apps refreshed.")
            self.assertGreaterEqual(len(sent), 3)
            counts = [d for d, _, _ in sent]
            self.assertEqual(counts, sorted(set(counts)))                      # it only grows
            self.assertTrue(all(t == main.Progress.TOTAL and 0 < d < t for d, t, _ in sent))
            self.assertIn("Signing again: 2 of 3", [text for _, _, text in sent])
            # Where a-Shell takes no progress (its extension), it is not asked again; nor for a command typed.
            sent.clear()
            answer[0] = False
            main.progress = main.Progress(True)
            with contextlib.redirect_stdout(io.StringIO()):
                main.refresh(None, False)
            self.assertEqual(len(sent), 1)
            sent.clear()
            main.progress = main.Progress(False)
            with contextlib.redirect_stdout(io.StringIO()):
                main.refresh(None, False)
            self.assertEqual(sent, [])
        finally:
            ashell.progress, app_mod.App.refresh_all, main.progress = saved

    def test_progress_text_is_plain_words(self):
        # ios_system joins a command's arguments and splits them again: no quotes, nothing a shell reads.
        from baristore import ashell
        ran, saved = [], ashell._run
        ashell._run = lambda args, timeout=10, data=None: ran.append(args) or 0
        try:
            self.assertTrue(ashell.progress(5, 100, "Couldn't sign \"Aidoku\": 40% <done> | $x"))
            self.assertEqual(ran[-1], ["progress", "5/100", "Couldn’t", "sign", "Aidoku", ":", "40%", "done", "x"])
            ashell.progress(6, 100, "Uygulamalar yenileniyor: 2 / 3")
            self.assertEqual(ran[-1], ["progress", "6/100", "Uygulamalar", "yenileniyor:", "2", "/", "3"])
        finally:
            ashell._run = saved

    def test_a_stopped_store_is_not_waited_for(self):
        # iOS stopped a-Shell: its listener still takes the connection (the kernel's backlog), nothing answers.
        from baristore import main
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen(8)
            started = time.monotonic()
            self.assertEqual(main.task_store(main.Running(s.getsockname()[1], KEY)), (None, False))
            self.assertLess(time.monotonic() - started, 2.5)

    def test_the_same_port_after_a_restart(self):
        # The page's last answers leave its port's connections in TIME_WAIT: the next build still gets the port.
        from baristore import main
        port = free_port()
        w = web.Web(self.app, port, KEY, lambda: None)
        w.start()
        for _ in range(3):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request("GET", "/%s/api/ping" % KEY, headers={"Host": "127.0.0.1:%d" % port})
            c.getresponse().read()
            c.close()
        w.stop()
        web.Share.port = self.port          # the store's own server again
        self.assertEqual(main.free_port(port), port)

    def test_listener_made_again(self):
        # As when iOS took a suspended a-Shell's sockets: the old listener is gone, a new one answers.
        self.web.server.shutdown()
        self.web.server.server_close()
        self.assertFalse(self.web.answers())
        self.web.start()
        self.assertTrue(self.web.answers())


if __name__ == "__main__":
    unittest.main()
