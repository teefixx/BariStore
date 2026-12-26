"""A module's program at work in a task: it runs on the page, in a worker of its own with nothing but its memory, and
reaches BariStore through one door, `call`, a numbered request at a time (docs/modules/runtime.md). The task answers each on
its own thread, so Cancel, questions and the task's square work as for BariStore's own steps, and nothing else runs
beside it. How much memory it gets is BariStore's to say, by what the device has (`fitted`), and it is there for this
one run: however the run ends (its work done, an error, Cancel, silence, the page gone), its token goes with it, the page
ends the worker as it sees that, and a worker that asks once more is told to end itself (GONE). The page loaded again (a-Shell does that each time it comes in front) starts the program anew, from the
state it began with; the old worker's requests are refused. What was asked of the user or done on a device before that
(ONCE) is not asked or done again: the program gets the answers it had, in their order, as long as it asks the same."""

import io
import json
import os
import queue
import tempfile
import threading
import time

from . import package, state
from .log import line as log

CALL = 8 << 20          # the most bytes one request brings
ANSWER_WAIT = 20        # a request waits this long for its answer, then the page asks again ("wait")
START = 60              # a page that does not start the program within this is not there
QUIET = 180             # a program that asks nothing for this long has stopped
PAGE = 1 << 16          # WebAssembly's unit of memory
ONCE = ("ask", "devices", "device_refresh", "device_remove", "device_install",
        "documents", "document_read", "document_write", "document_remove")
LET_GO = 3              # a worker whose run is over has this long to ask for something, hear so and end
GAP = 3                 # a look this late: iOS stopped a-Shell meanwhile, and the page starts it again


class Stopped(RuntimeError):
    """The module's program ended without its work: the task ends, nothing was changed."""


GONE = "Module stopped."            # its run is over


def room():
    """The most memory a program gets here: an eighth of the device's, at least 256 MiB, at most 768 MiB on an iPhone
    and 1 GiB on an iPad. iOS ends the page's whole process when it takes too much: on an iPhone from about 1.5 GB on,
    whatever memory the iPhone has, and WebKit may hold a memory twice while it grows."""
    try:
        device = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError):
        device = 0
    return min(max(device // 8, 256 << 20), (1024 if os.uname().machine.startswith("iPad") else 768) << 20)


def fitted(code, memory, most=None):
    """`code` with the most memory it may take here (`most` pages, else `room`) instead of what it declares (`memory`:
    modules.program): what it asks for past that is refused to it (memory.grow answers -1), as any program is told that
    memory ran out."""
    start, end, initial, maximum = memory
    most = most or room() // PAGE
    if initial > most:
        raise ValueError("This module needs more memory than this device has.")
    if maximum <= most:
        return code

    def number(n):
        out = bytearray()
        while n > 127:
            out.append(n & 127 | 128)
            n >>= 7
        return bytes(out) + bytes([n])
    section = b"\1\1" + number(initial) + number(most)
    return code[:start] + b"\5" + number(len(section)) + section + code[end:]


class Call:
    def __init__(self, request, data):
        self.request, self.data = request, data
        # good: answered, refused (its `answer` says why), or None: the run is over.
        self.done, self.answer, self.good = threading.Event(), b"", None


class Run:
    def __init__(self, program, given):
        self.token = os.urandom(16).hex()
        self.program, self.given = program, given
        self.calls = queue.Queue()
        self.worker = None      # the worker that started last: the only one answered
        self.open = None        # its request still being answered
        self.closed = self.lost = False
        self.ended = threading.Event()      # its worker knows that the run is over: it ended itself
        self.lock = threading.Lock()

    def ask(self, worker, request, data):
        """A request from the page (the web server's thread): (True, its answer), (False, why not), (None, GONE) when
        this worker is to end, or None when it is still being answered and is to be waited for."""
        with self.lock:
            if self.closed or worker != self.worker and request.get("op") != "start":
                if worker == self.worker:
                    self.ended.set()
                return None, GONE
            # Each request has its number: one sent again (its answer was lost on the way) is not done twice.
            if self.open and worker == self.worker and request.get("n") == self.open.request.get("n"):
                call = self.open
            elif request.get("op") == "wait":
                call = None
            else:
                call = self.open = Call(request, data)
                if request["op"] == "start":
                    self.worker = worker
                self.calls.put((worker, call))
        if call is None:
            return None, GONE
        if not call.done.wait(ANSWER_WAIT):
            return None
        if worker == self.worker and (call.good is None or call.good and request["op"] == "finish"):
            self.ended.set()
        return call.good, call.answer

    def close(self):
        with self.lock:
            self.closed = True
            while not self.calls.empty():
                self.reply(self.calls.get()[1], GONE, None)

    def let_go(self, app, name):
        """The run is over. Its worker ends itself as it hears so, at its next request. One that computes on and asks
        for nothing cannot be ended by the page either (WebKit's Worker.terminate leaves a loop in a program running):
        the page's process ends then, the program and its memory with it, and the page is loaded again."""
        try:
            if self.worker and not self.lost and not self.ended.wait(LET_GO):
                log("modules: %s: its program does not stop: ending the page's process" % name)
                app.page_stuck()
        finally:
            app.ending.pop(self.token, None)

    @staticmethod
    def reply(call, answer=b"", good=True):
        call.answer = answer if isinstance(answer, bytes) else json.dumps(answer, ensure_ascii=False).encode()
        call.good = good
        call.done.set()


class Journal:
    """ONCE's requests with their answers, for a program that starts anew. The bytes among them (an app's documents) are
    on the disk once they are more than a little."""

    def __init__(self):
        self.done, self.turn = [], 0
        self.bytes = tempfile.SpooledTemporaryFile(1 << 20, dir=state.home())

    def answer(self, asked, do):
        """The answer to `asked`: the one it had, or `do()`'s, kept."""
        at, self.turn = self.turn, self.turn + 1
        if self.done[at:at + 1] and self.done[at][0] == asked:
            _, answer, error = self.done[at]
            if isinstance(answer, tuple):
                self.bytes.seek(answer[0])
                answer = self.bytes.read(answer[1])
        else:
            answer = kept = error = None
            try:
                answer = kept = do()
            except (ValueError, TypeError, KeyError) as e:
                error = e
            if isinstance(answer, bytes):
                kept = self.bytes.seek(0, 2), len(answer)
                self.bytes.write(answer)
            self.done[at:] = [(asked, kept, error)]
        if error:
            raise error
        return answer


def run(app, name, program, given, ops, begin=lambda: None):
    """Runs `program` with `given` for the module `name`; what it returned. `ops`: {request: function of
    (its JSON, its bytes)}; what they raise as package.PackageError (or ValueError) goes to the program, which may go
    on, anything else ends the task. `begin()`: puts back the state the program starts from."""
    at = Run(program, given)
    with app.lock:
        app.program = at
        app.i["program"] = at.token
    unfinished = "Nothing was changed." if given["event"] == "process" else ""
    journal, refused, detail = Journal(), "", ""
    try:
        started, begun, again, last = False, 0.0, 0, time.monotonic()
        end = last + START
        while True:
            app.check_cancel()
            try:
                worker, call = at.calls.get(timeout=0.25)
            except queue.Empty:
                now = time.monotonic()
                if now - last > GAP:
                    end = now + (QUIET if started else START)
                last = now
                if at.lost:
                    log("modules: %s: the page went away as its program worked" % name)
                    raise Stopped(("%s stopped. This device may not have the memory it needs. %s" % (name, unfinished)).strip())
                if now > end:
                    log("modules: %s: its program %s" % (name, "asked nothing for %d s" % QUIET if started else
                                                       "did not start: no page to run it"))
                    raise Stopped(("%s stopped. %s" % (name, unfinished)).strip() if started else
                                  "Open BariStore's page, then try again.")
                continue
            op = call.request.get("op")
            try:
                if worker != at.worker:
                    at.reply(call, GONE, None)
                    continue
                if op == "start":
                    # The page loaded again with a-Shell in front all the while: iOS ended its process. Once may be
                    # chance; a program that takes too much memory does it each time.
                    again += started and app.hidden_at <= begun
                    if again > 1:
                        at.lost = True
                        at.reply(call, GONE, None)
                        continue
                    begun = time.time()
                    begin()
                    started, journal.turn = True, 0
                    # Its input's length in four bytes, the input, the program.
                    head = json.dumps(given, ensure_ascii=False).encode()
                    answer = len(head).to_bytes(4, "little") + head + program
                elif op == "finish":
                    out = call.request.get("output")
                    at.reply(call, {})
                    if not isinstance(out, dict):
                        log("modules: %s: %s" % (name, str(call.request.get("error") or "no answer")[:200]))
                        # Most stop at the first thing they are refused: then that is why. What only the module's
                        # author can put right is a cause in brackets.
                        raise Stopped(" ".join(filter(None, (
                            "%s stopped (%s)." % (name, detail.rstrip(".")) if detail else "%s stopped." % name,
                            refused or unfinished))))
                    return out
                elif op in ONCE and op in ops:
                    answer = journal.answer({k: v for k, v in call.request.items() if k not in ("token", "worker", "n")},
                                            lambda: ops[op](call.request, call.data))
                elif op in ops:
                    answer = ops[op](call.request, call.data)
                else:
                    raise package.PackageError("Unknown request.")
            except (ValueError, TypeError, KeyError) as e:
                why = (str(e) if isinstance(e, ValueError) else "") or "Bad request."
                refused, detail = ("", why) if isinstance(e, package.PackageError) or why == "Bad request." else (why, "")
                at.reply(call, why, False)
            except BaseException:
                at.reply(call, GONE, None)
                raise
            else:
                refused = detail = ""
                at.reply(call, answer)
            last = time.monotonic()
            end = last + QUIET
    finally:
        at.close()
        app.ending[at.token] = at
        threading.Thread(target=at.let_go, args=(app, name), daemon=True, name="module-end").start()
        journal.bytes.close()
        with app.lock:
            app.program = app.i["program"] = None


def text(value, size):
    """A text of the program's to show; one longer than `size` is cut."""
    value = value.strip() if isinstance(value, str) else ""
    if not value or not package.readable(value, "\n\r\t"):
        raise package.PackageError("Bad text.")
    return value if len(value) <= size else value[:size - 1] + "…"


def number(value, default=0):
    if value is None:
        return default
    if type(value) is not int or not 0 <= value < 1 << 40:
        raise package.PackageError("Bad number.")
    return value


def common(app, name):
    """What every program may ask of a task: its square (`stage`) and its user (`ask`)."""
    def stage(r, _):
        percent = r.get("percent")
        app.progress("%s: %s" % (name, text(r.get("text"), 120)),
                     None if percent is None else min(number(percent), 100))
        return {}

    def ask(r, _):
        options = r.get("options")
        if not isinstance(options, list) or not 1 <= len(options) <= 200:
            raise package.PackageError("Bad options.")
        options = [text(o, 80) for o in options]
        if len(set(options)) != len(options):
            raise package.PackageError("Bad options.")
        picked = app.ask("choice", name, text(r.get("text"), 2000), options + ["Cancel"])
        app.check_cancel()
        return {"index": options.index(picked) if picked in options else -1}
    return {"stage": stage, "ask": ask}


def editing(pack, who, assets):
    """What a program with the `ipa` access may ask: its app's files, through package.Package. How the app is signed it
    asks for once, in what it returns at its end (`changes`)."""
    where = lambda r: r.get("bundle") or ""

    def files(r, _):
        return {"files": [{"path": p, "size": n} for p, n in pack.list(r.get("path") or "")]}

    def bundles(r, _):
        return {"bundles": [{"path": d, "id": i, "executable": e} for d, i, e in pack.bundles()]}

    def read(r, _):
        length = number(r.get("length"), package.PIECE)
        if "asset" in r:
            with assets(r["asset"]) as f:
                f.seek(number(r.get("at")))
                return f.read(min(length, package.PIECE))
        return pack.read(r.get("path"), number(r.get("at")), length)

    def write(r, data):
        if len(data) > package.PIECE:
            raise package.PackageError("Write it in pieces of 4 MB.")
        with assets(r["asset"]) if "asset" in r else io.BytesIO(data) as f:
            pack.write(who, r.get("path"), f, number(r.get("at")), "at" not in r)
        return {}

    def remove(r, _):
        return {"files": pack.remove(who, r.get("path"))}

    def info(r, _):
        if "set" in r:
            return package.shown(pack.set_info(who, r["set"], where(r)))
        return package.shown(pack.info(where(r)))

    def load(r, _):
        pack.load(who, r.get("path"), where(r), r.get("weak") is True)
        return {}
    return {"files": files, "bundles": bundles, "read": read, "write": write, "remove": remove, "info": info,
            "load": load}
