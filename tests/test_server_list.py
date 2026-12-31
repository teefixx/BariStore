"""Offline regression cases for availability, server selection and team errors."""

import json
import os
import shutil
import sys
import time
import threading
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers
from baristore import app, http, state
from baristore.apple import anisette as ani, gsa, portal


class Availability(unittest.TestCase):
    def setUp(self):
        home = helpers.scratch()
        self.addCleanup(shutil.rmtree, home)
        env = patch.dict(os.environ, BARISTORE_HOME=home)
        env.start()
        self.addCleanup(env.stop)
        self.now = int(time.time())
        self.servers = ["https://one.example", "https://two.example"]
        self.data = dict(schema=1, checked_at=self.now - 100, servers=self.servers)
        self.cache = state.path("anisette-list.json")

    def cache_list(self):
        state.write_private(self.cache, json.dumps(self.data))

    def test_reject_bad_snapshot(self):
        self.assertTrue(ani.valid_feed(self.data, self.now))
        for bad in (None, [], {}, dict(schema=True), dict(schema=2),
                    dict(checked_at=self.now - 86401), dict(checked_at=self.now + 301)):
            candidate = {**self.data, **bad} if bad else bad
            self.assertFalse(ani.valid_feed(candidate, self.now))
        for url in ("http://example.org", "https://127.0.0.1", "https://host.local", "https://x.lan",
                    "https://x.org:443", "https://a@x.org", "https://a.org#x", "https://a.org/",
                    "https://a.org?x", None, {}, "https://a.org\n"):
            self.assertFalse(ani.valid_feed(dict(self.data, servers=[url]), self.now), url)
        for urls in ([], self.servers * 2, ["https://x%d.org" % i for i in range(33)]):
            self.assertFalse(ani.valid_feed(dict(self.data, servers=urls), self.now))

    def test_apple_lookup_503_retry(self):
        import plistlib
        with patch.object(gsa, "http_client") as client, patch.object(gsa.time, "sleep") as pause:
            down, ok = Mock(status=503, ok=False), Mock(status=200, ok=True)
            ok.read.return_value = plistlib.dumps({"urls": {"test": "ok"}})
            get = client.return_value.get
            get.side_effect = [down, ok, down, down]
            adv = {"client_info": "test", "user_agent": "test"}
            self.assertEqual(gsa.GrandSlam(self.servers[0], adv, ani.ADVERTISED).url("test"), "ok")
            pause.assert_called_once_with(2)
            with self.assertRaisesRegex(gsa.UrlBagFailed, "gsa.apple.com: HTTP 503"):
                gsa.GrandSlam(self.servers[0], adv, ani.ADVERTISED)
            self.assertEqual(get.call_count, 4)
            client.return_value.post.assert_not_called()

    def test_refresh_404_preserves_identity_and_remembers_fallback(self):
        self.cache_list()
        a = ani.Anisette(self.servers[0], {"client_info": "test"})
        a.adi_pb = b"existing"
        client = Mock()
        down, ok = Mock(status=404, ok=False), Mock(status=200, ok=True)
        ok.json.return_value = {"result":"Headers", "X-Apple-I-MD":"otp", "X-Apple-I-MD-M":"machine"}
        client.post.side_effect = [down, ok, ok]
        with patch.object(ani, "_download", return_value=self.data):
            self.assertEqual(a.headers(client, None).machine_id, "machine")
            restored = ani.Anisette(a.server, a.info)
            restored.headers(client, None)
        self.assertEqual(restored.adi_pb, b"existing")
        self.assertEqual([c.args[0] for c in client.post.call_args_list],
                         [s+"/v3/get_headers" for s in self.servers + self.servers[1:]])
        self.assertEqual(client.post.call_args_list[0].kwargs["json"], client.post.call_args_list[1].kwargs["json"])

    def test_legacy_route_404_refreshes_feed_before_fallback(self):
        self.data["servers"] = self.servers[:1]
        self.cache_list()
        adv = {"client_info":"test","user_agent":"test"}
        a = ani.Anisette(self.servers[0], adv)
        a.adi_pb = b"existing"
        a._save()
        new = dict(self.data, servers=self.servers[1:], checked_at=self.now)
        with patch.object(ani, "_download", return_value=new), patch.object(
                ani, "advertised", side_effect=[RuntimeError("HTTP 404"), adv]) as query:
            self.assertEqual(ani.advertised_for(None, a.server, ani.ADVERTISED), adv)
            self.assertEqual([c.args[1] for c in query.call_args_list], self.servers)

    def test_cache_rollback_and_expiry(self):
        self.cache_list()
        with patch.object(ani, "_download", return_value=dict(self.data, checked_at=self.now - 200,
                                                              servers=["https://old.example"])) as get:
            ani.refresh()
            get.assert_not_called()
            ani.refresh(failed=True)
            ani.refresh(failed=True)
            get.assert_called_once()
        self.assertEqual(ani.servers(), self.servers)
        self.data["checked_at"] -= 90000
        self.cache_list()
        self.assertEqual(ani.servers(), ani.SERVERS)

    def test_empty_or_unreachable_feed_preserves_cache(self):
        self.cache_list()
        for problem in (http.HttpError("offline"), ValueError("bad JSON"), None):
            with patch.object(ani, "_last_attempt", None), patch.object(
                    ani, "_download", side_effect=problem, return_value=dict(self.data, servers=[])):
                ani.refresh(failed=True)
            self.assertEqual(ani.servers(), self.servers)

    def test_download_size_and_redirect_policy(self):
        with patch.object(http, "Client") as client:
            r = client.return_value.get.return_value
            r.status, r.headers = 200, {}
            r.chunk.side_effect = [b" " * 4096] * 5
            self.assertIsNone(ani._download())
            r.close.assert_called_once()
            self.assertEqual(client.return_value.get.call_args.kwargs["redirects"], 0)
            r.chunk.side_effect = [json.dumps(self.data).encode(), b""]
            ani.refresh()
            self.assertEqual(ani.servers(), self.servers)

    def test_new_origin_in_same_operation(self):
        self.cache_list()
        identity = ani.Anisette(self.servers[0], {"client_info": "test"})
        identity.adi_pb = b"existing"
        new = "https://replacement.example"
        with patch.object(ani, "_download", return_value=dict(self.data, checked_at=self.now, servers=[new])), \
                patch.object(identity, "_get_headers", side_effect=[
                    RuntimeError("unavailable"), {"result": "Headers"}]) as ask:
            self.assertEqual(identity._ask(None, {})["result"], "Headers")
            self.assertEqual([c.args[1] for c in ask.call_args_list], [self.servers[0], new])
            self.assertEqual(identity.via, new)
            self.assertEqual(identity.adi_pb, b"existing")

    def test_manual_overrides_saved_server(self):
        self.cache_list()
        identity = ani.Anisette(self.servers[0], {"client_info": "test"})
        state.save_settings({"anisette": "https://manual.example"})
        with patch.object(ani, "_download") as get, patch.object(
                identity, "_get_headers", side_effect=RuntimeError("offline")) as ask:
            with self.assertRaises(RuntimeError):
                identity._ask(None, {})
            ask.assert_called_once_with(None, "https://manual.example", {})
            get.assert_not_called()

    def test_fallback_preferences_are_independent(self):
        self.cache_list()
        one, two = self.servers
        with patch.object(ani, "refresh") as refresh:
            self.assertEqual(list(ani.attempts(two)), [two, one])
            state.save_settings({"fallback_auto": False})
            refresh.reset_mock()
            self.assertEqual(list(ani.attempts(two)), [two])
            self.assertEqual(ani.fallbacks(two), [])
            state.save_settings({"anisette": "https://pinned.example"})
            self.assertEqual(list(ani.attempts(two)), ["https://pinned.example"])
            refresh.assert_not_called()
            state.save_settings({"fallback_manual": True})
            self.assertEqual(list(ani.attempts(two)), ["https://pinned.example", one, two])
            state.save_settings({"anisette": ""})
            self.assertEqual(list(ani.attempts()), [one])

    def test_waiting_portal_calls_share_one_failed_scan_then_recover(self):
        # All three callers must have entered portal_headers before the first response.
        urls = ["https://s%d.example" % i for i in range(9)]
        gs = object.__new__(gsa.GrandSlam)
        gs.recent = gs.failed_headers = None
        gs.http = Mock()
        gs.anisette = ani.Anisette(urls[0], {"client_info": "test"})
        gs.anisette.adi_pb = b"existing"
        entered = threading.Barrier(3, timeout=5)
        lock = threading.Lock()

        class Gate:
            def __enter__(self):
                entered.wait()
                lock.acquire()

            def __exit__(self, *args):
                lock.release()

        gs.anisette_lock = Gate()
        down = Mock(ok=False, status=404)
        refused = Mock(ok=True, status=200)
        refused.json.return_value = {"result": "Error", "message": "private detail -45061"}
        gs.http.post.side_effect = [down] + [refused] * 8
        lines = []
        with patch.object(ani, "servers", return_value=urls), patch.object(ani, "refresh"), \
                patch.object(ani, "log", lines.append):
            with ThreadPoolExecutor(3) as pool:
                pending = [pool.submit(gs.portal_headers) for _ in range(3)]
                for future in pending:
                    with self.assertRaises(RuntimeError) as error:
                        future.result(timeout=10)
                    self.assertEqual(str(error.exception), ani.NO_USE)
            self.assertIn("anisette: no server gave headers: HTTP 404 × 1, no headers (-45061) × 8", lines)
            self.assertNotIn("private detail", "".join(lines))
            self.assertEqual(gs.http.post.call_count, 9)
            self.assertEqual(gs.anisette.adi_pb, b"existing")
            gs.anisette_lock = lock
            reply = Mock(ok=True, status=200)
            reply.json.return_value = {"result": "Headers", "X-Apple-I-MD": "otp", "X-Apple-I-MD-M": "m"}
            gs.http.post.side_effect = [reply]
            self.assertEqual(gs.portal_headers().machine_id, "m")
            self.assertEqual(gs.http.post.call_count, 10)

    def test_an_identity_no_server_takes(self):
        """Issues 82, 83, 86, 100: the server that made it is gone, the
        others answer and refuse it. No answer at all says nothing of it."""
        self.cache_list()
        own, other = self.servers
        a = ani.Anisette(own, {"client_info": "test"})
        a.adi_pb = b"existing"
        gone, refused = RuntimeError("HTTP 404"), {"result": "GetHeadersError", "message": "-45054"}
        cases = (([gone, refused], ani.IdentityLost, False), ([refused, refused], ani.IdentityLost, True),
                 ([refused, gone], ani.IdentityLost, True), ([gone, gone], ani.Unusable, None))
        with patch.object(ani, "refresh"):
            for answers, kind, by_own in cases:
                with patch.object(a, "_get_headers", side_effect=answers), self.assertRaises(RuntimeError) as e:
                    a.headers(None, None)
                self.assertIs(type(e.exception), kind)
                self.assertEqual(getattr(e.exception, "own", None), by_own)
                self.assertEqual(a.adi_pb, b"existing")
            state.save_settings({"anisette": other})        # the only one asked
            for answers, kind in (([refused], ani.IdentityLost), ([gone], ani.Unusable)):
                with patch.object(a, "_get_headers", side_effect=answers), self.assertRaises(RuntimeError) as e:
                    a.headers(None, None)
                self.assertIs(type(e.exception), kind)

    def test_a_sign_in_makes_a_refused_identity_anew_once(self):
        self.cache_list()
        adv = {"client_info": "<MacBookPro18,3> <Mac OS X;26.6;25F84>", "user_agent": "akd/1.0"}
        for refusals, own, tries, forgotten in ((1, True, 3, 2), (9, True, 8, 4), (9, False, 4, 0)):
            left, made = [refusals], []

            def on(gs, email, password, ask):
                left[0] -= 1
                if left[0] >= 0 or gs.claim != ani.CLAIMS[0]:
                    raise gsa.IdentityLost("refused", own)
                return "account"

            def grand_slam(server, adv, claim):
                made.append(Mock(claim=claim, info=adv, anisette_lock=threading.Lock()))
                return made[-1]
            with patch.object(ani, "advertised", return_value=adv), patch.object(ani, "refresh"), \
                    patch.object(gsa, "GrandSlam", grand_slam), patch.object(gsa, "login_on", on):
                if refusals == 1:
                    self.assertEqual(gsa.login("a@example.com", "p", None, lambda s: None)[1], "account")
                else:
                    with self.assertRaisesRegex(gsa.Other, "^refused$"):
                        gsa.login("a@example.com", "p", None, lambda s: None)
            self.assertEqual(len(made), tries)
            self.assertEqual(sum(g.anisette.forget.call_count for g in made), forgotten)

    def test_retry_after_does_not_trigger_an_early_retry(self):
        gs = object.__new__(gsa.GrandSlam)
        gs.http, gs.base_headers = Mock(), Mock()
        gs.http.post.return_value = Mock(status=429, ok=False, headers={"Retry-After": "120"})
        with patch.object(gsa.time, "sleep") as pause, self.assertRaises(gsa.Stop):
            gsa._post(gs, "https://example.invalid", {})
        pause.assert_not_called()
        gs.http.post.assert_called_once()

    def test_login_discovery_503_has_one_global_retry(self):
        self.cache_list()
        with patch.object(ani, "advertised", return_value={"client_info": "test", "user_agent": "test"}), \
                patch.object(gsa, "http_client") as client, patch.object(gsa.time, "sleep"):
            client.return_value.get.return_value = Mock(status=503, ok=False)
            with self.assertRaisesRegex(gsa.Other, "503"):
                gsa.login("test@example.invalid", "", Mock(), Mock())
            self.assertEqual(client.return_value.get.call_count, 2)
            client.return_value.post.assert_not_called()

    def test_pinned_404_never_retries_and_503_recovers_once(self):
        state.save_settings({"anisette": self.servers[0]})
        a = ani.Anisette(self.servers[0], {"client_info": "test"})
        client = Mock()
        good = Mock(status=200, ok=True)
        good.json.return_value = {"result": "Headers", "X-Apple-I-MD": "otp", "X-Apple-I-MD-M": "m"}
        client.post.side_effect = [Mock(status=404, ok=False), Mock(status=503, ok=False), good]
        with patch.object(ani.time, "sleep") as pause:
            with self.assertRaises(ani.Unusable) as e:
                a._ask(client, {})
            self.assertEqual(str(e.exception), ani.ALONE_NO_USE % self.servers[0])
            self.assertEqual(client.post.call_count, 1)
            self.assertEqual(a._ask(client, {})["result"], "Headers")
            pause.assert_called_once_with(1)
            self.assertEqual(client.post.call_count, 3)

    def test_a_slow_server_is_asked_again_only_where_no_other_may_be(self):
        """Issue 132: a chosen server that needed longer than ten seconds failed the sign-in at once."""
        slow = http.HttpError("it did not answer in time", True)
        good = Mock(status=200, ok=True)
        good.json.return_value = {"result": "Headers", "X-Apple-I-MD": "otp", "X-Apple-I-MD-M": "m"}
        info = Mock(status=200, ok=True)
        info.json.return_value = {"client_info": "<MacBookPro18,3> <Mac OS X;26.6;25F84>", "user_agent": "akd/1.0"}
        self.cache_list()
        a = ani.Anisette(self.servers[0], {"client_info": "test"})
        for chosen, waits in ((self.servers[0], [10, 20]), ("", [10, 10])):
            state.save_settings({"anisette": chosen})
            client = Mock()
            client.post.side_effect = [slow, good]
            with patch.object(ani, "refresh"):
                self.assertEqual(a._ask(client, {})["result"], "Headers")
            self.assertEqual([c.kwargs["timeout"] for c in client.post.call_args_list], waits)
            self.assertEqual(client.post.call_args.args[0].startswith(self.servers[0]), bool(chosen))
        state.save_settings({"anisette": self.servers[0]})
        client.get.side_effect = [slow, info]
        self.assertEqual(ani.advertised(client, self.servers[0])["user_agent"], "akd/1.0")
        client.get.side_effect = [slow, slow]
        with self.assertRaises(ani.Unanswered):
            ani.advertised(client, self.servers[0])
        for bad in (Mock(status=404, ok=False), Mock(status=200, ok=True, json=Mock(side_effect=http.HttpError(
                "the answer is not JSON (x)")))):
            client.get.side_effect = [bad]
            with self.assertRaises(RuntimeError) as e:
                ani.advertised(client, self.servers[0])
            self.assertNotIsInstance(e.exception, ani.Unanswered)

    def test_invalid_headers_are_not_saved(self):
        client = Mock()
        response = client.post.return_value
        response.status = 200
        response.json.return_value = {"result": "Headers"}
        with self.assertRaisesRegex(RuntimeError, "incomplete headers"):
            ani.Anisette(self.servers[0], {})._get_headers(client, self.servers[0], {})
        self.assertEqual(client.post.call_args.kwargs["redirects"], 0)

    def test_team_403_is_not_a_login_retry(self):
        service = portal.Portal(Mock(), Mock())
        answer = service.gs.http.post.return_value
        answer.status = 403
        answer.read.return_value = b"<html>403 Forbidden</html>"
        with patch.object(service, "_headers", return_value={}):
            with self.assertRaisesRegex(portal.PortalError, "Try another Apple ID") as error:
                service.teams()
        self.assertNotIn("html", str(error.exception))
        service.gs.http.post.assert_called_once()

    def test_no_partial_session_after_failed_team_lookup(self):
        instance = app.App(reading=True)
        user = Mock()
        with patch.object(instance, "online"), patch.object(instance, "step"), \
                patch.object(gsa, "login", return_value=(Mock(), user)) as login, \
                patch.object(portal.Portal, "teams", side_effect=portal.PortalError("HTTP 403")), \
                patch.object(gsa, "_save_route") as route:
            with self.assertRaises(portal.PortalError):
                instance.login("test@example.invalid", "")
            user.save.assert_not_called()
            login.assert_called_once()
            route.assert_not_called()
            self.assertFalse(instance.signed_in())


if __name__ == "__main__":
    unittest.main()
