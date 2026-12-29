"""More than one Apple ID (accounts.py): each app is renewed with the one that signed it, a sign-in that fails leaves
everything as it was, and signing out of one leaves the others.

    python3 -I tests/test_accounts.py"""

import os
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import helpers  # noqa: E402,F401
from baristore import accounts, app as app_mod, doctor, install, state  # noqa: E402
from baristore.apple import gsa, portal  # noqa: E402

ONE, TWO = "one@example.com", "two@example.com"


class Accounts(unittest.TestCase):
    def setUp(self):
        self.app = app_mod.App()
        self.app.online = lambda need=False: None
        self.app.step = lambda text: None
        self.addCleanup(self.clean)
        self.teams = {ONE: "TEAM1", TWO: "TEAM2"}
        for p in (patch.object(gsa, "login", side_effect=self.apple), patch.object(portal, "Portal", self.portal)):
            p.start()
            self.addCleanup(p.stop)

    def clean(self):
        for k in accounts.listed():
            accounts.forget(k.id)
        state.remove_tree(state.path(accounts.DIR))
        state.account = ""
        state.save_settings({"account": ""})
        install.save_installed([])

    def apple(self, email, password, ask, status):
        if password == "wrong":
            raise gsa.LoginError("no")
        return type("Gs", (), {"route": ("https://a.example", None)})(), gsa.Account(email=email, adsid="1")

    def portal(self, gs, account, tv=False):
        team = portal.Team(self.teams[account.email], account.email[:3], "free", True)
        return type("P", (), {"teams": lambda self: [team]})()

    def both(self):
        with patch.object(gsa, "_save_route"):
            self.app.login(ONE, "right")
            self.app.add_account(TWO, "right")
        first, second = accounts.listed()
        return first.id, second.id

    def test_added_and_in_use(self):
        first, second = self.both()
        self.assertEqual((first, state.account, accounts.chosen()), ("", second, second))
        s = self.app.snapshot()
        self.assertEqual([(k["email"], k["team"], k["used"]) for k in s["accounts"]],
                         [(ONE, "TEAM1", False), (TWO, "TEAM2", True)])
        self.assertEqual((s["setup"]["email"], s["setup"]["team"]), (TWO, "TEAM2"))
        self.app.use_account(first)
        self.assertEqual(self.app.snapshot()["setup"]["email"], ONE)
        self.assertEqual(app_mod.App().snapshot()["setup"]["email"], ONE, "kept over a start")
        with self.assertRaises(app_mod.TaskError):
            self.app.use_account("0" * 16)
        with patch.object(gsa, "_save_route"):
            self.app.add_account(TWO, "right")
        self.assertEqual(len(accounts.listed()), 2, "one that is here is signed in again")
        self.assertEqual(accounts.chosen(), second)

    def test_a_sign_in_that_fails_changes_nothing(self):
        with patch.object(gsa, "_save_route"):
            self.app.login(ONE, "right")
        with self.assertRaises(gsa.LoginError):
            self.app.add_account(TWO, "wrong")
        self.assertEqual([k.account.email for k in accounts.listed()], [ONE])
        self.assertEqual(os.listdir(state.path(accounts.DIR)), [])
        self.assertEqual((state.account, self.app.snapshot()["setup"]["email"]), ("", ONE))

    def test_each_app_with_its_own(self):
        first, second = self.both()
        install.save_installed([install.Installed(bundle_id=b, name=b, team=t, expires=int(time.time()) + 9)
                                for b, t in (("a", "TEAM1"), ("b", "TEAM2"), ("c", "GONE"))])
        a, b, c = install.installed()
        self.assertEqual([self.app.account_of(e) for e in (a, b, c)], [first, second, second])
        worked = []

        def job(signer="", download=False):
            worked.append(state.account)
            return app_mod.Job(None, None, None, "udid", "iPhone")
        self.app.job = job
        self.app.refresh_apple = lambda job, entries, report: worked.append([e.name for e in entries])
        self.app.finish = lambda job: ""
        task = self.run_task(lambda x: x.refresh_all())
        self.assertEqual(worked, [first, ["a"], second, ["b", "c"]], task)
        self.assertEqual((state.account, self.app.snapshot()["setup"]["email"]), (second, TWO), "the one in use again")
        worked.clear()
        of, made = self.app.jobs()
        self.assertIs(of(a), of(a))
        self.assertIsNot(of(a), of(b))
        self.assertEqual((worked, len(made)), ([first, second], 2))

    def test_an_app_replaced_with_the_one_that_signed_it(self):
        """Issue 160: Install over a copy the other Apple ID signed asked the one in use for the copy's App ID."""
        first, second = self.both()
        old = lambda team: install.Installed(bundle_id="com.a." + team, original_id="com.a", name="A", version="1", team=team,
                                             ids={"Payload/A.app": "com.a." + team})
        install.save_installed([old("TEAM1"), old("TEAM2"), old("GONE")])
        got = []

        def sign(job, ipa, opts, reuse, entry):
            got.append((state.account, entry.bundle_id, entry.team, reuse.pick))
            return ""
        entry = {"key": "com.a", "bundle_id": "com.a", "name": "A"}
        version = {"version": "2", "url": "https://a.example/a.ipa", "source_url": "", "channel": ""}
        peeked = type("App", (), {"id": "com.a", "name": "A", "version": "2"})()
        self.app.selected = lambda key, index, expected: (entry, version)
        self.app.fetch = lambda v: "a.ipa"
        self.app.job = lambda signer="", download=False: app_mod.Job(None, None, None, "udid", "iPhone")
        self.app.finish = lambda job: ""
        self.app.sign_and_install = sign
        self.app._received = lambda path: None
        with patch.object(app_mod.bundle, "peek", return_value=peeked):
            for put in (lambda a, reuse: a.install_version("com.a", 0, install.Options(), reuse),
                        lambda a, reuse: a.install_local("a.ipa", install.Options(), reuse)):
                got.clear()
                for pick in ("com.a.TEAM1", "com.a.TEAM2", "com.a.GONE", None):
                    task = self.run_task(lambda a: put(a, install.Reuse(pick)))
                    self.assertFalse(task["error"], task)
                self.assertEqual(got, [(first, "com.a.TEAM1", "TEAM1", None), (second, "com.a.TEAM2", "TEAM2", None),
                                       (second, "com.a.GONE", "GONE", None), (second, "", "", None)])
        self.assertEqual(state.account, second, "the one in use again")

    def run_task(self, job):
        self.assertTrue(self.app.spawn("Refreshing all apps", None, job))
        with self.app.busy_lock:        # let go once the task ended
            return self.app.snapshot()["task"]

    def test_signed_out_of_one(self):
        first, second = self.both()
        folder = os.path.dirname(state.mine("x", second))
        self.assertTrue(os.path.isdir(folder))
        self.app.sign_out(second)
        self.assertFalse(os.path.exists(folder))
        s = self.app.snapshot()
        self.assertEqual((s["setup"]["email"], [k["email"] for k in s["accounts"]]), (ONE, [ONE]))
        with patch.object(gsa, "_save_route"):
            self.app.add_account(TWO, "right")
        self.app.sign_out("")
        self.assertEqual(self.app.snapshot()["setup"]["email"], TWO, "the one added after the first stays")
        self.app.sign_out()
        s = self.app.snapshot()
        self.assertEqual((s["setup"]["signed_in"], s["accounts"]), (False, []))

    def test_none_of_them_is_in_the_log(self):
        self.both()
        text = doctor.public(self.app, "%s and %s of TEAM1 and TEAM2" % (ONE, TWO))
        for word in (ONE, TWO, "TEAM1", "TEAM2"):
            self.assertNotIn(word, text)


if __name__ == "__main__":
    unittest.main(verbosity=1)
