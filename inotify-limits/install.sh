#!/bin/bash
# Install the inotify limits as a sysctl.d file and apply them now.
set -euo pipefail
source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
root=${INOTIFY_LIMITS_ROOT:-} # tests only: a temporary root instead of /
if [[ -z $root && $EUID != 0 ]]; then
    exec sudo -- "$0" "$@"
fi
sysctl_cmd=${INOTIFY_LIMITS_SYSCTL:-sysctl}
source_conf="$source_dir/60-inotify-agents.conf"
conf="$root/etc/sysctl.d/60-inotify-agents.conf"
backup="$root/var/lib/linux-desktop-mods/inotify-limits/previous.conf"

if [[ -f $conf ]] && cmp -s -- "$source_conf" "$conf"; then
    echo 'Already configured.'
else
    if [[ -e $conf && ! -e $backup ]]; then
        install -d -m 700 -- "${backup%/*}"
        cp -p -- "$conf" "$backup"
        echo "Saved the previous file in $backup"
    fi
    install -D -m 644 -- "$source_conf" "$conf"
    echo "Installed $conf"
fi
"$sysctl_cmd" -p "$conf"
