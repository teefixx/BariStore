"""A module's program at work (programs.py) and what it may change of an app (package.py), with this file as the page:
the numbered requests, an answer lost on the way, the page loaded again, a program that stops, hangs or is cancelled,
two modules at one file, the rules of the app's files, and the examples of docs/modules.

    python3 -I tests/test_programs.py"""

import base64
import glob
import json
import os
import plistlib
import struct
import sys
import threading
import time
import unittest
import zipfile
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import helpers  # noqa: E402
import test_modules  # noqa: E402
from baristore import app as app_mod, install, modules, package, programs, state  # noqa: E402
from baristore.sign import bundle, codesign  # noqa: E402

NOTES = "org.demo.notes"
WASM = base64.b64encode(b"\0asm\1\0\0\0" + b"\x05\x04\x01\x01\x01\x01").decode()
EXAMPLES = os.path.join(helpers.ROOT, "docs", "modules", "examples")


def library(size=0x5000):
    d = bytearray(helpers.macho(size))
    struct.pack_into("<I", d, 12, codesign.MH_DYLIB)
    return bytes(d)


def ipa(extra=(), **info):
    path = os.path.join(helpers.scratch("program"), "a.ipa")
    root = "Payload/A.app/"
    helpers.make_ipa(path, [
        (root + "Info.plist", plistlib.dumps({"CFBundleIdentifier": NOTES, "CFBundleExecutable": "A", "CFBundleName": "A",
                                              "CFBundleVersion": "1", **info}), 0o644),
        (root + "A", helpers.macho(0x8000), 0o755), (root + "Theme.json", b"old", 0o644),
        *((root + n, d, 0o644) for n, d in extra)])
    return path


class Page(threading.Thread):
    """The page's worker: `work(ask)` is the program. `ask(request, data)` is the answer, or raises Refused."""

    class Refused(Exception):
        pass

    class Over(Exception):
        """The run is over: the worker ends itself."""

    def __init__(self, app, work, lose=0):
        super().__init__(daemon=True)
        self.app, self.work, self.lose = app, work, lose
        self.worker, self.n, self.sent = os.urandom(4).hex(), 0, 0
        self.gone = self.over = False
        self.start()

    def ask(self, request, data=b""):
        self.n += 1
        while True:
            self.sent += 1
            answer = self.at.ask(self.worker, dict(request, n=self.n), data)
            if self.gone:
                raise SystemExit
            if self.lose and self.sent % self.lose == 0:
                continue                    # the answer never came: the same request again
            if answer is None:
                request, data = {"op": "wait"}, b""
                continue
            if answer[0] is None:
                raise Page.Over
            if not answer[0]:
                raise Page.Refused(answer[1].decode())
            return json.loads(answer[1] or b"null") if answer[1][:1] in (b"{", b"") else answer[1]

    def run(self):
        while self.app.program is None:
            time.sleep(0.01)
        self.at = self.app.program
        try:
            start = self.ask({"op": "start"})
            size = int.from_bytes(start[:4], "little")
            self.given, self.code = json.loads(start[4:4 + size]), start[4 + size:]
            self.ask({"op": "finish", "output": self.work(self.ask)})
        except Page.Over:
            self.over = True
        except Page.Refused as e:
            try:
                self.ask({"op": "finish", "error": str(e)})
            except Page.Over:
                self.over = True


class Programs(unittest.TestCase):
    def setUp(self):
        home = patch.dict(os.environ, BARISTORE_HOME=helpers.scratch("home"))
        home.start()
        self.addCleanup(home.stop)
        self.app = app_mod.App()
        # Cancel is heard by the task's thread, which this one stands for.
        me = threading.current_thread()
        self.addCleanup(setattr, me, "name", me.name)
        me.name = "task"
        self.asked = []
        self.app.ask = lambda kind, title, message, options=(): self.asked.append(message) or options[0]
        self.stages = []
        self.app.progress = lambda text, percent=None: self.stages.append((text, percent))

    def add(self, mid="org.example.one", **more):
        m = self.app.modules
        m.commit(m.preview(test_modules.package(**{
            "id": mid, "name": mid.split(".")[-1], "processor": {}, "settings": {}, "wasm": WASM, "targets": [NOTES],
            "runtime": {"abi": "json-1", "access": ["ipa"], "outputs": ["rename"]},
            "installOptions": [{"id": "on", "title": "On", "changes": {}}], **more}))["token"])
        return {"id": mid, "values": {"on": 1}}

    def make(self, rows, path=None):
        """The approved plan of `rows` made: (the IPA, its options)."""
        plan = self.app.modules.plan(rows, NOTES)
        return modules.process(self.app, plan, path or ipa(), install.Options())

    @staticmethod
    def raw(path):
        with open(path, "rb") as f:
            return f.read()

    def files(self, path):
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip())
            return {n[len("Payload/A.app/"):]: z.read(n) for n in z.namelist()}

    def none_left(self):
        self.assertEqual([n for n in os.listdir(state.home()) if n.startswith("package-")], [])
        self.assertIsNone(self.app.i["program"])
        folder = state.path("ipas")
        self.assertEqual(os.listdir(folder) if os.path.isdir(folder) else [], [])

    def test_the_ordinary_way(self):
        row = self.add()

        def work(ask):
            self.assertEqual(ask({"op": "info"})["CFBundleIdentifier"], NOTES)
            self.assertIn({"path": "Theme.json", "size": 3}, ask({"op": "files"})["files"])
            self.assertEqual(ask({"op": "read", "path": "theme.JSON"}), b"old")
            ask({"op": "stage", "text": "Half", "percent": 50})
            self.assertEqual(ask({"op": "ask", "text": "Which?", "options": ["One", "Two"]}), {"index": 0})
            ask({"op": "write", "path": "Theme.json"}, b"new")
            ask({"op": "write", "path": "Theme.json", "at": 3}, b"er")
            ask({"op": "write", "path": "Frameworks/T.dylib"}, library())
            ask({"op": "load", "path": "Frameworks/T.dylib"})
            ask({"op": "info", "set": {"UIFileSharingEnabled": True}})
            return {"changes": {"rename": "Better"}}
        page = Page(self.app, work)
        path = ipa()
        before = modules.digest(self.raw(path))
        made, opts = self.make([row], path)
        files = self.files(made)
        self.assertEqual((files["Theme.json"], opts.rename), (b"newer", "Better"))
        self.assertIn(b"@executable_path/Frameworks/T.dylib", files["A"])
        self.assertTrue(plistlib.loads(files["Info.plist"])["UIFileSharingEnabled"])
        self.assertIn(("one: Half", 50), self.stages)
        self.assertEqual(page.given["event"], "process")
        self.assertEqual(modules.digest(self.raw(path)), before, "the IPA it came from stays as it was")
        # What was made is signed as any other app is.
        got, main = install.read_ipa(made, opts, "T", lambda *a: None, lambda *a: None)
        out = state.path("out.ipa")
        got.write(bundle.sign(got, bundle.Plan(helpers.identity()[0], {main.dir: bundle.Signing(NOTES, b"p", {})}), out))
        self.assertIn(b"_CodeSignature", b"".join(n.encode() for n in self.files(out)))

    def test_a_lost_answer_is_not_done_twice(self):
        row = self.add()

        def work(ask):
            ask({"op": "write", "path": "log"}, b"0")
            for i in range(1, 9):
                ask({"op": "write", "path": "log", "at": i}, b"%d" % i)
            ask({"op": "ask", "text": "Go on?", "options": ["Yes"]})
            return {}
        page = Page(self.app, work, lose=2)
        made, _ = self.make([row])
        self.assertEqual(self.files(made)["log"], b"012345678")
        self.assertGreater(page.sent, page.n)
        self.assertEqual(self.asked, ["Go on?"])

    def test_the_page_loaded_again(self):
        """It starts from the app as it was, and what was asked of the user is not asked again."""
        row, first = self.add(), threading.Event()

        def half(ask):
            ask({"op": "ask", "text": "Which?", "options": ["One", "Two"]})
            ask({"op": "write", "path": "Theme.json"}, b"half")
            ask({"op": "write", "path": "left over"}, b"x")
            old.gone = True
            first.set()
            ask({"op": "stage", "text": "never"})

        def whole(ask):
            self.assertEqual(ask({"op": "ask", "text": "Which?", "options": ["One", "Two"]}), {"index": 0})
            self.assertEqual(ask({"op": "read", "path": "Theme.json"}), b"old")
            ask({"op": "ask", "text": "And?", "options": ["Yes"]})
            return {}
        old = Page(self.app, half)
        threading.Thread(target=lambda: first.wait(10) and Page(self.app, whole), daemon=True).start()
        made, _ = self.make([row])
        self.assertEqual(self.files(made)["Theme.json"], b"old")
        self.assertNotIn("left over", self.files(made))
        self.assertEqual(self.asked, ["Which?", "And?"])

    def test_one_that_stops_changes_nothing(self):
        row = self.add()

        def refused(ask):
            ask({"op": "write", "path": "../../out"}, b"x")

        def no_answer(ask):
            ask({"op": "write", "path": "x"}, b"x")
            return [1]
        for work, why in ((refused, "one stopped (Not a path in the app). Nothing was changed."), (no_answer, "one stopped. Nothing was changed.")):
            Page(self.app, work)
            with self.assertRaises(programs.Stopped) as e:
                self.make([row])
            self.assertEqual(str(e.exception), why)
            self.none_left()
        for answer in ({"changes": {"keep_signature": True}}, {"changes": {"rename": ""}}, {"changes": 5}):
            Page(self.app, lambda ask: answer)
            with self.assertRaises(ValueError):
                self.make([row])
            self.none_left()

    def test_silence_and_cancel(self):
        row = self.add()
        with patch.object(programs, "QUIET", 0.6), patch.object(programs, "START", 0.6):
            with self.assertRaises(programs.Stopped) as e:
                self.make([row])
            self.assertEqual(str(e.exception), "Open BariStore's page, then try again.")
            Page(self.app, lambda ask: time.sleep(5))
            with self.assertRaises(programs.Stopped) as e:
                self.make([row])
            self.assertEqual(str(e.exception), "one stopped. Nothing was changed.")
        self.none_left()

        def work(ask):
            ask({"op": "write", "path": "x"}, b"x")
            self.app.cancelled.set()
            while True:
                ask({"op": "stage", "text": "On and on"})
        Page(self.app, work)
        with self.assertRaises(app_mod.Cancelled):
            self.make([row])
        self.none_left()

    def test_its_sandbox_ends_with_the_run(self):
        """However a run ends, its worker hears so and ends; one that asks nothing more is ended with the page."""
        row, stuck = self.add(), []
        self.app.page_stuck = lambda: stuck.append(1)
        with patch.object(programs, "LET_GO", 0.5):
            def ends():
                for t in threading.enumerate():
                    if t.name == "module-end":
                        t.join(5)

            page = Page(self.app, lambda ask: {})
            self.make([row])
            page.join(5)
            ends()
            self.assertEqual(stuck, [], "it finished")

            def cancelled(ask):
                self.app.cancelled.set()
                time.sleep(0.3)
                ask({"op": "stage", "text": "On"})
            page = Page(self.app, cancelled)
            with self.assertRaises(app_mod.Cancelled):
                self.make([row])
            page.join(5)
            ends()
            self.assertTrue(page.over)
            self.assertEqual(stuck, [], "it heard so")
            self.app.cancelled.clear()

            # One that computes as the run ends asks after it is over: it hears so too (web.Handler._program).
            def computes(ask):
                self.app.cancelled.set()
                time.sleep(0.45)
                self.assertIsNone(self.app.program)
                page.at = self.app.ending[page.at.token]
                ask({"op": "stage", "text": "On"})
            page = Page(self.app, computes)
            with patch.object(programs, "LET_GO", 3), self.assertRaises(app_mod.Cancelled):
                self.make([row])
            page.join(5)
            ends()
            self.assertEqual((page.over, stuck, self.app.ending), (True, [], {}))
            self.app.cancelled.clear()

            with patch.object(programs, "QUIET", 0.3):
                Page(self.app, lambda ask: time.sleep(3))
                with self.assertRaises(programs.Stopped):
                    self.make([row])
            ends()
            self.assertEqual(stuck, [1], "a loop that asks for nothing")

    def test_a_snapshot_is_never_written_into(self):
        pack = package.Package(ipa())
        self.addCleanup(pack.close)
        pack.write("m", "log.txt", b"start")
        kept = pack.snapshot()
        for _ in range(2):
            pack.write("m", "log.txt", b"+more", 5, new=False)
            self.assertEqual(pack.read("log.txt"), b"start+more")
            pack.restore(kept)
            self.assertEqual(pack.read("log.txt"), b"start")

    def test_a_program_the_page_cannot_hold(self):
        """iOS ended the page's process as the program worked: not started over and over."""
        row, pages = self.add(), []
        memory = "one stopped. This device may not have the memory it needs. Nothing was changed."

        def dies(ask):
            pages[-1].gone = True
            Page(self.app, dies) if len(pages) > 5 else pages.append(Page(self.app, dies))
            ask({"op": "stage", "text": "never"})
        pages.append(Page(self.app, dies))
        with self.assertRaises(programs.Stopped) as e:
            self.make([row])
        self.assertEqual((str(e.exception), len(pages)), (memory, 3))
        self.none_left()
        # The page is gone and does not come back (Web.watch).
        Page(self.app, lambda ask: setattr(self.app.program, "lost", True) or time.sleep(1))
        with self.assertRaises(programs.Stopped) as e:
            self.make([row])
        self.assertEqual(str(e.exception), memory)

    def test_the_memory_it_gets(self):
        """What a program declares is cut to what this device has: the rest of it stays as it was."""
        def memory(initial, most):
            leb = lambda n: bytes([n & 127 | 128, n >> 7 & 127 | 128, n >> 14])
            body = b"\1\1" + leb(initial) + leb(most)
            return b"\0asm\1\0\0\0" + b"\5" + bytes([len(body)]) + body + b"\0\2\1x"
        run = {"runtime": {"abi": "json-1", "access": ["ipa"], "outputs": []}}
        page = 4096
        calm = {"runtime": {"abi": "json-1", "outputs": []}}
        self.assertEqual(modules.program(programs.fitted(memory(1, 65536), modules.program(memory(1, 65536), calm), 1024),
                                         calm)[2:], (1, 1024))
        for machine, ram, pages in (("iPhone12,8", 3 << 30, 6144), ("iPhone18,1", 12 << 30, 12288), ("iPad16,3", 16 << 30, 16384),
                                    ("iPhone12,8", 1 << 30, 4096)):
            with patch.object(programs.os, "sysconf", lambda n: page if n == "SC_PAGE_SIZE" else ram // page), \
                    patch.object(programs.os, "uname", lambda: SimpleNamespace(machine=machine)):
                code = memory(16, 65536)
                fits = programs.fitted(code, modules.program(code, run))
                self.assertEqual(modules.program(fits, run)[2:], (16, pages))
                self.assertTrue(fits.endswith(b"\0\2\1x"))
                small = memory(16, 300)
                self.assertEqual(programs.fitted(small, modules.program(small, run)), small)
                if pages < 16384:
                    with self.assertRaisesRegex(ValueError, "more memory than this device has"):
                        big = memory(pages + 1, 16384)
                        programs.fitted(big, modules.program(big, run))

    def test_two_at_one_thing(self):
        rows = [self.add(), self.add("org.example.two")]
        write = lambda name: lambda ask: ask({"op": "write", "path": name}, b"x")

        def both(*works):
            threading.Thread(target=self.one_by_one, args=(works,), daemon=True).start()
            return self.make(rows)
        with self.assertRaisesRegex(ValueError, "same option"):
            both(write("same.txt"), write("SAME.txt"))
        self.none_left()
        with self.assertRaisesRegex(ValueError, "same option"):
            both(lambda ask: {"changes": {"rename": "A"}}, lambda ask: {"changes": {"rename": "B"}})
        self.none_left()
        made, opts = both(write("a.txt"), write("b.txt"))
        self.assertLessEqual({"a.txt", "b.txt"}, set(self.files(made)))

    def one_by_one(self, works):
        """The page runs each program as its turn comes: BariStore waits for it."""
        last = None
        for work in works:
            while self.app.i["program"] in (last, None):
                time.sleep(0.005)
            last = self.app.i["program"]
            Page(self.app, work).join(20)

    # -- what the page alone makes, and an app's next version ------------------------------------

    def test_files_and_libraries_of_a_module(self):
        """Without a program: its files, its library, Info.plist keys; and the next version gets them again only while
        the module is the package it was."""
        from types import SimpleNamespace as Is
        lib = library()
        m = {"id": "org.example.kit", "name": "Kit", "processor": {}, "settings": {}, "targets": [NOTES.upper()],
             "assets": {"Kit.dylib": modules.digest(lib), "a.json": modules.digest(b"{}")},
             "installOptions": [{"id": "on", "title": "On", "changes": {
                 "libraries": ["Kit.dylib"], "resources": {"kit/a.json": {"asset": "a.json"}, "b.txt": "b"},
                 "info": {"UIFileSharingEnabled": True}}}]}

        def pack(**more):
            import io
            out = io.BytesIO(test_modules.package(**{**m, **more}))
            with zipfile.ZipFile(out, "a") as z:
                z.writestr("assets/Kit.dylib", lib)
                z.writestr("assets/a.json", b"{}")
            return out.getvalue()
        man = self.app.modules
        man.commit(man.preview(pack())["token"])
        rows = [{"id": m["id"], "values": {"on": 1}}]
        made, _ = self.make(rows)
        files = self.files(made)
        self.assertEqual((files["kit/a.json"], files["b.txt"], files["Frameworks/Kit.dylib"]), (b"{}", b"b", lib))
        self.assertIn(b"@executable_path/Frameworks/Kit.dylib", files["A"])
        plan = man.plan(rows, NOTES)
        entry = Is(modules=modules.remembered(plan, True))
        self.assertEqual(modules.again(man, entry), plan)
        man.commit(man.preview(pack(version="1.0.1"))["token"])
        self.assertEqual(self.files(self.make(rows)[0])["b.txt"], b"b", "its files came with the new version")
        with self.assertRaisesRegex(ValueError, "install it again"):
            modules.again(man, entry)
        self.assertIsNone(modules.again(man, install.Installed(bundle_id="a", original_id="a", name="A", version="1", ipa_path="")))

    def test_what_another_app_signs(self):
        """LiveContainer gets what is inside the app; what is about signing is said to be left out."""
        row = self.add(runtime={"abi": "json-1", "access": ["ipa"], "outputs": ["rename"], "handles": ["rename"]},
                       installOptions=[{"id": "on", "title": "On", "changes": {"increased_memory": True}}])
        plan = self.app.modules.plan([row], NOTES)
        Page(self.app, lambda ask: ask({"op": "write", "path": "x.txt"}, b"x"))
        self.assertIn("x.txt", self.files(modules.for_elsewhere(self.app, plan, ipa())))
        self.assertEqual(len(self.asked), 1)
        with self.assertRaises(ValueError):
            modules.for_elsewhere(self.app, plan, ipa(CFBundleIdentifier="org.other"))

    def test_a_bundle_of_the_modules_own(self):
        """An extension a program adds: its Info.plist first, then its files; what is left out is refused."""
        row = self.add()

        def work(ask):
            for bad in ({"CFBundleExecutable": "W"}, {"CFBundleIdentifier": "x", "CFBundleExecutable": "../W"}):
                with self.assertRaises(Page.Refused):
                    ask({"op": "info", "bundle": "PlugIns/W.appex", "set": bad})
            ask({"op": "info", "bundle": "PlugIns/W.appex", "set": {
                "CFBundleIdentifier": NOTES + ".w", "CFBundleExecutable": "W", "NSExtension": {"a": ["b", 1]}}})
            ask({"op": "write", "path": "PlugIns/W.appex/W"}, helpers.macho(0x8000))
            ask({"op": "write", "path": "Old/a"}, b"1")
            ask({"op": "write", "path": "Old/b"}, b"2")
            self.assertEqual(ask({"op": "remove", "path": "old"}), {"files": 2})
            self.assertEqual([b["path"] for b in ask({"op": "bundles"})["bundles"]], ["", "PlugIns/W.appex"])
            return {}
        Page(self.app, work)
        made, opts = self.make([row])
        self.assertNotIn("Old/a", self.files(made))
        got, main = install.read_ipa(made, opts, "T", lambda *a: None, lambda *a: None)
        self.assertEqual(sorted(b.id for b in got.bundles()), [NOTES, NOTES + ".w"])

    # -- the app's files ----------------------------------------------------------------------

    def pack(self, *extra, **info):
        p = package.Package(ipa(extra, **info))
        self.addCleanup(p.close)
        return p

    def test_paths_stay_in_the_app(self):
        p = self.pack()
        for bad in ("../x", "a/../../x", "/x", "a//b", "a\\b", ".", "", "a\0b", None, 5, "x" * 600):
            for do in (lambda: p.write("m", bad, b""), lambda: p.read(bad), lambda: p.remove("m", bad)):
                with self.assertRaises(package.PackageError):
                    do()
        with self.assertRaises(package.PackageError):
            p.write("m", "Theme.json/inside", b"")          # a file is no folder
        p.write("m", "Folder/x", b"")
        with self.assertRaises(package.PackageError):
            p.write("m", "folder", b"")                     # nor a folder a file
        for kept in ("A", "Info.plist", "info.PLIST"):
            with self.assertRaises(package.PackageError):
                p.remove("m", kept)
        with self.assertRaises(package.PackageError):
            p.write("m", "Info.plist", b"")

    def test_a_link_is_left_alone(self):
        path = ipa()
        with zipfile.ZipFile(path, "a") as z:
            link = zipfile.ZipInfo("Payload/A.app/link")
            link.external_attr = 0o120777 << 16
            z.writestr(link, "../../../etc/passwd")
        p = package.Package(path)
        self.addCleanup(p.close)
        for do in (lambda: p.read("link"), lambda: p.write("m", "link", b"x")):
            with self.assertRaises(package.PackageError):
                do()

    def test_info_plist(self):
        p = self.pack(**{"UIStatusBarStyle": "a", "UIStatusBarStyle~ipad": "b"})
        for bad in ({"CFBundleIdentifier": "x"}, {"CFBundleExecutable~ipad": "x"}, {"a b": 1}, {}, {"X": 1 << 80},
                    {"X": {"$data": "?"}}, {"X": [None]}, {"1": 1}):
            with self.assertRaises(package.PackageError, msg=bad):
                p.set_info("m", bad)
        info = p.set_info("m", {"UIStatusBarStyle": "c", "Raw": {"$data": "AAE="}, "CFBundleVersion": None})
        self.assertEqual((info["UIStatusBarStyle"], info["Raw"], "UIStatusBarStyle~ipad" in info, "CFBundleVersion" in info),
                         ("c", b"\0\1", False, False))
        with self.assertRaises(package.Conflict):
            p.set_info("other", {"Raw": 1})

    def test_libraries_to_load(self):
        p = self.pack(("Frameworks/L.dylib", library()), ("Frameworks/M.dylib", library()), ("x.txt", b"no"))
        for bad in ("x.txt", "A", "Frameworks/none.dylib"):
            with self.assertRaises(package.PackageError):
                p.load("m", bad)
        # Libraries of two modules add up; the executable they load into is then no one's to replace.
        p.load("m", "Frameworks/L.dylib")
        p.load("other", "Frameworks/M.dylib")
        out = os.path.join(helpers.scratch("load"), "o.ipa")
        p.save(out)
        code = self.files(out)["A"]
        self.assertTrue(b"Frameworks/L.dylib" in code and b"Frameworks/M.dylib" in code)
        with self.assertRaises(package.Conflict):
            p.write("m", "A", helpers.macho(0x8000))

    # -- installed as it is signed, and for what device -----------------------------------------

    def test_an_app_for_another_device(self):
        phone, pad = ({"ProductType": k, "OSVersion": "18.2"} for k in ("iPhone17,1", "iPad14,5"))
        cases = (({"CFBundleSupportedPlatforms": ["AppleTVOS"]}, phone, False, install.FOR_TV),
                 ({"UIDeviceFamily": [3]}, phone, False, install.FOR_TV),
                 ({"UIDeviceFamily": 3}, phone, False, install.FOR_TV),
                 ({"CFBundleSupportedPlatforms": ["iPhoneOS"]}, phone, True, install.NOT_FOR_TV),
                 ({"CFBundleSupportedPlatforms": ["iPhoneSimulator"]}, phone, False, "This app is not made for iPhone and iPad."),
                 ({"UIDeviceFamily": [2]}, phone, False, "This app is for iPad only."), ({"UIDeviceFamily": [2]}, pad, False, ""),
                 ({"MinimumOSVersion": "18.10"}, phone, False, "This app needs iOS 18.10; the device has 18.2."),
                 ({"MinimumOSVersion": "18.2.0"}, phone, False, ""), ({"MinimumOSVersion": "99"}, {}, False, ""),
                 ({"MinimumOSVersion": 5, "UIDeviceFamily": "?", "CFBundleSupportedPlatforms": "x"}, phone, False, ""),
                 ({"UIDeviceFamily": [1, 2]}, pad, False, ""), ({"UIDeviceFamily": [1]}, pad, False, ""), ({}, {}, True, ""))
        for info, facts, tv, why in cases:
            try:
                install.fits(ipa(**info), facts, tv)
                said = ""
            except install.InstallError as e:
                said = str(e)
            self.assertEqual(said, why, info)

    # -- the examples ---------------------------------------------------------------------------

    def test_the_examples_are_modules(self):
        import subprocess
        found = sorted(glob.glob(os.path.join(EXAMPLES, "*.json")))
        self.assertGreaterEqual(len(found), 8)
        for path in found:
            out = os.path.join(helpers.scratch("pack"), "x.bsm")
            subprocess.run([sys.executable, "-I", os.path.join(EXAMPLES, "..", "pack.py"), path, out], check=True,
                           capture_output=True)
            with open(out, "rb") as f:
                self.app.modules.commit(self.app.modules.preview(f.read())["token"])
        self.assertEqual(len(self.app.modules.request(self.app, {"op": "model"})["model"]["items"]), len(found))


if __name__ == "__main__":
    unittest.main()
