"""The device connection on Linux: XPC and JIT, TLS-PSK
against OpenSSL (both suites), and a stand-in for the device's RemotePairing
service: pair-verify with the saved record, createListener, the TLS-PSK
tunnel, CDTunnel, and the first packet of our TCP stack through it (a SYN to
the RSD port). A host the device does not know is NotPaired.

    python3 -I tests/test_device.py"""

import base64
import json
import os
import plistlib
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
import unittest
import uuid
import zipfile
import zlib
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import helpers  # noqa: E402,F401  (a scratch BARISTORE_HOME)
import mock_pairing_device  # noqa: E402
from baristore import app as app_mod, awake, crypto  # noqa: E402
from baristore.device import jit, mounter, rppairing, services, session, tls_psk, watch, xpc  # noqa: E402
from baristore.pairing import flow, identity, tlv8  # noqa: E402


class Xpc(unittest.TestCase):
    """RemoteXPC's messages."""

    def test_roundtrip(self):
        v = {"MessageType": "Handshake", "n": 7, "u": uuid.UUID(bytes=bytes([1]) * 16), "ok": True,
             "list": [xpc.I64(-3), b"\x01\x02\x03"], "empty": {}}
        self.assertEqual(xpc.decode_payload(xpc.encode_payload(v)), v)

    def test_file_transfer_is_encoded_as_idevice_does(self):
        out = xpc.encode_payload(xpc.FileTransfer(2, 0x1234))[8:]
        self.assertEqual(out[:4], struct.pack("<I", 0x1A000))
        self.assertEqual(out[4:12], struct.pack("<Q", 2))
        self.assertEqual(out[12:], xpc.encode_payload({"s": 0x1234})[8:])

    def test_ints(self):
        self.assertEqual(xpc.encode_payload(3)[8:12], struct.pack("<I", 0x4000))
        self.assertEqual(xpc.encode_payload(-1)[8:12], struct.pack("<I", 0x3000))
        self.assertEqual(xpc.encode_payload(True)[8:12], struct.pack("<I", 0x2000))


class Jit(unittest.TestCase):
    """debugserver's replies and the choice of a script."""

    def test_stop_reply_registers(self):
        stop = "T05thread:1a2b;name:main;00:0100000000000000;01:0040000000000000;10:0100000000000000;20:f0debc9a78563412;"
        self.assertEqual(jit.register(stop, "00"), 1)
        self.assertEqual(jit.register(stop, "01"), 0x4000)
        self.assertEqual(jit.register(stop, "10"), 1)
        self.assertEqual(jit.register(stop, "20"), 0x123456789ABCDEF0)
        self.assertEqual(jit.thread_of(stop), "1a2b")
        self.assertEqual(jit.le_hex(0x1234), "3412000000000000")

    def test_txm_as_stikdebug_reads_it(self):
        txm = lambda product, os_version: jit.has_txm({"ProductType": product, "OSVersion": os_version})
        self.assertTrue(txm("iPhone16,2", "27.1"))
        self.assertTrue(txm("iPhone11,2", "27.0"))
        self.assertFalse(txm("iPad8,11", "27.0"))
        self.assertTrue(txm("iPhone14,2", "26.0"))
        self.assertFalse(txm("iPhone13,4", "26.2"))
        self.assertFalse(txm("iPhone14,10", "26.0"), "14,10 reads as 14.1")
        self.assertTrue(txm("iPad14,5", "26.1"))
        self.assertFalse(txm("iPad14,4", "26.1"))
        self.assertFalse(txm("iPhone17,1", "18.6"))
        self.assertFalse(txm("iPhone17,1", ""))

    def test_scripts_follow_stikdebug_and_the_app(self):
        txm = {"ProductType": "iPhone16,2", "OSVersion": "27.0"}
        self.assertEqual(jit.choose("MeloNX", "x.melonx", [], txm), jit.UNIVERSAL_JS)
        self.assertEqual(jit.choose("UTM", "x.utm", [], txm), jit.LEGACY_JS)
        self.assertEqual(jit.choose("ARMSX2 iOS", "x.armsx2", [], txm), jit.LEGACY_JS)
        self.assertEqual(jit.choose("Geode", "x.geode", [], txm), jit.GEODE_JS)
        self.assertEqual(jit.choose("maciOS", "x.macios", [], txm), jit.MACIOS_JS)
        self.assertEqual(jit.choose("Delta", "x.delta", [], txm), jit.DETACH)
        # Names without case and accents; LiveContainer serves the apps inside it.
        self.assertEqual(jit.choose("MeloCafé", "x", [], txm), jit.UNIVERSAL_JS)
        self.assertEqual(jit.choose("henge", "x", [], txm), jit.UNIVERSAL_JS)
        self.assertEqual(jit.choose("LiveContainer", "com.kdt.livecontainer.ABCDE12345", [], txm), jit.UNIVERSAL_JS)
        self.assertEqual(jit.choose("LiveContainer2", "com.kdt.LiveContainer2.ABCDE12345", [], txm), jit.UNIVERSAL_JS)
        # An app StikDebug does not list is served as its code asks.
        self.assertEqual(jit.choose("Provenance", "x.p", ["legacy"], txm), jit.LEGACY_JS)
        self.assertEqual(jit.choose("Other", "x.o", ["legacy", "universal"], txm), jit.UNIVERSAL_JS)
        # Code that was not read (signed by 1.3.2, its IPA gone): universal.js answers either kind.
        self.assertEqual(jit.choose("Delta", "x.delta", [], txm, read=False), jit.UNIVERSAL_JS)
        self.assertEqual(jit.choose("UTM", "x.utm", [], txm, read=False), jit.LEGACY_JS)
        self.assertEqual(jit.choose("Delta", "x.delta", [], {"ProductType": "iPhone12,1", "OSVersion": "18.5"},
                                    read=False), jit.DETACH)
        # Without TXM attach and detach is all; the user's choice wins; not connected yet: as with TXM.
        old = {"ProductType": "iPhone12,1", "OSVersion": "18.5"}
        self.assertEqual(jit.choose("MeloNX", "x.melonx", ["universal"], old), jit.DETACH)
        self.assertEqual(jit.choose("Delta", "x.delta", [], txm, "legacy"), jit.LEGACY_JS)
        self.assertEqual(jit.choose("Delta", "x.delta", [], old, "universal"), jit.UNIVERSAL_JS)
        self.assertEqual(jit.choose("MeloNX", "x.melonx", [], None), jit.UNIVERSAL_JS)
        self.assertEqual(jit.choose("MeloNX", "x.melonx", [], txm, "nonsense"), jit.UNIVERSAL_JS)


class FakeGdb:
    """debugserver as the served app sees it: scripted stops, memory with one
    instruction per stop's pc, and every packet BariStore sent."""

    def __init__(self, stops, code):
        self.stops, self.code, self.sent = list(stops), code, []

    def command(self, packet, timeout=20):
        self.sent.append(packet)
        if packet == "c" or packet.startswith("vCont"):
            return self.stops.pop(0)
        if packet.startswith("m"):
            at, n = (int(x, 16) for x in packet[1:].split(","))
            return self.code[at].to_bytes(4, "little").hex() if at in self.code else "00" * n
        if packet.startswith("_M"):
            return "7000000000"
        return "OK"

    def send_raw(self, data):
        self.sent += [p.split("#")[0] for p in data.decode().split("$") if p]

    def response(self, timeout=20):
        return "OK"


def stop(pc, x0=0, x1=0, x16=0, sig="05", x2=0):
    r = lambda n, v: "%s:%s;" % (n, jit.le_hex(v))
    return "T%sthread:1a;%s%s%s%s%s" % (sig, r("00", x0), r("01", x1), r("02", x2), r("10", x16), r("20", pc))


BRK = lambda imm: 0xD4200000 | (imm << 5)


class Serve(unittest.TestCase):
    def test_universal(self):
        code = {0x100: BRK(0xF00D), 0x200: BRK(0xF00D), 0x300: 0xD503201F, 0x400: BRK(1), 0x500: BRK(0xF00D)}
        gdb = FakeGdb([stop(0x100, 0, 0x8000, 1),          # a region, allocated by debugserver
                       stop(0x200, 0x9000000, 0x4000, 1),  # a region at the app's address
                       stop(0x300, sig="0b"),             # a signal of the app's own
                       stop(0x400),                       # a brk of its own: its SIGTRAP goes back
                       stop(0x500, x16=0)], code)         # detach
        self.assertEqual(jit.serve(gdb, jit.UNIVERSAL_JS), "detached")
        sent = gdb.sent
        self.assertIn("_M8000,rx", sent)
        self.assertIn("M7000000000,1:69", sent)
        self.assertIn("M7000004000,1:69", sent)                   # one byte in each 16 KB page
        self.assertIn("P0=%s;thread:1a;" % jit.le_hex(0x7000000000), sent)
        self.assertIn("M9000000,1:69", sent)
        self.assertIn("vCont;S0b:1a", sent)
        self.assertIn("vCont;S05:1a", sent)
        self.assertNotIn("P20=%s;thread:1a;" % jit.le_hex(0x404), sent)
        self.assertIn("P20=%s;thread:1a;" % jit.le_hex(0x504), sent)

    def test_served_on_its_own_thread(self):
        # JIT's task ends once the app runs: its requests are answered on a thread of its own, on a tunnel of its
        # own, that ends with the app's detach (the silent audio with it).
        closed = []
        conn = type("C", (), {"close": lambda self: closed.append("conn")})()
        own = type("Own", (), {"close": lambda self: closed.append("own")})()
        gdb = FakeGdb([stop(0x100, 0, 0x4000, 1), stop(0x200, x16=0)], {0x100: BRK(0xF00D), 0x200: BRK(0xF00D)})
        t = threading.Thread(target=jit._serve_on, args=(own, conn, "App", lambda: jit._served(gdb, jit.UNIVERSAL_JS)))
        with jit._serving_lock:
            jit._serving.append(t)
        t.start()
        t.join(5)
        self.assertEqual(jit.serving(), [])
        self.assertEqual((gdb.sent[-1], closed), ("D", ["conn", "own"]))
        self.assertEqual(awake._holders, 0, "the silent audio is let go")
        # A tunnel that goes ends the serving quietly, its connections closed.
        broken = FakeGdb([], {})
        jit._serve_on(own, conn, "App", lambda: jit._served(broken, jit.UNIVERSAL_JS))
        self.assertEqual(closed, ["conn", "own", "conn", "own"])

    def test_the_app_quits(self):
        self.assertEqual(jit.serve(FakeGdb(["W00"], {}), jit.UNIVERSAL_JS), "ended")
        # A signal passed back whose reply is the app's end.
        self.assertEqual(jit.serve(FakeGdb([stop(0x300, sig="0b"), "X09"], {0x300: 0xD503201F}),
                                   jit.UNIVERSAL_JS), "ended")

    def test_legacy_one_region(self):
        gdb = FakeGdb([stop(0x100, 0x5000000, 0x4000)], {0x100: BRK(0x69)})
        self.assertEqual(jit.serve(gdb, jit.LEGACY_JS), "detached")
        self.assertIn("M5000000,1:69", gdb.sent)

    def test_a_legacy_app_under_universal(self):
        # LiveContainer is served with universal.js; a legacy app inside asks with brk #0x69 (as legacy.js
        # answers it, then lets go). 1.3.2 sent its SIGTRAP back: the app crashed.
        gdb = FakeGdb([stop(0x100, 0x5000000, 0x8000)], {0x100: BRK(0x69)})
        self.assertEqual(jit.serve(gdb, jit.UNIVERSAL_JS), "detached")
        self.assertIn("M5004000,1:69", gdb.sent)
        self.assertNotIn("vCont;S05:1a", gdb.sent)
        # After a universal request, a legacy one is answered and the app goes on.
        gdb = FakeGdb([stop(0x100, 0, 0x4000, 1), stop(0x200, 0x6000000, 0x4000), stop(0x300, x16=0)],
                      {0x100: BRK(0xF00D), 0x200: BRK(0x69), 0x300: BRK(0xF00D)})
        self.assertEqual(jit.serve(gdb, jit.UNIVERSAL_JS), "detached")
        self.assertIn("M6000000,1:69", gdb.sent)
        self.assertEqual(gdb.stops, [])

    def test_a_universal_app_under_legacy(self):
        # ARMSX2 is legacy.js's in StikDebug's list but asks with brk #0xf00d: answered, not sent back.
        gdb = FakeGdb([stop(0x100, 0, 0x4000, 1), stop(0x200, 0x5000000, 0x4000)],
                      {0x100: BRK(0xF00D), 0x200: BRK(0x69)})
        self.assertEqual(jit.serve(gdb, jit.LEGACY_JS), "detached")
        self.assertIn("_M4000,rx", gdb.sent)
        self.assertNotIn("vCont;S05:1a", gdb.sent)

    def test_macios_three_regions(self):
        code = {0x100: BRK(0x69), 0x200: BRK(0x69), 0x300: BRK(0x69)}
        gdb = FakeGdb([stop(a, 0x5000000 + a * 0x10000, 0x4000) for a in (0x100, 0x200, 0x300)], code)
        self.assertEqual(jit.serve(gdb, jit.MACIOS_JS), "detached")
        self.assertEqual(gdb.stops, [])

    def test_geode_copies_and_lets_go(self):
        code = {0x100: BRK(0x69), 0x200: BRK(0x70), 0x300: BRK(0x68), 0x400: BRK(0x71)}
        gdb = FakeGdb([stop(0x100, 0x5000000, 0), stop(0x200, 0x7000, 0x9000, x2=8), stop(0x300),
                       stop(0x400)], code)
        self.assertEqual(jit.serve(gdb, jit.GEODE_JS), "detached")
        self.assertIn("M500c000,1:69", gdb.sent)                  # 64 KB when Geode gives no size
        self.assertIn("m9000,8", gdb.sent)
        self.assertEqual(gdb.stops, [])
        # Geode's own requests are only Geode's: elsewhere their SIGTRAP goes back.
        gdb = FakeGdb([stop(0x200, 0x7000, 0x9000, x2=8), stop(0x100, 0x5000000, 0x4000)], code)
        self.assertEqual(jit.serve(gdb, jit.LEGACY_JS), "detached")
        self.assertIn("vCont;S05:1a", gdb.sent)
        self.assertNotIn("m9000,8", gdb.sent)


class Scripts(unittest.TestCase):
    """Imported scripts, run in JavaScriptCore as StikDebug runs them (where
    this machine has it: libjavascriptcoregtk)."""

    def setUp(self):
        from baristore.device import jsjit
        if not jsjit.usable():
            self.skipTest("no JavaScriptCore here")
        self.jsjit = jsjit

    def test_stikdebugs_functions(self):
        # As universal.js does: attach, wait for the request, read its registers, make the region, let go.
        source = """
        const le = (h) => BigInt("0x" + h.match(/../g).reverse().join(""));
        log(`attach = ${send_command(`vAttach;${get_pid().toString(16)}`)}`);
        let r = send_command("c");
        let x0 = le(/00:([0-9a-f]{16});/.exec(r)[1]), x1 = le(/01:([0-9a-f]{16});/.exec(r)[1]);
        if (prepare_memory_region(x0, x1) !== "OK") throw "not OK";
        if (hasTXM() !== true || resume_app() !== "OK") throw "wrong answers";
        send_command(`P20=${"0".repeat(16)};thread:1a;`);
        send_command("D");
        """
        gdb = FakeGdb([stop(0x100, 0x7000000000, 0x8000, 1)], {})
        self.assertEqual(self.jsjit.run(gdb, 0x1234, source, "test", True), "detached")
        self.assertEqual(gdb.sent[0], "vAttach;1234")
        self.assertIn("M7000000000,1:69", gdb.sent)
        self.assertIn("M7000004000,1:69", gdb.sent)
        self.assertEqual(gdb.sent[-1], "D", "detached by the script, not again")
        self.assertEqual(gdb.sent.count("D"), 1)

    def test_the_app_ends_and_a_script_that_runs_on(self):
        # The app quits; a script that goes on asking (and catches what it is told) is stopped.
        source = 'while (true) { try { send_command("c"); } catch (e) {} }'
        gdb = FakeGdb(["W00"], {})
        self.assertEqual(self.jsjit.run(gdb, 1, source, "loop", True), "ended")
        self.assertEqual(gdb.sent, ["c"])

    def test_an_error_lets_go(self):
        gdb = FakeGdb([], {})
        self.assertEqual(self.jsjit.run(gdb, 1, "send_command(", "broken", False), "detached")
        self.assertEqual(gdb.sent, ["D"], "an app left attached is let go")


def own_home(test):
    """A home of the test's own, for what it keeps."""
    import tempfile
    old = os.environ.get("BARISTORE_HOME")
    os.environ["BARISTORE_HOME"] = tempfile.mkdtemp(prefix="baristore-test-home-")

    def back():
        if old is None:
            os.environ.pop("BARISTORE_HOME", None)
        else:
            os.environ["BARISTORE_HOME"] = old
    test.addCleanup(back)


class KeptScripts(unittest.TestCase):
    """Options › JIT scripts: imported scripts kept by name."""

    def test_kept_by_name(self):
        from baristore.device import jsjit
        own_home(self)
        sid = jsjit.add("My Emu/../x.js", "log(1)")
        self.assertEqual(sid, "js:x")
        self.assertEqual(jsjit.add("Ünïcode Emu.JS", "log(2)"), "js:Ünïcode Emu")
        self.assertEqual([s["id"] for s in jsjit.listed()], ["js:x", "js:Ünïcode Emu"])
        self.assertEqual(jsjit.source("js:x"), "log(1)")
        self.assertIsNone(jsjit.source("js:../x"))
        self.assertTrue(jit.known("js:x") and jit.known("legacy") and not jit.known("js:y"))
        self.assertEqual(jit.choose("Delta", "x.delta", [], None, "js:x"), "js:x")
        with self.assertRaises(ValueError):
            jsjit.add("empty.js", "  ")
        jsjit.remove("js:x")
        self.assertIsNone(jsjit.source("js:x"))


class FakeAfc:
    """LiveContainer's container as house_arrest serves it: {path: bytes}."""

    def __init__(self, files):
        self.files, self.reads = files, []

    def read_dir(self, path):
        from baristore.device import services
        names = {p[len(path) + 1:].split("/")[0] for p in self.files if p.startswith(path + "/")}
        if not names:
            raise services.ServiceError("AFC error 8")
        return sorted(names)

    def read_file(self, path, most):
        from baristore.device import services
        self.reads.append(path)
        if path not in self.files:
            raise services.ServiceError("AFC error 8")
        return self.files[path]

    def mkdir(self, path):
        self.files.setdefault(path + "/.", b"")

    def write_file(self, path, f, total):
        from baristore.device import services
        if not any(p.startswith(path.rsplit("/", 1)[0] + "/") for p in self.files):
            raise services.ServiceError("AFC error 8")
        self.files[path] = f.read()
        assert len(self.files[path]) == total


def lc_app(folder, info, lc=None, icon=None, own=()):
    import plistlib
    base = "/Documents/Applications/" + folder
    files = {base + "/Info.plist": plistlib.dumps(info)}
    if lc is not None:
        files[base + "/LCAppInfo.plist"] = plistlib.dumps(lc)
    if icon is not None:
        files[base + "/LCAppIconLight.png"] = icon
    for name, data in own:
        files[base + "/" + name] = data
    return files


def png_head(width, cgbi=False):
    """A PNG's start, as far as its size: Apple's "CgBI" variant with `cgbi`."""
    import struct
    from baristore import png
    return png.SIGNATURE + (png.chunk(b"CgBI", b"\x50\x00\x20\x06") if cgbi else b"") \
        + png.chunk(b"IHDR", struct.pack(">IIBBBBB", width, width, 8, 6, 0, 0, 0))


class InLiveContainer(unittest.TestCase):
    """My Apps › In LiveContainer (lcapps.py)."""

    def setUp(self):
        from baristore import lcapps
        own_home(self)
        self.lcapps = lcapps
        self.files = {}
        self.own_icon = png_head(180, cgbi=True)
        self.files.update(lc_app("A1B2.app", {"CFBundleIdentifier": "com.example.emu", "CFBundleName": "Emu",
                                              "CFBundleShortVersionString": "1.2",
                                              "CFBundleIcons": {"CFBundlePrimaryIcon": {"CFBundleIconFiles": ["AppIcon60x60"]}}},
                                 {"isJITNeeded": True, "jitLaunchScriptJs": base64.b64encode(b"log(1)").decode()},
                                 b"\x89PNG emu", [("AppIcon60x60@2x.png", png_head(120)),
                                                  ("AppIcon60x60@3x.png", self.own_icon), ("Default.png", png_head(640))]))
        # As LiveContainer keeps an app whose identifier it changed: its own one is LCOrignalBundleIdentifier.
        self.files.update(lc_app("C3D4.app", {"CFBundleIdentifier": "com.kdt.livecontainer.renamed",
                                              "CFBundleDisplayName": "Reader", "CFBundleVersion": "7"},
                                 {"doUseLCBundleId": True, "LCOrignalBundleIdentifier": "app.reader.Reader"},
                                 b"\x89PNG reader"))
        self.files.update(lc_app("E5F6.app", {"CFBundleIdentifier": "com.example.hidden"}, {"isHidden": True}))
        self.files.update(lc_app("G7H8.app", {"CFBundleIdentifier": "com.example.locked"}, {"isLocked": True}))
        self.files["/Documents/Applications/notes.txt"] = b"x"

    def test_read_as_livecontainer_lists_them(self):
        apps = self.lcapps.read(FakeAfc(self.files))
        self.assertEqual([(a["bundle_id"], a["name"], a["version"], a["jit"], a["lc_script"]) for a in apps],
                         [("com.example.emu", "Emu", "1.2", True, True), ("app.reader.Reader", "Reader", "7", False, False)])
        self.assertTrue(apps[0]["icon"].startswith("lc:com.example.emu.icon.png#"))
        self.assertEqual(self.lcapps.icon(apps[0]["icon"]), self.own_icon, "the app's own widest icon")
        self.assertEqual(self.lcapps.icon(apps[1]["icon"]), b"\x89PNG reader", "none of its own: LiveContainer's")
        self.assertIsNone(self.lcapps.icon("lc:../state.json#0"))
        self.assertEqual(self.lcapps.read(FakeAfc({})), [], "no Applications folder: no apps")

    def test_an_icon_is_read_again_only_for_a_new_version(self):
        before = self.lcapps.read(FakeAfc(self.files))
        own = "/Documents/Applications/A1B2.app/AppIcon60x60@3x.png"
        afc = FakeAfc(self.files)
        self.lcapps.read(afc, before)
        self.assertNotIn(own, afc.reads)
        before[0]["version"] = "1.1"
        afc = FakeAfc(self.files)
        self.lcapps.read(afc, before)
        self.assertIn(own, afc.reads)
        # 1.4.0-alpha.4 kept LiveContainer's own picture under another name: read again.
        before = [dict(a, icon=self.lcapps._keep_icon("x", b"\x89PNG old").replace("x.icon.png", "com.example.emu.png"))
                  for a in self.lcapps.read(FakeAfc(self.files))]
        afc = FakeAfc(self.files)
        self.lcapps.read(afc, before)
        self.assertIn(own, afc.reads)

    def test_found_with_its_script(self):
        found = self.lcapps.find(FakeAfc(self.files), "COM.example.EMU")
        self.assertEqual((found[0]["folder"], found[1]), ("A1B2.app", "log(1)"))
        self.assertEqual(self.lcapps.find(FakeAfc(self.files), "app.reader.Reader")[1], "")
        self.assertIsNone(self.lcapps.find(FakeAfc(self.files), "com.example.hidden"))
        self.assertIsNone(self.lcapps.find(FakeAfc(self.files), "com.example.none"))
        # A folder known from the last read is looked at first; one that no longer holds the app is passed over.
        before = [{"folder": "C3D4.app", "bundle_id": "com.example.emu"}]
        self.assertEqual(self.lcapps.find(FakeAfc(self.files), "com.example.emu", before)[0]["folder"], "A1B2.app")

    def test_a_never_run_app_gets_its_container(self):
        import plistlib
        afc = FakeAfc(self.files)
        self.lcapps.give_container(afc, "A1B2.app", "com.example.emu")
        lc = plistlib.loads(self.files["/Documents/Applications/A1B2.app/LCAppInfo.plist"])
        name = lc["LCDataUUID"]
        self.assertEqual(lc["LCContainers"], [{"folderName": name, "name": name}])
        self.assertTrue(lc["isJITNeeded"], "the rest kept")
        info = plistlib.loads(self.files["/Documents/Data/Application/%s/LCContainerInfo.plist" % name])
        self.assertEqual((info["appIdentifier"], info["name"]), ("com.example.emu", name))
        self.assertIn(info["keychainGroupId"], range(128))
        # One that has its container is left as it is.
        before = dict(self.files)
        self.lcapps.give_container(afc, "A1B2.app", "com.example.emu")
        self.assertEqual(self.files, before)
        # Containers but no default one: the first is the default.
        self.files["/Documents/Applications/C3D4.app/LCAppInfo.plist"] = plistlib.dumps(
            {"LCContainers": [{"folderName": "F1", "name": "Mine"}, {"folderName": "F2", "name": "F2"}]})
        self.lcapps.give_container(afc, "C3D4.app", "app.reader.Reader")
        lc = plistlib.loads(self.files["/Documents/Applications/C3D4.app/LCAppInfo.plist"])
        self.assertEqual((lc["LCDataUUID"], len(lc["LCContainers"])), ("F1", 2))

    def test_kept_and_icons_pruned(self):
        apps = self.lcapps.read(FakeAfc(self.files))
        self.lcapps.save("com.kdt.livecontainer", apps)
        self.assertEqual(self.lcapps.saved()["apps"], apps)
        self.lcapps.save("com.kdt.livecontainer", apps[1:])
        self.assertIsNone(self.lcapps.icon(apps[0]["icon"]), "the icon of an app LiveContainer no longer has goes")

    def test_updates_from_the_sources(self):
        self.assertTrue(self.lcapps.newer("1.10", "1.9") and not self.lcapps.newer("1.2", "1.2.0")
                        and not self.lcapps.newer("nightly", "1.0"))
        apps = self.lcapps.read(FakeAfc(self.files))
        catalog = [{"key": "emu", "bundle_id": "com.example.EMU", "versions": [
            {"version": "2.0b1", "channel": "beta"}, {"version": "1.4", "channel": ""},
            {"version": "1.3", "channel": ""}, {"version": "1.1", "channel": ""}]},
            {"key": "reader", "bundle_id": "app.reader.Reader", "versions": [{"version": "6", "channel": ""}]}]
        d = self.lcapps.with_updates({"apps": apps, "at": 1}, catalog)
        self.assertEqual(d["apps"][0]["update"], {"key": "emu", "version": 1, "to": "1.4"})
        self.assertIsNone(d["apps"][1]["update"])
        self.assertIsNone(self.lcapps.with_updates(None, catalog))


class Requests(unittest.TestCase):
    def test_found_in_code_at_instruction_boundaries(self):
        from baristore.sign import codesign
        found = set()
        codesign.jit_requests(b"\0\xa0\x01\x3e\xd4\0\0\0" + b"\x1f\x20\x03\xd5", found)
        self.assertEqual(found, set(), "not on a 4-byte boundary")
        codesign.jit_requests(b"\x1f\x20\x03\xd5" * 3 + b"\x20\x0d\x20\xd4", found)
        self.assertEqual(found, {"legacy"})
        codesign.jit_requests(b"\0\0\xa0\x01\x3e\xd4\0\0\xa0\x01\x3e\xd4", found)
        self.assertEqual(found, {"legacy", "universal"})
        self.assertEqual(int.from_bytes(codesign.JIT_REQUESTS[0][0], "little"), BRK(0xF00D))
        self.assertEqual(int.from_bytes(codesign.JIT_REQUESTS[1][0], "little"), BRK(0x69))


class DiskImage(unittest.TestCase):
    def test_kept_only_whole(self):
        """The image's files are kept only as the manifest signs them; a damaged one, or one of a newer image than
        the manifest kept, is downloaded again."""
        import hashlib
        from baristore import http, state

        def image(version):
            payloads = {"%s.%d" % (key[-4:], version): b"%s %d" % (key.encode(), version) for key in jit.PAYLOADS}
            return dict(payloads, **{jit.MANIFEST: plistlib.dumps({"BuildIdentities": [{
                "Info": {"Variant": "Developer Disk Image Cryptex"},
                "Manifest": {key: {"Info": {"Path": n.split(".")[0]}, "Digest": hashlib.sha384(d).digest()}
                             for key, (n, d) in zip(jit.PAYLOADS, payloads.items())}}]})})
        served, asked = {}, []

        def serve(version):
            served.clear()
            served.update({n.split(".")[0] if n != jit.MANIFEST else n: d for n, d in image(version).items()})

        class Client:
            def get(self, url, timeout=None):
                name = url.rsplit("/", 1)[1]
                asked.append(name)
                if served[name] is None:
                    raise http.HttpError("the answer broke off")
                return type("R", (), {"ok": True, "read": lambda self: served[name]})()

        def forget():
            state.remove_tree(state.path("ddi"))
        forget()
        self.addCleanup(forget)
        serve(1)
        self.assertFalse(jit.ddi_kept(jit.CRYPTEX))
        payloads = jit.ddi_files(Client(), lambda m: None, jit.CRYPTEX)[1]
        self.assertEqual(payloads, [b"%s 1" % k.encode() for k in jit.PAYLOADS])
        self.assertTrue(jit.ddi_kept(jit.CRYPTEX))
        asked.clear()
        jit.ddi_files(Client(), lambda m: None, jit.CRYPTEX)
        self.assertEqual(asked, [], "downloaded once")
        # One cut short by an older BariStore, while a newer image is out.
        name = [n for n in served if n != jit.MANIFEST][0]
        with open(os.path.join(state.path("ddi"), name), "wb") as f:
            f.write(b"Cry")
        self.assertFalse(jit.ddi_kept(jit.CRYPTEX))
        serve(2)
        self.assertEqual(jit.ddi_files(Client(), lambda m: None, jit.CRYPTEX)[1], [b"%s 2" % k.encode() for k in jit.PAYLOADS])
        self.assertTrue(jit.ddi_kept(jit.CRYPTEX))
        # A manifest cut short is no manifest; files that never match are said so.
        with open(os.path.join(state.path("ddi"), jit.MANIFEST), "wb") as f:
            f.write(served[jit.MANIFEST][:300])
        self.assertFalse(jit.ddi_kept(jit.CRYPTEX))
        served[name] = b"other"
        with self.assertRaisesRegex(jit.JitError, "do not match"):
            state.remove_tree(state.path("ddi"))
            jit.ddi_files(Client(), lambda m: None, jit.CRYPTEX)


class ImageMounter:
    """The device's image mounter and lockdown (a session and each connection to it), as the image before iOS 26.4
    needs them: it closes the connection after a command it refuses."""
    IDENTIFIERS = {"BoardId": 14, "ChipID": 0x8120, "Ap,OSLongVersion": "18.3.0.0.0", "SomethingElse": 1}

    def __init__(self, stored=None):
        self.stored, self.mounted, self.image, self.asked = stored, None, b"", []

    def connect(self, names):
        return self.Conn(self, names[0])

    class Conn:
        def __init__(self, device, name):
            self.device, self.name, self.out, self.waiting, self.signed = device, name, b"", 0, None
            self.put({"Request": "RSDCheckin"}, {"Request": "StartService"})
            self.checked = False

        def put(self, *values):
            for v in values:
                body = plistlib.dumps(v)
                self.out += struct.pack(">I", len(body)) + body

        def read_exact(self, n, timeout=60):
            if len(self.out) < n:
                raise TimeoutError()
            got, self.out = self.out[:n], self.out[n:]
            return got

        def close(self):
            pass

        def write_all(self, data, timeout=120):
            d = self.device
            if self.waiting:
                d.image += data
                self.waiting -= len(data)
                if not self.waiting:
                    self.put({"Status": "Complete"})
                return
            r = plistlib.loads(data[4:])
            if not self.checked:
                self.checked = True
                return
            command = r.get("Command") or r["Request"]
            d.asked.append(command)
            if command == "GetValue":
                self.put({"Value": 0x1122334455667} if r["Key"] == "UniqueChipID" else {"Error": "MissingValue"})
            elif command == "LookupImage":
                self.put({"ImagePresent": bool(d.mounted), "ImageSignature": []})
            elif command == "CopyDevices":
                self.put({"EntryList": [{"DiskImageType": "Personalized"}] if d.mounted else []})
            elif command == "QueryPersonalizationManifest":
                self.put({"ImageSignature": d.stored} if d.stored else {"Error": "MissingManifest"})
            elif command == "QueryPersonalizationIdentifiers":
                self.put({"PersonalizationIdentifiers": d.IDENTIFIERS})
            elif command == "QueryNonce":
                self.put({"PersonalizationNonce": b"nonce" * 6})
            elif command == "ReceiveBytes":
                self.waiting = r["ImageSize"]
                self.put({"Status": "ReceiveBytesAck"})
            elif command == "MountImage":
                if r["ImageSignature"] != b"ticket":
                    self.put({"Error": "InternalError", "DetailedError": "bad ticket"})
                else:
                    d.mounted = r
                    self.put({"Status": "Complete"})


class OldDiskImage(unittest.TestCase):
    """The developer disk image before iOS 26.4 (mounter.py)."""

    def setUp(self):
        import hashlib
        from baristore import state
        self.image, self.trust = os.urandom((1 << 20) + 5), b"trust cache"
        rules = [{"Actions": {"EPRO": True}, "Conditions": {"ApCurrentProductionMode": True, "ApRequiresImage4": True}},
                 {"Actions": {"EPRO": False}, "Conditions": {"ApCurrentProductionMode": False}},
                 {"Actions": {"EPRO": False}, "Conditions": {"ApDemotionPolicyOverride": "Demote"}},
                 {"Actions": {"ESEC": 255}, "Conditions": {"ApRawSecurityMode": True}}]

        def identity_(chip, board, image, trust):
            return {"ApChipID": chip, "ApBoardID": board, "Manifest": {
                "PersonalizedDMG": {"Digest": hashlib.sha384(image).digest(), "Trusted": True, "Name": "DeveloperDiskImage",
                                    "Info": {"Path": "Image.dmg"}},
                "LoadableTrustCache": {"Digest": hashlib.sha384(trust).digest(), "Trusted": True, "Info": {
                    "Path": "Image.dmg.trustcache", "RestoreRequestRules": rules}}}}
        manifest = {"BuildIdentities": [
            identity_("0x8000", "0x04", b"an older image", b"its"), identity_("0x8120", "0x0E", self.image, self.trust),
            {"Info": {"Variant": "iOS Customer Developer Disk Image Cryptex"}, "Manifest": {}}]}
        folder = state.path(mounter.IMAGE.folder)
        os.makedirs(folder, exist_ok=True)
        self.addCleanup(state.remove_tree, folder)
        for name, data in ((jit.MANIFEST, plistlib.dumps(manifest)), ("Image.dmg", self.image),
                           ("Image.dmg.trustcache", self.trust)):
            with open(os.path.join(folder, name), "wb") as f:
                f.write(data)

    def test_which_ios(self):
        for version, old in (("17.4", True), ("18.7.2", True), ("26", True), ("26.3.1", True), ("26.4", False),
                             ("27.2.1", False), ("", False), (None, False), ("?", False)):
            self.assertEqual(mounter.needed(version), old, version)

    def test_what_jit_takes_on_each_ios(self):
        """The image and the way into the app, from iOS 17.4 on: attach and detach wherever there is no TXM, whatever
        the app asks for; TXM came with iOS 26, the cryptex with 26.4."""
        old, new = mounter.IMAGE, jit.CRYPTEX
        for product, version, image, way in (
                ("iPhone12,1", "17.4", old, jit.DETACH), ("iPhone16,1", "17.7.2", old, jit.DETACH),
                ("iPhone17,1", "18.7.3", old, jit.DETACH), ("iPad16,3", "18.6", old, jit.DETACH),
                ("iPhone12,1", "26.0", old, jit.DETACH), ("iPhone16,1", "26.3.1", old, jit.UNIVERSAL_JS),
                ("iPhone12,1", "26.4", new, jit.DETACH), ("iPhone16,1", "26.5", new, jit.UNIVERSAL_JS),
                ("iPhone12,1", "27.0", new, jit.UNIVERSAL_JS)):
            with self.subTest(product=product, version=version):
                a = app_mod.App()
                a.facts = {"ProductType": product, "OSVersion": version}
                self.assertIs(a.disk_image(), image)
                self.assertEqual(jit.choose("MeloNX", "x.melonx", ["universal"], a.facts), way)

    def test_signed_and_mounted(self):
        device, sent = ImageMounter(), []

        class Client:
            def post(self, url, headers, body, timeout):
                sent.append(plistlib.loads(body))
                answer = plistlib.dumps({"ApImg4Ticket": b"ticket"}).decode()
                return type("R", (), {"text": lambda self: "STATUS=0&MESSAGE=SUCCESS&REQUEST_STRING=" + answer})()
        self.assertFalse(mounter.mounted(device))
        self.assertTrue(jit.ddi_kept(mounter.IMAGE))
        _, (image, trust) = jit.ddi_files(None, lambda m: None, mounter.IMAGE)
        self.assertEqual((image, trust), (self.image, self.trust))
        self.assertIsNone(mounter.kept_ticket(device, image))
        ticket = mounter.ticket(Client(), *mounter.signing(device))
        req = sent[0]
        self.assertEqual((req["ApChipID"], req["ApBoardID"], req["ApECID"], req["ApNonce"], req["Ap,OSLongVersion"]),
                         (0x8120, 14, 0x1122334455667, b"nonce" * 6, "18.3.0.0.0"))
        self.assertNotIn("SomethingElse", req)
        # The rules that apply add what they say; the others, and 255, add nothing. Info stays out.
        self.assertEqual({k: v for k, v in req["PersonalizedDMG"].items() if k != "Digest"},
                         {"Trusted": True, "Name": "DeveloperDiskImage", "EPRO": True})
        mounter.mount(device, image, trust, ticket)
        self.assertEqual((device.image, device.mounted["ImageTrustCache"]), (self.image, self.trust))
        self.assertTrue(mounter.mounted(device), "listed without a signature")
        self.assertEqual(mounter.kept_ticket(ImageMounter(b"ticket"), image), b"ticket")

    def test_refused(self):
        with self.assertRaisesRegex(jit.JitError, "bad ticket"):
            mounter.mount(ImageMounter(), self.image, self.trust, b"another")
        for chip in (0x8000, 0x9999):
            with self.assertRaisesRegex(jit.JitError, "does not support this device"):
                mounter.ticket(None, {"BoardId": 4, "ChipID": chip}, 1, b"n")


class PairingFiles(unittest.TestCase):
    """A pairing file made on a computer, the only way below iOS 27."""

    @staticmethod
    def file(**more):
        host = identity.HostIdentity.generate()
        # As idevice writes it: a lower-case identifier, no alt_irk before a device paired.
        return host, plistlib.dumps({"public_key": host.public_key(), "private_key": host.seed,
                                     "identifier": host.identifier.lower(), **more}, fmt=plistlib.FMT_BINARY)

    def test_read(self):
        host, data = self.file()
        self.assertEqual(flow.read_file(data).host.identifier, host.identifier.lower())
        _, both = self.file(HostID="A", HostPrivateKey=b"k")
        flow.read_file(both)        # one file of both kinds, as SideStore keeps them
        with self.assertRaisesRegex(flow.NotAPairingFile, "lockdown pairing file"):
            flow.read_file(plistlib.dumps({"HostID": "A", "HostPrivateKey": b"k", "DeviceCertificate": b"c"}))
        for bad in (b"", b"PK\x03\x04", plistlib.dumps(["a"]), plistlib.dumps({"a": 1}), self.file(alt_irk="x")[1],
                    self.file(public_key=b"0" * 32)[1], self.file(identifier=7)[1], self.file(private_key="x")[1]):
            with self.assertRaisesRegex(flow.NotAPairingFile, "not a pairing file"):
                flow.read_file(bad)

    def test_which_ios(self):
        self.assertEqual([flow.by_file(v) for v in ("17.4", "18.7", "26.5", "27.0", "28", None, "")],
                         [True, True, True, False, False, False, False])

    def test_the_device_takes_it(self):
        host, data = self.file()
        device = MockDevice(host.public_key())
        device.start()
        rppairing.Control.open("127.0.0.1", device.port, flow.read_file(data)).close()
        device.join(10)
        self.assertTrue(device.verified)


class Awake(unittest.TestCase):
    def test_holds_overlap(self):
        # No Objective-C runtime here: nothing plays, but the holds are counted all the same.
        first, second = awake.hold(), awake.hold()
        self.assertEqual(awake._holders, 2)
        first()
        first()
        self.assertEqual(awake._holders, 1)
        second()
        self.assertEqual(awake._holders, 0)


def psk_server_context():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    ctx.set_ciphers("PSK-AES256-CBC-SHA384:PSK-AES128-CBC-SHA")
    return ctx


class TlsPsk(unittest.TestCase):
    @unittest.skipUnless(subprocess.run(["which", "openssl"], capture_output=True).returncode == 0, "no openssl")
    def test_against_openssl_both_suites(self):
        psk = os.urandom(32)
        for cipher in ("PSK-AES256-CBC-SHA384", "PSK-AES128-CBC-SHA"):
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            with subprocess.Popen(["openssl", "s_server", "-accept", "127.0.0.1:%d" % port, "-nocert",
                                   "-psk", psk.hex(), "-cipher", cipher, "-tls1_2", "-quiet", "-naccept", "1"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as server:
                try:
                    for _ in range(50):
                        try:
                            sock = socket.create_connection(("127.0.0.1", port), timeout=5)
                            break
                        except OSError:
                            time.sleep(0.1)
                    with sock:
                        reader, writer = tls_psk.connect(sock, psk)
                        writer.write(b"x" * 40000 + b"\n")
                        got = b""
                        while len(got) < 40001:
                            got += server.stdout.read1(65536)
                        self.assertEqual(got, b"x" * 40000 + b"\n")
                        server.stdin.write(b"hello back\n")
                        server.stdin.flush()
                        self.assertEqual(reader.read(), b"hello back\n")
                finally:
                    server.kill()

    def test_wrong_key_fails(self):
        a, b = socket.socketpair()
        ctx = psk_server_context()
        ctx.set_psk_server_callback(lambda identity: bytes(32))

        def serve():
            try:
                ctx.wrap_socket(b, server_side=True).recv(10)
            except (ssl.SSLError, OSError):
                pass

        threading.Thread(target=serve, daemon=True).start()
        with self.assertRaises(tls_psk.TlsError):
            tls_psk.connect(a, os.urandom(32))
        a.close()
        b.close()


RSD_PORT = 58783


class MockDevice(threading.Thread):
    """The device's RemotePairing service, as far as the tunnel's first packet."""

    def __init__(self, known_host_public):
        super().__init__(daemon=True)
        self.known = known_host_public
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.first_packet = None
        self.verified = False
        self.error = None

    def send(self, sock, message, seq):
        body = json.dumps({"message": message, "originatedBy": "device", "sequenceNumber": seq}).encode()
        sock.sendall(b"RPPairing" + len(body).to_bytes(2, "big") + body)

    def recv(self, sock):
        head = rppairing.read_exact(sock, 11)
        assert head[:9] == b"RPPairing"
        return json.loads(rppairing.read_exact(sock, int.from_bytes(head[9:], "big")))["message"]

    def pairing_data(self, sock, entries, seq):
        self.send(sock, {"plain": {"_0": {"event": {"_0": {"pairingData": {"_0": {
            "data": base64.b64encode(tlv8.encode(entries)).decode(), "kind": "verifyManualPairing"}}}}}}}, seq)

    def run(self):
        try:
            self.serve()
        except Exception as e:      # the test reports it
            self.error = e

    def serve(self):
        conn, _ = self.listener.accept()
        self.listener.close()
        hello = self.recv(conn)["plain"]["_0"]["request"]["_0"]["handshake"]["_0"]
        assert hello["wireProtocolVersion"] == rppairing.WIRE_VERSION and hello["hostOptions"]["attemptPairVerify"]
        self.send(conn, {"plain": {"_0": {"response": {"_1": {"handshake": {"_0": {
            "peerDeviceInfo": {"name": "Mock device"}}}}}}}}, 0)
        m1 = tlv8.decode(base64.b64decode(self.recv(conn)["plain"]["_0"]["event"]["_0"]["pairingData"]["_0"]["data"]))
        private, public = crypto.x25519_pair()
        shared = crypto.x25519_shared(private, m1[tlv8.PUBLIC_KEY])
        self.pairing_data(conn, [(tlv8.STATE, b"\x02"), (tlv8.PUBLIC_KEY, public)], 1)
        m3 = tlv8.decode(base64.b64decode(self.recv(conn)["plain"]["_0"]["event"]["_0"]["pairingData"]["_0"]["data"]))
        key = crypto.hkdf_sha512(shared, b"Pair-Verify-Encrypt-Salt", b"Pair-Verify-Encrypt-Info")
        inner = tlv8.decode(crypto.chacha_open(key, b"\0\0\0\0PV-Msg03", m3[tlv8.ENCRYPTED_DATA]))
        if not mock_pairing_device.ed25519_verify(self.known, inner[tlv8.SIGNATURE],
                                     m1[tlv8.PUBLIC_KEY] + inner[tlv8.IDENTIFIER] + public):
            self.pairing_data(conn, [(tlv8.STATE, b"\x04"), (tlv8.ERROR, b"\x02")], 2)
            self.recv(conn)         # pairVerifyFailed
            conn.close()
            return
        self.verified = True
        self.pairing_data(conn, [(tlv8.STATE, b"\x04")], 2)
        client = crypto.hkdf_sha512(shared, b"\0" * 64, b"ClientEncrypt-main")
        server = crypto.hkdf_sha512(shared, b"\0" * 64, b"ServerEncrypt-main")
        sealed = base64.b64decode(self.recv(conn)["streamEncrypted"]["_0"])
        nonce = bytes(12)
        request = json.loads(crypto.chacha_open(client, nonce, sealed))["request"]["_0"]["createListener"]
        assert base64.b64decode(request["key"]) == shared and request["transportProtocolType"] == "tcp"
        tunnel = socket.create_server(("127.0.0.1", 0))
        answer = {"response": {"_1": {"createListener": {"port": tunnel.getsockname()[1]}}}}
        self.send(conn, {"streamEncrypted": {"_0": base64.b64encode(
            crypto.chacha_seal(server, nonce, json.dumps(answer).encode())).decode()}}, 3)
        raw, _ = tunnel.accept()
        tunnel.close()
        ctx = psk_server_context()
        ctx.set_psk_server_callback(lambda identity: shared)
        tls = ctx.wrap_socket(raw, server_side=True)
        got = b""
        while len(got) < 10 or len(got) < 10 + int.from_bytes(got[8:10], "big"):
            got += tls.recv(4096)
        assert got[:8] == b"CDTunnel"
        asked = json.loads(got[10:10 + int.from_bytes(got[8:10], "big")])
        assert asked["type"] == "clientHandshakeRequest"
        reply = json.dumps({"clientParameters": {"address": "fd00::2", "mtu": 1280}, "serverAddress": "fd00::1",
                            "serverRSDPort": RSD_PORT, "type": "serverHandshakeResponse"}).encode()
        tls.sendall(b"CDTunnel" + len(reply).to_bytes(2, "big") + reply)
        packet = b""
        while len(packet) < 40 or len(packet) < 40 + int.from_bytes(packet[4:6], "big"):
            packet += tls.recv(4096)
        self.first_packet = packet
        time.sleep(0.5)
        tls.close()
        conn.close()


def handshake_server(reply):
    """A listener that answers one handshake per connection with `reply`
    (the message it got, for an echo): its port."""
    listener = socket.create_server(("127.0.0.1", 0))

    def run():
        while True:
            try:
                conn, _ = listener.accept()
            except OSError:
                return
            try:
                head = rppairing.read_exact(conn, 11)
                body = rppairing.read_exact(conn, int.from_bytes(head[9:], "big"))
                conn.sendall(head + body if reply is None else rppairing.frame(reply))
            except (OSError, rppairing.VerifyError):
                pass                 # a connection only opened (the sweep's)
            finally:
                conn.close()

    threading.Thread(target=run, daemon=True).start()
    return listener


DEVICE_REPLY = {"message": {"plain": {"_0": {"response": {"_1": {"handshake": {"_0": {
    "peerDeviceInfo": {"name": "Mock device"}}}}}}}}, "originatedBy": "device", "sequenceNumber": 0}


class Finding(unittest.TestCase):
    """Where the RemotePairing service answers (1.3.2: a socket that read its
    own handshake, come back through LocalDevVPN, was taken for it; a sweep
    that gave up after 90 s and missed it)."""

    def setUp(self):
        real = session.LOOPBACK
        session.LOOPBACK = "127.0.0.1"
        self.addCleanup(lambda: setattr(session, "LOOPBACK", real))

    def test_knock_wants_the_device_answer(self):
        device, echo = handshake_server(DEVICE_REPLY), handshake_server(None)
        self.addCleanup(helpers.stop, device)
        self.addCleanup(helpers.stop, echo)
        self.assertEqual(session.knock("127.0.0.1", device.getsockname()[1], 3), session.ANSWERED)
        self.assertEqual(session.knock("127.0.0.1", echo.getsockname()[1], 3), session.CLOSED)
        closed = socket.create_server(("127.0.0.1", 0))
        port = closed.getsockname()[1]
        closed.close()
        self.assertEqual(session.knock("127.0.0.1", port, 3), session.CLOSED)
        self.assertTrue(rppairing.answers_handshake(DEVICE_REPLY))
        self.assertFalse(rppairing.answers_handshake({"message": {"plain": {"_0": rppairing.handshake()}}}))

    def test_sweep_finds_the_service_among_closed_ports(self):
        device, echo = handshake_server(DEVICE_REPLY), handshake_server(None)
        self.addCleanup(helpers.stop, device)
        self.addCleanup(helpers.stop, echo)
        closed = []
        for _ in range(40):
            c = socket.create_server(("127.0.0.1", 0))
            closed.append(c.getsockname()[1])
            c.close()
        shown = []
        ports = closed[:20] + [echo.getsockname()[1]] + closed[20:] + [device.getsockname()[1]]
        self.assertEqual(session._sweep(ports, lambda pct: None, wait=1.0), device.getsockname()[1])
        self.assertIsNone(session._sweep(closed, shown.append, window=8, rate=100, wait=1.0))
        self.assertTrue(shown and shown == sorted(shown) and shown[-1] == 99)

    def test_sweep_with_nothing_answering_is_no_route(self):
        # A listener whose queue is full drops what comes: as LocalDevVPN off, nothing answers at all.
        full = socket.socket()
        full.bind(("127.0.0.1", 0))
        full.listen(0)
        port = full.getsockname()[1]
        queued = []
        for _ in range(3):
            q = socket.socket()
            q.setblocking(False)
            q.connect_ex(("127.0.0.1", port))
            queued.append(q)
        self.addCleanup(lambda: [x.close() for x in queued + [full]])
        time.sleep(0.2)
        with self.assertRaises(session.NoRoute):
            session._sweep([port], lambda pct: None, wait=0.3)

    def test_off_wifi_only_jit_in_airplane_mode(self):
        # On mobile data the device never answered (1.4.0-alpha.1 tried a
        # refresh there): Wi-Fi is asked first. JIT goes through LocalDevVPN
        # alone in Airplane Mode, where mDNSResponder and the other ports are
        # not searched.
        os.environ.pop("BARISTORE_DEVICE", None)
        knocked, cellular = [], [True]
        real = (session.netinfo.wifi_joined, session.netinfo.cellular_up, session.udp_echo, session.knock,
                session.advertised_ports)
        self.addCleanup(lambda: (setattr(session.netinfo, "wifi_joined", real[0]),
                                 setattr(session.netinfo, "cellular_up", real[1]), setattr(session, "udp_echo", real[2]),
                                 setattr(session, "knock", real[3]), setattr(session, "advertised_ports", real[4]),
                                 session._forget_port()))
        session.netinfo.wifi_joined = lambda: False
        session.netinfo.cellular_up = lambda: cellular[0]
        session.udp_echo = lambda host, data, wait: True
        session.knock = lambda host, port, answer: knocked.append(port) or session.CLOSED
        session.advertised_ports = lambda: self.fail("mDNSResponder asked off Wi-Fi")
        self.assertEqual(session.route(), session.NO_WIFI)
        self.assertEqual(session.route(airplane=True), session.NO_WIFI_JIT)
        cellular[0] = False
        self.assertEqual(session.route(), session.NO_WIFI)
        self.assertIsNone(session.route(airplane=True))
        # Check says Airplane Mode is on: the interfaces are not believed, the loopback VPN still is asked.
        cellular[0] = True
        self.assertIsNone(session.route(airplane=True, force=True))
        session.udp_echo = lambda host, data, wait: False
        saved_tcp, saved_wait = session.tcp_echo, session.VPN_WAIT
        self.addCleanup(lambda: (setattr(session, "tcp_echo", saved_tcp), setattr(session, "VPN_WAIT", saved_wait)))
        session.tcp_echo, session.VPN_WAIT = lambda host, data, wait: False, 0
        self.assertEqual(session.route(airplane=True, force=True), session.NO_VPN)
        session.udp_echo = lambda host, data, wait: True
        cellular[0] = False
        session._save_port(50321)
        with self.assertRaises(session.NoRoute) as e:
            session._Search()._find()
        self.assertEqual((str(e.exception), knocked), (session.OFF_WIFI, [50321, session.PAIRING_PORT]))

    def test_no_loopback_is_logged_once_until_it_answers(self):
        os.environ.pop("BARISTORE_DEVICE", None)
        said, echo = [], [False]
        real = (session.netinfo.wifi_joined, session.udp_echo, session.tcp_echo, session.VPN_WAIT, session.log)
        self.addCleanup(lambda: (setattr(session.netinfo, "wifi_joined", real[0]), setattr(session, "udp_echo", real[1]),
                                 setattr(session, "tcp_echo", real[2]), setattr(session, "VPN_WAIT", real[3]),
                                 setattr(session, "log", real[4]), session._said.clear()))
        session.netinfo.wifi_joined = lambda: True
        session.udp_echo = session.tcp_echo = lambda host, data, wait: echo[0]
        session.VPN_WAIT, session.log = 0, said.append
        session._said.clear()
        for _ in range(3):
            self.assertEqual(session.route(), session.NO_VPN)
        self.assertEqual(len(said), 1)
        echo[0] = True
        self.assertIsNone(session.route())
        echo[0] = False
        self.assertEqual(session.route(), session.NO_VPN)
        self.assertEqual(len(said), 2)

    def test_a_loopback_that_hands_back_tcp_alone(self):
        # sing-box's and mihomo's loopback-address (Karing, Clash Mi) hands back TCP and no datagram: the check asks
        # both at once (1.4.0-alpha.4 asked UDP alone and said "not connected").
        self.assertTrue(session.tcp_echo("127.0.0.1", b"BariStore 1", 1.0))
        self.assertFalse(session.tcp_echo("192.0.2.1", b"BariStore 1", 0.3), "nothing there")
        real = session.LOOPBACK, session.udp_echo, session.tcp_echo
        self.addCleanup(lambda: (setattr(session, "LOOPBACK", real[0]), setattr(session, "udp_echo", real[1]),
                                 setattr(session, "tcp_echo", real[2])))
        session.LOOPBACK = "127.0.0.1"
        session.udp_echo = lambda host, data, wait: False
        self.assertTrue(session.looped(1.0))
        session.tcp_echo = lambda host, data, wait: False
        self.assertFalse(session.looped(0.2))
        session.udp_echo = lambda host, data, wait: True
        self.assertTrue(session.looped(0.2), "every packet reflected, as LocalDevVPN does")

    def test_a_vpn_still_connecting_is_waited_for(self):
        # A Shortcut's Set VPN asks for the connection and goes on (1.4.2): the task asks again for VPN_WAIT seconds.
        os.environ.pop("BARISTORE_DEVICE", None)
        real = session.netinfo.wifi_joined, session.looped, session.VPN_WAIT
        self.addCleanup(lambda: (setattr(session.netinfo, "wifi_joined", real[0]), setattr(session, "looped", real[1]),
                                 setattr(session, "VPN_WAIT", real[2])))
        session.netinfo.wifi_joined = lambda: True
        up = time.monotonic() + 1.0
        session.looped = lambda wait: time.monotonic() >= up
        self.assertIsNone(session.route(), "connected a second later")
        session.looped = lambda wait: False
        session.VPN_WAIT = 0.5
        started = time.monotonic()
        self.assertEqual(session.route(), session.NO_VPN)
        self.assertLess(time.monotonic() - started, 1.5)

    def test_a_vpn_whose_own_address_is_the_loopback_s(self):
        # Issue 184: what is sent to 10.7.0.1 stays in the device, whose ports refuse it. Where the device said its
        # port nothing is searched for; else the search's end says it.
        owns, sweeps = [True], []
        for name, value in (("knock", lambda *a: session.CLOSED), ("advertised_ports", lambda: said),
                            ("_sweep", lambda *a: sweeps.append(1))):
            p = patch.object(session, name, value)
            p.start()
            self.addCleanup(p.stop)
        with patch.object(session.netinfo, "wifi_joined", lambda: True), \
                patch.object(session.netinfo, "owns", lambda addr: owns[0]):
            for own, said, searched, words in ((True, [50001], 0, session.OWN_ADDRESS), (True, [], 1, session.OWN_ADDRESS),
                                               (False, [50001], 1, session.NOT_FOUND)):
                owns[0] = own
                sweeps.clear()
                with self.assertRaises(session.OpenError) as e:
                    session._Search()._find()
                self.assertEqual((str(e.exception), len(sweeps)), (words, searched))
        text = "utun4: flags=8051<UP,POINTOPOINT,RUNNING>\n\tinet %s --> 10.7.0.1 netmask 0xffffffff\n"
        for addr, own in (("10.7.0.1", True), ("10.7.1.1", False)):
            with patch.object(session.netinfo, "run_ifconfig", lambda: (text % addr, "")):
                self.assertEqual(session.netinfo.owns("10.7.0.1"), own)

    def test_a_remote_endpoint(self):
        """Issue 179: another address than the loopback VPN's, which is then not asked; the port given, kept or said by
        mDNS, and no search through another machine's ports."""
        for text, want in ((" 100.64.0.5 ", ("100.64.0.5", None)), ("nas.local:50000", ("nas.local", 50000))):
            self.assertEqual(session.remote_address(text), want)
        for text in ("", "300.1.1.1", "1.2.3", "a b", "host:0", "host:70000", "http://host", "::1", "-a"):
            with self.assertRaises(ValueError):
                session.remote_address(text)
        os.environ.pop("BARISTORE_DEVICE", None)
        device = handshake_server(DEVICE_REPLY)
        self.addCleanup(helpers.stop, device)
        port = device.getsockname()[1]
        closed = socket.create_server(("127.0.0.1", 0))
        refused = closed.getsockname()[1]
        closed.close()
        self.addCleanup(session.state.save_settings, {"endpoint": ""})
        self.addCleanup(session._forget_port)
        use = lambda text: session.state.save_settings({"endpoint": text})
        never = lambda *a, **k: self.fail("asked with a remote endpoint")
        with patch.object(session, "udp_echo", never), patch.object(session, "tcp_echo", never), \
                patch.object(session, "_sweep", never), patch.object(session, "PAIRING_PORT", refused), \
                patch.object(session, "advertised_ports", lambda: [port]), patch.object(session, "VPN_WAIT", 0), \
                patch.object(session.netinfo, "wifi_joined", lambda: True):
            for text in ("127.0.0.1:%d" % port, "localhost"):
                use(text)
                self.assertIsNone(session.route())
                self.assertEqual(session.endpoint(), ("127.0.0.1", port))
            self.assertEqual(session._saved_port(), port)       # mDNS's, kept
            use("127.0.0.1:%d" % refused)
            self.assertIsNone(session.route())                  # a machine is there, the service is not
            with self.assertRaises(session.OpenError) as e:
                session.endpoint()
            self.assertEqual(str(e.exception), session.ENDPOINT_PORT)
            use("no-such-name.invalid")
            self.assertEqual(session.route(), session.NO_ENDPOINT)
            with patch.object(session.netinfo, "wifi_joined", lambda: False), \
                    patch.object(session.netinfo, "cellular_up", lambda: False):
                self.assertEqual(session.route(airplane=True), session.NO_WIFI)

    def test_one_search_for_everyone(self):
        os.environ.pop("BARISTORE_DEVICE", None)
        calls, release = [], threading.Event()

        def find(search):
            calls.append(1)
            search.pct = 42
            release.wait(5)
            return "127.0.0.1", 50123

        real = session._Search._find
        session._Search._find = find
        self.addCleanup(lambda: setattr(session._Search, "_find", real))
        got = []
        waiter = threading.Thread(target=lambda: got.append(session.endpoint()))
        waiter.start()
        for _ in range(100):
            if session.searching() is not None:
                break
            time.sleep(0.02)
        self.assertEqual(session.searching(), 42)
        with self.assertRaises(session.Searching) as e:
            session.endpoint(wait=False)
        self.assertEqual(str(e.exception), "Looking for the device's pairing service (42%).")
        shown = []
        second = threading.Thread(target=lambda: got.append(session.endpoint(shown.append)))
        second.start()
        time.sleep(0.4)
        release.set()
        waiter.join(5)
        second.join(5)
        self.assertEqual(got, [("127.0.0.1", 50123)] * 2)
        self.assertEqual((calls, shown), ([1], [42]))
        self.assertIsNone(session.searching())


class Tunnel(unittest.TestCase):
    def setUp(self):
        self.record = identity.PairingRecord(identity.HostIdentity.generate(), identity.Peer(
            "00008140-MOCK", "11111111-2222-3333-4444-555555555555", "Mock device", "iPhone17,1", bytes(16),
            crypto.ed25519_public(os.urandom(32))))

    def device(self, known):
        d = MockDevice(known)
        d.start()
        os.environ["BARISTORE_DEVICE"] = "127.0.0.1:%d" % d.port
        return d

    def tearDown(self):
        os.environ.pop("BARISTORE_DEVICE", None)

    def test_pair_verify_tunnel_and_the_first_packet(self):
        d = self.device(self.record.host.public_key())
        t = session.Tunnel(self.record, session.endpoint())
        try:
            self.assertEqual(t.rsd_port, RSD_PORT)
            threading.Thread(target=lambda: self.try_connect(t), daemon=True).start()
            for _ in range(100):
                if d.first_packet or d.error:
                    break
                time.sleep(0.05)
            self.assertIsNone(d.error)
            p = d.first_packet
            self.assertEqual(p[0] >> 4, 6)                                       # IPv6
            self.assertEqual(p[6], 6)                                            # TCP
            self.assertEqual(socket.inet_ntop(socket.AF_INET6, p[8:24]), "fd00::2")
            self.assertEqual(socket.inet_ntop(socket.AF_INET6, p[24:40]), "fd00::1")
            self.assertEqual(int.from_bytes(p[42:44], "big"), RSD_PORT)
            self.assertEqual(p[53] & 0x12, 0x02)                                # SYN, no ACK
        finally:
            t.close()

    @staticmethod
    def try_connect(t):
        try:
            t.stack.connect(RSD_PORT)
        except Exception:
            pass

    def test_a_remote_endpoint_that_carries_one_port_alone(self):
        self.device(self.record.host.public_key())
        closed = socket.create_server(("127.0.0.1", 0))
        port = closed.getsockname()[1]
        closed.close()
        with patch.object(rppairing.Control, "create_tcp_listener", lambda c: port), \
                self.assertRaises(session.OpenError) as e:
            session.Session(self.record, session.endpoint(), elsewhere=True)
        self.assertEqual(str(e.exception), session.ENDPOINT_TUNNEL)

    def test_a_host_the_device_does_not_know(self):
        d = self.device(crypto.ed25519_public(os.urandom(32)))
        with self.assertRaises(session.NotPaired):
            session.Tunnel(self.record, session.endpoint())
        d.join(5)
        self.assertFalse(d.verified)
        self.assertIsNone(d.error)


class SocketConn:
    """A socket with TcpConn's methods."""

    def __init__(self, sock):
        self.sock = sock

    def write_all(self, data, timeout=30):
        self.sock.sendall(data)

    def read_exact(self, n, timeout=30):
        out = b""
        while len(out) < n:
            try:
                piece = self.sock.recv(n - len(out))
            except (BrokenPipeError, ConnectionResetError, ssl.SSLEOFError):
                piece = b""
            if not piece:
                raise watch.TcpError("closed")
            out += piece
        return out

    def close(self):
        self.sock.close()


class FakeWatch:
    """A watch behind companion_proxy: lockdown and streaming_zip_conduit, both behind real TLS that takes only the
    host certificate it was paired with."""

    def __init__(self, results):
        self.key, self.results, self.record = crypto.rsa_generate(), results, None
        self.public = watch.pem(b"RSA PUBLIC KEY", crypto.rsa_public_pkcs1(self.key))
        self.pairs, self.received, self.errors, self.open = 0, [], [], set()
        self.model = "Watch7,5"
        self.tunnel = self.stack = self

    def companion(self, _, request):
        port = request["GizmoRemotePortNumber"]
        if request["Command"] == "StopForwardingServicePort":
            self.open.discard(port)
            return {"Command": "ComandSuccess"}
        self.open.add(port)
        return {"CompanionProxyServicePort": port + 1}

    def connect(self, port):
        assert port - 1 in self.open
        ours, theirs = socket.socketpair()
        ours.settimeout(20)
        theirs.settimeout(20)
        threading.Thread(target=self.serve, args=(theirs, port), daemon=True).start()
        return SocketConn(ours)

    def serve(self, sock, port):
        try:
            (self.lockdown if port == watch.LOCKDOWN_PORT + 1 else self.conduit)(sock)
        except watch.TcpError:
            pass
        except Exception as e:
            self.errors.append(e)
        finally:
            sock.close()

    def secure(self, sock):
        folder = helpers.scratch("fake-watch")
        os.makedirs(folder, exist_ok=True)
        mine, root = os.path.join(folder, "device.pem"), os.path.join(folder, "root.pem")
        with open(mine, "wb") as f:
            f.write(watch.pem(b"PRIVATE KEY", crypto.rsa_to_der(self.key)) + self.record["DeviceCertificate"])
        with open(root, "wb") as f:
            f.write(self.record["RootCertificate"])
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(mine)
        context.load_verify_locations(root)
        context.verify_mode = ssl.CERT_REQUIRED
        return services.ServiceConn(SocketConn(context.wrap_socket(sock, server_side=True)))

    def lockdown(self, sock):
        c = services.ServiceConn(SocketConn(sock))
        while True:
            r = c.recv()
            if r["Request"] == "GetValue":
                said = {"DevicePublicKey": self.public, "ProductType": self.model}.get(r["Key"])
                c.send({"Value": said} if said else {"Error": "PasswordProtected"})
            elif r["Request"] == "Pair":
                self.pairs += 1
                self.record = r["PairRecord"]
                c.send({"Error": "PairingDialogResponsePending"} if self.pairs == 1 else {})
            elif r["Request"] == "StartSession":
                if self.record is None or r["HostID"] != self.record["HostID"]:
                    c.send({"Error": "InvalidHostID"})
                else:
                    c.send({"EnableSessionSSL": True, "SessionID": "1"})
                    c = self.secure(sock)
            elif r["Request"] == "StartService":
                c.send({"Port": 5000, "EnableServiceSSL": True})

    def conduit(self, sock):
        c = self.secure(sock)
        c.recv()
        files = {}
        while True:
            if c.conn.read_exact(4) == b"PK\x01\x02":
                break
            head = struct.unpack("<HHHHHIIIHH", c.conn.read_exact(26))
            name = c.conn.read_exact(head[8]).decode()
            c.conn.read_exact(head[9])
            files[name] = c.conn.read_exact(head[7])
            assert zlib.crc32(files[name]) == head[5]
        self.received.append(files)
        c.send({"InstallProgressDict": {"Status": "CreatingStagingDirectory", "PercentComplete": 5}})
        c.send(self.results.pop(0))


class WatchInstall(unittest.TestCase):
    def test_sends_the_watch_app_over_a_pairing_it_keeps(self):
        from unittest.mock import patch
        folder = helpers.scratch("watch-install")
        os.makedirs(folder, exist_ok=True)
        ipa = os.path.join(folder, "a.ipa")
        big = os.urandom(70000)
        with zipfile.ZipFile(ipa, "w") as z:
            for name, data in (("Payload/A.app/Info.plist", b"phone"), ("Payload/A.app/Watch/W.app/W", big),
                               ("Payload/A.app/Watch/W.app/Info.plist", b"watch"),
                               ("Payload/A.app/Watch/W.app/PlugIns/X.appex/X", b"")):
                z.writestr(name, data)
        done = {"Status": "DataComplete"}
        busy = {"InstallProgressDict": {"Error": "E", "ErrorDescription": "IXErrorDomain Code=48"}}
        refused = {"InstallProgressDict": {"Error": "ApplicationVerificationFailed", "ErrorDescription": "why"}}
        fake, said = FakeWatch([busy, done, refused, done]), []
        send = lambda: watch.install(fake, ipa, lambda: said.append("trust"), lambda: said.append("installing"))
        with patch.object(watch, "companion", fake.companion), patch.object(watch.time, "sleep"):
            send()
            self.assertEqual(said, ["trust", "installing"])
            self.assertEqual((fake.pairs, len(fake.received), fake.open), (2, 2, set()))
            got = {k: v for k, v in fake.received[1].items() if k.startswith("Payload/")}
            self.assertEqual(got, {"Payload/W.app/W": big, "Payload/W.app/Info.plist": b"watch",
                                   "Payload/W.app/PlugIns/X.appex/X": b""})
            with self.assertRaisesRegex(services.ServiceError, "ApplicationVerificationFailed: why"):
                send()
            self.assertEqual((fake.pairs, fake.open), (2, set()))       # the kept pairing was used
            fake.record = None                                          # the watch forgot us
            send()
            self.assertEqual(fake.pairs, 3)
            self.assertEqual(said, ["trust", "installing", "installing", "trust", "installing"])
            fake.model = "Watch6,18"        # runs arm64_32 alone, which this app has not: told before it is asked to trust
            with self.assertRaises(watch.TooOld):
                send()
            self.assertEqual((fake.pairs, len(said), fake.open), (3, 5, set()))
            for code in (helpers.watch_macho(0x8000), helpers.fat(helpers.watch_macho(0x8000), helpers.macho(0x8000))):
                with zipfile.ZipFile(ipa, "w") as z:
                    z.writestr("Payload/A.app/Watch/W.app/W", code)
                fake.results.append(done)
                send()
                self.assertEqual(fake.received[-1]["Payload/W.app/W"], code)
            fake.model = "Watch3,4"
            with self.assertRaises(watch.TooOld):
                send()
        self.assertEqual(fake.errors, [])


class InstallResponse(unittest.TestCase):
    def test_lost_reply_checks_the_build_without_reinstalling(self):
        from unittest.mock import Mock, patch
        from baristore import install
        entry = install.Installed(bundle_id="a", ipa_version="1.0", ipa_build="5")
        app = {"CFBundleIdentifier": "a", "CFBundleVersion": "5", "CFBundleShortVersionString": "1.0",
               "ProfileValidated": True, "Path": "/2"}
        for changes, before, came in (({}, [], True), ({"CFBundleVersion": "4"}, [], False),
                                      ({"ProfileValidated": False}, [], False), ({}, [dict(app, Path="/1")], True),
                                      ({}, [app], False), ({"Path": ""}, [dict(app, Path="/1")], False)):
            self.assertIs(install.landed(entry, before, [dict(app, **changes)]), came, (changes, before))
        with patch.object(services, "install", side_effect=services.InstallUnconfirmed()) as send, \
                patch.object(install, "installed", return_value=[]), patch.object(install, "save_installed") as save:
            for confirm in (None, lambda: False, lambda: True):
                if confirm and confirm():
                    install.install_signed(None, os.path.join(helpers.scratch("lost-reply"), "test.ipa"), entry, Mock(), confirm)
                else:
                    with self.assertRaises(services.InstallUnconfirmed):
                        install.install_signed(None, os.path.join(helpers.scratch("lost-reply"), "test.ipa"), entry, Mock(), confirm)
            save.assert_called_once_with([entry])
            self.assertEqual(send.call_count, 3)

    def test_geode_starts_game_in_attached_process(self):
        from unittest.mock import Mock, patch
        own = Mock()
        with patch.object(jit, "launch", return_value=42) as launch, patch.object(jit, "Gdb") as gdb:
            for response in ("", "W00", "OK", "E01"):
                gdb.return_value.command.side_effect = ["OK", response]
                with self.assertRaises(jit.JitError):
                    jit.enable(None, lambda: own, "com.geode.launcher.team", "Geode", Mock(), jit.GEODE_JS)
                launch.assert_called_with(own, "com.geode.launcher.team", True,
                                          ("-selected", "com.robtop.geometryjump.app", "-selectedContainer", "GeometryDash"))
            self.assertEqual(own.close.call_count, 4)
            gdb.return_value.command.side_effect = ["OK", "T05thread:1;"]
            with patch.object(jit.threading, "Thread") as thread, patch.object(jit, "_serving", []):
                jit.enable(None, lambda: own, "com.geode.launcher.team", "Geode", Mock(), jit.GEODE_JS)
                thread.return_value.start.assert_called_once()
                gdb.return_value.command.assert_called_with("vAttach;2a")
                self.assertEqual(own.close.call_count, 4)

    def test_progress_is_measured_and_never_rewinds(self):
        from unittest.mock import patch
        events = []
        def upload(remote, stream, total, callback):
            callback(total // 2, total)
            callback(total, total)
        with patch.object(services.Afc, "open") as afc, patch.object(services.ServiceConn, "open") as conn:
            afc.return_value.write_file.side_effect = upload
            conn.return_value.recv.side_effect = [
                {"PercentComplete": 0}, {"Status": "ExtractingPackage", "PercentComplete": 24},
                {"Status": "VerifyingApplication"}, {"PercentComplete": 2}, {"PercentComplete": "unknown"},
                {"Status": "InstallingApplication", "PercentComplete": 55}, {"PercentComplete": 55},
                {"Status": "RegisteringApplication", "PercentComplete": 89}, {"PercentComplete": 100},
                {"Status": "Complete"}]
            services.install(None, __file__, lambda *args: events.append(args))
        self.assertEqual(events[0][0], "Sending")
        self.assertEqual(events[1:], [("Preparing", None), ("Installing", None), ("Extracting", 24),
                                      ("Verifying", 24), ("Installing", 55), ("Registering", 89),
                                      ("Finishing", None)])

    def test_paired_watches(self):
        from unittest.mock import patch
        with patch.object(services.ServiceConn, "open") as conn:
            conn.return_value.request.side_effect = [{"PairedDevicesArray": ["W-1", "W-2"]}]
            self.assertEqual(services.paired_watches(None), ["W-1", "W-2"])
            conn.return_value.request.side_effect = [{"Error": "NoPairedWatches"}]
            self.assertEqual(services.paired_watches(None), [])
            conn.return_value.request.side_effect = [{"Error": "Denied"}]
            with self.assertRaisesRegex(services.ServiceError, "Denied"):
                services.paired_watches(None)
            self.assertEqual(conn.return_value.close.call_count, 3)

    def test_reset_after_upload(self):
        from unittest.mock import patch
        from baristore.device.tcp import TcpError
        with patch.object(services.Afc, "open"), patch.object(services.ServiceConn, "open") as conn:
            service = conn.return_value
            service.recv.side_effect = TcpError("the device reset the connection")
            progress = []
            with self.assertRaisesRegex(services.ServiceError, "confirm"):
                services.install(None, __file__, lambda *args: progress.append(args))
            service.send.assert_called_once()
            self.assertEqual(progress, [("Installing", None)])

    def test_the_package_stays_while_ios_may_read_it(self):
        """A lost answer leaves it in the staging folder, which used to be emptied under iOS's hands; the next install
        empties it, of what an earlier run left too, and of nothing that is not BariStore's."""
        from unittest.mock import patch
        from baristore.device.tcp import TcpError
        folder = {"baristore-old.ipa", "other.ipa"}
        with patch.object(services.Afc, "open") as afc, patch.object(services.ServiceConn, "open") as conn:
            afc.return_value.read_dir.side_effect = lambda path: sorted(folder)
            afc.return_value.remove.side_effect = lambda path: folder.remove(path.split("/")[-1])
            afc.return_value.write_file.side_effect = lambda path, *rest: folder.add(path.split("/")[-1])
            conn.return_value.recv.side_effect = TcpError("the device reset the connection")
            with self.assertRaises(services.InstallUnconfirmed):
                services.install(None, __file__, lambda *args: None)
            left = folder - {"other.ipa"}
            self.assertEqual(len(left), 1)
            self.assertNotIn("baristore-old.ipa", folder)
            conn.return_value.recv.side_effect = [{"Status": "Complete"}]
            services.install(None, __file__, lambda *args: None)
            self.assertEqual(folder, {"other.ipa"})


if __name__ == "__main__":
    unittest.main()
