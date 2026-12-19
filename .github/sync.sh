#!/usr/bin/env bash
# Reproduce the same tree in the test job and the publishing job.
set -euo pipefail
base=$(cat .github/upstream-sha)
tip=$1
[[ "$base" =~ ^[0-9a-f]{40}$ && "$tip" =~ ^[0-9a-f]{40}$ ]]
git fetch -q --no-tags https://github.com/barismd/BariStore.git "$tip"
git merge-base --is-ancestor "$base" "$tip"
if [[ "$base" == "$tip" ]]; then
  exit 0
fi
# Keep this fork's automation. Merge application changes with Git's three-way
# conflict detection, using the original version line as the merge base.
init=baristore/__init__.py
if ! git diff --quiet "$base" "$tip" -- "$init"; then
  git show "$base:$init" > "$init"
  git add "$init"
fi
git diff --binary "$base" "$tip" -- . ':(exclude).github' | git apply --3way --index --allow-empty
# Only shipped application files count. Keep syncing docs, screenshots and tests.
python3 - "$tip" <<'PYTHON'
from pathlib import Path
import re
import subprocess
import sys

p = Path("baristore/__init__.py")
previous = subprocess.check_output(["git", "show", "HEAD:" + str(p)]).decode()
version = re.compile(r'^VERSION = "(\d+\.\d+\.\d+)(?:-appnest\.(\d+))?"$', re.M)
old = version.search(previous)
current = p.read_text()
new = version.search(subprocess.check_output(["git", "show", sys.argv[1] + ":" + str(p)]).decode())
if not old or not old[2] or not new or not version.search(current):
    raise ValueError("Unexpected BariStore version")

paths = subprocess.check_output([
    "git", "diff", "--cached", "--name-only", "-z", "--no-renames", "HEAD", "--",
    "baristore/", ":(exclude)baristore/docs/", ":(exclude)baristore/screenshots/",
]).split(b"\0")
changed = any(path.endswith((b".py", b".js", b".css", b".html", b".json", b".cer"))
              for path in paths if path != b"baristore/__init__.py")
if changed or version.sub("", previous) != version.sub("", current):
    label = f'VERSION = "{new[1]}-appnest.{int(old[2]) + 1}"'
else:
    label = old[0]
p.write_text(version.sub(label, current))
PYTHON
echo "$tip" > .github/upstream-sha
git add "$init" .github/upstream-sha
git diff --cached --check -- .github/upstream-sha
