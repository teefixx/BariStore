"""Signing with an enterprise certificate (no Apple ID): the .p12 and its
profile are checked (password, the profile names the certificate, not
expired, this device), kept, and an app with an extension is signed with the
profile's entitlements under BariStore's identifiers. A profile for one App
ID signs every app with that App ID's application-identifier, each under an
identifier of its own, so they stay side by side as with Feather (1.3.1 and
1.3.2 gave each app the App ID itself: every install replaced the last app).
An app signed by another team is installed anew beside its old copy.

    python3 -I tests/test_enterprise.py"""

import datetime
import os
import plistlib
import sys
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import helpers  # noqa: E402
from baristore import app as app_mod, crypto, enterprise, install  # noqa: E402
from baristore.device import services  # noqa: E402
from baristore.sign import bundle, p12  # noqa: E402

UDID = "00008110-000A1B2C3D4E5F60"


def profile(cert, **change):
    d = {"TeamIdentifier": ["ENTTEAM123"], "TeamName": "Example Corp", "ProvisionsAllDevices": True,
         "DeveloperCertificates": [cert], "ExpirationDate": datetime.datetime.now(datetime.timezone.utc)
         + datetime.timedelta(days=300),
         "Entitlements": {"application-identifier": "ENTTEAM123.*", "keychain-access-groups": ["ENTTEAM123.*"],
                          "get-task-allow": False, "com.apple.developer.team-identifier": "ENTTEAM123"}}
    d.update(change)
    # A .mobileprovision is CMS around this plist; BariStore reads the plist from inside.
    return b"\x30\x80" + plistlib.dumps(d) + b"\x00\x00"


class Enterprise(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ident, _, _ = helpers.identity()
        cls.cert, cls.key = ident.leaf, ident.key
        cls.p12 = p12.pkcs12(cls.cert, cls.key, "secret", "Test")

    def tearDown(self):
        enterprise.forget()

    def test_refused(self):
        other, _, _ = helpers.identity()
        cases = [("wrong", profile(self.cert), "Wrong password for the .p12"),
                 ("secret", profile(other.leaf), "not made for this certificate"),
                 ("secret", profile(self.cert, ExpirationDate=datetime.datetime(2020, 1, 1)), "expired"),
                 ("secret", profile(self.cert, ProvisionsAllDevices=False, ProvisionedDevices=["other"]),
                  "does not include this device"),
                 ("secret", b"not a profile", "not a provisioning profile")]
        for password, prof, words in cases:
            with self.assertRaises(enterprise.EnterpriseError) as e:
                enterprise.save(self.p12, password, prof, UDID)
            self.assertIn(words, str(e.exception))
        self.assertEqual(enterprise.load_all(), [])
        # A profile that lists this device is fine.
        enterprise.save(self.p12, "secret", profile(self.cert, ProvisionsAllDevices=False,
                                                    ProvisionedDevices=[UDID]), UDID)

    def test_several(self):
        """Several certificates side by side (issue 41), the first added first; one forgotten leaves the others.
        1.3.x's one certificate, kept in enterprise/ itself, is taken into a folder of its own."""
        other, _, _ = helpers.identity()
        first = enterprise.save(self.p12, "secret", profile(self.cert), UDID)
        second = enterprise.save(p12.pkcs12(other.leaf, other.key, "pw", "Other"), "pw",
                                 profile(other.leaf, TeamName="Other Corp"), UDID)
        self.assertEqual([e.serial for e in enterprise.load_all()], [first.serial, second.serial])
        self.assertEqual(enterprise.load(second.serial).team_name, "Other Corp")
        enterprise.forget(first.serial)
        self.assertEqual([e.serial for e in enterprise.load_all()], [second.serial])
        enterprise.forget()
        root = os.path.join(helpers.os.environ["BARISTORE_HOME"], "enterprise")
        os.makedirs(root, exist_ok=True)
        for name, data in (("cert.der", self.cert), ("key.der", crypto.rsa_to_der(self.key)),
                           ("profile.mobileprovision", profile(self.cert))):
            with open(os.path.join(root, name), "wb") as f:
                f.write(data)
        self.assertEqual([e.serial for e in enterprise.load_all()], [first.serial])
        self.assertFalse(os.path.exists(os.path.join(root, "cert.der")))

    def test_signer(self):
        """What signs an installed app again: the certificate that signed it while it is kept, else the Apple ID
        when one is signed in, else the first certificate."""
        ent = enterprise.save(self.p12, "secret", profile(self.cert), UDID)
        store = app_mod.App()
        by_cert = install.Installed(original_id="com.a", name="A", version="1", ipa_path="x", cert_serial=ent.serial)
        by_apple = install.Installed(original_id="com.b", name="B", version="1", ipa_path="x", cert_serial="0a0b")
        store.i["setup"]["signed_in"] = True
        certs = enterprise.load_all()
        self.assertEqual((store.signer_of(by_cert, certs), store.signer_of(by_apple, certs)), (ent.serial, "apple"))
        store.i["setup"]["signed_in"] = False
        self.assertEqual(store.signer_of(by_apple, certs), "")
        self.assertEqual([c["serial"] for c in store.snapshot()["setup"]["enterprise"]], [ent.serial])
        store.stop_enterprise(ent.serial)
        self.assertEqual((enterprise.load_all(), store.i["setup"]["enterprise"]), ([], []))

    def test_kept_and_signs(self):
        ent = enterprise.save(self.p12, "secret", profile(self.cert), UDID)
        again = enterprise.load(ent.serial)
        self.assertEqual((again.team, again.team_name, again.app_id), ("ENTTEAM123", "Example Corp", "*"))
        self.assertGreater(again.json()["expires"], 0)
        self.assertEqual(oct(os.stat(os.path.join(helpers.os.environ["BARISTORE_HOME"], "enterprise", ent.serial,
                                                  "key.der")).st_mode & 0o777), "0o600")
        info = lambda id_, exe: plistlib.dumps({"CFBundleIdentifier": id_, "CFBundleExecutable": exe,
                                                "CFBundleShortVersionString": "1.0"})
        src = os.path.join(helpers.scratch("ent"), "a.ipa")
        # Its code asks for JIT as StikDebug's universal.js answers (brk #0xf00d); a brk #0x69's bytes off an
        # instruction's boundary are no request.
        code = bytearray(helpers.macho(0x8000))
        code[0x2000:0x2004] = b"\xa0\x01\x3e\xd4"
        code[0x3001:0x3005] = b"\x20\x0d\x20\xd4"
        helpers.make_ipa(src, [("Payload/A.app/Info.plist", info("com.a", "A"), 0o644),
                               ("Payload/A.app/A", bytes(code), 0o755),
                               ("Payload/A.app/PlugIns/W.appex/Info.plist", info("com.a.widget", "W"), 0o644),
                               ("Payload/A.app/PlugIns/W.appex/W", helpers.macho(0x8000), 0o755)])
        prepared = enterprise.prepare_and_sign(again, src, install.Options(False, False, ""), None,
                                               lambda s: None, lambda s, p: None)
        self.assertEqual(prepared.main_id, "com.a.ENTTEAM123")
        self.assertEqual(prepared.ids["Payload/A.app/PlugIns/W.appex"], "com.a.ENTTEAM123.widget")
        self.assertEqual(prepared.cert_serial, ent.serial)
        self.assertEqual(prepared.requests, ["universal"])
        with zipfile.ZipFile(prepared.path) as z:
            self.assertIsNone(z.testzip())
            self.assertIn("Payload/A.app/embedded.mobileprovision", z.namelist())
            plist = plistlib.loads(z.read("Payload/A.app/PlugIns/W.appex/Info.plist"))
            self.assertEqual(plist["CFBundleIdentifier"], "com.a.ENTTEAM123.widget")
            binary = z.read("Payload/A.app/A")
        ents = helpers.blob_at(binary, 5)
        self.assertIn(b"ENTTEAM123.com.a.ENTTEAM123", ents)
        self.assertIn(b"keychain-access-groups", ents)

    def test_requests_read_from_a_kept_ipa(self):
        # Apps 1.3.2 signed: their code is read from the IPA BariStore kept, thin or fat (its 64-bit slice).
        code = bytearray(helpers.macho(0x8000))
        code[0x5000:0x5004] = b"\x20\x0d\x20\xd4"
        info = plistlib.dumps({"CFBundleIdentifier": "com.a", "CFBundleExecutable": "A"})
        for binary, found in ((bytes(code), {"legacy"}), (helpers.fat(bytes(code)), {"legacy"}),
                              (helpers.fat(helpers.armv7(), bytes(code)), {"legacy"}),
                              (helpers.macho(0x8000), set())):
            src = os.path.join(helpers.scratch("ent-read"), "a.ipa")
            helpers.make_ipa(src, [("Payload/A.app/Info.plist", info, 0o644), ("Payload/A.app/A", binary, 0o755)])
            self.assertEqual(bundle.jit_requests(src), found)

    def test_one_app_id_profile(self):
        ent = enterprise.save(self.p12, "secret", profile(self.cert, Entitlements={
            "application-identifier": "ENTTEAM123.com.example.one"}), UDID)
        self.assertEqual(ent.app_id, "com.example.one")
        info = lambda id_, exe: plistlib.dumps({"CFBundleIdentifier": id_, "CFBundleExecutable": exe})
        src = os.path.join(helpers.scratch("ent1"), "a.ipa")
        helpers.make_ipa(src, [("Payload/A.app/Info.plist", info("com.a", "A"), 0o644),
                               ("Payload/A.app/A", helpers.macho(0x8000), 0o755),
                               ("Payload/A.app/PlugIns/W.appex/Info.plist", info("com.a.widget", "W"), 0o644),
                               ("Payload/A.app/PlugIns/W.appex/W", helpers.macho(0x8000), 0o755)])
        prepared = enterprise.prepare_and_sign(ent, src, install.Options(False, False, ""), None,
                                               lambda s: None, lambda s, p: None)
        self.assertEqual(prepared.main_id, "com.a.ENTTEAM123")
        self.assertEqual(prepared.ids["Payload/A.app/PlugIns/W.appex"], "com.a.ENTTEAM123.widget")
        self.assertEqual(bundle.peek(prepared.path).id, "com.a.ENTTEAM123")
        # Every bundle, the extension too, with the profile in it and its App ID, as Feather and zsign sign.
        with zipfile.ZipFile(prepared.path) as z:
            for d, exe in (("Payload/A.app/", "A"), ("Payload/A.app/PlugIns/W.appex/", "W")):
                self.assertIn(d + "embedded.mobileprovision", z.namelist())
                ents = helpers.blob_at(z.read(d + exe), 5)
                self.assertIn(b"ENTTEAM123.com.example.one", ents)
                self.assertNotIn(b"ENTTEAM123.com.a.ENTTEAM123", ents)
        # Removing them stays the user's choice.
        bare = enterprise.prepare_and_sign(ent, src, install.Options(True, False, ""), None,
                                           lambda s: None, lambda s, p: None)
        with zipfile.ZipFile(bare.path) as z:
            self.assertFalse(any("PlugIns" in n for n in z.namelist()))
        # An app 1.3.2 installed under the App ID itself keeps it (the same application-identifier).
        again = enterprise.prepare_and_sign(ent, src, install.Options(False, False, ""),
                                            ("com.example.one", {"Payload/A.app": "com.example.one"}),
                                            lambda s: None, lambda s, p: None)
        self.assertEqual(again.main_id, "com.example.one")

    def test_prefix_profile(self):
        ent = enterprise.save(self.p12, "secret", profile(self.cert, Entitlements={
            "application-identifier": "ENTTEAM123.com.example.*"}), UDID)
        self.assertFalse(ent.one_app())
        prepared = enterprise.prepare_and_sign(ent, app_ipa("com.a", "A"), install.Options(False, False, ""), None,
                                               lambda s: None, lambda s, p: None)
        self.assertEqual(prepared.main_id, "com.example.com.a.ENTTEAM123")

    def test_one_app_id_profile_installs_side_by_side(self):
        device = {}                      # identifier -> name: iOS keeps one app per identifier
        real = services.install, services.installed_apps
        self.addCleanup(lambda: (setattr(services, "install", real[0]), setattr(services, "installed_apps", real[1]),
                                 install.save_installed([])))
        services.install = lambda session, path, status, licence=None: device.__setitem__(bundle.peek(path).id,
                                                                            bundle.peek(path).name)
        services.installed_apps = lambda session: [{"CFBundleIdentifier": k, "CFBundleName": v}
                                                   for k, v in device.items()]
        store, asked = app_mod.App(), []
        store.ask = lambda kind, title, message, options: asked.append((title, message))

        def job():
            ent = enterprise.load_all()[0]
            j = app_mod.Job(None, None, None, UDID, "device", ent)
            j.team = type("Team", (), {"id": ent.team, "name": ent.team_name})()
            return j

        def put(id_, name, j=None):
            entry = next((e for e in install.installed() if e.original_id == id_), None) or \
                install.Installed(original_id=id_, name=name, version="1.0", ipa_path="x")
            return store.sign_and_install(j or job(), app_ipa(id_, name), install.Options(False, False, ""),
                                          install.Reuse(), entry)

        enterprise.save(self.p12, "secret", profile(self.cert, Entitlements={
            "application-identifier": "ENTTEAM123.app.one"}), UDID)
        self.assertIn("First trust Example Corp", put("com.a", "A"))
        done = put("com.b", "B")
        self.assertNotIn("First trust", done, "the certificate is trusted already")
        put("com.b", "B")                # the same app again: the same identifier
        self.assertEqual(asked, [])
        self.assertEqual(device, {"com.a.ENTTEAM123": "A", "com.b.ENTTEAM123": "B"})
        self.assertEqual(sorted((x.name, x.bundle_id) for x in install.installed()),
                         [("A", "com.a.ENTTEAM123"), ("B", "com.b.ENTTEAM123")])
        # An app an Apple ID signed (another team): iOS would refuse it under that identifier with another
        # application-identifier, so it is installed anew and its old copy is to be deleted.
        old = install.Installed(original_id="com.c", name="C", version="1.0", ipa_path="x",
                                bundle_id="com.c.APPLETEAM1", team="APPLETEAM1", ids={"Payload/C.app": "com.c.APPLETEAM1"})
        install.save_installed(install.installed() + [old])
        device["com.c.APPLETEAM1"] = "C"
        j = job()
        self.assertIn("Delete its old copy.", put("com.c", "C", j))
        self.assertEqual(j.moved, ["C"])
        self.assertEqual(device["com.c.ENTTEAM123"], "C")
        self.assertEqual(sorted(x.bundle_id for x in install.installed()),
                         ["com.a.ENTTEAM123", "com.b.ENTTEAM123", "com.c.ENTTEAM123"])
        # A copy picked on the app's page (Replace) is updated in place, and stays in My Apps.
        entry = install.Installed(original_id="com.a", name="A", version="2.0", ipa_path="x")
        reuse = app_mod.replacing(entry, install.Reuse("com.a.ENTTEAM123"))
        j = job()
        done = store.sign_and_install(j, app_ipa("com.a", "A"), install.Options(False, False, ""), reuse, entry)
        self.assertNotIn("old copy", done)
        self.assertEqual((j.moved, [x.version for x in install.installed() if x.bundle_id == "com.a.ENTTEAM123"]),
                         ([], ["2.0"]))


class Certificates(unittest.TestCase):
    """1.5.0: Keep the original identifier (issue 57), extension profiles (feature 12), a certificate's files
    looked at before the password (E10)."""

    @classmethod
    def setUpClass(cls):
        ident, _, _ = helpers.identity()
        cls.cert, cls.key = ident.leaf, ident.key
        cls.p12 = p12.pkcs12(cls.cert, cls.key, "secret", "Test")

    def tearDown(self):
        enterprise.forget()

    def sign(self, ent, opts, previous=None, custom=""):
        info = lambda id_, exe: plistlib.dumps({"CFBundleIdentifier": id_, "CFBundleExecutable": exe})
        src = os.path.join(helpers.scratch("keep"), "a.ipa")
        helpers.make_ipa(src, [("Payload/A.app/Info.plist", info("com.a", "A"), 0o644),
                               ("Payload/A.app/A", helpers.macho(0x8000), 0o755),
                               ("Payload/A.app/PlugIns/W.appex/Info.plist", info("com.a.widget", "W"), 0o644),
                               ("Payload/A.app/PlugIns/W.appex/W", helpers.macho(0x8000), 0o755)])
        return enterprise.prepare_and_sign(ent, src, opts, previous, lambda s: None, lambda s, p: None, custom)

    def test_the_original_identifier_kept(self):
        ent = enterprise.save(self.p12, "secret", profile(self.cert), UDID)
        keep = install.Options(keep_id=True)
        prepared = self.sign(ent, keep)
        self.assertEqual((prepared.main_id, prepared.ids["Payload/A.app/PlugIns/W.appex"]), ("com.a", "com.a.widget"))
        with zipfile.ZipFile(prepared.path) as z:
            self.assertIn(b"ENTTEAM123.com.a", helpers.blob_at(z.read("Payload/A.app/A"), 5))
        # An app installed before under BariStore's identifier keeps it; off, BariStore's.
        self.assertEqual(self.sign(ent, keep, ("com.a.ENTTEAM123", {"Payload/A.app": "com.a.ENTTEAM123"})).main_id,
                         "com.a.ENTTEAM123")
        self.assertEqual(self.sign(ent, install.Options()).main_id, "com.a.ENTTEAM123")
        self.assertTrue(install.Options.of(keep.json()).keep_id)
        self.assertFalse(install.Options.of({}).keep_id)
        # A profile for a prefix the app is not under: BariStore's identifier under the prefix.
        enterprise.forget()
        ent = enterprise.save(self.p12, "secret", profile(self.cert, Entitlements={
            "application-identifier": "ENTTEAM123.com.example.*"}), UDID)
        self.assertEqual(self.sign(ent, keep).main_id, "com.example.com.a.ENTTEAM123")

    def test_a_custom_identifier(self):
        """As typed, over Keep original ID (issue 173); an installed app keeps the one it has; a profile for a prefix
        takes no other."""
        ent = enterprise.save(self.p12, "secret", profile(self.cert), UDID)
        store = app_mod.App()
        self.assertEqual(store.custom_app_id(" com.me.two ", ent.serial), "com.me.two")
        self.assertEqual(store.custom_app_id("com.me.two"), "com.me.two")       # nobody signed in: the certificate signs
        got = self.sign(ent, install.Options(keep_id=True), custom="com.me.two")
        self.assertEqual((got.main_id, got.ids["Payload/A.app/PlugIns/W.appex"]), ("com.me.two", "com.me.two.widget"))
        with zipfile.ZipFile(got.path) as z:
            self.assertIn(b"ENTTEAM123.com.me.two", helpers.blob_at(z.read("Payload/A.app/A"), 5))
        self.assertEqual(self.sign(ent, install.Options(), ("com.a", {"Payload/A.app": "com.a"}), "com.me.two").main_id, "com.a")
        with self.assertRaises(install.InstallError):
            store.custom_app_id("two words", ent.serial)
        enterprise.forget()
        ent = enterprise.save(self.p12, "secret", profile(self.cert, Entitlements={
            "application-identifier": "ENTTEAM123.com.example.*"}), UDID)
        self.assertEqual(store.custom_app_id("com.example.two", ent.serial), "com.example.two")
        with self.assertRaisesRegex(enterprise.EnterpriseError, "start with com.example."):
            store.custom_app_id("com.me.two", ent.serial)

    def test_its_app_store_copy_on_the_device(self):
        real = services.install, services.installed_apps
        self.addCleanup(lambda: (setattr(services, "install", real[0]), setattr(services, "installed_apps", real[1]),
                                 install.save_installed([])))
        installed = []
        services.install = lambda session, path, status, licence=None: installed.append(bundle.peek(path).id)
        services.installed_apps = lambda session: [{"CFBundleIdentifier": "com.a", "CFBundleName": "A"}]
        store = app_mod.App()
        store.device = lambda wait=True: None
        ent = enterprise.save(self.p12, "secret", profile(self.cert), UDID)
        j = app_mod.Job(None, None, None, UDID, "device", ent)
        j.team = type("Team", (), {"id": ent.team, "name": ent.team_name})()
        store.task_request = {"action": "install", "key": "com.a", "keep_id": True}
        entry = install.Installed(original_id="com.a", name="A", version="1.0", ipa_path="x")
        with self.assertRaises(app_mod.TaskError) as e:
            store.sign_and_install(j, app_ipa("com.a", "A"), install.Options(keep_id=True), install.Reuse(), entry)
        self.assertEqual(str(e.exception), "A from the App Store is on this device: iOS does not let another copy take "
                                           "its place.")
        self.assertEqual(installed, [])                 # nothing signed or sent
        self.assertEqual(store.snapshot()["task"]["next"], {"action": "install", "key": "com.a", "keep_id": False, "custom_id": "",
                                                            "label": "Install beside it"})
        # Beside it: BariStore's identifier.
        store.sign_and_install(j, app_ipa("com.a", "A"), install.Options(), install.Reuse(), entry)
        self.assertEqual(installed, ["com.a.ENTTEAM123"])

    def test_extension_profiles(self):
        ent = enterprise.save(self.p12, "secret", profile(self.cert), UDID)
        soon = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=12)     # before the certificate

        def ext(app_id, **change):
            return profile(self.cert, Name="Ext " + app_id, ExpirationDate=soon, Entitlements={
                "application-identifier": "ENTTEAM123." + app_id, "com.apple.security.application-groups": ["group.x"],
                "com.apple.developer.team-identifier": "ENTTEAM123"}, **change)

        other, _, _ = helpers.identity()
        for data, words in ((ext("com.a.widget", TeamIdentifier=["OTHER12345"]), "another team"),
                            (profile(other.leaf), "not made for this certificate"),
                            (ext("com.a.widget", ProvisionsAllDevices=False, ProvisionedDevices=["x"]), "this device"),
                            (b"\x89PNG", "not a provisioning profile")):
            with self.assertRaises(enterprise.EnterpriseError) as e:
                enterprise.add_extension_profile(ent.serial, data, UDID)
            self.assertIn(words, str(e.exception))
        enterprise.add_extension_profile(ent.serial, ext("com.a.*"), UDID)
        enterprise.add_extension_profile(ent.serial, ext("com.a.widget"), UDID)
        enterprise.add_extension_profile(ent.serial, ext("com.a.widget"), UDID)        # in place of the same
        again = enterprise.load(ent.serial)
        self.assertEqual([p.app_id for p in again.extensions], ["com.a.widget", "com.a.*"])
        self.assertEqual(again.for_extension("com.a.widget").app_id, "com.a.widget")
        self.assertEqual(again.for_extension("com.a.other").app_id, "com.a.*")
        self.assertIsNone(again.for_extension("org.b.widget"))
        listed = again.json()
        self.assertEqual(listed["expires"], int(soon.timestamp()))          # the first to end
        self.assertEqual([x["app_id"] for x in listed["extensions"]], ["com.a.widget", "com.a.*"])
        # Kept: the extension signed with its own (its entitlements, its profile), the app with the certificate's.
        prepared = self.sign(again, install.Options(keep_id=True))
        self.assertEqual(prepared.expires, int(soon.timestamp()))
        with zipfile.ZipFile(prepared.path) as z:
            w = helpers.blob_at(z.read("Payload/A.app/PlugIns/W.appex/W"), 5)
            a = helpers.blob_at(z.read("Payload/A.app/A"), 5)
            self.assertIn(b"group.x", w)
            self.assertNotIn(b"group.x", a)
            self.assertIn(b"Ext com.a.widget", z.read("Payload/A.app/PlugIns/W.appex/embedded.mobileprovision"))
            self.assertNotIn(b"Ext ", z.read("Payload/A.app/embedded.mobileprovision"))
        # BariStore's identifiers (com.a.ENTTEAM123.widget): the wildcard's, not com.a.widget's.
        prepared = self.sign(again, install.Options())
        with zipfile.ZipFile(prepared.path) as z:
            self.assertIn(b"Ext com.a.*", z.read("Payload/A.app/PlugIns/W.appex/embedded.mobileprovision"))
        enterprise.remove_extension_profile(ent.serial, "com.a.widget")
        self.assertEqual([p.app_id for p in enterprise.load(ent.serial).extensions], ["com.a.*"])

    def test_a_tvos_profile_signs_for_an_apple_tv(self):
        """Issue 129: kept beside this device's profile, asked for no UDID of this device, used on that Apple TV alone."""
        tv = "00008110-00TV"
        ent = enterprise.save(self.p12, "secret", profile(self.cert, Platform=["iOS"]), UDID)
        with self.assertRaisesRegex(enterprise.EnterpriseError, "no profile for this Apple TV"):
            ent.for_tv(tv)
        soon = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=12)

        def tvos(app_id, devices=(tv,), **change):
            return profile(self.cert, **dict(dict(
                Name="TV " + app_id, Platform=["tvOS"], ProvisionsAllDevices=False, ProvisionedDevices=list(devices),
                ExpirationDate=soon, Entitlements={"application-identifier": "ENTTEAM123." + app_id,
                                                   "com.apple.developer.team-identifier": "ENTTEAM123"}), **change))
        with self.assertRaisesRegex(enterprise.EnterpriseError, "is for an Apple TV"):
            enterprise.save(self.p12, "secret", tvos("*"), UDID)
        add = lambda data, *tvs: enterprise.add_extension_profile(ent.serial, data, UDID, tvs)
        for data, words in ((tvos("*", ["x"]), "your Apple TV"), (tvos("*", TeamIdentifier=["OTHER12345"]), "another team"),
                            (tvos("*", ExpirationDate=datetime.datetime(2020, 1, 1)), "expired")):
            with self.assertRaisesRegex(enterprise.EnterpriseError, words):
                add(data, tv)
        enterprise.add_extension_profile(ent.serial, profile(self.cert, Name="Ext", Platform=["iOS"]), UDID)
        for app_id in ("com.a.*", "*", "com.a.topshelf"):
            add(tvos(app_id), tv.lower())
        add(tvos("org.*", ["another"]))       # none paired yet: taken as it is
        kept = enterprise.load(ent.serial)
        self.assertEqual([p.app_id for p in kept.extensions], ["*"])
        self.assertEqual([p.app_id for p in kept.tv_profiles], ["com.a.topshelf", "com.a.*", "org.*", "*"])
        self.assertGreater(kept.json()["expires"], soon.timestamp() + 3600, "an Apple TV's profile ends nothing here")
        self.assertEqual([(x["app_id"], x["tv"]) for x in kept.json()["extensions"]],
                         [("*", False), ("com.a.topshelf", True), ("com.a.*", True), ("org.*", True), ("*", True)])
        there = kept.for_tv(tv)
        self.assertEqual((there.serial, there.name, there.app_id, [p.app_id for p in there.extensions]),
                         (kept.serial, kept.name, "*", ["com.a.topshelf", "com.a.*"]))
        prepared = self.sign(there, install.Options(keep_id=True))
        self.assertEqual(prepared.expires, int(soon.timestamp()))
        with zipfile.ZipFile(prepared.path) as z:
            self.assertIn(b"TV *", z.read("Payload/A.app/embedded.mobileprovision"))
            self.assertIn(b"TV com.a.*", z.read("Payload/A.app/PlugIns/W.appex/embedded.mobileprovision"))
        with self.assertRaisesRegex(enterprise.EnterpriseError, "no profile for this Apple TV"):
            kept.for_tv("a third")
        enterprise.remove_extension_profile(ent.serial, "*", True)
        kept = enterprise.load(ent.serial)
        self.assertEqual(([p.app_id for p in kept.extensions], kept.for_tv(tv).app_id), (["*"], "com.a.*"))

    def test_files_looked_at_before_the_password(self):
        enterprise.checked_file("p12", self.p12)
        enterprise.checked_file("profile", profile(self.cert))
        with open(os.path.join(helpers.ROOT, "baristore", "icon.png"), "rb") as f:
            png = f.read()
        for kind, data, words in (("p12", png, "not a .p12"), ("p12", b"", "not a .p12"),
                                  ("profile", png, "not a provisioning profile"),
                                  ("profile", b"\x30\x80" + plistlib.dumps({"Name": "x"}), "not a provisioning profile")):
            with self.assertRaises(enterprise.EnterpriseError) as e:
                enterprise.checked_file(kind, data)
            self.assertIn(words, str(e.exception))
        # Saving says so before it tries the password.
        with self.assertRaises(enterprise.EnterpriseError) as e:
            enterprise.save(png, "wrong", profile(self.cert), UDID)
        self.assertEqual(str(e.exception), "The certificate's file is not a .p12.")


def app_ipa(id_, name):
    src = os.path.join(helpers.scratch("ent-" + name), name + ".ipa")
    info = plistlib.dumps({"CFBundleIdentifier": id_, "CFBundleExecutable": name, "CFBundleName": name,
                           "CFBundleShortVersionString": "1.0"})
    helpers.make_ipa(src, [("Payload/%s.app/Info.plist" % name, info, 0o644),
                           ("Payload/%s.app/%s" % (name, name), helpers.macho(0x8000), 0o755)])
    return src


if __name__ == "__main__":
    unittest.main()
