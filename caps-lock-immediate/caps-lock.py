#!/usr/bin/python3
"""Caps Lock installer. Pure planning helpers also run against test fixtures."""
import argparse
import base64
from collections import Counter
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time

BINDING = 'capslock = macro2(0, 0, macro(capslock))'
RESTART = b'[Service]\nRestart=on-failure\nRestartSec=1\n'
STATE = Path('/var/lib/desktop-config/caps-lock-immediate')
CONFIG = Path('/etc/keyd')
DROPIN = Path('/etc/systemd/system/keyd.service.d/restart.conf')
ID = r'[0-9a-f]{4}:[0-9a-f]{4}(?::[0-9a-f]{8})?'


def compact(value):
    return re.sub(r'\s+', '', value)


def entries(text):
    """Keep line indexes so unrelated bytes survive the merge."""
    section = None
    for index, line in enumerate(text.splitlines(keepends=True)):
        value = line.strip()
        if not value or value.startswith('#'):
            continue
        header = re.fullmatch(r'\[([^]]+)\]', value)
        if header:
            section = header[1]
            yield index, section, None
        else:
            if value.startswith('include ') or value.startswith('include\t'):
                raise ValueError('Includes need manual review; cannot prove config ownership')
            yield index, section, value


def config_ids(text):
    parsed = list(entries(text))
    headers = [section for _, section, value in parsed if value is None]
    if not headers or headers[0] != 'ids' or headers.count('ids') != 1:
        raise ValueError('Config must start with one [ids] section')
    ids = [value for _, section, value in parsed if section == 'ids' and value is not None]
    for value in ids:
        if value != '*' and not re.fullmatch(r'(?:-|k:|m:)?' + ID, value):
            raise ValueError(f'Unsupported/ambiguous keyd ID: {value}')
    return ids


def match_rank(ids, device_id, flags=1):
    """keyd v2.5.0 config_check_match: first matching ID; explicit=2, *=1."""
    for value in ids:
        if value == '*':
            continue
        prefix, allowed = value, 3
        if value.startswith(('k:', 'm:')):
            prefix, allowed = value[2:], 1 if value.startswith('k:') else 2
        elif value.startswith('-'):
            prefix, allowed = value[1:], 0
        if device_id.startswith(prefix):
            if not allowed:
                return 0
            if flags & allowed:
                return 2
    return int('*' in ids and flags != 2)


def merge(text):
    parsed = list(entries(text))
    mains = [i for i, section, value in parsed if value is None and section.split(':')[0] == 'main']
    if len(mains) > 1 or any(section != 'main' for _, section, value in parsed
                             if value is None and section.split(':')[0] == 'main'):
        raise ValueError('Ambiguous [main] sections')
    caps = [(i, value) for i, section, value in parsed
            if section == 'main' and value and re.match(r'capslock\s*=', value)]
    if len(caps) > 1:
        raise ValueError('Duplicate [main] capslock binding')
    timeouts = [(i, value.split('=', 1)[1].strip()) for i, section, value in parsed
                if section == 'global' and value and re.match(r'macro_timeout\s*=', value)]
    if len(timeouts) > 1:
        raise ValueError('Duplicate macro_timeout settings')
    # macro2 sets its own timeouts, so Caps Lock no longer uses macro_timeout;
    # keep it untouched because other (possibly implicit) macros may rely on it.
    warnings = ['Keeping [global] macro_timeout; Caps Lock no longer uses it'] if timeouts else []
    lines = text.splitlines(keepends=True)
    if caps:
        index, value = caps[0]
        if compact(value) != compact(BINDING):
            lines[index] = BINDING + '\n'
    elif mains:
        index = mains[0]
        lines[index] = lines[index].rstrip('\r\n') + '\n' + BINDING + '\n'
    else:
        if lines and not lines[-1].endswith('\n'):
            lines[-1] += '\n'
        lines.extend(['\n[main]\n', BINDING + '\n'])
    return ''.join(lines), warnings


def read_mask(path):
    # sysfs prints most-significant machine word first, with padding omitted.
    words = path.read_text().split()
    bits = os.sysconf('SC_LONG_BIT')
    return sum(int(word, 16) << (bits * i) for i, word in enumerate(reversed(words)))


def device_uid(num_keys, absolute, relative, name):
    # keyd v2.5.0 device.c generate_uid (x86 Linux signed char).
    value = 5183
    payload = list(num_keys.to_bytes(4, 'big')) + [absolute, relative]
    payload += [b if b < 128 else b - 256 for b in name]
    for byte in payload:
        value = (value * 33 + byte) & 0xffffffff
    return f'{value:08x}'


def detect(sys_input=Path('/sys/class/input')):
    result = []
    for event in sorted(sys_input.glob('event*')):
        device = event / 'device'
        name_bytes = (device / 'name').read_bytes().rstrip(b'\n')
        name = name_bytes.decode(errors='replace')
        if '/virtual/' in str(device.resolve()) or re.search(
                r'keyd|ydotool|libvirtualhid|sunshine', name, re.I):
            continue
        keys = read_mask(device / 'capabilities/key')
        # Full physical keyboard with Caps Lock, not a media/brightness interface.
        required = sum(1 << key for key in [*range(2, 12), *range(16, 22), 58])
        if keys & required != required:
            continue
        relative = read_mask(device / 'capabilities/rel') & 255
        absolute = read_mask(device / 'capabilities/abs') & 255
        # Gaming mice can advertise every typing key as programmable buttons.
        # Never grab their pointer endpoint as a supposedly physical keyboard.
        if keys & (1 << 272) and (relative & 3 == 3 or absolute & 3 == 3):
            continue
        vendor = int((device / 'id/vendor').read_text(), 16)
        product = int((device / 'id/product').read_text(), 16)
        uid = device_uid((keys & ((1 << 288) - 1)).bit_count(), absolute, relative, name_bytes)
        result.append(dict(id=f'{vendor:04x}:{product:04x}:{uid}', name=name,
                           event=event.name, flags=1 | (2 if relative or absolute else 0)))
    return result


def select(devices, requested):
    if not requested:
        selected = devices
    else:
        for value in requested:
            if not re.fullmatch(ID, value):
                raise ValueError(f'Use vendor:product[:hash] (no wildcard): {value}')
            if not any(d['id'].startswith(value) for d in devices):
                raise ValueError(f'ID {value} is not a connected physical Caps Lock keyboard')
        selected = [d for d in devices if any(d['id'].startswith(value) for value in requested)]
    if not selected:
        raise ValueError('No physical Caps Lock keyboards detected; connect one before installing')
    return selected


def plan(configs, devices, directory=None):
    directory = directory if directory is not None else CONFIG
    ids = {path: config_ids(text) for path, text in configs.items()}
    owners, missing = {}, []
    for device in devices:
        ranks = {path: match_rank(rules, device['id'], device['flags']) for path, rules in ids.items()}
        rank = max(ranks.values(), default=0)
        matches = [path for path, value in ranks.items() if rank and value == rank]
        if len(matches) > 1:
            raise ValueError(f'Ambiguous configs for {device["id"]}: {matches}')
        if matches:
            owners[device['id']] = matches[0]
        else:
            missing.append(device['id'])
    changes, warnings = {}, []
    for path in sorted(set(owners.values())):
        updated, notes = merge(configs[path])
        warnings.extend(f'{path}: {note}' for note in notes)
        if updated != configs[path]:
            changes[path] = updated.encode()
    for device_id in sorted(set(missing)):
        path = directory / ('caps-lock-immediate-' + device_id.replace(':', '-') + '.conf')
        if path in configs:
            raise ValueError(f'{path} exists but excludes its selected ID; resolve manually')
        changes[path] = ('[ids]\nk:' + device_id
                         + '\n\n[main]\n' + BINDING + '\n').encode()
        owners[device_id] = path
    return changes, owners, warnings


def run(*args):
    return subprocess.run(args, check=True, text=True, stdout=subprocess.PIPE).stdout


def snapshot(path):
    if path.is_symlink():
        raise ValueError(f'Refusing symlink: {path}')
    if not path.exists():
        return None
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f'Refusing non-regular or hard-linked file: {path}')
    return dict(data=base64.b64encode(path.read_bytes()).decode(),
                mode=stat.S_IMODE(info.st_mode), uid=info.st_uid, gid=info.st_gid)


def after_snapshot(data, before):
    return dict(data=base64.b64encode(data).decode(), mode=before['mode'] if before else 0o644,
                uid=before['uid'] if before else os.geteuid(), gid=before['gid'] if before else os.getegid())


def atomic_write(path, data, mode=0o600, uid=None, gid=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.caps-lock-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            if uid is not None and gid is not None:
                os.fchown(stream.fileno(), uid, gid)
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def restore(path, record):
    if record is None:
        path.unlink(missing_ok=True)
    else:
        atomic_write(path, base64.b64decode(record['data']), record['mode'], record['uid'], record['gid'])


def verify(owners, devices=None):
    # Use the current invocation only; historical matches can mask a startup failure.
    invocation = run('systemctl', 'show', '-P', 'InvocationID', 'keyd.service').strip()
    if not re.fullmatch(r'[0-9a-f]{32}', invocation):
        raise ValueError('keyd has no current systemd invocation')
    counts = Counter(d['id'] for d in devices) if devices else Counter(owners.keys())
    for _ in range(20):
        log = run('journalctl', '--no-pager', '-o', 'cat', f'_SYSTEMD_INVOCATION_ID={invocation}')
        log = re.sub(r'\x1b\[[0-9;]*m', '', log)
        matched = all(len(re.findall(r'DEVICE:\s+match\s+' + re.escape(device_id) + r'\s+'
                                    + re.escape(str(path)) + r'\s', log)) >= counts[device_id]
                      for device_id, path in owners.items())
        if matched:
            run('systemctl', 'is-active', '--quiet', 'keyd.service')
            current = run('systemctl', 'show', '-P', 'InvocationID', 'keyd.service').strip()
            if current == invocation:
                print('Verified keyd active and DEVICE: match for every selected ID/config.')
                return
            if not re.fullmatch(r'[0-9a-f]{32}', current):
                raise ValueError('keyd restarted and has no current invocation')
            invocation = current
        time.sleep(0.25)
    raise ValueError('Current keyd journal lacks selected DEVICE: match entries; inspect journalctl -u keyd')


def load_state():
    manifest = STATE / 'manifest.json'
    if not manifest.exists():
        return {'version': 1, 'files': {}}
    state = json.loads(manifest.read_text())
    if state.get('version') != 1 or not isinstance(state.get('files'), dict):
        raise ValueError('Invalid state manifest')
    return state


def save_state(state):
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    atomic_write(STATE / 'manifest.json', (json.dumps(state, indent=2) + '\n').encode())


def install(args):
    devices = select(detect(), args.ids)
    print('Selected physical keyboards:')
    for device in devices:
        print(f'  {device["id"]}  {device["name"]} ({device["event"]})')
    configs, observed = {}, {}
    for path in sorted(CONFIG.glob('*.conf')):
        observed[path] = snapshot(path)
        configs[path] = base64.b64decode(observed[path]['data']).decode()
    changes, owners, warnings = plan(configs, devices)
    for device_id, path in owners.items():
        print(f'  {device_id} -> {path} (all devices sharing this config share its Caps Lock binding)')
    for warning in warnings:
        print(f'Warning: {warning}', file=sys.stderr)
    previous = snapshot(DROPIN)
    observed[DROPIN] = previous
    if previous is None or base64.b64decode(previous['data']) != RESTART:
        # Never replace unrelated directives in an existing restart.conf.
        if previous is not None:
            raise ValueError(f'{DROPIN} differs; merge Restart=on-failure and RestartSec=1 manually')
        changes[DROPIN] = RESTART
    state = load_state()
    for path_text, record in state['files'].items():
        current = snapshot(Path(path_text))
        if current not in (record['before'], record['after']):
            raise ValueError(f'{path_text} changed since install; resolve before installing or rolling back')
    package_present = subprocess.run(['dpkg-query', '-W', '-f=${db:Status-Status}', 'keyd'],
                                     capture_output=True, text=True).stdout == 'installed'
    for path in changes:
        print(f'Would update {path}' if args.dry_run else f'Update {path}')
    if args.dry_run:
        if not package_present:
            print('Would install keyd with apt-get (retained on rollback).')
        if not changes and package_present:
            print('Already configured; dry run made no changes.')
        return
    if not package_present:
        run('apt-get', 'install', '-y', 'keyd')
    if set(CONFIG.glob('*.conf')) != set(configs):
        raise ValueError('keyd configs changed during planning; rerun install')
    for path, before in observed.items():
        if snapshot(path) != before:
            raise ValueError(f'{path} changed during planning; rerun install')
    # Record the complete transaction before writing any file. Retain first originals.
    for path, data in changes.items():
        before = snapshot(path)
        record = state['files'].get(str(path))
        state['files'][str(path)] = dict(before=record['before'] if record else before,
                                        after=after_snapshot(data, before))
    if changes:
        save_state(state)
        for path in changes:
            if snapshot(path) != observed.get(path):
                raise ValueError(f'{path} changed during install; refusing to overwrite')
            restore(path, state['files'][str(path)]['after'])
        run('systemctl', 'daemon-reload')
        run('systemctl', 'restart', 'keyd.service')
    elif subprocess.run(['systemctl', 'is-active', '--quiet', 'keyd.service']).returncode:
        run('systemctl', 'restart', 'keyd.service')
    verify(owners, devices)
    # Check the effective values too: a later drop-in can override restart.conf.
    if run('systemctl', 'show', '-P', 'Restart', 'keyd.service').strip() != 'on-failure' or \
            run('systemctl', 'show', '-P', 'RestartUSec', 'keyd.service').strip() != '1s':
        raise ValueError('Another systemd setting overrides restart.conf; inspect systemctl cat keyd')
    print('Installed Caps Lock on press.' if changes else 'Already configured; changed nothing.')


def rollback(args):
    state = load_state()
    changes = {}
    for path_text, record in state['files'].items():
        path = Path(path_text)
        current = snapshot(path)
        if current == record['before']:
            continue  # Also resumes a partially completed rollback.
        if current != record['after']:
            raise ValueError(f'{path} changed since install; refusing to overwrite later edits')
        changes[path] = record['before']
    for path in changes:
        print(f'Would restore {path}' if args.dry_run else f'Restore {path}')
    if args.dry_run:
        return
    for path, original in changes.items():
        if snapshot(path) != state['files'][str(path)]['after']:
            raise ValueError(f'{path} changed during rollback; refusing to overwrite')
        restore(path, original)
    if state['files']:
        run('systemctl', 'daemon-reload')
        run('systemctl', 'restart', 'keyd.service')
        run('systemctl', 'is-active', '--quiet', 'keyd.service')
        # Keep recovery state until the service operation succeeds.
        (STATE / 'manifest.json').unlink()
    print('Restored files changed by this tweak; keyd package retained.' if state['files'] else 'Nothing to roll back.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['install', 'rollback'])
    parser.add_argument('--dry-run', action='store_true', help='plan only; no files, apt or services changed')
    parser.add_argument('--ids', nargs='+', help='connected physical vendor:product[:hash] IDs (install only)')
    args = parser.parse_args()
    if args.action == 'rollback' and args.ids:
        parser.error('--ids is for install only')
    if os.geteuid() != 0:
        parser.error('run install.sh / rollback.sh with sudo')
    if args.dry_run:
        # Avoid even a state/lock-file write in dry-run mode.
        (install if args.action == 'install' else rollback)(args)
        return
    # Lock an existing directory inode: a true no-op creates no state or lock file.
    lock = os.open('/etc', os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            (install if args.action == 'install' else rollback)(args)
        except (ValueError, OSError, subprocess.CalledProcessError):
            print('Recovery: run caps-lock-immediate/rollback.sh; backups: ' + str(STATE), file=sys.stderr)
            raise
    finally:
        os.close(lock)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f'Error: {error}')
