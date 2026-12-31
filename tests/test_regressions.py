"""Regression checks for catalog changes, interrupted writes and report previews."""

import ast
import importlib
import os
from pathlib import Path
import shutil
import sys
import threading
import time
import types
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers
from baristore import app, ashell, bridge, doctor, install, lcapps, main, state, store, validate, web

URL = "https://source.example/apps"


def source(name="A", url=URL):
    v = dict(version="2.0.0", downloadURL=url + "/app.ipa")
    a = dict(name=name, bundleIdentifier="example.app", versions=[v])
    apps = store.parse_source({"apps": [a]}, store.source(url, name))[1]
    return dict(url=url, name=name, identifier=name, apps=apps, news=[], at=100)


class Names(unittest.TestCase):
    def test_every_name_taken_from_a_module_is_there(self):
        """A function taken out while something still calls it shows only once that runs (issue 124: 1.7.0 took out
        crypto.aes_gcm_open, and no sign-in could end)."""
        root, missing, seen = Path(app.__file__).parent, [], 0
        for file in sorted(root.rglob("*.py")):
            if file.name == "command.py":
                continue        # runs as it is imported
            name = ".".join(("baristore", *file.relative_to(root).with_suffix("").parts)).removesuffix(".__init__")
            package = name if file.name == "__init__.py" else name.rpartition(".")[0]
            tree = ast.parse(file.read_text("utf-8"))
            own = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
            own |= {n.arg for n in ast.walk(tree) if isinstance(n, ast.arg)}
            here = {}
            for n in ast.walk(tree):
                if not isinstance(n, ast.ImportFrom) or not n.level:
                    continue
                source = importlib.import_module("." * n.level + (n.module or ""), package)
                for x in n.names:
                    if not hasattr(source, x.name):
                        try:
                            importlib.import_module(source.__name__ + "." + x.name)
                        except ImportError:
                            missing.append("%s:%d %s" % (name, n.lineno, x.name))
                            continue
                    if isinstance(getattr(source, x.name), types.ModuleType) and (x.asname or x.name) not in own:
                        here[x.asname or x.name] = getattr(source, x.name)
            for n in ast.walk(tree):
                if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in here:
                    seen += 1
                    if not hasattr(here[n.value.id], n.attr):
                        missing.append("%s:%d %s.%s" % (name, n.lineno, n.value.id, n.attr))
        self.assertEqual(missing, [])
        self.assertGreater(seen, 1000)


class Opening(unittest.TestCase):
    """Options › Open with a-Shell (issue 168): BariStore's line in a-Shell's .profile."""

    def setUp(self):
        self.docs = helpers.scratch("opening")
        self.addCleanup(shutil.rmtree, self.docs, True)
        os.makedirs(os.path.join(self.docs, ".baristore"))
        self.profile = os.path.join(self.docs, ".profile")
        home = patch.dict(os.environ, BARISTORE_HOME=os.path.join(self.docs, ".baristore"))
        home.start()
        self.addCleanup(home.stop)

    def test_only_its_own_line(self):
        self.assertFalse(ashell.opens_store())
        ashell.set_opens_store(True)
        self.assertTrue(ashell.opens_store())
        ashell.set_opens_store(False)
        self.assertFalse(os.path.exists(self.profile))
        for own in (b"export A=1\n# baristore\n", b"alias x='y \xff'\r\n\r\nls\r\n", b"echo hi"):
            with open(self.profile, "wb") as f:
                f.write(own)
            for _ in range(2):
                ashell.set_opens_store(True)
            with open(self.profile, "rb") as f:
                self.assertEqual(f.read(), own + (b"" if own.endswith(b"\n") else b"\n") + b"baristore --opening\n")
            ashell.set_opens_store(False)
            with open(self.profile, "rb") as f:
                self.assertEqual(f.read().rstrip(b"\n"), own.rstrip(b"\n"))

    def test_a_link_to_the_users_file_stays_one(self):
        real = os.path.join(self.docs, "mine")
        Path(real).write_text("ls\n")
        os.symlink(real, self.profile)
        ashell.set_opens_store(True)
        self.assertTrue(os.path.islink(self.profile))
        self.assertEqual(Path(real).read_text(), "ls\nbaristore --opening\n")

    def test_what_the_line_does(self):
        """a-Shell is given `baristore`; nothing beside a running store or in a Shortcut's or a link's window; the store
        runs here where a-Shell does not take it."""
        given, served = [], []
        took, folder, alive = True, self.docs, None
        make = Mock(return_value=types.SimpleNamespace(run_command=lambda *a: given.append(a) or took))
        running = types.SimpleNamespace(ask=lambda *a, **k: alive)
        with patch.object(bridge.Bridge, "make", make), patch.object(main.Running, "load", lambda: running), \
                patch.object(main, "serve", lambda *a: served.append(a) or 0), \
                patch.object(main.os, "getcwd", lambda: folder), patch.object(main.os, "chdir") as moved:
            self.assertEqual((main.main(["--opening"]), given, served), (0, [("baristore", "")], []))
            alive = {"ok": True}
            self.assertEqual((main.main(["--opening"]), len(given), served), (0, 1, []))
            alive, folder = None, "/private/var/mobile/Containers/Shared/AppGroup/X"
            self.assertEqual((main.main(["--opening"]), len(given), served), (0, 1, []))
            moved.assert_not_called()       # the command that waits starts where it would
            took, folder = False, self.docs
            self.assertEqual((main.main(["--opening"]), len(given), len(served)), (0, 2, 1))
            main.main(["--opening"], True)      # updated: into the new build
            self.assertEqual((len(given), len(served)), (2, 2))


class Changes(unittest.TestCase):
    def setUp(self):
        folder = helpers.scratch()
        self.addCleanup(shutil.rmtree, folder)
        env = patch.dict(os.environ, BARISTORE_HOME=folder)
        env.start()
        self.addCleanup(env.stop)
        store.save_sources([])
        self.app = app.App(reading=True)

    def test_missing_apps_are_visible_without_becoming_refresh_targets(self):
        team = "TESTTEAM01"
        self.app.i["setup"].update(signed_in=True, team=team)
        lc = install.Installed(bundle_id="com.kdt.livecontainer." + team, name="LiveContainer")
        install.save_installed([lc])
        games = [dict(bundle_id="org.nxnative.%s.%s" % (n, team), name="Pokémon Legends: " + name)
                 for n, name in enumerate(["Arceus", "Z-A"])]
        apps = games + [dict(bundle_id=lc.bundle_id, name=lc.name), dict(bundle_id="other.app", name="Other")]
        self.app.i["device_apps"] = apps  # saved list before the first device check
        self.assertEqual(self.app.snapshot()["other_apps"], [])
        self.app.device_apps_seen(apps + games, self.app.quiet())
        snap = self.app.snapshot()
        self.assertEqual(snap.get("other_apps", []), games)
        self.assertEqual([e["bundle_id"] for e in snap["installed"]], [lc.bundle_id])
        self.app.i["app_ids"] = {"list": [dict(identifier="other.app", app="Other"),
                                          dict(identifier="not.installed", app="")]}
        self.assertEqual(self.app.snapshot()["other_apps"], games + apps[-1:])
        self.app.i["app_ids"] = None
        self.app.device_apps_seen(apps[2:], self.app.quiet())
        self.assertEqual(self.app.snapshot()["other_apps"], [])

    def test_a_lost_reply_is_checked_on_the_device(self):
        """A new app, an update and a reinstall of the same build alike (issues 87 and 94): once iOS has put it there
        it is recorded; one that did not come fails, and nothing is ever sent twice."""
        from unittest.mock import Mock
        from baristore.device import services
        from baristore.device.tcp import TcpError
        bid = "org.nxnative.game.TESTTEAM01"
        entry = install.Installed(bundle_id=bid, name="Game", ipa_version="1", ipa_build="2")
        prepared = Mock(path=state.path("test.ipa"), size=100, main_id=bid, for_watch=None)
        shell = dict(CFBundleIdentifier="a.shell", Path="/A")
        found = lambda path, build="2": dict(CFBundleIdentifier=bid, CFBundleVersion=build, Path=path,
                                             CFBundleShortVersionString="1", ProfileValidated=True)
        lost = TcpError("the tunnel closed")
        for name, new, answers, came in (
                ("new, once iOS is done", True, [[shell], lost, [shell], [shell, found("/1")]], True),
                ("update", False, [[shell, found("/1", "1")], [shell, found("/1", "1")], [shell, found("/2")]], True),
                ("the same build again", False, [[shell, found("/1")], [shell, found("/2")]], True),
                ("the same build never came", False, [[shell, found("/1")]] + [[shell, found("/1")]] * 9, False),
                ("no list before", False, [lost, [shell, found("/2")]], False)):
            with self.subTest(name), patch.object(app, "CONFIRM_EVERY", 0.01), patch.object(app, "CONFIRM_FOR", 0.05), \
                    patch.object(services, "install", side_effect=services.InstallUnconfirmed()) as send, \
                    patch.object(services, "clear_staging") as clear, \
                    patch.object(self.app, "device", return_value=object()), \
                    patch.object(services, "installed_apps", side_effect=answers + [answers[-1]] * 99):
                install.save_installed([])
                ready = app.Ready(entry, prepared, install.Options(), new, None)
                job = app.Job(object(), None, None, "", "")
                if came:
                    self.app._put(job, ready)
                    clear.assert_called_once()
                else:
                    with self.assertRaises(services.InstallUnconfirmed):
                        self.app._put(job, ready)
                send.assert_called_once()
                self.assertEqual([e.bundle_id for e in install.installed()], [bid] if came else [])

    def test_another_tools_refresh_is_seen(self):
        """iLoader X or SideStore renewed an app's profiles (issue 89): My Apps shows until when they last now. One of
        another certificate or an older one changes nothing, nor does an extension it left as it was hold it back."""
        import datetime
        import plistlib
        from baristore import der
        from baristore.device import services
        (ident, _, _), (other, _, _) = helpers.identity(), helpers.identity()
        serial = der.read(der.cert_info(ident.leaf).serial)[0].content.hex().upper().lstrip("0")

        def profile(app_id, day, cert=ident.leaf):
            return b"\x30\x80" + plistlib.dumps({
                "DeveloperCertificates": [cert], "Entitlements": {"application-identifier": "TEAM." + app_id},
                "ExpirationDate": datetime.datetime.fromtimestamp(day * 86400, datetime.timezone.utc)
                .replace(tzinfo=None)}) + b"\0\0"

        entry = lambda bid, **kw: install.Installed(bundle_id=bid, name=bid, team="TEAM", cert_serial=serial,
                                                    expires=6 * 86400, **kw)
        install.save_installed([
            entry("lc", options=install.Options(main_profile=True), ids={"a": "lc", "b": "lc.share"}),
            entry("two", ids={"a": "two", "b": "two.widget"}), entry("half", ids={"a": "half", "b": "half.widget"}),
            entry("old"), entry("theirs")])
        profiles = [b"junk", profile("lc", 5), profile("lc", 8), profile("two", 9), profile("two.widget", 8),
                    profile("half", 9), profile("half.widget", 6), profile("old", 3), profile("theirs", 9, other.leaf)]
        with patch.object(self.app, "device", return_value=object()), \
                patch.object(services, "installed_apps", return_value=[
                    dict(CFBundleIdentifier=e.bundle_id) for e in install.installed()]), \
                patch.object(services, "installed_profiles", return_value=profiles) as listed:
            self.app.load_device_apps()
            days = {e.bundle_id: e.expires // 86400 for e in install.installed()}
            self.assertEqual(days, {"lc": 8, "two": 9, "half": 9, "old": 6, "theirs": 6})
            listed.side_effect = services.ServiceError("no")
            self.app.load_device_apps()

    def test_old_profiles_go_once_a_new_one_is_there(self):
        """Issue 117: of a free team's profiles only the newest of each App ID stays; one that has a certificate, an
        entitlement or a group the newest lacks, another team's and a paid one are left."""
        import datetime
        import plistlib
        from baristore.device import services

        def profile(uuid, app_id, day, certs=(b"a",), local=True, **ents):
            at = lambda d: datetime.datetime(2026, 12, 1) + datetime.timedelta(days=d)
            return b"\x30\x80" + plistlib.dumps({
                "UUID": uuid, "DeveloperCertificates": list(certs), "LocalProvision": local, "CreationDate": at(day - 7),
                "ExpirationDate": at(day), "Entitlements": {"application-identifier": app_id, **ents}}) + b"\0\0"
        g = lambda *names: {"com.apple.security.application-groups": list(names)}
        there = [
            profile("new", "TEAM.lc", 9, (b"a", b"b"), **g("x", "y")), profile("old1", "TEAM.lc", 8, **g("x")),
            profile("old2", "TEAM.lc", 3, **g("x")), profile("cert", "TEAM.lc", 8, (b"c",), **g("x")),
            profile("group", "TEAM.lc", 8, **g("z")), profile("memory", "TEAM.lc", 8, more=True),
            profile("only", "TEAM.other", 2), profile("t1", "TEAMX.lc", 2), profile("t2", "TEAMX.lc", 3),
            profile("p1", "TEAM.paid", 2, local=False), profile("p2", "TEAM.paid", 3, local=False), b"junk"]
        sent = []

        class Conn:
            open = classmethod(lambda cls, session, names: cls())
            close = lambda self: None

            def request(self, r):
                sent.append(r)
                return {"Status": 0, "Payload": there} if r["MessageType"] == "CopyAll" else {"Status": status}
        with patch.object(services, "ServiceConn", Conn):
            status = 0
            install.tidy_profiles(object(), "TEAM")
            self.assertEqual(sent[1:], [{"MessageType": "Remove", "ProfileID": u, "ProfileType": "Provisioning"}
                                        for u in ("old2", "old1")])
            status = 1          # refused: the install it follows went well all the same
            install.tidy_profiles(object(), "TEAM")
            sent.clear()
            install.tidy_profiles(object(), "")
            self.assertEqual(sent, [])

    def test_lc_link_is_not_an_installation(self):
        raw = "livecontainer://livecontainer-launch?bundle-name=Demo +.app&container-folder-name=Work"
        self.assertTrue(web.action(self.app, dict(action="lc_link_add", url=raw, label="Demo"), None)["ok"])
        snapshot = self.app.snapshot()
        link, = snapshot["lc_links"]
        self.assertEqual(set(link), {"id", "name"})
        self.assertEqual(link["name"], "Demo")
        self.assertIsNone(snapshot["lc_apps"])
        with patch.object(self.app, "open_app", return_value=True) as launch:
            self.assertTrue(web.action(self.app, dict(action="lc_link_open", id=link["id"]), None)["ok"])
            launch.assert_called_once_with(raw.replace(" +", "%20%2B"))
            self.assertTrue(web.action(self.app, dict(action="lc_link_remove", id=link["id"]), None)["ok"])
            self.assertFalse(web.action(self.app, dict(action="lc_link_open", id=link["id"]), None)["ok"])
            launch.assert_called_once()
        self.assertEqual(lcapps.bookmarks(), [])

    def test_lc_link_containers_deduplication_and_reset(self):
        base = "livecontainer://livecontainer-launch?bundle-name=A.app"
        lcapps.add_bookmark(base, "")
        self.assertEqual(lcapps.bookmarks()[0]["name"], "A")
        lcapps.add_bookmark(base, "Personal")
        lcapps.add_bookmark(base.replace("=A", "=%41"), "")
        lcapps.add_bookmark(base + "&container-folder-name=2", "Work")
        self.assertCountEqual([i["name"] for i in lcapps.bookmarks()], ["Personal", "Work"])
        self.app.reset()
        self.assertEqual(lcapps.bookmarks(), [])

    def test_lc_link_rejects_unrelated_actions_and_paths(self):
        prefix = "livecontainer://livecontainer-launch?bundle-name="
        for url in ["", "https://example.org", "livecontainer://install?bundle-name=A.app",
                    prefix + "Demo", prefix + "A.app&jit=true", prefix + "A.app&open-url=example",
                    prefix + "A.app&bundle-name=B.app", prefix + "A.app#x", prefix + "%FF.app",
                    prefix + "../A.app", prefix + "%2Ftmp.app", prefix + "A.app&container-folder-name=..",
                    prefix + "A.app&container-folder-name=%252f", prefix + "A.app%26x.app"]:
            with self.subTest(url=url):
                self.assertFalse(web.action(self.app, dict(action="lc_link_add", url=url), None)["ok"])
        self.assertEqual(lcapps.bookmarks(), [])

    def test_lc_link_rechecked_at_launch(self):
        link = "livecontainer://livecontainer-launch?bundle-name=A.app"
        lcapps.add_bookmark(link, "")
        key = lcapps.bookmarks()[0]["id"]
        path = Path(state.path("lc-links.json"))
        path.write_text(path.read_text().replace("A.app", "B.app"))
        with self.assertRaises(ValueError):
            lcapps.bookmark_url(key)
        path.write_text('{"%s":null}' % key)
        lcapps.add_bookmark(link, "Demo")
        self.assertEqual(lcapps.bookmark_url(key), link)

    def test_an_app_several_sources_list_updates_from_its_own(self):
        """Installed from A, an app is updated from A alone: B's newer version of the same app is no update (issue 146)."""
        def read(name, url, version):
            r = source(name, url)
            r["apps"][0]["versions"][0]["version"] = version
            return r

        store.add(URL, read=read("A", URL, "1.0.0"))
        store.add(URL + "B", read=read("B", URL + "B", "2.0.0"))
        self.app.sources_changed()
        entry = install.Installed(name="A", bundle_id="example.app.team", original_id="example.app",
                                  version="1.0.0", store_key="example.app", origin=URL)
        install.save_installed([entry])
        self.assertEqual(self.app.updates(), [])
        store.set_off(URL, False, read("A", URL, "1.5.0"))
        self.app.sources_changed()
        self.assertEqual([u["to"] for u in self.app.updates()], ["1.5.0"])

    def test_a_source_icon_stays_in_the_picture_cache(self):
        store.add(URL, read=dict(source(), icon="https://icons.example/s.png"))
        self.app.sources_changed()
        kept = []
        with patch("baristore.icons.prune", kept.extend), patch("baristore.icons.prefetch"):
            self.app._pictures()
            for t in threading.enumerate():
                if t.name == "icons":
                    t.join(5)
        self.assertIn("https://icons.example/s.png", kept)

    def test_offer_replaced_at_same_index(self):
        store.add(URL, read=source())
        store.add(URL + "B", read=source("B", URL + "B"))
        self.app.sources_changed()
        token = self.app.catalog()["apps"][0]["versions"][0]["offer"]
        store.set_off(URL, True)
        self.app.sources_changed()
        with self.assertRaises(app.TaskError):
            self.app.selected("example.app", 0, token)

    def test_change_during_download(self):
        store.add(URL, read=source())
        self.app.sources_changed()
        entry = install.Installed(name="A", bundle_id="example.app.team", original_id="example.app",
                                  version="1.0.0", store_key="example.app", origin=URL)
        install.save_installed([entry])
        token = self.app.updates()[0]["offer"]

        def change(v):
            self.app.i["catalog"][0]["versions"][0]["url"] += "?other"
            return "test.ipa"

        with patch.object(self.app, "fetch", change), patch.object(self.app, "sign_and_install") as sign:
            with self.assertRaises(app.TaskError):
                self.app.update_one(None, entry.bundle_id, expected=token)
            sign.assert_not_called()
        self.assertEqual(install.installed()[0].version, "1.0.0")

    def test_stale_refresh(self):
        store.add(URL, read=source())

        def replace(url, client):
            store.remove(url)
            store.add(url, read=source("B"))
            return source()

        with patch.object(store, "read_source", replace):
            self.assertEqual(store.refresh().listed[0]["name"], "B")
        self.assertEqual(store.kept(URL)["name"], "B")

    def test_clear_during_refresh(self):
        store.add(URL, read=source())

        def clear(url, client):
            self.app.clear_offline()
            return source()

        with patch.object(store, "read_source", clear):
            self.assertIsNone(store.refresh())
        self.assertIsNone(store.kept(URL))
        self.assertEqual(store.sources()[0]["url"], URL)
        self.assertEqual(self.app.catalog()["apps"], [])

    def test_disk_full(self):
        save = state.write_private

        def full(target, value):
            if target.endswith("sources.json"):
                raise OSError("disk full")
            save(target, value)

        with patch.object(state, "write_private", full):
            with self.assertRaises(store.SourceError):
                store.add(URL, read=source())
        self.assertFalse(store.sources())
        self.assertIsNone(store.kept(URL))

    def test_retry_record_only(self):
        entry = install.Installed(bundle_id="example.app", name="A")
        with patch.object(install.services, "install") as send:
            with patch.object(state, "write_private", side_effect=OSError("disk full")):
                with self.assertRaises(install.RegistryError):
                    install.install_signed(None, state.path("test.ipa"), entry, None)
            self.app.pending_records[entry.bundle_id] = (entry, None)
            self.app.save_records()
            send.assert_called_once()
        self.assertEqual(install.installed()[0].name, "A")
        self.assertFalse(self.app.pending_records)

    def test_cache_identity(self):
        v = source()["apps"][0]["versions"][0]
        self.assertNotEqual(store.cache_path(v), store.cache_path(dict(v, sha256="1" * 64)))

    def test_signature_refresh_wrong_build(self):
        path = state.path("test.ipa")
        Path(path).touch()
        entry = install.Installed(ipa_path=path, ipa_version="1", ipa_build="2", original_id="example.app")
        with patch.object(app.bundle, "peek") as peek, patch.object(self.app, "sign_and_install") as sign:
            peek.return_value.id = entry.original_id
            peek.return_value.version = "1"
            peek.return_value.build = "3"
            with self.assertRaises(app.TaskError):
                self.app.resign(app.Job(None, None, None, "", ""), entry)
            sign.assert_not_called()

    def test_a_version_another_tool_installed_is_not_replaced(self):
        entry = install.Installed(bundle_id="a.T", ipa_path=__file__, ipa_version="1.0", ipa_build="1", original_id="a")
        for there, kept in (("2.0", False), ("1.0", True), ("0.9", True), ("", True)):
            job = app.Job(object(), None, None, "", "")
            with patch.object(app.services, "installed_apps", return_value=[
                    {"CFBundleIdentifier": "a.T", "CFBundleShortVersionString": there}]), \
                    patch.object(app.bundle, "peek", return_value=Mock(id="a", version="1.0", build="1")), \
                    patch.object(self.app, "sign_and_install", return_value="signed") as sign:
                if kept:
                    self.assertEqual(self.app.resign(job, entry), "signed")
                else:
                    with self.assertRaisesRegex(app.TaskError, "outside BariStore"):
                        self.app.resign(job, entry)
                    sign.assert_not_called()

    def test_a_new_tunnel_before_an_install_when_the_first_is_gone(self):
        from baristore.device.tcp import TcpError
        dead, new, sent = object(), object(), []

        def apps(session):
            if session is dead:
                raise TcpError("the tunnel closed: the connection closed")
            return []
        entry = install.Installed(bundle_id="a.T", name="A", original_id="a")
        prepared = Mock(path="x", size=1, main_id="a.T", for_watch=None)
        self.app.i["task"] = {"done": False, "step": "", "progress": None, "note": ""}
        job = app.Job(dead, None, Mock(), "", "")
        with patch.object(app.services, "installed_apps", apps), patch.object(self.app, "device", return_value=new), \
                patch.object(app.install, "install_signed", lambda session, *a: sent.append(session)):
            self.app._put(job, app.Ready(entry, prepared, install.Options(), True, ""))
            self.app._put(job, app.Ready(entry, prepared, install.Options(), True, ""))
        self.assertEqual(sent, [new, new])

    def test_a_free_teams_watch_app_goes_to_the_watch(self):
        """A paid team's is installed by the device itself. What fails on the watch is said, and the app is kept."""
        missed = " Its Apple Watch app was not installed. Unlock the watch and try again."
        old = " Its Apple Watch app was not installed. It does not run on this watch."
        for for_watch, free, error, sent, end in ((True, True, None, 1, ""), (True, True, OSError("gone"), 1, missed),
                                                  (True, True, app.watch.TooOld("Watch6"), 1, old),
                                                  (True, False, None, 0, ""), (False, True, None, 0, " No paired Apple Watch was found."),
                                                  (None, True, None, 0, "")):
            install.save_installed([install.Installed(bundle_id="other"), install.Installed(bundle_id="another")])
            entry = install.Installed(bundle_id="a.T", name="A", original_id="a")
            prepared = Mock(path=state.path("test.ipa"), size=1, main_id="a.T", for_watch=for_watch, expires=77)
            self.app.i["task"] = {"done": False, "step": "", "progress": None, "note": ""}
            job = app.Job(object(), None, Mock(free=free), "", "")
            with self.subTest((for_watch, free, error)), patch.object(app.services, "installed_apps", return_value=[]), \
                    patch.object(install.services, "install"), \
                    patch.object(app.watch, "install", side_effect=error) as send:
                said = self.app._put(job, app.Ready(entry, prepared, install.Options(watch_app=True), True, ""))
            self.assertEqual((send.call_count, said), (sent, "A is installed." + end))
            until = {e.bundle_id: e.watch_until for e in install.installed()}
            self.assertEqual(until["a.T"], 77 if sent and end != missed else 0)

    def test_a_refresh_renews_the_watch_app(self):
        """Its app's new profiles do nothing for it: it is signed and sent to the watch again when it ends soon, the
        app on the device left alone. A watch that does not take it is said, and fails nothing."""
        ids = {"Payload/A.app": "a.T", "Payload/A.app/Watch/W.app": "a.T.w"}
        path = state.path("signed.ipa")
        for name, options, until, watches, error, sent, note in (
                ("due", {}, 0, ["w"], None, 1, []), ("later", {}, install.now() + 6 * 86400, ["w"], None, 0, []),
                ("no watch", {}, 0, [], None, 0, []), ("off", {"watch_app": False}, 0, ["w"], None, 0, []),
                ("no extensions", {"remove_extensions": True}, 0, ["w"], None, 0, []),
                ("locked", {}, 0, ["w"], OSError("PasswordProtected"), 1,
                 ["The Apple Watch app of A was not refreshed. Unlock the watch and try again."])):
            entry = install.Installed(bundle_id="a.T", name="A", ids=ids, watch_until=until,
                                      options=install.Options(**dict(dict(watch_app=True), **options)))
            install.save_installed([entry])
            Path(path).touch()
            self.app.i["task"] = {"done": False, "step": "", "progress": None, "note": ""}
            report, job = app.Report(), app.Job(object(), None, Mock(free=True), "", "")
            report.done(entry)
            ready = app.Ready(entry, Mock(path=path, for_watch=True, expires=99), entry.options, False, "")
            with self.subTest(name), patch.object(install, "paired_watches", return_value=watches), \
                    patch.object(self.app, "resign", return_value=ready) as sign, \
                    patch.object(install.services, "install") as device, \
                    patch.object(app.watch, "install", side_effect=error) as send:
                self.app.refresh_watches(job, ["a.T"], report)
            self.assertEqual((sign.call_count, send.call_count, device.call_count), (sent, sent, 0), name)
            self.assertEqual((report.notes, report.failed), (note, []), name)
            self.assertEqual(install.installed()[0].watch_until, 99 if sent and not error else until, name)
            self.assertEqual(os.path.exists(path), not sent, name)

    def test_the_pages_check_leaves_a_tasks_tunnel_open(self):
        from baristore.device.tcp import TcpError
        session = Mock()
        self.app.session = session
        self.app.check_route = lambda *a: None
        with patch.object(app.services, "developer_mode", side_effect=TcpError("slow")), self.app.busy_lock:
            self.assertIs(self.app.device(wait=False), session)
        session.close.assert_not_called()

    def test_a_list_read_before_an_install_ended_forgets_nothing(self):
        install.save_installed([install.Installed(bundle_id="old", name="Old")])
        done, ended = threading.Event(), threading.Event()

        def job(a):
            install.save_installed(install.installed() + [install.Installed(bundle_id="new", name="New")])
            done.set()
            return "New is installed."

        def listed(session):
            # iOS answers, then the install starts and ends before the answer is handled.
            self.assertTrue(self.app.spawn("Installing", None, job))
            done.wait(5)
            while self.app.busy():
                ended.wait(0.01)
            return [{"CFBundleIdentifier": "old"}]
        with patch.object(self.app, "device", return_value=object()), patch.object(app.services, "installed_apps", listed):
            self.app.load_device_apps()
        self.assertEqual([e.bundle_id for e in install.installed()], ["old", "new"])

    def test_a_late_tunnel_is_closed(self):
        go, closed = threading.Event(), threading.Event()
        with self.assertRaisesRegex(app.TaskError, "slow"):
            app._bounded(lambda: go.wait(5) and "tunnel", 0.05, "slow", lambda late: late == "tunnel" and closed.set())
        go.set()
        self.assertTrue(closed.wait(5))

    def test_a_dropped_connection_is_said_in_words(self):
        from baristore.device.tcp import TcpError

        def job(a):
            raise TcpError("the device closed the connection")
        self.app.spawn("Deleting", None, job)
        while self.app.busy() or not self.app.i["task"]:
            time.sleep(0.01)
        self.assertEqual(self.app.i["task"]["error"], app.session_mod.NO_ANSWER)

    def test_update_all_goes_on_after_a_new_sign_in(self):
        listed = [dict(bundle_id=i, name=i, offer="o" + i) for i in ("a", "b")]
        install.save_installed([install.Installed(bundle_id=i, name=i) for i in ("a", "b")])
        asked, updated = [], []

        def update_one(job, bundle_id, expected=None, later=False):
            if bundle_id == "b" and not asked:
                raise app.gsa.SessionEnded("Apple ended the saved sign-in.")
            updated.append(bundle_id)
            listed[:] = [u for u in listed if u["bundle_id"] != bundle_id]
        self.app.updates = lambda *a: list(listed)
        self.app.jobs = lambda download: ((lambda e: Mock(later=False)), {})
        self.app.update_one, self.app.sign_in_again = update_one, lambda renew: asked.append(1)
        self.app.i["task"] = {"done": False, "title": ""}
        self.assertEqual(self.app.run_job(lambda a: a.update_all({"a": "oa", "b": "ob"})), "1 app updated.")
        self.assertEqual((asked, updated), ([1], ["a", "b"]))
        with self.assertRaisesRegex(app.TaskError, "no longer offered"):
            listed[:] = [dict(bundle_id="c", name="c", offer="new")]
            self.app.update_all({"c": "old"})

    def test_a_command_reads_the_answer_of_a_task_closed_on_the_page(self):
        from baristore import main
        self.app.i["task"] = dict(done=True, started_ms=int(time.time() * 1000) + 5, error="", step="Done well.",
                                  title="Refreshed", progress=None)
        self.app.dismiss_task()
        store_ = Mock()
        store_.ask.side_effect = lambda path, *a, **kw: {"ok": True} if path == "api/action" else self.app.snapshot()
        said = []
        with patch.object(main, "say", said.append), patch.object(main, "progress"):
            self.assertEqual(main.follow_there(store_, {}, "Couldn't refresh the apps"), 0)
            self.assertEqual(said, ["Done well."])
            # Gone without a trace, or another task in its place: it ends too.
            now = int(time.time() * 1000) + 1000
            shown = iter([dict(task=dict(done=False, started_ms=now, step="", title="", progress=None)),
                          dict(task=dict(done=False, started_ms=now + 9, step="", title="", progress=None))])
            store_.ask.side_effect = lambda path, *a, **kw: {"ok": True} if path == "api/action" else next(shown)
            self.assertEqual(main.follow_there(store_, {}, "Couldn't refresh the apps"), 1)

    def test_kept_ipas_follow_the_apps_folder(self):
        os.makedirs(state.path("ipas"))
        Path(state.path("ipas"), "a.ipa").touch()
        gone = "/private/var/mobile/Containers/Data/Application/OLD/Documents/.baristore/ipas/"
        install.save_installed([install.Installed(bundle_id="a", ipa_path=gone + "a.ipa"),
                                install.Installed(bundle_id="b", ipa_path=gone + "b.ipa")])
        self.assertEqual([e.ipa_path for e in install.installed()], [state.path("ipas/a.ipa"), gone + "b.ipa"])

    def test_forgotten_names_leave_the_log(self):
        from baristore import log
        self.app.i["setup"].update(device_name="Jane's phone", udid="00008101-ABC")
        state.write_private(state.path("team"), "SECRETTEAM\nJane Doe\nfree")
        log.rewrite(str)        # the file another test's folder had is let go of
        log.line("signed com.a.SECRETTEAM for Jane Doe on Jane's phone")
        self.app.sign_out()
        log.line("after")
        text = state.read_text("baristore.log")
        self.assertIn("signed com.a.[hidden] for [hidden] on [hidden]", text)
        self.assertNotIn("SECRETTEAM", text + "".join(log.recent()))
        self.assertIn("after", text)

    def test_livecontainer_variants(self):
        for name in ("A", "Enhanced"):
            store.add(URL + name, read=source(name, URL + name))
        self.app.sources_changed()
        d = {"apps": [{"bundle_id": "example.app", "version": "1"}]}
        choices = lcapps.with_updates(d, self.app.catalog()["apps"])["apps"][0]["update"]["choices"]
        self.assertEqual({v["name"] for v in choices}, {"A", "Enhanced"})
        self.assertEqual(len({v["offer"] for v in choices}), 2)

    def test_version_precedence(self):
        versions = ["1.0.0-alpha", "1.0.0-alpha.2", "1.0.0-alpha.10", "1.0.0-rc.1", "1.0.0"]
        for a, b in zip(versions, versions[1:]):
            self.assertTrue(store.newer({"version": b}, a))
            self.assertFalse(store.newer({"version": a}, b))
        self.assertFalse(store.newer({"version": "1.0.0+4"}, "1.0.0"))

    def test_time_zones(self):
        self.assertGreater(store.news_time({"date": "2026-12-15T22:30:00Z"}),
                           store.news_time({"date": "2026-12-16T01:00:00+03:00"}))

    def test_package(self):
        package = os.path.join(helpers.ROOT, "baristore")
        validate.check(package)
        # Builds installed before 1.7.0 refuse an update without it (their own validate.REQUIRED).
        self.assertTrue(os.path.getsize(os.path.join(package, "switch.py")))
        exists = os.path.isfile
        with patch.object(os.path, "isfile", lambda p: not p.endswith("/page/store.js") and exists(p)):
            with self.assertRaises(ValueError):
                validate.check(package)

    def test_review_before_open(self):
        text = doctor.public(self.app, "https://user:pass@host.example/secret/data?token=value")
        self.assertEqual(text, "https://host.example/…")
        data = dict(kind="bug", title="Issue", text="My own text", logs=True)
        with patch.object(doctor, "report", return_value="first") as log, patch.object(self.app, "open_app") as opened:
            preview = web.action(self.app, dict(data, action="report_preview"), None)
            self.assertIn("first", preview["preview"])
            opened.assert_not_called()
            log.return_value = "second"
            request = dict(data, action="report", token=preview["token"])
            self.assertFalse(web.action(self.app, dict(request, text="changed"), None)["ok"])
            web.action(self.app, request, None)
            opened.assert_called_once()
            self.assertIn("first", opened.call_args.args[0])
            self.assertNotIn("second", opened.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
