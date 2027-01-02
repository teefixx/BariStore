"""The page's languages (baristore/lang/<code>.json): every text the page
puts through t() or plural() is in every catalog, the catalogs hold the same
texts, each translation keeps its English's {0}… and <b>, and a count has
the plural forms of its language, and every text is used by the page or by
BariStore's own code. The website's (docs/lang/<code>.json):
every text it marks is in every catalog, with the same tags.

    python3 -I tests/test_lang.py"""

import html.parser
import json
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LANG = os.path.join(ROOT, "baristore", "lang")
# Intl.PluralRules' categories (CLDR) of each language.
FORMS = {"es": {"one", "many", "other"}, "pt": {"one", "many", "other"}, "fr": {"one", "many", "other"},
         "it": {"one", "many", "other"}, "nl": {"one", "other"}, "tr": {"one", "other"}, "ru": {"one", "few", "many", "other"},
         "ar": {"zero", "one", "two", "few", "many", "other"}, "vi": {"other"}, "zh": {"other"}, "zh-Hant": {"other"}, "ja": {"other"}}
# Whose nouns change with the count: a count is a set of forms there, never one text.
INFLECTED = {"es", "pt", "fr", "it", "nl", "ru", "ar"}


def page():
    """The page's own files (baristore/page), all of them in one text."""
    folder = os.path.join(ROOT, "baristore", "page")
    out = []
    for name in sorted(os.listdir(folder)):
        with open(os.path.join(folder, name), encoding="utf-8") as f:
            out.append(f.read())
    return "\n".join(out)


def page_keys(html):
    """The literal texts of t("…"), of what ask() and toast() put through tr() (a toast's own text when
    BariStore's answer has none too)
    (a sheet's title, message and button), and the counts of plural(n, "…")."""
    keys = set()
    for m in re.finditer(r'(?:(?<![\w.$])t\(|toast\((?:r\.message \|\| )?|\b(?:title|message|ok): ?)"((?:\\.|[^"\\])*)"', html):
        keys.add(json.loads('"%s"' % m.group(1)))
    keys.discard("")
    counts = {"{0} " + m.group(1) for m in re.finditer(r'plural\([^,()]+,\s*"([^"]+)"', html)}
    # timeLeft's: plural(n, unit + " left", …).
    counts |= {"{0} day left", "{0} hour left"}
    return keys, counts


def holes(text):
    return sorted(set(re.findall(r"\{\d\}", text)))


def bold(text):
    return re.findall(r"</?b>", text)


class Catalogs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalogs = {}
        for name in sorted(os.listdir(LANG)):
            with open(os.path.join(LANG, name), encoding="utf-8") as f:
                cls.catalogs[name[:-5]] = json.load(f)

    def test_the_page_offers_them(self):
        listed = re.search(r"const LANGUAGES = (\[.*?\]);", page(), re.S).group(1)
        codes = [c for c, _ in json.loads(listed)]
        self.assertEqual(codes[0], "en")
        self.assertEqual(sorted(codes[1:]), sorted(self.catalogs))
        self.assertEqual(set(self.catalogs), set(FORMS))

    def test_every_text_of_the_page(self):
        keys, counts = page_keys(page())
        self.assertGreater(len(keys), 300)
        for code, catalog in self.catalogs.items():
            self.assertEqual(sorted((keys | counts) - set(catalog)), [], code)
            for k in counts:
                self.assertNotIn(k, keys, "a count goes through plural(): %s" % k)

    def test_app_id_notes(self):
        """The tags My Apps and the Reuse list put by App IDs (app.label_app_ids), through tr()."""
        with open(os.path.join(ROOT, "baristore", "app.py"), encoding="utf-8") as f:
            src = f.read()
        body = src[src.index("def label_app_ids"):src.index("def save_team")]
        notes = {n.replace("%s", "{0}") for n in re.findall(r'"((?:used by|created under|under) [^"]*%s[^"]*|extension)"', body)}
        self.assertEqual(len(notes), 4, notes)
        for code, catalog in self.catalogs.items():
            self.assertEqual(sorted(notes - set(catalog)), [], code)

    def test_task_titles(self):
        """A task's title as it runs and as it ended (app.ENDS), through tr()."""
        with open(os.path.join(ROOT, "baristore", "app.py"), encoding="utf-8") as f:
            src = f.read()
        body = src[src.index("ENDS = ("):src.index("def ended")]
        titles = {t.replace("%s", "{0}") for t in re.findall(r'"([^"]+)"', body)}
        self.assertEqual(len(titles), 66, titles)
        for code, catalog in self.catalogs.items():
            self.assertEqual(sorted(titles - set(catalog)), [], code)

    def test_what_the_home_screen_says(self):
        """The steps, answer, errors and names of Add to Home Screen (app.add_home, home.profile, main.show_again),
        which no page text lists: each is in the sources and in every catalog."""
        said = ["Making the profile", "Opening Safari", "Waiting for Safari", "The browser did not open.",
                "The browser did not ask for the profile. Try again.",
                "Downloaded. In Settings, tap Profile Downloaded, then Install.",
                "BariStore is open in its other window.", "BariStore on the Home Screen", "{0} with JIT"]
        src = ""
        for name in ("app", "main", "home"):
            with open(os.path.join(ROOT, "baristore", name + ".py"), encoding="utf-8") as f:
                src += f.read()
        for text in said:
            self.assertIn('"%s"' % text, src)
            for code, catalog in self.catalogs.items():
                self.assertIn(text, catalog, code)

    def test_every_text_is_used(self):
        """No text stays in the catalogs that neither the page nor BariStore's Python says: a text is used when it
        is a string of the page's files, or of any module (a sentence of a longer text too, as tr() takes sentence
        by sentence; {0} and %s alike), or is one of those made or read at run time, named here."""
        import ast
        like = lambda s: re.sub(r"%[-0-9.]*[sdr]|\{\d?\}", "{}", s.replace("%%", "%"))
        said = []
        for folder, _, names in os.walk(os.path.join(ROOT, "baristore")):
            for name in names:
                if name.endswith(".py"):
                    with open(os.path.join(folder, name), encoding="utf-8") as f:
                        said += [like(n.value) for n in ast.walk(ast.parse(f.read()))
                                 if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        text = like(page())
        _, counts = page_keys(page())
        # Made as "%s %d%%", "Getting %d new profile%s" and "Revoke %s%s (%s)" are, or with a word filled in when
        # nothing better is known ("your Apple ID", "your trusted number", "this device"); the rest is what a source's own
        # data says (BariStore's source: the descriptions of the apps it lists, the warnings of a nightly).
        run_time = {"Sending {0}%", "Installing {0}%", "Getting 1 new profile", "Getting {0} new profiles",
                    "Revoke {0} ({1})", "Revoke {0}, until {1} ({2})",
                    "First trust your Apple ID in Settings › General › VPN & Device Management.",
                    "Apple is calling your trusted number: enter the code it reads out.",
                    "Enter the code Apple texted to your trusted number.",
                    "Nightly builds are pre-release and may be unstable.",
                    "The developers mark this build as outdated and recommend the nightly.",
                    "Sideload apps and refresh them on your device",
                    "An app store that installs and refreshes apps on the device itself over a loopback VPN. "
                    "BariStore gives it the pairing file and the signing certificate.",
                    "Run apps inside one container, with SideStore built in",
                    "LiveContainer with SideStore built in. BariStore gives the built-in SideStore the pairing file "
                    "and the signing certificate.",
                    "Run apps without installing them, beyond the 3-app limit",
                    "Runs apps inside one app, so a free Apple ID's limit of 3 apps and 10 App IDs no longer matters. "
                    "My Apps › LiveContainer › Give it the certificate turns on its JIT-less mode.",
                    "A second LiveContainer, to run two apps at once",
                    "LiveContainer's own second copy, as LiveContainer makes it: it shares LiveContainer's apps and "
                    "runs another one at the same time. Install LiveContainer first.",
                    "A third LiveContainer, to run three apps at once",
                    "LiveContainer's own third copy, as LiveContainer makes it: it shares LiveContainer's apps and "
                    "runs another one at the same time. Install LiveContainer first.",
                    "The original alternative app store",
                    "The original alternative app store. BariStore gives it the pairing file and the signing certificate."}
        unused = []
        for key in self.catalogs["tr"]:
            alike, quoted = like(key), like(json.dumps(key, ensure_ascii=False)[1:-1])
            noun = re.match(r"\{\} (.*)$", alike)      # a count: plural(n, "noun")
            if (key in counts or key in run_time or quoted in text or alike in text or any(alike in s for s in said)
                    or noun and (noun.group(1) in text or any(noun.group(1) in s for s in said))):
                continue
            unused.append(key)
        self.assertEqual(unused, [])

    def test_what_is_looked_up_by_name(self):
        """The words the page keeps in tables and puts through t() later (Appearance's, JIT scripts'), which
        test_every_text_of_the_page does not see."""
        src = page()
        words = []
        for table in ("THEMES", "SCRIPT_ABOUT"):
            body = re.search(r"const %s = \{(.*?)\};" % table, src, re.S).group(1)
            words += re.findall(r':\s*"((?:\\.|[^"\\])*)"', body)
        self.assertEqual(len(words), 7, words)
        for code, catalog in self.catalogs.items():
            self.assertEqual(sorted(set(words) - set(catalog)), [], code)

    def test_alike(self):
        first = set(self.catalogs["tr"])
        for code, catalog in self.catalogs.items():
            self.assertEqual(sorted(set(catalog) ^ first), [], code)

    def test_translations(self):
        for code, catalog in self.catalogs.items():
            for key, value in catalog.items():
                where = "%s: %r" % (code, key)
                if isinstance(value, str):
                    self.assertTrue(value, where)
                    self.assertEqual(holes(value), holes(key), where)
                    self.assertEqual(bold(value), bold(key), where)
                    continue
                self.assertIsInstance(value, dict, where)
                self.assertIn("other", value, where)
                self.assertLessEqual(set(value), FORMS[code], where)
                for form, text in value.items():
                    self.assertTrue(text, where)
                    # Arabic says one and two in words ("تطبيق واحد", "تطبيقان").
                    left_out = code == "ar" and form in ("one", "two")
                    want = [h for h in holes(key) if h != "{0}"] if left_out and "{0}" not in text else holes(key)
                    self.assertEqual(holes(text), want, "%s %s" % (where, form))
                    self.assertEqual(bold(text), bold(key), where)

    def test_whats_new(self):
        """Every version's news in every language, sentence for sentence."""
        with open(os.path.join(ROOT, "baristore", "changes.json"), encoding="utf-8") as f:
            for version, notes in json.load(f).items():
                self.assertEqual(set(notes), set(self.catalogs) | {"en"}, version)
                self.assertEqual({len(v) for v in notes.values()}, {len(notes["en"])}, version)

    def test_counts(self):
        counted = {k for catalog in self.catalogs.values() for k, v in catalog.items() if isinstance(v, dict)}
        _, counts = page_keys(page())
        self.assertLessEqual(counts, counted)
        for code in INFLECTED:
            for k in counted:
                self.assertIsInstance(self.catalogs[code][k], dict, "%s: %r" % (code, k))
        for k in counted:
            self.assertIn("{0}", k)

    def test_every_error_of_a_task(self):
        """What a task raises for the page and a command to show, and the
        texts app.py keeps as constants, sentence by sentence through tr()
        (E14: no error half in English). A cause that starts in lower case
        goes to the log, or after a colon of a text that is here."""
        import ast
        known = set(self.catalogs["tr"])
        shaped = [re.compile("".join(r"[\s\S]+?" if re.fullmatch(r"\{\d\}", p) else re.escape(p)
                                     for p in re.split(r"(\{\d\})", k)) + r"\Z") for k in known if holes(k)]

        def missing(text):
            n = iter(range(9))
            text = re.sub(r"%[-0-9.]*[sdr]", lambda m: "{%d}" % next(n), text).strip()
            if text in known or any(p.match(text) for p in shaped):
                return []
            # A {0} that stands for a whole sentence of its own (store.why's) is one too.
            return [s for s in re.split(r'(?<=[.!?])\s+(?=[A-Z"({])|(?<=\{\d\})\s+(?=[A-Z])', text)
                    if not re.fullmatch(r"[{}\d\s]*", s)
                    and s not in known and not any(p.match(s) for p in shaped)]

        found, left = 0, []
        for name in ("app", "store", "update", "links", "enterprise", "devices"):
            with open(os.path.join(ROOT, "baristore", name + ".py"), encoding="utf-8") as f:
                tree = ast.parse(f.read())
            texts = []
            for node in ast.walk(tree):
                if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and node.exc.args:
                    arg = node.exc.args[0]
                    arg = arg.left if isinstance(arg, ast.BinOp) and isinstance(arg.op, ast.Mod) else arg
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        texts.append((node.lineno, arg.value))
            if name == "app":
                from baristore.apple import anisette, gsa
                from baristore.device import session
                texts += [(0, v) for k, v in vars(session).items() if k.isupper() and isinstance(v, str) and " " in v]
                texts.append((0, str(gsa.RequestRefused("{0}"))))
                texts += [(0, s) for s in (anisette.NO_ANSWER, anisette.NO_USE, anisette.ALONE_NO_ANSWER,
                                           anisette.ALONE_NO_USE)]
                texts += [(node.lineno, node.value.value) for node in tree.body if isinstance(node, ast.Assign)
                          and all(isinstance(t, ast.Name) and t.id.isupper() for t in node.targets)
                          and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
                          and " " in node.value.value]
            for line, text in texts:
                if re.match(r"[A-Z]|%s ", text):
                    found += 1
                    left += ["%s.py:%d %s" % (name, line, s) for s in missing(text)]
        self.assertGreater(found, 80)
        self.assertEqual(left, [])


class Answers(unittest.TestCase):
    """A command's one line in the page's language (texts.py), as a Shortcut shows it."""
    def test_english_overrides_the_device(self):
        import sys
        from unittest.mock import patch
        sys.path.insert(0, ROOT)
        from baristore import app, texts
        with patch.object(texts.state, "settings", return_value={"language": "en"}), \
                patch.object(texts.ashell, "languages", return_value=["ru"]), \
                patch.object(app.install, "installed", return_value=[]):
            report = app.Report()
            report.ok = ["a", "b"]
            self.assertEqual(report.line(), "2 apps refreshed.")
            self.assertEqual(texts.language_of(["en-US", "ja"]), "en")

    def test_in_the_page_language(self):
        import sys
        sys.path.insert(0, ROOT)
        from baristore import app, texts
        failing = app.ended("Refreshing all apps", False)
        # A task's title as it ended, by its title as it ran (owner, 1.4.0-alpha.1).
        self.assertEqual([app.ended(t, True) for t in ("Installing LiveContainer", "Pairing file", "Updating BariStore",
                                                       "Updating UTM", "Something else")],
                         ["LiveContainer installed", "Pairing file sent", "BariStore updated", "UTM updated", "Something else"])
        self.assertEqual(app.ended("LiveContainer to LiveContainer", False), "Couldn't send LiveContainer to LiveContainer")
        self.assertEqual(texts.sentences(failing, "Not on Wi-Fi. Join Wi-Fi and try again.", code="en"),
                         "Couldn't refresh the apps. Not on Wi-Fi. Join Wi-Fi and try again.")
        self.assertEqual(texts.sentences(failing, "Not on Wi-Fi. Join Wi-Fi and try again.", code="tr"),
                         "Uygulamalar yenilenemedi. Wi-Fi'da değilsiniz. Wi-Fi'a katılın ve yeniden deneyin.")
        # Several keys in one text: the longest run of sentences that is a key, else the sentence alone.
        tr = "Loopback VPN bağlı değil. Bağlayın ve yeniden deneyin."
        self.assertEqual(texts.tr("The loopback VPN is not connected. Connect it and try again. "
                                  "You can turn off Airplane Mode now.", "tr"), tr + " Artık Uçak Modu'nu kapatabilirsiniz.")
        self.assertEqual(texts.tr("Something new. You can turn off Airplane Mode now.", "tr"),
                         "Something new. Artık Uçak Modu'nu kapatabilirsiniz.")
        self.assertEqual(texts.tr("Join Wi-Fi and try again. Join Wi-Fi and try again.", "tr"),
                         "Wi-Fi'a katılın ve yeniden deneyin. Wi-Fi'a katılın ve yeniden deneyin.")
        self.assertEqual(texts.tr("The loopback VPN is not connected. Connect it and try again.", "tr"), tr)
        self.assertEqual(texts.tr("Join Wi-Fi, or continue on mobile data.", "ja"), "Wi-Fiに接続するか、モバイルデータ通信で続けてください。")
        self.assertEqual(texts.tr("Valid for 6 days.", "ru"), "Срок действия: 6 дней.")
        self.assertEqual(texts.tr("JIT enabled for Dolphin", "tr"), "Dolphin için JIT açıldı")
        self.assertTrue(texts.sentences("Couldn't pair", "Cancelled.", code="ja").endswith("。"))
        self.assertEqual(texts.language_of(["zh-TW", "en"]), "zh-Hant")
        self.assertEqual(texts.language_of(["de-DE", "tr-TR"]), "tr")
        self.assertEqual(texts.language_of(["vi-VN", "en"]), "vi")
        self.assertEqual(texts.tr("2 apps refreshed.", "vi"), "Đã làm mới 2 ứng dụng.")
        self.assertEqual([texts.plural_form("ru", n) for n in (1, 3, 5, 11, 21)], ["one", "few", "many", "many", "one"])

    def test_every_answer(self):
        with open(os.path.join(ROOT, "baristore", "main.py"), encoding="utf-8") as f:
            src = f.read()
        said = {t.replace("%s", "{0}") for t in re.findall(r'texts\.sentences\([^"]*"([^"]+\.)"', src)}
        self.assertEqual(len(said), 5, said)
        for name in os.listdir(LANG):
            with open(os.path.join(LANG, name), encoding="utf-8") as f:
                self.assertEqual(sorted(said - set(json.load(f))), [], name)


def site_keys(src):
    """What a page of the website looks up: each [data-t] element's inner HTML
    (spaces made single), each [data-ta] attribute, the title, its script's
    t("…") and the screens' captions."""
    starts = [0]
    for line in src.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    keys, stack = set(), []

    class Marked(html.parser.HTMLParser):
        def at(self):
            line, column = self.getpos()
            return starts[line - 1] + column

        def handle_starttag(self, tag, attrs):
            a = dict(attrs)
            if "data-ta" in a:
                keys.add(a[a["data-ta"]])
            if tag not in ("img", "br", "input", "meta", "link", "source"):
                stack.append((tag, self.at() + len(self.get_starttag_text()) if "data-t" in a else None))

        def handle_endtag(self, tag):
            while stack:
                name, start = stack.pop()
                if name == tag:
                    if start is not None:
                        keys.add(re.sub(r"\s+", " ", src[start:self.at()]).strip())
                    return

    Marked(convert_charrefs=False).feed(src)
    keys.add(re.search(r"<title>(.*?)</title>", src).group(1))
    script = src[src.index("<script>"):]
    keys |= set(re.findall(r'(?<![\w.])t\("([^"]+)"\)', script))
    for captions in re.findall(r"const captions = (\[.*?\]);", script):
        keys |= set(json.loads(captions))
    return keys


class Website(unittest.TestCase):
    def test_catalogs(self):
        pages = {}
        for name in ("index.html", "news.html", "docs.html", "site.js"):
            with open(os.path.join(ROOT, "docs", name), encoding="utf-8") as f:
                pages[name] = f.read()
        src = pages.pop("site.js")
        keys = set().union(*(site_keys(html) for html in pages.values()))
        self.assertGreater(len(keys), 100)
        listed = json.loads(re.search(r"const LANGUAGES = (\[.*?\]);", src, re.S).group(1))
        self.assertEqual(listed, json.loads(re.search(r"const LANGUAGES = (\[.*?\]);", page(), re.S).group(1)))
        folder = os.path.join(ROOT, "docs", "lang")
        self.assertEqual(sorted(os.listdir(folder)), sorted(c + ".json" for c, _ in listed[1:]))
        for code, _ in listed[1:]:
            with open(os.path.join(folder, code + ".json"), encoding="utf-8") as f:
                catalog = json.load(f)
            self.assertEqual(sorted(set(catalog) ^ keys), [], code)
            for key, value in catalog.items():
                self.assertTrue(value.strip(), "%s: %r" % (code, key))
                self.assertEqual(sorted(re.findall(r"<[^>]+>", value)), sorted(re.findall(r"<[^>]+>", key)), "%s: %r" % (code, key))


if __name__ == "__main__":
    unittest.main(verbosity=1)
