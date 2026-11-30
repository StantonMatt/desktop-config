#!/bin/bash
# Configure physical keyboards; never inject input or read key events.
set -euo pipefail
source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
if [[ $EUID != 0 && " ${*} " != *" --help "* ]]; then
    exec sudo -- "$0" "$@"
fi
exec python3 "$source_dir/caps-lock.py" install "$@"
