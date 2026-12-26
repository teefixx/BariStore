"""An app's package while modules change it: the IPA as it came, with what they changed beside it as files, written
out as one new IPA before anything is signed. Every change of a module goes through here, the ones its manifest
lists (`changes`) and the ones its program makes (programs.py), so both have the same rules:

* paths are the app's own ("Info.plist", "Frameworks/x.dylib"), and none leaves the app;
* Info.plist files are changed key by key, and a bundle keeps its identifier and executable: BariStore signs by them;
* a file or a key one module changed is not another's to change (`Conflict`): the install ends and nothing is
  installed. Libraries to load add up.

The IPA it started from is never written to."""

import base64
import collections
import os
import plistlib
import re
import shutil
import struct
import unicodedata

from . import state
from .sign import bundle, codesign
from .sign.zipwriter import ZipWriter

PIECE = 4 << 20             # the most one read gives and one write takes
LISTED = 100000             # the most files one list names
KEPT_KEYS = ("CFBundleIdentifier", "CFBundleExecutable", "CFBundlePackageType")
KEY = r"[A-Za-z][A-Za-z0-9._:-]{0,120}(?:~(?:iphone|ipad|ipod|appletv))?"


class PackageError(ValueError):
    """What a module asked for cannot be done; its program may go on without it."""


class Conflict(Exception):
    """Two modules change the same thing: the install ends."""


def readable(text, breaks=""):
    """Whether `text` shows as what it is, in any language: no control character (but `breaks`), and none that turns the
    direction of what comes after it, which can make one name look like another."""
    return all(c in breaks or c not in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069" and
               unicodedata.category(c) not in ("Cc", "Cs", "Zl", "Zp") for c in text)


def clean(path):
    """A path inside the app as modules give it."""
    if not isinstance(path, str) or not 0 < len(path) <= 512 or not readable(path) or "\\" in path or any(
            p in ("", ".", "..") for p in path.split("/")):
        raise PackageError("Not a path in the app.")
    return path


def shown(value):
    """A plist value as JSON (a program's `info`): data as {"$data": base64}, a date as its text."""
    if isinstance(value, dict):
        return {str(k): shown(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [shown(v) for v in value]
    if isinstance(value, (bytes, bytearray)):
        return {"$data": base64.b64encode(value).decode()}
    return value if isinstance(value, (bool, int, float, str)) else str(value)


def plist_value(value, depth=0):
    """A JSON value as Info.plist takes it; ValueError for one it cannot hold (null, a number too big)."""
    if depth > 8:
        raise PackageError("Not an Info.plist value.")
    if isinstance(value, dict):
        if set(value) == {"$data"}:
            try:
                return base64.b64decode(value["$data"], validate=True)
            except (ValueError, TypeError):
                raise PackageError("Not an Info.plist value.") from None
        if all(isinstance(k, str) and 0 < len(k) <= 256 for k in value):
            return {k: plist_value(v, depth + 1) for k, v in value.items()}
    elif isinstance(value, list):
        return [plist_value(v, depth + 1) for v in value]
    elif isinstance(value, (bool, str)) or isinstance(value, int) and abs(value) < 1 << 62 or \
            isinstance(value, float) and abs(value) < 1e300:
        return value
    raise PackageError("Not an Info.plist value.")


def info_changes(values):
    """{key: value, or None to take the key out}, checked: what `changes.info` and a program's `info` may set."""
    if not isinstance(values, dict) or not values:
        raise PackageError("Not Info.plist changes.")
    out = {}
    for key, value in values.items():
        if not isinstance(key, str) or not re.fullmatch(KEY, key):
            raise PackageError("Not an Info.plist key.")
        if key.split("~")[0] in KEPT_KEYS:
            raise PackageError("%s stays as the app has it." % key)
        out[key] = None if value is None else plist_value(value)
    return out


def pour(data, out):
    """`data` into the open file `out`: bytes, or a file read a piece at a time."""
    if hasattr(data, "read"):
        shutil.copyfileobj(data, out, 1 << 20)
    else:
        out.write(data)


class _File:
    """A file a module changed or read piece by piece: its bytes are at `path`."""

    def __init__(self, path, mode):
        self.path, self.mode = path, mode


class Package:
    def __init__(self, source):
        self.source = source
        self.zip = bundle.archive(source)
        self.folder = state.path("package-" + os.urandom(6).hex())
        self.work = 0
        os.makedirs(self.folder)
        try:
            self._read()
        except BaseException:
            self.close()
            raise

    def _read(self):
        # The files in their order; `folders`: how many files are in each.
        self.files, self.owners, self.folders = {}, {}, collections.Counter()
        for info in self.zip.infolist():
            name = info.filename
            if info.is_dir() or not name.startswith("Payload/") and name != "iTunesMetadata.plist":
                continue        # the metadata is an App Store app's: iOS gets it with one installed as it is signed
            if name.startswith("/") or ".." in name.split("/"):
                raise bundle.BundleError("unsafe path in IPA: %s" % name)
            self.files[name] = info
        main = bundle._main_info_name(self.files)
        if main is None:
            raise bundle.BundleError("This IPA has no app in Payload/.")
        self.root = main[:-len("Info.plist")]
        self.names = {n.casefold(): n for n in self.files}
        for n in self.files:
            self.folders.update(self._folders_of(n))

    def snapshot(self):
        """As it is now, for `restore`: a program that starts again (the page was loaded again) starts from there. What
        is unpacked now stays as it is: the next to write into it gets a copy."""
        self.owners = {k: who for k, who in self.owners.items() if not k.startswith("copy:")}
        return dict(self.files), dict(self.owners), dict(self.names), collections.Counter(self.folders)

    def restore(self, kept):
        """What was unpacked or written since goes: each new start would take that much of the device again."""
        self.files, self.owners, self.names, self.folders = (
            dict(kept[0]), dict(kept[1]), dict(kept[2]), collections.Counter(kept[3]))
        used = {os.path.basename(f.path) for f in self.files.values() if isinstance(f, _File)}
        for name in os.listdir(self.folder):
            if name not in used:
                os.remove(os.path.join(self.folder, name))

    def close(self):
        self.zip.close()
        for name in os.listdir(self.folder):
            os.remove(os.path.join(self.folder, name))
        os.rmdir(self.folder)

    # -- names ------------------------------------------------------------------------

    @staticmethod
    def _folders_of(name):
        parts = name.casefold().split("/")
        return ["/".join(parts[:i]) for i in range(1, len(parts))]

    def _name(self, path):
        """The archive's name of `path` (iOS's own file system does not tell upper from lower case)."""
        name = self.root + clean(path)
        return self.names.get(name.casefold(), name)

    def _there(self, path):
        name = self._name(path)
        if name not in self.files:
            raise PackageError("The app has no file %s." % path)
        if self._link(name):
            raise PackageError("%s is a link." % path)
        return name

    def _link(self, name):
        f = self.files.get(name)
        return f is not None and not isinstance(f, _File) and bundle._mode(f) & 0o170000 == 0o120000

    def _own(self, who, what):
        if self.owners.setdefault(what, who) != who:
            raise Conflict("These modules change the same option.")

    def _new_path(self):
        self.work += 1
        return os.path.join(self.folder, str(self.work))

    # -- what modules read -------------------------------------------------------------

    def list(self, under=""):
        """[(path, size)] of the app's files, those of the folder `under` alone when it is given."""
        at = self.root + (clean(under) + "/" if under else "")
        out = []
        for name, f in self.files.items():
            if name.casefold().startswith(at.casefold()):
                out.append((name[len(self.root):], os.path.getsize(f.path) if isinstance(f, _File) else f.file_size))
        if len(out) > LISTED:
            raise PackageError("Too many files: list one folder.")
        return out

    def read(self, path, offset=0, length=PIECE):
        name = self._there(path)
        with open(self._unpacked(name), "rb") as f:
            f.seek(offset)
            return f.read(min(length, PIECE))

    def _unpacked(self, name):
        """The file as one of its own, unpacked the first time it is asked for: a big one is read a piece at a time."""
        f = self.files[name]
        if isinstance(f, _File):
            return f.path
        path = self._new_path()
        with self.zip.open(f) as src, open(path, "wb") as out:
            shutil.copyfileobj(src, out, 1 << 20)
        self.files[name] = _File(path, bundle._mode(f))
        return path

    def info(self, where=""):
        """A bundle's Info.plist (`where`: its folder, "" the app)."""
        name = self._there(where + "/Info.plist" if where else "Info.plist")
        with open(self._unpacked(name), "rb") as f:
            d = bundle._plist(f.read())
        if d is None:
            raise PackageError("The app's Info.plist cannot be read.")
        return d

    def bundles(self):
        """[(folder, identifier, executable)]: the app ("") and every bundle in it."""
        out = []
        for name in list(self.files):
            if not name.startswith(self.root) or not name.endswith("/Info.plist"):
                continue
            where = name[len(self.root):-len("/Info.plist")] if name != self.root + "Info.plist" else ""
            if where and not bundle.bundle_kind(where.rsplit("/", 1)[-1]):
                continue
            try:
                d = self.info(where)
            except PackageError:
                continue
            text = lambda k: d.get(k) if isinstance(d.get(k), str) else ""
            out.append((where, text("CFBundleIdentifier"), text("CFBundleExecutable")))
        return out

    def signature(self, path):
        """(whether the code at `path` is signed, whether the App Store encrypted it)."""
        with open(self._unpacked(self._there(path)), "rb") as f:
            size = f.seek(0, 2)
            f.seek(0)
            if not codesign.is_macho(f.read(16)):
                return False, False
            try:
                heads = []
                for at, length in codesign.slices(f, size):
                    f.seek(at)
                    heads.append(codesign.Thin(codesign.read_head(f, length), length))
            except (codesign.SignError, struct.error):
                return False, False
        return bool(heads) and all(h.signature for h in heads), any(h.encrypted() for h in heads)

    # -- what modules change -------------------------------------------------------------

    def write(self, who, path, data, at=0, new=True):
        """`data` (bytes or a file) as the file `path` (`new`), or put into it at `at`: at its end it grows, past it, it
        is refused."""
        if clean(path).casefold().rsplit("/", 1)[-1] == "info.plist":
            raise PackageError("Info.plist is changed with info.")
        name = self._name(path)
        folder = name.casefold()
        while "/" in folder:
            folder = folder.rsplit("/", 1)[0]
            if folder in self.names:
                raise PackageError("%s is not in a folder." % path)
        if name.casefold() in self.folders:
            raise PackageError("%s is a folder." % path)
        if self._link(name):
            raise PackageError("%s is a link." % path)
        old = self.files.get(name)
        self._own(who, "file:" + name.casefold())
        if new:
            if at:
                raise PackageError("A new file is written from its start.")
            if any(w != who for w in self.owners.get("load:" + name.casefold(), ())):
                raise Conflict("These modules change the same option.")
            target = self._new_path()
            self.owners["copy:" + target] = who
            with open(target, "wb") as f:
                pour(data, f)
        else:
            if old is None:
                raise PackageError("The app has no file %s." % path)
            source = self._unpacked(name)
            if at > os.path.getsize(source):
                raise PackageError("That is past the end of %s." % path)
            target = source if self.owners.get("copy:" + source) == who else self._copied(who, source)
            with open(target, "r+b") as f:
                f.seek(at)
                pour(data, f)
        mode = old.mode if isinstance(old, _File) else bundle._mode(old) if old else 0o644
        self._put(name, target, mode)

    def _copied(self, who, source):
        """A copy of an unpacked file for `who` to write into: what a snapshot kept stays as it was."""
        target = self._new_path()
        with open(source, "rb") as src, open(target, "wb") as out:
            shutil.copyfileobj(src, out, 1 << 20)
        self.owners["copy:" + target] = who
        return target

    def _put(self, name, path, mode):
        if name not in self.files:
            self.names[name.casefold()] = name
            self.folders.update(self._folders_of(name))
        self.files[name] = _File(path, mode)

    def remove(self, who, path):
        """A file, or a folder with everything in it; how many files."""
        name = self._name(path)
        gone = [name] if name in self.files else [n for n in self.files if n.casefold().startswith(
            name.casefold() + "/")]
        if not gone:
            raise PackageError("The app has no file %s." % path)
        executable = self.info().get("CFBundleExecutable")
        kept = {(self.root + k).casefold() for k in ("Info.plist", executable or "Info.plist")}
        if any(n.casefold() in kept for n in gone):
            raise PackageError("%s stays in the app." % path)
        for n in gone:
            self._own(who, "file:" + n.casefold())
        for n in gone:
            del self.files[n], self.names[n.casefold()]
            for folder in self._folders_of(n):
                self.folders[folder] -= 1
                if not self.folders[folder]:
                    del self.folders[folder]
        return len(gone)

    def set_info(self, who, values, where=""):
        """Changes keys of a bundle's Info.plist (None takes one out). A key's variants for one kind of device
        (KEY~ipad) go with it unless they are set too: iOS would read those first. A bundle a module adds has no
        Info.plist yet: its identifier and executable are the module's to say, once."""
        path = where + "/Info.plist" if where else "Info.plist"
        name = self._name(path)
        fresh = bool(where) and name not in self.files
        if fresh:
            kept = {k: v for k, v in values.items() if k in KEPT_KEYS} if isinstance(values, dict) else {}
            if not bundle.bundle_kind(clean(where).rsplit("/", 1)[-1]) or not all(
                    isinstance(kept.get(k), str) and re.fullmatch(r"[A-Za-z0-9 ._+-]{1,155}", kept[k])
                    for k in KEPT_KEYS[:2]):
                raise PackageError("A new bundle needs its identifier and executable.")
            rest = {k: v for k, v in values.items() if k not in kept}
            info, changes = dict(kept), info_changes(rest) if rest else {}
        else:
            info, changes = self.info(where), info_changes(values)
        for key in changes:
            self._own(who, "info:%s:%s" % (where.casefold(), key))
        variants = {}
        for k in info:
            if "~" in k and k not in changes:
                variants.setdefault(k.split("~")[0], []).append(k)
        for key, value in changes.items():
            if "~" not in key:
                for variant in variants.get(key, ()):
                    self._own(who, "info:%s:%s" % (where.casefold(), variant))
                    del info[variant]
            if value is None:
                info.pop(key, None)
            else:
                info[key] = value
        binary = False
        if not fresh:
            with open(self._unpacked(name), "rb") as f:
                binary = f.read(8) == b"bplist00"
        target = self._new_path()
        with open(target, "wb") as f:
            plistlib.dump(info, f, fmt=plistlib.FMT_BINARY if binary else plistlib.FMT_XML)
        self._put(name, target, 0o644)
        return info

    def load(self, who, path, where="", weak=False):
        """Makes the executable of a bundle (`where`, "" the app) load the library at `path`, which is in the app
        already: dyld loads it as the app starts. The library is signed with the rest of the app."""
        name = self._there(path)
        library = self._unpacked(name)
        with open(library, "rb") as f:
            head = f.read(16)
            if not codesign.is_macho(head):
                raise PackageError("%s is not a library." % path)
            try:
                parts = codesign.slices(f, os.path.getsize(library))
                for at, _ in parts:
                    f.seek(at)
                    cpu, _, kind = struct.unpack_from("<4xIII", f.read(16))
                    if cpu == 0x0100000C and kind == codesign.MH_DYLIB:
                        break
                else:
                    raise PackageError("%s is not a library for this device." % path)
            except (codesign.SignError, struct.error):
                raise PackageError("%s is not a library." % path) from None
        executable = self.info(where).get("CFBundleExecutable")
        if not isinstance(executable, str):
            raise PackageError("The bundle has no executable.")
        program = self._there((where + "/" if where else "") + executable)
        up = "../" * len(where.split("/")) if where else ""
        target = self._copied(who, self._unpacked(program))
        try:
            with open(target, "r+b") as f:
                codesign.load_library(f, os.path.getsize(target), "@executable_path/%s%s" % (
                    up, name[len(self.root):]), weak)
        except codesign.SignError as e:
            raise PackageError(str(e)) from None
        loads = "load:" + program.casefold()
        self.owners[loads] = self.owners.get(loads, ()) + (who,)
        self._put(program, target, 0o755)

    def save(self, out):
        """The changed app as a new IPA at `out`: what was not changed is copied over compressed as it was."""
        done, writer = False, ZipWriter(out)
        try:
            with open(self.source, "rb") as source:
                for name, f in self.files.items():
                    if not isinstance(f, _File):
                        writer.copy_raw(source, f)
                        continue
                    entry = writer.start(name, f.mode)
                    with open(f.path, "rb") as piece:
                        shutil.copyfileobj(piece, entry, 1 << 20)
                    entry.close()
            writer.finish()
            done = True
        finally:
            if not done:
                writer.abort()
                os.remove(out)
