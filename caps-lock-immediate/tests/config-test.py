#!/usr/bin/python3
"""Pure fixtures and temporary-root transactions: no live input/services/configs."""
import argparse
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location('caps', Path(__file__).resolve().parents[1] / 'caps-lock.py')
caps = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(caps)

F24 = '[control+meta]\nf24 = command(/usr/local/bin/galaxybook-touchpad-toggle)\n'


def config(ids='0001:0001', binding=caps.BINDING):
    return f'[ids]\n{ids}\n\n[main]\n{binding}\n'


def device(value='0001:0001:12345678', flags=1):
    return dict(id=value, name='Physical keyboard', event='event1', flags=flags)


class MergeTest(unittest.TestCase):
    def test_three_current_machines_are_byte_identical(self):
        cases = [config('31e3:1322:95caaa7f'), config('0001:0001\n1038:1122'), config() + '\n' + F24]
        for text in cases:
            with self.subTest(text=text):
                self.assertEqual(caps.merge(text), (text, []))

    def test_old_crash_pattern_only_changes_caps(self):
        text = config(binding='capslock = macro(capslock)') + '\n[global]\nmacro_timeout = 2000000\n' + F24
        updated, notes = caps.merge(text)
        self.assertEqual(updated, config() + '\n[global]\nmacro_timeout = 2000000\n' + F24)
        self.assertTrue(notes)
        self.assertEqual(caps.merge(updated)[0], updated)

    def test_other_macros_and_other_timeouts_are_retained_with_warning(self):
        for value, other in [('2000000', 'a = macro(b)\n'), ('500', ''), ('2000000', 'a = macro2(0, 0, b)\n')]:
            text = config(binding='capslock = macro(capslock)') + other + f'[global]\nmacro_timeout = {value}\n'
            updated, notes = caps.merge(text)
            self.assertIn(f'macro_timeout = {value}', updated)
            self.assertTrue(notes)
        updated, notes = caps.merge(config() + '[global]\nmacro_timeout = 2000000\n')
        self.assertIn('2000000', updated)
        self.assertTrue(notes)

    def test_unrelated_sections_bytes_and_no_final_newline(self):
        text = '# comment\n[ids]\n0001:0001\n[main]\na = b\n\n' + F24 + '[shift]\na = command(echo "#hello")'
        updated, _ = caps.merge(text)
        self.assertEqual(updated, text.replace('[main]\n', '[main]\n' + caps.BINDING + '\n'))
        self.assertEqual(caps.merge(updated)[0], updated)
        self.assertIn(caps.BINDING, caps.merge('[ids]\n0001:0001')[0])
        self.assertIn('[main]\n' + caps.BINDING, caps.merge('[ids]\n0001:0001\n[main]')[0])

    def test_ambiguities_and_includes_refused(self):
        for text in [config() + '[main]\na=b\n', config() + 'capslock=a\n', config() + '[main:C]\na=b\n',
                     config() + 'include other.conf\n', config() + '[global]\nmacro_timeout=1\nmacro_timeout=2\n']:
            with self.subTest(text=text), self.assertRaises(ValueError):
                caps.merge(text)

    def test_galaxybook_merger_coexistence(self):
        # Same shape as galaxy-book-drivers-mods/lib/keyd-merge.py's output, retained byte-for-byte.
        old = config(binding='capslock = esc') + '\n' + F24
        self.assertEqual(caps.merge(old)[0], config() + '\n' + F24)


class PlanningTest(unittest.TestCase):
    def test_explicit_beats_wildcard_without_creating_config(self):
        exact, wildcard = Path('/conf/default.conf'), Path('/conf/all.conf')
        changes, owners, _ = caps.plan({exact: config() + F24, wildcard: config('*', 'a = b')}, [device()])
        self.assertEqual(changes, {})
        self.assertEqual(owners, {device()['id']: exact})

    def test_equal_rank_matches_refused(self):
        for first, second in [('0001:0001', '0001:0001:12345678'), ('*', '*')]:
            with self.assertRaises(ValueError):
                caps.plan({Path('a.conf'): config(first), Path('b.conf'): config(second)}, [device()])

    def test_wildcard_is_merged_not_shadowed(self):
        path = Path('/conf/default.conf')
        changes, owners, _ = caps.plan({path: config('*', 'a = b') + F24}, [device()])
        self.assertEqual(list(changes), [path])
        self.assertEqual(owners[device()['id']], path)
        self.assertIn(F24, changes[path].decode())

    def test_exclusion_and_typed_ids_match_source_order(self):
        self.assertEqual(caps.match_rank(['*', '-0001:0001'], device()['id']), 0)
        self.assertEqual(caps.match_rank(['0001:0001', '-0001:0001'], device()['id']), 2)
        self.assertEqual(caps.match_rank(['m:0001:0001'], device()['id']), 0)
        self.assertEqual(caps.match_rank(['m:0001:0001'], device()['id'], 3), 2)
        self.assertEqual(caps.match_rank(['*'], device()['id'], 2), 0)
        self.assertEqual(caps.match_rank(['k:0001:0001'], device()['id']), 2)

    def test_missing_ids_create_exact_keyboard_only_configs_and_rerun_is_noop(self):
        devices = [device(), device('1038:1122:abcdef01')]
        changes, _, _ = caps.plan({}, devices, Path('/conf'))
        self.assertEqual(len(changes), 2)
        for value in changes.values():
            self.assertIn(b'[ids]\nk:', value)
            self.assertNotIn(b'*', value)
        self.assertEqual(caps.plan({p: b.decode() for p, b in changes.items()}, devices)[0], {})

    def test_invalid_ids_duplicate_ids_and_inline_comments_refused(self):
        for ids in ['0001', '0001:0001 # not a keyd comment', 'k:*']:
            with self.assertRaises(ValueError):
                caps.config_ids(config(ids))
        with self.assertRaises(ValueError):
            caps.config_ids(config() + '[ids]\n0001:0001\n')

    def test_overrides_only_connected_physical_ids(self):
        devices = [device(), device('1038:1122:abcdef01')]
        self.assertEqual(caps.select(devices, ['1038:1122']), devices[1:])
        for requested in [['*'], ['ffff:ffff'], ['0001:0001:00000000']]:
            with self.assertRaises(ValueError):
                caps.select(devices, requested)


class DetectionTest(unittest.TestCase):
    def test_sysfs_excludes_virtual_and_media_and_computes_uid(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            full = sum(1 << k for k in [*range(2, 12), *range(16, 22), 58])
            for n, name, mask in [(0, 'USB Keyboard', full), (1, 'ydotoold', full),
                                  (2, 'libvirtualhid Keyboard', full), (3, 'Sunshine', full),
                                  (4, 'keyd virtual keyboard', full), (5, 'Media keys', 1 << 115),
                                  (6, 'Gaming mouse advertising typing keys', full | (1 << 272))]:
                dev = root / f'event{n}/device'
                (dev / 'capabilities').mkdir(parents=True)
                (dev / 'id').mkdir()
                (dev / 'name').write_text(name + '\n')
                for key, value in [('key', mask), ('rel', 3 if n == 6 else 0), ('abs', 0)]:
                    (dev / f'capabilities/{key}').write_text(f'{value:x}\n')
                (dev / 'id/vendor').write_text('0001\n')
                (dev / 'id/product').write_text('0001\n')
            found = caps.detect(root)
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]['name'], 'USB Keyboard')
            # Independently computed using upstream v2.5.0 generate_uid compiled as C.
            self.assertEqual(found[0]['id'], '0001:0001:3d0e4d0b')
            # sysfs virtual subtree is excluded even with a convincing name.
            target = root / 'virtual/input/input1'
            target.parent.mkdir(parents=True)
            (root / 'event0/device').rename(target)
            (root / 'event0/device').symlink_to(target)
            self.assertEqual(caps.detect(root), [])

    def test_machine_word_masks(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'mask'
            path.write_text('1 0')
            self.assertEqual(caps.read_mask(path), 1 << os.sysconf('SC_LONG_BIT'))


class TransactionTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.config = root / 'etc/keyd'
        self.config.mkdir(parents=True)
        self.dropin = root / 'etc/systemd/system/keyd.service.d/restart.conf'
        self.state = root / 'state'
        for name, value in [('CONFIG', self.config), ('DROPIN', self.dropin), ('STATE', self.state)]:
            patcher = patch.object(caps, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for name, value in [('detect', [device()]), ('verify', None), ('run', '')]:
            patcher = patch.object(caps, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(caps.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, 'installed'))
        patcher.start()
        self.addCleanup(patcher.stop)
        caps.run.side_effect = self.runtime
        self.args = argparse.Namespace(ids=None, dry_run=False)

    @staticmethod
    def runtime(*args):
        if args[:4] == ('systemctl', 'show', '-P', 'Restart'):
            return 'on-failure\n'
        if args[:4] == ('systemctl', 'show', '-P', 'RestartUSec'):
            return '1s\n'
        return ''

    def test_existing_machine_is_noop_including_state_and_service(self):
        path = self.config / 'default.conf'
        self.dropin.parent.mkdir(parents=True)
        self.dropin.write_bytes(caps.RESTART)
        for ids, suffix, devices in [
                ('31e3:1322:95caaa7f', '', [device('31e3:1322:95caaa7f')]),
                ('0001:0001\n1038:1122', '', [device(), device('1038:1122:abcdef01')]),
                ('0001:0001', F24, [device()])]:
            with self.subTest(ids=ids):
                path.write_text(config(ids) + suffix)
                original = (path.stat().st_mtime_ns, self.dropin.stat().st_mtime_ns)
                caps.detect.return_value = devices
                caps.run.reset_mock()
                caps.install(self.args)
                self.assertFalse(self.state.exists())
                self.assertEqual(original, (path.stat().st_mtime_ns, self.dropin.stat().st_mtime_ns))
                self.assertFalse(any('restart' in call.args or 'daemon-reload' in call.args for call in caps.run.call_args_list))

    def test_install_rerun_and_exact_rollback(self):
        path = self.config / 'default.conf'
        before = config(binding='capslock = macro(capslock)') + F24 + '[global]\nmacro_timeout = 2000000\n'
        path.write_text(before)
        path.chmod(0o640)
        caps.install(self.args)
        manifest = (self.state / 'manifest.json').read_bytes()
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)
        caps.install(self.args)
        self.assertEqual((self.state / 'manifest.json').read_bytes(), manifest)
        caps.rollback(self.args)
        self.assertEqual(path.read_text(), before)
        self.assertFalse(self.dropin.exists())
        self.assertFalse((self.state / 'manifest.json').exists())
        caps.rollback(self.args)

    def test_drift_refuses_all_writes(self):
        path = self.config / 'default.conf'
        path.write_text(config(binding='capslock = esc'))
        caps.install(self.args)
        path.write_text(path.read_text() + F24)
        for operation in [caps.install, caps.rollback]:
            with self.assertRaises(ValueError):
                operation(self.args)
            self.assertEqual(self.dropin.read_bytes(), caps.RESTART)

    def test_partial_install_rollback_and_retry(self):
        path = self.config / 'default.conf'
        original = config(binding='capslock = esc')
        path.write_text(original)
        real_restore = caps.restore
        count = 0

        def fail_second(path, data):
            nonlocal count
            count += 1
            if count == 2:
                raise OSError('injected write failure')
            real_restore(path, data)

        with patch.object(caps, 'restore', side_effect=fail_second):
            with self.assertRaises(OSError):
                caps.install(self.args)
        self.assertTrue((self.state / 'manifest.json').exists())
        caps.rollback(self.args)
        self.assertEqual(path.read_text(), original)
        self.assertFalse(self.dropin.exists())

    def test_dry_run_never_changes_files_or_services(self):
        self.args.dry_run = True
        caps.install(self.args)
        self.assertFalse(self.state.exists())
        self.assertFalse(self.dropin.exists())
        self.assertEqual(list(self.config.iterdir()), [])
        caps.run.assert_not_called()

    def test_new_files_install_and_rollback(self):
        caps.install(self.args)
        installed = list(self.config.glob('*.conf'))
        self.assertEqual(len(installed), 1)
        self.assertIn('k:0001:0001:12345678', installed[0].read_text())
        caps.rollback(self.args)
        self.assertEqual(list(self.config.iterdir()), [])
        self.assertFalse(self.dropin.exists())

    def test_config_changed_during_planning_is_not_overwritten(self):
        path = self.config / 'default.conf'
        path.write_text(config(binding='capslock = esc'))
        def concurrent_edit(*args, **kwargs):
            path.write_text(config(binding='capslock = esc') + F24)
            return subprocess.CompletedProcess([], 0, 'installed')
        with patch.object(caps.subprocess, 'run', side_effect=concurrent_edit):
            with self.assertRaises(ValueError):
                caps.install(self.args)
        self.assertIn(F24, path.read_text())
        self.assertFalse(self.state.exists())

    def test_custom_restart_dropin_and_symlinks_refused(self):
        self.dropin.parent.mkdir(parents=True)
        self.dropin.write_text('[Service]\nEnvironment=OTHER=1\n')
        with self.assertRaises(ValueError):
            caps.install(self.args)
        self.dropin.unlink()
        path = self.config / 'default.conf'
        path.symlink_to(self.dropin)
        with self.assertRaises(ValueError):
            caps.install(self.args)


class JournalTest(unittest.TestCase):
    def test_only_current_invocation_exact_ids_and_config_paths_satisfy_verification(self):
        owner = {device()['id']: Path('/etc/keyd/default.conf')}
        calls = []

        def fake(*args):
            calls.append(args)
            if args[0] == 'journalctl':
                self.assertIn('_SYSTEMD_INVOCATION_ID=' + 'a' * 32, args)
                return 'DEVICE: match    0001:0001:12345678  /etc/keyd/default.conf\t(Keyboard)\n'
            if 'InvocationID' in args:
                return 'a' * 32 + '\n'
            return ''

        with patch.object(caps, 'run', side_effect=fake):
            caps.verify(owner)
        self.assertTrue(any('is-active' in call for call in calls))
        with patch.object(caps, 'run', return_value='a' * 32), patch.object(caps.time, 'sleep'):
            with self.assertRaises(ValueError):
                caps.verify(owner)

    def test_duplicate_device_ids_need_two_matches(self):
        owner = {device()['id']: Path('/etc/keyd/default.conf')}
        def fake(*args):
            if args[0] == 'journalctl':
                return 'DEVICE: match 0001:0001:12345678 /etc/keyd/default.conf\t(Keyboard)\n'
            return 'a' * 32
        with patch.object(caps, 'run', side_effect=fake), patch.object(caps.time, 'sleep'):
            with self.assertRaises(ValueError):
                caps.verify(owner, [device(), device()])

    def test_restart_during_verification_cannot_use_previous_invocation_matches(self):
        owner = {device()['id']: Path('/etc/keyd/default.conf')}
        invocation_reads = 0
        def fake(*args):
            nonlocal invocation_reads
            if 'InvocationID' in args:
                invocation_reads += 1
                return ('a' if invocation_reads == 1 else 'b') * 32
            if args[0] == 'journalctl' and args[-1] == '_SYSTEMD_INVOCATION_ID=' + 'a' * 32:
                return 'DEVICE: match 0001:0001:12345678 /etc/keyd/default.conf\t(Keyboard)\n'
            return ''
        with patch.object(caps, 'run', side_effect=fake), patch.object(caps.time, 'sleep'):
            with self.assertRaises(ValueError):
                caps.verify(owner)


if __name__ == '__main__':
    unittest.main()
