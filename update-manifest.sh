#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
lib=/usr/local/lib/wow-config
target="$lib/config_capture.py"
echo '57bd584b51fe7163f19bf9e61c9d333c633af5340879366d7cb966cf5d3ba614  /usr/local/lib/wow-config/config_capture.py' | sha256sum -c -
test ! -e "$lib/config_capture.before-manifest"
install -m 755 config_capture.py "$lib/config_capture.next"
cp -p "$target" "$lib/config_capture.before-manifest"
mv -f "$lib/config_capture.next" "$target"
if ! /usr/local/sbin/wow-config manual; then
    mv -f "$lib/config_capture.before-manifest" "$target"
    echo "Capture failed. Previous collector restored." >&2
    exit 1
fi
echo 'Collector updated. Daily timer unchanged.'
