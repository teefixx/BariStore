"""Code signing: one-pass signatures (sizes, page hashes, special slots, a
CMS OpenSSL verifies), a whole app signed and packed and signed again, the
icon a picture becomes, PKCS#12 with OpenSSL both ways, and DER."""

import hashlib
import io
import os
import plistlib
import struct
import subprocess
import sys
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import helpers  # noqa: E402
from helpers import armv7, blob_at, fat, identity, macho, make_ipa, scratch, watch_macho

from baristore import der
from baristore.sign import bundle, codesign, p12


def info(id, exe, extra=None):
    d = {"CFBundleIdentifier": id, "CFBundleExecutable": exe}
    d.update(extra or {})
    return plistlib.dumps(d)


def assert_pages(test, signed, name):
    """Every page hash of each slice of a signed binary is its bytes'."""
    if signed[:4] == b"\xca\xfe\xba\xbe":
        count = struct.unpack_from(">I", signed, 4)[0]
        slices = []
        for i in range(count):
            off, size = struct.unpack_from(">II", signed, 8 + i * 20 + 8)
            slices.append(signed[off:off + size])
    else:
        slices = [signed]
    for m in slices:
        cd = blob_at(m, 0)
        test.assertIsNotNone(cd, "%s is not signed" % name)
        hashes, pages, limit = (struct.unpack_from(">I", cd, o)[0] for o in (16, 28, 32))
        size = 1 << (12 if codesign.is_arm64_32(m) else 14)
        test.assertEqual((1 << cd[39], pages), (size, (limit + size - 1) // size), name)
        for i in range(pages):
            page = m[i * size:min((i + 1) * size, limit)]
            test.assertEqual(cd[hashes + i * 32:hashes + i * 32 + 32], hashlib.sha256(page).digest(),
                             "%s page %d" % (name, i))


class CodeSign(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.id, cls.key_pem, cls.cert_der = identity()

    def test_signature_in_one_pass(self):
        """One pass gives a signature of the size its load command announces,
        page hashes of the final bytes, and a CMS OpenSSL verifies."""
        target = codesign.Target("com.example.test", {"get-task-allow": True}, b"info", b"resources")
        m = macho(0x48000)
        signed = codesign.sign_macho(m, target, self.id)
        thin = codesign.Thin(signed, len(signed))
        _, dataoff, datasize = thin.signature
        self.assertEqual(dataoff, len(m))
        self.assertEqual(dataoff + datasize, len(signed))
        self.assertEqual(thin.linkedit.fileoff + thin.linkedit.filesize, len(signed))
        cd = blob_at(signed, codesign.SLOT_CODEDIRECTORY)
        hashes, slots, limit = (struct.unpack_from(">I", cd, o)[0] for o in (16, 28, 32))
        self.assertEqual(limit, dataoff)
        assert_pages(self, signed, "binary")
        self.assertEqual(cd[hashes - 32:hashes], hashlib.sha256(b"info").digest())
        self.assertEqual(cd[hashes - 96:hashes - 64], hashlib.sha256(b"resources").digest())
        # Signed again: same size, the old signature replaced.
        again = codesign.sign_macho(signed, target, self.id)
        self.assertEqual(len(again), len(signed))
        wrapper = blob_at(signed, codesign.SLOT_SIGNATURE)
        d = scratch("cms")
        with open(os.path.join(d, "cd"), "wb") as f:
            f.write(cd)
        with open(os.path.join(d, "sig"), "wb") as f:
            f.write(wrapper[8:])
        r = subprocess.run(["openssl", "cms", "-verify", "-binary", "-inform", "DER", "-noverify", "-in",
                            os.path.join(d, "sig"), "-content", os.path.join(d, "cd"), "-out", "/dev/null"],
                           capture_output=True, text=True)
        helpers.rmtree(d)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_fat_with_32_bit_slices(self):
        """Issue #31: WeChat's Frameworks/libsubstrate.dylib (armv7 and arm64)
        was refused as "a 32-bit binary". Its 64-bit slice is signed, the
        32-bit one left out (iOS runs none); one with no 64-bit slice, or a
        thin 32-bit one, is still refused."""
        target = codesign.Target("libsubstrate.dylib")
        arm64 = macho(0x8000)
        signed = codesign.sign_macho(fat(armv7(), arm64, armv7()), target, self.id)
        self.assertEqual(struct.unpack_from(">II", signed, 0), (0xCAFEBABE, 1))
        self.assertEqual(struct.unpack_from(">2I", signed, 8), (0x0100000C, 0))
        assert_pages(self, signed, "libsubstrate.dylib")
        alone = codesign.sign_macho(arm64, target, self.id)
        off, size = struct.unpack_from(">II", signed, 16)
        self.assertEqual(len(signed[off:off + size]), len(alone))
        for refused in (fat(armv7(), armv7()), armv7()):
            with self.assertRaises(codesign.SignError) as e:
                codesign.sign_macho(refused, target, self.id)
            self.assertEqual(str(e.exception), "this IPA contains a 32-bit binary; iOS cannot run it")

    def test_the_watch_s_code(self):
        """Pull request 134: arm64_32, which an Apple Watch Series 4 to 8 or SE runs alone, is signed as the arm64 slice
        beside it, thin too; its 32-bit header, segments and commands stay whole."""
        target, came = codesign.Target("com.a.watch", {"get-task-allow": True}, b"info", b"resources"), watch_macho(0x8000)
        signed = codesign.sign_macho(fat(came, macho(0x8000), armv7()), target, self.id)
        slices = codesign.fat_slices(signed)
        self.assertEqual([s[0] for s in slices], [codesign.CPU_ARM64_32, 0x0100000C])
        assert_pages(self, signed, "W")
        watch = signed[slices[0][2]:slices[0][2] + slices[0][3]]
        for m in (watch, codesign.sign_macho(came, target, self.id), codesign.sign_macho(watch, target, self.id)):
            assert_pages(self, m, "W")
            thin = codesign.Thin(m, len(m))
            _, at, size = thin.signature
            self.assertEqual((at, at + size), (len(came), len(m)))
            self.assertEqual(thin.linkedit.fileoff + thin.linkedit.filesize, len(m))
            self.assertGreaterEqual(thin.linkedit.vmsize, thin.linkedit.filesize)
            self.assertEqual((thin.uuid, thin.loads(), thin.encrypted()), ("AB" * 16, ["/usr/lib/libSystem.B.dylib"], False))
            self.assertEqual(m[0x1000:len(came)], came[0x1000:])
            self.assertEqual(plistlib.loads(codesign.entitlements_in(m[at:])), {"get-task-allow": True})
        self.assertEqual(len(codesign.sign_macho(watch, target, self.id)), len(watch))

    def test_a_signature_left_badly(self):
        """Issue 133: a plugin's library whose signature is not its end (bytes after it, a wrong length, none where the
        command says one is, cut off) is signed; nothing a load command names is lost, and a cut file is refused."""
        target = codesign.Target("WCDuoStyle.dylib")
        good = codesign.sign_macho(macho(0x8000), target, self.id)
        command, at, size = codesign.Thin(good, len(good)).signature
        linkedit = codesign.Thin(good, len(good)).linkedit

        def changed(data, *values):
            data = bytearray(data)
            for offset, kind, value in values:
                struct.pack_into(kind, data, offset, value)
            return bytes(data)
        longer = (linkedit.cmd_offset + 48, "<Q", linkedit.filesize + 16)
        for name, bad in (("bytes after it", good + bytes(16)), ("bytes after it, in __LINKEDIT", changed(good + bytes(16), longer)),
                          ("shorter than it is", changed(good, (command + 12, "<I", size - 8))),
                          ("longer than it is", changed(good, (command + 12, "<I", size + 8))),
                          ("cut off", good[:at + 100]), ("taken off", good[:at])):
            with self.subTest(name):
                self.assertEqual(codesign.sign_macho(bad, target, self.id)[:at], good[:at])
        for bad in (changed(good, (command + 8, "<Q", 0)), changed(good, (command + 8, "<Q", 0)) + bytes(16),
                    macho(0x8000) + bytes(16)):
            signed = codesign.sign_macho(bad, target, self.id)
            assert_pages(self, signed, "empty")
            thin = codesign.Thin(signed, len(signed))
            self.assertEqual(sum(thin.signature[1:]), len(signed))
        # A symbol table behind the old signature stays, and so does what stands before it.
        symbols = macho(0x8000)
        n = codesign._le32(symbols, 20)
        symbols = changed(symbols, (16, "<I", 3), (20, "<I", n + 24), (32 + n, "<I", 2), (36 + n, "<I", 24),
                          (40 + n, "<I", 0x8000), (44 + n, "<I", 4), (48 + n, "<I", 0xBFF0), (52 + n, "<I", 16))
        signed = codesign.sign_macho(symbols, target, self.id)
        self.assertEqual(codesign.Thin(signed, len(signed)).named, 0xC000)
        self.assertEqual(codesign.Thin(signed, len(signed)).signature[1], 0xC000)
        command = codesign.Thin(signed, len(signed)).signature[0]
        early = codesign.sign_macho(changed(signed, (command + 8, "<I", 0x9000)), target, self.id)
        self.assertEqual(early[0x8000:0xC000], signed[0x8000:0xC000])
        assert_pages(self, early, "behind")
        for cut in (symbols[:0xBFF8], signed[:0xBFF8], macho(0x8000)[:0xB000]):
            with self.assertRaisesRegex(codesign.SignError, "ends early"):
                codesign.sign_macho(cut, target, self.id)

    def test_der_entitlements(self):
        ent = {"b": True, "a": "x", "n": 3, "l": ["p", False], "d": {"z": 1}}
        e = codesign.der_entitlements(ent)
        t, rest = der.read(e)
        self.assertEqual((t.tag, len(rest)), (0x70, 0))
        version, body = der.children(t.content)
        self.assertEqual(version.raw, der.integer(1))
        keys = [der.children(kv.content)[0].content.decode() for kv in der.children(body.content)]
        self.assertEqual(keys, sorted(ent))


class Bundles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.id, _, _ = identity()

    def test_signs_and_packs_an_app(self):
        """An app with a framework, loose dylibs (one fat) and a resource,
        signed (thin binaries straight from the archive into the signed IPA),
        a picture made its icon, packed and read back; then the signed IPA
        signed again (its binaries carry a signature to replace)."""
        from PIL import Image
        icons = {"CFBundlePrimaryIcon": {"CFBundleIconName": "AppIcon"}}
        files = [
            ("Payload/A.app/Info.plist", info("com.a", "A", {"CFBundleIcons": icons}), 0o644),
            ("Payload/A.app/A", macho(0x8000), 0o755),
            ("Payload/A.app/res.txt", b"resource" * 5000, 0o644),
            ("Payload/A.app/Frameworks/libx.dylib", macho(0xC000), 0o755),
            ("Payload/A.app/Frameworks/libfat.dylib", fat(macho(0x8000)), 0o755),
            ("Payload/A.app/Frameworks/libsubstrate.dylib", fat(armv7(), macho(0x8000)), 0o755),
            ("Payload/A.app/Frameworks/F.framework/Info.plist", info("com.f", "F"), 0o644),
            ("Payload/A.app/Frameworks/F.framework/F", macho(0x8000), 0o755),
            # An App Store IPA's: not sent to the device (only Payload/ is, as AltStore and SideStore send it).
            ("iTunesMetadata.plist", plistlib.dumps({"itemId": 1, "softwareVersionBundleId": "com.a"}), 0o644),
            ("SwiftSupport/iphoneos/libswiftCore.dylib", macho(0x8000), 0o755),
            ("Symbols/0A.symbols", b"symbols", 0o644),
        ]
        payload = [f for f in files if f[0].startswith("Payload/")]
        d = scratch("ipa")
        src, out_path, twice = (os.path.join(d, n) for n in ("in.ipa", "out.ipa", "twice.ipa"))
        make_ipa(src, files)
        reported = []
        ipa = bundle.Ipa(src, lambda done, total: reported.append(done * 100 // total))
        self.assertEqual(reported[-1], 100)
        self.assertEqual(ipa.left_out, 3)
        main = ipa.main_app()
        pic = io.BytesIO()
        Image.new("RGBA", (600, 400), (200, 30, 30, 255)).save(pic, "PNG")
        bundle.replace_icon(ipa, main, pic.getvalue())
        plan = bundle.Plan(self.id, {"Payload/A.app": bundle.Signing("com.a.T", b"profile",
                                                                     {"application-identifier": "T.com.a.T"})})
        steps = []
        packing = bundle.sign(ipa, plan, out_path, lambda n, t: steps.append((n, t)))
        self.assertEqual(steps[-1], (2, 2))
        size = ipa.write(packing)
        self.assertEqual(size, os.path.getsize(out_path))
        again = bundle.Ipa(out_path)
        bundle.Ipa.write(again, bundle.sign(again, plan, twice))
        for archive in (out_path, twice):
            with zipfile.ZipFile(archive) as z:
                self.assertIsNone(z.testzip())
                self.assertEqual(len(z.namelist()), len(payload) + 7,
                                 "the app's files, the 4 icons, the profile and CodeResources ×2")
                self.assertTrue(all(n.startswith("Payload/") for n in z.namelist()))
                for name in ("Payload/A.app/A", "Payload/A.app/Frameworks/libx.dylib",
                             "Payload/A.app/Frameworks/libfat.dylib", "Payload/A.app/Frameworks/libsubstrate.dylib",
                             "Payload/A.app/Frameworks/F.framework/F"):
                    assert_pages(self, z.read(name), name)
        with zipfile.ZipFile(out_path) as z:
            read = lambda n: z.read(n)
            mode = lambda n: (z.getinfo(n).external_attr >> 16) & 0o777
            self.assertEqual(mode("Payload/A.app/A"), 0o755)
            plist = plistlib.loads(read("Payload/A.app/Info.plist"))
            self.assertEqual(plist["CFBundleIdentifier"], "com.a.T")
            primary = plist["CFBundleIcons"]["CFBundlePrimaryIcon"]
            self.assertNotIn("CFBundleIconName", primary)
            self.assertEqual(primary["CFBundleIconFiles"][0], "BariStoreIcon60x60")
            for name, px in bundle.ICON_FILES:
                self.assertEqual(Image.open(io.BytesIO(read("Payload/A.app/" + name))).size, (px, px))
            res = plistlib.loads(read("Payload/A.app/_CodeSignature/CodeResources"))
            hash2 = lambda n: res["files2"][n]["hash2"]
            self.assertEqual(hash2("res.txt"), hashlib.sha256(b"resource" * 5000).digest())
            for n in ("Frameworks/libx.dylib", "Frameworks/F.framework/F", "BariStoreIcon60x60@3x.png",
                      "Frameworks/F.framework/_CodeSignature/CodeResources"):
                self.assertEqual(hash2(n), hashlib.sha256(read("Payload/A.app/" + n)).digest(), n)
            self.assertEqual(res["files"]["res.txt"], hashlib.sha1(b"resource" * 5000).digest())
            self.assertIsNotNone(blob_at(read("Payload/A.app/A"), codesign.SLOT_SIGNATURE))
            self.assertEqual(read("Payload/A.app/res.txt"), b"resource" * 5000)
        helpers.rmtree(d)

    def test_an_app_with_a_watch_app_and_a_badly_signed_plugin(self):
        """Pull request 134 and issue 133, through the whole signing: arm64_32 kept thin and in a fat binary, a library
        whose signature is not its end signed, then all of it signed again."""
        watch, d = "Payload/A.app/Watch/W.app", scratch("watch")
        target = codesign.Target("x.dylib")
        make_ipa(os.path.join(d, "in.ipa"), [
            ("Payload/A.app/Info.plist", info("com.a", "A"), 0o644), ("Payload/A.app/A", macho(0x8000), 0o755),
            ("Payload/A.app/Frameworks/x.dylib", codesign.sign_macho(macho(0x8000), target, self.id) + bytes(16), 0o755),
            (watch + "/Info.plist", info("com.a.watch", "W", {"WKWatchKitApp": True, "WKCompanionAppBundleIdentifier": "com.a"}), 0o644),
            (watch + "/W", fat(watch_macho(0x8000), macho(0x8000)), 0o755),
            (watch + "/Frameworks/y.dylib", watch_macho(0x8000), 0o755)])
        plan = bundle.Plan(self.id, {n: bundle.Signing(i, b"profile", {"application-identifier": "T." + i})
                                     for n, i in (("Payload/A.app", "com.a.T"), (watch, "com.a.T.watch"))})
        for source, out in (("in.ipa", "out.ipa"), ("out.ipa", "twice.ipa")):
            ipa = bundle.Ipa(os.path.join(d, source))
            ipa.write(bundle.sign(ipa, plan, os.path.join(d, out)))
            with zipfile.ZipFile(os.path.join(d, out)) as z:
                self.assertIsNone(z.testzip())
                w = z.read(watch + "/W")
                slices = codesign.fat_slices(w)
                self.assertEqual([s[0] for s in slices], [codesign.CPU_ARM64_32, 0x0100000C])
                for s in slices:
                    assert_pages(self, w[s[2]:s[2] + s[3]], out)
                assert_pages(self, z.read(watch + "/Frameworks/y.dylib"), out)
                assert_pages(self, z.read("Payload/A.app/Frameworks/x.dylib"), out)

    def test_finder_data_is_left_out(self):
        """Issue 135: iOS took PlugIns/._W.appex for an extension. A file of the app's own that is only named so stays."""
        d, double = scratch("finder"), b"\0\5\x16\7\0\2\0\0Mac OS X        "
        make_ipa(os.path.join(d, "in.ipa"), [
            ("Payload/._A.app", double, 0o644), ("Payload/A.app/Info.plist", info("com.a", "A"), 0o644),
            ("Payload/A.app/A", macho(0x8000), 0o755), ("Payload/A.app/._A", double, 0o644),
            ("Payload/A.app/PlugIns/._W.appex", double, 0o644), ("Payload/A.app/._own", b"text", 0o644),
            ("Payload/A.app/PlugIns/W.appex/Info.plist", info("com.a.w", "W"), 0o644),
            ("Payload/A.app/PlugIns/W.appex/W", macho(0x8000), 0o755)])
        ipa = bundle.Ipa(os.path.join(d, "in.ipa"))
        self.assertEqual((ipa.left_out, [n for n in ipa.order if "._" in n]), (3, ["Payload/A.app/._own"]))
        self.assertEqual([b.dir for b in ipa.bundles()], ["Payload/A.app", "Payload/A.app/PlugIns/W.appex"])

    def test_sinf_paths_of_missing_bundles(self):
        """SC_Info/Manifest.plist keeps only the FairPlay files the IPA has
        (AltStore's and SideStore's removeMissingAppExtensionReferences): an
        extension its maker took out, and one Remove extensions took out."""
        sinf = lambda n: "PlugIns/%s.appex/SC_Info/%s.sinf" % (n, n)
        paths = ["Frameworks/F.framework/SC_Info/F.sinf", sinf("Gone"), sinf("W"), "SC_Info/A.sinf"]
        manifest = plistlib.dumps({"SinfPaths": ["SC_Info/A.sinf"], "SinfReplicationPaths": paths},
                                  fmt=plistlib.FMT_BINARY)
        files = [
            ("Payload/A.app/Info.plist", info("com.a", "A"), 0o644),
            ("Payload/A.app/A", macho(0x8000), 0o755),
            ("Payload/A.app/SC_Info/Manifest.plist", manifest, 0o644),
            ("Payload/A.app/SC_Info/A.sinf", b"sinf", 0o644),
            ("Payload/A.app/Frameworks/F.framework/Info.plist", info("com.f", "F"), 0o644),
            ("Payload/A.app/Frameworks/F.framework/F", macho(0x8000), 0o755),
            ("Payload/A.app/Frameworks/F.framework/SC_Info/F.sinf", b"sinf", 0o644),
            ("Payload/A.app/PlugIns/W.appex/Info.plist", info("com.a.w", "W"), 0o644),
            ("Payload/A.app/PlugIns/W.appex/W", macho(0x8000), 0o755),
            ("Payload/A.app/PlugIns/W.appex/SC_Info/W.sinf", b"sinf", 0o644),
        ]
        d = scratch("sinf")
        src = os.path.join(d, "in.ipa")
        make_ipa(src, files)
        signing = lambda i: bundle.Signing(i + ".T", b"profile", {"application-identifier": "T." + i + ".T"})
        for drop, kept in ((False, [paths[0], paths[2], paths[3]]), (True, [paths[0], paths[3]])):
            ipa = bundle.Ipa(src)
            plan = {"Payload/A.app": signing("com.a")}
            if drop:
                ipa.drop_extensions()
            else:
                plan["Payload/A.app/PlugIns/W.appex"] = signing("com.a.w")
            out = os.path.join(d, "out.ipa")
            ipa.write(bundle.sign(ipa, bundle.Plan(self.id, plan), out))
            with zipfile.ZipFile(out) as z:
                data = z.read("Payload/A.app/SC_Info/Manifest.plist")
                self.assertTrue(data.startswith(b"bplist00"))
                self.assertEqual(plistlib.loads(data), {"SinfPaths": ["SC_Info/A.sinf"], "SinfReplicationPaths": kept})
                res = plistlib.loads(z.read("Payload/A.app/_CodeSignature/CodeResources"))
                self.assertEqual(res["files2"]["SC_Info/Manifest.plist"]["hash2"], hashlib.sha256(data).digest())
        helpers.rmtree(d)

    def sign_files(self, files, new=None, change=lambda z: None):
        """The signed IPA of `files` as a ZipFile; `new`: identifiers by folder."""
        d = scratch("one")
        self.addCleanup(helpers.rmtree, d)
        src, out = os.path.join(d, "in.ipa"), os.path.join(d, "out.ipa")
        make_ipa(src, files)
        change(src)
        ipa = bundle.Ipa(src)
        ipa.write(bundle.sign(ipa, bundle.Plan(self.id, {
            k: bundle.Signing(v, b"profile", {"application-identifier": "T." + v})
            for k, v in (new or {"Payload/A.app": "com.a.T"}).items()}), out))
        z = zipfile.ZipFile(out)
        self.addCleanup(z.close)
        return z

    def test_watch_apps_follow_the_new_identifiers(self):
        """Pull request 93: a watch app names its iPhone app and its extension names the watch app, by the
        identifiers they have now, also in an IPA another tool signed and left with the old ones."""
        app, watch = "Payload/A.app", "Payload/A.app/Watch/W.app"
        ext, widget = watch + "/PlugIns/E.appex", app + "/PlugIns/P.appex"
        new = {app: "com.a.T", watch: "com.a.T.watch", ext: "com.a.T.watch.ext", widget: "com.a.T.widget"}
        for named in ("com.a", "com.older"):
            extra = {app: {}, widget: {"NSExtension": {"NSExtensionAttributes": {"Kind": "x"}}},
                     watch: {"WKWatchKitApp": True, "WKCompanionAppBundleIdentifier": named},
                     ext: {"NSExtension": {"NSExtensionAttributes": {"WKAppBundleIdentifier": named + ".watch"}}}}
            files = []
            for d, more in extra.items():
                files += [(d + "/Info.plist", info(new[d].replace(".T", ""), "X", more), 0o644), (d + "/X", macho(0x8000), 0o755)]
            z = self.sign_files(files, new)
            read = {d: plistlib.loads(z.read(d + "/Info.plist")) for d in extra}
            self.assertEqual({d: p["CFBundleIdentifier"] for d, p in read.items()}, new)
            self.assertEqual(read[watch]["WKCompanionAppBundleIdentifier"], "com.a.T")
            self.assertEqual(read[ext]["NSExtension"]["NSExtensionAttributes"], {"WKAppBundleIdentifier": "com.a.T.watch"})
            self.assertEqual(read[widget]["NSExtension"], extra[widget]["NSExtension"])
            self.assertNotIn("WKCompanionAppBundleIdentifier", read[app])
            sealed = plistlib.loads(z.read(ext + "/_CodeSignature/CodeResources"))
            self.assertEqual(sealed["files"]["Info.plist"], hashlib.sha1(z.read(ext + "/Info.plist")).digest())

    def test_a_watch_app_iOS_would_refuse(self):
        """EeveeSpotify, 1.6.4: Remove extensions left the watch app, whose Siri extension iOS refuses beside an
        app without one."""
        app, watch = "Payload/A.app", "Payload/A.app/Watch/W.app"
        siri = lambda *i: {"NSExtension": {"NSExtensionPointIdentifier": "com.apple.intents-service",
                                           "NSExtensionAttributes": {"IntentsSupported": list(i)}}}
        widget = {"NSExtension": {"NSExtensionPointIdentifier": "com.apple.widgetkit-extension"}}

        def ipa(more):
            files = []
            for i, (d, extra) in enumerate(more.items()):
                files += [(d + "/Info.plist", info("com.a.%d" % i, "X", extra), 0o644), (d + "/X", macho(0x8000), 0o755)]
            d = scratch("watch")
            self.addCleanup(helpers.rmtree, d)
            make_ipa(os.path.join(d, "in.ipa"), files)
            return bundle.Ipa(os.path.join(d, "in.ipa"))
        dirs = lambda i: {b.dir for b in i.bundles()}
        mine, theirs, clock = app + "/PlugIns/S.appex", watch + "/PlugIns/S.appex", watch + "/PlugIns/C.appex"
        full = {app: {}, mine: siri("Play", "Add"), watch: {}, theirs: siri("Play"), clock: widget}
        one = ipa(dict(full, **{app + "/com.apple.WatchPlaceholder/P.app": {}}))
        self.assertEqual(bundle.extension_counts(list(one.files)), (5, 5))
        self.assertEqual(one.drop_extensions(), 10)
        self.assertEqual((dirs(one), set(one.files)), ({app}, {app + "/Info.plist", app + "/X"}))
        self.assertEqual(one.drop_unmatched_watch_siri(), [])
        # Kept, and iOS takes it as it is: a subset, by an extension or the app's own list, or no Siri at all.
        for more in (full, {app: {"INIntentsSupported": ["Play"]}, watch: {}, theirs: siri("Play")},
                     {app: {}, watch: {}, clock: widget}):
            one = ipa(more)
            self.assertEqual((one.drop_unmatched_watch_siri(), dirs(one)), ([], set(more)))
        # The app's Siri extension gone, or without one of the intents: the watch app stays without its own.
        for more in ({k: v for k, v in full.items() if k != mine}, dict(full, **{theirs: siri("Play", "Call")}),
                     dict(full, **{mine: widget, theirs: siri()})):
            one = ipa(more)
            self.assertEqual((one.drop_unmatched_watch_siri(), dirs(one)), ([watch], set(more) - {theirs}))
        one = ipa({app: {}, watch: {"INIntentsSupported": ["Play"], "WKWatchKitApp": True}})
        self.assertEqual(one.drop_unmatched_watch_siri(), [watch])
        kept = next(b for b in one.bundles() if b.dir == watch).info
        self.assertEqual(("INIntentsSupported" in kept, kept["WKWatchKitApp"]), (False, True))

    def test_background_tasks_keep_their_names(self):
        tasks = ["com.a.refresh", "com.a-sync", "my.com.a", "com.a", "other"]
        z = self.sign_files([("Payload/A.app/Info.plist", info("com.a", "A", {"BGTaskSchedulerPermittedIdentifiers": tasks}), 0o644),
                             ("Payload/A.app/A", macho(0x8000), 0o755)])
        self.assertEqual(plistlib.loads(z.read("Payload/A.app/Info.plist"))["BGTaskSchedulerPermittedIdentifiers"],
                         tasks + ["com.a.T.refresh", "com.a.T-sync", "my.com.a.T", "com.a.T"])

    def test_files_that_only_look_like_code(self):
        """A Java class, an object file and a dSYM's are sealed as any other file; no file is left without a mode;
        names in UTF-8 whose flag was left out are read as UTF-8."""
        obj = bytearray(macho(0x8000))
        obj[12:16] = struct.pack("<I", 1)
        odd = {"Main.class": b"\xca\xfe\xba\xbe\0\0\0\x34" + b"j" * 40, "x.o": bytes(obj), "Şarkı.txt": b"song"}

        def unflag(src):
            with open(src, "rb") as f:
                data = bytearray(f.read())
            name = "Payload/A.app/Şarkı.txt".encode()
            for sig, flags, at in ((b"PK\x03\x04", 6, 30), (b"PK\x01\x02", 8, 46)):
                k = data.index(name)
                while data[k - at:k - at + 4] != sig:
                    k = data.index(name, k + 1)
                data[k - at + flags + 1] &= ~8
                if at == 46:
                    data[k - at + 38:k - at + 42] = bytes(4)      # and packed without modes
            with open(src, "wb") as f:
                f.write(data)
        z = self.sign_files([("Payload/A.app/Info.plist", info("com.a", "A"), 0o644), ("Payload/A.app/A", macho(0x8000), 0o755)]
                            + [("Payload/A.app/" + n, d, 0o644) for n, d in odd.items()], change=unflag)
        sealed = plistlib.loads(z.read("Payload/A.app/_CodeSignature/CodeResources"))["files"]
        for n, d in odd.items():
            self.assertEqual(z.read("Payload/A.app/" + n), d, n)
            self.assertEqual(sealed[n], hashlib.sha1(d).digest(), n)
            self.assertEqual(z.getinfo("Payload/A.app/" + n).external_attr >> 16 & 0o777, 0o644, n)

    def test_extensions_never_share_an_identifier(self):
        from baristore import install
        b = lambda d, i: bundle.Bundle(d, bundle.APP, i, "", "", "", {})
        main = b("A.app", "com.new")
        ids = install.identifiers([main, b("A.app/a", "com.old.share.ui"), b("A.app/b", "com.old.action.ui")], main, "com.new.T")
        self.assertEqual(sorted(ids.values()), ["com.new.T", "com.new.T.ui", "com.new.T.ui2"])

    def test_own_keychain_groups(self):
        """The keychain access groups a bundle came signed with join the
        profile's under this team, after them, those the profile allows
        (AltSign's ALTSigner; LiveContainer's 128, issue 36): a thin binary's
        read from the archive, a fat one's in memory."""
        team, wild = "TEAM123456", ["TEAM123456.*", "com.apple.token"]
        shared = ["AAAAA11111.com.kdt.livecontainer.shared"] + [
            "AAAAA11111.com.kdt.livecontainer.shared.%d" % i for i in range(1, 128)]
        came = lambda groups: codesign.sign_macho(macho(0x8000), codesign.Target("x", {"keychain-access-groups": groups}),
                                                 self.id)
        files = [
            ("Payload/L.app/Info.plist", info("com.kdt.livecontainer", "L"), 0o644),
            ("Payload/L.app/L", came(shared + ["com.apple.token", "$(AppIdentifierPrefix)x"]), 0o755),
            ("Payload/L.app/PlugIns/P.appex/Info.plist", info("com.kdt.livecontainer.P", "P"), 0o644),
            ("Payload/L.app/PlugIns/P.appex/P", fat(armv7(), came(shared[:2])), 0o755),
            ("Payload/L.app/PlugIns/S.appex/Info.plist", info("com.kdt.livecontainer.S", "S"), 0o644),
            ("Payload/L.app/PlugIns/S.appex/S", macho(0x8000), 0o755),
        ]
        d = scratch("keychain")
        src, out = os.path.join(d, "in.ipa"), os.path.join(d, "out.ipa")
        make_ipa(src, files)
        signing = lambda i, groups: bundle.Signing(i, b"profile", {
            "application-identifier": "%s.%s" % (team, i), "com.apple.developer.team-identifier": team,
            "keychain-access-groups": groups})
        one = [team + ".com.kdt.livecontainer.shared"]
        plan = {"Payload/L.app": signing("com.kdt.livecontainer", wild),
                "Payload/L.app/PlugIns/P.appex": signing("com.kdt.livecontainer.P", one),
                "Payload/L.app/PlugIns/S.appex": signing("com.kdt.livecontainer.S", wild)}
        ipa = bundle.Ipa(src)
        ipa.write(bundle.sign(ipa, bundle.Plan(self.id, plan), out))
        signed = bundle.Ipa(out)
        with zipfile.ZipFile(out) as z:
            groups = lambda p: signed.signed_entitlements(p, z)["keychain-access-groups"]
            self.assertEqual(groups("Payload/L.app/L"), wild + [team + g[10:] for g in shared])
            self.assertEqual(groups("Payload/L.app/PlugIns/P.appex/P"), one)      # .1 is not the profile's
            self.assertEqual(groups("Payload/L.app/PlugIns/S.appex/S"), wild)
        helpers.rmtree(d)

    def test_peek_counts_and_refusals(self):
        d = scratch("peek")
        path = os.path.join(d, "a.ipa")
        make_ipa(path, [
            ("Payload/A.app/Info.plist", info("com.a", "A", {"CFBundleDisplayName": "Ä", "CFBundleShortVersionString":
                                                               "2.1"}), 0o644),
            ("Payload/A.app/A", macho(0x8000), 0o755),
            ("Payload/A.app/PlugIns/W.appex/Info.plist", info("com.a.w", "W"), 0o644),
            ("Payload/A.app/Watch/X.app/Info.plist", info("com.a.x", "X"), 0o644),
            ("Payload/A.app/Frameworks/F.framework/Info.plist", info("com.f", "F"), 0o644),
        ])
        p = bundle.peek(path)
        self.assertEqual((p.name, p.id, p.version, p.extensions, p.removable), ("Ä", "com.a", "2.1", 2, 2))
        junk = os.path.join(d, "junk.ipa")
        with open(junk, "wb") as f:
            f.write(os.urandom(300000))
        with self.assertRaises(bundle.BundleError) as e:
            bundle.peek(junk)
        self.assertEqual(str(e.exception), "This file is not an IPA.")
        helpers.rmtree(d)


def with_uuid(m):
    """A thin Mach-O from macho() with an LC_UUID added after its load commands."""
    d = bytearray(m)
    ncmds, size = struct.unpack_from("<II", d, 16)
    at = 32 + size
    struct.pack_into("<II", d, at, 0x1B, 24)
    d[at + 8:at + 24] = bytes(range(16))
    struct.pack_into("<II", d, 16, ncmds + 1, size + 24)
    return bytes(d)


def uuid_of(m):
    ncmds = struct.unpack_from("<I", m, 16)[0]
    off = 32
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", m, off)
        if cmd == 0x1B:
            return m[off + 8:off + 24]
        off += size
    return None


class LiveContainerCopies(unittest.TestCase):
    """LiveContainer2 / LiveContainer3 made from LiveContainer as LiveContainer
    makes them (LCUtils.m, archiveIPAWithBundleName)."""

    def test_copy(self):
        ident, _, _ = identity()
        lc = {"CFBundleIdentifier": "com.kdt.livecontainer", "CFBundleExecutable": "LiveContainer",
              "CFBundleName": "LiveContainer", "CFBundleShortVersionString": "3.8.0",
              "CFBundleURLTypes": [{"CFBundleURLName": "com.kdt.livecontainer", "CFBundleURLSchemes": ["livecontainer", "sidestore"]},
                                   {"CFBundleURLSchemes": ["other"]}],
              "UTExportedTypeDeclarations": [{"UTTypeIdentifier": "x"}], "INIntentsSupported": ["a"],
              "NSUserActivityTypes": ["b"], "CFBundleIcons": {"CFBundlePrimaryIcon": {"CFBundleIconName": "AppIcon"}}}
        exe = with_uuid(macho(0x8000))
        src = os.path.join(scratch("lc"), "LiveContainer.ipa")
        make_ipa(src, [("Payload/LiveContainer.app/Info.plist", plistlib.dumps(lc), 0o644),
                       ("Payload/LiveContainer.app/LiveContainer", exe, 0o755),
                       ("Payload/LiveContainer.app/PlugIns/W.appex/Info.plist", info("com.kdt.livecontainer.W", "W"), 0o644),
                       ("Payload/LiveContainer.app/PlugIns/W.appex/W", macho(0x8000), 0o755),
                       ("Payload/LiveContainer.app/Frameworks/SideStore.framework/Info.plist", info("com.SideStore", "SideStore"), 0o644),
                       ("Payload/LiveContainer.app/Frameworks/SideStore.framework/SideStore", macho(0x8000), 0o755),
                       ("Payload/LiveContainer.app/Intents.intentdefinition", b"x", 0o644),
                       ("Payload/LiveContainer.app/Metadata.appintents/extract.actionsdata", b"x", 0o644),
                       ("Payload/LiveContainer.app/AppIconGrey60x60@2x.png", b"png", 0o644)])
        ipa = bundle.Ipa(src)
        bundle.livecontainer_copy(ipa, "LiveContainer2", "TEAM123456")
        main = ipa.main_app()
        i = main.info
        self.assertEqual((main.id, main.name, main.executable), ("com.kdt.LiveContainer2", "LiveContainer2", "LiveContainer2"))
        self.assertEqual(i["CFBundleURLTypes"], [{"CFBundleURLName": "com.kdt.livecontainer", "CFBundleURLSchemes": ["livecontainer2"]}])
        self.assertEqual(i["PrimaryLiveContainerTeamId"], "TEAM123456")
        self.assertEqual(i["CFBundleIcons"]["CFBundlePrimaryIcon"]["CFBundleIconFiles"], ["AppIconGrey60x60"])
        for key in ("UTExportedTypeDeclarations", "INIntentsSupported", "NSUserActivityTypes"):
            self.assertNotIn(key, i)
        self.assertEqual(sorted(ipa.files), ["Payload/LiveContainer.app/AppIconGrey60x60@2x.png",
                                             "Payload/LiveContainer.app/Info.plist",
                                             "Payload/LiveContainer.app/LiveContainer2"])
        changed = ipa.files["Payload/LiveContainer.app/LiveContainer2"].data
        self.assertEqual(len(changed), len(exe))
        self.assertNotEqual(uuid_of(changed), uuid_of(exe))
        self.assertEqual(changed[:16] + changed[uuid_at(exe) + 16:], exe[:16] + exe[uuid_at(exe) + 16:])
        # It signs and packs like any app.
        out = os.path.join(scratch("lc2"), "out.ipa")
        plan = bundle.Plan(ident, {main.dir: bundle.Signing("com.kdt.LiveContainer2.TEAM123456", b"profile",
                                                            {"application-identifier": "TEAM123456.com.kdt.LiveContainer2.TEAM123456"})})
        ipa.write(bundle.sign(ipa, plan, out))
        with zipfile.ZipFile(out) as z:
            self.assertIsNone(z.testzip())
            assert_pages(self, z.read("Payload/LiveContainer.app/LiveContainer2"), "LiveContainer2")
            signed = plistlib.loads(z.read("Payload/LiveContainer.app/Info.plist"))
        self.assertEqual(signed["CFBundleIdentifier"], "com.kdt.LiveContainer2.TEAM123456")
        self.assertEqual(signed["CFBundleURLTypes"][0]["CFBundleURLSchemes"], ["livecontainer2"])

    def test_options_carry_the_copy(self):
        from baristore import install
        o = install.Options.of({"copy": "LiveContainer3"})
        self.assertEqual(o.json()["copy"], "LiveContainer3")
        self.assertEqual(install.Options.of({"copy": "Anything"}).copy, "")
        e = install.Installed(options={"copy": "LiveContainer2"})
        self.assertEqual(e.signing_options().copy, "LiveContainer2")


def uuid_at(m):
    ncmds = struct.unpack_from("<I", m, 16)[0]
    off = 32
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", m, off)
        if cmd == 0x1B:
            return off + 8
        off += size
    return None


class P12(unittest.TestCase):
    def test_openssl_both_ways(self):
        """Ours opens with OpenSSL (its MAC checked: a wrong password is
        refused), and OpenSSL 3's opens here, with its password only."""
        d = scratch("p12")
        key, cert = os.path.join(d, "k.pem"), os.path.join(d, "c.pem")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=Test", "-days",
                        "1", "-keyout", key, "-out", cert], check=True, capture_output=True)
        cert_der = subprocess.run(["openssl", "x509", "-in", cert, "-outform", "DER"], check=True,
                                  capture_output=True).stdout
        from cryptography.hazmat.primitives import serialization
        with open(key, "rb") as f:
            k = serialization.load_pem_private_key(f.read(), None)
        ours = os.path.join(d, "ours.p12")
        with open(ours, "wb") as f:
            f.write(p12.pkcs12(cert_der, k, "A1B2C3D4-MACHINE", "BariStore"))
        r = subprocess.run(["openssl", "pkcs12", "-in", ours, "-passin", "pass:A1B2C3D4-MACHINE", "-nodes"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("friendlyName: BariStore", r.stdout)
        self.assertIn("BEGIN PRIVATE KEY", r.stdout)
        self.assertNotEqual(subprocess.run(["openssl", "pkcs12", "-in", ours, "-passin", "pass:wrong", "-nodes"],
                                           capture_output=True).returncode, 0)
        with open(ours, "rb") as f:
            c, back = p12.open_p12(f.read(), "A1B2C3D4-MACHINE")
        self.assertEqual(c, cert_der)
        self.assertEqual(back.private_numbers(), k.private_numbers())
        theirs = os.path.join(d, "o.p12")
        subprocess.run(["openssl", "pkcs12", "-export", "-inkey", key, "-in", cert, "-passout", "pass:secret",
                        "-out", theirs], check=True, capture_output=True)
        with open(theirs, "rb") as f:
            data = f.read()
        self.assertEqual(p12.open_p12(data, "secret")[0], cert_der)
        with self.assertRaises(p12.P12Error):
            p12.open_p12(data, "wrong")
        with self.assertRaisesRegex(p12.P12Error, "Wrong password"):
            p12.open_p12(data, "wrong")
        with self.assertRaises(p12.P12Error):
            p12.open_p12(b"not a p12", "x")
        # The older encryption, as Keychain Access, OpenSSL 1.x and certificate sellers (Kravasign: 1.3.3 refused
        # it) write it: SHA-1 key derivation, the certificates in RC2, the key in Triple DES; and the other
        # pkcs-12PbeIds, PBES2 with Triple DES, and an empty password.
        for name, password, extra in (("rc2-40", "secret", ["-certpbe", "PBE-SHA1-RC2-40", "-keypbe", "PBE-SHA1-3DES",
                                                             "-macalg", "sha1"]),
                                      ("rc2-128", "secret", ["-certpbe", "PBE-SHA1-RC2-128", "-keypbe", "PBE-SHA1-2DES"]),
                                      ("pbes2-3des", "secret", ["-certpbe", "DES-EDE3-CBC", "-keypbe", "DES-EDE3-CBC"]),
                                      ("empty", "", ["-certpbe", "PBE-SHA1-RC2-40", "-keypbe", "PBE-SHA1-3DES"])):
            out = os.path.join(d, name + ".p12")
            r = subprocess.run(["openssl", "pkcs12", "-export", "-legacy", "-inkey", key, "-in", cert, "-passout",
                                "pass:" + password, "-out", out, *extra], capture_output=True, text=True)
            if r.returncode:
                self.skipTest("this OpenSSL cannot write %s: %s" % (name, r.stderr.strip()[:100]))
            with open(out, "rb") as f:
                data = f.read()
            c, back = p12.open_p12(data, password)
            self.assertEqual(c, cert_der, name)
            self.assertEqual(back.private_numbers(), k.private_numbers(), name)
            with self.assertRaisesRegex(p12.P12Error, "Wrong password", msg=name):
                p12.open_p12(data, "wrong")
        helpers.rmtree(d)

    def test_rc2_vectors(self):
        """RFC 2268's test vectors: (key, effective bits, plaintext, ciphertext)."""
        for key, bits, plain, sealed in (
                ("0000000000000000", 63, "0000000000000000", "ebb773f993278eff"),
                ("ffffffffffffffff", 64, "ffffffffffffffff", "278b27e42e2f0d49"),
                ("3000000000000000", 64, "1000000000000001", "30649edf9be7d2c2"),
                ("88", 64, "0000000000000000", "61a8a244adacccf0"),
                ("88bca90e90875a", 64, "0000000000000000", "6ccf4308974c267f"),
                ("88bca90e90875a7f0f79c384627bafb2", 64, "0000000000000000", "1a807d272bbe5db1"),
                ("88bca90e90875a7f0f79c384627bafb2", 128, "0000000000000000", "2269552ab0f85ca6"),
                ("88bca90e90875a7f0f79c384627bafb216f80a6f85920584c42fceb0be255daf1e", 129, "0000000000000000",
                 "5b78d3a43dfff1f1")):
            got = p12.rc2_decrypt_block(p12._rc2_key(bytes.fromhex(key), bits), bytes.fromhex(sealed))
            self.assertEqual(got.hex(), plain)


class Der(unittest.TestCase):
    def test_encoding_and_apple_root(self):
        self.assertEqual(der.oid("1.2.840.113549.1.1.11"), bytes.fromhex("06092a864886f70d01010b"))
        self.assertEqual(der.length(300), b"\x82\x01\x2c")
        t, rest = der.read(der.tlv(0x04, b"\1" * 300))
        self.assertEqual((len(t.content), len(rest)), (300, 0))
        with open(os.path.join(helpers.ROOT, "baristore", "certs", "AppleRootCA.cer"), "rb") as f:
            i = der.cert_info(f.read())
        self.assertEqual(der.name_value(i.subject, "2.5.4.3"), "Apple Root CA")
        self.assertEqual((i.not_before, i.not_after), (1146001236, 2054670036))
        t, _ = der.read(der.tlv(0x17, b"251121083000Z"))
        self.assertEqual(der.time(t), 1763713800)
        self.assertEqual(der.utc_time(1763713800), der.tlv(0x17, b"251121083000Z"))
        t, _ = der.read(der.tlv(0x18, b"20500101000000Z"))
        self.assertEqual(der.time(t), 2524608000)

    def test_plist_dates(self):
        """A plist date is unix seconds, a naive one in UTC; anything else is 0."""
        import datetime
        self.assertEqual(der.unix(datetime.datetime(2025, 11, 21, 8, 30)), 1763713800)
        self.assertEqual(der.unix(datetime.datetime(2025, 11, 21, 10, 30, tzinfo=datetime.timezone(datetime.timedelta(hours=2)))),
                         1763713800)
        self.assertEqual((der.unix(None), der.unix("2025-11-21")), (0, 0))


if __name__ == "__main__":
    unittest.main()
