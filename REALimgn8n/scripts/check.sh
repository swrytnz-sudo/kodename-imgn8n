#!/usr/bin/env sh
# Integrity report. Prints no tokens. Run: sh scripts/check.sh
cd "$(dirname "$0")/.." || exit 1
PYTHON=$(command -v python || command -v python3)
[ -n "$PYTHON" ] || { echo "python not found"; exit 1; }

echo "== code"
echo "folder: $(pwd -P)"
if git log -1 --format='commit %h %cd %s' --date=short; then
    changed=$(git status --porcelain .)
    echo "${changed:-no local changes}"
else
    echo "cannot read git history (message above)"
fi 2>&1

echo "== service"
sh scripts/phone.sh status
"$PYTHON" -m imgn8.client call ping 2>&1 | tail -n 1

echo "== tests (about 30 seconds)"
out=$(env -u TMUX timeout 120 "$PYTHON" -W ignore::ResourceWarning -m unittest tests.test_e2e tests.test_processes 2>&1)
code=$?
echo "$out" | grep -E '^(ERROR|FAIL|Ran |OK|[A-Za-z]*Error)' | head -n 20
echo "test exit code: $code"

echo "== last errors"
grep '"error"' "$HOME/.imgn8/logs/system.log" 2>/dev/null | tail -n 5
echo "== end"
