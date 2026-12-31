"""Advanced › Add .dylib (libraries.py): which files are taken, that an app never goes out with a library that would
end it as it opens (a dependency nowhere, another system's, a name the app has), where tweaks' names are pointed, and
the signed app through both ways to sign.

    python3 -I tests/test_libraries.py"""

import io
import os
import plistlib
import struct
import sys
import unittest
import zipfile
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import helpers  # noqa: E402
from baristore import app as app_mod, install, libraries, state  # noqa: E402
from baristore.sign import bundle, codesign  # noqa: E402

SYSTEM = "/usr/lib/libSystem.B.dylib"
SUBSTRATE = "/Library/Frameworks/CydiaSubstrate.framework/CydiaSubstrate"


code = helpers.library


def thin(data):
    return codesign.Thin(data[:0x4000], len(data))


class Case(unittest.TestCase):
    def setUp(self):
        os.makedirs(state.home(), exist_ok=True)
        self.dir = helpers.scratch("libraries")
        self.addCleanup(helpers.rmtree, self.dir)

    def ipa(self, files=(), program=None):
        path = os.path.join(self.dir, "a.ipa")
        info = {"CFBundleIdentifier": "com.a", "CFBundleExecutable": "A", "CFBundleShortVersionString": "1.0"}
        helpers.make_ipa(path, [("Payload/A.app/Info.plist", plistlib.dumps(info), 0o644),
                                ("Payload/A.app/A", program or code([SYSTEM], kind=codesign.MH_EXECUTE), 0o755)] + [
                                    ("Payload/A.app/" + n, d, 0o644) for n, d in files])
        return path

    def added(self, libs, files=(), program=None):
        """The app's files with `libs` ({file name: bytes}) in it: {path: bytes}."""
        names = [libraries.save(n, d) for n, d in libs.items()]
        with libraries.in_app(self.ipa(files, program), names) as whole:
            with zipfile.ZipFile(whole) as z:
                out = {n[len("Payload/A.app/"):]: z.read(n) for n in z.namelist()}
        self.assertFalse(os.path.exists(whole))
        return out

    def refused(self, words, libs, files=(), program=None):
        with self.assertRaises(install.InstallError) as e:
            self.added(libs, files, program)
        self.assertEqual(str(e.exception), words)
        self.assertEqual([n for n in os.listdir(state.home()) if n.startswith(("signed", "package-"))], [])


class Files(Case):
    def test_what_is_taken(self):
        for data in (code(), code(platform=None), code(platform=3), helpers.fat(helpers.armv7(), code())):
            kept = libraries.save("My Tweak.dylib", data)
            self.assertEqual(libraries.shown(kept), "My Tweak.dylib")
            with open(libraries.path_of(kept), "rb") as f:
                self.assertEqual(f.read(), data)
        for data in (b"", b"PK\3\4 a deb", b"\xca\xfe\xba\xbe", code()[:3000], code(platform=7), code(platform=1),
                     code(arm64e=True), code(encrypted=True), code(kind=codesign.MH_EXECUTE), helpers.armv7()):
            with self.assertRaisesRegex(ValueError, r"^x\.dylib is not a \.dylib for this device\.$"):
                libraries.save("x.dylib", data)

    def test_names(self):
        for given, kept in (("../../etc/x.dylib", "x.dylib"), ("Çok güzel.dylib", "_ok g_zel.dylib"), ("..", "library.dylib"),
                            ("a" * 300 + ".dylib", "a" * 94 + ".dylib")):
            name = libraries.save(given, code())
            self.assertEqual(libraries.shown(name), kept)
            self.assertEqual(os.path.dirname(libraries.path_of(name)), libraries.folder())
        for name in ("", "../x", "0" * 24 + "-../a.dylib", "0" * 24 + "-gone.dylib"):
            self.assertIsNone(libraries.path_of(name))

    def test_without_any_the_app_is_as_it_was(self):
        path = self.ipa()
        with libraries.in_app(path, []) as whole:
            self.assertEqual(whole, path)

    def test_files_no_app_needs_go(self):
        used, unused = libraries.save("a.dylib", code()), libraries.save("b.dylib", code())
        for n in (used, unused):
            os.utime(libraries.path_of(n), (1, 1))
        e = install.Installed(bundle_id="com.a.T", options=install.Options(libraries=[used]))
        with patch.object(app_mod.install, "installed", lambda: [e]):
            app_mod.prune_files()
        self.assertTrue(libraries.path_of(used))
        self.assertIsNone(libraries.path_of(unused))

    def test_options_keep_them(self):
        o = install.Options(libraries=["a", 5, "b"])
        self.assertEqual(install.Options.of(o.json()).libraries, ["a", "b"])
        self.assertEqual(o.but(copy="").libraries, ["a", "b"])
        self.assertNotIn("libraries", install.Options.of({"libraries": "x"}).json())


class Needs(Case):
    def test_loaded_and_the_rest_as_it_was(self):
        data = {"Assets.car": b"x" * 5000}
        out = self.added({"T.dylib": code([SYSTEM])}, data.items())
        self.assertEqual(thin(out["A"]).loads(), [SYSTEM, "@executable_path/Frameworks/T.dylib"])
        self.assertEqual(out["Frameworks/T.dylib"], code([SYSTEM]))
        self.assertEqual(out["Assets.car"], data["Assets.car"])

    def test_names_are_pointed_to_where_the_file_is(self):
        """A tweak's jailbreak names, another library by the name it was made with, the app's own framework, and the
        hooking library under any of its names; their order, which symbols are bound by, stays."""
        needs = [SYSTEM, "/Library/MobileSubstrate/DynamicLibraries/Other.dylib", SUBSTRATE, "@rpath/Kit.framework/Kit",
                 "@executable_path/Frameworks/libz2.dylib", "@rpath/libswiftCore.dylib"]
        out = self.added({"T.dylib": code(needs), "Other (1).dylib": code(name="@rpath/Other.dylib"),
                          "libellekit.dylib": code(name="/usr/lib/libellekit.dylib")},
                         [("Frameworks/Kit.framework/Kit", code()), ("Frameworks/libz2.dylib", code())])
        self.assertEqual(thin(out["Frameworks/T.dylib"]).loads(), [
            SYSTEM, "@loader_path/Other _1_.dylib", "@loader_path/libellekit.dylib", "@loader_path/Kit.framework/Kit",
            "@loader_path/libz2.dylib", "@rpath/libswiftCore.dylib"])
        self.assertEqual(len(thin(out["A"]).loads()), 4)
        # No version is asked of what was added: a tweak has 0, and dyld ends the app for less than is asked.
        for n in ("A", "Frameworks/T.dylib"):
            head = thin(out[n])
            asked = [struct.unpack_from("<I", head.head, off + 20)[0] for off, cmd, _ in head.commands()
                     if cmd == codesign.LC_LOAD_DYLIB]
            self.assertEqual([v == 0 for v in asked], [name.startswith(("@loader", "@exec")) for name in head.loads()])

    def test_what_is_nowhere_is_said(self):
        for need, name in ((SUBSTRATE, "CydiaSubstrate"), ("/usr/lib/libsubstrate.dylib", "libsubstrate.dylib"),
                           ("@rpath/Gone.dylib", "Gone.dylib"), ("/usr/lib/libhooker.dylib", "libhooker.dylib")):
            self.refused("T.dylib needs %s, which is not in the app. Add it too." % name, {"T.dylib": code([need])})
        # One it does without is left as it is.
        out = self.added({"T.dylib": code([SYSTEM], weak=["@rpath/Gone.dylib"])})
        self.assertEqual(thin(out["Frameworks/T.dylib"]).loads(), [SYSTEM, "@rpath/Gone.dylib"])

    def test_ios_is_asked_for_its_own(self):
        class Dyld:
            _dyld_shared_cache_contains_path = staticmethod(lambda p: p == SYSTEM.encode())
            dlopen_preflight = staticmethod(lambda p: p == b"/usr/lib/libalias.dylib")

        class Function:
            def __init__(self, f):
                self.f = f

            def __call__(self, p):
                return self.f(p)
        dyld = type("D", (), {n: Function(getattr(Dyld, n)) for n in (
            "_dyld_shared_cache_contains_path", "dlopen_preflight")})()
        with patch.object(libraries.ctypes, "CDLL", lambda name: dyld):
            self.added({"T.dylib": code([SYSTEM, "/usr/lib/libalias.dylib"])})
            self.refused("T.dylib needs librocketbootstrap.dylib, which is not in the app. Add it too.",
                         {"T.dylib": code([SYSTEM, "/usr/lib/librocketbootstrap.dylib"])})

    def test_a_name_the_app_has_and_another_system(self):
        self.refused("t.dylib is already in the app.", {"t.dylib": code()}, [("Frameworks/T.dylib", code())])
        self.refused("T.dylib is not a .dylib for this device.", {"T.dylib": code(platform=3)})
        self.added({"T.dylib": code(platform=3)}, program=code(platform=3, kind=codesign.MH_EXECUTE))

    def test_no_room_and_gone(self):
        full = bytearray(code(kind=codesign.MH_EXECUTE))
        full[0x400] = 1     # something where the new command would go
        size = struct.unpack_from("<I", full, 20)[0]
        full[32 + size + 8] = 1
        self.refused("T.dylib cannot be added to this app.", {"T.dylib": code()}, program=bytes(full))
        with self.assertRaisesRegex(install.InstallError, "is gone: add it again"):
            with libraries.in_app(self.ipa(), ["0" * 24 + "-x.dylib"]):
                self.fail("not reached")

    def test_every_slice_and_a_signature_that_was_there(self):
        ident = helpers.identity()[0]
        signed = codesign.sign_macho(code([SUBSTRATE]), codesign.Target("x"), ident)
        out = self.added({"T.dylib": helpers.fat(signed, signed), "CydiaSubstrate": code()})["Frameworks/T.dylib"]
        parts = codesign.slices(io.BytesIO(out), len(out))
        self.assertEqual(len(parts), 2)
        for at, size in parts:
            self.assertEqual(thin(out[at:at + size]).loads(), ["@loader_path/CydiaSubstrate"])


class Signed(Case):
    def test_signed_with_the_app(self):
        """The library is sealed in the app, signed by the same team, and what came out verifies."""
        ident = helpers.identity()[0]
        name = libraries.save("T.dylib", code([SYSTEM]))
        with libraries.in_app(self.ipa(), [name]) as whole:
            ipa = bundle.Ipa(whole)
            app = ipa.main_app()
            plan = bundle.Plan(ident, {app.dir: bundle.Signing("com.a.T", b"profile", {})})
            out = os.path.join(self.dir, "signed.ipa")
            ipa.write(bundle.sign(ipa, plan, out))
        with zipfile.ZipFile(out) as z:
            lib, main = z.read("Payload/A.app/Frameworks/T.dylib"), z.read("Payload/A.app/A")
            seal = plistlib.loads(z.read("Payload/A.app/_CodeSignature/CodeResources"))
        self.assertIn("Frameworks/T.dylib", seal["files2"])
        self.assertTrue(thin(lib).signature)
        self.assertEqual(thin(main).loads()[-1], "@executable_path/Frameworks/T.dylib")

    def test_both_ways_to_sign_take_them(self):
        """An Apple ID's signing and a certificate's get the app with the library; the IPA kept for later is the one
        without it, so an update or a new signature adds it anew."""
        path, name = self.ipa(), libraries.save("T.dylib", code([SYSTEM]))
        for ent in (None, type("Ent", (), {"entitlements": {}})()):
            seen = []

            def sign(*args):
                whole = next(a for a in args if isinstance(a, str) and a.endswith(".ipa"))
                with zipfile.ZipFile(whole) as z:
                    seen.append("Payload/A.app/Frameworks/T.dylib" in z.namelist())
                return install.Prepared("", 1, "com.a.T", 0, "1.0", {}, False, "", "", [])
            job = type("Job", (), {"enterprise": ent, "other": None, "vpn": False, "shared": [None], "udid": "U", "session": None,
                                   "apple": (None, None), "team": app_mod.portal_mod.Team("T", "T", "", True),
                                   "device_name": "", "device_ids": lambda self, apps: []})()
            entry = install.Installed(original_id="com.a", name="A", ipa_path=path)
            with patch.object(app_mod.install, "prepare_and_sign", sign), \
                    patch.object(app_mod.enterprise, "prepare_and_sign", sign):
                ready = app_mod.App()._prepare(job, path, install.Options(libraries=[name]), install.Reuse(), entry, True)
            self.assertEqual(seen, [True])
            self.assertEqual((ready.entry.ipa_path, ready.entry.options.libraries), (path, [name]))
        with zipfile.ZipFile(path) as z:
            self.assertEqual(len(z.namelist()), 2)


if __name__ == "__main__":
    unittest.main()
