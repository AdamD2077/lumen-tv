#!/bin/bash
# Types text into a GTK field inside a headless sway, the way the on-screen
# keyboard and the phone do, and checks what arrived. Needs the installed packages.
set -euo pipefail
cd "$(dirname "$0")/.."
XDG_RUNTIME_DIR="$(mktemp -d)"
export XDG_RUNTIME_DIR
export WLR_BACKENDS=headless WLR_RENDERER=pixman WLR_LIBINPUT_NO_DEVICES=1 GSK_RENDERER=cairo
conf="$XDG_RUNTIME_DIR/sway.conf"
echo "exec sh -c 'timeout 60 python3 tests/typing_test.py >$XDG_RUNTIME_DIR/result 2>&1; swaymsg exit'" > "$conf"
timeout 90 dbus-run-session sway -c "$conf" || true
cat "$XDG_RUNTIME_DIR/result"
grep -qx PASS "$XDG_RUNTIME_DIR/result"
