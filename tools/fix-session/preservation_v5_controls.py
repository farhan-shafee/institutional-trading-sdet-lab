"""Retain all 39 historical controls, then qualify exact v5 changes."""
import hashlib
import io
import json
from pathlib import Path
import stat
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/fix-session'))
from gate import GateError, run_bounded, require_same_inputs
import preservation_controls as original_controls
import preservation_v4_controls as v4_controls
from preservation_v4 import load_preservation as load_v4, verify_preserved as verify_v4
from preservation_v5 import (CONTRACT, FIXTURE, load_preservation,
                             regular_path, verify_preserved, input_identity)

HISTORICAL_PATHS = frozenset(v4_controls.V3_CONTROL_FILES) | {
    'tools/fix-session/preservation-v3-source.zip', 'tools/fix-session/preservation-v4.json',
    'tools/fix-session/preservation_v4.py', 'tools/fix-session/preservation_v4_controls.py',
    'tests/preservation-v4/test_v4_controls.py', 'tests/preservation-v4-callers/test_v4_callers.py',
    'scripts/test-fix-session.py', 'scripts/test-fix-live-application.py',
    'scripts/verify-posttrade-journey.py', 'scripts/verify-posttrade-journey.ts',
    'tools/fix-session/Dockerfile', 'tests/fix-session/test_gate_controls.py',
}
ARCHIVE_PATHS = frozenset({
    'app/public/index.html', 'package-lock.json', 'package.json', 'tests/ui/login.spec.ts',
    'scripts/test-fix-session.py', 'scripts/test-fix-live-application.py',
    'scripts/verify-posttrade-journey.py', 'scripts/verify-posttrade-journey.ts',
    'tools/fix-session/Dockerfile', 'tests/fix-session/test_gate_controls.py',
})
PRESERVATION = tuple('test_v5_controls.PreservationV5.' + name for name in (
    'test_exact_three_replacements_and_reviewed_manifest',
    'test_every_other_original_file_stays_protected',
    'test_each_changed_file_and_manifest_requires_exact_bytes',
    'test_missing_or_changed_contract_fails_closed',
    'test_historical_stage_preserves_old_bytes_and_never_changes_live_source',
    'test_historical_archive_tamper_refused',
    'test_unpinned_historical_control_refused',
    'test_current_and_historical_paths_are_frozen',
    'test_redirected_metadata_and_source_refused',
    'test_current_native_callers_admit_only_v5_before_commands',
    'test_current_native_callers_snapshot_v5_dependencies',
))
ADMISSION = ('test_v5_controls.AdmissionV5.test_only_exact_typed_receipt_is_admitted',)
CONTROL_RECEIPT = {
    'version': 1, 'scope': 'public-showcase-preservation-controls-v5',
    'preservation_controls': 43, 'admission_controls': 8, 'passed': 51,
    'failures': 0, 'errors': 0, 'skipped': 0, 'expected_failures': 0,
    'unexpected_successes': 0,
}


def admit_control_receipt(text):
    try:
        receipt = json.loads(text.splitlines()[-1])
        if (not isinstance(receipt, dict) or set(receipt) != set(CONTROL_RECEIPT) or
                any(type(receipt[key]) is not type(value) or receipt[key] != value
                    for key, value in CONTROL_RECEIPT.items())):
            raise ValueError()
    except (ValueError, TypeError, IndexError, AttributeError):
        raise GateError('PRESERVATION_CONTROL_ADMISSION') from None


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def stage_v4_controls(root, stage):
    """Historical bytes enter only a temporary control-test root, never a build."""
    try:
        root, stage = Path(root), Path(stage)
        active = load_preservation(root)
        verify_preserved(root, active['files'])
        fixture = active['historical_v4_fixture']
        if (set(fixture['files']) != ARCHIVE_PATHS or
                set(active['historical_control_files']) != HISTORICAL_PATHS):
            raise GateError('SOURCE_PRESERVATION')
        with regular_path(root, FIXTURE).open('rb') as source:
            raw = source.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024 or sha(raw) != fixture['sha256']:
            raise GateError('SOURCE_PRESERVATION')
        historic = {}
        with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
            entries = bundle.infolist()
            if (len(entries) != len(ARCHIVE_PATHS) or
                    {item.filename for item in entries} != ARCHIVE_PATHS or
                    sum(item.file_size for item in entries) > 4 * 1024 * 1024):
                raise GateError('SOURCE_PRESERVATION')
            for entry in entries:
                if not stat.S_ISREG(entry.external_attr >> 16):
                    raise GateError('SOURCE_PRESERVATION')
                with bundle.open(entry) as source:
                    payload = source.read(4 * 1024 * 1024 + 1)
                if sha(payload) != fixture['files'][entry.filename]:
                    raise GateError('SOURCE_PRESERVATION')
                historic[entry.filename] = payload
        prior = load_v4(root)
        expected = dict(prior['files'])
        for name, digest in active['historical_control_files'].items():
            if name in expected and expected[name] != digest:
                raise GateError('SOURCE_PRESERVATION')
            expected[name] = digest
        if not ARCHIVE_PATHS <= set(expected):
            raise GateError('SOURCE_PRESERVATION')
        for name, digest in expected.items():
            payload = historic[name] if name in historic else regular_path(root, name).read_bytes()
            if sha(payload) != digest:
                raise GateError('SOURCE_PRESERVATION')
            target = stage / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)
        verify_v4(stage, load_v4(stage)['files'])
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile):
        raise GateError('SOURCE_PRESERVATION') from None


def frozen_paths(root):
    active = load_preservation(root)
    return sorted(set(active['files']) | HISTORICAL_PATHS | {
        CONTRACT, FIXTURE, 'tools/fix-session/preservation_v5.py',
        'tools/fix-session/preservation_v5_controls.py',
        'tests/preservation-v5/test_v5_controls.py',
    })


def main():
    paths = frozen_paths(ROOT)
    before = input_identity(ROOT, paths)
    with tempfile.TemporaryDirectory(prefix='tradeflow-v4-controls-') as directory:
        stage = Path(directory)
        stage_v4_controls(ROOT, stage)
        log = stage / 'historical-v4-controls.log'
        run_bounded([sys.executable, '-B', 'tools/fix-session/preservation_v4_controls.py'],
                    log, 120, max_bytes=1024 * 1024, cwd=stage)
        text = log.read_text()
        print(text, end='', flush=True)
        v4_controls.admit_control_receipt(text)
    count = original_controls._execute('tests/preservation-v5', PRESERVATION + ADMISSION)
    if (len(PRESERVATION) + v4_controls.CONTROL_RECEIPT['preservation_controls'] !=
            CONTROL_RECEIPT['preservation_controls'] or
            len(ADMISSION) + v4_controls.CONTROL_RECEIPT['admission_controls'] !=
            CONTROL_RECEIPT['admission_controls'] or
            count + v4_controls.CONTROL_RECEIPT['passed'] != CONTROL_RECEIPT['passed']):
        raise GateError('PRESERVATION_CONTROL_ADMISSION')
    require_same_inputs(before, input_identity(ROOT, paths))
    verify_preserved(ROOT, load_preservation(ROOT)['files'])
    print(json.dumps(CONTROL_RECEIPT, sort_keys=True), flush=True)


if __name__ == '__main__':
    try:
        main()
    except GateError as error:
        print('PRESERVATION_CONTROLS_FAILED ' + str(error), file=sys.stderr, flush=True)
        raise SystemExit(1)
