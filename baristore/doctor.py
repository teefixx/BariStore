"""Options › Help › Log: one block of plain text to paste when something
fails, with the recent log; "Run checks" adds network, tunnel and Anisette
checks. Made public by `public` (the log is posted in issues): no password,
token, key or pairing record, no Apple ID, name, team, device name or UDID,
certificate name, email address, URL user, query or fragment, home or
app-container path; a public Wi-Fi or VPN address cut short. Options › Help ›
Report a problem and Request or suggestion make a GitHub issue of it
(`issue`)."""

import os
import platform
import sys
import re
import time
import urllib.parse

from . import VERSION, accounts, ashell, devices, enterprise, install, state, store
from . import log as log_mod
from .apple import anisette, gsa
from .device import services, session
from .pairing import flow, netinfo


def reach(url):
    started = time.monotonic()
    try:
        r = store.client().get(url, timeout=12)
        r.read()
        return "HTTP %d in %d ms" % (r.status, (time.monotonic() - started) * 1000)
    except Exception as e:
        return "failed: %s" % e


def dns(name="github.com"):
    """Whether names are found now (issue 60): a-Shell's own lookup, in 5 s."""
    import socket
    import threading
    got = []

    def look():
        try:
            got.append("works (%s: %d addresses)" % (name, len({a[4][0] for a in socket.getaddrinfo(name, 443)})))
        except OSError as e:
            got.append("FAILS (%s: %s)" % (name, e))
    t = threading.Thread(target=look, daemon=True, name="dns")
    t.start()
    t.join(5)
    return got[0] if got else "no answer in 5 s (%s)" % name


def _versions():
    out = []
    for name in ("cryptography", "PIL"):
        try:
            module = __import__(name)
            out.append("%s %s" % (name, getattr(module, "__version__", "?")))
        except ImportError:
            # a-Shell mini has no Pillow: png.py reads the pictures BariStore must read.
            out.append("%s %s" % (name, "none (png.py)" if name == "PIL" else "MISSING"))
    return ", ".join(out)


def report(app, checks):
    return public(app, _report(app, checks))


def _report(app, checks):
    out = ["BariStore %s %s" % (VERSION, "checks" if checks else "log")]
    add = lambda k, v: out.append("%-11s %s" % (k, v))
    add("a-Shell", "%s %s" % (os.environ.get("APPNAME", "no"), os.environ.get("APPVERSION", "")) if ashell.is_ashell()
        else "no (%s)" % platform.system())
    add("device", platform.machine())
    add("Python", "%s; %s" % (sys.version.split()[0], _versions()))
    add("home", state.home())
    info = netinfo.discover()
    wifi = info.get("wifi") or {}
    add("Wi-Fi", "%s on %s" % (netinfo.shown(wifi["addr"]), wifi.get("iface")) if wifi else "not joined")
    vpn = info.get("vpn")
    add("VPN", "%s on %s" % (netinfo.shown(vpn["addr"]), vpn["iface"]) if vpn else "no tunnel seen")
    for k, v in netinfo.summary():
        add(k, v)
    add("DNS", dns())
    elsewhere = session.remote()
    if elsewhere:
        host, port = elsewhere
        add("endpoint", "%s, %s" % (netinfo.shown(host) if host.replace(".", "").isdigit() else "a name",
                                    "port %d" % port if port else "no port given"))
    why = session.route()
    add("connection", "Wi-Fi and the %s" % ("remote endpoint" if elsewhere else "loopback VPN") if why is None else why)
    add("device port", "%s" % (session._saved_port() or "%d (none saved)" % session.PAIRING_PORT))
    if checks and why is None:
        try:
            host, port = session.endpoint()
            add("pairing svc", "%s:%d" % (netinfo.shown(host), port))
        except Exception as e:
            add("pairing svc", str(e))
    record = flow.load_record()
    if record:
        add("pairing", "yes, %s" % record.peer.model)
        if checks and why is None:
            try:
                s = app.device()
                add("tunnel", "ok, %d services, Developer Mode %s" % (len(s.services), services.developer_mode(s)))
                add("iOS", s.properties.get("OSVersion", "?"))
            except Exception as e:
                add("tunnel", "FAILED: %s" % e)
    else:
        add("pairing", "none yet")
    account = gsa.Account.load()
    add("Apple ID", "signed in (token fresh: %s)" % account.token_fresh() if account
        else "not signed in")
    team = state.read_text(state.mine("team")).splitlines()
    add("team", "%s%s" % (team[0] if team else "-", " (%s)" % team[2] if len(team) > 2 else ""))
    if checks:
        chosen = anisette.chosen()
        if not chosen:
            anisette.refresh(failed=True)
        for server in anisette.routes():
            try:
                anisette.advertised(gsa.http_client(), server)
                add("anisette", "%-32s v3 OK" % server)
            except RuntimeError as e:
                add("anisette", str(e))
        add("github", reach("https://api.github.com/repos/SideStore/SideStore/releases?per_page=1"))
    entries = install.installed()
    add("installed", "%d app(s)" % len(entries))
    for e in entries:
        out.append("  %s %s (%d h left)" % (e.name, e.version, max(e.expires - int(time.time()), 0) // 3600))
    out.append("--- last log lines ---")
    out += state.read_text("baristore.log").splitlines()[-200:]
    return "\n".join(out)


ISSUES = "https://github.com/barismd/BariStore/issues/new"
# GitHub answers 414 to a longer address (about 8 KB): the log's oldest lines
# are left out to fit.
URL_LIMIT = 7800
GENERIC = {"iphone", "ipad", "ipod touch", "apple tv", "iphone or ipad"}


def environment():
    """BariStore, the app it runs in, the device's model and iOS, in one line."""
    shell = "%s %s" % (ashell.app_name(), os.environ.get("APPVERSION", "")) if ashell.is_ashell() else platform.system()
    ios = ""
    if ashell.is_ashell():
        try:
            # Python's iOS builds answer ios_ver; others read SystemVersion.plist.
            ios = (platform.ios_ver().release if hasattr(platform, "ios_ver") else "") or platform.mac_ver()[0]
        except Exception:
            pass
    return " · ".join(x.strip() for x in ("BariStore " + VERSION, shell, platform.machine(), ios and "iOS " + ios) if x)


def private_words(app):
    """What a log must not show: the Apple ID, its owner's names and its
    team's, the remote endpoint, the device's name and UDID and those of the devices modules
    paired with (a name that is only its kind stays), the added
    certificates' names and teams."""
    words = []
    for known in accounts.listed():
        account = known.account
        words += known.team[:2]
        words += [account.email, account.first_name, account.last_name]
        if account.first_name and account.last_name:
            words.append("%s %s" % (account.first_name, account.last_name))
    words += state.read_text(state.mine("team")).splitlines()[:2]
    record = flow.load_record()
    if record:
        words += [record.peer.name, record.peer.udid]
    setup = app.i["setup"]
    words += [setup["device_name"], setup["udid"]]
    elsewhere = session.remote()
    if elsewhere and netinfo.shown(elsewhere[0]) != elsewhere[0]:       # a private address may be shown
        words.append(elsewhere[0])
    for d in devices.everyone():
        words += [d.name, d.about.get("udid")]
    try:
        for c in enterprise.load_all():
            words += [c.name, c.team, c.team_name]
    except OSError:         # a 1.3.x certificate not moved: the log is still shown
        pass
    return sorted({w.strip() for w in words if isinstance(w, str) and w.strip()
                   and w.strip().lower() not in GENERIC | {"certificate"}}, key=len, reverse=True)


def hide_names(app):
    """Before an Apple ID, a certificate or a pairing is forgotten or
    replaced: what `public` hides by it is taken out of the log itself, which
    outlives it."""
    words = private_words(app)
    log_mod.rewrite(lambda text: redact(text, words))


def redact(text, words):
    """`words` taken out where they stand as words ("Dev" stays in
    "Developer"), whatever their case."""
    for w in words:
        text = re.sub(r"(?<!\w)%s(?!\w)" % re.escape(w), "[hidden]", text, flags=re.IGNORECASE)
    return text


def public(app, text):
    """`text` as it may be posted: the private words, emails, URLs' users,
    queries and fragments, and the home and app-container paths taken out."""
    def origin(match):
        try:
            parsed = urllib.parse.urlsplit(match.group())
            return parsed.scheme + "://" + (parsed.hostname or "[hidden]") + "/…"
        except ValueError:
            return "[hidden]"

    text = re.sub(r"""[a-zA-Z][\w+.-]*://[^\s"'<>]+""", origin, text)
    text = redact(text, private_words(app))
    text = re.sub(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", "[email]", text)
    text = re.sub(r"/(?:private/)?var/containers/Bundle/Application/[0-9A-Fa-f-]+", "<app>", text)
    home = os.path.expanduser("~")
    for h in sorted({home, os.path.realpath(home)}, key=len, reverse=True):
        if len(h) > 1:
            text = text.replace(h, "~")
    return text


def issue(app, kind, title, text, logs, photos=0, *, preview=False):
    """A GitHub issue to open (`kind` "bug": Report a problem, "idea":
    Request or suggestion): (its address, the whole report, what the address
    left out: "" nothing, LOG the log's oldest lines, ALL all of it, the text
    alone being too long; the whole report is for the clipboard then). The
    title is marked as issue #22's was; GitHub takes the labels only from
    those who may set them. `photos`: how many the page copied, to be pasted
    where the issue says."""
    # The preview lets the author review their own wording. Logs are always filtered.
    words = [] if preview else private_words(app)
    title = redact(" ".join(title.split()) or " ".join(text.split())[:80], words)
    title = ("[Bug] " if kind == "bug" else "[Feature Request] ") + title
    pasted = ("\n\n" + (PHOTO if photos == 1 else PHOTOS % photos)) if photos else ""
    head = "%s%s\n\n%s" % (redact(text.strip(), words), pasted, environment())
    log = report(app, False).splitlines() if kind == "bug" and logs else []

    def body(lines):
        return "%s\n\n<details><summary>Log</summary>\n\n```\n%s\n```\n</details>" % (head, "\n".join(lines)) \
            if lines else head

    def url(b):
        query = {"title": title, "body": b, "labels": "bug" if kind == "bug" else "enhancement"}
        return ISSUES + "?" + urllib.parse.urlencode(query, quote_via=urllib.parse.quote)

    # The environment and the newest lines stay; the oldest go first.
    first = next((i + 1 for i, line in enumerate(log) if line == "--- last log lines ---"), len(log))
    cut = log
    while len(url(body(cut))) > URL_LIMIT and len(cut) > first:
        cut = cut[:first] + cut[first + max((len(cut) - first) // 8, 1):]
    if len(url(body(cut))) > URL_LIMIT:
        return url(PASTE), "%s\n\n%s" % (title, body(log)), ALL
    return url(body(cut)), "%s\n\n%s" % (title, body(log)), LOG if cut != log else ""


PASTE = "Paste the report BariStore copied here."
PHOTO = "(Paste the photo BariStore copied here.)"
PHOTOS = "(Paste the picture BariStore copied here: the %d photos side by side.)"
LOG, ALL = "log", "all"
