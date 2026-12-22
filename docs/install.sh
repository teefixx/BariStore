#!/bin/sh
# BariStore for a-Shell and a-Shell mini (the website's install line, https://barismd.github.io/BariStore/):
#   curl -fsSL https://raw.githubusercontent.com/teefixx/BariStore/main/docs/install.sh | sh
# Puts BariStore in Documents/.baristore/app and the `baristore` command in
# Documents/bin (a-Shell looks for commands there). Run it again to install
# the newest build; `baristore update` does the same from BariStore.
#
# a-Shell's `sh` without -c is dash, so a piped script runs as it is. No `exit`
# in a-Shell (it could close a-Shell's window), no `cd` (the terminal would
# stay in the folder it went to), no `python3 -c` (ios_system joins and splits
# a command's arguments again). The store is not started from here: it would
# read this pipe instead of the terminal.
#
# Open Minis's old line (wget -qO- <this address> | sh) and rootshell's
# (sh -c "$(curl -fsSL <this address>)") reach this script too: BariStore is
# no longer installed there (owner, 2026-12-01), nor supported (1.4.3). An
# install there keeps working, and its Options › Switch to a-Shell (1.1.3,
# 1.2.4) brings everything here. a-Shell names itself in
# TERM_PROGRAM, as BariStore reads it (baristore/ashell.py); a-Shell mini too.

if [ "$TERM_PROGRAM" != "a-Shell" ]; then
  echo "BariStore now runs in a-Shell or a-Shell mini (free on the App Store)."
  echo "Open one of them and run this line there:"
  echo "  curl -fsSL https://barismd.github.io/BariStore/install.sh | sh"
  echo "BariStore already on Open Minis or rootshell? It keeps working."
  echo "Its Options > Switch to a-Shell takes everything along: no setup again."
  exit 0
fi

DOCS="$HOME/Documents"
TARBALL="${BARISTORE_TARBALL:-https://codeload.github.com/teefixx/BariStore/tar.gz/refs/heads/main}"
APP="$DOCS/.baristore/app"
WORK="$DOCS/.baristore/install"

ok=1
rm -rf "$WORK"
if ! mkdir -p "$WORK" "$DOCS/bin" 2>/dev/null; then
  echo "Cannot write in $DOCS."
  ok=0
fi
if [ "$ok" = 1 ]; then
  echo "Downloading BariStore..."
  curl -fsSL -o "$WORK/baristore.tar.gz" "$TARBALL" || { echo "The download failed: check the connection and run the line again."; ok=0; }
fi
if [ "$ok" = 1 ]; then
  tar -xzf "$WORK/baristore.tar.gz" -C "$WORK" || { echo "The download is damaged: run the line again."; ok=0; }
fi
SRC=""
if [ "$ok" = 1 ]; then
  for d in "$WORK"/*/baristore; do
    [ -f "$d/__init__.py" ] && [ -f "$d/command.py" ] && SRC="$d"
  done
  [ -n "$SRC" ] || { echo "The download holds no BariStore."; ok=0; }
fi
if [ "$ok" = 1 ]; then
  python3 "$SRC/validate.py" || { echo "The download is incomplete."; ok=0; }
fi
CMD="$DOCS/bin/baristore"
if [ "$ok" = 1 ]; then
  if [ ! -d "$APP" ] && [ -d "$APP.old" ]; then mv "$APP.old" "$APP" || ok=0; fi
fi
if [ "$ok" = 1 ]; then
  cp "$SRC/command.py" "$WORK/command" && chmod 755 "$WORK/command" && rm -rf "$APP.old" || ok=0
  if [ "$ok" = 1 ] && [ -d "$APP" ]; then mv "$APP" "$APP.old" || ok=0; fi
fi
if [ "$ok" = 1 ]; then
  if mkdir -p "$APP" && mv "$SRC" "$APP/baristore" && mv "$WORK/command" "$CMD.new" &&
     python3 "$CMD.new" --version && mv "$CMD.new" "$CMD"; then
    rm -rf "$APP.old"
  else
    ok=0
    rm -f "$CMD.new"
    echo "Could not put BariStore in place."
    rm -rf "$APP"
    if [ -d "$APP.old" ]; then mv "$APP.old" "$APP"; fi
  fi
fi
rm -rf "$WORK"
if [ "$ok" = 1 ]; then
  # The pairing tool this branch held before (its pairing is taken over by BariStore at its first start).
  rm -rf "$DOCS/BariStore/pair.py" "$DOCS/BariStore/page.html" "$DOCS/BariStore/pairing"
  # The last words stand out: bold, a reverse-video command (dash's own printf; lines of 34 columns at most).
  printf '\n\033[1;32m✓ BariStore is installed.\033[0m\n\n'
  printf '\033[1mType \033[7m baristore \033[27m and press Return\033[0m\n'
  printf '\033[1mto open the store.\033[0m\n\n'
fi
