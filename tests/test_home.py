"""BariStore on the Home Screen with a profile (home.py, App.add_home): the profile's Web Clip per scheme and
target, its icon as a PNG, identifiers that stay the same, and the task that hands it to the browser from the
store's own address and waits for it.

    python3 -I tests/test_home.py"""

import http.client
import io
import os
import plistlib
import socket
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import helpers  # noqa: E402
from baristore import app as app_mod, home, icons, png as png_mod, state, web  # noqa: E402
from baristore.app import TaskError  # noqa: E402

try:
    from PIL import Image
except ImportError:
    Image = None


def png(size, colour=(10, 80, 200, 255)):
    out = io.BytesIO()
    Image.new("RGBA", (size, size), colour).save(out, "PNG")
    return out.getvalue()


def target(icon, words=("baristore", "open", "jit", "org.d.e")):
    return home.Target("Dolphin", list(words), "jit.org.d.e", icon)


class Profile(unittest.TestCase):
    def setUp(self):
        self.addCleanup(lambda: os.environ.pop("APPNAME", None))

    def clip(self, target, picture=b"png"):
        top = plistlib.loads(home.profile(target, picture))
        self.assertEqual(len(top["PayloadContent"]), 1)
        return top, top["PayloadContent"][0]

    def test_the_address_is_a_shells_url_scheme(self):
        self.assertEqual(home.address(["baristore"]), "ashellplus://baristore")
        self.assertEqual(home.address(["baristore", "open", "jit", "com.a.b-C"]), "ashellplus://baristore%20open%20jit%20com.a.b-C")
        self.assertEqual(home.address(["baristore", "open", "lcjit", "com.a.b"]), "ashellplus://baristore%20open%20lcjit%20com.a.b")
        os.environ["APPNAME"] = "a-Shell-mini"
        self.assertEqual(home.address(["baristore"]), "ashellmini://baristore")
        self.assertEqual(home.address(["baristore", "open", "lcjit", "x"]), "ashellmini://baristore%20open%20lcjit%20x")
        self.assertEqual(home.address(["a b", "c'd"]), "ashellmini://a%20b%20c%27d")

    def test_a_web_clip_for_each_target(self):
        for target, url, name, ident in (
                (home.Target("BariStore", ["baristore"], "baristore", ""), "ashellplus://baristore",
                 "BariStore on the Home Screen", home.PREFIX + ".baristore"),
                (home.Target("Dolphin", ["baristore", "open", "jit", "org.d.e"], "jit.org.d.e", ""),
                 "ashellplus://baristore%20open%20jit%20org.d.e", "Dolphin with JIT", home.PREFIX + ".jit.org.d.e"),
                (home.Target("Dee", ["baristore", "open", "lcjit", "com.c.d"], "lcjit.com.c.d", ""),
                 "ashellplus://baristore%20open%20lcjit%20com.c.d", "Dee with JIT", home.PREFIX + ".lcjit.com.c.d")):
            top, clip = self.clip(target)
            self.assertEqual((top["PayloadType"], top["PayloadIdentifier"], top["PayloadDisplayName"]),
                             ("Configuration", ident, name))
            self.assertEqual((clip["PayloadType"], clip["URL"], clip["Label"], clip["Icon"]),
                             ("com.apple.webClip.managed", url, target.label, b"png"))
            self.assertEqual((clip["IsRemovable"], clip["FullScreen"], clip["IgnoreManifestScope"], clip["Precomposed"],
                              clip["PayloadVersion"]), (True, True, True, True, 1))
            self.assertEqual(clip["PayloadIdentifier"], ident + ".clip")
            # The same target gives the same identifiers and UUIDs, so adding it again replaces it.
            again, clip2 = self.clip(target, b"other")
            self.assertEqual((again["PayloadUUID"], clip2["PayloadUUID"]), (top["PayloadUUID"], clip["PayloadUUID"]))
            self.assertNotEqual(top["PayloadUUID"], clip["PayloadUUID"])
        self.assertNotEqual(self.clip(home.Target("A", ["baristore", "open", "jit", "a"], "jit.a", ""))[0]["PayloadUUID"],
                            self.clip(home.Target("B", ["baristore", "open", "jit", "b"], "jit.b", ""))[0]["PayloadUUID"])

    def test_no_icon_leaves_the_key_out(self):
        _, clip = self.clip(home.Target("BariStore", ["baristore"], "baristore", ""), None)
        self.assertNotIn("Icon", clip)

    def test_the_name_is_in_the_page_language(self):
        saved = state.settings()["language"]
        self.addCleanup(state.save_settings, {"language": saved})
        state.save_settings({"language": "tr"})
        top, _ = self.clip(home.Target("Dolphin", ["baristore", "open", "jit", "org.d.e"], "jit.org.d.e", ""))
        self.assertEqual(top["PayloadDisplayName"], "JIT ile Dolphin")
        self.assertEqual(self.clip(home.Target("BariStore", ["baristore"], "baristore", ""))[0]["PayloadDisplayName"],
                         "Ana Ekran'da BariStore")

    def test_the_file_name(self):
        self.assertEqual(home.file_name("BariStore"), "BariStore.mobileconfig")
        self.assertEqual(home.file_name('A/b:c"d'), "A_b_c_d.mobileconfig")
        self.assertEqual(home.file_name("x" * 200), "x" * 60 + ".mobileconfig")

    @unittest.skipIf(Image is None, "Pillow")
    def test_the_icon_as_a_png_of_180_px(self):
        big = home.picture(png(1024))
        self.assertEqual(Image.open(io.BytesIO(big)).size, (180, 180))
        small = png(120)
        self.assertEqual(home.picture(small), small)                    # as it is
        out = io.BytesIO()
        Image.new("RGB", (400, 300), (1, 2, 3)).save(out, "JPEG")
        converted = home.picture(out.getvalue())
        self.assertEqual((icons.kind(converted), max(Image.open(io.BytesIO(converted)).size)), ("image/png", 180))
        self.assertIsNone(home.picture(b"not a picture"))
        # BariStore's own icon is 1024 px.
        self.assertEqual(Image.open(io.BytesIO(home.icon(None, home.Target("BariStore", ["baristore"], "baristore", "")))).size,
                         (180, 180))

    def test_without_pillow_a_png_is_kept_and_nothing_else(self):
        saved = icons.Image
        icons.Image = None
        self.addCleanup(lambda: setattr(icons, "Image", saved))
        data = b"\x89PNG\r\n\x1a\n" + b"x" * 20
        self.assertEqual(home.picture(data), data)
        self.assertIsNone(home.picture(b"\xff\xd8\xff" + b"x" * 20))
        self.assertIsNone(home.picture(b"RIFF\x00\x00\x00\x00WEBPxxxx"))

    def test_only_a_jit_icon_has_the_badge(self):
        self.assertEqual([home.is_jit(target("", words)) for words in
                          (["baristore"], ["baristore", "open", "jit", "a"], ["baristore", "open", "lcjit", "a"])],
                         [False, True, True])

    def badge_at(self, side):
        """Where, in an icon `side` px wide, the badge's circle centre (the bolt's middle), a point of the circle beside
        the bolt, one of the circle's right side and the far corner are."""
        k = side / 180
        unit = 33 * k * 2 * 0.6 / 24
        centre = (side - 40 * k, 40 * k)
        return (centre, (centre[0] + (6 - 11.5) * unit, centre[1] + (4 - 12) * unit), (centre[0] + 30 * k, centre[1]),
                (5 * k, side - 5 * k))

    @unittest.skipIf(Image is None, "Pillow")
    def test_the_jit_badge_with_pillow(self):
        navy, white, base = (0x15, 0x33, 0x7F), (255, 255, 255), (10, 80, 200)
        for source in (1024, 120):          # made 180 px either way: the badge is drawn at the size iOS shows
            img = Image.open(io.BytesIO(home.picture(png(source), True)))
            self.assertEqual(img.size, (180, 180))
            pixels = [img.convert("RGB").getpixel((int(x), int(y))) for x, y in self.badge_at(180)]
            self.assertEqual(pixels, [navy, white, white, base])
        self.assertEqual(home.picture(png(120)), png(120))          # not a JIT icon's

    def test_the_jit_badge_without_pillow(self):
        saved = icons.Image
        icons.Image = None
        self.addCleanup(lambda: setattr(icons, "Image", saved))
        data = png_mod.encode(180, 180, bytes((10, 80, 200)) * 180 * 180)
        self.assertEqual(home.picture(data), data)
        width, height, rgb = png_mod.decode(home.picture(data, True))
        self.assertEqual((width, height), (180, 180))
        pixels = [tuple(rgb[(int(y) * width + int(x)) * 3:][:3]) for x, y in self.badge_at(180)]
        self.assertEqual(pixels, [(0x15, 0x33, 0x7F), (255, 255, 255), (255, 255, 255), (10, 80, 200)])
        for width, height in ((240, 200), (60, 60)):
            made = home.picture(png_mod.encode(width, height, bytes((10, 80, 200)) * width * height), True)
            self.assertEqual(png_mod.decode(made)[:2], (180, 180))
        cut = b"\x89PNG\r\n\x1a\n" + b"x" * 20
        self.assertEqual(home.picture(cut, True), cut)              # unreadable: as it is, no badge
        self.assertIsNone(home.picture(b"\xff\xd8\xff" + b"x" * 20, True))

    def test_an_apps_icon_comes_through_the_cache(self):
        asked = []
        saved = icons.get
        icons.get = lambda client, url, size: asked.append((client, url, size)) or (b"\xff\xd8\xff" if "bad" in url else b"\x89PNG\r\n\x1a\nx")
        self.addCleanup(lambda: setattr(icons, "get", saved))
        saved_image = icons.Image
        icons.Image = None
        self.addCleanup(lambda: setattr(icons, "Image", saved_image))
        self.assertEqual(home.icon("client", target("https://x.example/i.png")), b"\x89PNG\r\n\x1a\nx")
        self.assertIsNone(home.icon("client", target("lc:a.icon.png#1" + "bad")))
        self.assertEqual(asked[0], ("client", "https://x.example/i.png", icons.BIG))

        def failing(*args):
            raise ValueError("not an image")
        icons.get = failing
        with self.assertRaises(ValueError):
            home.icon("client", target("https://x.example/i.png"))


class Task(unittest.TestCase):
    """The task, with a browser that is a fetch of the share's address."""

    @classmethod
    def setUpClass(cls):
        os.makedirs(state.home(), exist_ok=True)
        cls.app = app_mod.App()
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        cls.port = s.getsockname()[1]
        s.close()
        cls.web = web.Web(cls.app, cls.port, "a" * 32, lambda: None)
        cls.web.start()

    @classmethod
    def tearDownClass(cls):
        cls.web.stop()

    def setUp(self):
        self.opened, self.fetched, self.ended, self.kept = [], [], threading.Event(), []
        saved = app_mod.SAFARI_WAIT, self.app.open_app
        app_mod.SAFARI_WAIT = 0.6
        self.addCleanup(lambda: (setattr(app_mod, "SAFARI_WAIT", saved[0]), setattr(self.app, "open_app", saved[1])))
        self.app.cancelled.clear()
        self.target = home.Target("Dolphin", ["baristore", "open", "jit", "org.d.e"], "jit.org.d.e", "")

    def keep(self, seconds):
        self.kept.append(seconds)
        return self.ended.set

    def fetch(self, url):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", url[len("http://127.0.0.1:%d" % self.port):], headers={"Host": "127.0.0.1:%d" % self.port})
        r = c.getresponse()
        self.fetched.append((r.status, r.getheader("Content-Type"), r.read()))
        c.close()

    def run_task(self, browser):
        self.app.open_app = browser
        self.assertTrue(self.app.spawn("Adding Dolphin to the Home Screen", None,
                                       lambda a: a.add_home(self.target, self.keep)))
        until = time.monotonic() + 20
        while time.monotonic() < until:
            task = self.app.snapshot()["task"]
            if task and task["done"]:
                return task
            time.sleep(0.05)
        self.fail("the task did not end")

    def test_sent_whole(self):
        def browser(url):
            self.opened.append(url)
            threading.Thread(target=self.fetch, args=(url,)).start()
            return True
        app_mod.SAFARI_WAIT = 3
        task = self.run_task(browser)
        self.assertEqual((task["error"], task["title"]), ("", "Profile for Dolphin downloaded"))
        self.assertEqual(task["step"], "Downloaded. In Settings, tap Profile Downloaded, then Install.")
        self.assertTrue(self.opened[0].endswith("/Dolphin.mobileconfig"))
        until = time.monotonic() + 5
        while not self.fetched and time.monotonic() < until:
            time.sleep(0.01)
        status, kind, body = self.fetched[0]
        self.assertEqual((status, kind), (200, "application/x-apple-aspen-config"))
        clip = plistlib.loads(body)["PayloadContent"][0]
        self.assertEqual(clip["URL"], "ashellplus://baristore%20open%20jit%20org.d.e")
        self.assertIn("Icon", clip)                     # BariStore's own icon, as the target has none
        # Served (and the background task held) SAFARI_AGAIN more once sent: Safari may ask twice.
        self.assertEqual(self.kept, [app_mod.SAFARI_WAIT])
        self.assertFalse(self.ended.is_set())
        self.fetch(self.opened[0])
        self.assertEqual(self.fetched[1][0], 200)
        self.assertTrue(self.ended.wait(10))
        self.assertEqual(self.request_status(self.opened[0]), 404)
        self.assertEqual(os.listdir(state.path("profiles")), [])

    def request_status(self, url):
        self.fetched.clear()
        self.fetch(url)
        return self.fetched[0][0]

    def test_the_browser_does_not_open(self):
        task = self.run_task(lambda url: self.opened.append(url) or False)
        self.assertEqual((task["title"], task["error"]), ("Couldn't add Dolphin to the Home Screen", "The browser did not open."))
        self.assertTrue(self.ended.is_set())            # the background task is not left
        self.assertEqual(self.request_status(self.opened[0]), 404)
        self.assertEqual(os.listdir(state.path("profiles")), [])

    def test_the_browser_does_not_ask(self):
        task = self.run_task(lambda url: self.opened.append(url) or True)
        self.assertEqual(task["error"], "The browser did not ask for the profile. Try again.")
        self.assertTrue(self.ended.is_set())
        self.assertEqual(self.request_status(self.opened[0]), 404)

    def test_cancel(self):
        def browser(url):
            self.opened.append(url)
            threading.Timer(0.2, self.app.cancel_task).start()
            return True
        app_mod.SAFARI_WAIT = 10
        task = self.run_task(browser)
        self.assertEqual((task["title"], task["error"]), ("Couldn't add Dolphin to the Home Screen", "Cancelled."))
        self.assertTrue(self.ended.is_set())
        self.assertEqual(self.request_status(self.opened[0]), 404)

    def test_the_targets_the_store_finds(self):
        from baristore import install, lcapps
        saved = install.installed()
        self.addCleanup(install.save_installed, saved)
        install.save_installed([install.Installed(bundle_id="com.a.b.TEAM", original_id="com.a.b", name="Ab", icon_url="https://x.example/i.png"),
                                install.Installed(bundle_id="bad id", name="Bad")])
        lcapps.save("com.lc", [{"bundle_id": "com.c.d", "folder": "D.app", "name": "Dee", "icon": "lc:d.icon.png#1"},
                               {"bundle_id": "x y", "folder": "X.app", "name": "Odd"}])
        self.addCleanup(lambda: os.remove(state.path("lc-apps.json")))
        t = self.app.home_target("")
        self.assertEqual((t.label, t.words, t.key, t.icon), ("BariStore", ["baristore"], "baristore", ""))
        t = self.app.home_target("com.a.b")                 # as published: the installed one's identifier is used
        self.assertEqual((t.label, t.words, t.key, t.icon), ("Ab", ["baristore", "open", "jit", "com.a.b.TEAM"], "jit.com.a.b.TEAM",
                                                           "https://x.example/i.png"))
        t = self.app.home_target("lc COM.C.D")
        self.assertEqual((t.label, t.words, t.key, t.icon), ("Dee", ["baristore", "open", "lcjit", "com.c.d"], "lcjit.com.c.d",
                                                           "lc:d.icon.png#1"))
        for bad in ("com.nope", "lc com.nope", "bad id", "lc x y", "a/b", " com.a.b", "lc", "lc  com.c.d"):
            with self.assertRaises(TaskError, msg=bad):
                self.app.home_target(bad)


if __name__ == "__main__":
    unittest.main()
