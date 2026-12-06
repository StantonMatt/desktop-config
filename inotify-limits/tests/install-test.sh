#!/bin/bash
# Runs install.sh and rollback.sh against a temporary root with a stub sysctl.
set -euo pipefail
dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export INOTIFY_LIMITS_ROOT="$work/root" INOTIFY_LIMITS_SYSCTL="$work/sysctl"
printf '#!/bin/bash\necho "sysctl $*" >>"%s/sysctl.log"\n' "$work" >"$work/sysctl"
chmod +x "$work/sysctl"
conf="$INOTIFY_LIMITS_ROOT/etc/sysctl.d/60-inotify-agents.conf"
backup="$INOTIFY_LIMITS_ROOT/var/lib/linux-desktop-mods/inotify-limits/previous.conf"
failures=0
expect() { # description, expected, actual
    if [[ $2 == "$3" ]]; then echo "ok   $1"; else echo "FAIL $1: expected [$2], got [$3]"; failures=$((failures + 1)); fi
}

"$dir/install.sh" >/dev/null
expect 'fresh install writes the file' same "$(cmp -s "$dir/60-inotify-agents.conf" "$conf" && echo same || echo different)"
expect 'file mode is 644' 644 "$(stat -c %a "$conf")"
expect 'limits are applied' "sysctl -p $conf" "$(tail -n1 "$work/sysctl.log")"
expect 'rerun reports already configured' 'Already configured.' "$("$dir/install.sh" | head -n1)"
expect 'rerun applies again' 2 "$(wc -l <"$work/sysctl.log")"
"$dir/rollback.sh" >/dev/null
expect 'rollback removes the file' no "$([[ -e $conf ]] && echo yes || echo no)"
expect 'rollback without install' 'Not installed.' "$("$dir/rollback.sh")"

echo 'fs.inotify.max_user_watches=524288' >"$conf"
"$dir/install.sh" >/dev/null
expect 'a different file is saved' 'fs.inotify.max_user_watches=524288' "$(cat "$backup")"
"$dir/rollback.sh" >/dev/null
expect 'rollback restores the saved file' 'fs.inotify.max_user_watches=524288' "$(cat "$conf")"
expect 'rollback clears the saved copy' no "$([[ -e $backup ]] && echo yes || echo no)"

"$dir/install.sh" >/dev/null
echo '# edited' >>"$conf"
expect 'rollback refuses an edited file' 1 "$("$dir/rollback.sh" >/dev/null 2>&1; echo $?)"
expect 'edited file is kept' '# edited' "$(tail -n1 "$conf")"

if ((failures)); then echo "$failures failed."; exit 1; fi
echo 'All passed.'
