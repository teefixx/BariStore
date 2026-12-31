"""A module's other devices, with stand-ins for an Apple TV and an iPad on 127.0.0.x (mock_other_device.py): pairing by
the code it shows, installing, refreshing and removing, an address that changed, a device that only says it is the one
paired, one that is off, a permission refused, taken back or never asked, a lost answer, Cancel, and that nothing is
asked of any address but the Wi-Fi's.

    python3 -I tests/test_devices.py"""

import base64
import json
import os
import plistlib
import socket
import sys
import time
import unittest
from types import SimpleNamespace as Is
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import helpers  # noqa: E402
import mock_other_device as mock  # noqa: E402
import test_enterprise  # noqa: E402
import test_modules  # noqa: E402
from baristore import app as app_mod, buttons, devices, enterprise, install, modules, package, programs, state  # noqa: E402
from baristore.device import services, session  # noqa: E402
from baristore.pairing import netinfo  # noqa: E402
from baristore.sign import bundle, p12  # noqa: E402

MID = "org.example.sideload"
NOTES = "org.demo.notes"
WASM = base64.b64encode(b"\0asm\1\0\0\0" + b"\x05\x04\x01\x01\x01\x01").decode()
TV_UDID, PAD_UDID = "00008110-TV", "00008103-PAD"


def ipa(name="notes.ipa", ident=NOTES, **info):
    folder = os.path.join(state.home(), "ipas")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    helpers.make_ipa(path, [
        ("Payload/A.app/Info.plist", plistlib.dumps({
            "CFBundleIdentifier": ident, "CFBundleExecutable": "A", "CFBundleName": "Notes",
            "CFBundleShortVersionString": "1.0", "CFBundleVersion": "1", **info}), 0o644),
        ("Payload/A.app/A", helpers.macho(0x8000), 0o755)])
    return path


class Fakes:
    """What is behind the tunnel: installation_proxy and misagent, as far as devices.py asks."""

    def __init__(self, test, *there):
        self.there = {d.udid: d for d in there}
        self.lose = 0           # how many of the next installs lose their answer
        self.sent = []          # (device, identifier, whether as an App Store app)

        def handshake(conn, uuid):
            return {}, dict(self.at.properties)
        real = session.rppairing.Control.open.__func__

        def opened(cls, host, port, *rest):
            control = real(cls, host, port, *rest)
            self.at = next(d for d in self.there.values() if d.ip == host)
            return control

        class Stack:
            def __init__(self, *a):
                pass

            def connect(self, port):
                return socket.socket()

            def deliver(self, packet):
                pass

            def link_down(self, why):
                pass
        for target, name, new in (
                (session.rppairing.Control, "open", classmethod(opened)), (session, "Stack", Stack),
                (session.xpc, "rsd_handshake", handshake),
                (session.tls_psk, "connect", lambda sock, psk: (mock.Plain(sock), mock.Plain(sock))),
                (services, "installed_apps", lambda s, *more: list(self.on(s).installed.values())),
                (services, "developer_mode", lambda s: True), (services, "install", self.install),
                (services, "uninstall", lambda s, bid: self.on(s).installed.pop(bid))):
            p = patch.object(target, name, new)
            p.start()
            test.addCleanup(p.stop)

    def on(self, s):
        return self.there[s.udid]

    def install(self, s, path, progress, licence=None):
        import zipfile
        with zipfile.ZipFile(path) as z:
            info = plistlib.loads(z.read("Payload/A.app/Info.plist"))
        progress("Sending", 50)
        bid = info["CFBundleIdentifier"]
        self.on(s).installed[bid] = {"CFBundleIdentifier": bid, "CFBundleVersion": info["CFBundleVersion"],
                                     "CFBundleShortVersionString": info["CFBundleShortVersionString"],
                                     "ProfileValidated": True, "Path": "/%s" % os.urandom(4).hex()}
        self.sent.append((s.udid, bid, licence is not None))
        if self.lose:
            self.lose -= 1
            raise services.InstallUnconfirmed()


class Devices(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ident, _, _ = helpers.identity()
        cls.cert = ident.leaf, ident.key

    def setUp(self):
        state.remove_tree(state.path("modules")) if os.path.isdir(state.path("modules")) else None
        self.tv = mock.Device("127.0.0.21", "Living Room", TV_UDID, "AppleTV14,1", "18.2", code="123456").start()
        self.pad = mock.Device("127.0.0.22", "Ada's iPad", PAD_UDID, "iPad14,5", "18.2").start()
        self.addCleanup(self.tv.stop)
        self.addCleanup(self.pad.stop)
        for target, name, new in ((netinfo, "discover", lambda: {"wifi": dict(mock.WIFI), "vpn": None}),
                                  (netinfo, "wifi_joined", lambda: True), (devices, "LOOK", 0.3)):
            p = patch.object(target, name, new)
            p.start()
            self.addCleanup(p.stop)
        self.fakes = Fakes(self, self.tv, self.pad)
        cert, key = self.cert
        self.ent = enterprise.save(p12.pkcs12(cert, key, "pw", "T"), "pw", test_enterprise.profile(cert), "")
        self.addCleanup(enterprise.forget)
        self.app = app_mod.App()
        self.said = []              # the questions asked
        self.replies = {}           # a question's title or message: its answer
        self.app.ask = self.ask
        install.save_installed([])
        self.add()

    def add(self, **more):
        m = self.app.modules
        m.commit(m.preview(test_modules.package(**{
            "id": MID, "name": "Sideload", "devices": ["tv", "mobile"], "processor": {}, "settings": {}, **more}))["token"])

    def ask(self, kind, title, message, options=()):
        self.said.append((title, message))
        answer = next((v for k, v in self.replies.items() if k in (title, message) or message.startswith(k)), None)
        if callable(answer):
            return answer()
        return answer

    def run_task(self, job):
        """`job(app)` as the task it is; (its message, its error)."""
        self.assertTrue(self.app.spawn("Refreshing X", None, job, False))
        for _ in range(3000):
            if not self.app.busy():
                break
            time.sleep(0.02)
        self.assertFalse(self.app.busy())
        with self.app.lock:
            t = dict(self.app.i["task"])
        return (None, t["error"]) if t["error"] else (t["step"], None)

    def paired(self):
        self.replies.update({devices.DEVICES_WHY: "Allow", "Living Room": "123456"})
        said, error = self.run_task(lambda a: devices.pair(a, MID, "tv"))
        self.assertEqual((said, error), ("Paired with Living Room.", None))
        return devices.of_module(MID)[0]

    def with_pad(self):
        """The iPad paired too, as its Settings would (test_pairing.py has the conversation itself)."""
        from baristore.pairing import identity
        me = identity.HostIdentity.generate()
        self.pad.known.append(me.public_key())
        record = identity.PairingRecord(me, identity.Peer(PAD_UDID, "x", self.pad.name, "iPad14,5", b"",
                                                          self.pad.identity.public_key()))
        self.replies[devices.DEVICES_WHY] = "Allow"
        with patch.object(self.app, "pair_here", lambda keep: record):
            self.assertEqual(self.run_task(lambda a: devices.pair(a, MID, "mobile")), ("Paired with Ada's iPad.", None))
        return next(d for d in devices.of_module(MID) if d.kind == "mobile")

    def install(self, d, path=None, **options):
        return self.run_task(lambda a: devices.install_file(a, devices.find(MID, d.id), path or ipa(),
                                                            install.Options(**options), self.ent.serial))

    # -- the ordinary way ---------------------------------------------------------------------

    def test_an_apple_tv_from_pairing_to_goodbye(self):
        d = self.paired()
        self.assertEqual((self.tv.shown, d.kind, d.about["udid"]), (1, "tv", TV_UDID))
        self.assertEqual(oct(os.stat(d.path("pairing.plist")).st_mode & 0o777), "0o600")
        self.assertEqual(self.install(d), ("Notes is installed on Living Room.", None))
        bid = NOTES + ".ENTTEAM123"
        self.assertEqual(self.fakes.sent, [(TV_UDID, bid, False)])
        shown = self.app.snapshot()["devices"]
        self.assertEqual([(x["name"], x["on"], [a["bundle_id"] for a in x["apps"]]) for x in shown],
                         [("Living Room", True, [bid])])
        # Its record, its address and its UDID are never the page's.
        self.assertNotIn(TV_UDID, json.dumps(shown))
        self.assertNotIn("127.0.0", json.dumps(shown))
        # The same app again replaces its copy; this device's own list has nothing of it.
        self.assertEqual(self.install(d)[1], None)
        self.assertEqual((len(d.apps()), install.installed()), (1, []))
        said, error = self.run_task(lambda a: devices.refresh(a, devices.find(MID, d.id)))
        self.assertIsNone(error)
        self.assertEqual(self.run_task(lambda a: devices.remove(a, devices.find(MID, d.id), bid)), ("Deleted.", None))
        self.assertEqual((self.tv.installed, d.apps()), ({}, []))
        devices.forget(MID, d.id)
        self.assertEqual((devices.of_module(MID), self.app.snapshot()["devices"]), ([], []))

    def test_a_certificate_signs_for_an_apple_tv_with_its_tvos_profile(self):
        """Issue 129: added on the certificate's page; without one the install says what is missing."""
        import base64
        cert, key = self.cert
        self.ent = enterprise.save(p12.pkcs12(cert, key, "pw", "T"), "pw",
                                   test_enterprise.profile(cert, Platform=["iOS"]), "")
        d = self.paired()
        self.assertIn("no profile for this Apple TV", self.install(d)[1])
        self.assertEqual(self.fakes.sent, [])
        tvos = lambda udid: base64.b64encode(test_enterprise.profile(
            cert, Platform=["tvOS"], ProvisionsAllDevices=False, ProvisionedDevices=[udid])).decode()
        with self.assertRaisesRegex(app_mod.TaskError, "your Apple TV"):
            self.app.extension_profile(self.ent.serial, tvos("another"))
        self.assertEqual(self.app.extension_profile(self.ent.serial, tvos(TV_UDID)), "*")
        self.assertEqual(self.install(d), ("Notes is installed on Living Room.", None))
        self.assertEqual(self.app.extension_profile(self.ent.serial, remove="*", tv=True), "removed")
        self.assertIn("no profile for this Apple TV", self.install(d)[1])

    def test_two_devices_side_by_side(self):
        tv, pad = self.paired(), self.with_pad()
        self.assertIsNone(self.install(tv)[1])
        self.assertIsNone(self.install(pad)[1])
        self.assertEqual([x["name"] for x in sorted(self.app.snapshot()["devices"], key=lambda x: x["kind"])],
                         ["Ada's iPad", "Living Room"])
        # The IPA both came from stays while either has the app, and goes with the last.
        kept = pad.apps()[0].ipa_path
        self.run_task(lambda a: devices.remove(a, tv, tv.apps()[0].bundle_id))
        self.assertTrue(os.path.isfile(kept))
        self.app.modules.request(self.app, dict(op="remove", id=MID))
        self.assertEqual(self.app.snapshot()["devices"], [])
        self.assertFalse(os.path.exists(state.path("modules/%s/devices" % MID)))

    def test_the_same_app_here_and_there(self):
        """On another device first, then on this one: two copies, each with its own list, and one's end leaves the
        other whole."""
        pad, here, bid = self.with_pad(), Is(udid="here", properties={}, close=lambda: None), NOTES + ".ENTTEAM123"
        self.fakes.there["here"] = Is(ip="", installed={}, properties={})
        self.app.device, self.app.load_device_apps = lambda *a, **k: here, lambda *a: None
        path = ipa()
        put = lambda: self.run_task(lambda a: a.install_local(path, install.Options(), install.Reuse(), self.ent.serial))
        self.assertIsNone(self.install(pad, path)[1])
        self.assertEqual(install.installed(), [])
        self.assertIsNone(put()[1])
        self.assertEqual([[e.bundle_id for e in x] for x in (install.installed(), pad.apps())], [[bid], [bid]])
        self.assertEqual([x[0] for x in self.fakes.sent], [PAD_UDID, "here"])
        self.assertIsNone(self.run_task(lambda a: a.delete_app(bid))[1])
        self.assertEqual((install.installed(), len(pad.apps()), list(self.pad.installed)), ([], 1, [bid]))
        self.assertTrue(os.path.isfile(pad.apps()[0].ipa_path))
        self.assertIsNone(put()[1])
        self.assertIsNone(self.run_task(lambda a: devices.remove(a, pad, bid))[1])
        self.assertEqual((len(install.installed()), pad.apps()), (1, []))
        self.assertTrue(os.path.isfile(install.installed()[0].ipa_path))

    def test_one_module_for_every_app_and_livecontainers_copies(self):
        """Issue 102: a switch for Game Mode on any app, LiveContainer's own copies too, whose identifier is not the
        IPA's."""
        m = self.app.modules
        m.commit(m.preview(test_modules.package(id="org.example.game", name="Game", processor={}, settings={}, installOptions=[
            {"id": "mode", "title": "Game Mode", "choices": [{"label": "On", "changes": {"info": {"LSSupportsGameMode": True}}},
                                                             {"label": "Off", "changes": {"info": {"LSSupportsGameMode": False}}}]}]))["token"])
        lc, got = "com.kdt.livecontainer", []
        self.app.fetch = lambda v: ipa("lc.ipa", lc)
        self.app.job, self.app.finish = lambda signer, download: None, lambda job: ""
        self.app.sign_and_install = lambda job, path, opts, reuse, e: got.append((path, opts, e)) or "Done."
        for shown, copy in ((lc, ""), ("com.kdt.LiveContainer2", "LiveContainer2"), ("com.kdt.LiveContainer3", "LiveContainer3")):
            for index in (1, 2):
                v = {"url": "https://example.org/lc.ipa", "version": "1", "source_url": "s", "channel": "", "copy": copy}
                self.app.selected = lambda *a: ({"key": shown, "bundle_id": shown, "name": "LC", "icon": ""}, v)
                rows = [{"id": "org.example.game", "values": {"mode": index}}]
                review = {"processors": rows, "approval": m.plan(rows, shown)}
                self.assertIsNone(self.run_task(lambda a: a.install_version(shown, 0, install.Options(), "", self.ent.serial,
                                                                            review=review))[1], shown)
                path, opts, e = got[-1]
                app = bundle.Ipa(path)
                if copy:
                    bundle.livecontainer_copy(app, opts.copy, "TEAM123456")
                self.assertEqual((app.main_app().id, app.main_app().info["LSSupportsGameMode"]), (shown, index == 1))
                self.assertIsNotNone(modules.again(m, e), "its next version is changed too")

    def test_paired_again_is_one_device(self):
        first = self.paired()
        self.install(first)
        self.paired()
        after = devices.of_module(MID)
        self.assertEqual(([d.id for d in after], len(after[0].apps())), ([first.id], 1))

    # -- the network --------------------------------------------------------------------------

    def test_its_address_changed(self):
        d = self.paired()
        self.tv.stop()
        self.tv.start("127.0.0.77")
        self.assertIsNone(self.install(d)[1])
        self.assertEqual(devices.find(MID, d.id).about["host"], "127.0.0.77")

    def test_another_device_took_its_address(self):
        d = self.paired()
        self.tv.stop()
        self.pad.stop()
        self.pad.start("127.0.0.21")        # what answers there now knows nothing of the pairing
        self.tv.start("127.0.0.80")
        self.assertIsNone(self.install(d)[1])
        self.assertEqual((list(self.tv.installed), self.pad.installed), ([NOTES + ".ENTTEAM123"], {}))

    def test_one_that_only_says_it_is_the_device(self):
        d = self.paired()
        self.tv.identified = False
        said, error = self.install(d)
        self.assertEqual(error, devices.SAME_WIFI % "Living Room")
        self.assertEqual(self.tv.installed, {})

    def test_it_is_off_or_forgot_the_pairing(self):
        d = self.paired()
        self.tv.known.clear()
        self.assertEqual(self.install(d)[1], devices.REFUSED % "Living Room")
        self.tv.cut = True
        self.assertEqual(self.install(d)[1], devices.SAME_WIFI % "Living Room")
        self.tv.stop()
        self.assertEqual(self.install(d)[1], devices.SAME_WIFI % "Living Room")
        self.assertEqual(self.app.i["program"], None)
        self.tv.start()

    def test_only_the_wifi_is_asked(self):
        d = self.paired()
        with patch.object(session.rppairing.Control, "dial", side_effect=AssertionError("not the Wi-Fi's")), \
                patch.object(devices, "answering", lambda *a: []):
            for address in ("8.8.8.8", "192.168.7.9", "10.7.0.1", "127.0.0.1", "127.0.1.5", "", "::1"):
                d.save(host=address, port=4000)
                self.assertEqual(self.install(devices.find(MID, d.id))[1], devices.SAME_WIFI % "Living Room")
        wifi, asked = devices.around()
        self.assertEqual((len(asked), set(a.rsplit(".", 1)[0] for a in asked)), (253, {"127.0.0"}))
        self.assertNotIn("127.0.0.1", asked)
        # What says it is elsewhere is not believed.
        with patch.object(session, "advertised", lambda *a, **k: [("8.8.8.8", 1, "x"), ("127.0.0.9", 2, "y")]):
            self.assertEqual(devices.answering("s", wifi, asked), [("127.0.0.9", 2, "y")])

    def test_no_wifi(self):
        with patch.object(netinfo, "wifi_joined", lambda: False):
            self.replies[devices.DEVICES_WHY] = "Allow"
            self.assertEqual(self.run_task(lambda a: devices.pair(a, MID, "tv")), (None, session.NO_WIFI))
        d = self.paired()
        with patch.object(netinfo, "discover", lambda: {"wifi": None}):
            self.assertEqual(self.install(d)[1], session.NO_WIFI)

    # -- the permission -----------------------------------------------------------------------

    def test_nothing_goes_out_without_the_permission(self):
        self.tv.asked = 0
        with patch.object(session, "advertised", side_effect=AssertionError("asked the network")):
            for answer in ("Don't allow", None):
                self.replies[devices.DEVICES_WHY] = answer
                self.assertEqual(self.run_task(lambda a: devices.pair(a, MID, "tv"))[1],
                                 "Not allowed. You can allow it in the module's settings.")
        self.assertEqual((self.tv.asked, len(self.said)), (0, 2))
        d = self.paired()
        asked = self.tv.asked
        # Asked once; then the switch in its settings holds the answer.
        self.said.clear()
        self.assertIsNone(self.install(d)[1])
        self.assertEqual(self.said, [])
        self.app.modules.request(self.app, dict(op="setting", id=MID, key="devices", value=False))
        self.replies[devices.DEVICES_WHY] = "Don't allow"
        asked = self.tv.asked
        for job in (devices.refresh, lambda a, x: devices.remove(a, x, NOTES + ".ENTTEAM123"),
                    lambda a, x: devices.connect(a, x)):
            self.assertIn(modules.REFUSED, self.run_task(lambda a: job(a, devices.find(MID, d.id)))[1])
        self.assertEqual(self.tv.asked, asked)
        self.assertEqual([x["on"] for x in self.app.snapshot()["devices"]], [False])
        for off in (dict(op="toggle", id=MID, value=False), dict(op="master", value=False)):
            self.app.modules.request(self.app, off)
            self.assertIsNotNone(self.run_task(lambda a: devices.refresh(a, devices.find(MID, d.id)))[1])
        self.assertEqual(self.tv.asked, asked)
        # A device can be forgotten all the same.
        self.assertIn("is forgotten", devices.forget(MID, d.id))

    def test_a_new_version_keeps_the_answer(self):
        d = self.paired()
        self.add(version="1.0.1")
        self.said.clear()
        self.assertIsNone(self.install(d)[1])
        self.assertEqual(self.said, [])

    # -- what goes wrong ----------------------------------------------------------------------

    def test_wrong_codes(self):
        codes = iter(["000000", "1 2 3 4 5 6"])
        self.replies.update({devices.DEVICES_WHY: "Allow", "Living Room": lambda: next(codes)})
        self.assertEqual(self.run_task(lambda a: devices.pair(a, MID, "tv")), ("Paired with Living Room.", None))
        devices.forget(MID, devices.of_module(MID)[0].id)
        self.replies["Living Room"] = "9"
        self.assertEqual(self.run_task(lambda a: devices.pair(a, MID, "tv"))[1], "Pairing failed after three tries")
        self.replies["Living Room"] = None
        self.assertEqual(self.run_task(lambda a: devices.pair(a, MID, "tv"))[1], "Cancelled.")
        self.tv.code = ""
        self.assertIn("No Apple TV is ready to pair", self.run_task(lambda a: devices.pair(a, MID, "tv"))[1])
        self.assertEqual(devices.of_module(MID), [])

    def test_it_refuses_or_says_little(self):
        """An Apple TV that wants no new pairing for now shows no code and is asked once; one that paired but whose
        words on itself cannot be read is paired."""
        self.replies.update({devices.DEVICES_WHY: "Allow", "Living Room": "123456"})
        self.tv.refuses = b"\x03"
        self.assertIn("did not finish pairing", self.run_task(lambda a: devices.pair(a, MID, "tv"))[1])
        self.assertEqual((self.tv.shown, self.tv.asked, devices.of_module(MID)), (0, 1, []))
        self.tv.refuses = b""
        with patch.object(session.rppairing.opack, "decode", side_effect=ValueError("tag")):
            self.paired()

    def test_a_lost_answer_is_looked_up(self):
        d = self.paired()
        self.fakes.lose = 1
        self.assertEqual(self.install(d), ("Notes is installed on Living Room.", None))
        self.assertEqual(len(self.fakes.sent), 1)

    def test_cancel(self):
        d = self.paired()

        def job(a):
            a.cancelled.set()
            return devices.install_file(a, d, ipa(), install.Options(), self.ent.serial)
        self.assertEqual(self.run_task(job)[1], "Cancelled.")
        self.assertEqual((self.fakes.sent, d.apps()), ([], []))
        self.assertIsNone(self.install(d)[1])

    def test_apps_that_are_not_for_it(self):
        tv, pad = self.paired(), self.with_pad()
        for d, info, why in (
                (tv, dict(CFBundleSupportedPlatforms=["iPhoneOS"]), "This app is not made for Apple TV."),
                (pad, dict(CFBundleSupportedPlatforms=["AppleTVOS"]), "This app is for Apple TV."),
                (pad, dict(UIDeviceFamily=[3]), "This app is for Apple TV."),
                (pad, dict(MinimumOSVersion="19.0"), "This app needs iOS 19.0; the device has 18.2."),
                (tv, dict(MinimumOSVersion="19", CFBundleSupportedPlatforms=["AppleTVOS"]),
                 "This app needs tvOS 19; the device has 18.2.")):
            self.assertEqual(self.install(d, ipa("x.ipa", **info))[1], why)
        self.assertEqual(self.fakes.sent, [])
        self.assertIsNone(self.install(pad, ipa("y.ipa", MinimumOSVersion="18.2", UIDeviceFamily=[2]))[1])

    def test_as_it_is_signed(self):
        """An app whose signature is kept is sent as it is, and a refresh leaves it."""
        d = self.with_pad()
        self.assertEqual(self.install(d, keep_signature=True)[1],
                         "This app is not signed: it cannot be installed as it is.")
        self.assertEqual(self.fakes.sent, [])

    def test_a_shortcut_refreshes_every_device(self):
        """`baristore refresh MODULE`: only once the user turned it on for the module; no program of its, no page; one
        line for all its devices, one that does not answer named in it. A module's update keeps the switch."""
        from baristore import main, modules
        out = []

        def run(*args):
            out.clear()
            with patch.object(main, "say", out.append), patch.object(main, "held"), \
                    patch.object(app_mod, "App", lambda: self.app):
                return main.refresh_command(list(args), None, False), out[-1]
        self.assertEqual(run(MID), (1, "Couldn't refresh the apps. " + modules.UNASKED))
        self.app.modules.request(self.app, {"op": "unasked", "id": MID, "value": True})
        self.assertEqual(run("org.example.none"), (1, "Couldn't refresh the apps. Module disabled."))
        self.assertEqual(run(MID)[0], 1)            # never allowed to use other devices: asked on the page alone
        tv, pad = self.paired(), self.with_pad()
        self.assertEqual(run(MID), (0, "No apps to refresh."))
        for d in (tv, pad):
            d.save_apps([install.Installed(bundle_id="org." + d.kind, name=d.kind, cert_serial="x")])
        seen = []

        def renew(app, d, report, only=""):
            seen.append(d.name)
            if d.tv:
                raise devices.DeviceError(devices.SAME_WIFI % d.name)
            report.done(d.apps()[0])
        with patch.object(devices, "renew", renew):
            self.assertEqual(run(MID), (1, "1 app refreshed. Not refreshed: Living Room (Living Room does not answer. "
                                           "Turn it on, on the same Wi-Fi as this device)."))
        self.assertEqual(sorted(seen), ["Ada's iPad", "Living Room"])
        self.add(version="9.0.0")
        self.assertTrue(modules.unasked(MID))

    def test_a_refresh_with_an_apple_id(self):
        """New profiles alone where they do; one whose certificate changed is signed and sent again; one whose IPA is
        gone, or that fails, is named and stops none of the others; Cancel keeps what was done."""
        d = self.paired()
        entries = []
        for n in ("a", "b", "c", "d"):
            entries.append(install.Installed(bundle_id="org." + n, original_id="org." + n, name=n.upper(), version="1",
                                             ipa_path=ipa(n + ".ipa", "org." + n) if n != "c" else "/gone.ipa",
                                             team="T", expires=5, cert_serial="old"))
            self.tv.installed["org." + n] = {"CFBundleIdentifier": "org." + n}
        entries.append(install.Installed(bundle_id="org.deleted", name="Deleted", ipa_path=ipa("e.ipa"), cert_serial="old"))
        d.save_apps(entries)
        later, put, stop = int(time.time()) + 7 * 86400, [], []
        again = ("full", "x", install.ANOTHER_CERTIFICATE)

        def sent(app, job, device, e, opts, new):
            if stop:
                raise app_mod.Cancelled()
            if e.name == "D":
                raise services.ServiceError("No room")
            put.append(e.name)
            e.expires = later
        said = {}
        with patch.object(self.app, "job", lambda signer, other, s: Is(session=s, team=Is(id="T"), shared=[Is()])), \
                patch.object(self.app, "ensure_shared", lambda job: None), patch.object(self.app, "portal", lambda job: None), \
                patch.object(install, "fetch_profiles", lambda *a: None), patch.object(devices, "put", sent), \
                patch.object(install, "install_profiles", lambda device, fetched, step, team, entries: [
                    ("ok", later, "new"), again, again, again]):
            said["all"] = self.run_task(lambda a: devices.refresh(a, devices.find(MID, d.id)))
            self.assertEqual([(e.name, e.expires == later) for e in d.apps()][:1], [("A", True)])
            stop.append(1)
            said["cancelled"] = self.run_task(lambda a: devices.refresh(a, devices.find(MID, d.id)))
            stop.clear()
            said["one"] = self.run_task(lambda a: devices.refresh(a, devices.find(MID, d.id), "org.b"))
        self.assertTrue(said["one"][0].startswith("1 app refreshed"), "the app named, alone: %r" % (said["one"],))
        self.assertEqual(put, ["B"])
        line = said["all"][1]
        for words in ("2 apps refreshed", "Signed again: B", "C (The IPA this app was installed from is gone", "D (No room)",
                      "Deleted"):
            self.assertIn(words, line)
        self.assertEqual(len(d.apps()), 4, "the one its user deleted there is no longer listed")
        self.assertIn("1 app refreshed", said["cancelled"][1])
        self.assertIn("Cancelled", said["cancelled"][1])

    def test_it_is_this_device(self):
        self.app.i["setup"]["udid"] = TV_UDID
        self.replies.update({devices.DEVICES_WHY: "Allow", "Living Room": "123456"})
        self.assertEqual(self.run_task(lambda a: devices.pair(a, MID, "tv"))[1], devices.ITSELF)
        self.tv.udid = ""           # it says who it is only once connected
        self.assertEqual(self.run_task(lambda a: devices.pair(a, MID, "tv"))[1], devices.ITSELF)
        self.assertEqual(devices.of_module(MID), [])

    def test_buttons_on_a_modules_apps(self):
        """What a module's buttons may do: its own apps alone, their own links alone, their documents once allowed."""
        shop, runtime = "org.example.buttons", {"abi": "json-1", "access": ["devices", "documents"]}
        m = self.app.modules
        more = {"id": shop, "name": "Buttons", "devices": ["tv"], "processor": {}, "settings": {}, "wasm": WASM,
                "runtime": runtime, "appActions": [{"id": "go", "title": "Go", "open": "demo://x"},
                                                   {"id": "bad", "title": "Bad", "open": "other://x"},
                                                   {"id": "note", "title": "Note"},
                                                   {"id": "not", "title": "Not", "targets": ["org.else"]}]}
        for wrong in ({"open": "https://x"}, {"open": "tel:1"}, {"open": "demo"}, {"open": "demo://\"x"}, {"id": "A B"},
                      {"command": "x"}, {"title": "x" * 41}):
            with self.assertRaises(ValueError):
                m.preview(test_modules.package(**{**more, "appActions": [{"id": "a", "title": "A", **wrong}]}))
        with self.assertRaises(ValueError):         # a program button needs a program that may ask
            m.preview(test_modules.package(**{**more, "runtime": {"abi": "json-1", "outputs": []}, "commands": {"a": "run"}}))
        m.commit(m.preview(test_modules.package(**more))["token"])
        path = ipa(CFBundleURLTypes=[{"CFBundleURLSchemes": ["Demo"]}])
        mine = install.Installed(bundle_id=NOTES, original_id=NOTES, name="Notes", version="1", ipa_path=path,
                                 modules={"packages": {shop: "x"}})
        other = install.Installed(bundle_id="org.other", original_id="org.other", name="Other", version="1", ipa_path=path)
        install.save_installed([mine, other])
        opened, press = [], lambda *a: self.run_task(lambda app: buttons.run(app, shop, *a))
        self.app.open_app = lambda url: opened.append(url) or True
        self.assertEqual(press("go", NOTES), ("Notes is open.", None))
        self.assertEqual(press("bad", NOTES)[1], "Notes does not open links of this kind.")
        for a in (("go", "org.other"), ("not", NOTES), ("none", NOTES), ("note", "org.other")):
            self.assertEqual(press(*a)[1], "Module disabled.", a)
        os.remove(path)             # the IPA was cleared: the device is asked
        self.app.device = lambda *a, **k: Is(udid="here", close=lambda: None)
        self.fakes.there["here"] = there = Is(ip="", installed={NOTES: {
            "CFBundleIdentifier": NOTES, "CFBundleURLTypes": [{"CFBundleURLSchemes": ["demo"]}]}})
        self.assertIsNone(press("go", NOTES)[1])
        there.installed.clear()
        self.assertIsNotNone(press("go", NOTES)[1])
        self.assertEqual(opened, ["demo://x"] * 2)

        # Its documents.
        files, closed = {"/Documents/a.txt": b"one"}, []

        class Files:
            def mkdir(self, path):
                files[path] = None

            def read_dir(self, path):
                return [n[len(path) + 1:] for n in files if n.startswith(path + "/")]

            def read_file(self, path, limit, at=0):
                if path not in files:
                    raise services.ServiceError("AFC error 8")
                return files[path][at:at + limit]

            def write_file(self, path, f, total, at=None):
                files[path] = f.read() if at is None else files[path][:at] + f.read()

            def remove(self, path):
                del files[path]

            def close(self):
                closed.append(1)
        asked = {}

        def program(app, name, code, given, ops, begin):
            asked.update(given)
            out = []
            for op, r, data in calls:
                try:
                    out.append(ops[op](r, data))
                except ValueError as e:
                    out.append(str(e))
            return {"message": repr(out)}
        calls = [("documents", {}, b""), ("document_read", {"path": "a.txt"}, b"")]
        with patch.object(services, "app_container", lambda *a: Files()), patch.object(programs, "run", program):
            self.replies[buttons.DOCUMENTS_WHY] = "Don't allow"
            self.said.clear()
            self.assertEqual(press("note", NOTES)[0], repr([modules.REFUSED] * 2))
            self.assertEqual(len(self.said), 1, "asked once in a run")
            self.replies[buttons.DOCUMENTS_WHY] = "Allow"
            self.assertEqual(press("note", NOTES)[0], repr([{"names": ["a.txt"]}, b"one"]))
            self.assertEqual((asked["app"]["bundleID"], asked["action"], asked["event"]), (NOTES, "note", "action"))
            calls[:] = [("document_write", {"path": "b/c.txt"}, b"two"), ("document_remove", {"path": "a.txt"}, b""),
                        ("document_read", {"path": "../x"}, b""), ("document_read", {"path": "gone"}, b""),
                        ("document_write", {}, b"x"), ("document_write", {"path": "big"}, bytes(package.PIECE + 1))]
            said = press("note", NOTES)[0]
            self.assertEqual(files, {"/Documents/b": None, "/Documents/b/c.txt": b"two"})
            for words in ("Not a path", "AFC error 8", "Name a file", "Write it in pieces of 4 MB"):
                self.assertIn(words, said)
            self.assertEqual(len(closed), 2)
            # A file of any size, a piece at a time; one too big for a piece is not cut in silence.
            files["/Documents/big"] = b"ab" * (package.PIECE // 2) + b"cd"
            calls[:] = [("document_read", {"path": "big"}, b"")]
            self.assertIn("Read it in pieces of 4 MB", press("note", NOTES)[0])
            calls[:] = [("document_read", {"path": "big", "at": package.PIECE, "length": 9}, b""),
                        ("document_write", {"path": "big", "at": package.PIECE + 2}, b"ef")]
            self.assertEqual(press("note", NOTES)[0], repr([b"cd", {}]))
            self.assertEqual(files.pop("/Documents/big")[-4:], b"cdef")
            with patch.object(buttons, "READ", 3):
                calls[:] = [("document_read", {"path": "b/c.txt"}, b"")] * 2
                self.assertIn("Too much to read", press("note", NOTES)[0])
            # Turned off in its settings: asked again before anything is read.
            m.request(self.app, {"op": "setting", "id": shop, "key": "documents", "value": False})
            self.replies[buttons.DOCUMENTS_WHY] = "Don't allow"
            calls[:] = [("document_read", {"path": "gone"}, b"")]
            self.assertIn(modules.REFUSED, press("note", NOTES)[0])
            # On its other device: never a link, and the app there.
            d = self.paired()
            other = devices.Device(shop, "ab" * 8, {"kind": "tv", "name": "Bedroom"})
            state.write_private(other.path("pairing.plist"), d.record().to_xml())
            other.save(name="Bedroom", udid=TV_UDID, host=self.tv.ip, port=0)
            other.save_apps([mine])
            self.replies[buttons.DOCUMENTS_WHY] = "Allow"
            calls[:] = [("documents", {}, b"")]
            self.assertEqual(press("go", NOTES, other.id)[1], "Module disabled.")
            self.assertEqual(press("note", NOTES, other.id)[0], repr([{"names": ["b", "b/c.txt"]}]))
            self.assertEqual(asked["app"]["device"], other.id)

    def test_the_log_hides_their_names(self):
        from baristore import doctor, log
        d = self.paired()
        log.line("test: %s of %s answered" % (d.name, TV_UDID))
        hidden = doctor.public(self.app, "%s and %s" % (d.name, TV_UDID))
        self.assertFalse("Living Room" in hidden or TV_UDID in hidden, hidden)
        self.app.modules.request(self.app, {"op": "remove", "id": MID})
        kept = "\n".join(log.recent())
        self.assertIn("answered", kept)
        self.assertFalse("Living Room" in kept or TV_UDID in kept)

    def test_two_apple_tvs(self):
        other = mock.Device("127.0.0.33", "Bedroom", "00008110-TV2", "AppleTV11,1", "18.2", code="777777").start()
        self.addCleanup(other.stop)
        self.fakes.there[other.udid] = other
        self.replies.update({devices.DEVICES_WHY: "Allow", "Which one?": "Bedroom (127.0.0.33)", "Bedroom": "777777"})
        self.assertEqual(self.run_task(lambda a: devices.pair(a, MID, "tv")), ("Paired with Bedroom.", None))
        self.assertEqual((self.tv.shown, other.shown), (0, 1))

    def test_a_store_app_and_a_link(self):
        """A module's own app, its other build, and an IPA its program names, on another device."""
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        d = self.paired()
        got = []

        def fetch(v):
            got.append((v["url"], v.get("public", False)))
            return ipa("dl-%d.ipa" % len(got))
        self.app.fetch = fetch
        store, shop = "https://example.org/", "org.example.shop"
        m = self.app.modules
        m.commit(m.preview(test_modules.package(Ed25519PrivateKey.generate(), **{
            "id": shop, "name": "Shop", "processor": {}, "settings": {}, "ownAppsOnly": True, "featured": [
                {"name": "Notes", "bundleID": NOTES, "ipa": store + "a.ipa",
                 "builds": [{"label": "Beta", "ipa": store + "b.ipa", "sha256": "a" * 64}]},
                {"name": "TV", "bundleID": "org.demo.tv", "ipa": store + "tv.ipa", "platform": "tv"}],
            "installOptions": [{"id": "beta", "title": "Beta", "changes": {"build": "Beta"}}]}))["token"])
        key = "module:%s:%s" % (shop, NOTES)
        rows = [{"id": shop, "values": {"beta": 1}}]
        review = {"processors": rows, "approval": m.plan(rows, NOTES, key)}
        offer = modules.on_offer()[key]["versions"][0]["offer"]
        go = lambda key, **more: self.run_task(lambda a: devices.install_version(
            a, devices.find(MID, d.id), key, 0, more.pop("offer", None), install.Options(), self.ent.serial, **more))
        self.assertIsNone(go(key, offer=offer)[1])
        self.assertIsNone(go(key, review=review)[1])
        self.assertEqual([u for u, _ in got], [store + "a.ipa", store + "b.ipa"])
        self.assertEqual(go("module:%s:org.demo.tv" % shop)[1], "The IPA is another app: %s." % NOTES)
        self.assertIsNotNone(go(key, review=dict(review, approval={}))[1])

        def job(a):
            return devices.asked_by(a, MID)["device_install"]({"device": d.id, "ipa": store + "c.ipa"}, b"")["message"]
        self.replies["Living Room"] = "Continue"
        self.assertEqual(self.run_task(job), ("Notes is installed on Living Room.", None))
        self.assertEqual(got[-1], (store + "c.ipa", True))

    # -- a module's program -------------------------------------------------------------------

    def test_what_its_program_may_ask(self):
        d = self.paired()
        self.install(d)
        got, gone = {}, "This device is no longer paired."

        def job(a):
            ops = devices.asked_by(a, MID)
            got["devices"] = ops["devices"]({}, b"")
            got["refresh"] = ops["device_refresh"]({"device": d.id}, b"")
            for op, r in (("device_refresh", {"device": "0" * 16}), ("device_refresh", {"device": ["x"]}),
                          ("device_remove", {"device": d.id, "bundleID": "com.apple.TVPhotos"}),
                          ("device_remove", {"device": d.id, "bundleID": NOTES + ".ENTTEAM123"}),
                          ("device_install", {"device": d.id, "ipa": "https://192.168.1.1/a.ipa"}),
                          ("device_install", {"device": d.id, "ipa": "http://example.org/a.ipa"})):
                try:
                    ops[op](r, b"")
                except ValueError as e:
                    got.setdefault("refused", []).append(str(e))
            return "x"
        self.replies["Living Room"] = "Cancel"
        self.assertEqual(self.run_task(job), ("x", None))
        self.assertEqual(len(got["refused"]), 6, got)
        self.assertEqual(got["refused"][:4], [gone, gone, "BariStore did not install this app.", "Cancelled."])
        self.assertEqual(got["devices"]["devices"][0]["name"], "Living Room")
        self.assertNotIn("127.0.0", json.dumps(got["devices"]))
        self.assertIn(NOTES + ".ENTTEAM123", self.tv.installed)

    def test_it_is_not_asked_twice_when_refused(self):
        self.replies[devices.DEVICES_WHY] = "Don't allow"
        said = []

        def job(a):
            ops = devices.asked_by(a, MID)
            for _ in range(3):
                try:
                    ops["devices"]({}, b"")
                except ValueError as e:
                    said.append(str(e))
            return "x"
        self.assertEqual(self.run_task(job), ("x", None))
        self.assertEqual((len(said), len(self.said)), (3, 1))


if __name__ == "__main__":
    unittest.main()
