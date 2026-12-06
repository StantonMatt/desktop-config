# inotify limits

Raises the per-user inotify limits so many agent sessions, editors and test watchers can run at once. With the default of 128 or KDE's 256 instances, Plasma warned at 103 % of 256 and file watchers started failing.

| Setting | Value |
| --- | --- |
| `fs.inotify.max_user_instances` | 1024 |
| `fs.inotify.max_user_watches` | 1048576 |

```sh
./inotify-limits/install.sh
./inotify-limits/rollback.sh
```

Both scripts ask for sudo themselves. Install copies `60-inotify-agents.conf` to `/etc/sysctl.d/` and applies it at once with `sysctl -p`; it is loaded again at every boot. A rerun reports **Already configured**. If a different file already exists at that path, install saves it in `/var/lib/linux-desktop-mods/inotify-limits/previous.conf` first.

KDE's inotify survey may write `/etc/sysctl.d/50-kde-inotify-survey-max_user_instances.conf` with 256 instances. Files load in name order, so `60-` is applied after it and wins.

Rollback removes the file, or puts back the saved one, and refuses if the installed file was edited. The running limits stay until the next boot.

Tests use a temporary root and a stub `sysctl`:

```sh
./inotify-limits/tests/install-test.sh
shellcheck inotify-limits/install.sh inotify-limits/rollback.sh inotify-limits/tests/install-test.sh
```
