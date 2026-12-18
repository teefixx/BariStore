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
git show "$base:$init" > "$init"
git add "$init"
git diff --binary "$base" "$tip" -- . ':(exclude).github' | git apply --3way --index --allow-empty
python3 - <<'PY'
from pathlib import Path
import os
import re
p = Path("baristore/__init__.py")
s, count = re.subn(r'^VERSION = "(\d+\.\d+\.\d+)"$', r'VERSION = "\1-appnest.' + os.environ["GITHUB_RUN_NUMBER"] + '"', p.read_text(), flags=re.M)
if count != 1:
    raise ValueError("Unexpected upstream version")
p.write_text(s)
PY
echo "$tip" > .github/upstream-sha
git add "$init" .github/upstream-sha
git diff --cached --check -- .github/upstream-sha
