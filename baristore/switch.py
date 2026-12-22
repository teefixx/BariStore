"""Switching from BariStore in Open Minis (1.1.3) or rootshell (1.2.4): their
Options › Switch to a-Shell makes one file of everything they keep, sealed
with a password the user chose; setup's "Switching from another version?"
opens it here and puts its files in place of this store's, so BariStore goes
on where it was: no setup, no pairing, no sign-in (owner, 2026-12-01).

Those builds keep the same files under the same names and in the same
formats as this one (account.plist, anisette-*.plist, pairing.plist,
installed.json...: the Rust builds' design, ported), so they are taken as they are;
only installed.json's IPA paths name their folder, and IPAs stay behind
(apps from a source download theirs again when they must be signed again).

The file, UTF-8 JSON:
    {"baristore_switch": 1, "kdf": "pbkdf2-sha256", "iterations": N,
     "salt": b64(16 bytes), "nonce": b64(12 bytes), "data": b64(sealed)}
`sealed` is AES-256-GCM of the payload with AAD, its 16-byte tag last; the
key is PBKDF2-HMAC-SHA256 of the password's UTF-8 (the pages send it in NFC),
32 bytes. The payload, UTF-8 JSON:
    {"from": "minis" | "rootshell", "version": "...", "made": unix seconds,
     "files": {name: b64(bytes)}}"""

import base64
import hashlib
import json
import os
import re
import time

from . import ashell, crypto, state
from .log import line as log

FORMAT = 1
AAD = b"BariStore switch 1"
KDF = "pbkdf2-sha256"
# The pages make files with 600 000 rounds; a file asking for far more
# would only hold the store up.
ITERATIONS = (100000, 5000000)
MOST = 32 << 20

WRONG = "Wrong password, or the file is damaged. Type the password exactly as you chose it."
NOT_ONE = "This is not a BariStore switch file. In BariStore on Open Minis or rootshell, Options › Switch to a-Shell makes it."

# What may come in, and nothing else: the files this store keeps under the
# same names (state.py, the reset list in app.py), the user's app icons and
# the cached icons of apps added from a file (their IPA stays behind).
EXACT = ("account.plist", "anisette-server", "team", "signing-key.der", "pairing.plist", "host-uuid",
         "device-port", "installed.json", "sources.json", "defaults-seen", "settings.json")
PATTERNS = (re.compile(r"anisette-[A-Za-z0-9._-]+\.plist"), re.compile(r"app-icons/[0-9a-f]{24}\.png"),
            re.compile(r"icons/[0-9a-f]{24}"))


class SwitchError(Exception):
    pass


def allowed(name):
    return name in EXACT or any(p.fullmatch(name) for p in PATTERNS)


def key(password, salt, iterations):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, 32)


def _b64(v, length=None):
    if not isinstance(v, str):
        raise ValueError("not text")
    out = base64.b64decode(v, validate=True)
    if length is not None and len(out) != length:
        raise ValueError("wrong length")
    return out


def open_file(text, password):
    """The payload of a switch file, opened with its password."""
    try:
        env = json.loads(text)
    except ValueError:
        env = None
    if not isinstance(env, dict) or env.get("baristore_switch") is None:
        raise SwitchError(NOT_ONE)
    if env.get("baristore_switch") != FORMAT or env.get("kdf") != KDF:
        raise SwitchError("This switch file is from a newer BariStore: update BariStore here (Options › Update) "
                          "and try again.")
    iterations = env.get("iterations")
    try:
        if not isinstance(iterations, int) or not ITERATIONS[0] <= iterations <= ITERATIONS[1]:
            raise ValueError("iterations")
        salt, nonce, sealed = _b64(env.get("salt"), 16), _b64(env.get("nonce"), 12), _b64(env.get("data"))
    except ValueError:
        raise SwitchError("The file is damaged: make it again in the old BariStore.")
    if not password:
        raise SwitchError("Enter the file's password.")
    try:
        plain = crypto.aes_gcm_open(key(password, salt, iterations), nonce, sealed, AAD)
    except ValueError:
        raise SwitchError(WRONG)
    try:
        payload = json.loads(plain.decode("utf-8"))
    except ValueError:
        payload = None
    if not isinstance(payload, dict) or not isinstance(payload.get("files"), dict):
        raise SwitchError("The file is damaged: make it again in the old BariStore.")
    return payload


def checked(payload):
    """The files to put in place, {name: bytes}, every one known and every
    one this store reads checked first: nothing is changed for a file that
    would leave the store half set up."""
    from .pairing import identity
    files, skipped = {}, []
    for name, value in payload["files"].items():
        if not isinstance(name, str) or not allowed(name):
            skipped.append(str(name))
            continue
        try:
            files[name] = _b64(value)
        except ValueError:
            raise SwitchError("The file is damaged (%s): make it again in the old BariStore." % name)
    if skipped:
        log("switch: left out %s" % ", ".join(sorted(skipped)))
    if "pairing.plist" not in files and "account.plist" not in files:
        raise SwitchError("The file holds no pairing and no Apple ID: set BariStore up here instead.")
    if "pairing.plist" in files and identity.PairingRecord.from_bytes(files["pairing.plist"]) is None:
        raise SwitchError("The pairing in the file cannot be read.")
    if "account.plist" in files:
        try:
            account = _plist(files["account.plist"])
        except ValueError:
            account = None
        if not isinstance(account, dict) or not isinstance(account.get("email"), str) or not account["email"]:
            raise SwitchError("The Apple ID session in the file cannot be read.")
    if "signing-key.der" in files:
        try:
            crypto.rsa_from_der(files["signing-key.der"])
        except (ValueError, TypeError):
            raise SwitchError("The certificate's key in the file cannot be read.")
    for name, kind in (("installed.json", list), ("sources.json", list), ("settings.json", dict)):
        if name in files:
            try:
                ok = isinstance(json.loads(files[name].decode("utf-8")), kind)
            except ValueError:
                ok = False
            if not ok:
                raise SwitchError("The file is damaged (%s): make it again in the old BariStore." % name)
    return files


def _plist(data):
    import plistlib
    try:
        return plistlib.loads(data)
    except Exception as e:
        raise ValueError(str(e))


def recover():
    """Undo an interrupted switch. Each rename can itself be retried after a restart."""
    root = state.path(".switch")
    journal = os.path.join(root, "pending.json")
    if not os.path.isfile(journal):
        if os.path.isdir(root):
            state.remove_tree(root)
        return
    with open(journal, "rb") as f:
        plan = json.load(f)
    for name, existed in plan.items():
        if not (allowed(name) or name in ("app-icons", "enterprise")):
            raise SwitchError(NOT_ONE)
        dest = state.path(name)
        backup = os.path.join(root, "old", name)
        staged = os.path.join(root, "new", name)
        if os.path.exists(backup) or not existed and os.path.exists(dest):
            if os.path.exists(dest):
                os.makedirs(os.path.dirname(staged), exist_ok=True)
                os.replace(dest, staged)
            if existed:
                os.replace(backup, dest)
    os.remove(journal)
    state.remove_tree(root)


def put_in_place(files):
    """Stage the whole replacement first. Keep the old files until every move succeeds."""
    recover()
    root = state.path(".switch")
    new = os.path.join(root, "new")
    old = os.path.join(root, "old")
    ready = {n: _here(d) if n == "installed.json" else d for n, d in files.items()}
    settings = json.loads(ready.get("settings.json", b"{}"))
    values = state.normalized_settings(settings)
    if "pairing.plist" in files and "account.plist" in files:
        values["setup_done"] = True
    ready["settings.json"] = json.dumps(values)
    journal = os.path.join(root, "pending.json")
    try:
        for name, data in ready.items():
            state.write_private(os.path.join(new, name), data)
        names = set(EXACT) | {"app-icons", "enterprise"}
        names.update(n for n in os.listdir(state.home()) if n.startswith("anisette-") and allowed(n))
        names.update(n for n in ready if not n.startswith("app-icons/"))
        plan = {n: os.path.exists(state.path(n)) for n in sorted(names)}
        state.write_private(journal, json.dumps(plan))
        for name, existed in plan.items():
            target = state.path(name)
            if existed:
                backup = os.path.join(old, name)
                os.makedirs(os.path.dirname(backup), exist_ok=True)
                os.replace(target, backup)
            staged = os.path.join(new, name)
            if os.path.exists(staged):
                os.makedirs(os.path.dirname(target), exist_ok=True)
                os.replace(staged, target)
        os.remove(journal)
    except BaseException:
        recover()
        raise
    state.remove_tree(root)


def _here(data):
    entries = json.loads(data.decode("utf-8"))
    ipas = state.path("ipas")
    for e in entries:
        if isinstance(e, dict) and isinstance(e.get("ipa_path"), str) and e["ipa_path"]:
            e["ipa_path"] = os.path.join(ipas, os.path.basename(e["ipa_path"]))
    return json.dumps(entries, indent=2).encode()


def found():
    """Switch files saved where a-Shell sees them: its folder in the Files
    app (On My iPhone › a-Shell, or a-Shell mini) and BariStore's folder in
    it, newest first."""
    docs = os.path.dirname(state.home())
    out = []
    for folder in (docs, state.exports()):
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            if not (name.startswith("BariStore-Switch") and name.endswith(".json")):
                continue
            path = os.path.join(folder, name)
            try:
                st = os.stat(path)
            except OSError:
                continue
            if 0 < st.st_size <= MOST:
                where = ashell.app_name() + ("" if folder == docs else " › BariStore")
                out.append({"name": name, "where": where, "path": path, "made": int(st.st_mtime)})
    out.sort(key=lambda f: -f["made"])
    return out


def read_found(path):
    """The text of a file `found` listed (only those)."""
    if path not in {f["path"] for f in found()}:
        raise SwitchError("That file is no longer there.")
    with open(path, "rb") as f:
        return f.read(MOST + 1).decode("utf-8", "replace")


def summary(payload, files):
    """What came, for the log and the page."""
    from .pairing import identity
    parts = []
    record = identity.PairingRecord.from_bytes(files["pairing.plist"]) if "pairing.plist" in files else None
    if record is not None:
        parts.append("paired with %s" % (record.peer.name or "this device"))
    if "account.plist" in files:
        parts.append("signed in as %s" % _plist(files["account.plist"])["email"])
    n = len(json.loads(files["installed.json"].decode("utf-8"))) if "installed.json" in files else 0
    parts.append("%d app%s" % (n, "" if n == 1 else "s"))
    origin = {"minis": "Open Minis", "rootshell": "rootshell"}.get(payload.get("from"), "another version")
    made = payload.get("made")
    when = time.strftime(" (%d %b %Y %H:%M)", time.localtime(made)) if isinstance(made, int) else ""
    return origin, ", ".join(parts), when
