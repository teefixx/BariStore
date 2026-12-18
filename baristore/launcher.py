"""Runs `baristore`, and again into a new build after an update (main.main
answers UPDATED): the old modules are let go and the new files imported, in
the same Python, as a-Shell runs one command per window. `kept` goes from one
build to the next (what reads the window's lines: one reader, not one per
build)."""

import sys


def close_own(kept):
    """BariStore's own view, which an update handed over, closed with the terminal: no build took it (never left
    over a-Shell with no store behind it)."""
    own = kept.pop("own", None)
    if own:
        try:
            own["close"]()
        except Exception:
            pass


def run(argv):
    restarted, kept = False, {}
    while True:
        for name in [m for m in sys.modules if m == "baristore" or m.startswith("baristore.")]:
            del sys.modules[name]
        try:
            from baristore import main
            code = main.main(argv, restarted, kept)
        except Exception:
            close_own(kept)
            if restarted:
                # The new build did not start: the log says why (the page only that BariStore stopped).
                import traceback
                try:
                    from baristore.log import line
                    line("update: the new build did not start: %s" % traceback.format_exc())
                except Exception:
                    pass
            raise
        if code != main.UPDATED:
            close_own(kept)
            return code
        restarted = True
