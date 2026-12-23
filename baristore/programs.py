"""A module's program at work in a task: it runs on the page, in a worker of its own with nothing but its memory, and
reaches BariStore through one door, `call`, a numbered request at a time (docs/modules/runtime.md). The task answers each on
its own thread, so Cancel, questions and the task's square work as for BariStore's own steps, and nothing else runs
beside it. The page loaded again (a-Shell does that each time it comes in front) starts the program anew, from the
state it began with; the old worker's requests are refused. What was asked of the user or done on a device before that
(ONCE) is not asked or done again: the program gets the answers it had, in their order, as long as it asks the same."""

import json
import os
import queue
import threading
import time

from . import package
from .log import line as log

CALL = 8 << 20          # the most bytes one request brings
ANSWER_WAIT = 20        # a request waits this long for its answer, then the page asks again ("wait")
QUIET = 60              # a program that asks nothing for this long has stopped
ONCE = ("ask", "devices", "device_refresh", "device_remove", "device_install",
        "documents", "document_read", "document_write", "document_remove")
GAP = 3                 # a look this late: iOS stopped a-Shell meanwhile, and the page starts it again


class Stopped(RuntimeError):
    """The module's program ended without its work: the task ends, nothing was changed."""


class Call:
    def __init__(self, request, data):
        self.request, self.data = request, data
        self.done, self.answer, self.error = threading.Event(), b"", None


class Run:
    def __init__(self, program, given):
        self.token = os.urandom(16).hex()
        self.program, self.given = program, given
        self.calls = queue.Queue()
        self.worker = None      # the worker that started last: the only one answered
        self.open = None        # its request still being answered
        self.closed = False
        self.lock = threading.Lock()

    def ask(self, worker, request, data):
        """A request from the page (the web server's thread): (True, its answer), (False, why not), or None when it
        is still being answered and is to be waited for."""
        with self.lock:
            if self.closed or worker != self.worker and request.get("op") != "start":
                return False, "Module stopped."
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
            return False, "Module stopped."
        if not call.done.wait(ANSWER_WAIT):
            return None
        return (False, call.error) if call.error is not None else (True, call.answer)

    def close(self):
        with self.lock:
            self.closed = True
            while not self.calls.empty():
                self.reply(self.calls.get()[1], error="Module stopped.")

    @staticmethod
    def reply(call, answer=b"", error=None):
        call.answer = answer if isinstance(answer, bytes) else json.dumps(answer, ensure_ascii=False).encode()
        call.error = error
        call.done.set()


def run(app, name, program, given, ops, begin=lambda: None):
    """Runs `program` (base64) with `given` for the module `name`; what it returned. `ops`: {request: function of
    (its JSON, its bytes)}; what they raise as package.PackageError (or ValueError) goes to the program, which may go
    on, anything else ends the task. `begin()`: puts back the state the program starts from."""
    at = Run(program, given)
    with app.lock:
        app.program = at
        app.i["program"] = at.token
    unfinished = "Nothing was changed." if given["event"] == "process" else ""
    done, turn, refused, detail = [], 0, "", ""      # ONCE's requests with their answers, and how many of them this worker has had
    try:
        started, last = False, time.monotonic()
        end = last + QUIET
        while True:
            app.check_cancel()
            try:
                worker, call = at.calls.get(timeout=0.25)
            except queue.Empty:
                now = time.monotonic()
                if now - last > GAP:
                    end = now + QUIET
                last = now
                if now > end:
                    log("modules: %s: its program %s" % (name, "asked nothing for %d s" % QUIET if started else
                                                       "did not start: no page to run it"))
                    raise Stopped(("%s stopped. %s" % (name, unfinished)).strip() if started else
                                  "Open BariStore's page, then try again.")
                continue
            op = call.request.get("op")
            try:
                if worker != at.worker:
                    raise ValueError("Module stopped.")
                if op == "start":
                    begin()
                    started, turn = True, 0
                    answer = {"program": program, "input": given}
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
                    asked = {k: v for k, v in call.request.items() if k not in ("token", "worker", "n")}
                    if done[turn:turn + 1] and done[turn][0] == asked:
                        answer, error = done[turn][1:]
                    else:
                        answer = error = None
                        try:
                            answer = ops[op](call.request, call.data)
                        except (ValueError, TypeError, KeyError) as e:
                            error = e
                        done[turn:] = [(asked, answer, error)]
                    turn += 1
                    if error:
                        raise error
                elif op in ops:
                    answer = ops[op](call.request, call.data)
                else:
                    raise package.PackageError("Unknown request.")
            except (ValueError, TypeError, KeyError) as e:
                why = (str(e) if isinstance(e, ValueError) else "") or "Bad request."
                refused, detail = ("", why) if isinstance(e, package.PackageError) or why == "Bad request." else (why, "")
                at.reply(call, error=why)
            except BaseException as e:
                at.reply(call, error=str(e) or "Module stopped.")
                raise
            else:
                refused = detail = ""
                at.reply(call, answer)
            last = time.monotonic()
            end = last + QUIET
    finally:
        at.close()
        with app.lock:
            app.program = app.i["program"] = None


def text(value, size):
    if not isinstance(value, str) or not 0 < len(value.strip()) <= size or not value.replace("\n", "").isprintable():
        raise package.PackageError("Bad text.")
    return value.strip()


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
        if not isinstance(options, list) or not 1 <= len(options) <= 12:
            raise package.PackageError("Bad options.")
        options = [text(o, 80) for o in options]
        if len(set(options)) != len(options):
            raise package.PackageError("Bad options.")
        picked = app.ask("choice", name, text(r.get("text"), 600), options + ["Cancel"])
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
            data = assets(r["asset"])
            return data[number(r.get("at")):][:min(length, package.PIECE)]
        return pack.read(r.get("path"), number(r.get("at")), length)

    def write(r, data):
        if "asset" in r:
            data = assets(r["asset"])
        elif len(data) > package.PIECE:
            raise package.PackageError("Write it in pieces of 4 MB.")
        pack.write(who, r.get("path"), data, number(r.get("at")), "at" not in r)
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
