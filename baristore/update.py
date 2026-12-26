"""`baristore update` and Options › Update BariStore: the newest build of
the branch BariStore is published on (`BRANCH`), its package taken from
GitHub's tarball of the branch, checked (its version, every file compiles)
and put in place of the installed one in one rename; the running store then
starts again into it at the same address (main.py)."""

import io
import json
import os
import re
import shutil
import tarfile

from . import BRANCH, VERSION, http, state, store
from .log import line as log

REPOSITORY = "teefixx/BariStore"  # Keep the built-in catalog on barismd.
VERSION_URL = "https://raw.githubusercontent.com/%s/%s/baristore/__init__.py" % (REPOSITORY, BRANCH)
CHANGES_URL = VERSION_URL.replace("__init__.py", "changes.json")
TARBALL_URL = "https://codeload.github.com/%s/tar.gz/refs/heads/%s" % (REPOSITORY, BRANCH)


def app_dir():
    """Where the install keeps the code (~/Documents/.baristore/app, holding
    the package `baristore`)."""
    return state.path("app")


def key(version):
    """A version for comparing: 1.2.4-alpha.1 < 1.2.4 < 1.2.5."""
    m = re.match(r"(\d+)\.(\d+)\.(\d+)(?:-[a-z]+\.?(\d+))?$", version.strip())
    if not m:
        return None
    major, minor, patch, pre = m.groups()
    return int(major), int(minor), int(patch), (0, int(pre)) if pre else (1, 0)


def version_in(text):
    m = re.search(r'^VERSION = "([^"]+)"', text, re.M)
    return m.group(1) if m else None


def published():
    """The version the branch holds now."""
    try:
        r = store.client().get(VERSION_URL, headers={"Cache-Control": "no-cache"})
        text = r.text()
    except http.HttpError as e:
        log("update: %s: %s" % (VERSION_URL, e))
        raise RuntimeError("GitHub could not be reached. %s" % store.why(e)) from e
    version = version_in(text) if r.ok else None
    if not version or key(version) is None:
        raise RuntimeError("GitHub has no BariStore build on this branch. It answered HTTP %d." % r.status)
    return version


def newer_available():
    """The newer build the branch holds (its version), else None."""
    version = published()
    return version if key(version) > key(VERSION) else None


def listed_changes(data):
    """changes.json's news: [{"version", "notes": {language: [a sentence each]}}], the newest version first; what is
    not that is left out (the branch's file, read before its build is checked)."""
    out = []
    for version, notes in data.items() if isinstance(data, dict) else ():
        notes = {k: [x for x in v if isinstance(x, str)][:20] for k, v in notes.items() if isinstance(v, list)} \
            if isinstance(notes, dict) else {}
        if key(version) and notes.get("en"):
            out.append({"version": version, "notes": notes})
    return sorted(out, key=lambda x: key(x["version"]), reverse=True)


def changes(since=None):
    """This build's news, or only what came after the version `since`. A test build has the news of the version it is
    a test of, at each of its builds."""
    found = listed_changes(state.read_json(os.path.join(os.path.dirname(os.path.abspath(__file__)), "changes.json")))
    if since is None:
        return found
    base = key(VERSION)[:3]
    return [x for x in found if key(x["version"])[:3] == base or key(x["version"]) > key(since)]


def next_changes():
    """The news of the build the branch holds, before it is installed."""
    try:
        r = store.client().get(CHANGES_URL, headers={"Cache-Control": "no-cache"})
        if not r.ok:
            r.read()
            raise RuntimeError("GitHub could not be reached. It answered HTTP %d." % r.status)
        found = listed_changes(r.json())
    except (http.HttpError, ValueError) as e:
        log("update: %s: %s" % (CHANGES_URL, e))
        raise RuntimeError("GitHub could not be reached.") from e
    here = key(VERSION)[:3]
    return [x for x in found if key(x["version"])[:3] > here or VERSION.count("-") and key(x["version"])[:3] == here]


def unseen():
    """What is new since the version whose news the user saw, or None. A BariStore not set up yet has nothing old to
    compare with; one from before this was kept has its own version's news."""
    s = state.settings()
    if s["version_seen"] == VERSION:
        return None
    if not s["setup_done"] and not s["version_seen"]:
        saw()
        return None
    since = s["version_seen"] if key(s["version_seen"]) else VERSION
    return changes(since) or None


def saw():
    state.save_settings({"version_seen": VERSION})


def download_and_replace(step):
    """The newest build in place of this one; its version, or None when this
    one is the newest."""
    step("Asking for the newest build")
    version = published()
    if key(version) <= key(VERSION):
        return None
    # Compared resolved: on iOS /var is a link to /private/var, and the
    # command's path and $HOME name the same folder each their own way (owner,
    # 1.2.4-alpha.1: "BariStore runs from /var/mobile/…, not from its install").
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if os.path.realpath(here) != os.path.realpath(app_dir()):
        raise RuntimeError("BariStore runs from %s, not from its install: update that copy itself." % here)
    step("Downloading BariStore %s" % version)
    try:
        r = store.client().get(TARBALL_URL)
        if not r.ok:
            r.read()
            raise RuntimeError("BariStore could not be downloaded. It answered HTTP %d." % r.status)
        data = r.read()
    except http.HttpError as e:
        log("update: %s: %s" % (TARBALL_URL, e))
        raise RuntimeError("BariStore could not be downloaded. %s" % store.why(e)) from e
    log("update: %s downloaded (%d KB)" % (version, len(data) // 1000))
    step("Checking the new build")
    new = app_dir() + ".new"
    state.remove_tree(new)
    try:
        unpack(data, new)
        with open(os.path.join(new, "baristore", "__init__.py"), encoding="utf-8") as f:
            got = version_in(f.read())
        if got != version:
            raise RuntimeError("the download is version %s, not %s" % (got, version))
        from .validate import check
        check(os.path.join(new, "baristore"))
        log("update: %s checked" % version)
    except (RuntimeError, OSError, ValueError, SyntaxError, tarfile.TarError) as e:
        state.remove_tree(new)
        log("update: the new build is not usable: %s" % e)
        raise RuntimeError("The new build cannot be used, so nothing was changed.") from e
    old = app_dir() + ".old"
    command = os.path.join(os.path.dirname(state.home()), "bin", "baristore")
    staged = command + ".new"
    replace_command = os.path.isfile(command)
    state.remove_tree(old)
    try:
        if replace_command:
            shutil.copyfile(os.path.join(new, "baristore", "command.py"), staged)
            os.chmod(staged, 0o755)
        os.rename(app_dir(), old)
        try:
            os.rename(new, app_dir())
            if replace_command:
                os.replace(staged, command)
        except OSError:
            if os.path.exists(app_dir()):
                os.rename(app_dir(), new)
            os.rename(old, app_dir())
            raise
    except OSError as e:
        state.remove_tree(new)
        if replace_command:
            try:
                os.remove(staged)
            except OSError:
                pass
        log("update: the new build could not be put in place: %s" % e)
        raise RuntimeError("The new build cannot be used, so nothing was changed.") from e
    state.remove_tree(old)
    log("update: %s installed in place of %s" % (version, VERSION))
    return version


def unpack(data, into):
    """The package folder of GitHub's tarball (<repo>-<branch>/baristore/…)
    into `into`/baristore, nothing else, no path out of it."""
    count = 0
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
        for m in t.getmembers():
            parts = m.name.split("/")
            if len(parts) < 3 or parts[1] != "baristore" or ".." in parts or not (m.isfile() or m.isdir()):
                continue
            target = os.path.join(into, *parts[1:])
            if m.isdir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with t.extractfile(m) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            count += 1
    if not count:
        raise RuntimeError("the download holds no BariStore")
