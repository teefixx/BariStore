"""The `baristore` command in a-Shell.

    baristore                 open the store
    baristore refresh         refresh apps
    baristore refresh MODULE  refresh the apps on a module's devices
    baristore expiry [--json] when each app expires
    baristore openlc APP      restart with a guest without JIT
    baristore openjit APP     open an app with JIT (its identifier)
    baristore openjit lc APP  open an app inside LiveContainer with JIT
    baristore update          update BariStore
    baristore log             print the log
    baristore --version

The store runs in the a-Shell window it was started in and shows its page
in that window's own web view (`internalbrowser`). Typed in that window
while it runs: `quit` quits, `log` prints the log. An empty line does
nothing: a Shortcut's Execute Command can send one after the command
(owner, 1.2.4-alpha.1: the store quit the moment it started). A `baristore`
run again (another window, a Shortcut) finds the running store and shows its
page there; `baristore refresh` asks it to refresh while its page is in
front or it runs in the command's own process, else refreshes itself (main
below), and reports its progress to Shortcuts' Execute Long Command
(Progress). The store makes its page's listener again when iOS took it
(web.py), and starts again into a new build after an update, at the same
address (the page reloads by itself)."""

import os
import queue
import socket
import sys
import textwrap
import threading
import time
import urllib.parse

from . import VERSION, ashell, held, state, texts
from .log import line as log

UPDATED = 75        # main()'s answer when the store is to start again into a new build

USAGE = """baristore           open the store
baristore open …    a BariStore link's
                    command (links.html)
baristore refresh   refresh apps
baristore refresh MODULE
                    refresh the apps on a
                    module's devices
baristore expiry [--json]
                    when each app expires
baristore openlc APP  restart with a guest without JIT
baristore openjit APP [script]
                    open an app with JIT
baristore openjit lc APP [script]
                    open an app inside
                    LiveContainer with JIT
baristore update    update BariStore
baristore log       print the log
baristore --version"""

BOLD, DIM, GREEN, RED, CYAN = "1", "2", "32", "31", "36"
WIDTH = 34          # lines fit the smallest iPhone upright


def say(text=""):
    """A line for the terminal; never fails (a closed window)."""
    try:
        print(text, flush=True)
    except (OSError, ValueError):
        pass


def style(code, text):
    return "\x1b[%sm%s\x1b[0m" % (code, text)


def lines(text, how=None):
    for line in textwrap.wrap(text, WIDTH) or [""]:
        say(style(how, line) if how else line)


def read_line():
    """A line typed in the window, None at the input's end."""
    try:
        line = sys.stdin.readline()
    except (OSError, ValueError, KeyboardInterrupt):
        return None
    return line if line else None


def local_network_first():
    """Before the first pairing: pairing announces BariStore on the local
    network, which iOS lets a-Shell do only once the user allowed it, and
    asks that only while a-Shell is in front (else "no route"). So, unpaired and on Wi-Fi, one mDNS question to this device's
    own Wi-Fi address makes iOS ask now; refused, the window says where to
    allow it and waits for Return."""
    from .pairing import flow, netinfo
    if flow.load_record() is not None or flow.by_file(ashell.ios_version()):
        return
    wifi = (netinfo.discover().get("wifi") or {}).get("addr")
    if not wifi:
        return
    if _ask_local_network(wifi):
        return
    say(style(BOLD + ";" + CYAN, "Local Network"))
    lines("Pairing needs it: tap Allow, or turn it on in Settings › Privacy & Security › Local Network.")
    say()
    say(style(BOLD, "Then press Return."))
    read_line()
    if _ask_local_network(wifi):
        log("pair: Local Network allowed")
    else:
        say(style(RED, "✗ Still off: pairing cannot work."))
    say()


def _ask_local_network(addr):
    from .pairing import mdns
    question = mdns.question("_remotepairing._tcp.local", mdns.PTR)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.sendto(question, (addr, mdns.PORT))
        return True
    except OSError as e:
        log("pair: no Local Network access yet (%s)" % e)
        return False
    finally:
        s.close()


class Running:
    """Where the store answers: "<port> <key>" in ~/.baristore/running, kept
    from one run to the next (while the port is free), so a page left open,
    or restored by a-Shell after iOS ended it, finds the next run."""

    def __init__(self, port, key):
        self.port, self.key = port, key

    @classmethod
    def load(cls):
        parts = state.read_text("running").split()
        try:
            return cls(int(parts[0]), parts[1]) if len(parts) == 2 and len(parts[1]) == 32 else None
        except ValueError:
            return None

    def save(self):
        try:
            state.write_private(state.path("running"), "%d %s" % (self.port, self.key))
        except OSError:
            pass

    def url(self):
        return "http://127.0.0.1:%d/%s/" % (self.port, self.key)

    def ask(self, path, body=None, timeout=4):
        """A JSON answer of the running store, or None."""
        from . import http
        try:
            c = http.Client(timeout=timeout, fresh=True)
            r = c.post(self.url() + path, json=body) if body is not None else c.get(self.url() + path)
            return r.json() if r.ok else None
        except Exception:
            return None


def free_port(saved):
    def taken(p):
        # Bound as the page's server binds (SO_REUSEADDR): the last run's
        # closed connections on that port do not make it taken.
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", p))
            return False
        except OSError:
            return True
        finally:
            s.close()

    if saved and not taken(saved):
        return saved
    while True:
        p = 49200 + int.from_bytes(os.urandom(2), "big") % 12000
        if p != 62078 and not taken(p):
            return p


def show_page(url):
    if not ashell.show_page(url):
        say("Open this address in a browser:")
        say(url)


def show_again(there):
    """The running store's page in this window: brought in front as it is
    where this window already shows it (url-less internalbrowser, which
    loads nothing and adds no history entry: M8), else opened here."""
    from . import bridge
    window = bridge.context()
    shows = (there.ask("api/action", {"action": "window_shows", "window": window}) or {}).get("message")
    if shows == "own":
        return          # BariStore's own view is over this window: a-Shell's browser would show under it
    if shows == "other":
        say(texts.tr("BariStore is open in its other window."))     # the store brings that window in front
        return
    if shows == "yes" and ashell.show_browser():
        return
    show_page(there.url())


def in_group_folder():
    """Whether a Shortcut or a link opened this window: its command starts in a-Shell's shared App Group folder."""
    try:
        return "/Shared/AppGroup/" in os.getcwd()
    except OSError:
        return False


def opening():
    """A window of a-Shell opens, and its .profile has BariStore's line (issue 168); whether the store is to run in this
    very command. Not in a window opened for a Shortcut or a link, whose own command waits behind .profile, nor beside a
    store that runs. Else a-Shell is given `baristore` as if typed, for once .profile ended: what is typed, a Shortcut and
    a link then reach it as ever. Here only where a-Shell does not take it."""
    running = Running.load()
    if in_group_folder() or running and running.ask("api/ping", timeout=1.5):
        return False
    from . import bridge
    return not bridge.Bridge.make().run_command("baristore", bridge.context())


def leave_group_folder():
    """A command a Shortcut runs starts in a-Shell's shared App Group folder:
    the window then stays there after BariStore. Documents instead, where the
    terminal starts. Whether a Shortcut ran it."""
    try:
        if in_group_folder():
            os.chdir(os.path.dirname(state.home()))
            return True
    except OSError:
        pass
    return False


class Progress:
    """What Shortcuts' Execute Long Command shows of a task, and how iOS knows
    the command still works: iOS may end a long command that reports no
    progress (a-Shell's ExecuteLongCommandIntent, read 2026-12-11; owner,
    1.4.1: Refresh all took too long there too). Reported from the command's
    own thread (a-Shell's `progress` finds the command by it) at most once a
    second: the task's step, and a count that only grows, on time's curve
    (half at 30 s), as a task cannot say how much of it is left. Only for a
    command a Shortcut ran, and only while a-Shell takes it."""
    TOTAL = 100000

    def __init__(self, on):
        self.on, self.done, self.started, self.at = on, 0, time.monotonic(), 0.0

    def __call__(self, task=None):
        now = time.monotonic()
        if not self.on or now - self.at < 1:
            return
        t = now - self.started
        self.done = min(max(self.done + 1, int(self.TOTAL * t / (t + 30))), self.TOTAL - 1)
        self.at = now
        step = (task or {}).get("step") or (task or {}).get("title") or ""
        self.on = ashell.progress(self.done, self.TOTAL, one_line(texts.tr(step)) if step else "")


progress = Progress(False)


def main(argv, restarted=False, kept=None):
    global progress
    os.makedirs(state.home(), exist_ok=True)
    command = argv[0] if argv else None
    if command == ashell.OPENING.split()[1]:
        if not restarted and not opening():
            return 0
        command = None
    shortcut = leave_group_folder()
    if command == "--safe-mode":
        from . import modules
        modules.safe_mode()
        running = Running.load()
        if running:
            running.ask("api/action", {"action": "modules", "op": "master", "value": False, "safe": True})
        command = None
    if command in ("module", "action"):
        if argv == ["module", "list"]:
            from . import modules
            for r in modules.listed():
                say(r["manifest"]["id"] + " " + r["manifest"]["version"])
            return 0
        argv = ["open"] + argv
        command = "open"
    if command in ("--version", "-V"):
        say("baristore %s" % VERSION)
        return 0
    if command == "log":
        from . import app, doctor
        say(doctor.report(app.App(reading=True), False))
        return 0
    if command == "expiry":
        return expiry("--json" in argv)
    if command == "open":
        kept = {} if kept is None else kept
        if restarted:       # the store a link started was updated: into the new build, the link shown already
            return serve(Running.load(), True, kept)
        return open_link(argv[1:], Running.load(), kept, shortcut)
    if command == "openlc":
        if len(argv) != 2 or not argv[1].strip():
            say(USAGE)
            return 1
        progress = Progress(shortcut)
        progress()
        running, busy = task_store(Running.load())
        failing = "Could not start %s." % argv[1]
        if busy_there(busy, failing):
            return 1
        if running:
            return follow_there(running, {"action": "openlc", "bundle_id": argv[1]}, failing)
        from . import app as app_mod
        held.start()
        store = app_mod.App()
        store.spawn("Starting %s" % argv[1], {"action": "openlc", "command": True, "bundle_id": argv[1]},
                    lambda a: a.enable_jit_lc(argv[1], with_jit=False))
        return follow_here(store, failing)
    if command not in (None, "refresh", "update", "openjit") or (command == "openjit" and len(argv) < 2) \
            or (command == "openjit" and argv[1] == "lc" and len(argv) < 3):
        say(USAGE)
        return 0
    running = Running.load()
    if command in ("refresh", "openjit"):
        progress = Progress(shortcut)
        progress()
        there, busy = task_store(running)
        if command == "refresh":
            return refresh_command(argv[1:], there, busy)
        if argv[1] == "lc":
            return open_jit_lc(argv[2], argv[3] if len(argv) > 3 else None, there, busy)
        return open_jit(argv[1], argv[2] if len(argv) > 2 else None, there, busy)
    there = running if running and running.ask("api/ping") else None
    if command == "update":
        if there:
            say(style(BOLD, "BariStore is running:"))
            say("it updates itself now.")
            there.ask("api/action", {"action": "update"})
            show_again(there)
            return 0
        return update()
    if there and not restarted:
        say(style(BOLD, "BariStore is already running."))
        show_again(there)
        return 0
    return serve(running, restarted, {} if kept is None else kept)


def expiry(as_json):
    """`baristore expiry`: when each app expires, the first to expire first, here and on modules' devices; from what
    BariStore keeps, with no network, for a widget or a Shortcut (issue 65). A line each, `name: 2026-12-31 14:05`
    (Shortcuts' Get Dates reads it), or JSON."""
    import json
    from . import devices, install
    apps = [(e, "") for e in install.installed()] + [(e, d.name) for d in devices.everyone() for e in d.apps()]
    apps = sorted((x for x in apps if x[0].expires), key=lambda x: x[0].expires)
    if as_json:
        say(json.dumps([{"name": e.name, "bundle_id": e.bundle_id, "device": where, "expires": e.expires,
                         "days": max(e.expires - int(time.time()), 0) // 86400} for e, where in apps], ensure_ascii=False))
        return 0
    for e, where in apps:
        say("%s: %s" % (one_line(e.name + (" (%s)" % where if where else "")),
                        time.strftime("%Y-%m-%d %H:%M", time.localtime(e.expires))))
    if not apps:
        say(texts.tr("No apps."))
    return 0


def open_link(args, running, kept, shortcut=False):
    """`baristore open …`, a link's command (links.py): to the running store,
    which shows it on its page, else the store starts with it. Never a word
    in the terminal for what the page says (E7). `shortcut`: a Shortcut runs
    it, no link of a website's (modules.unasked)."""
    from . import bridge, links
    link = dict(links.read(args), unasked=shortcut)
    there = running if running and running.ask("api/ping", timeout=1) else None
    if there:
        window = bridge.context()
        answer = there.ask("api/action", {"action": "link", "link": link, "window": window, "unasked": shortcut})
        if answer and answer.get("ok"):
            if answer.get("message") == "here":
                show_page(there.url() + "?w=" + urllib.parse.quote(window, safe=""))
            else:
                say(texts.tr("The link opened in BariStore."))
            return 0
        log("links: the running store did not take the link: it starts here")
    return serve(running, False, kept, link)


def task_store(running):
    """(the store a command's task goes to, or None: the command does it
    itself; whether a running store is busy with a task). A store takes it
    whose page is in front, or that runs in this very process (a Shortcut's
    command run in a-Shell itself, not in its extension: it runs as long as
    the command does). Behind another app, iOS stops a-Shell within seconds,
    the task with it, and the Shortcut waited until it gave up ("The
    operation took too long"), the task going on only once a-Shell came back
    (owner, 1.4.1: a-Shell mini left in the app switcher). A store iOS
    stopped answers nothing: it is asked for 1.5 s, not 4, of the Shortcut's
    time."""
    answer = running.ask("api/ping", timeout=1.5) if running else None
    if answer is None:
        return None, False
    if answer.get("front") is not True and answer.get("pid") != os.getpid():
        log("baristore: the running store is not in front: the task runs here")
        return None, answer.get("busy") is True
    return running, answer.get("busy") is True


def busy_there(busy, failing):
    if busy:
        say(texts.sentences(failing, "BariStore is busy with another task."))
    return busy


def open_jit(name, script, there, busy):
    """`baristore openjit APP [script]`: a Shortcut on the Home Screen opens
    an app with JIT, through the running store or here. Here, a served app is
    served until it detaches or quits before the command ends (a Shortcut's
    window keeps it)."""
    from . import app as app_mod
    from .device import jit
    e = app_mod.installed_app(name)
    failing = app_mod.ended("JIT for %s" % (e.name if e else name), False)
    if e is None:
        say(texts.sentences(failing, "BariStore did not install it."))
        return 1
    if script is not None and not jit.known(script):
        say(USAGE)
        return 1
    if busy_there(busy, failing):
        return 1
    if there:
        return follow_there(there, {"action": "jit", "bundle_id": e.bundle_id, "name": e.name, "script": script or ""},
                            failing)
    return jit_here("JIT for %s" % e.name, lambda a: a.enable_jit(e.bundle_id, script), failing)


def open_jit_lc(bundle_id, script, there, busy):
    """`baristore openjit lc APP [script]`: an app inside LiveContainer, by its
    identifier, opened with JIT at once (no page, no LiveContainer screen)."""
    from . import app as app_mod
    from .device import jit
    known = app_mod.saved_lc_app(bundle_id)
    name = known["name"] if known else bundle_id
    failing = app_mod.ended("JIT for %s" % name, False)
    if script is not None and not jit.known(script):
        say(USAGE)
        return 1
    if busy_there(busy, failing):
        return 1
    if there:
        return follow_there(there, {"action": "jit", "lc": True, "bundle_id": bundle_id, "name": name,
                                    "script": script or ""}, failing)
    return jit_here("JIT for %s" % name, lambda a: a.enable_jit_lc(bundle_id, script), failing)


def jit_here(title, job, failing):
    """JIT without a running store: a served app is served until it detaches
    or quits before the command ends (a Shortcut's window keeps it)."""
    from . import app as app_mod
    from .device import jit
    held.start()
    store = app_mod.App()
    store.spawn(title, None, job)
    code = follow_here(store, failing)
    for t in jit.serving():
        while t.is_alive():     # served for as long as the app runs: a report every 10 s is enough
            progress(store.snapshot().get("task"))
            t.join(10)
    return code


def update():
    from . import update as updater
    try:
        version = updater.download_and_replace(lambda step: say(step))
    except RuntimeError as e:
        say(style(RED, "✗ %s" % e))
        return 1
    if version is None:
        say("BariStore %s is the newest." % VERSION)
    else:
        say(style(GREEN, "✓") + " " + style(BOLD, "Updated to %s." % version))
        say("Type baristore to open it.")
    return 0


def one_line(text):
    return " ".join(str(text).split())


def ended(task, failing, asked=None):
    """The answer of a task the command followed, in one plain line in the
    page's language (a Shortcut gets the command's output, and can show it
    as a notification: owner, 1.2.4-alpha.1 and 1.4.0-alpha.1); whether it
    went well. A failure says its title as it ended, then why; one that
    says all of it (a refresh's line, S31) alone."""
    error = task.get("error") or ""
    if asked:
        say(texts.sentences(failing, "%s needs an answer on BariStore's page. Open BariStore and try there." % texts.tr(asked)))
    elif error and task.get("summary"):
        say(one_line(texts.tr(error)))
    elif error:
        say(one_line(texts.sentences(task.get("title") or failing, error)))
    else:
        say(one_line(texts.tr(task.get("step") or "Done.")))
    return not error and not asked


def follow_here(store, failing):
    """A task of a store without the page (no store ran): its answer. A
    question it asks (a certificate to revoke, an App ID to reuse) needs the
    page: it is answered with Cancel and said."""
    asked = None
    while True:
        time.sleep(0.3)
        snapshot = store.snapshot()
        progress(snapshot.get("task"))
        q = snapshot.get("question")
        if q:
            asked = q.get("title") or "A question"
            store.answer(q["id"], None)
        task = snapshot.get("task")
        if task and task.get("done"):
            return 0 if ended(task, failing, asked) else 1


def follow_there(r, request, failing):
    """A task of the running store (in front, or in this process): started
    there, its answer here; its page shows a question it asks. A store that
    stops answering (a-Shell left meanwhile) is waited for 20 s, not 85."""
    since = int(time.time() * 1000)
    # A command's task (a Shortcut's) asks for Wi-Fi, never for mobile data (S27).
    reply = r.ask("api/action", dict(request, command=True), timeout=8) or {}
    if reply.get("ok") is not True:
        if reply.get("message"):
            say(texts.sentences(failing, reply["message"]))
        else:
            say(texts.sentences(failing, "BariStore did not answer."))
        return 1
    lost, asked, mine = 0, False, None
    while True:
        time.sleep(0.5)
        snapshot = r.ask("api/state?hidden", timeout=4)
        if snapshot is None:
            lost += 1
            if lost == 4:
                say(texts.sentences(failing, "BariStore stopped answering."))
                return 1
            continue
        lost = 0
        # The page may have closed the task's square meanwhile, or started another task.
        tasks = [t for t in (snapshot.get("task"), snapshot.get("dismissed")) if t and t["started_ms"] >= since]
        task = next((t for t in tasks if mine in (None, t["started_ms"])), None)
        if task is None and mine is not None:
            say(texts.sentences(failing, "BariStore stopped answering."))
            return 1
        mine = task and task["started_ms"]
        progress(task)
        if snapshot.get("question") and not asked:
            asked = True
            show_again(r)
        if task and task.get("done"):
            return 0 if ended(task, failing) else 1


def refresh_command(args, there, busy):
    """Optional machine-readable progress and a bounded wait before a Shortcut refresh."""
    global progress
    verbose = "--progress" in args
    module = next((a for a in args if not a.startswith("-")), "")
    seconds = next((a.partition("=")[2] for a in args if a.startswith("--wait-wifi=")), "0")
    if not verbose and seconds == "0":
        return refresh(there, busy, module)
    if not seconds.isascii() or not seconds.isdigit() or len(seconds) > 3 or int(seconds) > 300:
        say("Usage: baristore refresh [MODULE] [--progress] [--wait-wifi=0..300]")
        return 2
    from .pairing import netinfo
    original = progress
    last = None

    def emit(value):
        if verbose:
            say("STATUS: " + value)

    def update(task=None):
        nonlocal last
        original(task)
        step = (task or {}).get("step")
        if step and step != last and not task.get("done"):
            emit("STEP " + one_line(step))
            last = step

    progress = update
    try:
        emit("STARTED")
        if netinfo.wifi_joined() is False:
            emit("NO_WIFI")
            if int(seconds):
                end = time.monotonic() + int(seconds)
                emit("WAITING_FOR_NETWORK")
                while netinfo.wifi_joined() is not True:
                    left = end - time.monotonic()
                    if left <= 0:
                        say(texts.tr("Not on Wi-Fi. Join Wi-Fi and try again."))
                        emit("FAILED")
                        return 1
                    original({"step": "Not on Wi-Fi. Join Wi-Fi and try again."})
                    time.sleep(min(1, left))
                emit("RETRYING")
                there, busy = task_store(Running.load())
        result = refresh(there, busy, module)
        emit("FAILED" if result else "COMPLETED")
        return result
    finally:
        progress = original


def refresh(there, busy, module=""):
    """`baristore refresh`: Refresh all, by the running store (`there`), else
    here without the page (the Refresh all Shortcut, docs/shortcut.md; in the
    background too, where a-Shell gives the output to Shortcuts). `module`:
    the apps on that module's devices instead."""
    from . import app, devices
    failing = app.ended("Refreshing all apps", False)
    if busy_there(busy, failing):
        return 1
    if there:
        return follow_there(there, {"action": "refresh_module", "id": module} if module else {"action": "refresh_all"}, failing)
    log("baristore %s refreshing all apps%s, without the page" % (VERSION, " of " + module if module else ""))
    held.start()
    store = app.App()
    store.spawn("Refreshing all apps", None, lambda a: devices.refresh_all(a, module) if module else a.refresh_all())
    return follow_here(store, failing)


def guest_line(store, line):
    """Accept a Shortcut delivered as input to the active a-Shell window.
    Only dispatch explicit guest commands. Never evaluate shell input."""
    from . import web
    from .device import jit
    parts = line.split()
    if parts[:1] == ["baristore"]:
        parts = parts[1:]
    if parts[:1] == ["openlc"] and len(parts) == 2:
        request = {"action": "openlc", "bundle_id": parts[1]}
    elif parts[:2] == ["openjit", "lc"] and len(parts) in (3, 4):
        if len(parts) == 4 and not jit.known(parts[3]):
            return False
        request = {"action": "jit", "lc": True, "bundle_id": parts[2], "name": parts[2],
                   "script": parts[3] if len(parts) == 4 else ""}
    else:
        return False
    request["command"] = True
    result = web.action(store, request, None)
    if not result["ok"]:
        say(result["message"])
    return True


def read_lines(lines):
    """The window's lines into `lines`, then None at the input's end."""
    while True:
        line = read_line()
        lines.put(line)
        if line is None:
            return


def serve(saved, restarted, kept, link=None):
    """The store: serves the page until it is quit (Options › Quit, quit or
    Ctrl-C in its window) or updated (then main() answers UPDATED). The
    window's lines come from one reader kept across builds (launcher.py): a
    reader of the build before would take a Return meant for this one."""
    from . import app as app_mod, bridge as bridge_mod
    from . import web
    if not restarted:
        say(style(BOLD, "BariStore %s" % VERSION))
        say()
        local_network_first()
    port = free_port(saved.port if saved else None)
    running = Running(port, saved.key if saved else os.urandom(16).hex())
    held.start()
    store = app_mod.App()
    events = queue.Queue()
    store.on_updated = lambda: events.put("updated")
    bridge = bridge_mod.Bridge.make(own=kept.pop("own", None))
    server = web.Web(store, port, running.key, lambda: events.put("quit"), bridge)
    try:
        server.start()
    except OSError as e:
        say("Cannot serve the page on port %d: %s" % (port, e))
        bridge.stop()       # an own view an update handed over goes with the terminal
        return 1
    updating = False
    try:
        bridge.catch_links(server.receive_link, lambda: not server.quitting)
        if link is not None:
            server.receive_link(link)
        code = serving(store, server, bridge, running, saved, restarted, kept, events)
        updating = code == UPDATED
        return code
    finally:
        # a-Shell's link handler, swipes and bar as they were, however BariStore ends (an update starts again into
        # the next build, whose page asks for the bridge again). BariStore's own view goes with the terminal, but
        # for an update: it is handed to the next build.
        bridge.stop(keep=updating)
        own = bridge.hand_over() if updating else None
        if own:
            kept["own"] = own


def serving(store, server, bridge, running, saved, restarted, kept, events):
    from . import bridge as bridge_mod
    running.save()
    threading.Thread(target=server.watch, daemon=True, name="watch").start()
    log("baristore %s %s on port %d" % (VERSION, "started again" if restarted else "starting", running.port))
    moved = saved is not None and saved.port != running.port
    if moved and restarted:
        # The page waits at the last build's address: it is sent to this one.
        log("baristore: port %d was taken; the page moves to %d" % (saved.port, running.port))
    if bridge.own is not None:
        # An update's last build left its own view: it loads this run's page by itself, unless the port moved.
        if moved:
            bridge.load(running.url())
    elif not bridge.present(running.url(), bridge_mod.context(), state.settings()["theme"]) and (not restarted or moved):
        # The page is shown in BariStore's own view, an update from a build that had none too. Where that cannot be:
        # this window may still show the page of the last run, at this address: brought in front, it loads this
        # run's by itself (M8). Else a-Shell's browser opens it.
        if moved or not bridge.window_shows(bridge_mod.context(), running.url()) or not ashell.show_browser():
            show_page(running.url())
    if not restarted:
        say(style(GREEN, "▶") + " " + style(BOLD, "BariStore runs in this window."))
        say(style(DIM, "Type quit to close it, log for"))
        say(style(DIM, "its log."))
    store.refresh_catalog()

    typed = kept.get("lines")
    if typed is None:
        typed = kept["lines"] = queue.Queue()
        threading.Thread(target=read_lines, args=(typed,), daemon=True, name="stdin").start()
    try:
        while True:
            try:
                event = events.get(timeout=0.3)
                break
            except queue.Empty:
                pass
            try:
                line = typed.get_nowait()
            except queue.Empty:
                continue
            # Guest commands run on the existing task thread. An
            # empty line and the input's end do nothing.
            if line is None:
                continue
            word = line.strip()
            if not word:
                continue
            if word in ("q", "quit", "exit"):
                event = "quit"
                break
            if guest_line(store, word):
                continue
            if word in ("log", "baristore log"):
                from . import doctor
                say(doctor.report(store, False))
            else:
                lines("BariStore runs here: quit closes it, log prints its log.")
    except KeyboardInterrupt:
        event = "quit"
    server.stop()
    store._drop_session(wait=False)
    held.stop()
    if event == "updated":
        say(style(GREEN, "✓") + " BariStore updated; starting it.")
        return UPDATED
    log("quit")
    say("BariStore closed. Type baristore to open it again.")
    return 0
