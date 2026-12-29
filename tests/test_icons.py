"""Pictures: shrinking icons and screenshots, Xcode's CgBI PNGs read back
(straight alpha from premultiplied), custom icons checked, pictures that
cannot be had asked for once (1.3.2 asked twenty times in a second; the
source's CDN then answered 429 to all its icons).

    python3 -I tests/test_icons.py"""

import collections
import http.server
import io
import os
import struct
import sys
import threading
import time
import unittest
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import helpers  # noqa: E402,F401  (a scratch home)
from PIL import Image

from baristore import icons, store


def png(img):
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def crush(img):
    """An Xcode-style CgBI PNG, made from a plain one: its filtered rows with
    red and blue swapped, deflated without zlib's wrapper, behind a CgBI
    chunk."""
    plain = png(img)
    at, ihdr, data = 8, None, b""
    while at < len(plain):
        n = struct.unpack_from(">I", plain, at)[0]
        kind = plain[at + 4:at + 8]
        if kind == b"IHDR":
            ihdr = plain[at:at + 12 + n]
        elif kind == b"IDAT":
            data += plain[at + 8:at + 8 + n]
        at += 12 + n
    rows = bytearray(zlib.decompress(data))
    stride = img.width * 4 + 1
    for y in range(img.height):
        for x in range(img.width):
            p = y * stride + 1 + x * 4
            rows[p], rows[p + 2] = rows[p + 2], rows[p]
    c = zlib.compressobj(6, zlib.DEFLATED, -15)
    raw = c.compress(bytes(rows)) + c.flush()
    chunk = lambda k, b: struct.pack(">I", len(b)) + k + b + b"\0" * 4
    return plain[:8] + chunk(b"CgBI", b"\x50\0\x20\2") + ihdr + chunk(b"IDAT", raw) + chunk(b"IEND", b"")


class Icons(unittest.TestCase):
    def test_big_png_is_shrunk_and_small_one_kept(self):
        result, small = icons.shrink(png(Image.new("RGBA", (512, 512), (20, 60, 200, 255))), icons.ICON)
        self.assertEqual(result, "smaller")
        self.assertEqual(icons.kind(small), "image/png")
        self.assertEqual(Image.open(io.BytesIO(small)).size, (icons.ICON, icons.ICON))
        self.assertEqual(icons.shrink(png(Image.new("RGBA", (64, 64))), icons.ICON)[0], "fits")
        self.assertEqual(icons.shrink(b"not an image", icons.ICON)[0], "unreadable")
        # Drawn big (an app's page), an icon is a 360 px PNG: 120 px enlarged was blurry.
        result, big = icons.shrink(png(Image.new("RGBA", (512, 512), (20, 60, 200, 255))), icons.BIG)
        self.assertEqual((result, icons.kind(big)), ("smaller", "image/png"))
        self.assertEqual(Image.open(io.BytesIO(big)).size, (icons.BIG, icons.BIG))

    def test_apple_crushed_icons_are_read(self):
        img = Image.frombytes("RGBA", (180, 180), bytes(v for y in range(180) for x in range(180)
                                                         for v in ((x * 7) % 256, (y * 3) % 256, (x ^ y) % 256, 255)))
        crushed = crush(img)
        self.assertTrue(icons.crushed(crushed))
        with self.assertRaises(Exception):
            Image.open(io.BytesIO(crushed)).load()
        self.assertEqual(icons.uncrush(crushed).convert("RGBA").tobytes(), img.tobytes())
        # Premultiplied alpha comes back straight.
        half = Image.new("RGBA", (4, 1), (100, 50, 200, 128))
        stored = Image.new("RGBA", (4, 1), tuple(v * 128 // 255 for v in (100, 50, 200)) + (128,))
        back = icons.uncrush(crush(stored))
        got, want = back.convert("RGBA").tobytes(), half.tobytes()
        self.assertTrue(all(abs(x - y) <= 2 for x, y in zip(got, want)), (got, want))
        # Small enough already, but still made a plain PNG.
        result, small = icons.shrink(crushed, icons.ICON)
        self.assertEqual(result, "smaller")
        self.assertEqual(Image.open(io.BytesIO(small)).width, icons.ICON)
        result, small = icons.shrink(crush(half), icons.ICON)
        self.assertEqual((result, Image.open(io.BytesIO(small)).width), ("smaller", 4))

    def test_screenshot_becomes_a_small_jpeg(self):
        result, small = icons.shrink(png(Image.new("RGB", (1290, 2796), (240, 240, 245))), 640)
        self.assertEqual((result, icons.kind(small)), ("smaller", "image/jpeg"))
        self.assertEqual(Image.open(io.BytesIO(small)).size, (295, 640))

    def test_custom_icons(self):
        name = icons.save_custom_icon(png(Image.new("RGB", (512, 512), (1, 2, 3))))
        self.assertEqual(len(name), 28)
        self.assertTrue(icons.custom_icon(name))
        self.assertIsNone(icons.custom_icon("../x.png"))
        with self.assertRaises(ValueError):
            icons.save_custom_icon(b"<svg>")


class Asked(http.server.BaseHTTPRequestHandler):
    hits = collections.Counter()
    colour, tags, down = (9, 9, 9), True, False      # of /icon…: what it is, whether it has an ETag, whether it fails

    def do_GET(self):
        Asked.hits[self.path] += 1
        if self.path.startswith("/busy"):
            self.send_response(429)
            self.send_header("Retry-After", "120")
            body = b""
        elif self.path.startswith("/page"):
            self.send_response(200)
            body = b"<!DOCTYPE html><html></html>"
        elif self.path.startswith("/icon") and not Asked.down:
            tag = '"%d"' % Asked.colour[0]
            same = Asked.tags and self.headers.get("If-None-Match") == tag
            self.send_response(304 if same else 200)
            if Asked.tags:
                self.send_header("ETag", tag)
            Asked.hits["same"] += same
            body = b"" if same else png(Image.new("RGB", (500, 500), Asked.colour))
        else:
            self.send_response(404)
            body = b""
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Unavailable(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Asked)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = "http://127.0.0.1:%d" % cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def get(self, path):
        return icons.get(store.client(), self.base + path, icons.ICON)

    def test_asked_once(self):
        for path, why in (("/gone.png", "HTTP 404"), ("/page.png", "not an image")):
            for _ in range(3):
                with self.assertRaises(ValueError) as e:
                    self.get(path)
                self.assertEqual(str(e.exception), why)
            self.assertEqual(Asked.hits[path], 1)
        # Asked for side by side (the page and the prefetch): once.
        errors = []

        def one():
            try:
                self.get("/gone2.png")
            except ValueError as e:
                errors.append(str(e))
        threads = [threading.Thread(target=one) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual((errors, Asked.hits["/gone2.png"]), (["HTTP 404"] * 8, 1))
        self.assertTrue(self.get("/icon.png"))
        self.assertTrue(self.get("/icon.png"))
        self.assertEqual(Asked.hits["/icon.png"], 1)

    def later(self, *paths):
        """A day has passed since the pictures at `paths` were asked for."""
        icons._looked.clear()
        for path in paths:
            for size in icons.SIZES:
                for p in (icons._path(self.base + path, size), icons._path(self.base + path, size) + icons.SEEN):
                    if os.path.exists(p):
                        old = time.time() - icons.AGAIN_KEPT - 60
                        os.utime(p, (old, old))

    def looked(self):
        end = time.monotonic() + 10
        while (icons._look or icons._looking.locked()) and time.monotonic() < end:
            time.sleep(0.01)

    def test_a_picture_changed_at_its_address(self):
        """Issue 159: a source's new icon under its old address never came."""
        self.addCleanup(lambda: (setattr(Asked, "colour", (9, 9, 9)), setattr(Asked, "tags", True),
                                 setattr(Asked, "down", False)))
        for tags in (True, False):
            path = "/icon-changes-%s.png" % tags
            url, hits = self.base + path, lambda: Asked.hits[path]
            Asked.tags, Asked.colour = tags, (9, 9, 9)
            first, big = self.get(path), icons.get(store.client(), url, icons.BIG)
            self.assertEqual(self.get(path), first)
            self.looked()
            self.assertEqual(hits(), 2, "not asked again the same day")
            # A day later: the one kept is shown at once, its address asked behind it, once.
            self.later(path)
            before = Asked.hits["same"]
            self.assertEqual([self.get(path), self.get(path)], [first, first])
            self.looked()
            self.assertEqual((hits(), Asked.hits["same"] - before, self.get(path)), (3, int(tags), first))
            self.assertNotIn(url, icons.changes()["new"])
            # Another picture there: shown the next time, at its other size too.
            Asked.colour = (200, 0, 0)
            self.later(path)
            self.get(path)
            self.looked()
            self.assertEqual(icons.changes()["new"][url], 1)
            self.assertNotEqual(self.get(path), first)
            self.assertNotEqual(icons.get(store.client(), url, icons.BIG), big)
            # An address that fails keeps the picture there is.
            new, Asked.down = self.get(path), True
            self.later(path)
            self.get(path)
            self.looked()
            Asked.down = False
            self.assertEqual((self.get(path), icons.changes()["new"][url]), (new, 1))

    def test_cleared(self):
        """Clear cache: every picture is asked for anew, by the web view too."""
        self.addCleanup(lambda: setattr(Asked, "colour", (9, 9, 9)))
        old, v = self.get("/icon-cleared.png"), icons.changes()["v"]
        with self.assertRaises(ValueError):
            self.get("/gone3.png")
        Asked.colour = (0, 200, 0)
        icons.clear()
        self.assertNotEqual(icons.changes()["v"], v)
        self.assertNotEqual(self.get("/icon-cleared.png"), old)
        with self.assertRaises(ValueError):
            self.get("/gone3.png")
        self.assertEqual(Asked.hits["/gone3.png"], 2)

    def test_what_is_seen_goes_with_its_picture(self):
        self.get("/icon-kept.png")
        self.get("/icon-dropped.png")
        icons.prune([self.base + "/icon-kept.png"])
        kept = icons._path(self.base + "/icon-kept.png", icons.ICON)
        self.assertEqual(sorted(os.listdir(os.path.dirname(kept))), sorted(
            [os.path.basename(kept), os.path.basename(kept) + icons.SEEN]))

    def test_a_busy_host_is_left_alone(self):
        self.addCleanup(icons._busy_hosts.clear)
        with self.assertRaises(ValueError) as e:
            self.get("/busy1.png")
        self.assertEqual(str(e.exception), "HTTP 429")
        with self.assertRaises(ValueError) as e:
            self.get("/busy2.png")
        self.assertEqual(str(e.exception), "127.0.0.1 is busy (HTTP 429)")
        self.assertEqual((Asked.hits["/busy1.png"], Asked.hits["/busy2.png"]), (1, 0))


if __name__ == "__main__":
    unittest.main()
