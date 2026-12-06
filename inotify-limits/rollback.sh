#!/bin/bash
# Remove the inotify limits file, or put back the file it replaced.
set -euo pipefail
source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
root=${INOTIFY_LIMITS_ROOT:-} # tests only: a temporary root instead of /
if [[ -z $root && $EUID != 0 ]]; then
    exec sudo -- "$0" "$@"
fi
conf="$root/etc/sysctl.d/60-inotify-agents.conf"
backup="$root/var/lib/linux-desktop-mods/inotify-limits/previous.conf"

if [[ ! -e $conf ]]; then
    echo 'Not installed.'
    exit 0
fi
if ! cmp -s -- "$source_dir/60-inotify-agents.conf" "$conf"; then
    echo "$conf was edited after install; remove or restore it by hand." >&2
    exit 1
fi
if [[ -e $backup ]]; then
    mv -- "$backup" "$conf"
    rmdir -- "${backup%/*}" 2>/dev/null || true
    echo "Restored the previous $conf"
else
    rm -- "$conf"
    echo "Removed $conf"
fi
echo 'The running limits stay until the next boot.'
