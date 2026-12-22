"""Regression checks for catalog changes, interrupted writes and report previews."""

import os
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers
from baristore import app, doctor, install, lcapps, state, store, switch, validate, web

URL = "https://source.example/apps"


def source(name="A", url=URL):
    v = dict(version="2.0.0", downloadURL=url + "/app.ipa")
    a = dict(name=name, bundleIdentifier="example.app", versions=[v])
    apps = store.parse_source({"apps": [a]}, store.source(url, name))[1]
    return dict(url=url, name=name, identifier=name, apps=apps, news=[], at=100)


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
        self.app.device_apps_seen(apps + games)
        snap = self.app.snapshot()
        self.assertEqual(snap.get("other_apps", []), games)
        self.assertEqual([e["bundle_id"] for e in snap["installed"]], [lc.bundle_id])
        self.app.i["app_ids"] = {"list": [dict(identifier="other.app", app="Other"),
                                          dict(identifier="not.installed", app="")]}
        self.assertEqual(self.app.snapshot()["other_apps"], games + apps[-1:])
        self.app.i["app_ids"] = None
        self.app.device_apps_seen(apps[2:])
        self.assertEqual(self.app.snapshot()["other_apps"], [])

    def test_wifi_lost_reply_for_new_app(self):
        from unittest.mock import Mock
        from baristore.device import services
        bid = "org.nxnative.game.TESTTEAM01"
        entry = install.Installed(bundle_id=bid, name="Game", ipa_version="1", ipa_build="2")
        prepared = Mock(path=state.path("test.ipa"), size=100, main_id=bid)
        ready = app.Ready(entry, prepared, install.Options(), True, None)
        job = app.Job(object(), None, None, "", "")
        job.shared[0] = install.Shared(None, [], ["a.shell"])
        job.shared[0].on_device.append(bid)  # reserved during signing
        found = dict(CFBundleIdentifier=bid, CFBundleVersion="2", CFBundleShortVersionString="1",
                     ProfileValidated=True)
        with patch.object(services, "install", side_effect=services.InstallUnconfirmed()) as send, \
                patch.object(self.app, "device", return_value=object()), \
                patch.object(services, "installed_apps", return_value=[found]):
            self.app._put(job, ready)
            send.assert_called_once()
            self.assertEqual([e.bundle_id for e in install.installed()], [bid])
            job.shared[0] = install.Shared(None, [], [bid])
            job.signed.clear()
            with self.assertRaises(services.InstallUnconfirmed):
                self.app._put(job, ready)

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
                self.app.resign(None, entry)
            sign.assert_not_called()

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

    def test_interrupted_switch(self):
        state.write_private(state.path("team"), "old")
        state.write_private(state.path("settings.json"), "{}")
        rename = os.replace

        def fail(src, dst):
            if src.endswith("/new/team"):
                raise OSError("interrupted")
            rename(src, dst)

        with patch.object(os, "replace", fail):
            with self.assertRaises(OSError):
                switch.put_in_place({"team": b"new"})
        switch.recover()
        self.assertEqual(state.read_text("team"), "old")
        self.assertEqual(state.read_text("settings.json"), "{}")

    def test_package(self):
        package = os.path.join(helpers.ROOT, "baristore")
        validate.check(package)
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
