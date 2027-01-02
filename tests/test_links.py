"""BariStore's links (links.py) as the website's link maker (docs/links.html)
writes them, run as a-Shell runs them: every kind, readable and Base64, each
broken one said why. What the store makes of one (app.py): the plainest app
found once the sources were read, a source read and named before it is added,
a certificate's files checked before a password is asked. A link tapped while
BariStore runs: from a-Shell's log on an iPhone (its own command then ends
quietly), into the old window on an iPad.

    python3 -I tests/test_links.py"""

import base64
import datetime
import json
import os
import plistlib
import shlex
import sys
import threading
import time
import unittest
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import helpers  # noqa: E402
from baristore import app as app_mod, http, links, state, store, web  # noqa: E402
from baristore.sign import p12  # noqa: E402

# What docs/links.html made of each (its generator run in Chromium), with what each opens.
MADE = [
    ("ashell://baristore%20open%20source%20https%3A%2F%2Fexample.org%2Fapps.json",
     "source", ["https://example.org/apps.json"]),
    ("ashellplus://baristore%20open%20source.aHR0cHM6Ly9leGFtcGxlLm9yZy9hcHBzLmpzb24",
     "source", ["https://example.org/apps.json"]),
    ("ashell://baristore%20open%20source%20%27https%3A%2F%2Fraw.githubusercontent.com%2Fo%2Fr%2Fmain%2Fs.json"
     "%3Ftoken%3Da%252Fb%26v%3D2%27",
     "source", ["https://raw.githubusercontent.com/o/r/main/s.json?token=a%2Fb&v=2"]),
    ("ashellplus://baristore%20open%20source.aHR0cHM6Ly9yYXcuZ2l0aHVidXNlcmNvbnRlbnQuY29tL28vci9tYWluL3MuanNvbj90b2tl"
     "bj1hJTJGYiZ2PTI",
     "source", ["https://raw.githubusercontent.com/o/r/main/s.json?token=a%2Fb&v=2"]),
    ("ashell://baristore%20open%20source%20%27https%3A%2F%2Fxn--r8jz45g.jp%2F%25E3%2582%25BD%25E3%2583%25BC%25E3"
     "%2582%25B9.json%27",
     "source", ["https://xn--r8jz45g.jp/%E3%82%BD%E3%83%BC%E3%82%B9.json"]),
    ("ashellplus://baristore%20open%20source.aHR0cHM6Ly94bi0tcjhqejQ1Zy5qcC8lRTMlODIlQkQlRTMlODMlQkMlRTMlODIlQjkuanNvbg",
     "source", ["https://xn--r8jz45g.jp/%E3%82%BD%E3%83%BC%E3%82%B9.json"]),
    ("ashell://baristore%20open%20app%20com.kdt.livecontainer", "app", ["com.kdt.livecontainer"]),
    ("ashellplus://baristore%20open%20app.Y29tLmtkdC5saXZlY29udGFpbmVy", "app", ["com.kdt.livecontainer"]),
    ("ashell://baristore%20open%20sourceapp%20https%3A%2F%2Fexample.org%2Fapps.json%20org.example.app",
     "sourceapp", ["https://example.org/apps.json", "org.example.app"]),
    ("ashellplus://baristore%20open%20sourceapp.aHR0cHM6Ly9leGFtcGxlLm9yZy9hcHBzLmpzb24.b3JnLmV4YW1wbGUuYXBw",
     "sourceapp", ["https://example.org/apps.json", "org.example.app"]),
    ("ashell://baristore%20open%20certificate%20https%3A%2F%2Fexample.org%2Fkey.p12%20https%3A%2F%2Fexample.org%2F"
     "app.mobileprovision",
     "certificate", ["https://example.org/key.p12", "https://example.org/app.mobileprovision"]),
    ("ashellplus://baristore%20open%20certificate.aHR0cHM6Ly9leGFtcGxlLm9yZy9rZXkucDEy.aHR0cHM6Ly9leGFtcGxlLm9yZy9hcHAu"
     "bW9iaWxlcHJvdmlzaW9u",
     "certificate", ["https://example.org/key.p12", "https://example.org/app.mobileprovision"]),
    ("ashellmini://baristore%20open%20ipa%20https%3A%2F%2Fexample.org%2Fa.ipa", "ipa", ["https://example.org/a.ipa"]),
    ("ashell://baristore%20open%20sendcertificate.bXlhcHA6Ly9pbXBvcnQ_Y2VydD0kKEJBU0U2NF9DRVJUKSZwYXNzd29y"
     "ZD0kKFBBU1NXT1JEKQ",
     "sendcertificate", ["myapp://import?cert=$(BASE64_CERT)&password=$(PASSWORD)"]),
    ("ashell://baristore%20open%20sendpairing.bXlhcHA6Ly9pbXBvcnQ_cGFpcmluZz0kKEJBU0U2NF9QQUlSSU5HKQ",
     "sendpairing", ["myapp://import?pairing=$(BASE64_PAIRING)"]),
    ("ashell://baristore%20open%20sendboth.bXlhcHA6Ly9pbXBvcnQ_Y2VydD0kKEJBU0U2NF9DRVJUKSZwYXNzd29yZD0kKFB"
     "BU1NXT1JEKSZwYWlyaW5nPSQoQkFTRTY0X1BBSVJJTkcp",
     "sendboth", ["myapp://import?cert=$(BASE64_CERT)&password=$(PASSWORD)&pairing=$(BASE64_PAIRING)"]),
]


def command(link):
    """What a-Shell runs for a link on an iPhone (SceneDelegate's openURLContexts): what follows `scheme://`,
    decoded once, as a command line."""
    _, _, rest = link.partition(":")
    return urllib.parse.unquote(rest[2:] if rest.startswith("//") else rest)


def args_of(link):
    """The arguments `baristore open` gets, split as ios_system splits a command line."""
    words = shlex.split(command(link))
    assert words[:2] == ["baristore", "open"], words
    return words[2:]


def b64(text):
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


class Parse(unittest.TestCase):
    def test_every_link_the_site_makes(self):
        for link, kind, parts in MADE:
            self.assertEqual(links.read(args_of(link)), {"kind": kind, "parts": parts}, link)

    def test_broken_links_say_why(self):
        long = "https://example.org/" + "a" * links.MOST
        cases = [
            ([], "This link opens nothing."),
            (["source", "http://example.org/a.json"], "Links open https:// addresses only."),
            (["source", "https://u:p@example.org/a.json"], "Links open https:// addresses only."),
            (["source", "https://example.org:0/a.json"], "Links open https:// addresses only."),
            (["source", "https://example.org:x/a.json"], "Links open https:// addresses only."),
            (["source", "https://example.org/a b.json"], "Links open https:// addresses only."),
            (["source", "https://example.org/a\\b.json"], "Links open https:// addresses only."),
            (["source", "file:///etc/passwd"], "Links open https:// addresses only."),
            (["thing", "x"], "This link's kind is not known: thing."),
            (["thing.eA"], "This link's kind is not known: thing."),
            (["sourceapp", "https://example.org/a.json"], "This link is missing a part."),
            (["sourceapp.%s" % b64("https://example.org/a.json")], "This link is missing a part."),
            (["app", "a.b", "c.d"], "This link has a part too many."),
            (["source.%s.%s" % (b64("https://a.org/"), b64("https://b.org/"))], "This link has a part too many."),
            (["source.=="], "This link's Base64 is broken."),
            (["source.__4"], "This link's Base64 is broken."),        # not UTF-8
            (["source."], "This link's Base64 is broken."),
            (["source.a"], "This link's Base64 is broken."),
            (["source", long], "This link is too long."),
            (["source." + b64(long)], "This link is too long."),
            (["app", "com.example/app"], "This is not an app's identifier: com.example/app."),
            (["certificate", "https://example.org/k.p12", "https://example.org/k.p12"],
             "The certificate and its profile are the same file."),
        ]
        for args, error in cases:
            self.assertEqual(links.read(args), {"kind": "", "parts": [], "error": error}, args)

    def test_a_home_screen_icons_links(self):
        # home.py's: one identifier, in the readable form (links.html makes no such kind).
        self.assertEqual(links.read(["jit", "com.a.B-c"]), {"kind": "jit", "parts": ["com.a.B-c"]})
        self.assertEqual(links.read(["lcjit", "com.a"]), {"kind": "lcjit", "parts": ["com.a"]})
        self.assertEqual(links.read(["lcjit." + b64("com.a")]), {"kind": "lcjit", "parts": ["com.a"]})
        for args, error in ((["jit"], "This link is missing a part."), (["jit", "a.b", "c.d"], "This link has a part too many."),
                            (["lcjit", "a/b"], "This is not an app's identifier: a/b.")):
            self.assertEqual(links.read(args)["error"], error, args)

    def test_what_sidestore_hands_over(self):
        """SideStore's own steps (URLHandler, ExportCertificateDialog, ExportPairingFileHandler): the address it is
        given decoded twice, the file put in percent-encoded, the whole opened; a-Shell decodes it once."""
        def sidestore(address, placed):
            u = urllib.parse.urlsplit(address)
            value = urllib.parse.unquote(urllib.parse.unquote(u.query.partition("=")[2]))
            for k, v in placed.items():
                value = value.replace(k, v)
            self.assertNotIn(" ", value)
            return u.scheme, u.netloc, u.query.partition("=")[0], value
        key, file = "0123456789abcdef", base64.b64encode(bytes(range(256)) * 14).decode()
        self.assertIn("+", file)
        encoded = urllib.parse.quote(file, safe="")
        *to, back = sidestore(links.sidestore_url("certificate", key), {"$(BASE64_CERT)": encoded, "$(PASSWORD)": "12AB"})
        self.assertEqual(to, ["sidestore", "certificate", "callback_template"])
        link = {"kind": "sidestore", "parts": ["certificate", key, file, "12AB"]}
        self.assertEqual(links.read(args_of(back)), link)
        self.assertEqual(links.read(links.from_url(back)), link)
        self.assertEqual(links.again(link), link)
        *to, back = sidestore(links.sidestore_url("pairing", key), {})
        self.assertEqual(to, ["sidestore", "pairing", "urlname"])
        link["parts"] = ["pairing", key, file, ""]
        self.assertEqual(links.read(links.from_url(back + "://pairingFile?data=" + encoded)), link)
        self.assertEqual(links.again(link), link)
        for parts in ([], ["certificate"], ["pairing", key], ["other", key, file], ["pairing", "x", file],
                      ["pairing", key, "a b"], ["pairing", key, "QUJD" * links.HANDED_MOST]):
            self.assertEqual(links.read(["sidestore"] + parts)["kind"], "", parts[:2])

    def test_what_goes_to_another_app(self):
        cert, both = "myapp://import?c=$(BASE64_CERT)&p=$(PASSWORD)", "my.app+x://a/$(BASE64_CERT)/$(PASSWORD)#$(BASE64_PAIRING)"
        for kind, to in (("sendcertificate", cert), ("sendpairing", "myapp://p?$(BASE64_PAIRING)"), ("sendboth", both)):
            self.assertEqual(links.read(["%s.%s" % (kind, b64(to))]), {"kind": kind, "parts": [to]})
            self.assertEqual(links.again(links.read([kind, to]))["parts"], [to])
            self.assertEqual(links.read(links.from_url("ashell://baristore%%20open%%20%s.%s" % (kind, b64(to))))["parts"], [to])
        app = "The files can only go to an app's own address, such as myapp://."
        for scheme in ("https", "HTTP", "file", "data", "javascript", "mailto", "sms", "tel", "facetime-audio", "ashell",
                       "ashellplus", "x-safari-https", "1a", ""):
            self.assertEqual(links.read(["sendpairing", scheme + "://x?$(BASE64_PAIRING)"])["error"], app, scheme)
        for to in ("myapp:x?$(BASE64_PAIRING)", "$(BASE64_PAIRING)://x", "myapp://a b$(BASE64_PAIRING)", "myapp://a\\$(BASE64_PAIRING)",
                   "myapp://a\n$(BASE64_PAIRING)"):
            self.assertEqual(links.read(["sendpairing", to])["error"], app, to)
        for kind, to in (("sendpairing", "myapp://x"), ("sendpairing", cert), ("sendcertificate", both), ("sendboth", cert),
                         ("sendcertificate", "myapp://$(BASE64_CERT)"), ("sendpairing", "myapp://$(BASE64_PAIRING)$(OTHER)"),
                         ("sendpairing", "myapp://$(BASE64_PAIRING)$(")):
            self.assertEqual(links.read([kind, to])["error"], "This link does not say where in the address the files go.", to)
        self.assertEqual(links.filled("a://$(PASSWORD)?x=$(BASE64_CERT)", {links.CERT: "a+/=", links.PASSWORD: "p"}),
                         "a://p?x=a%2B%2F%3D")

    def test_an_address_as_the_link_maker_takes_it(self):
        self.assertEqual(links.url("https://example.org/a.json#top"), "https://example.org/a.json")
        self.assertEqual(links.url("https://example.org"), "https://example.org/")
        self.assertEqual(links.url("HTTPS://example.org:8443/a?b=c"), "https://example.org:8443/a?b=c")

    def test_again_from_another_process(self):
        link = links.read(["app", "com.kdt.livecontainer"])
        self.assertEqual(links.again(json.loads(json.dumps(link))), link)
        self.assertEqual(links.again({"kind": "app", "parts": ["a/b"]})["error"],
                         "This is not an app's identifier: a/b.")
        self.assertEqual(links.again({"kind": "", "parts": [], "error": "This link is too long."})["error"],
                         "This link is too long.")
        for d in (None, 7, {"kind": "app", "parts": [7]}, {}):
            self.assertEqual(links.again(d)["error"], "This link opens nothing.", d)


class FromUrl(unittest.TestCase):
    def test_appnest_and_module_links_coexist(self):
        for command, kind, parts in [
            ("openlc", "lcstart", ["org.example.guest"]),
            ("module", "module", ["add", "https://example.org/module.json"]),
            ("action", "action", ['[{"app":"org.example.guest"}]']),
        ]:
            with self.subTest(kind=kind):
                line = shlex.join(["baristore", command, *parts])
                address = "ashellmini://" + urllib.parse.quote(line, safe="")
                self.assertEqual(links.parse(links.from_url(address)), {"kind": kind, "parts": parts})

    def test_a_link_as_a_shell_opens_it(self):
        for link, kind, parts in MADE:
            self.assertEqual(links.read(links.from_url(link)), {"kind": kind, "parts": parts}, link)
        for scheme in ("ashell", "ashellmini", "ashellplus"):
            self.assertEqual(links.from_url("%s://baristore%%20open%%20sourceapp%%20https://example.org/a%%20b.json"
                                            "%%20com.example.app" % scheme),
                             ["sourceapp", "https://example.org/a", "b.json", "com.example.app"])
        # Decoded once, then split as a shell does: a quoted part, an apostrophe written %27.
        self.assertEqual(links.from_url("ashell://baristore%20open%20source%20%27https://example.org/a%20b.json%27"),
                         ["source", "https://example.org/a b.json"])
        self.assertEqual(links.from_url("ashell:baristore%20open%20app%20a.b"), ["app", "a.b"])
        self.assertEqual(links.from_url("ashell://baristore%20open%20app%20a%2520b"), ["app", "a%20b"])
        self.assertEqual(links.from_url("ashell://baristore open source.aHR0cHM6Ly9hLmIv"),
                         ["source.aHR0cHM6Ly9hLmIv"])
        for other in ("ashell://ls%20-l", "ashell://baristore%20open%20%27x", "https://baristore%20open%20x",
                      "ashell://baristore%20close%20x", "baristore open x", "", "nil", "ashell://baristore%20refresh",
                      "ashell://baristore%20openjit", "ashell://baristore%20openjit%20lc",
                      "ashell://baristore%20openjit%20a", "ashell://baristore%20openjit%20lc%20a%20b",
                      "ashell://baristore%20openjit%20%27x", "ashell://baristore%20log"):
            self.assertIsNone(links.from_url(other), other)

    def test_the_commands_of_a_home_screen_icon(self):
        # What home.py's profiles run (the words percent-encoded, joined by %20): the store itself, or JIT for an app.
        self.assertEqual(links.from_url("ashell://baristore"), {"do": "show"})
        self.assertEqual(links.from_url("ashellmini://baristore"), {"do": "show"})
        self.assertIsNone(links.from_url("ashell://baristore%20openjit%20com.a.B-c"))     # a Shortcut's command, not an icon's
        self.assertEqual(links.from_url("ashell://baristore%20open%20jit%20com.a.B-c"), ["jit", "com.a.B-c"])
        self.assertEqual(links.from_url("ashell://baristore%20open%20lcjit%20com.a"), ["lcjit", "com.a"])
        # home.py names the app it runs in: a-Shell's own scheme and a-Shell mini's (both take ashell).
        self.assertEqual(links.from_url("ashellplus://baristore"), {"do": "show"})
        self.assertEqual(links.from_url("ashellplus://baristore%20open%20jit%20com.a"), ["jit", "com.a"])
        self.assertEqual(links.from_url("ashellmini://baristore%20open%20lcjit%20com.a"), ["lcjit", "com.a"])


class Response:
    """An answer of store.get, with its body in pieces."""

    def __init__(self, body=b"", status=200):
        self.status, self.pieces, self.closed = status, [body[i:i + 1000] for i in range(0, len(body), 1000)], False
        self.length = None

    @property
    def ok(self):
        return 200 <= self.status < 300

    def chunk(self):
        return self.pieces.pop(0) if self.pieces else b""

    def content_length(self):
        return sum(len(p) for p in self.pieces) if self.length is None else self.length

    def read(self):
        return b"".join(iter(self.chunk, b""))

    def json(self):
        return json.loads(self.read())

    def close(self):
        self.closed = True


class Serving:
    """store.get played from `files` (address: body, an HTTP status, or an HttpError); each address asked kept."""

    def __init__(self, files):
        self.files, self.asked = files, []

    def __enter__(self):
        self.saved, store.get = store.get, self.get
        return self

    def __exit__(self, *exc):
        store.get = self.saved

    def get(self, c, url, accept):
        self.asked.append(url)
        f = self.files.get(url, 404)
        if isinstance(f, Exception):
            raise f
        if isinstance(f, int):
            return Response(status=f)
        return Response(f if isinstance(f, bytes) else json.dumps(f).encode())


def source_doc(name, *apps, identifier=""):
    return {"name": name, "identifier": identifier, "apps": [
        {"bundleIdentifier": b, "name": n, "version": "1", "downloadURL": "https://dl.example/%s.ipa" % n}
        for b, n in apps]}


def clear_sources():
    for name in ("sources.json", "defaults-seen", "catalog.json", "news.json"):
        try:
            os.remove(state.path(name))
        except OSError:
            pass
    import shutil
    shutil.rmtree(state.path("sources"), ignore_errors=True)
    store._errors.clear()
    store.save_sources([])


class Opened(unittest.TestCase):
    """What the store makes of a link, ready for the page."""

    @classmethod
    def setUpClass(cls):
        os.makedirs(state.home(), exist_ok=True)
        cls.app = app_mod.App()
        ident, _, _ = helpers.identity()
        cls.p12 = p12.pkcs12(ident.leaf, ident.key, "secret", "Test")

    def setUp(self):
        clear_sources()
        self.app.read_once.set()
        with self.app.lock:
            self.app.i["catalog"], self.app.i["sources"], self.app.i["link"] = [], [], None

    def ready(self, link, window=""):
        n = self.app.open_link(links.read(link) if isinstance(link, list) else link, window)
        until = time.monotonic() + 10
        while time.monotonic() < until:
            with self.app.lock:
                got = dict(self.app.i["link"])
            if got["step"] == "ready":
                self.assertEqual(got["id"], n)
                return got
            time.sleep(0.01)
        self.fail("the link was not made ready")

    def show(self, *docs):
        """Sources added and read: (address, doc) each."""
        with Serving(dict(docs)):
            for url, _ in docs:
                store.add(url)
        self.app.sources_changed()

    def test_an_app_opens_its_plainest_version(self):
        lc = "com.kdt.livecontainer"
        one, two = "https://one.example/s.json", "https://two.example/s.json"
        self.show((one, source_doc("One", (lc, "LiveContainer + SideStore"), ("a.b", "AB"))),
                  (two, source_doc("Two", (lc, "LiveContainer"))))
        got = self.ready(["app", lc])
        self.assertEqual((got["key"], got["app"], got.get("error", "")), (lc, "LiveContainer", ""))
        entry = next(a for a in self.app.i["catalog"] if a["key"] == got["key"])
        self.assertEqual(entry["versions"][got["version"]]["source_url"], two)
        # Apps that share the identifier are not guessed between (owner): each named with its source, the plainest
        # first; the page asks which opens.
        self.assertEqual([(c["app"], c["source"]) for c in got["choices"]],
                         [("LiveContainer", "Two"), ("LiveContainer + SideStore", "One")])
        self.assertEqual([entry["versions"][c["version"]]["source_url"] for c in got["choices"]], [two, one])
        self.assertNotIn("choices", self.ready(["app", "a.b"]))      # one app, one source: no question
        # The same name in both: the first source in the user's order, and each source a choice.
        self.show(("https://three.example/s.json", source_doc("Three", ("x.y", "XY"))),
                  ("https://four.example/s.json", source_doc("Four", ("x.y", "XY"))))
        got = self.ready(["app", "x.y"])
        entry = next(a for a in self.app.i["catalog"] if a["key"] == got["key"])
        self.assertEqual(entry["versions"][got["version"]]["source_url"], "https://three.example/s.json")
        self.app.order_sources(["https://four.example/s.json", "https://three.example/s.json", one, two])
        got = self.ready(["app", "x.y"])
        entry = next(a for a in self.app.i["catalog"] if a["key"] == got["key"])
        self.assertEqual(entry["versions"][got["version"]]["source_url"], "https://four.example/s.json")
        self.assertEqual(self.ready(["app", "no.such"])["error"], "None of your sources has this app: no.such.")

    def test_a_home_screen_icon_names_the_app_to_open_with_jit(self):
        from baristore import install, lcapps
        saved = install.installed()
        self.addCleanup(install.save_installed, saved)
        install.save_installed([install.Installed(bundle_id="com.a.b.TEAM", original_id="com.a.b", name="Ab")])
        lcapps.save("com.lc", [{"bundle_id": "Com.C.D", "folder": "D.app", "name": "Dee", "icon": ""}])
        self.addCleanup(lambda: os.remove(state.path("lc-apps.json")))
        got = self.ready(["jit", "com.a.b"])                 # as published: the installed one's identifier
        self.assertEqual((got["bundle_id"], got["name"], got.get("error", "")), ("com.a.b.TEAM", "Ab", ""))
        got = self.ready(["lcjit", "com.c.d"])
        self.assertEqual((got["bundle_id"], got["name"], got.get("error", "")), ("Com.C.D", "Dee", ""))
        self.assertEqual(self.ready(["jit", "com.nope"])["error"], "BariStore did not install com.nope.")
        self.assertEqual(self.ready(["lcjit", "com.nope"])["error"],
                         "LiveContainer does not have com.nope, or hides or locks it.")

    def test_an_app_waits_for_the_first_read(self):
        # Opened as BariStore starts: the sources are not read yet (E5).
        self.app.read_once.clear()
        n = self.app.open_link(links.read(["app", "a.b"]))
        self.assertEqual(self.app.i["link"]["step"], "reading")
        self.show(("https://one.example/s.json", source_doc("One", ("a.b", "AB"))))
        self.app.read_once.set()
        until = time.monotonic() + 10
        while self.app.i["link"]["step"] != "ready" and time.monotonic() < until:
            time.sleep(0.01)
        self.assertEqual((self.app.i["link"]["id"], self.app.i["link"]["key"]), (n, "a.b"))

    def test_a_source_read_before_it_is_added(self):
        url, other = "https://one.example/s.json", "https://www.ONE.example/s.json/"
        files = {url: source_doc("One", ("a.b", "AB"), ("c.d", "CD"), identifier="one.source")}
        with Serving(files) as served:
            got = self.ready(["source", url])
            self.assertEqual({k: got[k] for k in ("name", "apps", "url")}, {"name": "One", "apps": 2, "url": url})
            self.assertEqual(store.sources(), [])               # nothing added before the user says so
            added = self.app.link_add(got["id"])
            self.assertEqual(added, {"ok": True, "message": "One", "url": url})
            self.assertEqual(served.asked, [url])               # read once: for the question
        self.assertEqual([a["key"] for a in self.app.i["catalog"]], ["a.b", "c.d"])
        with self.assertRaises(app_mod.TaskError):
            self.app.link_add(got["id"])                        # once
        # Listed already, under another spelling, or by its identifier from another address.
        with Serving({}) as served:
            self.assertEqual(self.ready(["source", other])["have"], url)
            self.assertEqual(served.asked, [])
        with Serving({"https://mirror.example/s.json": files[url]}):
            got = self.ready(["source", "https://mirror.example/s.json"])
        self.assertEqual((got["have"], got["name"]), (url, "One"))
        self.app.link_done(got["id"])
        self.assertIsNone(self.app.i["link"])

    def test_a_source_and_its_app(self):
        url = "https://one.example/s.json"
        files = {url: source_doc("One", ("a.b", "AB"), ("x.y", "XY"))}
        with Serving(files):
            got = self.ready(["sourceapp", url, "a.b"])
            self.assertEqual((got["name"], got["app"]), ("One", "AB"))
            added = self.app.link_add(got["id"])
            self.assertEqual((added["message"], added["key"], added["app"], added["url"]), ("One", "a.b", "AB", url))
            # Two apps of one identifier in a source: the question names both (issue 187).
            files["https://dup.example/s.json"] = source_doc("Dup", ("d.e", "DE + Extra"), ("d.e", "DE"))
            self.assertEqual(self.ready(["sourceapp", "https://dup.example/s.json", "d.e"])["names"], ["DE", "DE + Extra"])
            self.assertEqual(self.ready(["sourceapp", url, "c.d"])["error"], "One does not offer this app: c.d.")
            got = self.ready(["sourceapp", url, "a.b"])
            self.assertEqual((got["have"], got["key"]), (url, "a.b"))
            files["https://two.example/s.json"] = source_doc("Two", ("x.y", "XY"))
            self.assertEqual(self.ready(["sourceapp", "https://two.example/s.json", "a.b"])["error"],
                             "Two does not offer this app: a.b.")

    def test_a_source_that_cannot_be_read(self):
        with Serving({"https://slow.example/s.json": http.HttpError("it did not answer in time", True),
                      "https://page.example/": {"hello": 1}}):
            self.assertEqual(self.ready(["source", "https://slow.example/s.json"])["error"],
                             "The source could not be read. It did not answer in time.")
            self.assertEqual(self.ready(["source", "https://page.example/"])["error"],
                             "The source could not be read. It is not an AltSource.")
            self.assertEqual(self.ready(["source", "https://gone.example/"])["error"],
                             "The source could not be read. It answered HTTP 404.")
        self.assertEqual(store.sources(), [])

    def test_a_broken_link_is_shown_with_its_error(self):
        got = self.ready(["thing"])
        self.assertEqual((got["kind"], got["error"]), ("", "This link's kind is not known: thing."))

    def test_a_modules_command_with_no_question(self):
        """Only a Shortcut's, and only where the user turned it on for that module; an action's is always asked."""
        from unittest.mock import patch
        from baristore import modules
        with patch.object(modules, "unasked", lambda mid: mid == "org.example.on"):
            for mid, shortcut, answer in (("org.example.on", True, True), ("org.example.on", False, False),
                                          ("org.example.off", True, False)):
                link = {"kind": "module", "parts": [mid, "go"], "unasked": shortcut}
                with patch.object(links, "steps", return_value=[]):
                    self.assertIs(self.ready(link)["unasked"], answer)
            with patch.object(links, "steps", return_value=[]):
                self.assertFalse(self.ready({"kind": "action", "parts": ["org.example.on"], "unasked": True})["unasked"])

    def test_a_certificate_and_a_pairing_file_sent(self):
        """Nothing goes out before the user's yes, which holds once; what goes is the .p12 its password opens and the
        pairing file, percent-encoded; neither the page's state nor the log has any of it."""
        from unittest.mock import Mock, patch
        from baristore import ashell, log
        from baristore.pairing import flow
        ident, _, _ = helpers.identity()
        app, opened, lines = self.app, [], []
        cert = Mock(der=ident.leaf, key=ident.key)
        record = Mock(remote_only_xml=lambda: b"<plist>+/?&</plist>")
        to = "myapp://in/$(BASE64_CERT)?p=$(PASSWORD)&f=$(BASE64_PAIRING)"
        with patch.object(flow, "load_record", lambda: None):
            self.assertEqual(self.ready(["sendpairing", "myapp://$(BASE64_PAIRING)"])["error"], "This device is not paired yet.")
        with patch.object(app_mod.enterprise, "load_all", lambda: []):
            self.assertEqual(self.ready(["sendcertificate", "myapp://$(BASE64_CERT)$(PASSWORD)"])["error"],
                             "Sign in to Apple first (Options › Apple ID).")
        with patch.object(flow, "load_record", lambda: record), patch.object(app, "team"), \
                patch.object(app, "signing_cert", lambda: cert), patch.object(app_mod, "log", lines.append), \
                patch.object(ashell, "open_url", lambda url, hidden: opened.append(url) or len(opened) == 1):
            got = self.ready(["sendboth", to])
            self.assertEqual((got["to"], got.get("error", ""), opened), ("myapp", "", []))
            title, job = app.link_send(got["id"])
            self.assertEqual((title, app_mod.ended(title, True)), ("Sending to myapp://", "Sent to myapp://"))
            with self.assertRaises(app_mod.TaskError):
                app.link_send(got["id"])                # once
            self.assertEqual(job(app), "Sent.")
            u = urllib.parse.urlsplit(opened[0])
            q = dict(urllib.parse.parse_qsl(u.query, strict_parsing=True))
            sent = base64.b64decode(urllib.parse.unquote(u.path[1:]), validate=True)
            self.assertEqual(p12.open_p12(sent, q["p"])[0], ident.leaf)
            self.assertEqual(base64.b64decode(q["f"], validate=True), record.remote_only_xml())
            with self.assertRaises(app_mod.TaskError) as e:
                app.link_send(self.ready(["sendboth", to])["id"])[1](app)
            self.assertEqual(str(e.exception), "No app opened myapp://. Is it installed?")
            other = self.ready(["ipa", "https://example.org/a.ipa"])
            with self.assertRaises(app_mod.TaskError):
                app.link_send(other["id"])
        said = "\n".join(lines) + json.dumps(app.i["task"], default=str) + json.dumps(app.i["link"], default=str)
        for secret in (q["p"], q["f"][:40], base64.b64encode(sent).decode()[:40], u.path[1:41]):
            self.assertNotIn(secret, said)

    def test_an_ipa(self):
        got = self.ready(["ipa", "https://example.org/a.ipa"])
        self.assertEqual(got["url"], "https://example.org/a.ipa")

    def test_a_certificate_checked_before_its_password(self):
        k, pr = "https://example.org/My%20Key.p12", "https://example.org/app.mobileprovision?x=1"
        prof = b"\x30\x80" + plistlib.dumps({"TeamIdentifier": ["ENTTEAM123"], "TeamName": "Example Corp",
                                             "ExpirationDate": datetime.datetime(2030, 1, 1)}) + b"\x00\x00"
        with Serving({k: self.p12, pr: prof}):
            got = self.ready(["certificate", k, pr])
        self.assertEqual({x: got[x] for x in ("team", "p12_name", "profile_name")},
                         {"team": "Example Corp", "p12_name": "My Key.p12", "profile_name": "app.mobileprovision"})
        self.assertEqual((base64.b64decode(got["p12"]), base64.b64decode(got["profile"])), (self.p12, prof))
        with open(os.path.join(helpers.ROOT, "baristore", "icon.png"), "rb") as f:
            png = f.read()
        cases = [({k: png, pr: prof}, "The certificate's file is not a .p12."),
                 ({k: self.p12, pr: png}, "The profile's file is not a provisioning profile."),
                 ({k: self.p12, pr: b"\x30\x80" + plistlib.dumps({"Name": "x"})},
                  "The profile's file is not a provisioning profile."),
                 ({pr: prof}, "The certificate could not be downloaded. It answered HTTP 404."),
                 ({k: self.p12}, "The profile could not be downloaded. It answered HTTP 404."),
                 ({k: http.HttpError("it could not connect", False), pr: prof},
                  "The certificate could not be downloaded. It could not be reached."),
                 ({k: b"\x30" * (app_mod.App.LINK_FILE_MOST + 1), pr: prof},
                  "The certificate's file is too big to be a .p12."),
                 ({k: self.p12, pr: b"\x30" * (app_mod.App.LINK_FILE_MOST + 1)},
                  "The profile's file is too big to be a provisioning profile.")]
        for files, error in cases:
            with Serving(files):
                self.assertEqual(self.ready(["certificate", k, pr]).get("error"), error)

    def test_an_ipa_downloaded_for_its_page(self):
        # Add IPA from an address (feature 8): downloaded into ipas/, the app read for its page.
        plist = plistlib.dumps({"CFBundleIdentifier": "org.example.demo", "CFBundleDisplayName": "Demo",
                                "CFBundleShortVersionString": "2.1", "CFBundleExecutable": "Demo"})
        ipa = os.path.join(helpers.scratch("ipa"), "demo.ipa")
        helpers.make_ipa(ipa, [("Payload/Demo.app/Info.plist", plist, 0o644), ("Payload/Demo.app/Demo", os.urandom(5000), 0o755)])
        with open(ipa, "rb") as f:
            data = f.read()
        url = "https://example.org/demo.ipa"
        with Serving({url: data, "https://example.org/picture.ipa": b"\x89PNG" + b"x" * 3000}):
            self.assertEqual(self.app.fetch_ipa(url), "Demo 2.1")
            added = self.app.snapshot()["added"]
            self.assertEqual({k: added[k] for k in ("url", "name", "bundle_id", "version", "size")},
                             {"url": url, "name": "Demo", "bundle_id": "org.example.demo", "version": "2.1",
                              "size": len(data)})
            with open(added["path"], "rb") as f:
                self.assertEqual(f.read(), data)
            self.assertEqual(os.path.dirname(added["path"]), state.path("ipas"))
            before = set(os.listdir(state.path("ipas")))
            for address, error in (("https://example.org/picture.ipa", "This file is not an IPA."),
                                   ("https://example.org/gone.ipa", "It answered HTTP 404.")):
                with self.assertRaises(Exception) as e:
                    self.app.fetch_ipa(address)
                self.assertEqual(str(e.exception), error)
            self.assertEqual(set(os.listdir(state.path("ipas"))), before)       # nothing kept
            self.assertEqual(self.app.snapshot()["added"]["id"], added["id"])
            # Cancel, heard between pieces; a download cut short.
            self.app.cancelled.set()
            with self.assertRaises(app_mod.TaskError) as e:
                self.app.fetch_ipa(url)
            self.assertEqual(str(e.exception), "Cancelled.")
            self.app.cancelled.clear()
            short = Response(data[:2000])
            short.length = len(data)
            store.get, saved = (lambda c, u, a: short), store.get
            try:
                with self.assertRaises(app_mod.TaskError) as e:
                    self.app.fetch_ipa(url)
            finally:
                store.get = saved
            self.assertTrue(str(e.exception).startswith("The download broke off"), e.exception)
            self.assertEqual(set(os.listdir(state.path("ipas"))), before)

    def test_only_the_newest_link_counts(self):
        self.app.read_once.clear()
        first = self.app.open_link(links.read(["app", "a.b"]))
        got = self.ready(["ipa", "https://example.org/a.ipa"])
        self.assertGreater(got["id"], first)
        self.app.read_once.set()
        for t in threading.enumerate():
            if t.name == "link":        # the first one's wait ends: it finds a newer link and makes nothing of its own
                t.join(10)
        self.assertEqual(self.app.i["link"]["id"], got["id"])
        self.assertIn("link", self.app.snapshot())
        self.assertNotIn("read", self.app.snapshot()["link"] or {})


class FakeBridge:
    on = True

    def __init__(self, ipad=False, windows=(), shows=()):
        self.is_ipad, self.shown_in, self.shows_page = ipad, list(windows), set(shows)
        self.moved = []
        self.moving = threading.Event()

    def ipad(self):
        return self.is_ipad

    def windows(self):
        return list(self.shown_in)

    def window_shows(self, window, url=""):
        return window in self.shows_page

    def to_window(self, show, close):
        self.moved.append((show, close))
        self.moving.set()
        return True


class Running(unittest.TestCase):
    """A link tapped while BariStore runs."""

    def setUp(self):
        self.app = app_mod.App()
        self.opened = []
        self.app.open_link = lambda link, window="": self.opened.append((link, window))

    def web(self, bridge):
        return web.Web(self.app, 0, "a" * 32, lambda: None, bridge)

    def test_an_ipads_link_in_the_old_window(self):
        link = links.read(["app", "a.b"])
        b = FakeBridge(ipad=True, windows=["old"])
        w = self.web(b)
        self.assertEqual(w.take_link(link, "new"), "there")
        self.assertEqual(self.opened, [(link, "")])
        self.assertTrue(b.moving.wait(10))
        self.assertEqual(b.moved, [("old", "new")])         # once its command ended
        # No window shows the page (its terminal in front): the link's own window shows it.
        b = FakeBridge(ipad=True)
        self.assertEqual(self.web(b).take_link(link, "new"), "here")
        self.assertEqual(self.opened[-1], (link, "new"))
        # The command's own window shows it (a window a-Shell gave back), or the window is not known: there.
        b = FakeBridge(ipad=True, windows=["new"], shows=["new"])
        self.assertEqual(self.web(b).take_link(link, "new"), "there")
        self.assertEqual(self.web(FakeBridge()).take_link(link, ""), "there")
        self.assertEqual(b.moved, [])           # no other window: nothing is moved


if __name__ == "__main__":
    unittest.main(verbosity=1)
