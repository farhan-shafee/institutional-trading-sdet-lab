"""Exact v5 replacements and historical qualification boundaries."""
import ast
import contextlib
import importlib.util
import io
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/fix-session'))
from gate import GateError, require_same_inputs
import preservation_v4 as v4
import preservation_v5 as v5
import preservation_v5_controls as controls


class PreservationV5(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for name in controls.frozen_paths(ROOT):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((ROOT / name).read_bytes())

    def verify(self):
        v5.verify_preserved(self.root, v5.load_preservation(self.root)['files'])

    def test_exact_three_replacements_and_reviewed_manifest(self):
        old, new = v4.load_preservation(self.root), v5.load_preservation(self.root)
        self.assertEqual(len(old['files']), 434)
        self.assertEqual(len(new['files']), 434)
        self.assertEqual({p for p in old['files'] if old['files'][p] != new['files'][p]},
                         v5.APPROVED_PATHS)
        original = json.loads((self.root / 'tools/fix-session/preservation.json').read_text())['files']
        self.assertEqual(sum(original[p] != new['files'][p] for p in original), 21)
        self.assertEqual((new['version'], new['preserved_original_files'],
                          new['reviewed_replacements']), (5, 413, 21))
        self.verify()
        with self.assertRaisesRegex(GateError, '^SOURCE_PRESERVATION$'):
            v4.verify_preserved(self.root, old['files'])

    def test_every_other_original_file_stays_protected(self):
        path = self.root / 'app/server/fixed-income.ts'
        path.write_bytes(path.read_bytes() + b'unauthorized')
        with self.assertRaisesRegex(GateError, '^SOURCE_PRESERVATION$'):
            self.verify()

    def test_each_changed_file_and_manifest_requires_exact_bytes(self):
        for name in v5.APPROVED_PATHS | {'package.json'}:
            with self.subTest(name=name):
                path = self.root / name
                raw = path.read_bytes()
                try:
                    path.write_bytes(raw + b'changed')
                    with self.assertRaisesRegex(GateError, '^SOURCE_PRESERVATION$'):
                        self.verify()
                finally:
                    path.write_bytes(raw)
        self.verify()

    def test_missing_or_changed_contract_fails_closed(self):
        for name in ('preservation.json', 'preservation-v2.json', 'preservation-v3.json',
                     'preservation-v4.json', 'preservation-v5.json'):
            path = self.root / 'tools/fix-session' / name
            raw = path.read_bytes()
            try:
                path.unlink()
                with self.assertRaisesRegex(GateError, '^SOURCE_PRESERVATION$'):
                    v5.load_preservation(self.root)
                path.write_bytes(raw + b' ')
                with self.assertRaisesRegex(GateError, '^SOURCE_PRESERVATION$'):
                    v5.load_preservation(self.root)
            finally:
                path.write_bytes(raw)

    def test_historical_stage_preserves_old_bytes_and_never_changes_live_source(self):
        before = v5.input_identity(self.root, controls.frozen_paths(self.root))
        with tempfile.TemporaryDirectory() as directory:
            stage = Path(directory)
            controls.stage_v4_controls(self.root, stage)
            old = v4.load_preservation(stage)
            v4.verify_preserved(stage, old['files'])
            for name, digest in v5.load_preservation(self.root)['historical_control_files'].items():
                self.assertEqual(hashlib.sha256((stage / name).read_bytes()).hexdigest(), digest)
            self.assertFalse((stage / v5.CONTRACT).exists())
            with self.assertRaisesRegex(GateError, '^SOURCE_PRESERVATION$'):
                v5.load_preservation(stage)
        require_same_inputs(before, v5.input_identity(self.root, controls.frozen_paths(self.root)))

    def test_historical_archive_tamper_refused(self):
        path = self.root / v5.FIXTURE
        path.write_bytes(path.read_bytes() + b'changed')
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(GateError, '^SOURCE_PRESERVATION$'):
                controls.stage_v4_controls(self.root, Path(directory))

    def test_unpinned_historical_control_refused(self):
        path = self.root / 'tests/preservation-v4/test_v4_controls.py'
        path.write_bytes(path.read_bytes() + b'changed')
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(GateError, '^SOURCE_PRESERVATION$'):
                controls.stage_v4_controls(self.root, Path(directory))

    def test_current_and_historical_paths_are_frozen(self):
        paths = controls.frozen_paths(self.root)
        for name in (v5.CONTRACT, v5.FIXTURE, 'package.json', 'package-lock.json',
                     'tools/fix-session/preservation_v5.py',
                     'tools/fix-session/preservation_v5_controls.py',
                     'tests/preservation-v5/test_v5_controls.py',
                     'scripts/test-fix-session.py', 'scripts/test-fix-live-application.py',
                     'scripts/verify-posttrade-journey.py', 'scripts/verify-posttrade-journey.ts'):
            self.assertIn(name, paths)
            path = self.root / name
            raw = path.read_bytes()
            before = v5.input_identity(self.root, paths)
            try:
                path.write_bytes(raw + b'changed')
                with self.assertRaisesRegex(GateError, '^SOURCE_CHANGED_DURING_GATE$'):
                    require_same_inputs(before, v5.input_identity(self.root, paths))
            finally:
                path.write_bytes(raw)

    def test_redirected_metadata_and_source_refused(self):
        for name in (v5.CONTRACT, 'app/public/index.html', 'package.json'):
            path = self.root / name
            shadow = path.with_suffix('.shadow')
            path.rename(shadow)
            path.symlink_to(shadow)
            try:
                with self.assertRaisesRegex(GateError, '^SOURCE_PRESERVATION$'):
                    self.verify()
            finally:
                path.unlink()
                shadow.rename(path)
        path = self.root / 'app/public'
        shadow = path.with_name('public-shadow')
        path.rename(shadow)
        path.symlink_to(shadow, target_is_directory=True)
        try:
            with self.assertRaisesRegex(GateError, '^SOURCE_PRESERVATION$'):
                self.verify()
        finally:
            path.unlink()
            shadow.rename(path)


    def host(self, name):
        spec = importlib.util.spec_from_file_location('v5_caller_' + name.replace('-', '_'),
                                                      ROOT / 'scripts' / name)
        host = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(host)
        return host

    def test_current_native_callers_admit_only_v5_before_commands(self):
        for name in ('test-fix-session.py', 'test-fix-live-application.py',
                     'verify-posttrade-journey.py'):
            for corrupt in (False, True):
                with self.subTest(script=name, corrupt=corrupt), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    for path in controls.frozen_paths(ROOT):
                        target = root / path
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes((ROOT / path).read_bytes())
                    if corrupt:
                        target = root / 'app/public/index.html'
                        target.write_bytes(target.read_bytes() + b'unapproved')
                    host = self.host(name)
                    calls = []
                    def boundary(args, *unused, **kwargs):
                        self.assertEqual(args, ['node', '--version'])
                        calls.append(args)
                        raise host.GateError('ADMITTED_SOURCE_BOUNDARY')
                    with patch.object(host, 'ROOT', root), patch.object(host, 'require_tool',
                            side_effect=lambda tool: tool), patch.object(host, 'run_bounded',
                            side_effect=boundary), contextlib.redirect_stdout(io.StringIO()):
                        with self.assertRaisesRegex(host.GateError,
                                '^' + ('SOURCE_PRESERVATION' if corrupt else 'ADMITTED_SOURCE_BOUNDARY') + '$'):
                            host.main()
                    self.assertEqual(len(calls), 0 if corrupt else 1)
                    summary = json.loads(next(root.glob('artifacts/*/summary.json')).read_text())
                    self.assertEqual(summary['status'], 'failed')
                    self.assertTrue(summary['owned_cleanup_complete'])
                    self.assertEqual(summary.get('ownership_intents', {}), {})
                    self.assertEqual(summary.get('removed_owned_resources', {}), {})

    def test_current_native_callers_snapshot_v5_dependencies(self):
        dependencies = [v5.CONTRACT, v5.FIXTURE, 'tools/fix-session/preservation_v5.py',
                        'tools/fix-session/preservation_v5_controls.py',
                        'tests/preservation-v5/test_v5_controls.py', 'app/public/index.html',
                        'package.json', 'package-lock.json', 'tests/ui/login.spec.ts']
        for script in ('test-fix-session.py', 'test-fix-live-application.py',
                       'verify-posttrade-journey.py'):
            with self.subTest(script=script):
                tree = ast.parse((ROOT / 'scripts' / script).read_text())
                main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'main')
                function = next(n for n in main.body if isinstance(n, ast.FunctionDef) and
                                n.name in ('source_inputs', 'inputs'))
                def inventory(args, **kwargs):
                    self.assertEqual(args, ['git', 'ls-files', '--cached', '--others', '--exclude-standard', '-z'])
                    self.assertEqual(kwargs, {'cwd': self.root})
                    return (chr(0).join(p.relative_to(self.root).as_posix() for p in self.root.rglob('*')
                                      if p.is_file() or p.is_symlink()) + chr(0)).encode()
                namespace = {'ROOT': self.root, 'Path': Path, 'input_identity': v5.input_identity,
                             'subprocess': SimpleNamespace(check_output=inventory)}
                exec(compile(ast.Module(body=[function], type_ignores=[]), 'actual-input-inventory', 'exec'), namespace)
                inputs = namespace[function.name]
                for name in dependencies:
                    with self.subTest(path=name):
                        before = inputs()
                        self.assertIn(name, before)
                        target = self.root / name
                        raw = target.read_bytes()
                        try:
                            target.write_bytes(raw + b'changed')
                            with self.assertRaisesRegex(GateError, '^SOURCE_CHANGED_DURING_GATE$'):
                                require_same_inputs(before, inputs())
                        finally:
                            target.write_bytes(raw)
        self.assertIn('from preservation_v5 import load_preservation,verify_preserved',
                      (ROOT / 'scripts/verify-posttrade-journey.ts').read_text())


class AdmissionV5(unittest.TestCase):
    def test_only_exact_typed_receipt_is_admitted(self):
        receipt = controls.CONTROL_RECEIPT
        controls.admit_control_receipt(json.dumps(receipt))
        for altered in ({}, {**receipt, 'passed': 39}, {**receipt, 'skipped': 1},
                        {**receipt, 'version': True}, {**receipt, 'errors': 1},
                        {**receipt, 'scope': 'phase4-posttrade-preservation-controls-v4'},
                        {k: v for k, v in receipt.items() if k != 'failures'}):
            with self.subTest(altered=altered):
                with self.assertRaisesRegex(GateError, '^PRESERVATION_CONTROL_ADMISSION$'):
                    controls.admit_control_receipt(json.dumps(altered))
