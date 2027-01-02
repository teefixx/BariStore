"""The page: a small HTTP server on 127.0.0.1 under a random path, the page's
key (other apps and websites on the device can reach a loopback port, but
not guess the path), Host checked against the loopback (no DNS rebinding).
a-Shell's own web view shows it (main.py). A file handed to another app
(Install to LiveContainer) has an address of its own, see `Share`.

iOS takes a suspended app's sockets: a listener that stops answering is
made again on the same port (`Web.watch`), at
once as a-Shell comes back, and the page, which keeps polling, goes on by
itself; a page that went blank meanwhile is loaded again (M9, M16)."""

import base64
import hashlib
import json
import os
import pkgutil
import re
import socket
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import BRANCH, REPOSITORY, ashell, bridge as bridge_mod, icons, install, libraries, links, state, store
from .apple import anisette, gsa, portal
from .device import session as session_mod
from .log import line as log
from .sign import bundle

HEAD_WAIT = 15      # a request's head must come this soon (browsers open connections ahead of need)
BODY_WAIT = 60      # an upload that sends nothing for this long has stopped
# What a web view that drops a request it no longer needs (a poll cut short) makes of a connection.
DROPPED = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, socket.timeout, TimeoutError)
PIECE = 4 << 20
# The photos a report may carry (the page's limit too).
PHOTOS = 4
# The page's files (baristore/page/index.html loads them) and what each is.
PAGE_FILES = {name: kind for kind, names in (
    ("text/css; charset=utf-8", ("base.css", "screens.css")),
    ("text/javascript; charset=utf-8", ("core.js", "nav.js", "dialogs.js", "setup.js", "store.js", "sources.js",
                                        "mine.js", "options.js", "links.js", "modules.js", "boot.js"))) for name in names}
# BariStore's loopback profile for Clash Mi (docs/loopback.yaml), from the branch this build updates from.
LOOPBACK_PROFILE = "https://raw.githubusercontent.com/%s/%s/docs/loopback.yaml" % (REPOSITORY, BRANCH)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        # a-Shell's web view drops a request it no longer needs (a poll cut
        # short when a-Shell goes to the background): no traceback for that.
        import sys
        e = sys.exc_info()[1]
        if not isinstance(e, DROPPED):
            log("web: %s" % e)


class Share:
    """A file handed to another app on this device by address (Install to
    LiveContainer: LiveContainer downloads it like any other IPA). Served at
    /share/<128-bit random>/<file name> to whoever asks 127.0.0.1 for it,
    without the page's key, until closed."""

    shares = {}
    lock = threading.Lock()
    port = 0

    def __init__(self, path, kind="application/octet-stream"):
        self.path, self.size, self.kind = path, os.path.getsize(path), kind
        self.id = os.urandom(16).hex()
        self.name = os.path.basename(path)
        self.bytes, self.whole = 0, False
        with Share.lock:
            Share.shares[self.id] = self

    def url(self):
        return "http://127.0.0.1:%d/share/%s/%s" % (Share.port, self.id, urllib.parse.quote(self.name))

    def sent(self):
        return self.bytes

    def done(self):
        return self.whole

    def close(self):
        with Share.lock:
            Share.shares.pop(self.id, None)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"       # every answer closes its connection
    timeout = HEAD_WAIT

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body=b"", kind="text/plain", cache="no-store", extra=()):
        body = body.encode() if isinstance(body, str) else body
        try:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in extra:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)
        except DROPPED:
            pass

    def _json(self, value):
        self._send(200, json.dumps(value), "application/json")

    def _route(self):
        """(route, query) for a request with the page's key, else None (and
        the answer sent)."""
        web = self.server.web
        host = self.headers.get("Host") or ""
        if host not in ("127.0.0.1:%d" % web.port, "localhost:%d" % web.port):
            self._send(403)
            return None
        rest = self.path.lstrip("/")
        key, slash, route = rest.partition("/")
        if key != web.key:
            self._send(404)
            return None
        if not slash:
            # The page's address without its last '/': the page's own
            # addresses are relative to it.
            self._send(301, extra=[("Location", "/%s/" % web.key)])
            return None
        route, _, query = ("/" + route).partition("?")
        if route not in ("/api/ping", "/api/hidden"):
            web.asked_at = time.time()      # the page is there (Web.watch)
        return route, query

    def _body(self, most):
        n = int(self.headers.get("Content-Length") or 0)
        if n < 0 or n > most:
            self._send(413)
            return None
        self.connection.settimeout(BODY_WAIT)
        return self.rfile.read(n) if n else b""

    def do_GET(self):
        if self.path.startswith("/share/") and (self.headers.get("Host") or "").startswith(("127.0.0.1:",
                                                                                            "localhost:")):
            return self._share(self.path[len("/share/"):])
        r = self._route()
        if r is None:
            return
        route, query = r
        app = self.server.web.app
        if route == "/":
            # The page loads: its web view is found now (the bridge), so its first state says how it swipes.
            web = self.server.web
            web.bridge.start(web.url())
            return self._send(200, pkgutil.get_data(__package__, "page/index.html"), "text/html; charset=utf-8")
        if route.startswith("/page/") and route[6:] in PAGE_FILES:
            # The page's own files (baristore/page): plain files, no build step.
            name = route[6:]
            return self._send(200, pkgutil.get_data(__package__, "page/" + name), PAGE_FILES[name])
        if route in ("/logo.png", "/icon.png"):
            # icon.png: the logo without its corners, for a Shortcut on the Home Screen (iOS rounds it).
            return self._send(200, pkgutil.get_data(__package__, route[1:]), "image/png", "private, max-age=604800")
        if re.fullmatch(r"/lang/[a-z]{2}(-Hant)?\.json", route):
            # The page's texts in a language (core.js, useLanguage); the page asks again after an update.
            try:
                return self._send(200, pkgutil.get_data(__package__, route[1:]), "application/json; charset=utf-8")
            except OSError:
                return self._send(404)
        if route == "/icon":
            q = urllib.parse.parse_qs(query)
            url = (q.get("u") or [""])[0]
            try:
                size = int((q.get("s") or [icons.ICON])[0])
                data = icons.get(store.client(url), url, size)
            except ValueError:
                return self._send(404)
            # One bigger than its size (no Pillow) is not kept by the browser: the page sends a smaller copy
            # back, which is what it gets the next time.
            cache = "private, max-age=86400" if icons.fits(data, size) else "no-store"
            return self._send(200, data, icons.kind(data), cache)
        if route == "/api/ping":
            from .app import boot_id
            return self._json({"boot": boot_id(), "busy": app.busy(), "front": self.server.web.front(),
                               "pid": os.getpid()})
        if route == "/api/state":
            # `hidden`: the page is not shown (front); `rev`: what it has, answered with no more while nothing
            # changed (M5: the page asks every 0.9 s).
            q = urllib.parse.parse_qs(query, keep_blank_values=True)
            if "hidden" not in q:
                self.server.web.shown_at = time.time()
            text = json.dumps(dict(app.snapshot(), loopback_profile=LOOPBACK_PROFILE,
                                   bridge=self.server.web.bridge.state()))
            rev = hashlib.blake2b(text.encode(), digest_size=8).hexdigest()
            if (q.get("rev") or [""])[0] == rev:
                return self._send(200, '{"rev": "%s"}' % rev, "application/json")
            return self._send(200, '%s, "rev": "%s"}' % (text[:-1], rev), "application/json")
        if route == "/api/catalog":
            return self._json(app.catalog())
        self._send(404)

    def do_POST(self):
        r = self._route()
        if r is None:
            return
        route, query = r
        app = self.server.web.app
        if route.startswith("/api/upload-icon"):
            # A picture for an app's icon (the page sends it square, 512 px).
            body = self._body(4 << 20)
            if body is None:
                return
            try:
                name = icons.save_custom_icon(body)
                return self._json({"ok": True, "icon": name, "url": icons.custom_icon_url(name)})
            except (ValueError, OSError) as e:
                return self._json({"ok": False, "message": str(e)})
        if route == "/api/library":
            # A .dylib for an app (Advanced › Add .dylib).
            body = self._body(libraries.LIMIT)
            if body is None:
                return
            try:
                return self._json({"ok": True, "library": libraries.save(
                    (urllib.parse.parse_qs(query).get("name") or [""])[0], body)})
            except ValueError as e:
                return self._json({"ok": False, "message": str(e)})
            except OSError:
                return self._json({"ok": False, "message": "Sending failed."})
        if route == "/api/part":
            if not 0 <= int(self.headers.get("Content-Length") or 0) <= 16 << 20:
                return self._send(413)
            try:
                return self._json(self._part(urllib.parse.parse_qs(query)))
            except (OSError, ValueError, KeyError, IndexError):
                return self._json({"ok": False, "message": "Sending failed."})
        if route.startswith("/api/upload"):
            return self._json(self._upload())
        if route == "/api/picture":
            # The page's smaller copy of a picture served bigger than its size (icons.keep_small).
            q = urllib.parse.parse_qs(query)
            body = self._body(icons.MAX_BYTES)
            if body is None:
                return
            try:
                icons.keep_small((q.get("u") or [""])[0], int((q.get("s") or [icons.ICON])[0]), body)
            except (ValueError, OSError):
                return self._send(400)
            return self._send(204)
        if route == "/api/hidden":
            # The page went hidden (a beacon): another app came in front (ashell.open_url);
            # "left": it was left, for a-Shell's terminal or a reload (Web.watch).
            # "quit": the exit screen went hidden (a-Shell's own swipe at its edge, or a-Shell went away).
            if self._body(1 << 10) is None:
                return
            app.hidden_at = time.time()
            if query in ("left", "quit"):
                self.server.web.left_at = app.hidden_at
            if query == "quit":
                threading.Thread(target=self.server.web.quit_if_left, args=(app.hidden_at,), daemon=True,
                                 name="left").start()
            return self._send(204)
        if route == "/api/program":
            return self._program(app)
        if route == "/api/module":
            # A module's package from Files, as it is; the answer is that of the action's `preview`.
            from . import modules
            body = self._body(modules.PACK)
            if body is None:
                return
            try:
                return self._json({"ok": True, **app.modules.preview(body)})
            except (ValueError, OSError) as e:
                return self._json({"ok": False, "message": str(e)})
        body = self._body(17 << 20)     # a report's photos, a module's changes
        if body is None:
            return
        if route == "/api/action":
            try:
                request = json.loads(body or b"null")
            except ValueError:
                request = None
            return self._json(action(app, request if isinstance(request, dict) else {}, self.server.web))
        self._send(404)

    def _program(self, app):
        """A request of the module's program at work (programs.py): the length of its JSON in four bytes, the JSON,
        then its bytes. 202 while the task has not answered yet: the page asks for the answer again. 409: refused, and
        why. 410: its run is over, the worker ends itself."""
        from . import programs
        body = self._body(programs.CALL + (1 << 20))
        if body is None:
            return
        try:
            size = int.from_bytes(body[:4], "little")
            request = json.loads(body[4:4 + size])
            at = app.program
            if at is None or request["token"] != at.token:
                at = app.ending.get(request["token"])
            if at is None:
                return self._send(410, programs.GONE)
            if not isinstance(request.get("op"), str):
                raise ValueError
            answer = at.ask(request["worker"], request, body[4 + size:])
        except (ValueError, KeyError, TypeError):
            return self._send(409, "Bad request.")
        if answer is None:
            return self._send(202)
        good, data = answer
        return self._send(410 if good is None else 200 if good else 409, data, "application/octet-stream")

    def _upload(self):
        """Add IPA: the page sends the file's bytes as the request body. They
        go straight to ~/.baristore/ipas/ (never all in memory), 4 MiB at a
        time, then the app inside is read for the install sheet."""
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return {"ok": False, "message": "The file is empty."}
        started = time.monotonic()
        d = state.path("ipas")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "added-%s.ipa" % os.urandom(6).hex())
        self.connection.settimeout(BODY_WAIT)
        received, failure = 0, None
        with open(path, "wb") as f:
            while received < n:
                try:
                    piece = self.rfile.read(min(PIECE, n - received))
                except OSError:
                    piece = b""
                if not piece:
                    failure = "Sending stopped before the end."
                    break
                try:
                    f.write(piece)
                except OSError:
                    failure = "Cannot save the file (is the device full?)."
                    break
                received += len(piece)
        if failure:
            os.remove(path)
            return {"ok": False, "message": failure}
        return self._uploaded(path, n, started)

    def _part(self, q):
        """Bound each WebKit request. Only append at the expected 64-bit
        offset, and never expose a partial file as an installable IPA."""
        web = self.server.web
        key = q["id"][0]
        if not re.fullmatch("[a-f0-9]{32}", key):
            raise ValueError
        d = state.path("ipas")
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, "upload-" + key + ".partial")
        part = self._body(16 << 20)
        if part is None:
            raise ValueError
        with web.upload_lock:
            if "cancel" in q:
                if os.path.exists(path):
                    os.remove(path)
                return {"ok": True}
            offset, total = int(q["offset"][0]), int(q["total"][0])
            if not part or not 0 <= offset < offset + len(part) <= total:
                raise ValueError
            if offset and (os.path.islink(path) or os.path.getsize(path) != offset):
                raise ValueError
            try:
                with open(path, "ab" if offset else "xb") as f:
                    f.write(part)
                if offset+len(part) < total:
                    return {"ok": True, "next": offset+len(part)}
                target = os.path.join(d, "added-%s.ipa" % os.urandom(6).hex())
                os.replace(path, target)
            except OSError:
                if os.path.isfile(path):
                    os.remove(path)
                return {"ok": False, "message": "Cannot save the file (is the device full?)."}
        return self._uploaded(target, total, None)

    def _uploaded(self, path, n, started):
        try:
            info = bundle.peek(path)
        except bundle.BundleError as e:
            os.remove(path)
            return {"ok": False, "message": str(e)}
        log("upload: %s %s (%d MB in %.1f s)" % (info.id, info.version, n // 1000000, time.monotonic() - started if started else 0))
        return {"ok": True, "path": path, "name": info.name, "bundle_id": info.id, "version": info.version,
                "size": n, "icon_url": icons.ipa_icon_url(path),
                "info": {"extensions": info.extensions, "removable": info.removable, "watch": info.watch}}

    def _share(self, rest):
        """A share's address answered with the file, a mebibyte at a time."""
        with Share.lock:
            share = Share.shares.get(rest.split("/", 1)[0])
        if share is None:
            return self._send(404)
        try:
            self.send_response(200)
            self.send_header("Content-Type", share.kind)
            self.send_header("Content-Length", str(share.size))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            done = 0
            share.bytes = 0
            with open(share.path, "rb") as f:
                while done < share.size:
                    piece = f.read(1 << 20)
                    if not piece:
                        break
                    self.wfile.write(piece)
                    done += len(piece)
                    share.bytes = done
            self.wfile.flush()
            if done == share.size:
                share.whole = True
        except DROPPED:
            pass


class Web:
    """The page's server at 127.0.0.1:`port`, under `key`."""

    tick, gap = 0.25, 2.0   # watch: seconds between looks; a look this late means iOS stopped a-Shell meanwhile
    every = 3               # watch: seconds between asks of its own address
    wait_page = 1.5         # after a stop, the page that was there asks within this, or it is loaded again
    shown = 3               # front: the page asks for the state every 0.9 s while it is shown
    lost = 8                # an own view whose page asks nothing for this long with a-Shell in front lost its process
    silent = 15             # a shown page that asks nothing for this long as a module's program works is gone

    def __init__(self, app, port, key, on_quit, bridge=None):
        self.app, self.port, self.key, self.quit = app, port, key, on_quit
        app.page_stuck = self.end_page
        self.quitting = False
        self.bridge = bridge or bridge_mod.Bridge()
        self.server = None
        self.stopped = threading.Event()
        self.upload_lock = threading.Lock()
        self.guard = threading.Lock()       # the listener is made again (watch) or closed (stop), never both
        self.asked_at = self.left_at = 0.0      # the page's last request (not a beacon), its last leaving
        self.shown_at = 0.0                     # the page's last ask for the state while it was shown
        Share.port = port

    def start(self):
        """Raises OSError when the port cannot be taken."""
        self.server = Server(("127.0.0.1", self.port), Handler)
        self.server.web = self
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.5}, daemon=True,
                         name="web").start()

    def stop(self):
        """Closes the listener for good: a check of `watch` making it again
        meanwhile closes it here, or sees it stopped and makes none (a
        listener left on the port would keep the next build off it)."""
        self.stopped.set()
        with self.guard:
            if self.server is not None:
                self.server.shutdown()
                self.server.server_close()

    def url(self):
        return "http://127.0.0.1:%d/%s/" % (self.port, self.key)

    def front(self):
        """Whether the page is shown (a-Shell in front): it asked for the
        state while shown in the last 3 s, and did not go hidden since.
        Behind another app, iOS stops a-Shell within seconds (main.py:
        a Shortcut's task goes to the running store only while it is in
        front, or runs in the command's process)."""
        return time.time() - self.shown_at < self.shown and self.shown_at > self.app.hidden_at

    def answers(self, timeout=3):
        try:
            with socket.create_connection(("127.0.0.1", self.port), timeout=timeout) as s:
                s.sendall(("GET /%s/api/ping HTTP/1.0\r\nHost: 127.0.0.1:%d\r\n\r\n" % (self.key, self.port)).encode())
                return s.recv(16).startswith(b"HTTP/1.0 200")
        except OSError:
            return False

    def watch(self):
        """Looks four times a second whether a-Shell was stopped meanwhile
        (a look late by far), and asks its own address every 3 s. Back from
        a stop, a listener iOS took is made again at once (M9: before, up to
        6 s of a page that could not load), and a page that was there and
        asks nothing within 1.5 s is loaded again: a-Shell loads it as it
        comes back in front, often before the listener is there again, and
        a page that could not load, or whose web process iOS ended, stays
        blank (M16; the owner's white page of 1.3.5). Two misses in a row
        make the listener again too. A shown page that falls silent while a
        module's program works was ended by iOS, for the memory it took: the
        program is not started again (it would do the same), its task ends,
        and the page is loaded again. BariStore's own view, which nothing
        else loads again, is looked at with no stop seen too (issue 186: iOS
        ends the web process behind a-Shell while it runs on): a page that
        asks nothing for `lost` seconds, a-Shell being in front for the last
        three of them."""
        misses, last, asked, back, there, asked_again = 0, time.time(), time.time(), 0.0, False, 0.0
        feed_check, started, look_at, in_front = 0, time.time(), 0.0, 0.0
        while not self.stopped.wait(self.tick):
            now = time.time()
            if now >= feed_check and self.front():
                feed_check = now + 600
                threading.Thread(target=anisette.refresh, daemon=True, name="anisette-list").start()
            if now - last > self.gap:
                log("web: a-Shell was stopped for %d s" % (now - last))
                back, asked_again = now, now
                there = self.bridge.own is not None or self.asked_at > self.left_at      # the own view has no other page
                if not self.answers(timeout=0.5):
                    self.make_again()
                misses, asked = 0, time.time()
            elif now - asked >= self.every:
                if self.answers():
                    misses = 0
                else:
                    misses += 1
                    log("web: the page's address did not answer (%d)" % misses)
                    if misses >= 2:
                        self.make_again()
                        misses = 0
                asked = time.time()
            at, heard = self.app.program, max(self.asked_at, asked_again)
            if at and heard and not at.lost and self.shown_at > self.app.hidden_at and time.time() - heard >= self.silent:
                at.lost, asked_again = True, time.time()
                self.page_again()
            if at or self.quitting or now - max(heard, started) < self.lost:
                in_front = 0.0
            elif now >= look_at:
                look_at = now + 1
                if not self.bridge.active():
                    in_front = 0.0
                elif not in_front:
                    in_front = now          # a page that is there asks as it comes back: given a moment
                elif now - in_front >= self.shown:
                    asked_again, in_front = time.time(), 0.0
                    self.page_again()
            if back and time.time() - back >= self.wait_page:
                if there and self.asked_at < back:
                    self.page_again()
                back = 0.0
            last = time.time()      # after the checks: one that hung is not a stop

    def receive_link(self, link, window=""):
        """Dispatch guest icons even when the web view has stopped polling.
        Keep ordinary links and errors in the normal page flow."""
        kind = link.get("kind")
        if kind not in ("lcjit", "lcstart") or link.get("error"):
            return self.app.open_link(link, window)
        bid, = link["parts"]
        with_jit = kind == "lcjit"
        request = {"action": "jit" if with_jit else "openlc", "bundle_id": bid,
                   "name": bid, "lc": True}
        log("links: starting %s for %s" % (kind, bid))
        result = action(self.app, request, self)
        if not result["ok"]:
            self.app.open_link({"kind": "", "parts": [], "error": result["message"]}, window)

    def take_link(self, link, window):
        """A link's command found this store running: "there" when the page
        shows it (another window: an iPad's, in front, the link's own window
        closed, S29), "here" when the command's window is to show the page
        with it (no other window shows it)."""
        if link.get("kind") in ("lcjit", "lcstart"):
            self.receive_link(link)
            return "there"
        others = [w for w in self.bridge.windows() if w != window] if window else []
        if window and not others and not self.bridge.window_shows(window):
            self.app.open_link(link, window)
            return "here"
        self.app.open_link(link)
        if others:
            # Once the command has its answer and ended: a window is not closed under a running command.
            threading.Timer(0.6, self.bridge.to_window, args=(others[0], window)).start()
        return "there"

    def page_again(self):
        """The page loaded again where it was: by the bridge in its own web
        view (no history entry), else by a-Shell's internalbrowser, as 1.4.4
        did. With the bridge, only when a-Shell shows it (not its terminal)."""
        if self.bridge.on:
            if self.bridge.shown():
                log("web: the page asks for nothing: loading it again")
                self.bridge.reload()
            return
        log("web: the page asks for nothing: opening it again")
        ashell.show_page(self.url())

    def end_page(self):
        """Ends the page's web process and loads the page again: a module's program that does not stop runs in it."""
        ended = time.time()
        if self.stopped.is_set() or not self.bridge.end_page():
            return
        while time.time() - ended < self.shown + 2:
            if self.stopped.wait(0.25) or self.asked_at > ended:
                return
        self.page_again()

    left_looks, left_look = 4, 0.5      # quit_if_left: looks at the page, seconds apart

    def quit_if_left(self, at):
        """The exit screen went hidden at `at`: BariStore quits if a-Shell's
        terminal took its place (a-Shell's swipe at the edge of the page's
        first entry, owner after alpha.1), not if the page loaded again (a
        reload asks for the state while it is shown) or a-Shell went away
        (its window keeps the web view). The hidden page goes on polling
        (`&hidden`), so only a request made while it is shown counts, and
        the bridge: SwiftUI takes a moment to swap the views, so it looks
        for about 2 s and quits once the web view is out of its window twice
        running. Without the bridge BariStore runs on (it cannot tell)."""
        if not self.bridge.on:
            return
        away = 0
        for look in range(self.left_looks):
            time.sleep(self.left_look)
            if self.shown_at > at:
                log("page: the exit screen asked while shown: BariStore stays")
                return
            there = self.bridge.shown()
            if there is None:
                log("page: the exit screen left, and the bridge cannot tell where: BariStore stays")
                return
            away = 0 if there else away + 1
            if away >= 2:
                log("page: the terminal came in front of the exit screen: BariStore quits")
                return quit_soon(self, self.app)
        log("page: the exit screen is still in a window (a-Shell went away?): BariStore stays")

    def make_again(self):
        with self.guard:
            if self.stopped.is_set():
                return
            log("web: making the page's listener again")
            try:
                self.server.shutdown()
                self.server.server_close()
            except OSError:
                pass
            for _ in range(20):
                try:
                    self.start()
                    return
                except OSError:
                    if self.stopped.wait(0.5):
                        return


def bridge_follows(web):
    """The theme the page saved, in BariStore's own view."""
    try:
        web.bridge.look(state.settings()["theme"])
    except Exception as e:
        log("page: the bridge could not follow the settings (%r)" % e)


def quit_soon(web, app):
    """The exit screen (S2-S4): once the page has its answer, a task that
    runs is cancelled, a-Shell's bar comes back and its terminal comes in
    front (the bridge)."""
    if web.quitting:
        return
    web.quitting = True

    def bye():
        try:
            time.sleep(0.3)
            app.cancel_task(wait=5)
            web.bridge.stop(to_terminal=True)
        except Exception as e:
            log("page: leaving for the terminal failed (%r)" % e)
        finally:
            web.quit()      # whatever went wrong, the command must end
    threading.Thread(target=bye, daemon=True, name="quit").start()


def _s(r, k):
    v = r.get(k)
    return v if isinstance(v, str) else ""


def _int(r, k):
    v = r.get(k)
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def _reuse(app, r):
    """The install sheet's App ID choice: one picked from the list, or a
    custom one typed (checked, the team appended)."""
    custom = _s(r, "custom_id")
    typed = bool(custom.strip())
    pick = app.custom_app_id(custom, _s(r, "signer")) if typed else (_s(r, "reuse_id") or None)
    return install.Reuse(pick, r.get("reuse_extensions") is True, typed)


def _options(r):
    return install.Options(r.get("remove_extensions") is True, r.get("increased_memory") is True, _s(r, "icon"),
                           main_profile=r.get("main_profile") is True, keep_id=r.get("keep_id") is True, rename=_s(r, "rename"),
                           watch_app=r.get("watch_app") is True, libraries=r.get("libraries"))


# The actions the log has no use for: those that read, poll or follow the page, and those that start a task, whose
# "task: start" line says it.
QUIET = frozenset((
    "answer", "check", "cache_size", "log", "checks", "front", "fit", "history", "bridge_bar", "window_shows", "app_ids",
    "ipa_info", "check_self_update", "check_updates", "lc_apps", "certificates", "kept_certificates",
    "catalog_refresh", "copy", "dismiss", "wait_check", "link_done", "link_send", "open_link", "open_shortcuts", "clashmi_profile",
    "pair", "import_pairing", "login", "reauthenticate", "sources_import", "install", "install_local", "ipa_fetch", "lc_install", "lc_install_local",
    "sign_again", "refresh", "refresh_all", "refresh_module", "delete", "jit", "add_home", "update_app", "update_all", "update", "place_pairing",
    "revoke_certificate", "export_certificate", "import_certificate", "lc_certificate"))
BUSY = "BariStore is busy with another task: try again once it ends."


def device_action(app, op, r, started):
    """What My Apps does with a module's other devices (devices.py)."""
    from . import devices
    mid, ident, name = _s(r, "id"), _s(r, "device"), _s(r, "name")
    on = lambda job: (lambda a: job(a, devices.find(mid, ident)))
    if op == "device_pair":
        kind = _s(r, "kind")
        return started("Pairing", lambda a: devices.pair(a, mid, kind), renew=False)
    if op == "device_refresh":
        bid = _s(r, "bundle_id")
        return started("Refreshing %s" % name, on(lambda a, d: devices.refresh(a, d, bid)))
    if op == "device_remove":
        bid = _s(r, "bundle_id")
        return started("Deleting %s" % name, on(lambda a, d: devices.remove(a, d, bid)), renew=False)
    if op == "device_forget":
        if app.busy():
            return {"ok": False, "message": BUSY}
        app.hide_names()
        return {"ok": True, "message": devices.forget(mid, ident)}
    opts, signer, review = _options(r), _s(r, "signer"), r if r.get("processors") else None
    if r.get("path"):
        path, url = _s(r, "path"), _s(r, "url")

        def job(a, d):
            a._received(path)
            return devices.install_file(a, d, path, opts, signer, review, url)
    else:
        key, index, expected = _s(r, "key"), _int(r, "version"), _s(r, "offer")

        def job(a, d):
            return devices.install_version(a, d, key, index, expected, opts, signer, review)
    return started("Installing %s" % name, on(job))


def action(app, r, web):
    from . import doctor
    from .app import TaskError, said
    name = _s(r, "action")
    ok = lambda message="": {"ok": True, "message": message}
    if name not in QUIET and name != "modules":
        log("page: %s" % name)

    def started(title, job, retry=True, renew=True):
        # retry: True (this request again), False, or the request to send instead.
        if not app.spawn(title, r if retry is True else retry or None, job, renew):
            return {"ok": False, "message": BUSY}
        return ok("started")

    try:
        if name == "modules":
            from . import modules
            op = r.get("op")
            if op == "handoff":
                return started("Sending", lambda a: modules.destination(a, r), retry=False, renew=False)
            if op == "transfer":
                return started("Sending", lambda a: modules.transfer(a, r), retry=False, renew=False)
            if op == "command":
                mid, command = _s(r, "id"), _s(r, "command")
                return started("Running %s" % _s(r, "name"), lambda a: modules.command(a, mid, command))
            if op == "app_action":
                from . import buttons
                args = [_s(r, k) for k in ("id", "button", "bundle_id", "device")]
                return started("Running %s" % _s(r, "name"), lambda a: buttons.run(a, *args))
            if op in ("device_pair", "device_refresh", "device_remove", "device_forget", "device_install"):
                return device_action(app, op, r, started)
            if app.busy() and op in ("commit", "remove", "setting", "preference", "disconnect", "master", "toggle", "update_all"):
                return {"ok": False, "message": BUSY}
            return {"ok": True, **app.modules.request(app, r)}
        if name == "check":
            from .pairing import flow
            if flow.load_record() is None:
                app.check_route()
            else:
                app.device(wait=False)
                # What is on the device (whether LiveContainer is, for one).
                try:
                    app.load_device_apps()
                except Exception:
                    pass
            return ok("connected")
        if name == "pair":
            return started("Pairing", lambda a: a.pair())
        if name == "import_pairing":
            try:
                data = base64.b64decode(_s(r, "data"), validate=True)
            except ValueError:
                return {"ok": False, "message": "The file was not received whole."}
            # No retry: the file is not kept with the task's request.
            return started("Pairing", lambda a: a.import_pairing(data), retry=False, renew=False)
        if name == "sidestore":
            app.ask_sidestore(_s(r, "what"))
            return ok()
        if name == "reauthenticate":
            return started("Signing in", lambda a: a.reauthenticate(), retry={"action": name}, renew=False)
        if name == "login":
            email, password = _s(r, "email"), _s(r, "password")
            if not email or not password:
                return {"ok": False, "message": "Enter your Apple ID email and password"}
            if r.get("add") is True:
                return started("Signing in", lambda a: a.add_account(email, password), retry=False, renew=False)
            return started("Signing in", lambda a: a.login(email, password), retry=False, renew=False)
        if name == "account_use":
            if app.busy():
                return {"ok": False, "message": BUSY}
            app.use_account(_s(r, "id"))
            return ok()
        if name == "enterprise":
            try:
                return ok(app.use_enterprise(_s(r, "p12"), _s(r, "password"), _s(r, "profile")))
            except TaskError as e:
                return {"ok": False, "message": str(e)}
        if name == "certificate_file":
            try:
                app.certificate_file(_s(r, "kind"), _s(r, "data"))
                return ok("checked")
            except TaskError as e:
                return {"ok": False, "message": str(e)}
        if name == "extension_profile":
            try:
                return ok(app.extension_profile(_s(r, "serial"), _s(r, "profile"), _s(r, "remove"), r.get("tv") is True))
            except TaskError as e:
                return {"ok": False, "message": str(e)}
        if name == "enterprise_stop":
            app.stop_enterprise(_s(r, "serial"))
            return ok("stopped")
        if name == "sign_out":
            if app.busy():
                return {"ok": False, "message": BUSY}
            app.sign_out(_s(r, "id") if "id" in r else None)
            return ok("signed out")
        if name == "answer":
            value = r.get("value")
            app.answer(_int(r, "id"), value if isinstance(value, str) else None)
            return ok()
        if name == "cancel":
            app.cancel_task()
            return ok("cancelling")
        if name == "wait_check":
            app.wait_check()
            return ok()
        if name == "dismiss":
            app.dismiss_task()
            return ok()
        if name == "catalog_refresh":
            app.refresh_catalog()
            return ok()
        if name == "link":
            # `baristore open …` found this store running (links.py, main.open_link).
            return ok(web.take_link(dict(links.again(r.get("link")), unasked=r.get("unasked") is True), _s(r, "window")))
        if name == "link_add":
            return app.link_add(_int(r, "id"), _s(r, "app"))
        if name == "link_send":
            return started(*app.link_send(_int(r, "id")), retry=False)
        if name == "link_done":
            app.link_done(_int(r, "id"))
            return ok()
        if name == "source_add":
            # Read first: one that does not answer, or is no AltSource, is not added (M2, E9).
            return ok(app.add_source(_s(r, "url")))
        if name == "source_remove":
            app.remove_source(_s(r, "url"))
            return ok("removed")
        if name == "source_off":
            app.source_off(_s(r, "url"), r.get("off") is True)
            return ok()
        if name == "sources_order":
            urls = r.get("urls")
            app.order_sources([u for u in urls if isinstance(u, str)] if isinstance(urls, list) else [])
            return ok()
        if name == "sources_import":
            urls = r.get("urls")
            urls = [u for u in urls if isinstance(u, str)] if isinstance(urls, list) else []
            return started("Adding sources", lambda a: a.import_sources(urls), retry=False, renew=False)
        reviewed = {"review": r} if r.get("processors") else {}
        if name in ("install", "install_local"):
            chosen, extra = _options(r), reviewed
            if _s(r, "signer") not in ("", "apple") and chosen.increased_memory:
                from . import enterprise
                ent = enterprise.load(_s(r, "signer"))
                if not ent or ent.entitlements.get(install.INCREASED_MEMORY) is not True:
                    raise ValueError("This profile does not allow Increased Memory Limit.")
        if name == "install":
            key, index, reuse, opts, signer = _s(r, "key"), _int(r, "version"), _reuse(app, r), chosen, \
                _s(r, "signer")
            return started("Installing %s" % _s(r, "name"), lambda a: a.install_version(key, index, opts, reuse, signer, _s(r, "offer"), **extra))
        if name == "install_local":
            path, reuse, opts, signer, url = _s(r, "path"), _reuse(app, r), chosen, _s(r, "signer"), _s(r, "url")
            return started("Installing %s" % _s(r, "name"), lambda a: a.install_local(path, opts, reuse, signer, url, **extra))
        if name == "ipa_fetch":
            try:
                url = links.url(_s(r, "url"))
            except links.LinkError as e:
                return {"ok": False, "message": str(e)}
            return started("Downloading the IPA", lambda a: a.fetch_ipa(url), renew=False)
        if name == "lc_install":
            key, index = _s(r, "key"), _int(r, "version")
            return started("%s to LiveContainer" % _s(r, "name"), lambda a: a.lc_install(key, index, _s(r, "offer"), **reviewed))
        if name == "lc_install_local":
            path = _s(r, "path")
            return started("%s to LiveContainer" % _s(r, "name"), lambda a: a.lc_install_local(path, **reviewed))
        if name == "app_options":
            bid, title = _s(r, "bundle_id"), _s(r, "name")
            icon = r.get("icon") if isinstance(r.get("icon"), str) else None
            if app.busy():
                return {"ok": False, "message": BUSY}
            if app.set_app_options(bid, r.get("increased_memory") is True, icon):
                return started("Signing %s again" % title, lambda a: a.sign_again(bid),
                               {"action": "sign_again", "bundle_id": bid, "name": title})
            return ok("Saved: %s gets it with its next update." % title)
        if name == "sign_again":
            bid = _s(r, "bundle_id")
            return started("Signing %s again" % _s(r, "name"), lambda a: a.sign_again(bid))
        if name == "save_records":
            return started("Saving", lambda a: a.save_records(), renew=False)
        if name == "clear_offline":
            return ok(app.clear_offline())
        if name == "clear_cache":
            return ok(app.clear_cache())
        if name == "clear_ipas":
            return ok(app.clear_ipas())
        if name == "cache_size":
            cache, ipas = app.cache_sizes()
            from .app import dir_size
            return {"ok": True, "cache": cache, "ipas": ipas, "offline": dir_size(state.path("sources"))}
        if name == "refresh":
            bid = _s(r, "bundle_id")
            return started("Refreshing %s" % _s(r, "name"), lambda a: a.refresh_app(bid))
        if name == "refresh_module":
            from . import devices
            return started("Refreshing all apps", lambda a: devices.refresh_all(a, _s(r, "id")))
        if name == "refresh_all":
            return started("Refreshing all apps", lambda a: a.refresh_all())
        if name == "delete":
            bid = _s(r, "bundle_id")
            return started("Deleting %s" % _s(r, "name"), lambda a: a.delete_app(bid))
        if name == "openlc":
            bid = _s(r, "bundle_id")
            return started("Starting %s" % bid, lambda a: a.enable_jit_lc(bid, with_jit=False))
        if name == "jit":
            bid, script = _s(r, "bundle_id"), _s(r, "script") or None
            if r.get("lc") is True:
                return started("JIT for %s" % _s(r, "name"), lambda a: a.enable_jit_lc(bid, script))
            return started("JIT for %s" % _s(r, "name"), lambda a: a.enable_jit(bid, script))
        if name == "add_home":
            # BariStore's own icon or an app's, as a profile Safari installs (home.py): the page names the app, the
            # store checks it and makes everything itself.
            try:
                target = app.home_target(_s(r, "app"))
            except TaskError as e:
                return {"ok": False, "message": str(e)}
            return started("Adding %s to the Home Screen" % target.label,
                           lambda a: a.add_home(target, web.bridge.keep_running))
        if name == "lc_apps":
            try:
                app.load_lc_apps()
            except Exception as e:
                return {"ok": False, "message": str(e)}
            return ok()
        if name in ("lc_link_add", "lc_link_remove", "lc_link_open", "lc_open"):
            from . import lcapps
            if name == "lc_link_add":
                lcapps.add_bookmark(_s(r, "url"), _s(r, "label"))
                return ok()
            if name == "lc_link_remove":
                lcapps.remove_bookmark(_s(r, "id"))
                return ok()
            url = (lcapps.bookmark_url(_s(r, "id")) if name == "lc_link_open" else
                   "livecontainer://livecontainer-launch?bundle-name=" + urllib.parse.quote(_s(r, "folder"), safe=""))
            if app.open_app(url):
                return ok("opened")
            return {"ok": False, "message": "LiveContainer did not open. Is it installed and trusted (Settings › General › "
                                            "VPN & Device Management)?"}
        if name == "script_add":
            from .device import jsjit
            try:
                return {"ok": True, "id": jsjit.add(_s(r, "name"), _s(r, "text"))}
            except (ValueError, OSError) as e:
                return {"ok": False, "message": str(e)}
        if name == "script_remove":
            from .device import jsjit
            sid = _s(r, "id")
            jsjit.remove(sid)
            m = state.settings()["jit_scripts"]
            state.save_settings({"jit_scripts": {k: v for k, v in m.items() if v != sid}})
            return ok("removed")
        if name == "app_ids":
            app.load_app_ids()
            return ok()
        if name == "whats_new_seen":
            from . import update
            update.saw()
            with app.lock:
                app.i["whats_new"] = None
            return ok()
        if name == "changes":
            from . import update
            return {"ok": True, "list": update.next_changes() if r.get("next") is True else update.changes()}
        if name == "check_self_update":
            app.check_self_update()
            return ok()
        if name == "check_updates":
            app.check_updates()
            return ok()
        if name == "ipa_info":
            return {"ok": True, "info": app.ipa_info(_s(r, "key"), _int(r, "version"), _s(r, "offer"))}
        if name == "set_channel":
            return ok(app.set_channel(_s(r, "bundle_id"), _s(r, "channel")))
        if name == "proxy":
            return ok(app.set_proxy(_s(r, "kind"), _s(r, "server"), _s(r, "user"), _s(r, "password")))
        if name == "proxy_on":
            return ok(app.turn_proxy(r.get("on") is True, r.get("forget") is True))
        if name == "endpoint":
            return ok(app.set_endpoint(_s(r, "address")))
        if name == "anisette":
            return ok(app.set_anisette(_s(r, "url")))
        if name == "anisette_add":
            return ok(app.add_anisette(_s(r, "url")))
        if name == "anisette_remove":
            app.remove_anisette(_s(r, "url"))
            return ok("removed")
        if name == "update_app":
            bid = _s(r, "bundle_id")
            return started("Updating %s" % _s(r, "name"), lambda a: a.update_app(bid, _s(r, "offer")))
        if name == "update_all":
            return started("Updating apps", lambda a: a.update_all(r.get("offers") or {}))
        if name == "update":
            return started("Updating BariStore", lambda a: a.update())
        if name == "place_pairing":
            bid = _s(r, "bundle_id")
            return started("Pairing file", lambda a: a.place_pairing(bid))
        if name == "export_pairing":
            return {"ok": True, "file": app.export_pairing()}
        if name == "save_export":
            return ok(app.save_export(_s(r, "name"), _s(r, "base64")))
        if name == "certificates":
            return {"ok": True, "list": app.certificates()}
        if name == "kept_certificates":
            return {"ok": True, **app.kept_certificates()}
        if name == "revoke_certificate":
            serial = _s(r, "serial")
            return started("Revoking a certificate", lambda a: a.revoke_certificate(serial))
        if name == "export_certificate":
            bscert = r.get("bscert") is True

            def export(a):
                f = a.export_certificate(bscert)
                a.offer_next({"label": "Share the file", "share": f})
                return "%s is ready. Its password:" % f["name"]
            return started("Exporting the certificate", export)
        if name == "import_certificate":
            data, password = _s(r, "base64"), _s(r, "password")
            return started("Importing a certificate", lambda a: a.import_certificate(data, password), retry=False)
        if name == "lc_certificate":
            return started("Certificate for LiveContainer", lambda a: a.lc_certificate())
        if name == "open_with_ashell":
            app.open_with_ashell(r.get("on") is True)
            return ok()
        if name == "settings":
            patch = r.get("settings") if isinstance(r.get("settings"), dict) else {}
            state.save_settings({k: v for k, v in patch.items() if k != "endpoint" and not k.startswith("proxy")})    # tried first
            if "theme" in patch:
                # BariStore's own view follows, from a thread of its own: the page has its answer first.
                threading.Thread(target=bridge_follows, args=(web,), daemon=True, name="bridge-setting").start()
            return ok("saved")
        if name in ("report_preview", "report"):
            photos = r.get("photos") if type(r.get("photos")) is int and 0 <= r["photos"] <= PHOTOS else 0
            args = ("bug" if _s(r, "kind") == "bug" else "idea", _s(r, "title"), _s(r, "text"), r.get("logs") is True, photos)
            if name == "report_preview":
                prepared = doctor.issue(app, *args, preview=True)
                token = os.urandom(16).hex()
                app.report_draft = (token, args, prepared)
                return {"ok": True, "preview": prepared[1], "token": token}
            prepared = None
            if "token" in r:
                draft = getattr(app, "report_draft", None)
                if not draft or draft[:2] != (_s(r, "token"), args):
                    return {"ok": False, "message": "Try again"}
                prepared = draft[2]
                app.report_draft = None
            opened, message, copied = app.report(*args, prepared=prepared)
            return {"ok": True, "opened": opened, "message": message, "copied": copied}
        if name == "log":
            return ok(doctor.report(app, False))
        if name == "checks":
            return ok(doctor.report(app, True))
        if name == "reset":
            app.reset()
            return ok("reset")
        if name == "copy":
            from . import ashell
            return ok("Copied." if ashell.copy(_s(r, "text")) else "")
        if name == "open_shortcuts":
            return ok("opened" if app.open_app("shortcuts://") else "")
        if name == "clashmi_profile":
            # Clash Mi's own link for a profile (its SchemeHandler's install-config): it opens its Add Profile with ours.
            link = "clashmi://install-config?" + urllib.parse.urlencode({"url": LOOPBACK_PROFILE, "name": "BariStore"})
            return ok("opened" if app.open_app(link) else "")
        if name == "open_link":
            # A source's news or an app's page, in Safari: a link in a-Shell's
            # web view would replace the store's page.
            url = _s(r, "url")
            if not re.fullmatch(r"https?://[^\s]+", url):
                raise ValueError("not a web address")
            return ok("opened" if app.open_app(url) else "")
        if name == "front":
            # The page came in front (it loaded, or a-Shell came back): a window that shows it now.
            web.bridge.start(web.url())
            app.refresh_old_catalog()
            return ok()
        if name == "fit":
            return ok("fitted" if web.bridge.fit(r.get("typing") is True) else "")
        if name == "window_shows":
            # A `baristore` run in another window: does that window show the page already (M8)?
            # With an own view, never a-Shell's browser: another window's (an iPad's) is brought in front and
            # this one closed.
            window, own = _s(r, "window"), web.bridge.own
            if own is None:
                return ok("yes" if web.bridge.window_shows(window, web.url()) else "")
            if window and not web.bridge.own_shows(window):
                threading.Timer(0.6, web.bridge.to_window, args=(own.window, window)).start()
                return ok("other")
            return ok("own")
        if name == "bridge_bar":
            # The page's size changed: SwiftUI may have shown the navigator bar again.
            return ok("hidden" if web.bridge.hide_nav() else "")
        if name == "history":
            # The page came anew: a-Shell's history entries before it go (its swipe at the edge of the first, the
            # exit screen's, then goes to the terminal).
            web.bridge.start(web.url())
            # Whether the bridge holds the page tells the page whether the edges are its own, before its first state.
            cleared = web.bridge.clear_history()
            return {"ok": True, "message": "cleared" if cleared else "", "bridge": web.bridge.state()}
        if name == "quit":
            quit_soon(web, app)
            return ok("bye")
        return {"ok": False, "message": "unknown action %s" % name}
    except Exception as e:
        if not isinstance(e, (TaskError, ValueError, RuntimeError, OSError, session_mod.Searching)):
            log("page: %s failed: %r" % (name, e))
        failed = {"ok": False, "message": said(e)}
        if isinstance(e, (gsa.SessionEnded, portal.SessionEnded)):
            failed["signin"] = True     # the page offers Sign in again with it
        return failed
