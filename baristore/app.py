"""The running store: state the page shows, the one task that runs at a
time, questions to the user, and the cached device and Apple sessions."""

import base64
import json
import os
import threading
import time
import traceback
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from . import VERSION, accounts, ashell, devices, enterprise, held, home, http, install, lcapps, libraries, links, state, store, texts
from .apple import anisette, gsa, portal as portal_mod
from .device import jit, jsjit, mounter, services, session as session_mod, watch
from .device.tcp import TcpError
from .device.xpc import XpcError
from .install import Installed
from .log import line as log
from .pairing import flow, netinfo
from .pairing.identity import Peer
from .sign import bundle, p12

DEVMODE_OFF = "Developer Mode is off. Turn it on in Settings › Privacy & Security, then try again."
CANCELLED = "Cancelled."
# Off Wi-Fi on mobile data (S27): Apple and downloads there, the device in Airplane Mode, each wait one the user acts on.
MOBILE_DATA = "Join Wi-Fi, or continue on mobile data."
WAIT_ON = "Turn on Airplane Mode."
WAIT_OFF = "Turn off Airplane Mode."
WAIT_VPN = "Connect the loopback VPN."
NOT_REACHABLE = "Not reachable yet."
AIRPLANE_OFF = "You can turn off Airplane Mode now."
PAIR_WIFI = "Pairing needs Wi-Fi. Join Wi-Fi and try again."
SIDESTORE_WAIT = 600    # seconds SideStore's answer to `ask_sidestore` is taken
MOBILE_KEPT = 600       # seconds the answer "Continue on mobile data" is kept after its task, for a follow-up
# An install whose answer was lost: how long the device is asked whether the app came, and how often. iOS unpacks and
# checks at least CONFIRM_RATE bytes a second.
CONFIRM_FOR, CONFIRM_RATE, CONFIRM_EVERY = 30, 20e6, 3
WAIT_POLL = 1.0         # seconds between looks at the network in a wait
WATCH_EARLY = 4 * 86400     # an Apple Watch app is renewed once it has less than this left (seconds)
VPN_BACK = 15           # seconds the loopback VPN is waited for silently after Airplane Mode changes
SAFARI_WAIT = 15        # seconds the browser has to ask for a Home Screen profile (home.py); a-Shell is held no longer
SAFARI_AGAIN = 3        # seconds it is still served once sent (the browser may ask twice), a-Shell held as long
# A refresh never changes an app's version (issue 56, the owner's S23).
NOT_LISTED = "The installed version is no longer in its source: update it."
UPDATED_ELSEWHERE = "It was updated outside BariStore. Refresh it there."
MISSING_IPA = "The IPA this app was installed from is gone. Add it again with Add IPA."
MODULE_IPA = "The IPA its modules changed is gone: install it again."
ON_WIFI = "Apple cannot be reached in Airplane Mode: refresh it on Wi-Fi."
# The certificate's exports: a .p12, and the same file as .bscert for BariStore on another device (iOS takes a .p12
# sent by AirDrop for a profile to install).
EXPORTS = ("BariStore-Certificate.p12", "BariStore-Certificate.bscert")


class TaskError(Exception):
    """A task's end, in words for the page."""


class SignInNeeded(TaskError):
    """The saved sign-in is over and no password was given: only a new sign-in helps."""


class Cancelled(TaskError):
    """The page's Cancel, heard at the task's next step (check_cancel)."""
    def __init__(self, text=""):
        super().__init__(text or CANCELLED)


class Summary(TaskError):
    """An end that says all of it: a command says it alone, without the
    task's title before it (a refresh's line, S31)."""


class Report:
    """What a refresh did to each app, for its one line (S31): the apps
    refreshed (`ok`: their identifiers), those a certificate signed, which
    need none (`kept`, counted apart: owner), those signed again and why,
    those not refreshed and why, those the device no longer has; what it adds
    (LiveContainer's certificate, old copies to delete). `apps()`: what is
    installed where it refreshed."""
    def __init__(self, apps=install.installed):
        self.apps = apps
        self.ok, self.kept, self.again, self.failed, self.gone, self.notes, self.jobs = [], [], [], [], [], [], []
        self.cancelled = False

    def done(self, e, again=""):
        self.ok.append(e.bundle_id)
        if again:
            self.again.append((e.name, again))

    def left(self, entries, why):
        self.failed += [(e.name, why) for e in entries if e.bundle_id not in self.ok + self.kept]

    def line(self, code=None):
        """The line in `code` (the page's language when None): each part
        translated, then put together (a reason in brackets could not be
        told from a name by matching the whole)."""
        code = code or texts.language()
        say = lambda key, *a: texts.say(key, *a, code=code)

        def grouped(pairs):
            out = []
            for name, why in pairs:
                if isinstance(why, tuple):
                    why = texts.clauses(texts.tr(why[0], code), texts.tr(why[1], code), code)
                else:
                    why = texts.tr(why, code)
                at = next((g for g in out if g[1] == why), None)
                if at is None:
                    out.append(([name], why))
                elif name not in at[0]:
                    at[0].append(name)
            return texts.listed(out, code)

        parts = []
        n = len(self.ok)
        if n:
            parts.append(say("1 app refreshed.") if n == 1 else say("{0} apps refreshed.", n))
        until = min((e.expires for e in self.apps() if e.bundle_id in self.ok and e.expires > 0), default=0)
        if until:
            days = (max(until - int(time.time()), 0) + 43200) // 86400
            valid = say("Valid for less than a day.") if days == 0 else say("Valid for 1 day.") if days == 1 \
                else say("Valid for {0} days.", days)
            parts[-1] = texts.clauses(parts[-1], valid, code)
        if self.kept:
            k = len(self.kept)
            parts.append(say("1 app with a certificate needs no refresh.") if k == 1 else
                         say("{0} apps with a certificate need no refresh.", k))
        if self.again:
            parts.append(say("Signed again: {0}.", grouped(self.again)))
        if self.failed:
            parts.append(say("Not refreshed: {0}.", grouped(self.failed)))
        if self.gone:
            names = texts.listed([(self.gone, "")], code)
            parts.append(say("{0} is no longer on this device: BariStore forgot it." if len(self.gone) == 1 else
                             "{0} are no longer on this device: BariStore forgot them.", names))
        parts += [texts.tr(x, code) for x in self.notes if x]
        if not parts:
            parts.append(say("No apps to refresh."))
        return ("" if code in ("ja", "zh", "zh-Hant") else " ").join(p.strip() for p in parts)


def _bounded(f, secs, why, late=None):
    """f() on a thread of its own, at most `secs` seconds: after a-Shell was
    in the background, a tunnel iOS took away may never answer. `late` gets
    what f() gave once nobody waited for it."""
    out, lock = {}, threading.Lock()

    def run():
        try:
            value = f()
        except BaseException as e:
            out["error"] = e
            return
        with lock:
            out["value"] = value
            gone = "gone" in out
        if gone and late:
            late(value)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(secs)
    with lock:
        if t.is_alive() and "value" not in out:
            out["gone"] = True
            raise TaskError(why)
    if "error" in out:
        raise out["error"]
    return out.get("value")


def said(e):
    """An error as the page says it: a connection the device ended has only a
    protocol's words, which the log has; what is wrong at the proxy is said
    as such, whatever was asked through it."""
    cause = e
    while cause is not None:
        if isinstance(cause, http.ProxyError) and (cause.own or cause is e):
            log("%s" % e)
            return store.why(cause)
        cause = cause.__cause__
    if isinstance(e, (TcpError, XpcError)):
        log("device: %s" % e)
        return session_mod.NO_ANSWER
    return str(e) or type(e).__name__


def _boot_id():
    return "%s-%d" % (os.urandom(4).hex(), int(time.time() * 1000))


BOOT = _boot_id()


def _text(v):
    return v if isinstance(v, str) else ""


# A task's title as it runs, once done and once failed (owner, 1.4.0-alpha.1: "Installing LiveContainer" stayed over
# "LocalDevVPN is not connected"): short, and what happened. The page puts them through its catalogs.
ENDS = (
    ("Pairing", "Paired", "Couldn't pair"),
    ("Pairing file", "Pairing file sent", "Couldn't send the pairing file"),
    ("Signing in", "Signed in", "Couldn't sign in"),
    ("Installing %s", "%s installed", "Couldn't install %s"),
    ("%s to LiveContainer", "%s sent to LiveContainer", "Couldn't send %s to LiveContainer"),
    ("Signing %s again", "%s signed again", "Couldn't sign %s again"),
    ("Refreshing all apps", "Apps refreshed", "Couldn't refresh the apps"),
    ("Refreshing %s", "%s refreshed", "Couldn't refresh %s"),
    ("Deleting %s", "%s deleted", "Couldn't delete %s"),
    ("JIT for %s", "JIT enabled for %s", "Couldn't enable JIT for %s"),
    ("Updating apps", "Apps updated", "Couldn't update the apps"),
    ("Updating BariStore", "BariStore updated", "Couldn't update BariStore"),
    ("Updating %s", "%s updated", "Couldn't update %s"),
    ("Revoking a certificate", "Certificate revoked", "Couldn't revoke the certificate"),
    ("Exporting the certificate", "Certificate exported", "Couldn't export the certificate"),
    ("Importing a certificate", "Certificate imported", "Couldn't import the certificate"),
    ("Sending to %s", "Sent to %s", "Couldn't send to %s"),
    ("Certificate for LiveContainer", "Certificate sent to LiveContainer", "Couldn't send the certificate to LiveContainer"),
    ("Adding sources", "Sources added", "Couldn't add the sources"),
    ("Downloading the IPA", "IPA downloaded", "Couldn't download the IPA"),
    ("Running %s", "%s finished", "Couldn't run %s"),
    ("Adding %s to the Home Screen", "Profile for %s downloaded", "Couldn't add %s to the Home Screen"),
)


def ended(title, ok):
    """The title of a task called `title` that ended (`ok`: done, else failed)."""
    for running, done, failed in ENDS:
        head, _, tail = running.partition("%s")
        if running == title or "%s" in running and len(title) > len(running) - 2 \
                and title.startswith(head) and title.endswith(tail):
            return (done if ok else failed).replace("%s", title[len(head):len(title) - len(tail)])
    return title


def boot_id():
    """Changes when the store starts again: the page reloads itself then."""
    return BOOT


class Job:
    """One install, update or refresh task: the device, the Apple ID, its
    team, and what Apple said once for all of the task's apps. `first`: the
    task installed the first app (iOS opens BariStore's apps only once the
    user trusts the Apple ID); `signed`: the apps it signed and installed;
    `moved`: those installed anew beside their copy signed by another team."""

    def __init__(self, session, apple, team, udid, device_name, enterprise=None, reach=None, other=None, vpn=False):
        self.other = other          # one of a module's devices (devices.Device), not this one
        self._session, self.apple, self.team, self.udid, self.device_name = session, apple, team, udid, device_name
        self.enterprise = enterprise        # signing with the user's own certificate: no Apple ID
        # No device yet: `reach` opens it at the task's first step on it, on mobile data in Airplane Mode (S27,
        # App.airplane), else (`vpn`) once the loopback VPN is connected (issue 131, App.after_vpn).
        self.reach, self.vpn = reach, vpn
        self.shared = [None]
        self.versions = None    # the device's apps' versions, by identifier (App.resign)
        self.first = False
        self.signed = []
        self.moved = []

    @property
    def later(self):
        """Downloads and signs first, the device comes last."""
        return self.reach is not None

    @property
    def cellular(self):
        return self.later and not self.vpn

    @property
    def session(self):
        if self._session is None and self.reach is not None:
            self._session = self.reach()
        return self._session

    def device_ids(self, saved):
        """What install.shared asks the device's apps from: its session, or
        the list last read (`saved`) while the device is not reached yet."""
        return self._session if self._session is not None or not self.later else \
            [d["bundle_id"] for d in saved or [] if d.get("bundle_id")]


class Ready:
    """An app signed and not installed yet (sign_and_install `later`): a
    task whose device comes last (Job.later) signs all its apps, then
    installs them."""

    def __init__(self, entry, prepared, opts, new, moved):
        self.entry, self.prepared, self.opts, self.new, self.moved = entry, prepared, opts, new, moved
        self.after = []         # what follows its install (update_one: the old IPA deleted)


class App:
    def __init__(self, reading=False):
        """`reading`: only to read (`baristore log`): nothing is changed, no task found stopped, no file removed."""
        self.lock = threading.RLock()
        from .modules import Manager
        self.modules = Manager()
        self.busy_lock = threading.Lock()
        self.session_lock = threading.Lock()
        self.apple_lock = threading.Lock()
        self.session = None
        self.facts = None           # the device's model and iOS (RSD's ProductType, OSVersion), once connected
        self.apple_pairs = {}       # {an Apple ID here (accounts.py): its GrandSlam and account}
        self.answers = {}
        self.on_updated = None      # set by main: the store starts again into a new build
        self.ending = {}            # {token: the run of a module's program} that is over, until its worker heard so
        self.page_stuck = lambda: None      # ends the page's process (Web.end_page): a module's program does not stop
        self.hidden_at = 0.0        # when the page last went hidden (wall time): another app came in front
        self.cancelled = threading.Event()      # the page's Cancel, for the task that waits (pairing, LiveContainer)
        self.catalog_at = time.time()           # when the catalog was last read (refresh_old_catalog)
        self.refresh_again = False              # the list changed while a refresh ran: one more after it
        self.built_gen = self.listed_gen = 0    # the list's `gen` of the catalog shown, of the list shown
        self.refreshed = threading.Event()      # no refresh runs
        self.refreshed.set()
        self.task_request = {}
        self.uncancellable = False      # iOS installs what it was sent: Cancel waits for it (check_cancel)
        self.on_mobile_data = None      # the task's answer to No Wi-Fi (mobile_data); None: not asked
        self.mobile_until = 0.0         # until when (monotonic) a follow-up takes that answer as given
        self.checked = threading.Event()        # the page's Check: a wait the user acts on looks at once
        self.cert_kept = None           # (team id, certificate) Apple gave this run, which an install verified
        self.read_once = threading.Event()      # the sources were read since the start (a link's app waits: E5)
        self.link_seq = 0
        self.sidestore = None       # (what, key, until): what SideStore was asked for (ask_sidestore)
        self.proxy_tries = 0                    # how many proxies were tried or turned off (_use_proxy)
        self.tasks = 0                          # how many have started (quiet)
        self.pending_records = {}
        self.program = None             # the module's program at work (programs.run)
        state.account = accounts.chosen()
        self.i = self._fresh_inner()
        if not reading:
            from . import update
            self.i["whats_new"] = update.unseen()
            task = stopped_task()
            if task:
                self.i["task"] = task
            prune_files()

    @property
    def apple_pair(self):
        return self.apple_pairs.get(state.account)

    @apple_pair.setter
    def apple_pair(self, pair):
        self.apple_pairs[state.account] = pair

    @staticmethod
    def _account():
        """What the page's state says of the Apple ID at work."""
        out = {"signed_in": False, "email": "", "name": "", "team": "", "team_name": "", "free": None}
        account = gsa.Account.load()
        lines = [x.strip() for x in state.read_text(state.mine("team")).splitlines()]
        if account and lines and lines[0]:
            out.update(signed_in=True, email=account.email, name=account.name())
        if lines:
            kind = lines[2] if len(lines) > 2 else ""
            out.update(team=lines[0], team_name=lines[1] if len(lines) > 1 else "",
                       free=True if kind == "free" else False if kind == "paid" else None)
        return out

    def work_as(self, ident):
        """The Apple ID `ident` is the one at work."""
        if ident == state.account:
            return
        with self.apple_lock:
            state.account = ident
        with self.lock:
            self.i["setup"].update(self._account())
            self.i["app_ids"] = None

    @staticmethod
    def account_of(entry):
        """The Apple ID whose team signed `entry`, while it is here; else the one in use."""
        used, ours = accounts.chosen(), [k.id for k in accounts.listed() if k.team[0] == entry.team]
        return ours[0] if ours and used not in ours else used

    def use_account(self, ident):
        """Options › Apple ID: which one signs what is installed next."""
        if ident not in [k.id for k in accounts.listed()]:
            raise TaskError("Not signed in.")
        state.save_settings({"account": ident})
        self.work_as(ident)

    def _fresh_inner(self):
        i = {"setup": {"vpn": None, "paired": False, "devmode": None, "signed_in": False, "email": "", "name": "",
                       "team": "", "team_name": "", "free": None, "udid": "", "device_name": ""},
             "task": None, "dismissed": None, "question": None, "next_id": 0, "pairing_code": "", "pairing_waiting": False,
             "catalog": store.cached_catalog(), "sources": store.sources(), "refreshing": False,
             "device_apps": saved_device_apps(), "device_checked": False, "app_ids": None, "self_update": None, "updated": None, "whats_new": None,
             "news": store.cached_news(), "lc_apps": lcapps.saved(), "imported": None, "catalog_rev": 0,
             "link": None, "added": None, "proxy_check": None, "program": None}
        record = flow.load_record()
        if record:
            i["setup"].update(paired=True, udid=record.peer.udid, device_name=record.peer.name)
        i["setup"].update(self._account())
        i["setup"]["enterprise"] = [e.json() for e in enterprise.load_all()]
        self.index_catalog(i["catalog"])
        return i

    def index_catalog(self, catalog):
        self.indexed = catalog
        self.by_key, self.by_id = {}, {}
        for a in catalog:
            self.by_key.setdefault(a["key"], a)
            self.by_id.setdefault(a.get("bundle_id"), []).append(a)
            for v in a.get("versions", ()):
                v["offer"] = store.offer_id(a["key"], v)

    # --- what the page shows ----------------------------------------------------------------

    def snapshot(self):
        from . import icons
        installed = install.installed()
        updates = self.updates(installed)
        serials = {c["serial"] for c in self.i["setup"]["enterprise"]}
        entries = []
        for e in installed:
            d = e.json()
            # Signed by one of the enterprise certificates (its serial), else by the Apple ID.
            d["signer"] = e.cert_serial if e.cert_serial in serials else ""
            d["icon_url"] = e.shown_icon()
            if instance := e.appnest_instance():
                d["appnest_instance"] = instance
            d["ipa"] = os.path.isfile(e.ipa_path)
            d["jit_auto"] = jit.choose(e.name, e.bundle_id, e.jit_requests, self.facts, read=e.jit_read)
            entries.append(d)
        settings = state.settings()
        settings["proxy"] = http.proxy_shown(settings)
        opens = ashell.opens_store()
        known = accounts.listed()
        used = settings["account"] if settings["account"] in [k.id for k in known] or not known else known[0].id
        with self.lock:
            i = self.i
            # A device match alone gives us no signing record or IPA for a refresh (#87).
            other = []
            team = i["setup"]["team"]
            if i["device_checked"] and team and i["setup"]["signed_in"]:
                seen = {e.bundle_id for e in installed}
                ids = {a["identifier"] for a in (i["app_ids"] or {}).get("list", []) if a.get("app")}
                for d in i["device_apps"]:
                    bid = d["bundle_id"]
                    if bid and bid not in seen and (bid.endswith("." + team) or bid in ids):
                        other.append(d)
                        seen.add(bid)
            return {"version": VERSION, "app_name": ashell.app_name(), "languages": ashell.languages(),
                    "ios": ashell.ios_version(),
                    "boot": boot_id(), "pictures": icons.changes(), "modules_rev": self.modules.rev, "setup": {k: v for k, v in i["setup"].items() if k != "udid"},
                    "task": i["task"], "dismissed": i["dismissed"],
                    "question": i["question"], "pairing_code": i["pairing_code"],
                    "pairing_waiting": i["pairing_waiting"], "settings": settings, "installed": entries, "other_apps": other,
                    "updates": updates, "device_apps": i["device_apps"], "app_ids": i["app_ids"],
                    "lc_links": lcapps.bookmarks(),
                    "lc_apps": lcapps.with_updates(i["lc_apps"], i["catalog"]), "scripts": jsjit.listed(),
                    "accounts": [{"id": k.id, "email": k.account.email, "name": k.account.name(), "team": k.team[0],
                                  "team_name": k.team[1] if len(k.team) > 1 else "", "used": k.id == used} for k in known],
                    "self_update": i["self_update"], "updated": i["updated"], "whats_new": i["whats_new"],
                    "anisette_defaults": anisette.servers(),
                    # The catalog's own answer changed (the page asks for it again), or is being read.
                    "catalog_rev": i["catalog_rev"], "refreshing": i["refreshing"],
                    # A link to show (links.py): what it opens, once made ready.
                    "link": {k: v for k, v in i["link"].items() if k != "read"} if i["link"] else None,
                    # An IPA Add IPA downloaded from a link, for its page (feature 8).
                    "added": i["added"],
                    # The proxy being tried, or the last one that did not connect.
                    "proxy_check": i["proxy_check"], "opens": opens,
                    # A module's program the page is to run for the task (programs.py), by its token.
                    "program": i["program"], "devices": devices.listed(self.modules.rev)}

    def catalog(self):
        with self.lock:
            return {"apps": self.i["catalog"], "sources": self.i["sources"], "news": self.i["news"],
                    "suggested": store.suggested(self.i["sources"]), "refreshing": self.i["refreshing"],
                    "offline": store.offline(),
                    "imported": self.i["imported"], "rev": self.i["catalog_rev"]}

    def _task(self):
        if self.i["task"] is None:
            self.i["task"] = {"title": "", "step": "", "progress": None, "error": "", "done": False, "retry": None,
                              "next": None}
        return self.i["task"]

    def step(self, text, cancel=True):
        """What the task does now; Cancel is heard here (`cancel`)."""
        if cancel:
            self.check_cancel()
        log("task: %s" % text)
        with self.lock:
            t = self._task()
            t["step"], t["progress"] = text, None

    def progress(self, text, pct):
        self.check_cancel()
        with self.lock:
            t = self._task()
            t["step"], t["progress"] = text, max(0, min(int(pct), 100)) if pct is not None else None

    def check_cancel(self):
        """Cancel (feature 17) stops a task at its next step or piece, but
        not while iOS installs what it was sent (`uncancellable`): that ends
        first, and the square says how."""
        if self._cancelling() and not self.uncancellable:
            raise Cancelled()

    def _cancelling(self):
        return self.cancelled.is_set() and threading.current_thread().name == "task"

    def ask(self, kind, title, message, options=()):
        """Shows a question on the page and waits for the answer (None:
        cancelled, also when Cancel came first: cancel_task answers the
        questions it finds)."""
        event = threading.Event()
        with self.lock:
            self.i["next_id"] += 1
            qid = self.i["next_id"]
            self.answers[qid] = [event, None]
            self.i["question"] = {"id": qid, "kind": kind, "title": title, "message": message,
                                  "options": list(options)}
            if self._cancelling():
                event.set()
        event.wait()
        with self.lock:
            answer = self.answers.pop(qid)[1]
            if self.i["question"] and self.i["question"]["id"] == qid:
                self.i["question"] = None
        return answer

    def answer(self, qid, value):
        with self.lock:
            slot = self.answers.get(qid)
            if slot:
                slot[1] = value
                slot[0].set()

    def spawn(self, title, retry, job, renew=True):
        """Runs `job(app)` as the one task, on a thread of its own: its
        message ends the task, its error too (with why when iOS stopped
        a-Shell meanwhile). `renew`: once more after a new sign-in when
        Apple ended the saved one (`run_job`)."""
        if not self.busy_lock.acquire(blocking=False):
            log("task: %s refused: another task is running" % title)
            return False
        self.tasks += 1

        def run():
            started = time.time()
            self.cancelled.clear()
            remembered = time.monotonic() < self.mobile_until and self.page_task(retry) and \
                netinfo.wifi_joined() is False
            try:
                with self.lock:
                    # "action": what the page asked for (its Picture in Picture follows pair and lc_install_local);
                    # "app": the app it is about, whose icon the page shows with the task.
                    asked = retry if isinstance(retry, dict) else {}
                    self.task_request = dict(asked)     # what a follow-up sends again (offer_beside); not shown
                    self.on_mobile_data = True if remembered else None
                    self.checked.clear()
                    self.i["task"] = {"title": title, "step": "", "progress": None, "error": "", "done": False,
                                      "started_ms": int(time.time() * 1000),
                                      "retry": None, "next": None, "action": _text(asked.get("action")),
                                      "app": _text(asked.get("bundle_id")) or _text(asked.get("key"))}
                mark_task(title, retry)
                log("task: start %s" % title)
                summary = False
                try:
                    result, error = (self.run_job(job) if renew else job(self)), None
                except Summary as e:
                    result, error, summary = None, str(e), True
                except (TaskError, gsa.LoginError, portal_mod.PortalError, install.InstallError,
                        session_mod.OpenError, bundle.BundleError, p12.P12Error, jit.JitError,
                        services.ServiceError, XpcError, http.ProxyError, RuntimeError, ValueError, OSError,
                        TimeoutError) as e:
                    result, error = None, said(e)
                    # Offered for an ended sign-in alone, never for a server or a network that did not answer.
                    if isinstance(e, (SignInNeeded, gsa.SessionEnded, portal_mod.SessionEnded)):
                        self.offer_next({"label": "Sign in again", "action": "reauthenticate"})
                except Exception as e:
                    log("task: %s crashed:\n%s" % (title, traceback.format_exc()))
                    result, error = None, "BariStore failed: %s: %s" % (type(e).__name__, e)
                mark_task(None, None)
                # Before the next task can start: IPAs this one left unneeded.
                prune_files()
                hold = held.last()
                hold = hold if hold and hold.at > started else None
                if self.on_mobile_data:
                    self.mobile_until = time.monotonic() + MOBILE_KEPT
                if self.on_mobile_data and netinfo.wifi_joined() is False and netinfo.cellular_up() is False:
                    if error is None:
                        result = ("%s %s" % (result or "", AIRPLANE_OFF)).strip()
                    else:
                        error = "%s %s" % (error, AIRPLANE_OFF)
                with self.lock:
                    t = self._task()
                    t["done"], t["progress"], t["title"] = True, None, ended(title, error is None)
                    if error is None:
                        log("task: done %s: %s" % (title, result))
                        t["step"] = result
                    else:
                        # Where it stopped too (issue 56: a refresh on the locked screen).
                        log("task: failed %s at \"%s\": %s" % (title, t["step"], error))
                        t["summary"] = summary
                        if hold:
                            error = "%s\n\niOS stopped a-Shell for %d s meanwhile. %s" % (error, hold.secs, held.WHY)
                        # A follow-up offered with the error (Install beside it) stands for Try again.
                        again = retry
                        if self.pending_records:
                            again = {"action": "save_records"}
                        elif "This version is no longer offered." in error:
                            again = None
                        t["error"], t["retry"] = error, None if t.get("next") else again
            except Exception as e:      # after the job: the store is never left busy with a task that never ends
                log("task: %s crashed at its end:\n%s" % (title, traceback.format_exc()))
                with self.lock:
                    t = self._task()
                    t["done"], t["progress"], t["error"] = True, None, "BariStore failed: %s: %s" % (type(e).__name__, e)
            finally:
                self.work_as(accounts.chosen())
                self.busy_lock.release()

        threading.Thread(target=run, daemon=True, name="task").start()
        return True

    def run_job(self, job):
        """`job(self)`; when it failed as Apple ended the saved sign-in (a
        token it refused, or the developer services' 1100 that a step may
        have taken in) or no anisette server takes its identity (issues 82,
        83, 86; one that takes it may just not have answered: they are asked
        again before the password is), once more after `sign_in_again`
        (owner, 1.4.4: when Apple refuses in the end, sign-in is asked for)."""
        before = self._ended()
        try:
            return job(self)
        except Exception as e:
            now = self._ended()
            if not isinstance(e, (gsa.SessionEnded, portal_mod.SessionEnded)) and (now is None or now is before):
                raise
            log("apple: the saved sign-in ended: %s" % e)
            self.sign_in_again(renew=isinstance(e, gsa.SignInLost) or not isinstance(e, gsa.SessionEnded))
        self.work_as(accounts.chosen())
        return job(self)

    def _ended(self):
        """The account in use when the developer services refused its token."""
        pair = self.apple_pair
        return pair[1] if pair and pair[1].ended else None

    def sign_in_again(self, renew):
        """A new Xcode token from Apple with the saved session (`renew`: the
        developer services refused the old one), else the Apple ID's
        password asked on the page and a sign-in as setup's, the team kept.
        A command's question is cancelled: it says to open BariStore."""
        why, end = "Apple ended the saved sign-in of %s. Enter its password to sign in again.", \
            "Apple ended the saved sign-in. Sign in again in Options."
        if renew:
            try:
                self.apple()
                log("apple: Apple gave a new token for the saved sign-in")
                return
            except gsa.SessionEnded as e:
                log("apple: %s" % e)
                if isinstance(e, gsa.SignInLost):
                    why, end = "The saved sign-in of %s no longer works. Enter its password to sign in again.", str(e)
        with self.lock:
            email = self.i["setup"]["email"]
        password = self.ask("password", "Apple ID password", why % email)
        if not password:
            raise SignInNeeded(end)
        self.login(email, password, again=True)

    def cancel_task(self, wait=0.0):
        """Asks the running task to stop at its next step (a question it
        waits on is answered Cancel); waits up to `wait` seconds for it to
        end. Whether no task runs now."""
        self.cancelled.set()
        self.checked.set()
        with self.lock:
            if self.i["task"] and not self.i["task"]["done"] and self.busy():
                self.i["task"]["cancelling"] = True
            # A question asked after this is answered as it is asked (ask).
            waiting = list(self.answers)
        for qid in waiting:
            self.answer(qid, None)
        end = time.monotonic() + wait
        while self.busy():
            if time.monotonic() >= end:
                return False
            time.sleep(0.1)
        return True

    def busy(self):
        if self.busy_lock.acquire(blocking=False):
            self.busy_lock.release()
            return False
        return True

    def offer_next(self, nxt):
        """The button the done sheet shows after this task."""
        with self.lock:
            self._task()["next"] = nxt

    def dismiss_task(self):
        with self.lock:
            if self.i["task"] and self.i["task"]["done"]:
                # A command that follows it (main.follow_there) still reads its answer.
                self.i["dismissed"], self.i["task"] = self.i["task"], None

    # --- device ------------------------------------------------------------------------------

    def check_route(self, airplane=False, force=False):
        """Wi-Fi (or Airplane Mode, with `airplane`: JIT) and the loopback VPN,
        noted for setup's first step."""
        why = session_mod.route(airplane, force)
        with self.lock:
            self.i["setup"]["vpn"] = why is None
        if why:
            raise TaskError(why)

    @staticmethod
    def page_task(asked):
        """Whether `asked` (a task's request) is one the page started and may
        wait for the user: a Shortcut's command and another endpoint than the
        loopback VPN's ask for Wi-Fi."""
        return bool(isinstance(asked, dict) and asked.get("action") and not asked.get("command")
                    and not session_mod.override_endpoint() and not session_mod.remote())

    def mobile_data(self, near=False):
        """Off Wi-Fi a task the page started asks once whether to go on on
        mobile data (S27): Apple and downloads there, the device (which takes
        no new connection there) in Airplane Mode, where the loopback VPN
        still carries it (the owner saw it work). Try again looks for Wi-Fi
        again, Cancel ends the task. A task that needs only the device
        (`near`: JIT, deleting) asks nothing in Airplane Mode: it is reached
        as it is. Shortcuts, commands and the page's own
        checks ask for Wi-Fi; pairing too (it does not come here)."""
        if self.on_mobile_data is not None:
            return self.on_mobile_data
        if not self.page_task(self.task_request):
            return False
        options = ["Continue on mobile data", "Try again", "Cancel"]
        while netinfo.wifi_joined() is False:
            if near and netinfo.cellular_up() is False:
                return False
            answer = self.ask("choice", "No Wi-Fi", MOBILE_DATA, options)
            if answer == options[0]:
                log("network: off Wi-Fi: the task goes on on mobile data, the device in Airplane Mode")
                self.on_mobile_data = True
                return True
            if answer != options[1]:
                raise Cancelled()
            self.check_cancel()
        return False

    def wait_for(self, kind, step, ready, note=""):
        """A wait the user acts on (`kind`: airplane_on, airplane_off, vpn; the
        page shows `step` with Check): until `ready()` (looked at every
        WAIT_POLL seconds) or the page's Check, which says True. Cancel is
        heard."""
        self.step(step)
        self.checked.clear()        # a Check tapped twice before is not this wait's
        with self.lock:
            t = self._task()
            t["wait"], t["note"] = kind, note
        try:
            while True:
                self.check_cancel()
                if ready():
                    return False
                if self.checked.wait(WAIT_POLL):
                    self.checked.clear()
                    self.check_cancel()
                    log("network: Check: %s" % kind)
                    return True
        finally:
            with self.lock:
                t = self.i["task"]
                if t:
                    t["wait"], t["note"] = "", ""

    def wait_check(self):
        """The page's Check: the wait the task is in looks at once."""
        self.checked.set()

    def online(self, need=False):
        """Before a step that needs the internet, on a task that went on off
        Wi-Fi (`need`: a JIT task off Wi-Fi that needs Apple): Airplane Mode
        off, asked for and waited for, the device's session dropped (it does
        not last it). Whether it was."""
        if not (self.on_mobile_data or need) or threading.current_thread().name != "task" or \
                not self.page_task(self.task_request):
            return False
        if netinfo.wifi_joined() is not False or netinfo.cellular_up() is not False:
            return False
        self.on_mobile_data = True
        self._drop_session()
        forced = self.wait_for("airplane_off", WAIT_OFF,
                               lambda: netinfo.cellular_up() is True or bool(netinfo.wifi_joined()))
        log("network: Airplane Mode is off: the internet")
        if not forced:
            self.interruptible_sleep(2)     # the data connection, a moment after the radio
        return True

    def interruptible_sleep(self, secs):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            self.check_cancel()
            time.sleep(min(0.25, max(end - time.monotonic(), 0)))

    def airplane(self, again=False):
        """The device on mobile data (S27): Airplane Mode asked for and
        waited for (Wi-Fi joined meanwhile will do; the page's Check says it
        is on), the loopback VPN waited for (it reconnects), then reached. The
        VPN is asked for before Airplane Mode, not found missing after it,
        unless `again`: Airplane Mode went off for Apple a moment ago (the disk
        image), so the VPN is reconnecting, not missing. A Check whose device
        cannot be reached stays in the wait with a line saying so."""
        if not again and not session_mod.looped(0.6):
            self.wait_vpn()
        note = ""
        while True:
            forced = self.wait_for("airplane_on", WAIT_ON,
                                   lambda: bool(netinfo.wifi_joined()) or netinfo.cellular_up() is False, note)
            log("network: Airplane Mode is on (or Wi-Fi joined): the device's step")
            self.vpn_back()
            self.check_cancel()
            # A radio transition can reverse while the VPN reconnects.
            # Wait for the requested route instead of starting a long search.
            if not forced and netinfo.wifi_joined() is False and netinfo.cellular_up() is True:
                log("network: mobile data returned while waiting for VPN")
                continue
            try:
                return self.device(airplane=True, force=forced)
            except (TaskError, session_mod.OpenError, OSError, TimeoutError) as e:
                if not forced:
                    raise
                log("network: the device did not answer after Check: %s" % e)
                note = NOT_REACHABLE

    def vpn_back(self):
        """The loopback VPN reconnects after Airplane Mode changes: waited for
        silently, then as a wait of its own until it answers (Check asks at
        once)."""
        end = time.monotonic() + VPN_BACK
        while not session_mod.looped(0.6):
            if time.monotonic() >= end:
                break
            self.check_cancel()
            time.sleep(0.3)
        else:
            return
        log("network: the loopback VPN is not back after %d s" % VPN_BACK)
        self.wait_vpn()

    def wait_vpn(self):
        """The loopback VPN waited for as a wait of its own (the page shows it
        with Check) until it answers; Cancel is heard."""
        while not session_mod.looped(0.6):
            self.wait_for("vpn", WAIT_VPN, lambda: session_mod.looped(0.6))

    def without_vpn(self):
        """Whether a task the page started can begin without the device: on
        Wi-Fi, a paired device, only the loopback VPN missing."""
        with self.lock:
            known = self.i["setup"]["udid"] and self.i["setup"]["devmode"] is not False
        if not known or not self.page_task(self.task_request) or flow.load_record() is None or \
                session_mod.route() != session_mod.NO_VPN:
            return False
        log("network: no loopback VPN: the task downloads and signs first, the device comes last")
        return True

    def after_vpn(self):
        """The device of a task that began without the loopback VPN, once it is connected."""
        self.wait_vpn()
        s = self.device()
        with self.lock:
            if self.i["setup"]["devmode"] is False:
                raise TaskError(DEVMODE_OFF)
        return s

    def device(self, wait=True, airplane=False, force=False):
        """A live session (reused while it works), or a clear reason why not:
        Wi-Fi and the loopback VPN first, in a moment (`airplane`: Airplane Mode
        will do, for JIT). `wait` False (the page's check): while the device's
        pairing service is being looked for, says how far rather than
        waiting."""
        self.check_route(airplane, force)
        while not self.session_lock.acquire(timeout=0.5):
            pct = session_mod.searching()
            if not wait and pct is not None:
                raise TaskError(session_mod.SEARCHING % pct)
        try:
            s = self.session
            if s is not None:
                try:
                    dm = _bounded(lambda: services.developer_mode(s), 10, "no answer")
                    with self.lock:
                        self.i["setup"]["devmode"] = dm
                    return s
                except Exception:
                    if self.busy() and threading.current_thread().name != "task":
                        # The page's check, as it comes back in front: iOS may only be slow while it installs. The
                        # tunnel is the task's.
                        log("device: the task's tunnel did not answer the page's check")
                        return s
                    log("device: the cached tunnel does not answer; opening a new one")
                    s.close()
                    self.session = None
            record = flow.load_record()
            if record is None:
                raise TaskError("This device is not paired yet.")
            s = self._open_session(record, wait)
            try:
                dm = services.developer_mode(s)
            except Exception:
                dm = None
            with self.lock:
                self.i["setup"]["devmode"] = dm
                if s.udid:
                    self.i["setup"]["udid"] = s.udid
                name = s.properties.get("DeviceName")
                if isinstance(name, str) and name:
                    self.i["setup"]["device_name"] = name
            self.facts = {k: s.properties.get(k) for k in ("ProductType", "OSVersion")}
            self.session = s
            return s
        finally:
            self.session_lock.release()

    def _open_session(self, record, wait=True):
        """A new tunnel to the device. Looking for its pairing service can take
        a minute or more (`session.endpoint`): the task shows how far, and it
        is not bounded; the tunnel then has 45 s."""
        def searching(pct):
            self.check_cancel()
            with self.lock:
                t = self.i["task"]
                if t and not t["done"]:
                    t["step"], t["progress"] = session_mod.SEARCHING % pct, pct
        where = session_mod.endpoint(searching, wait)
        elsewhere = session_mod.remote() is not None
        return _bounded(lambda: session_mod.Session(record, where, elsewhere=elsewhere), 45, session_mod.NO_ANSWER,
                        lambda late: late.close())

    def _drop_session(self, wait=True):
        """Closes the tunnel to the device. Not `wait`ing (the store quits or
        starts again into a new build): a search of the device's ports or a
        task holding it does not keep the store from going; it is closed
        without the lock then."""
        got = self.session_lock.acquire(timeout=-1 if wait else 2)
        try:
            if self.session is not None:
                self.session.close()
            self.session = None
        finally:
            if got:
                self.session_lock.release()

    def pair(self):
        if flow.by_file(ashell.ios_version()):
            raise TaskError("Below iOS 27, pairing needs a pairing file.")
        # The device takes the announcement on Wi-Fi alone (docs/pairing.md § 4): no mobile data option here.
        if not session_mod.override_endpoint() and netinfo.wifi_joined() is False:
            raise TaskError(PAIR_WIFI)
        # Pairing itself would work without the loopback VPN, but nothing after it would.
        self.step("Checking Wi-Fi and the loopback VPN")
        self.check_route()
        self.hide_names()
        record = self.pair_here()
        self._drop_session()
        with self.lock:
            self.i["setup"].update(paired=True, udid=record.peer.udid, device_name=record.peer.name)
        # Prove the new record works and learn Developer Mode's state now. Just after pairing the device may not
        # take the new record at once (the owner, on a device restored from another: "paired, but" it worked
        # right after): tried three times before it says so.
        self.step("Checking the connection")
        for wait in (2, 4, None):
            try:
                self.device()
                return "Paired with %s." % record.peer.name
            except Exception as e:
                log("pair: paired, but the connection failed: %s" % e)
                if wait is None:
                    return "Paired with %s, but not connected yet. %s" % (record.peer.name, e)
            self._drop_session()
            for _ in range(wait * 4):
                self.check_cancel()
                time.sleep(0.25)

    def import_pairing(self, data):
        """Pairs with a file made on a computer (or by another app): the only way below iOS 27. It is kept only once
        the device took it; what a device says of itself fills in what such a file does not have."""
        try:
            record = flow.read_file(data)
        except flow.NotAPairingFile as e:
            raise TaskError(str(e))
        self.step("Checking Wi-Fi and the loopback VPN")
        self.check_route()
        self.step("Checking the connection")
        try:
            s = self._open_session(record)
        except session_mod.NotPaired:
            raise TaskError("The device does not accept this pairing file. Make a new one.")
        about, udid = s.properties, s.udid
        s.close()
        said = lambda k: about[k] if isinstance(about.get(k), str) else ""
        record.peer = Peer(udid, "", said("DeviceName"), said("ProductType"))
        state.write_private(flow.record_path(), record.to_xml())
        self._drop_session()
        name = record.peer.name or record.peer.model
        with self.lock:
            self.i["setup"].update(paired=True, udid=udid, device_name=name)
        log("pair: a pairing file was taken (iOS %s)" % said("OSVersion"))
        self.device()
        return "Paired with %s." % name

    def pair_here(self, keep=None):
        """BariStore shown on the Developer Mode page of a device's Settings (this one's, or another iPhone's or iPad's
        on the same Wi-Fi) until it pairs: its record, stored by `keep`."""
        def on_event(kind, value):
            if kind == "waiting":
                with self.lock:
                    # A connection that ended took its code with it.
                    self.i["pairing_code"], self.i["pairing_waiting"] = "", True
                self.step("Waiting for Settings")
            elif kind == "suspended" and not self.i["pairing_code"]:
                self.step("iOS paused BariStore. Open Settings again.")
            elif kind == "code":
                code, attempt = value
                with self.lock:
                    self.i["pairing_code"] = code
                if keep:
                    self.step("Type the code on the other device")
                else:
                    self.step("Type the code in Settings (it shows in the Picture in Picture too)" if attempt == 1
                              else "Type the new code in Settings (it shows in the Picture in Picture too)")
            elif kind == "wrong":
                with self.lock:
                    self.i["pairing_code"] = ""
                self.step("Wrong code. Tap Pair with BariStore again: a new code comes (%d tries left)." % value)
            elif kind == "paired":
                self.step("Paired with %s" % value)

        try:
            return flow.run(on_event, self.cancelled, keep)
        except flow.Failed as e:
            raise TaskError(str(e))
        finally:
            with self.lock:
                self.i["pairing_code"], self.i["pairing_waiting"] = "", False

    # --- Apple ----------------------------------------------------------------------------------

    def apple(self):
        """The Apple ID's session: the one in use while its token is fresh,
        else the saved one with a new token (one the developer services
        refused is renewed). gsa.SessionEnded when Apple refuses it
        (`run_job` asks for a sign-in then). A task that went on off Wi-Fi
        waits for the internet first (`online`)."""
        self.online()
        with self.apple_lock:
            pair = self.apple_pair
            if pair and pair[1].token_fresh() and not pair[1].ended:
                return pair
            if pair and pair[1].ended:
                pair[1].xcode_expiry_ms = 0
                try:
                    pair[1].save()
                except OSError:
                    pass
            try:
                self.apple_pair = gsa.resume()
                return self.apple_pair
            except gsa.SessionEnded:
                self.apple_pair = None
                raise
            except Exception as e:
                # A network failure must not sign anyone out: the page keeps
                # the account and says what failed.
                log("apple: saved session unusable: %s" % e)
                if anisette.in_words(e):
                    raise TaskError(str(e)) from e
                raise TaskError("Couldn't check the saved sign-in (%s). Try again." % e)

    def reauthenticate(self):
        with self.lock:
            setup = self.i["setup"]
            email = setup["email"] if setup["signed_in"] else ""
        if not email:
            raise TaskError("Not signed in.")
        password = self.ask("password", "Apple ID password", email)
        if not password:
            raise Cancelled()
        return self.login(email, password, again=True, keep_team=True)

    def add_account(self, email, password):
        """One more Apple ID beside those here, in use from then on. One that is here already is signed in again. A
        sign-in that does not end well leaves everything as it was."""
        email = email.strip()
        here = next((k for k in accounts.listed() if k.account.email.lower() == email.lower()), None)
        ident = here.id if here else accounts.new(accounts.chosen())
        self.work_as(ident)
        try:
            done = self.login(email, password, again=bool(here))
        except BaseException:
            self.work_as(accounts.chosen())
            if not here:
                accounts.forget(ident)
            raise
        self.use_account(ident)
        return done

    def login(self, email, password, again=False, keep_team=False):
        """Renewals prefer the existing team. Manual renewal must keep it."""
        def ask(prompt):
            # Each other way as "answer<TAB>label" (the page shows a button for each).
            return self.ask("code", "Verification code", prompt.message,
                            ["%s\t%s" % (v, label) for v, label in prompt.options])

        if keep_team:
            self.online(need=True)
        else:
            self.online()
        self.step("Signing in to Apple")
        gs, account = gsa.login(email.strip(), password, ask, self.step)
        self.step("Loading your team")
        teams = portal_mod.Portal(gs, account).teams()
        if not teams:
            raise TaskError("This Apple ID has no developer team")
        with self.lock:
            kept = self.i["setup"]["team"] if again else ""
        team = next((t for t in teams if t.id == kept), None)
        if keep_team and kept and team is None:
            raise TaskError("Apple did not return the current developer team. Your session was not replaced.")
        team = team or teams[0]
        if len(teams) > 1 and team.id != kept:
            labels = ["%s (%s)" % (t.name, "free" if t.free else t.kind) for t in teams]
            pick = self.ask("choice", "Team", "Which team signs your apps?", labels)
            if pick not in labels:
                raise Cancelled()
            team = teams[labels.index(pick)]
        if keep_team:
            self.check_cancel()
        self.hide_names()
        try:
            account.save()
        except OSError as e:
            log("apple: the session could not be saved: %s" % e)
            raise TaskError("Signed in, but the session could not be saved (is the device full?).")
        gsa._save_route(*gs.route)
        save_team(team)
        with self.lock:
            self.i["app_ids"] = None
            self.i["setup"].update(signed_in=True, email=account.email, name=account.name(), team=team.id,
                                   team_name=team.name, free=team.free)
        with self.apple_lock:
            self.apple_pair = (gs, account)
        return "Signed in."

    # --- store ------------------------------------------------------------------------------------

    CATALOG_AGE = 3600      # the page coming in front refreshes a catalog older than this (seconds)

    def refresh_catalog(self):
        threading.Thread(target=self.refresh_catalog_now, daemon=True, name="catalog").start()

    def refresh_old_catalog(self):
        """The page came in front: a catalog last read over an hour ago is read
        again (BariStore can run for days; M7: no other refresh at the start)."""
        with self.lock:
            old = not self.i["refreshing"] and time.time() - self.catalog_at > self.CATALOG_AGE
        if old:
            log("store: the catalog is over an hour old: refreshing it")
            self.refresh_catalog()

    def refresh_catalog_now(self):
        """Reads every source that is on again, then makes every app's icon
        ready. One refresh at a time: asked while one runs, one more runs
        after it (the list may have changed meanwhile), and this call waits
        for that one (M1)."""
        with self.lock:
            if self.i["refreshing"]:
                self.refresh_again = True
                waiting = True
            else:
                self.i["refreshing"], waiting = True, False
                self.refreshed.clear()
        if waiting:
            self.refreshed.wait(180)
            return
        try:
            while True:
                with self.lock:
                    self.refresh_again = False
                try:
                    self.show_built(store.refresh())
                    self.move_keys()
                    if store.offline():
                        from . import doctor
                        # Issue 60: what the network is when no source's address is found.
                        log("store: no source's address could be found: %s; DNS %s" % (
                            "; ".join("%s %s" % kv for kv in netinfo.summary()), doctor.dns()))
                except Exception as e:
                    log("store: the refresh failed: %r" % e)
                    break
                with self.lock:
                    self.catalog_at = time.time()
                    if not self.refresh_again:
                        break
                log("store: the list changed during the refresh: once more")
        finally:
            with self.lock:
                self.i["refreshing"] = False
            self.refreshed.set()
            self.read_once.set()
        if not self.busy():
            prune_files()
        self._pictures()

    def _pictures(self):
        """Pictures no app or source shows now go; every app's icon made ready."""
        from . import icons, modules
        with self.lock:
            catalog, listed = self.i["catalog"], self.i["sources"]
        # Each app as its sources show it too (`by_source`: an app several sources list).
        shown = [f for a in catalog for f in [a, *(a.get("by_source") or {}).values()]]
        keep = [u for f in shown for u in (f.get("screenshots") or []) + [f.get("icon") or ""]]
        keep += [s.get("icon", "") for s in listed]
        keep += [u for e in install.installed() for u in (e.shown_icon(), e.icon_url)]
        keep += [a["icon"] for a in lcapps.saved_apps()]
        keep += [u for a in modules.on_offer().values() for u in a["screenshots"] + [a["icon"]]]

        def pictures():
            icons.prune(keep)
            icons.prefetch(list(dict.fromkeys(f.get("icon") or "" for f in shown)), icons.ICON)

        threading.Thread(target=pictures, daemon=True, name="icons").start()

    def sources_changed(self):
        """The catalog again from what each source gave last (no fetch), after
        the list changed: a source added, removed, turned off or on."""
        self.show_built(store.build())

    def show_built(self, built):
        """A catalog built, shown unless one of a newer list already is (two
        threads may build at once: a refresh ending as a source is added)."""
        if built is None:
            return
        with self.lock:
            if built.gen >= self.listed_gen:
                self.i["sources"], self.listed_gen = built.listed, built.gen
            if built.gen >= self.built_gen:
                self.index_catalog(built.catalog)
                self.i["catalog"], self.i["news"], self.built_gen = built.catalog, built.news, built.gen
            self.i["catalog_rev"] += 1

    def move_keys(self):
        """The installed apps whose source lists their identifier otherwise now: the key their updates are looked for
        under (store.moved_key). Not while a task runs, which writes the list too: at the next refresh then."""
        if not self.busy_lock.acquire(blocking=False):
            return
        try:
            with self.lock:
                catalog = self.i["catalog"]
            entries, moved = install.installed(), 0
            for e in entries:
                key = store.moved_key(catalog, e, self.origin(e))
                if key:
                    e.store_key, moved = key, moved + 1
            if moved:
                install.save_installed(entries)
                log("store: %d app(s) follow their own entry among those of one identifier" % moved)
        finally:
            self.busy_lock.release()

    def check_updates(self):
        """My Apps › Updates › Check: every source again, and whether a newer
        BariStore is published."""
        self.refresh_catalog_now()
        self.check_self_update()
        with self.lock:
            enabled = [s for s in self.i["sources"] if not s["off"]]
            if enabled and all(s.get("error") for s in enabled):
                raise TaskError("Could not load sources.")

    def _version(self, key, index):
        with self.lock:
            if isinstance(key, str) and key.startswith("module:"):
                from . import modules
                a = modules.offered(key)
            else:
                a = next((a for a in self.i["catalog"] if a["key"] == key), None)
            if a is None:
                raise TaskError("This app is no longer in the store.")
            if not 0 <= index < len(a["versions"]):
                raise TaskError("This version is no longer offered.")
            return a, dict(a["versions"][index])

    def selected(self, key, index, expected):
        app, v = self._version(key, index)
        if expected is not None and (not expected or store.offer_id(key, v) != expected):
            raise TaskError("This version is no longer offered.")
        return app, v

    def ipa_info(self, key, index, expected=None):
        """For the install sheet's App ID choice: how many extensions a store
        app has, how many of them Remove extensions takes out, and whether it has an Apple Watch app."""
        _, v = self.selected(key, index, expected)
        if v.get("account"):
            raise TaskError("Sign in to download this app.")
        if v.get("copy"):
            return {"extensions": 0, "removable": 0}       # a LiveContainer copy has none
        names = store.ipa_names(v)
        extensions, removable = bundle.extension_counts(names)
        return {"extensions": extensions, "removable": removable, "watch": bundle.has_watch_app(names)}

    def set_channel(self, bundle_id, channel):
        """My Apps › an app › Beta updates: which of its source's tracks
        Updates follows."""
        entries = install.installed()
        e = next((x for x in entries if x.bundle_id == bundle_id), None)
        if e is None:
            raise TaskError("BariStore did not install this app.")
        with self.lock:
            origin = self.origin(e)
            offered = any(v["source_url"] == origin and v["channel"] == channel
                          for a in self.i["catalog"] if a["key"] == e.store_key for v in a["versions"])
        if not offered:
            raise TaskError("Its source does not offer that track.")
        e.channel = channel
        install.save_installed(entries)
        return ""

    def set_proxy(self, kind, server, user, password):
        """Options › Proxy: the HTTP or SOCKS5 (`kind`) proxy for what
        BariStore asks of the internet, kept and used once it connects. A
        whole address is taken as well."""
        server, user = server.strip(), user.strip()
        try:
            server = server if "://" in server else "%s://%s" % (kind, server)
            kind, host, port, *own = http.proxy_address(server)
            if not urllib.parse.urlsplit(server).port:
                raise ValueError("no port")
            if user or password:
                own = [user, password]
            secret = "" if own[0] is None else ":".join(urllib.parse.quote(v, safe="") for v in own) + "@"
            address = "%s://%s%s:%d" % (kind, secret, "[%s]" % host if ":" in host else host, port)
            http.proxy_address(address)
        except ValueError:
            raise TaskError("Enter an HTTP or SOCKS5 proxy, such as 192.168.1.5:7890.")
        return self._use_proxy(address)

    def turn_proxy(self, on, forget=False):
        """Its switch: off at once, kept unless `forget`; on once it connects."""
        kept = state.settings()["proxy"]
        if on and kept:
            return self._use_proxy(kept)
        with self.lock:
            self.proxy_tries += 1
            self.i["proxy_check"] = None
            state.save_settings({"proxy": "" if forget else kept, "proxy_on": False})
        self.refresh_catalog()
        return ""

    def _use_proxy(self, address):
        """Nothing changes unless the internet is reached through it. The
        page is told by `proxy_check` too: it may be left, or loaded again,
        before this ends."""
        shown = dict(http.proxy_shown({"proxy": address, "proxy_on": True}), busy=True, error="")
        with self.lock:
            self.proxy_tries = tried = self.proxy_tries + 1
            self.i["proxy_check"] = shown
        error = ""
        try:
            github, _ = http.try_proxy(address)
        except http.ProxyError as e:
            log("%s" % e)
            error = e.said
        with self.lock:
            if tried != self.proxy_tries:
                raise TaskError("Cancelled.")       # turned off, or another one tried, meanwhile
            self.i["proxy_check"] = dict(shown, busy=False, error=error) if error else None
            if not error:
                state.save_settings({"proxy": address, "proxy_on": True})
        if error:
            raise TaskError(error)
        log("proxy: connected, GitHub %s" % ("answers" if github else "does not answer"))
        self.refresh_catalog()
        return "The proxy is connected." if github else "The proxy is connected, but GitHub does not answer through it."

    def set_endpoint(self, address):
        """Options › Loopback VPN › Remote endpoint: kept once the device is
        reached through it (before pairing: its pairing service); "" goes back to
        the loopback VPN."""
        address = address.strip()
        if address:
            try:
                host, port = session_mod.remote_address(address)
            except ValueError:
                raise TaskError("Enter an IPv4 address or a name, such as 100.64.0.5 or 100.64.0.5:49152.")
            if self.busy():
                raise TaskError("BariStore is busy with another task: try again once it ends.")
            try:
                _bounded(lambda: session_mod.try_remote(host, port, flow.load_record()), 45, session_mod.NO_ENDPOINT)
            except session_mod.OpenError as e:
                raise TaskError(str(e))
            log("device: a remote endpoint in place of the loopback VPN")
        self._drop_session()
        state.save_settings({"endpoint": address})
        return "The remote endpoint is connected." if address else ""

    def set_anisette(self, url):
        """Options › Anisette server: "" for automatic, else one of
        BariStore's servers or one the user added, which must answer as an
        anisette v3 server (asked first)."""
        url = url.strip().rstrip("/")
        if not url:
            state.save_settings({"anisette": ""})
            return "Automatic"
        if url not in anisette.servers() and url not in anisette.added():
            raise TaskError("Add the server first.")
        return self._choose_anisette(url)

    def add_anisette(self, url):
        """Options › Anisette server › Add: a server of the user's own (http://
        too, after the page's warning), checked, kept in the list and chosen."""
        url = url.strip().rstrip("/")
        host = url.removeprefix("https://") if url.startswith("https://") else \
            url.removeprefix("http://") if url.startswith("http://") else ""
        if not host or any(c.isspace() for c in host):
            raise TaskError("Enter the server's address, starting with https://")
        message = self._choose_anisette(url)
        listed = anisette.added()
        if url not in anisette.servers() and url not in listed:
            state.save_settings({"anisette_servers": listed + [url]})
        return message

    def remove_anisette(self, url):
        state.save_settings({"anisette_servers": [s for s in anisette.added() if s != url]})
        if anisette.chosen() == url:
            state.save_settings({"anisette": ""})

    def _choose_anisette(self, url):
        try:
            info = anisette.advertised(gsa.http_client(), url)
        except RuntimeError as e:
            log("anisette: %s" % e)
            raise TaskError(("%s did not answer. Try again." if isinstance(e, anisette.Unanswered) else
                             "%s cannot be used as an anisette server.") % url) from e
        state.save_settings({"anisette": url})
        log("anisette: chosen %s (%s)" % (url, info["client_info"]))
        shown = info["client_info"].split(">")[0].lstrip("<")
        return "Saved. %s answers as %s." % (url.split("://", 1)[-1], shown)

    def add_source(self, url):
        """A source added once it was read (M2, E9): its name."""
        try:
            s = store.add(url)
        except store.SourceError as e:
            raise TaskError(str(e))
        self.sources_changed()
        return s["name"]

    def remove_source(self, url):
        store.remove(url)
        self.sources_changed()

    def source_off(self, url, off):
        """A source turned off (kept, not read, its apps not shown) or on
        again (read at once)."""
        read = None
        if not off and store.kept(url) is None:
            try:
                read = store.read_source(url)
            except store.SourceError as e:
                raise TaskError(str(e)) from e
        try:
            store.set_off(url, off, read)
        except store.SourceError as e:
            raise TaskError(str(e))
        self.sources_changed()

    def order_sources(self, urls):
        store.order(urls)
        listed, gen = store.current()
        with self.lock:
            if gen >= self.listed_gen:
                self.i["sources"], self.listed_gen = listed, gen
                self.i["catalog_rev"] += 1

    IMPORT_MOST = 500

    def import_sources(self, urls):
        """Sources > Import (E22, the owner's S13): each address read and
        added, eight at a time, those that cannot be read left out. The
        task's answer: how many were added, already there, could not be read;
        each that could not, and why, for the page (`imported`)."""
        urls = list(dict.fromkeys(u.strip() for u in urls if isinstance(u, str) and u.strip()))
        if not urls:
            raise TaskError("No source addresses to import.")
        if len(urls) > self.IMPORT_MOST:
            raise TaskError("Up to %d sources can be imported at a time." % self.IMPORT_MOST)
        added, already, failed = [], [], []
        known = {store.address(u) for s in store.sources() for u in [s["url"]] + s["also"]}
        c = store.client()

        def one(url):
            if self.cancelled.is_set():
                return None
            if not url.startswith("https://") or any(ch.isspace() for ch in url):
                return "The address must start with https://"
            if store.address(url) in known:
                return False
            try:
                return store.read_source(url, c)
            except store.SourceError as e:
                return str(e)

        self.step("Adding sources: 0 of %d" % len(urls))
        with ThreadPoolExecutor(8) as pool:
            for start in range(0, len(urls), 24):
                group = urls[start:start + 24]
                reads = []
                for url, result in zip(group, pool.map(one, group)):
                    if result is False:
                        already.append({"url": url})
                    elif isinstance(result, str):
                        failed.append({"url": url, "why": result})
                    elif result is not None:
                        reads.append(result)
                try:
                    names, dup = store.import_batch(reads)
                    added.extend(names)
                    already.extend(dup)
                except store.SourceError as e:
                    failed.extend({"url": r["url"], "why": str(e)} for r in reads)
                if self.cancelled.is_set():
                    break
                n = start + len(group)
                self.progress("Adding sources: %d of %d" % (n, len(urls)), n * 100 / len(urls))
        self.sources_changed()
        with self.lock:
            self.i["imported"] = {"added": added, "already": [x["url"] for x in already], "failed": failed,
                                  "at": time.time()}
            self.i["catalog_rev"] += 1
        log("store: imported %d of %d sources (%d there, %d not read)" % (len(added), len(urls), len(already),
                                                                         len(failed)))
        if self.cancelled.is_set():
            raise Cancelled("Cancelled. %s" % self.import_summary(added, already, failed))
        return self.import_summary(added, already, failed)

    @staticmethod
    def import_summary(added, already, failed):
        return "Added: %d · Already there: %d · Not read: %d." % (len(added), len(already), len(failed))

    # --- links (links.py) ----------------------------------------------------------------------------

    def ask_sidestore(self, what):
        """Opens SideStore to hand over its `what` (certificate, which it asks about first, or pairing file): it opens
        a-Shell back with it (links.sidestore_url). Only that one answer is taken (`from_sidestore`)."""
        if what == "certificate":
            self.team()
        key = os.urandom(8).hex()
        self.sidestore = (what, key, time.monotonic() + SIDESTORE_WAIT)
        if not self.open_app(links.sidestore_url(what, key)):
            self.sidestore = None
            raise TaskError("SideStore did not open. Is it installed?")

    def from_sidestore(self, what, key, data, password):
        """SideStore's answer. Nothing of it goes to the page or the log: it holds a key."""
        asked, self.sidestore = self.sidestore, None
        if asked is None or asked[:2] != (what, key) or time.monotonic() > asked[2]:
            raise links.LinkError("This link cannot be opened.")
        if what == "certificate":
            started = self.spawn("Importing a certificate", None, lambda a: a.import_certificate(data, password))
        else:
            started = self.spawn("Pairing", None, lambda a: a.import_pairing(base64.b64decode(data)), renew=False)
        if not started:
            raise links.LinkError("BariStore is busy with another task: try again once it ends.")

    def open_link(self, link, window=""):
        """A link to show on the page of `window` (an iPad's other window; ""
        BariStore's own), made ready in the background: a source read (and
        named as it names itself), an app found, a certificate's files
        downloaded and checked (E5, E9, E10, E13). Its id."""
        if link.get("kind") == "sidestore":
            try:
                return self.from_sidestore(*link["parts"])
            except links.LinkError as e:
                log("links: sidestore: %s" % e)
                link = {"error": str(e)}
        with self.lock:
            self.link_seq += 1
            link = {"id": self.link_seq, "window": window, "kind": link.get("kind", ""),
                    "parts": list(link.get("parts", [])), "error": link.get("error", ""), "step": "reading",
                    "unasked": link.get("unasked") is True}
            self.i["link"] = link
        log("links: %s %s%s" % (link["kind"] or "a broken link", "" if link["kind"] in ("action", "module", *links.SENDS) else " ".join(link["parts"])[:300],
                                " (window %s)" % window if window else ""))
        threading.Thread(target=self._ready_link, args=(link["id"],), daemon=True, name="link").start()
        return link["id"]

    def _ready_link(self, n):
        with self.lock:
            link = dict(self.i["link"]) if self.i["link"] and self.i["link"]["id"] == n else None
        if link is None:
            return
        try:
            got = {} if link["error"] else self._resolve_link(link)
        except (TaskError, store.SourceError, links.LinkError) as e:
            got = {"error": str(e)}
        except Exception:
            log("links: %s:\n%s" % (link["kind"], traceback.format_exc()))
            got = {"error": "BariStore ran into an error. Options › Report a problem sends us the log."}
        with self.lock:
            if self.i["link"] and self.i["link"]["id"] == n:
                self.i["link"] = dict(self.i["link"], step="ready", **got)
        log("links: %s ready%s" % (link["kind"], ": " + got["error"] if got.get("error") else ""))

    def _catalog_app(self, bundle_id, source_url="", name=""):
        """The catalog's entry and version a link to `bundle_id` opens (with
        `source_url`, among that source's; with `name`, that app's). Apps
        that share the identifier (LiveContainer and LiveContainer +
        SideStore, Nuvio and Nuvio Enhanced) or sources that list it are not
        guessed between (owner): `choices` names each app with its source,
        the shortest name first, then the user's order of sources. Waits for
        the sources once when it is not there yet (E5)."""
        for attempt in (0, 1):
            with self.lock:
                order = {s["url"]: k for k, s in enumerate(self.i["sources"])}
                names = {s["url"]: s["name"] for s in self.i["sources"]}
                found = []
                for a in self.i["catalog"]:
                    if a.get("bundle_id") != bundle_id:
                        continue
                    for k, v in enumerate(a["versions"]):
                        app = v.get("app_name") or a["name"]
                        if (not source_url or v.get("source_url") == source_url) and (not name or app == name):
                            found.append((len(app), order.get(v.get("source_url"), len(order)), k, app, a["key"],
                                          v.get("source_url", ""), store.offer_id(a["key"], v)))
                waiting = not found and (self.i["refreshing"] or not self.read_once.is_set())
            if found or attempt or not waiting:
                break
            self.read_once.wait(120)
            self.refreshed.wait(120)
        if not found:
            return None
        choices, seen = [], set()
        for _, _, index, app, key, url, token in sorted(found):
            if (app, url) not in seen:          # one row for each app of each source (its first version)
                seen.add((app, url))
                choices.append({"key": key, "app": app, "version": index, "source": names.get(url, url), "offer": token})
        got = {k: choices[0][k] for k in ("key", "app", "version", "offer")}
        return dict(got, choices=choices) if len(choices) > 1 else got

    def _resolve_link(self, link):
        kind, parts = link["kind"], link["parts"]
        if kind in ("module", "action"):
            from . import modules
            # A module's command a Shortcut runs, where the user let it run without asking.
            return {"steps": links.steps(kind, parts), "unasked": link["unasked"] and kind == "module" and
                    modules.unasked(parts[0])}
        if kind == "app":
            got = self._catalog_app(parts[0])
            if got is None:
                raise TaskError("None of your sources has this app: %s." % parts[0])
            return got
        if kind == "ipa":
            return {"url": parts[0]}
        if kind in ("jit", "lcjit"):
            # A Home Screen icon (home.py): no question, tapping it is the ask; the page starts the JIT task.
            if kind == "lcjit":
                a = saved_lc_app(parts[0])
                if a is None:
                    raise TaskError("LiveContainer does not have %s, or hides or locks it." % parts[0])
                return {"bundle_id": a["bundle_id"], "name": a["name"]}
            e = installed_app(parts[0])
            if e is None:
                raise TaskError("BariStore did not install %s." % parts[0])
            return {"bundle_id": e.bundle_id, "name": e.name}
        if kind == "certificate":
            return self._link_certificate(parts[0], parts[1])
        if kind in links.SENDS:
            if links.PAIRING in links.SENDS[kind] and flow.load_record() is None:
                raise TaskError("This device is not paired yet.")
            if links.CERT in links.SENDS[kind] and not enterprise.load_all():
                self.team()
            return {"to": parts[0].partition("://")[0]}
        url = parts[0]
        have = store.listed_as(store.sources(), url)
        if have is not None:
            if kind == "source":
                return {"have": have["url"], "name": have["name"]}
            got = self._catalog_app(parts[1], have["url"])
            if got is None:
                raise TaskError("%s does not offer this app: %s." % (have["name"], parts[1]))
            return dict(got, have=have["url"], name=have["name"])
        try:
            read = store.read_source(url)
        except store.SourceError as e:
            raise TaskError("The source could not be read. %s" % e)
        same = next((s for s in store.sources() if read["identifier"] and s["identifier"] == read["identifier"]), None)
        if same is not None:
            return self._resolve_link(dict(link, parts=[same["url"]] + parts[1:]))
        got = {"name": read["name"], "apps": len(read["apps"]), "url": url}
        if kind == "sourceapp":
            kept = {}
            for a in read["apps"]:
                kept.setdefault(a["key"], a)        # as the catalog keeps them: the first of a key
            apps = sorted({(len(a["name"]), a["name"]) for a in kept.values() if a.get("bundle_id") == parts[1]})
            if not apps:
                raise TaskError("%s does not offer this app: %s." % (read["name"], parts[1]))
            got["app"] = apps[0][1]
            if len(apps) > 1:
                got["names"] = [n for _, n in apps]       # the question asks which opens (owner)
        with self.lock:
            if self.i["link"] and self.i["link"]["id"] == link["id"]:
                self.i["link"]["read"] = read        # added from it, not read twice
        return got

    LINK_FILE_MOST = 1 << 20

    def _link_certificate(self, p12_url, profile_url):
        """A certificate's two files, downloaded and checked before any
        password is asked (E10): a .p12 and a provisioning profile."""
        def fetch(url, failed, too_big):
            try:
                r = store.get(store.client(), url, "*/*")
                if not r.ok:
                    r.close()
                    raise TaskError("%s It answered HTTP %d." % (failed, r.status))
                parts, size = [], 0
                while size <= self.LINK_FILE_MOST:
                    piece = r.chunk()
                    if not piece:
                        return b"".join(parts)
                    parts.append(piece)
                    size += len(piece)
                r.close()
            except http.HttpError as e:
                log("links: %s: %s" % (url, e))
                raise TaskError("%s %s" % (failed, store.why(e)))
            raise TaskError(too_big)

        p12_data = fetch(p12_url, "The certificate could not be downloaded.",
                         "The certificate's file is too big to be a .p12.")
        if not p12.is_p12(p12_data):
            raise TaskError("The certificate's file is not a .p12.")
        profile = fetch(profile_url, "The profile could not be downloaded.",
                        "The profile's file is too big to be a provisioning profile.")
        try:
            plist = bundle.profile_plist(profile)
        except bundle.BundleError:
            plist = None
        if not plist or not isinstance(plist.get("TeamIdentifier"), list):
            raise TaskError("The profile's file is not a provisioning profile.")
        team = plist.get("TeamName") if isinstance(plist.get("TeamName"), str) else ""

        def name(url):
            return urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1])[:80]
        return {"p12": base64.b64encode(p12_data).decode(), "profile": base64.b64encode(profile).decode(),
                "team": team, "p12_name": name(p12_url), "profile_name": name(profile_url)}

    def link_add(self, n, app=""):
        """A link's source added, as it was read for the question (E9): its
        name, and the app a source + app link opens in it (`app`: the one
        chosen of those that share the identifier)."""
        with self.lock:
            link = self.i["link"] if self.i["link"] and self.i["link"]["id"] == n else None
            read = link.get("read") if link else None
        if link is None or link["kind"] not in ("source", "sourceapp") or link.get("step") != "ready":
            raise TaskError("This link is no longer open.")
        try:
            s = store.add(link["parts"][0], read=read)
        except store.SourceError as e:
            raise TaskError(str(e))
        self.sources_changed()
        got = self._catalog_app(link["parts"][1], s["url"], app) if link["kind"] == "sourceapp" else None
        got = {k: got[k] for k in ("key", "app", "version", "offer")} if got else {}
        return {"ok": True, "message": s["name"], "url": s["url"], **got}

    def link_send(self, n):
        """(the task's title, its job) of a link that sends, once the user said yes to it: the certificate BariStore
        signs with, the pairing file, or both, opened in the app the question named. Neither the page nor the log gets
        any of it."""
        with self.lock:
            link = self.i["link"]
            if not link or link["id"] != n or link["step"] != "ready" or link["kind"] not in links.SENDS or link["error"]:
                raise TaskError("This link is no longer open.")
            self.i["link"] = None
        kind, address, to = link["kind"], link["parts"][0], link["to"] + "://"

        def job(app):
            values = {}
            if links.CERT in links.SENDS[kind]:
                cert = app.signing_cert()
                values[links.PASSWORD] = install.p12_password()
                values[links.CERT] = base64.b64encode(p12.pkcs12(cert.der, cert.key, values[links.PASSWORD], "BariStore")).decode()
            if links.PAIRING in links.SENDS[kind]:
                record = flow.load_record()
                if record is None:
                    raise TaskError("This device is not paired yet.")
                values[links.PAIRING] = base64.b64encode(record.remote_only_xml()).decode()
            app.step("Opening the link…")
            opened = ashell.open_url(links.filled(address, values), lambda: app.hidden_at)
            log("links: %s %s" % (to, "opened" if opened else "not opened"))
            if not opened:
                raise TaskError("No app opened %s. Is it installed?" % to)
            return "Sent."
        return "Sending to %s" % to, job

    def link_done(self, n):
        with self.lock:
            if self.i["link"] and self.i["link"]["id"] == n:
                self.i["link"] = None

    def team(self):
        with self.lock:
            s = self.i["setup"]
            if not s["team"]:
                raise TaskError("Sign in to Apple first (Options › Apple ID).")
            return portal_mod.Team(s["team"], s["team_name"], "", s["free"] if s["free"] is not None else True)

    def team_checked(self, apple):
        """The team, with whether it is a free one: asked from Apple once for a
        sign-in from before BariStore kept it (free when Apple does not say)."""
        team = self.team()
        with self.lock:
            if self.i["setup"]["free"] is not None:
                return team
        try:
            teams = portal_mod.Portal(apple[0], apple[1]).teams()
            found = next((t for t in teams if t.id == team.id), None)
            team.free = found.free if found else True
            save_team(team)
            with self.lock:
                self.i["setup"]["free"] = team.free
            log("apple: the team is %s" % ("a free one" if team.free else "a paid one"))
        except (portal_mod.HeadersUnavailable, portal_mod.SessionEnded):
            raise
        except portal_mod.PortalError as e:
            log("apple: whether the team is free is unknown (%s)" % e)
        return team

    def job(self, signer="", other=None, session=None, download=False):
        """The start of an install, update or refresh: the device (with
        Developer Mode on) and what signs: the enterprise certificate whose
        serial `signer` is, or the Apple ID and its team ("apple"; when none
        is named, the Apple ID if signed in, else the first certificate).
        `other`: one of a module's devices, and its open `session`.
        `download`: an app is downloaded and signed before the device is
        needed: without the loopback VPN the task begins with that (issue
        131: some reach GitHub only through another VPN, and iOS has one)."""
        if other is not None:
            if signer == "none":
                return Job(session, None, portal_mod.Team("", "", "", False), session.udid, other.name, other=other)
            signer = signer or ("apple" if self.signed_in() else "")
            ent = None if signer == "apple" else next(
                (c for c in enterprise.load_all() if signer in ("", c.serial)), None)
            if ent is not None:
                if other.tv:
                    try:
                        ent = ent.for_tv(session.udid)
                    except enterprise.EnterpriseError as e:
                        raise TaskError(str(e))
                return Job(session, None, portal_mod.Team(ent.team, ent.team_name, "enterprise", False), session.udid,
                           other.name, ent, other=other)
            if signer != "apple":
                raise TaskError("Sign in to Apple first (Options › Apple ID).")
            self.step("Checking your Apple ID")
            apple = self.apple()
            return Job(session, apple, self.team_checked(apple), session.udid, other.name, other=other)
        self.step("Connecting")
        # A module's app that is installed as it is signed ("none") needs the device alone.
        # Off Wi-Fi on mobile data (S27): the device only at its step, in Airplane Mode.
        cellular = self.mobile_data()
        vpn = download and not cellular and self.without_vpn()
        s = None if cellular or vpn else self.device()
        reach = None if s else self.after_vpn if vpn else self.airplane
        with self.lock:
            if self.i["setup"]["devmode"] is False:
                raise TaskError(DEVMODE_OFF)
        if signer == "none":
            udid, name = self.device_ids(s)
            return Job(s, None, portal_mod.Team("", "", "", False), udid, name or "iOS device", reach=reach,
                       vpn=vpn)
        if signer != "apple":
            certs = enterprise.load_all()
            ent = next((c for c in certs if c.serial == signer), None) if signer else \
                certs[0] if certs and not self.signed_in() else None
            if signer and ent is None:
                raise TaskError("That certificate is no longer in BariStore.")
            if ent is not None:
                return self.enterprise_job(s, ent, reach, vpn)
        self.step("Checking your Apple ID")
        apple = self.apple()
        team = self.team_checked(apple)
        udid, name = self.device_ids(s)
        if not udid:
            raise TaskError("This device's UDID is unknown. Pair again (Options › Pairing).")
        return Job(s, apple, team, udid, name or "iOS device", reach=reach, vpn=vpn)

    def device_ids(self, s):
        """The device's (UDID, name): the live session `s`'s, else what was kept."""
        with self.lock:
            return (s.udid if s else "") or self.i["setup"]["udid"], self.i["setup"]["device_name"]

    def signed_in(self):
        with self.lock:
            return self.i["setup"]["signed_in"]

    def signer_of(self, entry, certs):
        """What signs an installed app again: the enterprise certificate that
        signed it while BariStore has it, else the Apple ID ("" when no one
        is signed in: the first certificate then, as job says); "none" for
        one that is installed as it came signed."""
        if entry.options.keep_signature:
            return "none"
        if any(c.serial == entry.cert_serial for c in certs):
            return entry.cert_serial
        return "apple" if self.signed_in() else ""

    def jobs(self, download=False):
        """A job for each signer a task meets, made once; the Apple ID of the app asked for is at work from then on."""
        made, certs = {}, enterprise.load_all()

        def of(entry):
            signer = self.signer_of(entry, certs)
            if signer == "apple":
                self.work_as(self.account_of(entry))
            key = signer, state.account
            if key not in made:
                made[key] = self.job(signer, download=download)
            return made[key]
        return of, made

    def enterprise_job(self, s, ent, reach=None, vpn=False):
        udid, name = self.device_ids(s)
        return Job(s, None, portal_mod.Team(ent.team, ent.team_name, "enterprise", False), udid, name or "iOS device",
                   ent, reach, vpn=vpn)

    def downloading(self):
        """A download's progress, as the task sheet shows it."""
        def show(done, total):
            known = total and total >= done
            pct = done * 100 // total if known else None
            def mb(n):
                return ("%.2f" % (n / 1000000)).rstrip("0").rstrip(".")
            text = "Downloading %s of %s MB" % (mb(done), mb(total)) if known else "Downloaded %s MB" % mb(done)
            self.progress(text, pct)
        return show

    def fetch(self, v):
        """A version's IPA downloaded (the internet first: `online`)."""
        self.online()
        return store.download(v, self.downloading())

    def asker(self):
        """Questions from install.py, shown as the page's choice sheet."""
        return lambda title, message, options: self.ask("choice", title, message, options)

    @staticmethod
    def portal(job):
        return portal_mod.Portal(job.apple[0], job.apple[1], bool(job.other and job.other.tv))

    def ensure_shared(self, job):
        """What Apple says once for every app of the task (install.Shared)."""
        if job.shared[0] is None:
            job.shared[0] = install.shared(self.portal(job), job.team.id, job.udid,
                                           job.device_name, job.device_ids(self.i["device_apps"]), self.asker())
            # What the install verified: LiveContainer's certificate right after needs no Apple (`signing_cert`).
            if job.enterprise is None and not job.other:
                self.cert_kept = (job.team.id, job.shared[0].cert)

    def work_for(self, original_id, reuse):
        """An install that replaces a copy BariStore installed is signed by the Apple ID that signed the copy, while
        it is here: iOS lets no other team's take its place (issue 160)."""
        copy = replaced(original_id, reuse)
        if copy is not None:
            self.work_as(self.account_of(copy))

    def install_version(self, key, index, opts, reuse, signer="", expected=None, review=None):
        from . import modules
        entry, v = self.selected(key, index, expected)
        if v.get("platform") == "tv":
            raise TaskError(install.FOR_TV)
        origin = entry["key"] if entry.get("module") else ""
        plan = modules.approved(self.modules, review, entry["bundle_id"], origin)
        v = modules.release_of(plan, v)
        self.work_for(entry["bundle_id"], reuse)
        job = self.job("none" if plan and plan["changes"].get("keep_signature") else signer, download=True)
        started = time.monotonic()
        if entry.get("module") and v.get("account"):
            self.online()
            ipa_path = modules.private_download(self, key, v)
        else:
            ipa_path = self.fetch(v)
        self.selected(key, index, expected)
        log("install: downloaded in %.1f s" % (time.monotonic() - started))
        if entry.get("module") or plan:
            # Modules know the app by its identifier: the one its source names must be the one that came.
            original = bundle.peek(ipa_path).id
            if not v.get("copy") and not modules.same(original, entry["bundle_id"]):
                raise TaskError("The IPA is another app: %s." % original)
        e = Installed(original_id=entry["bundle_id"], name=v.get("app_name") or entry["name"], version=v["version"],
                      source_url="" if entry.get("module") and v.get("sha256") else v["url"],
                      ipa_path=ipa_path, icon_url=store.as_shown(entry, v)["icon"], store_key=entry["key"], origin=v["source_url"],
                      channel=v["channel"], version_date=v.get("date", ""))
        opts = opts.but(copy=v.get("copy") or "")
        reuse = replacing(e, reuse)
        opts = self.with_modules(plan, e, opts)
        done = self.sign_and_install(job, e.ipa_path, opts, reuse, e)
        return done + self.finish(job)

    def with_modules(self, plan, entry, opts):
        """What the modules of `plan` change of the app `entry` is about to be: its IPA is the changed one from here.
        Returns the options it is signed with."""
        from . import modules
        if not plan:
            entry.modules = {}
            return opts
        came = entry.ipa_path
        entry.ipa_path, opts = modules.process(self, plan, came, opts)
        entry.modules = modules.remembered(plan, entry.ipa_path != came)
        return opts

    def _received(self, path):
        if os.path.dirname(os.path.abspath(path)) != os.path.abspath(state.path("ipas")):
            raise TaskError("That file is not one BariStore received.")

    def fetch_ipa(self, url):
        """Add IPA from an address (feature 8, a link's `ipa`): downloaded
        into ipas/ as the page's upload is, a piece at a time, Cancel heard
        between pieces; then the app inside is read for its page, which shows
        it before anything is installed."""
        from . import icons
        self.online()
        self.step("Downloading the IPA")
        d = state.path("ipas")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "added-%s.ipa" % os.urandom(6).hex())
        show, done = self.downloading(), 0
        try:
            try:
                r = store.get(store.client(url), url, "*/*")
                if not r.ok:
                    r.close()
                    raise TaskError("It answered HTTP %d." % r.status)
                total = r.content_length() or 0
                with open(path, "wb", buffering=1 << 20) as f:
                    while True:
                        if self.cancelled.is_set():
                            r.close()
                            raise Cancelled()
                        piece = r.chunk()
                        if not piece:
                            break
                        try:
                            f.write(piece)
                        except OSError:
                            r.close()
                            raise TaskError("Cannot save the file (is the device full?).")
                        done += len(piece)
                        show(done, total)
            except http.HttpError as e:
                log("add ipa: %s: %s" % (url, e))
                raise TaskError(store.why(e))
            if total and done != total:
                raise TaskError("The download broke off (%d of %d MB)." % (done // 1000000, total // 1000000))
            info = bundle.peek(path)
        except BaseException:
            try:
                os.remove(path)
            except OSError:
                pass
            raise
        log("add ipa: %s %s from %s (%d MB)" % (info.id, info.version, url, done // 1000000))
        with self.lock:
            n = (self.i["added"] or {}).get("id", 0) + 1
            self.i["added"] = {"id": n, "path": path, "url": url, "name": info.name, "bundle_id": info.id,
                               "version": info.version, "size": done, "icon_url": icons.ipa_icon_url(path),
                               "info": {"extensions": info.extensions, "removable": info.removable,
                                        "watch": info.watch}}
        return "%s %s" % (info.name, info.version)

    def install_local(self, path, opts, reuse, signer="", url="", review=None):
        """Installs an IPA the user picked (sent by the page into ipas/), or
        downloaded from `url` (kept: a refresh after its file was cleared
        downloads it again)."""
        from . import icons
        self._received(path)
        from . import modules
        info = bundle.peek(path)
        plan = modules.approved(self.modules, review, info.id)
        self.work_for(info.id, reuse)
        job = self.job("none" if plan and plan["changes"].get("keep_signature") else signer, download=True)
        e = Installed(original_id=info.id, name=info.name, version=info.version, ipa_path=path,
                      icon_url=icons.ipa_icon_url(path), source_url=url)
        reuse = replacing(e, reuse)
        opts = self.with_modules(plan, e, opts)
        done = self.sign_and_install(job, e.ipa_path, opts, reuse, e)
        return done + self.finish(job)

    def sign_and_install(self, job, ipa, opts, reuse, entry, later=False):
        """Signs and installs `ipa` as `entry`. When iOS refuses an app whose
        extensions were signed with its profile (Use main profile), the user
        picks another way (`main_profile_refused`), and the next try keeps
        the App ID and the identifiers the refused one had. `later`: signed
        only, its Ready for install_ready (Job.later)."""
        new = not entry.bundle_id
        if new and job.enterprise is not None and opts.keep_id and not reuse.typed:
            self.not_beside_its_copy(job, ipa, opts)
        if later:
            return self.held(self._prepare(job, ipa, opts, reuse, entry, new))
        return self.install_ready(job, self._prepare(job, ipa, opts, reuse, entry, new), ipa, opts)

    def install_ready(self, job, ready, ipa=None, opts=None):
        """The install of an app signed now or earlier (`ready`). `ipa`,
        `opts`: what it was signed from (its entry's, when None)."""
        entry, new, opts = ready.entry, ready.new, opts or ready.opts
        try:
            return self._put(job, ready)
        except services.ServiceError as e:
            self.beside_refused(job, e, opts, entry, new)
            # Its App IDs and profiles again, from Apple: Airplane Mode keeps it from there.
            other = None if job.cellular else self.main_profile_refused(job, e, opts, entry)
            if other is None:
                raise
            return self._put(job, self._prepare(job, ipa or entry.ipa_path, other, install.Reuse(), entry, new))

    def beside_refused(self, job, error, opts, entry, new):
        """iOS refused an app kept under its own identifier where its App
        Store copy is (issue 57): said so, with Install beside it."""
        if new and job.enterprise is not None and opts.keep_id and entry.bundle_id == entry.original_id \
                and "applicationidentifier" in str(error).lower().replace(" ", "").replace("-", ""):
            self.offer_beside(entry.name)

    def not_beside_its_copy(self, job, ipa, opts):
        """Keep the original identifier (issue 57) puts an app where its own
        copy from the App Store (or another's) is: iOS refuses one signed by
        another team in its place. Said before anything is signed, with
        Install beside it (the identifier BariStore gives it). Where the
        device comes last its last list is looked at."""
        info = bundle.peek(ipa)
        if opts.copy:
            return          # a copy of LiveContainer has an identifier of its own
        try:
            if not job.later:
                self.load_device_apps()
        except Exception as e:
            log("install: the device's apps could not be read (%s): its last list is looked at" % e)
        with self.lock:
            there = any(d.get("bundle_id") == info.id for d in self.i["device_apps"] or [])
        if there and not any(e.bundle_id == info.id for e in install.installed()):
            self.offer_beside(info.name)

    def offer_beside(self, name):
        with self.lock:
            asked = dict(self.task_request)
        if asked.get("action"):
            self.offer_next(dict(asked, label="Install beside it", keep_id=False, custom_id=""))
        raise TaskError("%s from the App Store is on this device: iOS does not let another copy take its place." % name)

    def main_profile_refused(self, job, error, opts, entry):
        """How to install an app iOS refused with its extensions on its
        profile, for what that can cause (their signature, entitlements,
        identifiers or profile): an App ID for each extension, or without
        them; None: the refusal stands (Cancel, no page to ask on, or a
        refusal of another kind)."""
        why = str(error)
        extensions = [i for i in entry.ids.values() if i != entry.bundle_id]
        if job.enterprise is not None or not opts.main_profile or not extensions or \
                not why.startswith("install failed:") or \
                not any(w in why.lower() for w in SIGNING_WORDS):
            return None
        log("install: iOS refused %s with its extensions on the main profile: %s" % (entry.name, why))
        sh = job.shared[0]
        more = sum(1 for i in extensions if not any(a.identifier == i for a in (sh.app_ids if sh else [])))
        each = "An App ID for each extension (%d more)" % more if more else "An App ID for each extension"
        without = "Install without extensions"
        options = [each] + ([] if opts.remove_extensions else [without]) + ["Cancel"]
        pick = self.ask("choice", "Main profile refused",
                        "iOS refused %s with its extensions on the main profile." % entry.name, options)
        if pick == each:
            return opts.but(main_profile=False)
        if pick == without:
            return opts.but(remove_extensions=True, main_profile=False)
        return None

    def _authorize_handoff(self, entry):
        def approve(kind, bid, serial):
            title = "Send the pairing file?" if kind == "pairing" else "Send the signing key and certificate?"
            if self.ask("choice", title, "%s (%s)" % (entry.name, bid), ["Share", "Cancel"]) != "Share":
                raise Cancelled()
        return approve

    def _prepare(self, job, ipa, opts, reuse, entry, new):
        """Everything before the device: App IDs, profiles, the signing."""
        if opts.effects:
            from . import modules
            came = ipa
            ipa, opts = modules.settle(ipa, opts, bundle.peek(ipa).id)
            entry.ipa_path = ipa
            if ipa != came:
                entry.modules = {"changed": True}
        facts = job.session.properties if job.other else self.facts or {"OSVersion": ashell.ios_version()}
        install.fits(ipa, facts, bool(job.other and job.other.tv))
        previous = (entry.bundle_id, dict(entry.ids)) if entry.bundle_id else None
        moved = None
        if previous and entry.team != job.team.id and (entry.team or job.enterprise is not None):
            # Signed by another team (an Apple ID's, or a certificate's): iOS refuses an app under the same
            # identifier with another application-identifier, so it is installed anew beside that copy.
            moved, previous = entry.bundle_id, None
        authorize = self._authorize_handoff(entry)
        if opts.keep_signature:
            self.step("Checking the app")
            prepared = install.as_signed(ipa, job.udid)
        elif job.enterprise is not None:
            if opts.increased_memory and job.enterprise.entitlements.get(install.INCREASED_MEMORY) is not True:
                raise TaskError("This profile does not allow Increased Memory Limit.")
            with libraries.in_app(ipa, opts.libraries) as whole:
                prepared = enterprise.prepare_and_sign(job.enterprise, whole, opts, previous, self.step, self.progress,
                                                       reuse.pick if reuse.typed else "")
        else:
            if job.vpn and opts.watch_app and not opts.remove_extensions and bundle.peek(ipa).watch:
                job.session     # its Apple Watch app is signed for the paired watch, which only the device names
            ctx = install.Context(job.apple[0], job.apple[1], job.team, job.udid, job.device_name,
                                  job.device_ids(self.i["device_apps"]), self.asker(), reuse, previous,
                                  bool(job.other and job.other.tv))
            ctx.authorize = authorize
            with libraries.in_app(ipa, opts.libraries) as whole:
                prepared = install.prepare_and_sign(ctx, job.shared, whole, opts, self.step, self.progress)
        if install.reads_pairing_file(prepared.kind) and flow.load_record() and not job.other:
            authorize("pairing", prepared.main_id, prepared.cert_serial)
        if not entry.version:
            entry.version = prepared.version
        got = bundle.peek(ipa)
        entry.ipa_version, entry.ipa_build, entry.ipa_id = got.version, got.build, got.id
        entry.bundle_id, entry.kind, entry.cert_serial = prepared.main_id, prepared.kind, prepared.cert_serial
        if moved == entry.bundle_id:
            moved = None        # under the same identifier after all: no old copy is left
        entry.ids, entry.increased_memory = prepared.ids, prepared.increased_memory
        entry.profile_groups = getattr(prepared, "profile_groups", {})
        entry.jit_requests, entry.jit_read = prepared.requests, True
        if opts.rename:
            entry.name = opts.rename
        entry.team, entry.expires, entry.custom_icon, entry.options = job.team.id, prepared.expires, opts.icon, opts
        return Ready(entry, prepared, opts, new, moved)

    def held(self, ready):
        """A Ready kept while others are signed: its signed IPA in a file of
        its own (the next signing writes signed.ipa again)."""
        path = install.signed_path()[:-len(".ipa")] + "-%s.ipa" % os.urandom(4).hex()
        os.replace(ready.prepared.path, path)
        ready.prepared.path = path
        return ready

    def _put(self, job, ready):
        """The app signed (`ready`) sent to the device and installed."""
        entry, prepared, opts, new, moved = ready.entry, ready.prepared, ready.opts, ready.new, ready.moved
        started = time.monotonic()

        submitted = False
        finished = threading.Event()

        def watch_radio():
            # Keep receiving installation_proxy replies even if iOS needs
            # connectivity to finish and sends no further progress.
            while not finished.is_set():
                online = netinfo.cellular_up() is True or bool(netinfo.wifi_joined())
                with self.lock:
                    if finished.is_set():
                        return
                    self._task()["note"] = "" if online else WAIT_OFF
                if online or finished.wait(WAIT_POLL):
                    return

        def end_prompt():
            with self.lock:
                finished.set()
                self._task()["note"] = ""

        def status(stage, pct):
            nonlocal submitted
            # The first Installing callback follows the Install command.
            # Switching at Sending 100% would interrupt the service open.
            if job.cellular and stage == "Installing" and not submitted:
                submitted = True
                try:
                    threading.Thread(target=watch_radio, daemon=True, name="install-radio").start()
                except RuntimeError:
                    with self.lock:
                        self._task()["note"] = WAIT_OFF
            if stage == "Sending":
                text = "Sending %d%%" % pct
            elif stage == "Preparing":
                text = "Preparing installation"
            elif stage == "Finishing":
                text = "Finishing installation"
            elif stage == "Extracting":
                text = "Unpacking the app"
            elif stage == "Verifying":
                text = "Verifying the app"
            elif stage == "Registering":
                text = "Registering the app"
            elif pct is not None:
                text = "Installing %d%%" % pct
            else:
                text = "Waiting for iOS to install the app"
            self.progress(text, pct)

        session = job.session       # on mobile data: Airplane Mode first (S27), Cancel heard meanwhile
        self.check_cancel()
        before = None
        for last in (False, True):
            try:
                before = _bounded(lambda: services.installed_apps(session), 8, "no app list")
                break
            except Exception as error:
                log("install: no pre-install list: %s" % error)
            if not last:
                # The tunnel may have gone while the app was signed; nothing was sent yet.
                self._drop_session()
                session = job._session = self.device(airplane=job.cellular)
        self.check_cancel()
        self.uncancellable = True
        # From here the app is iOS's: Cancel waits for its end (the pairing file too).
        try:
            try:
                def confirm():
                    nonlocal session
                    # A reset may have taken the entire tunnel down: it is
                    # opened again, and only browsed. Never replay an Install.
                    # iOS goes on by itself meanwhile, longer with a big app.
                    if submitted:
                        end_prompt()
                    self.step("Checking installation", cancel=False)
                    self._drop_session()
                    end = time.monotonic() + CONFIRM_FOR + prepared.size / CONFIRM_RATE
                    done = False
                    while not done:
                        try:
                            session = job._session = self.device(airplane=job.cellular)
                            done = install.landed(entry, before, _bounded(
                                lambda: services.installed_apps(session), 12, "no app list"))
                        except Exception as error:
                            log("install: could not check the app: %s" % error)
                            self._drop_session()
                        if not done:
                            if time.monotonic() >= end:
                                break
                            time.sleep(CONFIRM_EVERY)
                    services.clear_staging(session)
                    return done

                no_watch = ""
                if prepared.for_watch is False:
                    # On mobile data the app was signed before the device, and its watch, could be asked.
                    no_watch = " Its Apple Watch app was not installed. Join Wi-Fi and try again." if job.cellular else \
                        " No paired Apple Watch was found."

                def to_watch(ipa):
                    nonlocal no_watch
                    why = self.put_on_watch(session, ipa, entry.bundle_id, prepared.expires, cancel=False)
                    no_watch = " Its Apple Watch app was not installed. " + why if why else ""

                try:
                    install.install_signed(session, prepared.path, entry, status, confirm if before else None,
                                           to_watch if prepared.for_watch and job.team.free else None)
                finally:
                    if submitted:
                        end_prompt()
                        # Recheck the route before another IPA in this batch.
                        job._session = None
            except install.RegistryError:
                self.pending_records[entry.bundle_id] = (entry, moved)
                raise
            self.pending_records.pop(entry.bundle_id, None)
            log("install: sent and installed %d MB in %.1f s" % (prepared.size // 1000000,
                                                                     time.monotonic() - started))
            try:
                self.places_seen(_bounded(lambda: services.installed_apps(session), 8, "no app list"))
            except Exception as error:
                log("install: its folder on the device is not known: %s" % error)
            if job.enterprise is None:
                install.tidy_profiles(session, entry.team)
            if moved:
                log("install: %s is %s now; %s, signed by another team, stays until it expires" % (
                    entry.name, entry.bundle_id, moved))
                try:
                    install.save_installed([e for e in install.installed() if e.bundle_id != moved])
                except install.InstallError:
                    self.pending_records[entry.bundle_id] = (entry, moved)
                    raise
                job.moved.append(entry.name)
            record = flow.load_record()
            if record and install.reads_pairing_file(entry.kind):
                self.step("Giving the app the pairing file")
                try:
                    install.place_pairing_file(session, prepared.main_id, entry.kind, record)
                except Exception as e:
                    log("install: pairing file not placed: %s" % e)
            with self.lock:
                self.i["app_ids"] = None
            # A new app and no other: the user has not trusted the Apple ID yet (one that replaced another
            # under its App ID keeps that one's trust).
            first = new and len(install.installed()) <= 1
            job.first = job.first or first
            job.signed.append(entry.bundle_id)
            memory = " Apple did not add Increased Memory Limit to its profile." \
                if opts.increased_memory and not prepared.increased_memory else ""
            trust = (" First trust %s in Settings › General › VPN & Device Management." % (
                job.team.name if job.enterprise else "your Apple ID")) if first and not opts.keep_signature else ""
            old = " Delete its old copy." if moved else ""
            for then in ready.after:
                then()
            return "%s is installed.%s%s%s%s" % (entry.name, old, no_watch, memory, trust)
        finally:
            self.uncancellable = False

    def put_on_watch(self, session, ipa, bundle_id, until, cancel=True):
        """The Apple Watch app of the signed `ipa` on the paired watch: from the device's copy watchOS takes no free
        team's app, so it is sent to the watch itself. Why it was not, in words; "" when it was. `until`: when it ends."""
        installing = lambda: self.step("Installing on the Apple Watch", cancel=cancel)
        installing()
        why = ""
        try:
            watch.install(session, ipa, lambda: self.step("Tap Trust on the Apple Watch", cancel=cancel), installing)
        except Cancelled:
            raise
        except watch.TooOld as error:
            log("watch: not installed: %s" % error)
            why = "It does not run on this watch."
        except Exception as error:      # the device's app is in place all the same
            log("watch: not installed: %s" % error)
            return "Unlock the watch and try again."
        entries = install.installed()
        for e in entries:
            if e.bundle_id == bundle_id:
                e.watch_until = until
        try:
            install.save_installed(entries)
        except install.InstallError as error:
            log("watch: when it ends was not kept: %s" % error)
        return why

    def places_seen(self, apps):
        """The folder of each app BariStore installed since it last looked (`Installed.path`), from the device's
        `apps`."""
        at = {a.get("CFBundleIdentifier"): a["Path"] for a in apps if isinstance(a.get("Path"), str)}
        entries = install.installed()
        new = [e for e in entries if not e.path and at.get(e.bundle_id)]
        for e in new:
            e.path = at[e.bundle_id]
        if new:
            install.save_installed(entries)

    def save_records(self):
        if not self.pending_records:
            return ""
        replaced = set(self.pending_records) | {old for _, old in self.pending_records.values() if old}
        kept = [e for e in install.installed() if e.bundle_id not in replaced]
        install.save_installed(kept + [entry for entry, _ in self.pending_records.values()])
        self.pending_records.clear()
        with self.lock:
            self.i["app_ids"] = None
        return "Done"

    def finish(self, job):
        """The end of an install, update or refresh: LiveContainer, signed by
        this task with a certificate it was not given yet, gets that one for
        its JIT-less mode: it opens and stores it. Before the user trusts the
        Apple ID (the first app) iOS opens nothing, so a button offers it
        then. What the done message adds."""
        sh = job.shared[0]
        if sh is None:
            return ""
        cert = sh.cert
        lc = next((e for e in install.installed() if e.bundle_id in job.signed and install.takes_certificate(e.kind)
                   and e.cert_serial == cert.serial and e.lc_cert != cert.serial), None)
        if lc is None:
            return ""

        def offer():
            self.offer_next({"label": "Give LiveContainer the certificate", "action": "lc_certificate",
                             "bundle_id": lc.bundle_id, "name": lc.name})

        # Cancelled meanwhile: the apps are installed, the button gives it later.
        if job.first or self.cancelled.is_set():
            offer()
            return " Then give %s the certificate: it opens and stores it for its JIT-less mode." % lc.name
        self.step("Giving %s the certificate" % lc.name, cancel=False)
        if self.give_certificate(cert):
            return " %s opened and stored the certificate for its JIT-less mode." % lc.name
        log("livecontainer: the certificate was not sent")
        offer()
        return " %s needs the new certificate for its JIT-less mode: tap the button below." % lc.name

    def refresh_app(self, bundle_id):
        e = next((x for x in install.installed() if x.bundle_id == bundle_id), None)
        if e is None:
            raise TaskError("BariStore did not install this app.")
        return self.refresh([e])

    def refresh_all(self):
        entries = install.installed()
        if not entries:
            return "No apps to refresh."
        return self.refresh(entries)

    def refresh(self, entries):
        """Each app with what signed it (signer_of): the Apple ID's apps by
        refresh_apple, the certificates' by refresh_enterprise; a signer that
        cannot be reached leaves its apps as they are and the others go on.
        One line for all, in the page's language (S31): a Shortcut shows it,
        nothing before it (Summary)."""
        report, certs, groups = Report(), enterprise.load_all(), {}
        for e in entries:
            signer = self.signer_of(e, certs)
            groups.setdefault((signer, self.account_of(e) if signer == "apple" else None), []).append(e)
        for (signer, account), group in groups.items():
            if report.cancelled:
                report.left(group, CANCELLED)
                continue
            if signer == "none":
                continue        # as they came signed: nothing of BariStore's to renew
            try:
                if signer == "apple":
                    self.work_as(account)
                job = self.job(signer)
                report.jobs.append(job)
                if job.enterprise is not None:
                    self.refresh_enterprise(job, group, report)
                else:
                    self.refresh_apple(job, group, report)
            except Cancelled:
                report.cancelled = True
                report.left(group, CANCELLED)
            except (gsa.SessionEnded, portal_mod.SessionEnded):
                raise
            except Exception as e:
                log("refresh: %s: %s: %s" % (", ".join(x.name for x in group), type(e).__name__, e))
                report.left(group, str(e) or type(e).__name__)
        for job in report.jobs:
            if report.cancelled:
                break
            try:
                report.notes.append(self.finish(job))
            except Cancelled:
                report.cancelled = True
        log("refresh: %s" % report.line("en"))
        if report.failed:
            raise Summary(report.line())
        return report.line()

    def refresh_apple(self, job, entries, report):
        """Asks Apple once for what every app needs; apps deleted on the device
        are forgotten (never installed again, their App IDs left to expire).
        Every app that can takes the quick refresh, all in one pass (new
        profiles, nothing signed or sent); the others are signed and
        installed again, one after another, with what Apple already said,
        and the answer says why (issue 56). On mobile data (S27) all that
        needs Apple comes first, then the device's part, in Airplane Mode."""
        started = time.monotonic()
        self.step("Checking the certificate, App IDs and apps")
        self.ensure_shared(job)
        sh = job.shared[0]
        # On mobile data the device's list is the one last read: no app is forgotten by it.
        gone = [] if job.cellular else self.forget_missing(sh.on_device)
        report.gone += [g.name for g in gone]
        gone_ids = {g.bundle_id for g in gone}
        entries = [e for e in entries if e.bundle_id not in gone_ids]
        fetched = install.fetch_profiles(self.portal(job), job.team.id, entries, sh,
                                         self.step)
        slow = [(e, plan) for e, plan in zip(entries, fetched[1]) if not isinstance(plan, list)]
        for e, plan in slow:
            log("refresh: %s: no quick refresh (%s): signed again" % (e.name, plan[0]))
        readies = self.sign_all(job, [(e, plan[1]) for e, plan in slow], report) if job.cellular else []
        if report.cancelled:
            report.left(entries, CANCELLED)
            return
        results = install.install_profiles(lambda: job.session, fetched, self.step, job.team.id, entries, not job.cellular)
        saved, more = install.installed(), []
        for e, r in zip(entries, results):
            if r[0] == "ok":
                log("refresh: %s: new profiles installed, nothing signed again" % e.name)
                for s in saved:
                    if s.bundle_id == e.bundle_id:
                        s.expires, s.cert_serial = r[1], r[2]
                report.done(e)
            elif not any(x is e for x, _ in slow):
                log("refresh: %s: its new profiles were not installed (%s): signed again" % (e.name, r[1]))
                more.append((e, r[2]))
        install.save_installed(saved)
        log("refresh: %d app(s) by new profiles in %.1f s" % (len(report.ok), time.monotonic() - started))
        if job.cellular:
            # Apple is out of reach in Airplane Mode: these wait for Wi-Fi.
            report.failed += [(e.name, ON_WIFI) for e, _ in more]
            self.install_all(job, readies, report)
        else:
            self.resign_all(job, [(e, plan[1]) for e, plan in slow] + more, report)
            self.refresh_watches(job, [e.bundle_id for e in entries], report)

    def refresh_watches(self, job, ids, report):
        """The Apple Watch apps of the refreshed apps `ids`, once they have less than WATCH_EARLY left: watchOS takes
        no new profile alone, so each is signed and sent to the watch again. The device's app stays as it is; what
        fails is said and leaves it refreshed."""
        due = [e for e in install.installed() if e.bundle_id in ids and e.bundle_id in report.ok and e.options.watch_app
               and not e.options.remove_extensions and any(install.in_watch(d) for d in e.ids)
               and e.watch_until < install.now() + WATCH_EARLY]
        if report.cancelled or not due or not job.team.free or not install.paired_watches(job.session):
            return
        for e in due:
            try:
                ready = self.resign(job, e, later=True)
                try:
                    why = self.put_on_watch(job.session, ready.prepared.path, e.bundle_id, ready.prepared.expires) \
                        if ready.prepared.for_watch else ""
                finally:
                    os.remove(ready.prepared.path)
            except Cancelled:
                report.cancelled = True
                return
            except Exception as err:
                log("refresh: %s on the watch: %s: %s" % (e.name, type(err).__name__, err))
                why = said(err)
            if why:
                report.notes.append("The Apple Watch app of %s was not refreshed. %s" % (e.name, why))

    def refresh_enterprise(self, job, entries, report):
        """With an enterprise certificate there is no profile to renew: apps
        signed with another certificate (an Apple ID's, when no one is
        signed in now) are signed again with it; the others last as long as
        its profile. One deleted on the device is forgotten, not installed
        again."""
        others = []
        for e in entries:
            if e.cert_serial == job.enterprise.serial:
                # Its profile was renewed since: signed again with the new one.
                if 0 < e.expires < job.enterprise.until(e.bundle_id, e.ids.values()) - 3600:
                    others.append((e, install.PROFILE_RENEWED))
                else:
                    report.kept.append(e.bundle_id)
            else:
                others.append((e, install.ANOTHER_CERTIFICATE))
        there = self.versions_there(job) if others and not job.cellular else {}
        if there:
            asked = {e.bundle_id for e, _ in others}
            # The records of these alone: the other signers' apps are looked at with their own.
            report.gone += [g.name for g in self.forget_missing(
                set(there) | {e.bundle_id for e in install.installed()} - asked)]
            others = [(e, why) for e, why in others if e.bundle_id in there]
        self.resign_all(job, others, report)
        if job.moved:
            report.notes.append(("Delete the old copy of %s." if len(job.moved) == 1 else
                                 "Delete the old copies of %s.") % ", ".join(job.moved))

    def resign_all(self, job, apps, report):
        """The apps a refresh signs again (each with why), one after another;
        on mobile data all signed first, then installed (S27). Cancel stops
        before the next."""
        if job.cellular:
            self.install_all(job, self.sign_all(job, apps, report), report)
            return
        for n, (e, why) in enumerate(apps):
            self.title_of(n, len(apps), "Signing again: %d of %d")
            try:
                self.resign(job, e)
                report.done(e, why)
            except Cancelled:
                report.cancelled = True
                report.left([x for x, _ in apps[n:]], CANCELLED)
                return
            except Exception as err:
                self.failed_app(report, e, err, why)

    def sign_all(self, job, apps, report):
        """On mobile data: each app signed (its IPA downloaded again if it
        was cleared) while Apple can be reached; their Readies, with why."""
        out = []
        for n, (e, why) in enumerate(apps):
            self.title_of(n, len(apps), "Signing again: %d of %d")
            try:
                out.append((e, why, self.resign(job, e, later=True)))
            except Cancelled:
                report.cancelled = True
                report.left([x for x, _ in apps[n:]], CANCELLED)
                break
            except Exception as err:
                self.failed_app(report, e, err, why)
        return [] if report.cancelled else out

    def install_all(self, job, readies, report):
        """The apps sign_all signed, installed one after another."""
        for n, (e, why, ready) in enumerate(readies):
            try:
                self.install_ready(job, ready)
                report.done(e, why)
            except Cancelled:
                report.cancelled = True
                report.left([x for x, _, _ in readies[n:]], CANCELLED)
                return
            except Exception as err:
                self.failed_app(report, e, err, why)

    def title_of(self, n, count, title):
        if count > 1:
            with self.lock:
                self._task()["title"] = title % (n + 1, count)

    def failed_app(self, report, e, err, why):
        with self.lock:
            at = self._task()["step"]
        log("refresh: %s: %s at \"%s\": %s" % (e.name, type(err).__name__, at, err))
        message = said(err)
        # A missing local file only matters after the profile-only path failed.
        report.failed.append((e.name, (why, message) if why and message == MISSING_IPA else message))

    def forget_missing(self, on_device):
        """Records of apps the device no longer has (deleted on its Home
        Screen): BariStore forgets them, as AltStore does, so no refresh
        installs them again or registers their App IDs again."""
        # A device always lists apps (a-Shell, for one): an empty list is no answer.
        if not on_device:
            return []
        entries = install.installed()
        kept = [e for e in entries if e.bundle_id in on_device]
        gone = [e for e in entries if e.bundle_id not in on_device]
        if gone:
            for g in gone:
                log("apps: %s (%s) is no longer on the device; BariStore forgets it" % (g.name, g.bundle_id))
            install.save_installed(kept)
            with self.lock:
                self.i["app_ids"] = None
        return gone

    def versions_there(self, job):
        """The versions of the device's apps by identifier, read once a job;
        none when it does not say."""
        if job.versions is None:
            try:
                job.versions = {d["bundle_id"]: d["version"] for d in (
                    self.i["device_apps"] if job.cellular else device_list(services.installed_apps(job.session)))}
            except Exception as e:
                log("apps: the versions on the device are unknown: %s" % e)
                job.versions = {}
        return job.versions

    def resign(self, job, entry, later=False):
        """The full refresh: signed and installed again from its stored IPA,
        with its options; that IPA cleared, its version downloaded again
        (same_version). `later`: signed only (sign_all)."""
        there = self.versions_there(job).get(entry.bundle_id)
        if there and entry.ipa_version and store.newer({"version": there}, entry.ipa_version):
            raise TaskError(UPDATED_ELSEWHERE)
        if not os.path.isfile(entry.ipa_path):
            if entry.modules.get("changed"):
                raise TaskError(MODULE_IPA)
            entry.ipa_path = self.same_version(entry)
        elif entry.ipa_version:
            got = bundle.peek(entry.ipa_path)
            if (got.version, got.build) != (entry.ipa_version, entry.ipa_build) or (
                    got.id != (entry.ipa_id or entry.original_id) and not entry.options.copy):
                raise TaskError(NOT_LISTED)
        return self.sign_and_install(job, entry.ipa_path, entry.signing_options(), install.Reuse(), entry, later)

    def same_version(self, e):
        """A refresh never changes an app's version (issue 56): its stored
        IPA cleared, the version installed is downloaded again, as a source
        lists it now (where it came from first), else from the address it
        came from; what came is read and must be that version (an address
        such as "latest" gives the newest). Else the app is left as it is
        and the answer says to update it (S23)."""
        listed = self.listed_same(e)
        if listed is None and not e.source_url:
            raise TaskError(MISSING_IPA)
        v = listed or {"source": "", "source_url": "", "channel": "", "version": e.version, "date": "",
                       "url": e.source_url, "size": 0, "sha256": "", "min_os": "", "notes": "", "warning": ""}
        log("refresh: %s: its stored IPA was cleared: %s %s again from %s" % (
            e.name, e.ipa_version or e.version, "as listed" if listed else "from where it came", v["url"]))
        try:
            path = self.fetch(v)
        except RuntimeError as err:
            if listed:
                raise
            log("refresh: %s: %s" % (e.name, err))
            raise TaskError(NOT_LISTED)
        try:
            got = bundle.peek(path)
        except bundle.BundleError as err:
            got = None
            log("refresh: %s: %s" % (e.name, err))
        same = got is not None and got.id == (e.ipa_id or e.original_id) and (
            (got.version, got.build) == (e.ipa_version, e.ipa_build) if e.ipa_version else
            store.same_version(got.version, got.build, e.version))
        if not same:
            log("refresh: %s: that is %s, not the version installed (%s): not signed" % (
                e.name, "%s %s (%s)" % (got.id, got.version, got.build) if got else "no IPA",
                "%s (%s)" % (e.ipa_version, e.ipa_build) if e.ipa_version else e.version))
            if path not in stored_ipas():
                try:
                    os.remove(path)
                except OSError:
                    pass
            raise TaskError(NOT_LISTED)
        return path

    def listed_same(self, e):
        """The version `e` has, as the catalog lists it now: from the source
        and channel it came from first, else from any that lists its app."""
        with self.lock:
            origin = self.origin(e)
            found = []
            for a in self.i["catalog"]:
                if (a["key"] != e.store_key) if e.store_key else (a["bundle_id"] != e.original_id):
                    continue
                for v in a["versions"]:
                    if v["version"] == e.version and v["url"]:
                        found.append((v["source_url"] != origin, v["channel"] != e.channel, len(found), dict(v)))
        return min(found)[3] if found else None

    def origin(self, e):
        """The address of the source an installed app came from, as the list
        has it now (one found to be another's is kept as that one's)."""
        same = store.listed_as(self.i["sources"], e.origin) if e.origin else None
        return same["url"] if same else e.origin

    def offer(self, e):
        """The catalog's offer for an installed app: the same app from the same
        source and channel (older records: the same download address)."""
        with self.lock:
            origin = self.origin(e)
            if self.indexed is not self.i["catalog"]:
                self.index_catalog(self.i["catalog"])
            if e.store_key.startswith("module:"):
                from . import modules
                matches = [modules.on_offer().get(e.store_key)]
            else:
                matches = [self.by_key.get(e.store_key)] if e.store_key else self.by_id.get(e.original_id, ())
            for a in matches:
                if not a:
                    continue
                if e.store_key:
                    if a["key"] != e.store_key:
                        continue
                    at = next((n for n, v in enumerate(a["versions"])
                               if v["source_url"] == origin and v["channel"] == e.channel), None)
                else:
                    if a["bundle_id"] != e.original_id:
                        continue
                    at = next((n for n, v in enumerate(a["versions"]) if v["url"] == e.source_url), None)
                if at is not None:
                    return a["key"], at, dict(a["versions"][at])
        return None

    def updates(self, entries=None):
        """Installed apps whose source offers a newer version (store.newer)."""
        out = []
        for e in entries if entries is not None else install.installed():
            o = self.offer(e)
            if o and o[2]["version"] and store.newer(o[2], e.version, e.version_date):
                out.append({"bundle_id": e.bundle_id, "name": e.name, "icon_url": e.shown_icon(), "from": e.version,
                            "to": o[2]["version"], "offer": store.offer_id(o[0], o[2])})
        return out

    def update_app(self, bundle_id, expected=None):
        """Installs the newer version over the app, keeping its App IDs,
        options and what signed it."""
        e = next((x for x in install.installed() if x.bundle_id == bundle_id), None)
        if e is None:
            raise TaskError("BariStore did not install this app.")
        job = self.jobs(download=True)[0](e)
        done = self.update_one(job, bundle_id, expected=expected)
        return done + self.finish(job)

    def update_one(self, job, bundle_id, later=False, expected=None):
        """The newer version over the app, the message for the page; `later`:
        signed only, and its Ready returned (update_all, Job.later). Its old IPA goes once the new one
        is installed (feature 20: an update that fails leaves the app as it
        was, its IPA too)."""
        entries = install.installed()
        e = next((x for x in entries if x.bundle_id == bundle_id), None)
        if e is None:
            raise TaskError("BariStore did not install this app.")
        o = self.offer(e)
        if o is None:
            raise TaskError("Its source no longer offers it.")
        v = o[2]
        token = store.offer_id(o[0], v)
        if (expected is not None and token != expected) or not v.get("version") or not store.newer(
                v, e.version, e.version_date):
            raise TaskError("This version is no longer offered.")
        from . import modules
        plan = modules.again(self.modules, e)
        path = modules.private_download(self, o[0], v) if v.get("account") else self.fetch(v)
        current = self.offer(e)
        if current is None or store.offer_id(current[0], current[2]) != token:
            raise TaskError("This version is no longer offered.")
        old, e.ipa_path = e.ipa_path, path
        e.version, e.source_url, e.version_date = v["version"], v["url"], v.get("date", "")
        opts = self.with_modules(plan, e, e.signing_options()) if plan else e.signing_options()

        def drop_old():
            if old != path and old not in stored_ipas():
                try:
                    os.remove(old)
                except OSError:
                    pass
        if later:
            ready = self.sign_and_install(job, e.ipa_path, opts, install.Reuse(), e, later=True)
            ready.after.append(drop_old)
            return ready
        self.sign_and_install(job, e.ipa_path, opts, install.Reuse(), e)
        drop_old()
        return "%s is updated to %s." % (e.name, v["version"])

    def update_all(self, expected=None):
        """Every update in one task: the device, the Apple ID and what Apple
        says for all of them are asked for once. Where the device comes last
        (Job.later) every app is downloaded and signed first, then all are
        installed."""
        listed = self.updates()
        # Those already updated are not listed again (run_job: once more after a new sign-in).
        if expected is not None and any(expected.get(u["bundle_id"]) != u["offer"] for u in listed):
            raise TaskError("This version is no longer offered.")
        if not listed:
            return "No updates found."
        of, made = self.jobs(download=True)
        failed, readies = [], []
        for n, u in enumerate(listed):
            self.title_of(n, len(listed), "Updating %d of %d")
            try:
                e = next((x for x in install.installed() if x.bundle_id == u["bundle_id"]), None)
                if e is None:
                    raise TaskError("BariStore did not install this app.")
                job = of(e)
                if job.later:
                    readies.append((u, job, self.update_one(job, u["bundle_id"], later=True, expected=u["offer"])))
                else:
                    self.update_one(job, u["bundle_id"], expected=u["offer"])
            except Cancelled:
                # What was signed and not installed is not updated: counted with the rest.
                failed += ["%s: %s" % (x[0]["name"], CANCELLED) for x in readies]
                failed += ["%s: %s" % (x["name"], CANCELLED) for x in listed[n:]]
                readies = []
                break
            except (gsa.SessionEnded, portal_mod.SessionEnded):
                raise       # the password is asked for, then all this once more (run_job)
            except Exception as err:
                log("update: %s: %s" % (u["name"], err))
                failed.append("%s: %s" % (u["name"], said(err)))
        for n, (u, job, ready) in enumerate(readies):
            try:
                self.install_ready(job, ready)
            except Cancelled:
                failed += ["%s: %s" % (x[0]["name"], CANCELLED) for x in readies[n:]]
                break
            except Exception as err:
                log("update: %s: %s" % (u["name"], err))
                failed.append("%s: %s" % (u["name"], said(err)))
        lc = "".join(self.finish(job) for job in made.values())
        done = len(listed) - len(failed)
        updated = ("1 app updated." if done == 1 else "%d apps updated." % done) if done else ""
        if failed:
            raise TaskError("\n".join(([updated] if updated else []) + failed) + lc)
        return updated + lc

    def custom_app_id(self, typed, signer=""):
        """The install sheet's custom App ID: what was typed, checked, with
        the Apple ID's team appended; as typed for the certificate that
        signs (`signer`, as `job` takes it)."""
        ent = next((c for c in enterprise.load_all() if signer in ("", c.serial)), None)
        if signer != "apple" and ent is not None and (signer or not self.signed_in()):
            return enterprise.custom_identifier(ent, typed)
        return install.custom_identifier(typed, self.team().id)

    def set_app_options(self, bundle_id, memory, icon):
        """My Apps › an app › Increased Memory Limit or Change icon, kept in
        its options (every later signing applies them). Whether BariStore
        still has its IPA to sign it again now; nothing is downloaded for
        this."""
        from . import icons
        entries = install.installed()
        e = next((x for x in entries if x.bundle_id == bundle_id), None)
        if e is None:
            raise TaskError("BariStore did not install this app.")
        if e.options.keep_signature:
            raise TaskError("An app installed as it is signed cannot be changed.")
        if icon is not None:
            if icon and icons.custom_icon(icon) is None:
                raise TaskError("The icon you chose is gone: choose it again.")
            e.options.icon = icon
        e.options.increased_memory = e.options.increased_memory or memory
        install.save_installed(entries)
        return os.path.isfile(e.ipa_path)

    def sign_again(self, bundle_id):
        """Signs an app again from the IPA BariStore still has, with its
        options, and installs it over itself: its data and App IDs stay."""
        e = next((x for x in install.installed() if x.bundle_id == bundle_id), None)
        if e is None:
            raise TaskError("BariStore did not install this app.")
        if not os.path.isfile(e.ipa_path):
            raise TaskError("BariStore no longer has this app's IPA. The change is kept for its next update.")
        job = self.jobs()[0](e)
        done = self.resign(job, e)
        return done + self.finish(job)

    # --- LiveContainer -------------------------------------------------------------------------

    def open_app(self, url):
        """Hands an app's URL to iOS (a-Shell's `openurl`): whether it opened."""
        opened = ashell.open_url(url, lambda: self.hidden_at)
        log("open: %s %s" % (url.split("?")[0], "opened" if opened else "not opened"))
        return opened

    def report(self, kind, title, text, logs, photos=0, prepared=None):
        """Options › Help › Report a problem or Request or suggestion: a new
        GitHub issue with it, opened in the browser (`doctor.issue`). The
        whole report is copied when the address holds less, or when the
        browser did not open; with `photos` (as many as the page copied) only
        when it holds none of it, the newest log lines being in it otherwise.
        (whether it opened, what to say, whether the report was copied over
        the photos)"""
        from . import doctor
        if not (title.strip() or text.strip()):
            raise TaskError("Write what happened first." if kind == "bug" else "Write your request first.")
        url, whole, left = prepared or doctor.issue(self, kind, title, text, logs, photos)
        opened = self.open_app(url)
        copied = (left == doctor.ALL or left and not photos or not opened) and ashell.copy(whole)
        if not opened:
            return False, "GitHub did not open. %s" % (
                "The report is copied: paste it in a new issue at github.com/barismd/BariStore/issues." if copied
                else "Open a new issue at github.com/barismd/BariStore/issues."), copied
        return True, "GitHub shows your report: check it and submit it there.%s" % (
            " It was too long for GitHub's link: it is copied, paste it there." if copied else ""), copied

    def give_certificate(self, cert):
        """LiveContainer's certificate import with the certificate BariStore
        signs with (a .p12 with a new password); whether it was opened. The
        records of LiveContainer signed with it remember that it has it."""
        password = install.p12_password()
        data = p12.pkcs12(cert.der, cert.key, password, "BariStore")
        if not self.open_app(install.livecontainer_certificate_url(data, password)):
            return False
        entries = install.installed()
        for e in entries:
            if install.takes_certificate(e.kind) and e.cert_serial == cert.serial:
                e.lc_cert = cert.serial
        install.save_installed(entries)
        log("livecontainer: given certificate …%s" % cert.serial[-6:])
        return True

    def open_livecontainer(self, url):
        if not self.open_app(url):
            raise TaskError("LiveContainer did not open. Is it installed and trusted (Settings › General › VPN & Device "
                            "Management)?")

    def lc_install(self, key, index, expected=None, review=None):
        """Install to LiveContainer, for an app from a source. An app from one
        of the user's AltSources goes through LiveContainer's own Sources:
        when LiveContainer does not list that source yet, it gets it
        (livecontainer://source?url=) and shows its apps, this one installed
        from there with a tap. Otherwise LiveContainer downloads the IPA
        itself (livecontainer://install?url=). iOS lets an app open only one
        other app at a time, so both cannot be sent."""
        app, v = self.selected(key, index, expected)
        if v.get("account"):
            raise TaskError("Private downloads cannot be shared.")
        if v.get("platform") == "tv":
            raise TaskError(install.FOR_TV)
        from . import modules
        plan = modules.approved(self.modules, review, app["bundle_id"], key if app.get("module") else "")
        if plan:
            # LiveContainer gets the changed IPA from BariStore: the one its source has is not it.
            return self.lc_send(modules.for_elsewhere(self, plan, self.fetch(modules.release_of(plan, v))))
        source = next((s for s in store.sources() if s["url"] == v["source_url"]), None)
        listed = None
        if source:
            # Read on the device, which needs the loopback VPN (and Wi-Fi): without them LiveContainer still downloads
            # the app itself (owner, 1.3.6: Install to LiveContainer did nothing off Wi-Fi, as the device's
            # "Not on Wi-Fi" ended the task).
            self.step("Checking LiveContainer's sources")
            try:
                listed = self.lc_sources()
            except Exception as e:
                log("livecontainer: its sources cannot be read (%s); installing %s directly" % (e, app["name"]))
        self.selected(key, index, expected)
        if listed is not None and not any(u.rstrip("/") == source["url"].rstrip("/") for u in listed):
            self.step("Opening LiveContainer")
            self.open_livecontainer("livecontainer://source?url=" + urllib.parse.quote(source["url"], safe=""))
            return "LiveContainer has %s in its Sources now and shows its apps: tap %s there to install it." % (
                source["name"], app["name"])
        self.step("Opening LiveContainer")
        self.open_livecontainer("livecontainer://install?url=" + urllib.parse.quote(v["url"], safe=""))
        return "LiveContainer downloads and installs %s." % app["name"]

    def lc_id(self, s):
        """LiveContainer's identifier on the device (the first one: its copies
        share its apps)."""
        ids = [a["CFBundleIdentifier"] for a in services.installed_apps(s)
               if isinstance(a.get("CFBundleIdentifier"), str)]
        lc = next((i for i in ids if i.startswith("com.kdt.livecontainer")), None) or next(
            (e.bundle_id for e in install.installed()
             if e.kind in (install.LIVECONTAINER, install.LIVECONTAINER_SIDESTORE)), None)
        if lc is None:
            raise TaskError("LiveContainer is not on this device")
        return lc

    def lc_sources(self):
        """The AltSources LiveContainer lists (LCAltStoreSourceURLs in its
        preferences, read through house_arrest: a development-signed app's
        container)."""
        import plistlib
        s = self.device()
        lc = self.lc_id(s)
        afc = services.app_container(s, lc, False)
        try:
            try:
                prefs = afc.read_file("/Library/Preferences/%s.plist" % lc, 4 << 20)
            except services.ServiceError:
                prefs = b""
        finally:
            afc.close()
        if not prefs:
            return []
        d = plistlib.loads(prefs)
        listed = d.get("LCAltStoreSourceURLs") if isinstance(d, dict) else None
        return [u for u in listed if isinstance(u, str)] if isinstance(listed, list) else []

    def lc_install_local(self, path, review=None):
        """Install to LiveContainer, for an added IPA: BariStore hands the file
        to LiveContainer from its own address (a path made for this one file)
        and stays until it was all sent: the page's Picture in Picture keeps
        a-Shell running behind LiveContainer meanwhile."""
        from . import modules
        self._received(path)
        install.fits(path, {})
        plan = modules.approved(self.modules, review, bundle.peek(path).id)
        return self.lc_send(modules.for_elsewhere(self, plan, path) if plan else path)

    def lc_send(self, path):
        from . import web
        info = bundle.peek(path)
        share = web.Share(path)
        try:
            self.step("Opening LiveContainer")
            self.open_livecontainer("livecontainer://install?url=" + urllib.parse.quote(share.url(), safe=""))
            self.step("Waiting for LiveContainer to ask for %s" % info.name)
            last_sent, last_at = 0, time.monotonic()
            while not share.done():
                time.sleep(0.5)
                if self.cancelled.is_set():
                    raise Cancelled()
                sent, size = share.sent(), share.size
                if sent != last_sent:
                    last_sent, last_at = sent, time.monotonic()
                    self.progress("LiveContainer is receiving %s: %d of %d MB" % (info.name, sent // 1000000,
                                                                                 size // 1000000),
                                  sent * 100 // max(size, 1))
                elif time.monotonic() - last_at > (120 if sent == 0 else 60):
                    raise TaskError("LiveContainer did not ask for the app. Open LiveContainer, then try again."
                                    if sent == 0 else "LiveContainer stopped receiving the app. Try again.")
        finally:
            share.close()
        log("livecontainer: %s sent (%d MB)" % (info.name, share.size // 1000000))
        return "LiveContainer received %s and installs it now." % info.name

    def home_target(self, spec):
        """What a Home Screen icon opens, from the Shortcuts page's choice ("" BariStore, "<bundle id>" an app of
        BariStore's, "lc <bundle id>" one in LiveContainer): checked here, the page's words are not trusted."""
        words = spec.split(" ")
        if spec == "":
            return home.Target("BariStore", ["baristore"], "baristore", "")
        lc = len(words) == 2 and words[0] == "lc"
        bundle_id = words[-1]
        if len(words) > 2 or len(words) == 2 and not lc or not links.ID.fullmatch(bundle_id):
            raise TaskError("BariStore did not install %s." % spec[:80])
        if lc:
            a = saved_lc_app(bundle_id)
            if a is None or not links.ID.fullmatch(a["bundle_id"]):
                raise TaskError("LiveContainer does not have %s, or hides or locks it." % bundle_id)
            return home.Target(a["name"], ["baristore", "open", "lcjit", a["bundle_id"]], "lcjit." + a["bundle_id"],
                               a.get("icon", ""))
        e = installed_app(bundle_id)
        if e is None or not links.ID.fullmatch(e.bundle_id):
            raise TaskError("BariStore did not install %s." % bundle_id)
        return home.Target(e.name, ["baristore", "open", "jit", e.bundle_id], "jit." + e.bundle_id, e.shown_icon())

    def add_home(self, target, keep_running):
        """A profile with a Web Clip for `target` (home.py), handed to the browser from BariStore's own address;
        BariStore stays until it was all sent (`keep_running`: a background task, as iOS suspends a-Shell behind
        the browser), and SAFARI_AGAIN seconds more (it may ask twice); SAFARI_WAIT at most, as iOS gives a task
        about 30 s. A profile a stopped a-Shell left is taken away the next time."""
        from . import web
        self.step("Making the profile")
        try:
            picture = home.icon(store.client(), target)
        except ValueError as e:
            log("home: no icon for %s (%s)" % (target.label, e))
            picture = None
        folder = state.path("profiles")
        os.makedirs(folder, exist_ok=True)
        with web.Share.lock:
            served = {s.path for s in web.Share.shares.values()}
        for name in os.listdir(folder):
            if os.path.join(folder, name) not in served:
                try:
                    os.remove(os.path.join(folder, name))
                except OSError:
                    pass
        path = os.path.join(folder, home.file_name(target.label))
        with open(path, "wb") as f:
            f.write(home.profile(target, picture))
        share = web.Share(path, home.KIND)
        end = keep_running(SAFARI_WAIT)

        def close():
            share.close()
            end()
            try:
                os.remove(path)
            except OSError:
                pass
        try:
            self.step("Opening Safari")
            if not self.open_app(share.url()):
                raise TaskError("The browser did not open.")
            self.step("Waiting for Safari")
            until = time.monotonic() + SAFARI_WAIT
            while not share.done():
                time.sleep(0.25)
                self.check_cancel()
                if time.monotonic() > until:
                    raise TaskError("The browser did not ask for the profile. Try again.")
        except BaseException:
            close()
            raise
        timer = threading.Timer(max(0.0, min(SAFARI_AGAIN, until - time.monotonic())), close)
        timer.daemon = True
        timer.start()
        log("home: the profile for %s was sent" % target.label)
        return "Downloaded. In Settings, tap Profile Downloaded, then Install."

    def lc_certificate(self):
        """LiveContainer stores the certificate (JIT-less mode) from its
        livecontainer://certificate URL, the way SideStore hands it over."""
        lc = next((e for e in install.installed() if install.takes_certificate(e.kind)), None)
        if lc:
            self.work_as(self.account_of(lc))
        cert = self.signing_cert(lc.cert_serial if lc else "")
        self.step("Opening LiveContainer")
        if not self.give_certificate(cert):
            raise TaskError("LiveContainer did not open. Is it installed and trusted (Settings › General › VPN & Device "
                            "Management)?")
        return "Sent to LiveContainer: its Settings tab shows the certificate."

    # --- Apple ID: App IDs, certificates ---------------------------------------------------------

    def check_self_update(self):
        """The newer build the branch BariStore updates from holds, if any:
        My Apps › Updates shows BariStore then, with that version and the
        one it has (E21)."""
        from . import update
        newer = update.newer_available()
        with self.lock:
            self.i["self_update"] = newer

    def load_app_ids(self):
        """The team's App IDs for My Apps: each one's app, expiry, and how
        many a free team has left."""
        apple = self.apple()
        team = self.team_checked(apple)
        ids = portal_mod.Portal(apple[0], apple[1]).app_ids(team.id)
        # Which app holds each App ID: the apps on the device (any tool's),
        # else BariStore's own list when the device cannot be reached.
        apps = [(e.bundle_id, e.name) for e in install.installed()]
        try:
            s, since = self.device(), self.quiet()
            on_device = device_list(services.installed_apps(s))
            apps = [(d["bundle_id"], d["name"]) for d in on_device if d["name"]]
            self.device_apps_seen(on_device, since)
        except Exception as e:
            log("apps: the device's apps are unknown (%s)" % e)
        with self.lock:
            self.i["app_ids"] = {"list": label_app_ids(ids, apps, install.installed(), team.id),
                                 "left": max(portal_mod.FREE_APP_IDS - len(ids), 0), "max": portal_mod.FREE_APP_IDS,
                                 "free": team.free}

    def certificates(self):
        """The Apple ID's development certificates, as Apple lists them now;
        kept for `kept_certificates`."""
        apple = self.apple()
        found = [c.json() for c in portal_mod.Portal(apple[0], apple[1]).certificate_list(self.team().id)]
        try:
            state.write_private(state.mine("certificates.json"), json.dumps({"at": int(time.time()), "list": found}))
        except OSError:
            pass
        return found

    def kept_certificates(self):
        """The list Apple gave last, and when ({"at", "list"}), shown at once
        while Apple is asked again and when it cannot be (owner, 1.4.0-alpha.4:
        the certificates could not be seen off Wi-Fi)."""
        try:
            kept = json.loads(state.read_text(state.mine("certificates.json")) or "{}")
            return kept if isinstance(kept, dict) and isinstance(kept.get("list"), list) else {}
        except ValueError:
            return {}

    def revoke_certificate(self, serial):
        apple = self.apple()
        self.cert_kept = None
        self.step("Revoking the certificate")
        portal_mod.Portal(apple[0], apple[1]).revoke(self.team().id, serial)
        log("certificates: revoked …%s" % serial[-6:])
        return "Revoked. Apps signed with it stop opening until they are installed again."

    def signing_cert(self, serial=""):
        """The certificate BariStore signs with: the enterprise certificate
        with this serial, else the Apple ID's (made when there is none), else
        the first enterprise certificate when no one is signed in."""
        certs = enterprise.load_all()
        ent = next((c for c in certs if c.serial == serial), None) or \
            (certs[0] if certs and not self.signed_in() else None)
        if ent is not None:
            return portal_mod.DevCert(ent.cert_der, ent.key, ent.serial, "")
        team = self.team()
        kept = self.cert_kept
        if kept and kept[0] == team.id and self.signed_in():
            log("certificate: the one the last install verified is used, no Apple")
            return kept[1]
        apple = self.apple()
        self.step("Loading the signing certificate")
        cert = install.certificate(portal_mod.Portal(apple[0], apple[1]), team.id, self.asker())
        self.cert_kept = (team.id, cert)
        return cert

    def export_certificate(self, bscert=False):
        """Options › Apple ID › Certificates › Export: a .p12 with a new
        password (for LiveContainer's own import, or any other tool), shared
        from the page. `bscert`: the same file named .bscert, for BariStore on
        another device (owner, 1.4.3: a .p12 sent by AirDrop opens in
        Settings as a profile to install, not in BariStore)."""
        cert = self.signing_cert()
        password = install.p12_password()
        data = p12.pkcs12(cert.der, cert.key, password, "BariStore")
        name, kind = (EXPORTS[1], "application/octet-stream") if bscert else (EXPORTS[0], "application/x-pkcs12")
        return {"name": name, "type": kind, "base64": base64.b64encode(data).decode(), "password": password}

    def import_certificate(self, p12_base64, password):
        """Options › Apple ID › Certificates › Import: a .p12 (or .bscert, the
        same file) exported where BariStore signs with it (another device with
        this Apple ID). Both sign with the same certificate then, and neither
        revokes the other's."""
        try:
            data = base64.b64decode(p12_base64.strip(), validate=True)
        except ValueError:
            raise TaskError("That file is not a .p12.")
        cert, key = p12.open_p12(data, password)
        apple = self.apple()
        self.cert_kept = None
        self.step("Checking the certificate with Apple")
        serial = portal_mod.Portal(apple[0], apple[1]).adopt(self.team().id, cert, key)
        log("certificates: imported …%s; BariStore signs with it now" % serial[-6:])
        return ("BariStore signs with this certificate now, as the device it came from does, so neither revokes the "
                "other's. Apps installed here with another certificate are signed again at their next refresh.")

    # --- JIT, delete, pairing file ------------------------------------------------------------------

    def load_lc_apps(self):
        """LiveContainer's apps, read on the device (lcapps.py)."""
        s = self.device()
        lc = self.lc_id(s)
        before = lcapps.saved_apps()
        afc = services.app_container(s, lc, False)
        try:
            apps = lcapps.read(afc, before)
        finally:
            afc.close()
        d = lcapps.save(lc, apps)
        with self.lock:
            self.i["lc_apps"] = d

    def enable_jit(self, bundle_id, script=None):
        """JIT for an app BariStore installed: the developer disk image (once),
        then the app started under the debugger. `script`: the user's choice
        (Options of the app, `baristore openjit`), else saved for the app,
        else as StikDebug would (jit.choose)."""
        e = installed_app(bundle_id)
        if e is None:
            raise TaskError("BariStore did not install %s." % bundle_id)
        bundle_id = e.bundle_id
        chosen = script or state.settings()["jit_scripts"].get(bundle_id)
        s = self.jit_device()
        if not e.jit_read and not chosen and os.path.isfile(e.ipa_path):
            # Signed by 1.3.2 or older: its code is read once now.
            self.step("Reading %s" % e.name)
            try:
                found = sorted(bundle.jit_requests(e.ipa_path))
            except bundle.BundleError as err:
                log("jit: %s's code not read: %s" % (e.name, err))
            else:
                log("jit: %s asks for JIT as %s" % (e.name, " and ".join(found) or "no script"))
                saved = install.installed()
                for x in saved:
                    if x.bundle_id == bundle_id:
                        x.jit_requests, x.jit_read = found, True
                install.save_installed(saved)
                e.jit_requests = found
        script = jit.choose(e.name, bundle_id, e.jit_requests, self.facts, chosen, e.jit_read)
        return self._start_jit(s, bundle_id, e.name, script)

    def enable_jit_lc(self, bundle_id, script=None, *, with_jit=True):
        """JIT for an app inside LiveContainer, in one tap (owner, 1.4.0-alpha.3):
        LiveContainer started under the debugger with the app as its `selected`
        one, as its own JIT launch does (lcapps.py), served as StikDebug serves
        it. `script`: the user's choice, else saved for the app ("lc:" and its
        identifier), else the script LiveContainer keeps for it (on a device
        with TXM, where LiveContainer hands it to StikDebug), else universal.js
        (LiveContainer's apps ask through its process)."""
        s = self.jit_device()
        lc = self.lc_id(s)
        before = lcapps.saved_apps()
        self.step("Reading LiveContainer")
        afc = services.app_container(s, lc, False)
        try:
            found = lcapps.find(afc, bundle_id, before)
            if found is not None:
                lcapps.give_container(afc, found[0]["folder"], found[0]["bundle_id"])
        finally:
            afc.close()
        if found is None:
            raise TaskError("LiveContainer does not have %s, or hides or locks it." % bundle_id)
        a, own_script = found
        if not with_jit:
            self.step("Starting %s" % a["name"])
            self.check_cancel()
            jit.launch(s, lc, False, ["-selected", a["folder"]])
            return a["name"]
        chosen = script or state.settings()["jit_scripts"].get("lc:" + a["bundle_id"])
        if not chosen and own_script and (self.facts is None or jit.has_txm(self.facts)):
            return self._start_jit(s, lc, a["name"], jsjit.PREFIX, ["-selected", a["folder"]],
                                   ("LiveContainer's script for %s" % a["name"], own_script))
        script = jit.choose(a["name"], lc, [], self.facts, chosen)
        return self._start_jit(s, lc, a["name"], script, ["-selected", a["folder"]])

    def _start_jit(self, s, bundle_id, name, script, arguments=(), js=None):
        """The app started with `script` (an imported one read now; universal.js
        where scripts cannot run)."""
        if js is None and script.startswith(jsjit.PREFIX):
            js = (script[len(jsjit.PREFIX):], jsjit.source(script))
        if js is not None:
            if jsjit.usable():
                js = (js[0], js[1], self.facts is None or jit.has_txm(self.facts))
            else:
                log("jit: %s cannot run here: universal.js instead" % js[0])
                js, script = None, jit.UNIVERSAL_JS
        record = flow.load_record()
        return jit.enable(s, lambda: self._open_session(record), bundle_id, name, self.step, script, arguments, js)

    def jit_device(self):
        """The device, its developer disk image installed (asked once), for
        JIT: on Wi-Fi as 1.4.4 did, in Airplane Mode as it is, and off Wi-Fi
        on mobile data (the question asked once) in Airplane Mode, asked for
        (S27)."""
        off = self.mobile_data(near=True)
        if off and not jit.ddi_kept(self.disk_image()):
            self.ddi_download()
        s = self.near_device()
        with self.lock:
            if self.i["setup"]["devmode"] is False:
                raise TaskError(DEVMODE_OFF)
        self.step("Checking the developer disk image")
        if mounter.mounted(s) if self.disk_image() is mounter.IMAGE else jit.ddi_installed(s):
            return s
        if self.ddi_download():
            s = self.near_device()      # Airplane Mode went off for the files: on again for the device
        self.ddi_install(s)
        # The debugger service appears with the image: ask RSD again.
        self._drop_session()
        return self.near_device()

    def disk_image(self):
        """The developer disk image this device takes: a cryptex from iOS 26.4 on, before it the image mounter's."""
        version = (self.facts or {}).get("OSVersion") or ashell.ios_version()
        return mounter.IMAGE if mounter.needed(version) else jit.CRYPTEX

    def near_device(self):
        """The device for JIT and deleting: after Airplane Mode asked for (a task that went
        on off Wi-Fi), else as it is, on Wi-Fi or in Airplane Mode. A task the
        page started waits for the loopback VPN rather than fail (a
        Shortcut's command fails at once: NO_VPN)."""
        if self.on_mobile_data:
            return self.airplane()
        if threading.current_thread().name == "task" and self.page_task(self.task_request):
            self.wait_vpn()     # the page's button or a Home Screen icon: connect it (Clash Mi), come back, it goes on
        return self.device(airplane=True)

    def ddi_download(self):
        """The disk image's files the first time, asked for (their size).
        Whether Airplane Mode went off for them (the device's session with it)."""
        image = self.disk_image()
        if jit.ddi_kept(image):
            return False
        went = self.online(need=True)
        size = jit.ddi_download_size(store.client(), image)
        if size <= 0:
            return went
        message = ("The first time, JIT needs Apple's developer disk image: about %d MB is downloaded once."
                   % ((size + 999999) // 1000000))
        if self.ask("choice", "Developer disk image", message, ["Download", "Cancel"]) != "Download":
            raise Cancelled("Cancelled: nothing was downloaded.")
        jit.ddi_files(store.client(), self.step, image)
        return went

    def ddi_signed(self, s, ask):
        """(the device's session, Apple's ticket from `ask()`): off Wi-Fi, Airplane Mode goes off for Apple and on
        again for the device."""
        if netinfo.wifi_joined() is False:
            self.online(need=True)
        self.step("Asking Apple to sign the disk image for this device")
        ticket = ask()
        if netinfo.wifi_joined() is False:
            s = self.airplane(again=True)
        self.step("Installing the developer disk image")
        return s, ticket

    def ddi_mount(self, s):
        """The image before iOS 26.4 (mounter.py): with the ticket the device kept, else a new one from Apple."""
        _, (image, trust_cache) = jit.ddi_files(store.client(), lambda m: None, mounter.IMAGE)
        self.step("Reading what Apple signs for this device")
        ticket = mounter.kept_ticket(s, image)
        if ticket is None:
            about = mounter.signing(s)
            s, ticket = self.ddi_signed(s, lambda: mounter.ticket(store.client(), *about))
        else:
            self.step("Installing the developer disk image")
        mounter.mount(s, image, trust_cache, ticket)

    def ddi_install(self, s):
        """The disk image installed on the device's session `s`: with the
        ticket kept from Apple's last signing when it is for this nonce, this
        device and this image (the device may take it after a restart, with
        no Apple), else with a new one from Apple."""
        if self.disk_image() is mounter.IMAGE:
            return self.ddi_mount(s)
        identity, payloads = jit.ddi_files(store.client(), lambda m: None, jit.CRYPTEX)
        self.step("Reading what Apple signs for this device")
        chip, nonce = jit.ddi_nonce(s, identity)
        kept = jit.kept_ticket(identity, chip, nonce)
        if kept is not None:
            self.step("Installing the developer disk image")
            try:
                jit.ddi_install(s, identity, payloads, kept[0])
                log("jit: disk image installed with the ticket kept since %s, no Apple" % kept[1])
                return
            except jit.JitError as e:
                log("jit: the device refused the kept ticket (%s): Apple signs again" % e)
                jit.forget_ticket()
        s, ticket = self.ddi_signed(s, lambda: jit.cryptex_ticket(store.client(), identity, chip, nonce))
        jit.ddi_install(s, identity, payloads, ticket)
        jit.keep_ticket(identity, chip, nonce, ticket)

    def delete_app(self, bundle_id):
        """Only the device is needed: off Wi-Fi it is reached in Airplane Mode, as for JIT (issue 149)."""
        self.mobile_data(near=True)
        s = self.near_device()
        self.step("Deleting")
        services.uninstall(s, bundle_id)
        entries = install.installed()
        e = next((x for x in entries if x.bundle_id == bundle_id), None)
        install.save_installed([x for x in entries if x.bundle_id != bundle_id])
        if e and e.ipa_path not in stored_ipas():
            try:
                os.remove(e.ipa_path)
            except OSError:
                pass
        try:
            self.load_device_apps(s)
        except Exception:
            pass
        with self.lock:
            self.i["app_ids"] = None
        return "Deleted. Its App IDs stay reserved until they expire and can be reused."

    def quiet(self):
        """While no task runs, how many have run; None while one does."""
        return None if self.busy() else self.tasks

    def load_device_apps(self, s=None):
        s, since = s or self.device(), self.quiet()
        apps = services.installed_apps(s)
        self.device_apps_seen(device_list(apps), since)
        if since is None or not install.installed():
            return
        if since == self.quiet():
            self.places_seen(apps)
        # Another tool may have refreshed them since (issue 89).
        try:
            profiles = services.installed_profiles(s)
        except Exception as e:
            log("apps: the device's profiles could not be read: %s" % e)
            return
        entries = install.installed()
        newer = {e.bundle_id: e for e in install.renewed_elsewhere(entries, profiles)}
        if newer and since == self.quiet():
            log("apps: refreshed by another tool: %s" % ", ".join(e.name for e in newer.values()))
            at = {a.get("CFBundleIdentifier"): a.get("Path") for a in apps}
            for e in newer.values():
                # With BariStore's certificate: the copy there now is as good as its own.
                e.path = at.get(e.bundle_id) or e.path
            install.save_installed([newer.get(e.bundle_id, e) for e in entries])

    def device_apps_seen(self, listed, since):
        """The device's apps as the page gets them; BariStore's records of apps
        it no longer has are forgotten, unless a task ran `since` (quiet) they
        were asked for: an app installed meanwhile is not among them."""
        if since is not None and since == self.quiet():
            self.forget_missing([d["bundle_id"] for d in listed])
        with self.lock:
            self.i["device_apps"] = listed
            self.i["device_checked"] = True
        # Kept for the next start: off Wi-Fi the device cannot be asked, and the page offers Install to
        # LiveContainer only where LiveContainer is (it needs neither Wi-Fi nor the loopback VPN).
        try:
            state.write_private(state.path("device-apps.json"), json.dumps(listed))
        except OSError:
            pass

    def place_pairing(self, bundle_id):
        kind = next((e.kind for e in install.installed() if e.bundle_id == bundle_id), "")
        if not install.reads_pairing_file(kind):
            raise TaskError("This app does not read a pairing file.")
        s = self.device()
        record = flow.load_record()
        if record is None:
            raise TaskError("This device is not paired yet.")
        if not install.place_pairing_file(s, bundle_id, kind, record):
            raise TaskError("This app does not read a pairing file.")
        return "The app has the pairing file now."

    def export_pairing(self):
        """Options › Pairing › Export: the page shares the file."""
        record = flow.load_record()
        if record is None:
            raise TaskError("This device is not paired yet.")
        return {"name": "BariStore-Pairing.plist", "type": "application/x-plist",
                "base64": base64.b64encode(record.remote_only_xml()).decode()}

    def save_export(self, name, data_base64):
        """A file the page could not hand over (no share sheet in a-Shell's web
        view): saved where the Files app shows it."""
        name = os.path.basename(name)
        if name not in ("BariStore-Pairing.plist",) + EXPORTS:
            raise TaskError("Not a file BariStore exports.")
        try:
            data = base64.b64decode(data_base64, validate=True)
        except ValueError:
            raise TaskError("The file was not received whole.")
        with open(os.path.join(state.exports(), name), "wb") as f:
            f.write(data)
        return "Saved in the Files app: %s › BariStore › %s." % (ashell.app_name(), name)

    # --- Options ------------------------------------------------------------------------------------

    def use_enterprise(self, p12_base64, password, profile_base64):
        """Setup's "Use an enterprise certificate" and Options › Signing ›
        Add a certificate: a .p12 and its profile, checked and kept beside
        the Apple ID and the other certificates."""
        with self.lock:
            udid = self.i["setup"]["udid"]
        if not udid:
            raise TaskError("Pair this device first.")
        try:
            ent = enterprise.save(base64.b64decode(p12_base64, validate=True), password,
                                  base64.b64decode(profile_base64, validate=True), udid)
        except ValueError:
            raise TaskError("The files were not received whole.")
        except enterprise.EnterpriseError as e:
            raise TaskError(str(e))
        with self.lock:
            self.i["setup"]["enterprise"] = [e.json() for e in enterprise.load_all()]
        until = time.strftime("%d %b %Y", time.localtime(ent.json()["expires"] or time.time()))
        return "%s signs your apps until %s." % (ent.team_name, until)

    def certificate_file(self, kind, data_base64):
        """A file picked for a certificate, checked as it is picked (E10)."""
        try:
            enterprise.checked_file(kind, base64.b64decode(data_base64, validate=True))
        except ValueError:
            raise TaskError("The file was not received whole.")
        except enterprise.EnterpriseError as e:
            raise TaskError(str(e))

    def extension_profile(self, serial, profile_base64="", remove="", tv=False):
        """Options › Certificates › a certificate's Extension profiles
        (feature 12) and Apple TV ones: one added (or the one for `remove`,
        an Apple TV's with `tv`, taken away)."""
        from . import devices
        with self.lock:
            udid = self.i["setup"]["udid"]
        try:
            if remove:
                enterprise.remove_extension_profile(serial, remove, tv)
                done = "removed"
            else:
                done = enterprise.add_extension_profile(serial, base64.b64decode(profile_base64, validate=True),
                                                        udid, [d.about["udid"] for d in devices.everyone()
                                                               if d.tv and d.about.get("udid")]).app_id
        except ValueError:
            raise TaskError("The file was not received whole.")
        except enterprise.EnterpriseError as e:
            raise TaskError(str(e))
        with self.lock:
            self.i["setup"]["enterprise"] = [e.json() for e in enterprise.load_all()]
        return done

    def stop_enterprise(self, serial):
        """Forgets one certificate; the apps it signed stay until its profile
        expires (or are signed again by the Apple ID at a refresh)."""
        if serial:
            self.hide_names()
            enterprise.forget(serial)
        with self.lock:
            self.i["setup"]["enterprise"] = [e.json() for e in enterprise.load_all()]

    def hide_names(self):
        from . import doctor
        doctor.hide_names(self)

    def sign_out(self, ident=None):
        """The Apple ID `ident`, else the one in use, with its team; another one here is in use then."""
        ident = accounts.chosen() if ident is None else ident
        self.hide_names()
        if not ident or ident in [k.id for k in accounts.listed()]:
            accounts.forget(ident)
        with self.apple_lock:
            self.apple_pairs.pop(ident, None)
            state.account = accounts.chosen()
        self.cert_kept = None
        state.save_settings({"account": state.account})
        with self.lock:
            self.i["setup"].update(self._account())
            self.i["app_ids"] = None

    def clear_offline(self):
        with self.lock:
            self.built_gen = self.listed_gen = store.clear_catalog()
            self.i.update(catalog=[], news=[], imported=None, sources=store.sources(), catalog_rev=self.i["catalog_rev"] + 1)
            self.index_catalog(self.i["catalog"])
            self.catalog_at = 0
            self.refresh_again = False
        return "Offline sources cleared."

    def reset(self):
        if not self.busy_lock.acquire(blocking=False):
            raise TaskError("BariStore is busy with another task: try again once it ends.")
        try:
            self.clear_offline()
            self._reset()
        finally:
            self.busy_lock.release()

    def open_with_ashell(self, on):
        """Options › Open with a-Shell."""
        try:
            ashell.set_opens_store(on)
        except OSError as e:
            log("ashell: .profile: %s" % e)
            raise TaskError("a-Shell's .profile file could not be changed.")

    def _reset(self):
        """Forgets everything except installed apps on the device itself."""
        from . import icons
        self.open_with_ashell(False)
        self.hide_names()
        with self.apple_lock:
            self.apple_pairs.clear()
            state.account = ""
        self._drop_session()
        self.report_draft = self.cert_kept = None
        self.pending_records.clear()
        remaining = []
        for name in ("account.plist", "team", "pairing.plist", "installed.json", "catalog.json", "sources.json",
                     "settings.json", "signing-key.der", "anisette-server", "host-uuid", "device-port",
                     "defaults-seen", "live.json", "device-apps.json", "news.json", "lc-apps.json", "lc-links.json",
                     "certificates.json"):
            try:
                os.remove(state.path(name))
            except FileNotFoundError:
                pass
            except OSError:
                remaining.append(name)
        self.modules.pending.clear()
        self.modules.updates.clear()
        self.modules.change()
        for d in (state.path("modules"), state.path(accounts.DIR), state.path("ipas"), state.path("icons"), icons.custom_dir(),
                  libraries.folder(), lcapps.icon_dir(), jsjit.folder(), watch.folder()):
            state.remove_tree(d)
            if os.path.exists(d):
                remaining.append(d)
        enterprise.forget()
        if os.path.exists(state.path(enterprise.DIR)):
            remaining.append(enterprise.DIR)
        try:
            for name in os.listdir(state.home()):
                if name.startswith("anisette-"):
                    os.remove(state.path(name))
        except OSError:
            remaining.append("anisette")
        with self.lock:
            rev = self.i["catalog_rev"] + 1
            self.i = self._fresh_inner()
            self.i["catalog_rev"] = rev
        if remaining:
            raise TaskError("Could not reset all data. Try again.")

    def clear_cache(self):
        """Options › Clear cache: pictures, the catalog copy and the IPAs no
        installed app is signed from. The stored IPAs stay: they have a
        button of their own (owner, 1.1.1)."""
        from . import icons
        freed = dir_size(state.path("icons"))
        icons.clear()
        for name in ("catalog.json", "news.json"):
            try:
                freed += os.path.getsize(state.path(name))
                os.remove(state.path(name))
            except OSError:
                pass
        stored = stored_ipas()
        freed += remove_ipas(lambda p: p not in stored, self.busy())
        log("cache: cleared %d MB" % (freed // 1000000))
        return "Freed %d MB." % ((freed + 500000) // 1000000)

    def clear_ipas(self):
        """Options › Clear stored IPAs: the IPA each installed app was signed
        from, added ones too. The apps stay; Increased Memory Limit or a new
        icon then waits for their next update, a new certificate downloads a
        store app again, and an added one must be added again."""
        stored = stored_ipas()
        freed = remove_ipas(lambda p: p in stored, self.busy())
        log("cache: stored IPAs cleared, %d MB" % (freed // 1000000))
        return "Freed %d MB." % ((freed + 500000) // 1000000)

    def cache_sizes(self):
        stored = stored_ipas()
        cache, ipas = dir_size(state.path("icons")), 0
        for name in ("catalog.json", "news.json"):
            try:
                cache += os.path.getsize(state.path(name))
            except OSError:
                pass
        d = state.path("ipas")
        for name in os.listdir(d) if os.path.isdir(d) else []:
            p = os.path.join(d, name)
            try:
                size = os.path.getsize(p)
            except OSError:
                continue
            if p in stored:
                ipas += size
            else:
                cache += size
        return cache, ipas

    def update(self):
        """Options › Update BariStore: the newest build from the branch, then
        the store starts again into it at the same address (the page reloads
        by itself)."""
        from . import update
        version = update.download_and_replace(self.step)
        if version is None:
            return "BariStore %s is the newest build." % VERSION
        with self.lock:
            self.i["updated"] = version

        def restart():
            time.sleep(1.5)     # time for the page to see the task's end
            log("update: %s is installed; starting it" % version)
            if self.on_updated:
                self.on_updated()

        threading.Thread(target=restart, daemon=True).start()
        return "Updated to %s. BariStore starts again; this page reloads by itself." % version


def saved_device_apps():
    """The device's apps as last seen (device_apps_seen), until it is asked again."""
    try:
        with open(state.path("device-apps.json"), "rb") as f:
            listed = json.load(f)
    except (OSError, ValueError):
        return []
    return [d for d in listed if isinstance(d, dict) and isinstance(d.get("bundle_id"), str)] \
        if isinstance(listed, list) else []


def device_list(apps):
    """The device's apps as the page gets them (whoever installed them: the
    page finds LiveContainer among them)."""
    out = []
    for d in apps:
        t = lambda k: d.get(k) if isinstance(d.get(k), str) else ""
        out.append({"bundle_id": t("CFBundleIdentifier"), "name": t("CFBundleDisplayName") or t("CFBundleName"),
                    "version": t("CFBundleShortVersionString"), "signer": t("SignerIdentity")})
    return out


# What installd says when it refuses an app for its signature, entitlements, identifiers, profile or extensions
# (ApplicationVerificationFailed, MismatchedApplicationIdentifierEntitlement, …), in lower case.
SIGNING_WORDS = ("verif", "entitlement", "identifier", "profile", "signature", "plugin", "extension", "appex")


def replaced(original_id, reuse):
    """The copy of the app `original_id` BariStore installed that the App ID choice names, or None."""
    return next((i for i in install.installed() if reuse.pick and i.bundle_id == reuse.pick
                 and i.original_id == original_id), None)


def replacing(entry, reuse):
    """An install whose App ID choice is a copy of the same app BariStore
    installed: the new build goes over it as an update does, under its App
    IDs (extensions' too), keeping its data, and in its place in My Apps.
    With the team that signed it: another's cannot replace it (`_prepare`)."""
    copy = replaced(entry.original_id, reuse)
    if copy is None:
        return reuse
    log("install: %s goes over %s (%s)" % (entry.name, copy.name, copy.bundle_id))
    entry.bundle_id, entry.ids, entry.team = copy.bundle_id, dict(copy.ids), copy.team
    return install.Reuse()


def label_app_ids(ids, apps, entries, team=""):
    """What My Apps says about each App ID. An app installed under the App ID
    of another (a reused one) is named as the App ID, "used by" the app; its
    extensions' App IDs, made under that App ID, are named as the app,
    "created under" the App ID. A free App ID under another says which."""
    def holds(b, i):
        """App `b` holds App ID `i` when it is it or lies under it: an App Store app com.x.y does not hold
        BariStore's own App ID com.x.y.TEAM, nor one under it (issue 63)."""
        if i == b:
            return True
        rest = i[len(b) + 1:]
        return i.startswith(b + ".") and not (team and (rest == team or rest.startswith(team + ".")))

    def holder(i):
        matches = [(b, n) for b, n in apps if holds(b, i)]
        return max(matches, key=lambda m: len(m[0])) if matches else None

    def app_id_name(i):
        return next((a.name for a in ids if a.identifier == i), None)

    def reused(b, app_name):
        e = next((x for x in entries if x.bundle_id == b), None)
        if e is not None:
            return bool(e.original_id) and not b.startswith(e.original_id)
        n = app_id_name(b)
        return n is not None and n.lower() != portal_mod.clean_name(app_name).lower()

    out = []
    for a in ids:
        h = holder(a.identifier)
        if h and h[0] == a.identifier:
            title, note, app = (a.name, "used by %s" % h[1], h[1]) if reused(*h) else (h[1], "", h[1])
        elif h:
            parent = app_id_name(h[0]) if reused(*h) else None
            title, note, app = h[1], "created under the %s App ID" % parent if parent else "extension", h[1]
        else:
            parents = [p for p in ids if a.identifier.startswith(p.identifier + ".")]
            parent = max(parents, key=lambda p: len(p.identifier)) if parents else None
            title, note, app = a.name, "under %s" % parent.name if parent else "", ""
        out.append({"identifier": a.identifier, "name": a.name, "expires": a.expires, "app": app, "title": title,
                    "note": note})
    return out


def save_team(team):
    """The team file: id, name, and whether it is free ("free"/"paid")."""
    try:
        state.write_private(state.mine("team"), "%s\n%s\n%s" % (team.id, team.name, "free" if team.free else "paid"))
    except OSError:
        pass


def installed_app(bundle_id):
    """The installed app named by its identifier as installed (with the team)
    or as published, in any case."""
    entries = install.installed()
    want = bundle_id.strip().lower()
    return next((e for e in entries if e.bundle_id.lower() == want), None) or next(
        (e for e in entries if e.original_id.lower() == want), None)


def saved_lc_app(bundle_id):
    """The LiveContainer app BariStore last read with this identifier (any case), or None."""
    return next((a for a in lcapps.saved_apps() if a["bundle_id"].lower() == bundle_id.lower()), None)


def mark_task(title, retry):
    """The running task, kept in a file while it runs: a store that stops
    during it (iOS ended a-Shell, its window was closed, Ctrl-C) leaves the
    file, and the next start says so."""
    path = state.path("task-running")
    try:
        if title is None:
            os.remove(path)
        else:
            state.write_private(path, json.dumps({"title": title, "retry": retry}))
    except OSError:
        pass


def stopped_task():
    """The task the last run stopped during, as a failed one (its sheet shows
    why, with Try again), instead of a page that reconnects to a store that
    knows of no task."""
    path = state.path("task-running")
    try:
        with open(path, "rb") as f:
            saved = json.load(f)
        os.remove(path)
    except (OSError, ValueError):
        return None
    title = saved.get("title") if isinstance(saved, dict) else None
    if not isinstance(title, str):
        return None
    log("task: %s did not finish: BariStore stopped during it" % title)
    return {"title": ended(title, False), "step": "", "progress": None, "done": True, "next": None,
            "error": "BariStore stopped before this was done. %s" % held.WHY,
            "retry": saved.get("retry")}


def prune_files():
    """Drops the IPAs no installed app needs and broken downloads, and the
    icons and libraries chosen for no installed app, and what a module's work on an app left
    where a-Shell was closed in the middle of it. Files from the last hour stay: an
    install sheet may be open for one, or a failed install be tried again. A
    signed IPA left by a task that stopped goes too. Run while no task is."""
    from . import icons
    signed = install.signed_path()
    try:
        held_ones = [n for n in os.listdir(os.path.dirname(signed)) if n.startswith("signed-") and n.endswith(".ipa")]
    except OSError:
        held_ones = []
    for path in [signed] + [os.path.join(os.path.dirname(signed), n) for n in held_ones]:
        try:
            os.remove(path)
        except OSError:
            pass
    entries = install.installed() + devices.all_apps()
    keep = {e.ipa_path for e in entries}
    keep |= {os.path.join(icons.custom_dir(), n) for e in entries for n in (e.options.icon, e.custom_icon) if n}
    keep |= {os.path.join(libraries.folder(), n) for e in entries for n in e.options.libraries}
    hour_ago = time.time() - 3600
    freed = 0
    for d in (state.path("ipas"), icons.custom_dir(), libraries.folder()):
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for name in names:
            p = os.path.join(d, name)
            try:
                st = os.stat(p)
                if st.st_mtime > hour_ago or p in keep:
                    continue
                os.remove(p)
                freed += st.st_size
            except OSError:
                pass
    for name in os.listdir(state.home()) if os.path.isdir(state.home()) else ():
        p = state.path(name)
        if name.startswith("package-") and os.path.isdir(p) and os.stat(p).st_mtime < hour_ago:
            state.remove_tree(p)
    if freed:
        log("cache: %d MB of IPAs no app needs removed" % (freed // 1000000))


def stored_ipas():
    """The IPAs installed apps are signed from, those on a module's devices too."""
    return {e.ipa_path for e in install.installed() + devices.all_apps()}


def remove_ipas(which, busy):
    """Deletes the files in ipas/ that `which` picks; while a task runs, those
    of the last hour stay (it may be using one). The bytes freed."""
    hour_ago = time.time() - 3600
    freed = 0
    d = state.path("ipas")
    for name in os.listdir(d) if os.path.isdir(d) else []:
        p = os.path.join(d, name)
        try:
            st = os.stat(p)
            if not which(p) or (busy and st.st_mtime > hour_ago):
                continue
            os.remove(p)
            freed += st.st_size
        except OSError:
            pass
    return freed


def dir_size(d):
    try:
        return sum(os.path.getsize(os.path.join(d, n)) for n in os.listdir(d))
    except OSError:
        return 0
