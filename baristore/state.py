"""Where BariStore keeps its files, its settings, and how secrets are written.

a-Shell's $HOME is the app's container and cannot be written; its Documents
folder can (the terminal starts there). Everything lives in
~/Documents/.baristore, which the Files app does not show; what the user
should see (exports) goes to ~/Documents/BariStore."""

import json
import os
import shutil
import threading


def home():
    """`$BARISTORE_HOME`, else ~/Documents/.baristore (a-Shell), else
    ~/.baristore."""
    if os.environ.get("BARISTORE_HOME"):
        return os.environ["BARISTORE_HOME"]
    base = os.path.expanduser("~")
    docs = os.path.join(base, "Documents")
    return os.path.join(docs if os.path.isdir(docs) else base, ".baristore")


def path(name):
    return os.path.join(home(), name)


account = ""        # the Apple ID at work (accounts.py)


def mine(name, ident=None):
    """The path of a file each Apple ID has its own of; `ident`: whose, the one at work when None."""
    ident = account if ident is None else ident
    return path(os.path.join("accounts", ident, name) if ident else name)


def exports():
    """A folder the Files app shows (On My iPhone › a-Shell › BariStore):
    what the user saves when the page cannot hand a file over."""
    d = os.path.join(os.path.dirname(home()), "BariStore")
    os.makedirs(d, exist_ok=True)
    return d


def remove_tree(path):
    """Deletes a folder and everything in it, one name at a time. Not
    shutil.rmtree: Clear cache, which used it, never answered in a-Shell and
    the whole store stopped (owner, 1.2.4-alpha.1); its dir_fd calls (openat,
    unlinkat, fdopendir) are what nothing else in BariStore does."""
    for root, dirs, files in os.walk(path, topdown=False):
        for name in files + dirs:
            p = os.path.join(root, name)
            try:
                if name in dirs and not os.path.islink(p):
                    os.rmdir(p)
                else:
                    os.remove(p)
            except OSError:
                pass
    try:
        os.rmdir(path)
    except OSError:
        pass


def write_private(target, data, sync=True):
    """Writes `data` (a text, bytes, or a file read a piece at a time) whole or not at all (pairing records, sessions,
    keys): to a file beside it, then in its place, readable by this user only. Without `sync` iOS writes it to the disk in its own time: for many files at once."""
    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    tmp = target + "." + os.urandom(6).hex() + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            if hasattr(data, "read"):
                shutil.copyfileobj(data, f, 1 << 20)
            else:
                f.write(data if isinstance(data, (bytes, bytearray)) else data.encode())
            f.flush()
            if sync:
                os.fsync(f.fileno())
        os.replace(tmp, target)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


_read_cache = {}
_read_lock = threading.Lock()


def read_json(target, keep=True):
    """A JSON file's value, or None when it cannot be read. `keep`: kept,
    and read again only when the file changed (its inode, size and time:
    write_private replaces a file whole); the page asks for the state every
    0.9 s (M5). A kept value is shared: callers copy what they change."""
    try:
        st = os.stat(target)
    except OSError:
        return None
    stamp = (st.st_ino, st.st_size, st.st_mtime_ns)
    with _read_lock:
        kept = _read_cache.get(target)
        if keep and kept and kept[0] == stamp:
            return kept[1]
    try:
        with open(target, "rb") as f:
            value = json.load(f)
    except (OSError, ValueError):
        return None
    if keep:
        with _read_lock:
            _read_cache[target] = (stamp, value)
    return value


def read_text(name, default=""):
    try:
        with open(path(name), encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return default


# What settings.json may hold, with the defaults: the page's theme and
# language ("" = the device's), the install defaults (Use main profile, one
# App ID for an app and its extensions, issues 26-28: "on", "off", or ""
# as the team is, on for a free one and off for a paid one (feature 14);
# Keep the original identifier for a certificate's installs, issue 57),
# whether setup is done, the anisette server chosen in Options ("" =
# automatic), the anisette servers the user added, the sources whose news
# is off, the proxy kept and whether it is used (else the environment's, if any;
# off for one kept by 1.6.4-alpha.1 or 2, which did not try it), the Apple
# ID in use (accounts.py), the remote endpoint ("" the loopback VPN, session.remote), the version whose news the user saw (update.py).
DEFAULTS = {"theme": "system", "language": "", "oled": True, "increased_memory": False,
            "remove_extensions": False, "watch_app": False, "install_main_profile": "", "keep_id": True, "setup_done": False,
            "anisette": "", "anisette_servers": [], "fallback_auto": True, "fallback_manual": False,
            "jit_scripts": {}, "news_off": [], "proxy": "", "proxy_on": False, "endpoint": "", "account": "", "version_seen": ""}

_settings_lock = threading.Lock()


def _merge(into, patch):
    """Known keys of `patch` with the same type replace the saved ones."""
    if isinstance(patch, dict):
        for k, v in patch.items():
            if k in into and type(into[k]) is type(v):
                into[k] = v


def settings():
    saved = read_json(path("settings.json"))
    s = json.loads(json.dumps(DEFAULTS))
    if saved is not None:
        _merge(s, json.loads(json.dumps(saved)))
        # Up to 1.4.4 Use main profile was on unless turned off (`main_profile`): off stays off.
        if isinstance(saved, dict) and "install_main_profile" not in saved and saved.get("main_profile") is False:
            s["install_main_profile"] = "off"
    return s


def save_settings(patch):
    with _settings_lock:
        s = settings()
        _merge(s, patch)
        write_private(path("settings.json"), json.dumps(s))
