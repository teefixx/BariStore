"""The Apple IDs BariStore signs with. One is in use: it signs what is installed next and is the one Options shows first.
The others stay for the apps they signed, each renewed with its own (App.account_of), as another team's signature would
make another app of it.

What an Apple ID keeps (its session, team, signing key, certificate list and anisette identities) is under one folder:
BariStore's own for the first one, accounts/<id>/ for each added after it. `state.mine` names a file of the one at work
(`state.account`, "" the first); settings' "account" is the one in use. A task may work with another for an app; that
is only in memory, so however it ends the one in use is as it was."""

import os
import re

from . import state
from .apple import gsa

DIR = "accounts"


class Known:
    def __init__(self, ident, account, team):
        self.id, self.account, self.team = ident, account, team        # team: [id, name, "free" or "paid"]


def listed():
    """Every Apple ID signed in here, the first one first."""
    out = []
    try:
        names = sorted(n for n in os.listdir(state.path(DIR)) if re.fullmatch("[0-9a-f]{16}", n))
    except OSError:
        names = []
    for ident in [""] + names:
        account = gsa.Account.load(ident)
        team = [x.strip() for x in state.read_text(state.mine("team", ident)).splitlines()]
        if account and team and team[0]:
            out.append(Known(ident, account, team))
    return out


def chosen():
    """The id of the one in use: settings', else the first there is."""
    known, ident = [k.id for k in listed()], state.settings()["account"]
    return ident if ident in known or not known else known[0]


def new(from_):
    """A folder for one more, with the anisette identities and the route of `from_`: Apple took them already, and a new
    identity is often refused (gsa.MISMATCH). The caller signs in into it, or forgets it."""
    ident = os.urandom(8).hex()
    os.makedirs(state.mine("", ident))
    folder = os.path.dirname(state.mine("x", from_))
    for name in os.listdir(folder):
        if name == "anisette-server" or name.startswith("anisette-") and name.endswith(".plist"):
            with open(os.path.join(folder, name), "rb") as f:
                state.write_private(state.mine(name, ident), f)
    return ident


def forget(ident):
    """Its session, team and certificate list; of one added later, everything."""
    if ident:
        state.remove_tree(os.path.dirname(state.mine("x", ident)))
        return
    for name in ("account.plist", "certificates.json", "team"):
        try:
            os.remove(state.mine(name, ident))
        except OSError:
            pass
