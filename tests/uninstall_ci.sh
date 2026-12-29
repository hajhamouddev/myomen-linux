#!/usr/bin/env bash
# Runs the real uninstaller next to files and a process that are not the app's.
# CI only: on your own machine it would uninstall MyOmen.
set -euo pipefail
[ "${GITHUB_ACTIONS:-}" = true ] || { echo "CI only"; exit 1; }
cd "$(dirname "$0")/.."

uid="$(id -u)"
work="$(mktemp -d)"
mkdir -p "$work/omensense" "$work/myomen-notes"
echo 'import time; time.sleep(120)' | tee "$work/omensense/__main__.py" > "$work/myomen-notes/other.py"

touch /tmp/phenomenon.txt /tmp/omen-eq-test.conf "/tmp/myomen-$uid.sock"
(cd "$work" && exec /usr/bin/python3 -m omensense --tray) & app=$!
/usr/bin/python3 "$work/myomen-notes/other.py" & other=$!
sleep 1
kill -0 "$app"; kill -0 "$other"

# By full path, in a folder with "myomen" in its name: the old version killed itself here.
sudo bash "$PWD/uninstall.sh"

fail() { echo "FAIL: $1"; exit 1; }
[ -e /tmp/phenomenon.txt ] || fail "deleted a file that is not the app's"
kill -0 "$other" 2>/dev/null || fail "killed a process that is not the app"
[ ! -e /tmp/omen-eq-test.conf ] || fail "left a speaker preset behind"
[ ! -e "/tmp/myomen-$uid.sock" ] || fail "left the socket behind"
wait "$app" 2>/dev/null && fail "the app is still running"
kill "$other"
echo "OK"
