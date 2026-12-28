"""The libraries (.dylib) the user adds to an app: Advanced › Add .dylib (issue 144). They are kept in libraries/ as
"<24 hex>-<file name>" and named in the app's options, so an update or a new signature adds them again.

A library goes to the app's Frameworks and the app loads it as it starts. iOS closes an app at once when a library it
loads, or one that library needs, is not there, so each one's own are looked for first: among those added with it, in
the app, in iOS. The names of the ones found in the app are changed to where they are, as tweaks name a jailbreak's
folders."""

import contextlib
import ctypes
import io
import os
import re
import struct

from . import package, state
from .install import InstallError
from .log import line as log
from .sign import codesign

LIMIT = 64 << 20
NOT_ONE, REFUSED = "%s is not a .dylib for this device.", "%s cannot be added to this app."
# The same hooking library under each of its names: a tweak takes any of them.
HOOKS = frozenset(("CydiaSubstrate", "libsubstrate.dylib", "libellekit.dylib", "ElleKit"))
# A jailbreak's, though they are named as iOS's own.
FOREIGN = HOOKS | {"libhooker.dylib", "libblackjack.dylib"}
IOS, TVOS = 2, 3


def folder():
    return state.path("libraries")


def path_of(name):
    """Where the library kept as `name` is; None for one that is not there."""
    if not re.fullmatch(r"[0-9a-f]{24}-[A-Za-z0-9._+ -]{1,100}", name):
        return None
    path = os.path.join(folder(), name)
    return path if os.path.isfile(path) else None


def shown(name):
    return name[25:]


class Library:
    """A library read: raises SignError when iOS would not load it into an app."""

    def __init__(self, name, data):
        self.name, self.data = name, data
        f, own = io.BytesIO(data), None
        for at, size in codesign.slices(f, len(data)) if codesign.is_macho(data[:16]) else ():
            f.seek(at)
            thin = codesign.Thin(codesign.read_head(f, size), size)
            cpu, kind = struct.unpack_from("<II", thin.head, 4)
            # An app is arm64: a library with arm64e code alone does not load.
            if cpu == 0x0100000C and kind & 0xFFFFFF != 2:
                own = thin
        if own is None or own.filetype != codesign.MH_DYLIB or own.encrypted() or \
                own.platform() not in (None, IOS, TVOS):
            raise codesign.SignError("not a library")
        own.code_end()      # one that is cut off, or that cannot be signed, is refused here
        self.platform, self.needs = own.platform(), own.needs()
        # Another library may know it by the name it was made with, not by its file's.
        self.names = {name, own.install_name().rsplit("/", 1)[-1]} - {""}


def save(filename, data):
    """Keeps a library the page sent; its name in libraries/."""
    name = re.sub(r"[^A-Za-z0-9._+ -]", "_", os.path.basename(filename)).strip(" .")[-100:] or "library.dylib"
    try:
        Library(name, data)
    except (codesign.SignError, struct.error) as e:
        log("libraries: %s: %s" % (name, e))
        raise ValueError(NOT_ONE % name) from None
    kept = os.urandom(12).hex() + "-" + name
    os.makedirs(folder(), exist_ok=True)
    with open(os.path.join(folder(), kept), "wb") as f:
        f.write(data)
    return kept


def in_system(path):
    """Whether iOS has the library `path`: asked of the device BariStore runs on, True where that cannot be asked."""
    if not path.startswith(("/usr/lib/", "/System/")) or path.rsplit("/", 1)[-1] in FOREIGN:
        return False
    try:
        asked = [getattr(ctypes.CDLL(None), n) for n in ("_dyld_shared_cache_contains_path", "dlopen_preflight")]
    except (AttributeError, OSError):
        return True
    for ask in asked:
        ask.restype, ask.argtypes = ctypes.c_bool, [ctypes.c_char_p]
    return any(ask(path.encode()) for ask in asked)


def _found(need, added, files):
    """Where in the app what a library `need`s is, as a library in Frameworks names it: among those `added`, else in
    the app's `files` ({lower case: path}). None: neither."""
    base = need.rsplit("/", 1)[-1]
    names = HOOKS if base in HOOKS else {base}
    for lib in added:
        if lib.names & names:
            return "@loader_path/" + lib.name
    tail = re.sub(r"^(@rpath|@loader_path|@executable_path|.*/Frameworks)/", "", need)
    tail = tail[len("Frameworks/"):] if tail.startswith("Frameworks/") else tail
    for t in [tail] + sorted(names) + ["%s.framework/%s" % (n, n) for n in sorted(names)]:
        path = files.get(("Frameworks/" + t).casefold())
        if path:
            return "@loader_path/" + path[len("Frameworks/"):]
    path = files.get(need[len("@executable_path/"):].casefold()) if need.startswith("@executable_path/") else None
    return "@executable_path/" + path if path else None


def _pointed(lib, added, files, tv):
    """The library's bytes, naming what it needs where the app has it; InstallError for what is nowhere."""
    names = {}
    for need, weak in lib.needs:
        there = _found(need, added, files)
        if there:
            names[need] = there
        elif not weak and not need.startswith("@rpath/libswift") and not (
                need.startswith(("/usr/lib/", "/System/")) if tv and need.rsplit("/", 1)[-1] not in FOREIGN
                else in_system(need)):
            log("libraries: %s needs %s" % (lib.name, need))
            raise InstallError("%s needs %s, which is not in the app. Add it too." % (lib.name, need.rsplit("/", 1)[-1]))
    f = io.BytesIO(lib.data)
    try:
        codesign.point_libraries(f, len(lib.data), names)
    except codesign.SignError:
        # No room for longer names: those that are looked for in the app's folders are found as they are.
        codesign.point_libraries(f, len(lib.data), {k: v for k, v in names.items() if not k.startswith("@")})
    return f.getvalue()


def add(ipa_path, names, out):
    """The app in `ipa_path` with the libraries kept as `names`, as a new IPA at `out`."""
    added = []
    for name in names:
        path = path_of(name)
        if path is None:
            raise InstallError("The .dylib you added is gone: add it again.")
        with open(path, "rb") as f:
            added.append(Library(shown(name), f.read()))
    pack = package.Package(ipa_path)
    try:
        files = {p.casefold(): p for p, _ in pack.list()}
        platform = codesign.platform_of(pack.read(str(pack.info().get("CFBundleExecutable"))))
        for lib in added:
            if ("Frameworks/" + lib.name).casefold() in files or sum(
                    lib.name.casefold() == o.name.casefold() for o in added) > 1:
                raise InstallError("%s is already in the app." % lib.name)
            if None not in (platform, lib.platform) and platform != lib.platform:
                raise InstallError(NOT_ONE % lib.name)
        for lib in added:
            try:
                pack.write("user", "Frameworks/" + lib.name, _pointed(lib, added, files, platform == TVOS))
                pack.load("user", "Frameworks/" + lib.name)
            except (package.PackageError, codesign.SignError) as e:
                log("libraries: %s: %s" % (lib.name, e))
                raise InstallError(REFUSED % lib.name) from None
        pack.save(out)
    finally:
        pack.close()
    log("libraries: added %s" % ", ".join(lib.name for lib in added))


@contextlib.contextmanager
def in_app(ipa_path, names):
    """The IPA to sign: `ipa_path`, or while it is signed one with the libraries `names` in it."""
    if not names:
        yield ipa_path
        return
    out = state.path("signed-libraries.ipa")        # a leftover goes as a signed IPA's does (app.prune_files)
    try:
        add(ipa_path, names, out)
        yield out
    finally:
        with contextlib.suppress(OSError):
            os.remove(out)
