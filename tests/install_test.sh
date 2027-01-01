#!/bin/bash
# Installs Lumen TV for real. Only for a throw-away container (see test.yml).
set -euxo pipefail
[ -n "${CI:-}" ] || { echo "This changes the system it runs on." >&2; exit 1; }
cd "$(dirname "$0")/.."
export LUMEN_CHROOT=1 LUMEN_USER=tv
home=/opt/lumen

bash install.sh --no-android
test -x $home/bin/lumen-shell
test ! -e $home.new
test ! -e $home.old                     # nothing to go back to yet
visudo -c
su tv -c "sudo -n -l $home/bin/lumen-update rollback"
# The daily update covers Debian, Raspberry Pi, and nothing else.
apt-config dump | grep -F 'origin=Raspberry Pi Foundation'
unattended-upgrade --dry-run --debug 2>&1 | grep -F 'Allowed origins are'

echo old > $home/COMMIT
LUMEN_UPDATE=1 bash install.sh
test "$(cat $home.old/COMMIT)" = old
test "$(cat $home/COMMIT 2>/dev/null)" != old

su tv -c "sudo -n $home/bin/lumen-update rollback"
test "$(cat $home/COMMIT)" = old
su tv -c "sudo -n $home/bin/lumen-update rollback"
test "$(cat $home.old/COMMIT)" = old

# A version that cannot start must leave the installed one alone.
cp -r . /tmp/broken
echo 'this is not python' >> /tmp/broken/lumen/shell.py
echo keep > $home/marker
if LUMEN_UPDATE=1 bash /tmp/broken/install.sh; then exit 1; fi
test "$(cat $home/marker)" = keep
test ! -e $home.new
rm $home/marker
chmod -R a+rX .
