"""BariStore's links: `ashell://baristore%20open%20…` as the website's link
maker (docs/links.html) writes them, read and checked here.

    {ashell|ashellmini|ashellplus}://baristore%20open%20<kind>%20<part>[%20<part>]
    {ashell|ashellmini|ashellplus}://baristore%20open%20<kind>.<base64url>[.<base64url>]

a-Shell takes what follows `scheme://` and decodes it once (SceneDelegate's
openURLContexts), then runs it as a command, whose arguments ios_system
splits as a shell does: a part with punctuation comes in single quotes, its
own apostrophes written %27. The kinds: `source` (an AltSource's address),
`app` (an app's identifier), `sourceapp` (both), `ipa` (an IPA's address),
`certificate` (a .p12's address and its profile's), and the Home Screen
icons' (home.py) `jit` and `lcjit` (an installed app's identifier, or
LiveContainer's, to open with JIT); `sendcertificate`, `sendpairing` and
`sendboth` (another app's address, which BariStore opens with the .p12 and
its password, the pairing file, or both in place of SideStore's placeholders:
`template`, `filled`); `sidestore`, SideStore's answer to
BariStore's own question (`sidestore_url`), is taken only while one waits. Addresses are https://
only, with no user, no port 0, no space or backslash, no fragment; each part
is 4096 characters at most, so is its Base64url. Nothing is added or
installed from a link: the page asks first, naming what (feature 9); JIT
installs nothing, and tapping the icon is the ask.

On an iPhone a-Shell runs a link's command in the window's own queue, after
the command that runs there: with BariStore running, it waits until
BariStore quits. So the bridge takes the link from a-Shell's own handler
(S28, `from_url`): the store opens it at once and no command is queued. So
it does for `baristore` alone, BariStore's own Home Screen icon: the store is
in front already."""

import base64
import binascii
import re
import shlex
import json
import urllib.parse

from . import home
from .log import line as log

KINDS = {"module": ("id", "id"), "action": ("json",), "source": ("url",), "app": ("id",), "sourceapp": ("url", "id"), "ipa": ("url",),
         "certificate": ("url", "url"), "jit": ("id",), "lcjit": ("id",),
         "sendcertificate": ("to",), "sendpairing": ("to",), "sendboth": ("to",)}
CERT, PASSWORD, PAIRING = "$(BASE64_CERT)", "$(PASSWORD)", "$(BASE64_PAIRING)"
SENDS = {"sendcertificate": {CERT, PASSWORD}, "sendpairing": {PAIRING}, "sendboth": {CERT, PASSWORD, PAIRING}}
# Not an app that asked: the web, a message, a page of the browser's own, or a command a-Shell would run.
NOT_APPS = re.compile(r"https?|wss?|s?ftp|file|data|javascript|about|blob|mailto|sms|imessage|tel|telprompt|facetime.*|ashell.*|"
                      r"x-web-search|x-safari-.*")
KINDS["lcstart"] = ("id",)  # AppNest guest without JIT
MOST = 4096
HANDED_MOST = 1 << 16       # SideStore's certificate or pairing file, in Base64
ID = re.compile(r"[A-Za-z0-9._-]+")


class LinkError(Exception):
    """Why a link cannot be opened, in a sentence the page translates (E7, E14)."""


def url(value):
    """An address as the link maker allows it (its `url`), without its fragment."""
    value = value.strip()
    if any(c.isspace() or c == "\\" for c in value):
        raise LinkError("Links open https:// addresses only.")
    try:
        u = urllib.parse.urlsplit(value)
        port = u.port
    except ValueError:
        raise LinkError("Links open https:// addresses only.")
    if u.scheme.lower() != "https" or not u.hostname or u.username is not None or u.password is not None or port == 0:
        raise LinkError("Links open https:// addresses only.")
    return urllib.parse.urlunsplit((u.scheme, u.netloc, u.path or "/", u.query, ""))


def identifier(value):
    if not ID.fullmatch(value):
        raise LinkError("This is not an app's identifier: %s." % value[:80])
    return value


def template(kind, value):
    """The address of an app that gets what `kind` sends: a scheme of an app's own, with each of the kind's placeholders
    and no other."""
    scheme, sep, rest = value.partition("://")
    if not sep or not re.fullmatch(r"[A-Za-z][A-Za-z0-9+.-]*", scheme) or NOT_APPS.fullmatch(scheme.lower()) \
            or re.search(r"[\s\\\x00-\x1f\x7f]", value):
        raise LinkError("The files can only go to an app's own address, such as myapp://.")
    if set(re.findall(r"\$\([^)]*\)?", rest)) != SENDS[kind]:
        raise LinkError("This link does not say where in the address the files go.")
    return value


def filled(address, values):
    """A `template` with what it asks for, each percent-encoded."""
    for name, value in values.items():
        address = address.replace(name, urllib.parse.quote(value, safe=""))
    return address


def _unbase64(part):
    if len(part) > MOST:
        raise LinkError("This link is too long.")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", part):
        raise LinkError("This link's Base64 is broken.")
    try:
        text = base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)).decode("utf-8")
    except (binascii.Error, ValueError, UnicodeDecodeError):
        raise LinkError("This link's Base64 is broken.")
    return text


def steps(kind, parts):
    if kind == "module":
        return [{"module": url(parts[1])}] if parts[0] == "add" else [{"command": [identifier(x) for x in parts]}]
    try:
        data = json.loads(parts[0])
        if not isinstance(data, list) or not 1 <= len(data) <= 12:
            raise ValueError
        result = []
        for i, d in enumerate(data):
            if not isinstance(d, dict) or len(d) != 1:
                raise ValueError
            k, v = next(iter(d.items()))
            if k not in ("module", "source", "ipa", "app") or not isinstance(v, str) or not v:
                raise ValueError
            if k in ("ipa", "app") and i != len(data) - 1:
                raise ValueError
            result.append({k: identifier(v) if k == "app" else url(v)})
        return result
    except (ValueError, RecursionError):
        raise LinkError("This link cannot be opened.")


def sidestore_url(what, key):
    """The address that has SideStore hand over its `what` ("certificate": its .p12 and password, "pairing": its
    pairing file) by opening `baristore open sidestore what key x?data=…` (its URLHandler). It decodes the address it
    is given to open twice, and adds `://pairingFile?data=…` to a pairing file's itself."""
    back = home.address(["baristore", "open", "sidestore", what, key, ""]) + "/x"
    twice = lambda text: urllib.parse.quote(urllib.parse.quote(text, safe=""), safe="")
    if what == "certificate":
        return "sidestore://certificate?callback_template=" + twice(back + "?data=$(BASE64_CERT)%20$(PASSWORD)")
    return "sidestore://pairing?urlname=" + twice(back)


def handed(parts):
    """What SideStore answered: [what, key, the file in Base64, its password]."""
    what, key, data, password = (parts + [""] * 4)[:4]
    data = data.rpartition("data=")[2]
    if what not in ("certificate", "pairing") or not re.fullmatch(r"[0-9a-f]{16}", key) or len(parts) > 4 \
            or not 0 < len(data) <= HANDED_MOST:
        raise LinkError("This link cannot be opened.")
    try:
        base64.b64decode(data, validate=True)
    except ValueError:
        raise LinkError("This link's Base64 is broken.")
    return [what, key, data, password]


def parse(args):
    """The link `baristore open ARGS` stands for: {"kind", "parts"}, or
    LinkError."""
    args = [a for a in args if a != ""]
    if not args:
        raise LinkError("This link opens nothing.")
    if args[0] == "sidestore":
        return {"kind": "sidestore", "parts": handed(args[1:])}
    if len(args) == 1 and "." in args[0]:
        kind, *parts = args[0].split(".")
        if kind not in KINDS:
            raise LinkError("This link's kind is not known: %s." % kind[:40])
        parts = [_unbase64(p) for p in parts]
    else:
        kind, parts = args[0], args[1:]
    if kind not in KINDS:
        raise LinkError("This link's kind is not known: %s." % kind[:40])
    want = KINDS[kind]
    if len(parts) < len(want):
        raise LinkError("This link is missing a part.")
    if len(parts) > len(want):
        raise LinkError("This link has a part too many.")
    if any(len(p) > MOST for p in parts):
        raise LinkError("This link is too long.")
    if kind in ("module", "action"):
        steps(kind, parts)
        return {"kind": kind, "parts": parts}
    if kind in SENDS:
        return {"kind": kind, "parts": [template(kind, parts[0])]}
    parts = [url(p) if w == "url" else identifier(p) for p, w in zip(parts, want)]
    if kind == "certificate" and parts[0] == parts[1]:
        raise LinkError("The certificate and its profile are the same file.")
    return {"kind": kind, "parts": parts}


def read(args):
    """A link as the store takes it: parsed, or its error (shown on the page,
    not in the terminal: E7)."""
    try:
        return parse(args)
    except LinkError as e:
        log("links: %s: %s" % (args[0].split(".")[0][:40] if args else "nothing", e))  # its parts may hold a token
        return {"kind": "", "parts": [], "error": str(e)}


def again(d):
    """A link `read` gave, as another process sends it: read once more."""
    if isinstance(d, dict) and isinstance(d.get("kind"), str) and d["kind"] \
            and isinstance(d.get("parts"), list) and all(isinstance(p, str) for p in d["parts"]):
        return read([d["kind"]] + d["parts"])
    error = d.get("error") if isinstance(d, dict) else None
    return {"kind": "", "parts": [], "error": error if isinstance(error, str) and error else "This link opens nothing."}


def guest_activity(address):
    """Execute Command sends an ashell: URL with one newline per command.
    Pass multi-command shortcuts and all other actions back to a-Shell."""
    scheme, _, body = address.partition(":")
    if scheme not in ("ashell", "ashellplus", "ashellmini") or len(body) > MOST:
        return None
    cmd = urllib.parse.unquote(body.removeprefix("//"))
    match = re.fullmatch(r"baristore[ \t]+(openlc|openjit[ \t]+lc)[ \t]+([A-Za-z0-9.-]+)[ \t]*\r?\n?", cmd)
    if match:
        return ["lcstart" if match[1] == "openlc" else "lcjit", match[2]]
    return None


def from_url(address):
    """What a running store takes from an address a-Shell was opened with,
    decoded as its scene delegate does (what follows `scheme:`, a leading
    `//` dropped, percent-decoded once, split as a shell does): the arguments
    after `baristore open` (a list), or {"do": "show"} for `baristore` alone,
    the command of BariStore's Home Screen icon (home.py). None for any other
    command or address."""
    scheme, sep, command = address.partition(":")
    if not sep or not scheme.startswith("ashell"):
        return None
    command = urllib.parse.unquote(command[2:] if command.startswith("//") else command)
    try:
        words = shlex.split(command)
    except ValueError:
        return None
    if len(words) == 3 and words[:2] == ["baristore", "openlc"]:
        return ["lcstart", words[2]]
    if len(words) == 4 and words[:3] == ["baristore", "openjit", "lc"] and "." in words[3]:
        return ["lcjit", words[3]]
    if words == ["baristore"]:
        return {"do": "show"}
    if words[:2] in (["baristore", "module"], ["baristore", "action"]):
        return words[1:]
    if words[:2] == ["baristore", "open"]:
        return words[2:]
    return None
