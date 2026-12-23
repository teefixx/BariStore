"""JIT scripts the user imports (.js, Options › JIT scripts), run as
StikDebug runs them (RunJSView.swift and JSDebugSupport.swift, read
2026-12-09): in JavaScriptCore, the system's (its C API through ctypes;
libjavascriptcoregtk on Linux, for the tests), with StikDebug's functions:

    get_pid()                        the app's process id
    send_command(packet)             a packet to debugserver; its reply
    prepare_memory_region(at, size)  a region made usable for JIT; "OK"
    log(text)                        a line in BariStore's log
    hasTXM()                         whether the device has TXM
    resume_app()                     "OK" (the app is in front already)
    take_screenshot(name)            not here: says so

The script attaches itself (`vAttach;<pid>`), as StikDebug's do, and lets
go itself. A script that runs on after the app ended, or after the
debugger's connection went, is stopped. Where JavaScriptCore cannot call
back into Python, BariStore serves the app with universal.js instead
(device/jit.py)."""

import ctypes
import os
import re
import threading

from .. import state
from ..log import line as log
from . import jit

LIBRARIES = ("/System/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore", "libjavascriptcoregtk-4.1.so.0")
P = ctypes.c_void_p
CALLBACK = ctypes.CFUNCTYPE(P, P, P, P, ctypes.c_size_t, ctypes.POINTER(P), ctypes.POINTER(P))
TERMINATE = ctypes.CFUNCTYPE(ctypes.c_bool, P, P)
RESUMING = ("c", "C", "s", "S", "vCont")     # commands that wait for the app's next stop
MOST_LINES = 300                            # a script's log lines kept per run
MAX_BYTES = 512 << 10                       # an imported script at most
PREFIX = "js:"

_lib = None
_usable = None
_lock = threading.Lock()


class Unusable(Exception):
    pass


def _load():
    global _lib
    if _lib is not None:
        return _lib
    for path in LIBRARIES:
        try:
            lib = ctypes.CDLL(path)
            break
        except OSError:
            continue
    else:
        raise Unusable("JavaScriptCore is not here")
    for name, restype, argtypes in (
            ("JSGlobalContextCreate", P, [P]),
            ("JSGlobalContextRelease", None, [P]),
            ("JSContextGetGlobalObject", P, [P]),
            ("JSContextGetGroup", P, [P]),
            ("JSStringCreateWithUTF8CString", P, [ctypes.c_char_p]),
            ("JSStringRelease", None, [P]),
            ("JSStringGetMaximumUTF8CStringSize", ctypes.c_size_t, [P]),
            ("JSStringGetUTF8CString", ctypes.c_size_t, [P, ctypes.c_char_p, ctypes.c_size_t]),
            ("JSObjectMakeFunctionWithCallback", P, [P, P, CALLBACK]),
            ("JSObjectSetProperty", None, [P, P, P, P, ctypes.c_uint, ctypes.POINTER(P)]),
            ("JSEvaluateScript", P, [P, P, P, P, ctypes.c_int, ctypes.POINTER(P)]),
            ("JSValueToStringCopy", P, [P, P, ctypes.POINTER(P)]),
            ("JSValueMakeString", P, [P, P]),
            ("JSValueMakeNumber", P, [P, ctypes.c_double]),
            ("JSValueMakeBoolean", P, [P, ctypes.c_bool]),
            ("JSValueMakeUndefined", P, [P])):
        f = getattr(lib, name)
        f.restype, f.argtypes = restype, argtypes
    try:
        # JavaScriptCore's own (JSContextRefPrivate.h), exported on iOS and in WebKitGTK: a script stopped.
        lib.JSContextGroupSetExecutionTimeLimit.argtypes = [P, ctypes.c_double, TERMINATE, P]
    except AttributeError:
        pass
    _lib = lib
    return lib


class Context:
    """One JavaScriptCore context with Python functions in it."""

    def __init__(self, lib):
        self.lib, self.keep = lib, []
        self.ctx = lib.JSGlobalContextCreate(None)
        if not self.ctx:
            raise Unusable("no JavaScriptCore context")
        self.glob = lib.JSContextGetGlobalObject(self.ctx)

    def close(self):
        self.lib.JSGlobalContextRelease(self.ctx)

    def _string(self, text):
        return self.lib.JSStringCreateWithUTF8CString(text.encode("utf-8", "replace").replace(b"\0", b""))

    def text(self, value):
        """A JavaScript value as text (a BigInt as its digits)."""
        exc = P()
        s = self.lib.JSValueToStringCopy(self.ctx, value, ctypes.byref(exc))
        if not s:
            return ""
        try:
            size = self.lib.JSStringGetMaximumUTF8CStringSize(s)
            buf = ctypes.create_string_buffer(size)
            self.lib.JSStringGetUTF8CString(s, buf, size)
            return buf.value.decode("utf-8", "replace")
        finally:
            self.lib.JSStringRelease(s)

    def value(self, v):
        lib = self.lib
        if isinstance(v, bool):
            return lib.JSValueMakeBoolean(self.ctx, v)
        if isinstance(v, int):
            return lib.JSValueMakeNumber(self.ctx, float(v))
        if isinstance(v, str):
            s = self._string(v)
            try:
                return lib.JSValueMakeString(self.ctx, s)
            finally:
                lib.JSStringRelease(s)
        return lib.JSValueMakeUndefined(self.ctx)

    def define(self, name, fn):
        """`name` in the script calls fn(*arguments as JavaScript values); an
        exception it raises is thrown in the script."""
        def call(ctx, function, this, count, args, exc):
            try:
                return self.value(fn(*[args[i] for i in range(count)]))
            except Exception as e:
                exc[0] = self.value(str(e) or e.__class__.__name__)
                return self.lib.JSValueMakeUndefined(ctx)
        cb = CALLBACK(call)
        self.keep.append(cb)
        s = self._string(name)
        try:
            self.lib.JSObjectSetProperty(self.ctx, self.glob, s, self.lib.JSObjectMakeFunctionWithCallback(self.ctx, s, cb),
                                         0, None)
        finally:
            self.lib.JSStringRelease(s)

    def stop_when(self, check):
        """The script is stopped at its next second of running once check()."""
        f = getattr(self.lib, "JSContextGroupSetExecutionTimeLimit", None)
        if f is None:
            return
        group = self.lib.JSContextGetGroup(self.ctx)

        def due(ctx, data):
            if check():
                return True
            f(group, 1.0, cb, None)     # the limit is asked about once: set again for the next second
            return False
        cb = TERMINATE(due)
        self.keep.append(cb)
        f(group, 1.0, cb, None)

    def run(self, source, name):
        """Evaluates `source`; the exception it ended with, as text, or None."""
        exc = P()
        s, url = self._string(source), self._string(name)
        try:
            self.lib.JSEvaluateScript(self.ctx, s, None, url, 1, ctypes.byref(exc))
        finally:
            self.lib.JSStringRelease(s)
            self.lib.JSStringRelease(url)
        return self.text(exc) if exc.value else None


def usable():
    """Whether scripts can run here: JavaScriptCore found and calling back
    into Python (tried once)."""
    global _usable
    with _lock:
        if _usable is None:
            try:
                c = Context(_load())
                try:
                    c.define("answer", lambda: "ok")
                    got = []
                    c.define("keep", lambda v: got.append(c.text(v)))
                    error = c.run("keep(answer())", "probe")
                finally:
                    c.close()
                _usable = got == ["ok"] and error is None
                if not _usable:
                    log("jit: JavaScriptCore did not call back (%s)" % (error or got))
            except Exception as e:
                log("jit: JavaScriptCore cannot run scripts here: %s" % e)
                _usable = False
        return _usable


def number(text):
    """A script's number as an int: a Number, a BigInt or a "0x…" string."""
    t = text.strip().rstrip("n")
    try:
        return int(t, 0)
    except ValueError:
        return int(float(t))


def run(gdb, pid, source, name, txm):
    """Runs the script `name` (its text `source`) on debugserver's connection
    `gdb` (no-acknowledgement mode set) for the app `pid`, until the script
    ends; "detached" or "ended"."""
    c = Context(_load())
    seen = {"lines": 0, "detached": False, "ended": False, "gone": None}

    def send_command(*args):
        if not args:
            raise ValueError("Command should not be nil.")
        if seen["gone"]:
            raise ValueError(seen["gone"])
        packet = c.text(args[0])
        if seen["ended"] and packet.startswith(RESUMING):
            seen["gone"] = "the app has ended"
            raise ValueError(seen["gone"])
        try:
            reply = gdb.command(packet, timeout=jit.FOREVER if packet.startswith(RESUMING) else 30)
        except (OSError, TimeoutError) as e:
            seen["gone"] = "debugserver's connection ended: %s" % (e or e.__class__.__name__)
            raise ValueError(seen["gone"])
        if packet == "D" and reply == "OK":
            seen["detached"] = True
        if packet.startswith(RESUMING) and reply[:1] in ("W", "X"):
            seen["ended"] = True
        return reply

    def say(*args):
        seen["lines"] += 1
        if seen["lines"] <= MOST_LINES:
            log("jit script %s: %s" % (name, c.text(args[0])[:400] if args else ""))
        elif seen["lines"] == MOST_LINES + 1:
            log("jit script %s: more lines not logged" % name)

    def prepare(*args):
        if len(args) < 2:
            raise ValueError("prepare_memory_region needs an address and a size")
        jit.prepare_region(gdb, number(c.text(args[0])), number(c.text(args[1])))
        return "OK"

    try:
        for fname, fn in (("get_pid", lambda *a: pid), ("send_command", send_command), ("log", say),
                          ("prepare_memory_region", prepare), ("hasTXM", lambda *a: bool(txm)),
                          ("resume_app", lambda *a: "OK"),
                          ("take_screenshot", lambda *a: "take_screenshot is not supported in BariStore")):
            c.define(fname, fn)
        c.stop_when(lambda: seen["gone"] is not None)
        error = c.run(source, name + ".js")
    finally:
        c.close()
    if error:
        log("jit script %s ended with: %s" % (name, error[:400]))
    if seen["ended"]:
        return "ended"
    if not seen["detached"] and not seen["gone"]:
        try:
            gdb.command("D")
        except (OSError, TimeoutError):
            pass
    return "detached"


# --- the imported scripts ------------------------------------------------------------------

def folder():
    return state.path("jit-scripts")


def clean_name(name):
    """A script's name from its file's: letters, digits, spaces and - _ . kept."""
    base = re.sub(r"\.js$", "", os.path.basename(name or ""), flags=re.I)
    base = re.sub(r"[^\w .-]", "", base, flags=re.UNICODE).strip(" .")[:60]
    return base or "Script"


def listed():
    """The imported scripts: [{"id", "name", "size"}], by name."""
    try:
        names = os.listdir(folder())
    except OSError:
        return []
    out = []
    for n in sorted(names, key=str.casefold):
        if n.endswith(".js"):
            try:
                size = os.path.getsize(os.path.join(folder(), n))
            except OSError:
                continue
            out.append({"id": PREFIX + n[:-3], "name": n[:-3], "size": size})
    return out


def _path(script_id):
    if not isinstance(script_id, str) or not script_id.startswith(PREFIX):
        return None
    name = script_id[len(PREFIX):]
    return os.path.join(folder(), name + ".js") if name and clean_name(name) == name else None


def source(script_id):
    """An imported script's text, or None."""
    p = _path(script_id)
    if p is None:
        return None
    try:
        with open(p, "rb") as f:
            return f.read().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def add(name, text):
    """Keeps a script (one with the same name is replaced); its id."""
    data = text.encode("utf-8")
    if not text.strip() or len(data) > MAX_BYTES:
        raise ValueError("That is not a script BariStore can keep.")
    name = clean_name(name)
    os.makedirs(folder(), exist_ok=True)
    path = os.path.join(folder(), name + ".js")
    with open(path + ".tmp", "wb") as f:
        f.write(data)
    os.replace(path + ".tmp", path)
    log("jit: script %s added (%d bytes)" % (name, len(data)))
    return PREFIX + name


def remove(script_id):
    p = _path(script_id)
    if p is not None:
        try:
            os.remove(p)
        except OSError:
            pass
