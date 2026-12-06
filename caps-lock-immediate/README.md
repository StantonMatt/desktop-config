# Caps Lock on press

Makes Caps Lock toggle immediately on **press**, using keyd's `macro2(0, 0, macro(capslock))`. Adds `Restart=on-failure` and `RestartSec=1` to keyd's system service. Developed for Kubuntu 26.04 / KDE Plasma 6 on Wayland with Ubuntu keyd 2.5.0-5 (`/usr/bin/keyd.rvaiya`); no `keyd` command on PATH is needed.

```sh
./caps-lock-immediate/install.sh --dry-run
./caps-lock-immediate/install.sh
# Optional: cover only these connected physical keyboards (IDs are printed above):
./caps-lock-immediate/install.sh --ids 0001:0001 1038:1122
./caps-lock-immediate/rollback.sh
```

Scripts request sudo themselves. Python 3, systemd and apt are required; install uses `apt-get install -y keyd` when the package is missing. Dry run only reads and prints the plan: no package, config, state or service changes. No script reads key events or injects input.

Install detects connected physical keyboards with a full typing key set and Caps Lock, excluding sysfs virtual devices and names containing keyd, ydotool, libvirtualhid or Sunshine. Pointer endpoints (including gaming mice that advertise typing keys) are also excluded. It prints each name, event node, full keyd ID and destination config. `--ids` accepts `vendor:product` or `vendor:product:hash`, never `*`; each must match a connected physical keyboard. Connect keyboards before installing; rerun for a new one.

An existing winning config gets only its `[main] capslock` line replaced or added. Other bindings, IDs and sections stay intact, including Galaxy Book's `[control+meta] f24` touchpad binding from [galaxy-book-drivers-mods](https://github.com/puigjoaco/galaxy-book-drivers-mods). Devices sharing a config also share its Caps Lock binding, even if `--ids` selects only one. A keyboard without a matching config gets a dedicated `/etc/keyd/caps-lock-immediate-<full-id>.conf` with an exact, keyboard-only `k:` ID.

keyd uses **one config per device**: explicit prefix IDs beat `*`, while equal-ranked matches depend on load order. Install follows keyd 2.5's ID order, exclusions and keyboard/mouse prefixes; it refuses tied winning configs rather than shadowing a config and losing its other bindings. Includes, unsupported ID syntax, duplicate `[ids]`/`[main]` sections or Caps Lock assignments require manual resolution. A different existing `restart.conf` is also refused, so unrelated service directives cannot be overwritten. Matching behavior and ID hashes follow upstream [config.c](https://github.com/rvaiya/keyd/blob/v2.5.0/src/config.c), [daemon.c](https://github.com/rvaiya/keyd/blob/v2.5.0/src/daemon.c), and [device.c](https://github.com/rvaiya/keyd/blob/v2.5.0/src/device.c).

Never use `[global] macro_timeout = 2000000` for this. The old Galaxy Book workaround with `capslock = macro(capslock)` queued a roughly **2000-second timeout per press**, eventually aborting keyd with `src/keyboard.c:456: schedule_timeout: Assertion kbd->nr_timeouts < ARRAY_SIZE(kbd->timeouts)`. Caps Lock then silently returned to toggling on release. The new binding sets its own timeouts, so install leaves any `macro_timeout` in place (other macros may use it) and prints a warning.

Install backs up changed files, ownership and permissions in the private `/var/lib/desktop-config/caps-lock-immediate/manifest.json` before writing. It reloads systemd and restarts keyd only after changes (or restarts an inactive service), then checks the service, its effective restart settings and each selected ID/config's `DEVICE: match` in the current invocation's journal. Repeating the supplied configurations (tested on a desktop and two laptops) reports **Already configured** and makes no changes when the service is healthy; it does not adopt hand-installed files for rollback.

Rollback restores only recorded files, removes files created by this installer and retains the keyd package. It refuses later file edits, including a subsequently added Galaxy Book binding: reconcile those edits before rollback. Interrupted installs/rollbacks can be rolled back again using the same manifest. Empty directories may remain. To inspect matches manually, use `sudo journalctl -u keyd.service -b`.

Tests use sample configs and temporary directories, with package/service commands mocked:

```sh
python3 caps-lock-immediate/tests/config-test.py
shellcheck caps-lock-immediate/install.sh caps-lock-immediate/rollback.sh
```
