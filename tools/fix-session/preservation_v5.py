"""Exact December showcase replacements layered over immutable v1-v4."""
from pathlib import Path
import re

from gate import GateError
from preservation_v2 import _metadata
from preservation_v4 import (
    CONTRACT_SHA256 as PRIOR_CONTRACT_SHA256,
    load_preservation as load_v4,
    regular_path,
    verify_preserved as verify_v4,
    input_identity,
)

CONTRACT = 'tools/fix-session/preservation-v5.json'
CONTRACT_SHA256 = 'bb3614af15c44c7e9581dc66021c9f1dc36b2c9f261e466f9e33cc4b4c7dbab2'
FIXTURE = 'tools/fix-session/preservation-v4-source.zip'
APPROVED_PATHS = frozenset({
    'app/public/index.html', 'package-lock.json', 'tests/ui/login.spec.ts',
})
PACKAGE_SHA256 = '6364a045e2de9ff2d06e62a42dc282f502f673ea69798bb6dd49fa8fc41fb51c'
APPROVED_COMMIT = 'e61b80a2b4eee6c736a2d4900a9272eecbb457b1'
APPROVED_TREE = '10a22db5dce76c6ce95bc9298e38001e21552b09'
APPROVAL = 'https://github.com/farhan-shafee/institutional-trading-sdet-lab/pull/42#issuecomment-7659475033'


def load_preservation(root):
    """Only the fixed approved v5 map; no fallback or inferred live hashes."""
    try:
        root = Path(root)
        regular_path(root, CONTRACT)
        contract = _metadata(root, CONTRACT, CONTRACT_SHA256)
        if (set(contract) != {'version', 'scope', 'approved_source_commit',
                'approved_source_tree', 'approval_reference',
                'prior_contract_sha256', 'replacements',
                'reviewed_package_manifest_sha256',
                'historical_v4_fixture', 'historical_control_files'} or
                type(contract['version']) is not int or contract['version'] != 5 or
                contract['scope'] != 'public-showcase-qa-exact-source-v1' or
                contract['approved_source_commit'] != APPROVED_COMMIT or
                contract['approved_source_tree'] != APPROVED_TREE or
                contract['approval_reference'] != APPROVAL or
                contract['prior_contract_sha256'] != PRIOR_CONTRACT_SHA256 or
                contract['reviewed_package_manifest_sha256'] != PACKAGE_SHA256 or
                set(contract['replacements']) != APPROVED_PATHS or
                set(contract['historical_v4_fixture']) != {'file', 'sha256', 'files'} or
                contract['historical_v4_fixture']['file'] != FIXTURE):
            raise GateError('SOURCE_PRESERVATION')
        prior = load_v4(root)
        if prior['preservation_contract_sha256'] != PRIOR_CONTRACT_SHA256:
            raise GateError('SOURCE_PRESERVATION')
        files = dict(prior['files'])
        for name, pair in contract['replacements'].items():
            if (set(pair) != {'approved_sha256', 'sha256'} or
                    files.get(name) != pair['approved_sha256'] or
                    not re.fullmatch(r'[0-9a-f]{64}', pair['sha256'])):
                raise GateError('SOURCE_PRESERVATION')
            files[name] = pair['sha256']
        # One of the three paths was already replaced in v4; 21 distinct
        # original paths are now reviewed and 413 remain byte-identical.
        return dict(prior, version=5, files=files, preserved_original_files=413,
                    reviewed_replacements=21, layer_replacements=3,
                    preservation_contract_sha256=CONTRACT_SHA256,
                    prior_preservation_contract_sha256=PRIOR_CONTRACT_SHA256,
                    historical_v4_fixture=contract['historical_v4_fixture'],
                    historical_control_files=contract['historical_control_files'])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise GateError('SOURCE_PRESERVATION') from None


def verify_preserved(root, files):
    verify_v4(root, files)
    # This manifest was not in the original 434-file map, but its exact bytes
    # are part of the reviewed package/lockfile pair.
    verify_v4(root, {'package.json': PACKAGE_SHA256})
