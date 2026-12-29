"""What the store says outside its page in the page's language: a
command's one line, which a Shortcut gets as its result and can show as a
notification (owner, 1.4.0-alpha.1: "yenilenemedi, Wi-Fi bağlı değil").
The page's catalogs (lang/), read as the page reads them: the whole text,
else a key with {0}…, else sentence by sentence; what has no key stays
English."""
import functools
import json
import os
import re

from . import ashell, state

FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lang")


@functools.lru_cache(maxsize=None)
def codes():
    """The languages the package has (its files do not change while it runs)."""
    try:
        return ("en",) + tuple(sorted(n[:-5] for n in os.listdir(FOLDER) if n.endswith(".json")))
    except OSError:
        return ("en",)


def language_of(tags):
    """The first of `tags` (best first) BariStore speaks, as the page's
    languageOf: Chinese of Taiwan, Hong Kong and Macau, or marked Hant, is
    Traditional; "en" when none."""
    have = codes()
    for tag in tags:
        low = str(tag).lower().replace("_", "-")
        if re.match(r"zh-(hant|tw|hk|mo)(-|$)", low):
            return "zh-Hant"
        if low.split("-")[0] in have:
            return low.split("-")[0]
    return "en"


def language():
    """The one chosen in Options, else the device's."""
    chosen = state.settings().get("language")
    return chosen if chosen in codes() else language_of(ashell.languages())


@functools.lru_cache(maxsize=None)
def _catalog(code):
    if code == "en":
        return {}, []
    try:
        with open(os.path.join(FOLDER, code + ".json"), encoding="utf-8") as f:
            catalog = json.load(f)
    except (OSError, ValueError):
        return {}, []
    patterns = []
    for key in catalog:
        if not re.search(r"\{\d\}", key):
            continue
        order, parts = [], []
        for part in re.split(r"(\{\d\})", key):
            if re.fullmatch(r"\{\d\}", part):
                order.append(int(part[1]))
                parts.append(r"([\s\S]+?)")
            else:
                parts.append(re.escape(part))
        patterns.append((re.compile("".join(parts) + r"\Z"), order, key, len(re.sub(r"\{\d\}", "", key))))
    patterns.sort(key=lambda p: -p[3])      # the most particular first
    return catalog, patterns


def plural_form(code, n):
    """The CLDR plural form of the integer `n` in `code` (the forms the
    catalogs give)."""
    if code in ("ja", "vi", "zh", "zh-Hant"):
        return "other"
    if code in ("fr", "pt"):
        return "one" if n in (0, 1) else "other"
    if code == "ru":
        if n % 10 == 1 and n % 100 != 11:
            return "one"
        return "few" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else "many"
    if code == "ar":
        return {0: "zero", 1: "one", 2: "two"}.get(n) or ("few" if 3 <= n % 100 <= 10 else
                                                          "many" if 11 <= n % 100 <= 99 else "other")
    return "one" if n == 1 else "other"


def _one(text, code):
    catalog, patterns = _catalog(code)
    v = catalog.get(text)
    if isinstance(v, str) and v:
        return v
    for regex, order, key, _ in patterns:
        m = regex.match(text)
        # What stands for {0}… is a name or a number, never a sentence.
        if not m or any(re.search(r'[.!?]\s+[A-Z"(]', a) for a in m.groups()):
            continue
        args = {n: m.group(i + 1) for i, n in enumerate(order)}
        to = catalog[key]
        if isinstance(to, dict):
            try:
                to = to.get(plural_form(code, int(args.get(0, ""))), to.get("other"))
            except ValueError:
                to = to.get("other")
        if isinstance(to, str) and to:
            return re.sub(r"\{(\d)\}", lambda h: args.get(int(h.group(1)), h.group(0)), to)
    return None


def tr(text, code=None):
    """`text` in `code` (the store's language when None)."""
    code = code or language()
    text = str(text or "")
    if code == "en" or not text:
        return text
    whole = _one(text, code)
    if whole is not None:
        return whole
    # From each sentence the longest run of sentences that is a key, else the sentence alone.
    bits = re.split(r'(?<=[.!?])(\s+)(?=[A-Z"(])', text)
    out, i = [], 0
    while i < len(bits):
        end = len(bits) - 1 - (len(bits) - 1 - i) % 2
        found = None
        while end >= i and found is None:
            found = _one("".join(bits[i:end + 1]), code)
            end -= 2
        end += 2
        out.append(found or bits[i])
        if end + 1 < len(bits):
            out.append(bits[end + 1])
        i = end + 2
    # Chinese and Japanese put no space after their 。
    return "".join("" if i % 2 and p == " " and re.search(r"[。！？]$", out[i - 1]) else p for i, p in enumerate(out))


def sentences(*texts, code=None):
    """Sentences in one line, each ended as its language ends one."""
    code = code or language()
    cjk = code in ("ja", "zh", "zh-Hant")
    out = []
    for text in texts:
        text = tr(text, code).strip()
        if text and text[-1] not in ".!?。！？":
            text += "。" if cjk else "."
        out.append(text)
    return ("" if cjk else " ").join(out)


def say(key, *args, code=None):
    """The catalog's sentence `key` with `args` (already in the language)
    for its {0}…; a count's form by {0}. For a line put together of parts
    that are each translated (a refresh's: S31), where matching the whole
    could not tell a reason from a name."""
    code = code or language()
    to = _catalog(code)[0].get(key) or key
    if isinstance(to, dict):
        try:
            to = to.get(plural_form(code, int(args[0])), to.get("other")) or key
        except (IndexError, ValueError):
            to = to.get("other") or key
    return re.sub(r"\{(\d)\}", lambda h: str(args[int(h.group(1))]) if int(h.group(1)) < len(args) else h.group(0), to)


def clauses(first, second, code=None):
    """Two sentences as one, joined by the language's comma (S31: "3 apps
    refreshed, valid for 6 days."): the first's end mark left off, the
    second's first letter small where letters have a case."""
    code = code or language()
    first = re.sub(r"[.!?。！？]+$", "", first.strip())
    comma = "，" if code in ("zh", "zh-Hant") else "、" if code == "ja" else "، " if code == "ar" else ", "
    second = second.strip()
    if code not in ("ja", "zh", "zh-Hant", "ar") and second[:1].isupper():
        second = second[0].lower() + second[1:]
    return first + comma + second


def listed(groups, code=None):
    """Names with why, in the language's marks: [(names, why)] as
    "A, B (why); C (why)"; `why` already in the language, its end mark left
    off (a sentence in brackets)."""
    code = code or language()
    cjk, ar = code in ("ja", "zh", "zh-Hant"), code == "ar"
    comma, semi = ("、", "；") if cjk else ("، ", "؛ ") if ar else (", ", "; ")
    out = []
    for names, why in groups:
        why = re.sub(r"[.!?。！？]+$", "", why.strip())
        names = comma.join(names)
        out.append(("%s（%s）" if cjk else "%s (%s)") % (names, why) if why else names)
    return semi.join(out)
