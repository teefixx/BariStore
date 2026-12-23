"""One pairing run in a-Shell: announce BariStore as a pairable host through
the ways a-Shell has (announcer.py; docs/pairing.md) and wait for Settings to
connect. The code is made when the device asks for it (after "Pair with
BariStore" and the passcode), as Open Minis and rootshell did, and shown in
the page's Picture in Picture over Settings: a-Shell posts no notifications,
and the Picture in Picture is also what keeps a-Shell running behind
Settings. Where it does not (iOS paused it: issue 95), silent audio does from
the first suspension until this pairing ends. Up to three tries, each with a
new code."""

import os
import threading
import time

from .. import ashell, awake, state
from ..log import line as log
from . import announcer, identity

DISPLAY_NAME = "BariStore"
TRIES = 3
WAIT_FOR_DEVICE = 10 * 60
# The first sends happen with a-Shell in front (the tap on Pair), where iOS
# asks for Local Network access; nothing sent by then means it was refused.
LOCAL_NETWORK_WAIT = 20
CANCELLED = "Pairing cancelled."
LOCAL_NETWORK = "%s may not use the local network: turn it on in Settings › Privacy & Security › Local Network." % \
    ashell.app_name()


def record_path():
    return state.path("pairing.plist")


def load_record():
    try:
        with open(record_path(), "rb") as f:
            return identity.PairingRecord.from_bytes(f.read())
    except OSError:
        return None


def adopt_lab_pairing():
    """The pairing the earlier a-Shell pairing tool (this branch before
    BariStore, Documents/BariStore/data) made, when BariStore has none: the
    same record, so the device need not pair again."""
    if load_record() is not None:
        return
    old = os.path.join(os.path.dirname(state.home()), "BariStore", "data", "pairing.plist")
    try:
        with open(old, "rb") as f:
            data = f.read()
    except OSError:
        return
    record = identity.PairingRecord.from_bytes(data)
    if record is not None:
        state.write_private(record_path(), record.to_xml())
        log("pair: took the pairing the pairing tool made with %s" % (record.peer.model or "this device"))


class Failed(Exception):
    pass


def run(on_event, cancelled=None, keep=None):
    """Pairs; the PairingRecord, which `keep` stores (this device's own: pairing.plist). `on_event(kind, value)`: ("waiting", None),
    ("suspended", None),
    ("code", (code, attempt)), ("wrong", tries_left), ("paired", name).
    `cancelled` (an Event): the page's Cancel, within a second."""
    done = threading.Event()
    seen = {"wrong": 0}
    held = []

    def on_state(st, text):
        if st == "announcing":
            on_event("waiting", None)
        elif st == "suspended":
            if not held:
                held.append(awake.hold())
            on_event("suspended", None)
        elif st == "code":
            on_event("code", (text, ann.tries))
        elif st == "wrong":
            seen["wrong"] += 1
            on_event("wrong", TRIES - seen["wrong"])
            if seen["wrong"] >= TRIES:
                done.set()
        elif st in ("paired", "failed", "stopped"):
            done.set()

    ann = announcer.Announcer(state.home(), DISPLAY_NAME, on_state=on_state,
                              on_log=lambda line: log("pair: %s" % line))
    if not ann.start():
        raise Failed(_why(ann.error))
    try:
        started = time.monotonic()
        while not done.wait(1):
            if cancelled is not None and cancelled.is_set():
                raise Failed(CANCELLED)
            waited = time.monotonic() - started
            if waited > LOCAL_NETWORK_WAIT and ann.state == "announcing" and not any(w.sent for w in ann.ways):
                log("pair: nothing could be sent (%s): no Local Network access" % "; ".join(
                    w.last_error for w in ann.ways if w.last_error))
                raise Failed(LOCAL_NETWORK)
            if waited > WAIT_FOR_DEVICE and ann.state in ("announcing", "wrong"):
                raise Failed("Settings did not connect within 10 minutes")
        if ann.state == "paired" and ann.record:
            (keep or (lambda r: state.write_private(record_path(), r.to_xml())))(ann.record)
            on_event("paired", ann.record.peer.name)
            return ann.record
        if seen["wrong"] >= TRIES:
            raise Failed("Pairing failed after three tries")
        raise Failed(_why(ann.error) if ann.error else "pairing stopped")
    finally:
        ann.stop()
        for release in held:
            release()


def _why(error):
    if "Wi-Fi" in error:
        return "Pairing needs Wi-Fi: join Wi-Fi and try again."
    return error
