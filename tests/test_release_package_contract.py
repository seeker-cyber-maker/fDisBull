"""Authored package receipts. No provider, native backend or system installation."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest


SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
SOURCE = 'a' * 40
FILES = {
    'core': 'fdisbull-0.35.0-py3-none-any.whl',
    'shared': 'fdisbull_core-0.1.0.dev7-py3-none-any.whl',
    'player': 'fdisbull_player-0.35.0-py3-none-any.whl',
    'sdist': 'fdisbull-0.35.0.tar.gz',
    'tool': 'fdisbull-0.35.0-tool.zip',
}


def load(path):
    spec = importlib.util.spec_from_file_location(Path(path).stem, SCRIPTS / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


contract = load('ci/package_contract.py')
prefix = load('verify_system_install.py')


def refuse_current(receipt):
    with pytest.raises(ValueError):
        contract.validate(receipt, SOURCE)
    with pytest.raises(ValueError):
        prefix.validate_package_inventory(receipt, SOURCE, contract.VERSION)


@pytest.fixture
def receipt():
    return {
        'schema': 'fdisbull-package-payloads-2',
        'source_commit': SOURCE,
        'tracked_worktree_dirty': False,
        'version': '0.35.0',
        'shared_version': '0.1.0.dev7',
        'inventory_counts': {'core': 2, 'player': 3, 'shared': 1, 'source_total': 8},
        'artifacts': {
            role: {'name': name, 'size_bytes': len(role), 'sha256': hashlib.sha256(role.encode()).hexdigest()}
            for role, name in FILES.items()
        },
    }


def test_versions_and_release_names_are_independent(receipt):
    assert contract.names() == FILES
    assert prefix.validate_package_inventory(receipt, SOURCE, contract.VERSION) == receipt['artifacts']
    assert contract.validate(contract.loads(json.dumps(receipt)), SOURCE) == receipt['artifacts']
    assert contract.ROLES == ('core', 'shared', 'player', 'sdist', 'tool')
    assert contract.WHEELS == ('core', 'shared', 'player')


def test_dirty_receipts_are_useful_only_for_local_comparison(receipt):
    receipt['tracked_worktree_dirty'] = True
    assert contract.validate(receipt, SOURCE, allow_dirty=True) == receipt['artifacts']
    refuse_current(receipt)


@pytest.mark.parametrize('kind', FILES)
@pytest.mark.parametrize('fault', ['missing', 'alias', 'duplicated_bytes', 'wrong_size',
                                    'wrong_digest', 'renamed', 'extra_field'])
def test_all_current_roles_are_noninterchangeable(receipt, kind, fault):
    packages = receipt['artifacts']
    other = packages['shared' if kind == 'core' else 'core']
    selected = packages[kind]
    if fault == 'missing':
        packages.pop(kind)
    elif fault == 'alias':
        selected['name'] = other['name']
    elif fault == 'duplicated_bytes':
        selected['sha256'] = other['sha256']
    elif fault == 'wrong_size':
        selected['size_bytes'] = True
    elif fault == 'wrong_digest':
        selected['sha256'] = 'xyz'
    elif fault == 'renamed':
        selected['name'] = '../' + selected['name']
    else:
        selected['extra'] = 'unknown'
    refuse_current(receipt)


@pytest.mark.parametrize(('key', 'value'), [
    ('schema', 'fdisbull-package-payloads-1'),
    ('version', '0.34.1'),
    ('shared_version', '0.1.0.dev6'),
    ('source_commit', 'b' * 40),
    ('tracked_worktree_dirty', 0),
    ('inventory_counts', {'source_total': True}),
    ('artifacts', []),
    ('unexpected', 'unknown'),
    ('artifacts', {}),
    ('shared_version', None),
])
def test_invalid_current_receipt_is_refused(receipt, key, value):
    receipt[key] = value
    refuse_current(receipt)


def test_legacy_inventory_cannot_enter_qualification(receipt):
    legacy = {k: receipt[k] for k in ('artifacts', 'source_commit', 'tracked_worktree_dirty')}
    legacy['schema'] = 'fdisbull-package-payloads-1'
    with pytest.raises(ValueError):
        contract.inspect_historical(legacy)
    refuse_current(legacy)
    del legacy['artifacts']['shared']
    result = contract.inspect_historical(legacy)
    assert result['status'] == 'historical-nonqualifying'
    assert result['release_authorized'] is False
    for schema in ['fdisbull-package-payloads-1', 'fdisbull-package-payloads-2']:
        legacy['schema'] = schema
        refuse_current(legacy)


@pytest.mark.parametrize('text', [
    '{"artifacts":{"core":1,"core":2}}',
    '{"source_commit":"one","source_commit":"one"}',
    '{"nested":[{"name":"a","name":"b"}]}',
    '{"size_bytes":NaN}',
])
def test_ambiguous_json_rejected(text):
    for reader in (contract.loads, prefix.loads):
        with pytest.raises(ValueError):
            reader(text)


@pytest.mark.parametrize('role', ['core', 'shared', 'player'])
def test_kit_binds_each_wheel_and_allows_dependencies(receipt, role):
    packages = receipt['artifacts']
    wheels = [{'name': packages[k]['name'], 'sha256': packages[k]['sha256'],
               'size': packages[k]['size_bytes']} for k in ('core', 'shared', 'player')]
    wheels.append({'name': 'pillow-12.0.0.whl', 'sha256': 'a' * 64, 'size': 42})
    contract.check_kit_wheels(wheels, packages)
    index = contract.WHEELS.index(role)
    for key, value in [('sha256', '0' * 64), ('size', False), ('name', 'substitution.whl')]:
        candidate = deepcopy(wheels)
        candidate[index][key] = value
        with pytest.raises(ValueError):
            contract.check_kit_wheels(candidate, packages)
    for candidate in (wheels[:index] + wheels[index + 1:], wheels + [wheels[index]],
                      wheels + [dict(wheels[index], name='FDISBULL.Core-0.1.0.dev6.whl')]):
        with pytest.raises(ValueError):
            contract.check_kit_wheels(candidate, packages)

def test_both_readers_and_publishers_track_source_versions():
    import tomllib

    def project(subdir):
        return tomllib.loads((SCRIPTS.parent / subdir / 'pyproject.toml').read_text())['project']

    app = project('')
    shared = project('packages/fdisbull-core')
    version_pair = (app['version'], shared['version'])
    assert version_pair == (contract.VERSION, contract.SHARED_VERSION) == prefix.RELEASE_VERSIONS
    assert project('player')['version'] == load('ci/production_pipeline.py').VERSION == app['version']
    assert load('ci/production_release.py').VERSION == app['version']
    assert f"fdisbull-core=={shared['version']}" in app['dependencies']
    assert not shared.get('dependencies')
    assert (contract.SCHEMA, contract.ROLES, contract.WHEELS) == (
        prefix.PACKAGE_SCHEMA, prefix.PACKAGE_ROLES, prefix.PACKAGE_WHEELS)


@pytest.mark.parametrize('fault', [
    None, 'stale', 'missing', 'duplicate', 'conditional', 'alias', 'dependency',
    'wrong-name', 'wrong-version', 'wrong-path', 'extra-metadata', 'ambiguous-name',
])
def test_wheel_checks_agree_even_with_matching_hashes(tmp_path, receipt, fault):
    from tests.fixtures_package_wheels import artifact_bytes

    paths = {}
    packages = receipt['artifacts']
    for role in contract.WHEELS:
        data = artifact_bytes(role, fault)
        paths[role] = tmp_path / FILES[role]
        paths[role].write_bytes(data)
        packages[role].update(size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
    assert contract.validate(receipt, SOURCE) == packages

    def verify_prefix_wheels():
        for role, package in [('core', 'fdisbull'), ('shared', 'fdisbull-core'), ('player', 'fdisbull-player')]:
            version = contract.SHARED_VERSION if role == 'shared' else contract.VERSION
            prefix.verify_wheel(paths[role], package, version, contract.SHARED_VERSION)

    if fault:
        with pytest.raises(ValueError):
            contract.verify_wheels(packages, paths)
        with pytest.raises(ValueError):
            verify_prefix_wheels()
        return

    contract.verify_wheels(packages, paths)
    verify_prefix_wheels()
    for role, path in paths.items():
        clean = path.read_bytes()
        # A parseable wheel with new bytes must fail its receipt binding.
        path.write_bytes(clean + b'changed')
        with pytest.raises(ValueError):
            contract.verify_wheels(packages, paths)
        path.write_bytes(clean)
        changed = deepcopy(packages)
        changed[role]['sha256'] = '0' * 64
        with pytest.raises(ValueError):
            contract.verify_wheels(changed, paths)
