"""Changing a source, receipt or selection must not preserve an old RAM decision."""
from copy import deepcopy
import json

import pytest

from fdisbull import dos_migration as migration
from fdisbull import dos_surface_reviews as reviews
from scripts.audit_dos_qemu_coverage import PLAN, ROOT


@pytest.fixture
def ledger():
    plan = json.loads((ROOT / PLAN).read_text())
    inv = json.loads((ROOT / plan['inventory']).read_text())
    group, = [g for g in plan['work_groups'] if g['id'] == reviews.RAM]
    proof = inv['surface_reviews'][reviews.RAM]
    return inv, plan, group, proof


def _bind(inv, group, proof):
    """Refresh outer hashes to exercise validation inside the record."""
    group['review_sha256'] = pin = reviews.digest(proof)
    for row in inv['public_methods']:
        if row['method'] in group['surface_ids']:
            row['review_sha256'] = pin


def _invalid(inv, plan):
    current, errors, stale = reviews.check_surfaces(inv, root=ROOT, plan=plan)
    assert not current.intersection(reviews.RAM_METHODS) and errors


@pytest.mark.parametrize('change', ['bare', 'copied', 'missing', 'unreviewed', 'wrong-group',
                                    'duplicate', 'misplaced', 'operation', 'changed-digest'])
def test_surface_decision_requires_all_three_matching_public_rows(ledger, change):
    inv, plan, group, proof = ledger
    row, = [v for v in inv['public_methods'] if v['method'] == 'debug-bind-runtime-memory']
    if change == 'bare':
        inv.pop('surface_reviews')
    elif change == 'copied':
        proof['contracts'][row['method']] = proof['contracts']['debug-runtime-memory']
        _bind(inv, group, proof)
    elif change == 'missing':
        row.pop('review_sha256')
    elif change == 'unreviewed':
        proof['review']['decision'] = 'pending'
        _bind(inv, group, proof)
    elif change == 'wrong-group':
        group['surface_ids'].pop()
    elif change == 'duplicate':
        inv['public_methods'].append(deepcopy(row))
    elif change == 'misplaced':
        inv['public_methods'].remove(row)
        inv['rpc_methods'].append(row)
    elif change == 'operation':
        row['operation'] = 'write_runtime_memory'
    else:
        group['review_sha256'] = '0' * 64
    _invalid(inv, plan)


@pytest.mark.parametrize('change', ['omit', 'same-reference', 'other-program', 'skip', 'reuse',
                                    'write', 'consumer', 'helper', 'lost-script', 'different-source'])
def test_success_counts_cannot_replace_the_observations(ledger, change):
    inv, plan, group, proof = ledger
    runs = proof['runs']
    if change == 'omit':
        for key in ('stable', 'layers'):
            entry = runs[key]
            entry['nodes'] = entry['nodes'][:1]
            entry['nodes_sha256'] = reviews.digest(entry['nodes'])
            entry['passed'] = 1
            entry['files'] = {entry['nodes'][0].split('::')[0]: 1}
    elif change == 'same-reference':
        runs['layers-routes']['dosbox'] = runs['stable-routes']['dosbox']
    elif change == 'other-program':
        runs['stable']['applications']['dice'] = proof['inputs']['snake']
    elif change == 'skip':
        runs['native']['skipped'] = 1
    elif change == 'reuse':
        runs['layers']['junit_sha256'] = runs['stable']['junit_sha256']
    elif change == 'write':
        runs['stable-routes']['stale_writes_refused'] = 5
    elif change == 'consumer':
        proof['modules']['fdisbull'].remove('debug_script')
    elif change == 'helper':
        proof['test_hashes'].pop('tests/support/qemu_child_python.py')
    elif change == 'lost-script':
        runs.pop('stable-routes')
    else:
        files = runs['host']['files']
        files['tests/conftest.py'] = files.pop('tests/test_qemu_runtime_memory.py')
    _bind(inv, group, proof)
    _invalid(inv, plan)


@pytest.mark.parametrize('change', ['inherited', 'helper', 'selection', 'module'])
def test_reviewed_inputs_become_stale_together(ledger, change):
    inv, plan, group, proof = ledger
    if change == 'inherited':
        plan['environment_profiles']['native-dos']['require']['FDISBULL_REQUIRE_MACHINE'] = '0'
    elif change == 'helper':
        proof['test_hashes']['tests/support/dos_process_fixture.py'] = '0' * 64
    elif change == 'selection':
        plan['test_sets']['runtime-memory-native']['argv'].append('-x')
    else:
        proof['modules_sha256'] = '0' * 64
    _bind(inv, group, proof)
    current, errors, stale = reviews.check_surfaces(inv, root=ROOT, plan=plan)
    assert not current.intersection(reviews.RAM_METHODS) and not errors and reviews.RAM in stale


def test_missing_and_shadowed_module_never_imported(tmp_path):
    modules = {name: ['__init__'] for name in reviews.ROOTS}
    modules['fdisbull'].append('debug_script')
    for name, names in modules.items():
        package = tmp_path / reviews.ROOTS[name] / name
        package.mkdir(parents=True)
        for member in names:
            (package / (member + '.py')).write_text('raise AssertionError("never import")')
    before = reviews.module_digest(modules, tmp_path)
    root = tmp_path / 'src/fdisbull'
    (root / 'debug_script.py').write_text('raise AssertionError("changed")')
    assert reviews.module_digest(modules, tmp_path) != before
    alias = root / 'debug_script'
    alias.mkdir()
    (alias / '__init__.py').write_text('raise AssertionError("shadow")')
    with pytest.raises(reviews.StaleReview, match='shadowed'):
        reviews.module_digest(modules, tmp_path)
    (alias / '__init__.py').unlink()
    (root / 'debug_script.py').unlink()
    with pytest.raises(reviews.StaleReview):
        reviews.module_digest(modules, tmp_path)


def test_filtered_status_and_counts_reopen_together(ledger, monkeypatch):
    inv, _, _, proof = ledger
    monkeypatch.setattr(migration, '_inventory', lambda: inv)
    matches = True

    def current(modules, root=None):
        assert root is None
        if modules != proof['modules']:
            return inv['surface_reviews'][reviews.CONTROLS]['modules_sha256']
        return proof['modules_sha256'] if matches else '0' * 64

    monkeypatch.setattr(reviews, 'module_digest', current)
    row = 'debug-write-runtime-memory'
    good = migration.migration_status(surface=row, details=True)
    assert good['public_methods'][0]['qualification'] == 'qualified'
    assert set(good['surface_reviews']['current']) >= reviews.RAM_METHODS.keys()
    matches = False
    bad = migration.migration_status(surface=row, details=True)
    assert bad['public_methods'][0]['qualification'] == 'unqualified'
    assert not set(bad['surface_reviews']['current']).intersection(reviews.RAM_METHODS)
    assert reviews.RAM in bad['surface_reviews']['stale']
    assert bad['default_switch_gate']['unqualified_surfaces'] == good['default_switch_gate']['unqualified_surfaces'] + 3
    assert bad['default_switch_gate'] == migration.migration_status()['default_switch_gate']
    assert not bad['default_switch_gate']['eligible'] and not bad['dosbox_removal_permitted']
    assert bad['runtime_validation'] == 'not_run'


def test_loaded_module_from_another_folder_fails_closed(monkeypatch, tmp_path):
    modules = {name: ['__init__'] for name in reviews.ROOTS}
    modules['fdisbull'].append('dos_migration')
    monkeypatch.setattr(migration, '__file__', str(tmp_path / 'dos_migration.py'))
    with pytest.raises(reviews.StaleReview, match='different loaded'):
        reviews.module_digest(modules)


def test_missing_review_cannot_make_a_public_method_eligible(monkeypatch):
    inv = deepcopy(migration._inventory())
    inv.pop('surface_reviews', None)
    monkeypatch.setattr(migration, '_inventory', lambda: inv)
    report = migration.migration_status(surface='debug-runtime-memory', details=True)
    assert not report['default_switch_gate']['eligible']
    assert report['public_methods'][0]['qualification'] == 'unqualified'
    assert report['surface_reviews']['errors']


def test_changed_inventory_is_observed_by_long_lived_servers(monkeypatch, tmp_path):
    path = tmp_path / 'data/dos-migration.json'
    path.parent.mkdir()
    inv = deepcopy(migration._inventory())
    path.write_text(json.dumps(inv))
    monkeypatch.setattr(migration, 'files', lambda name: tmp_path)
    assert migration._inventory()['surface_reviews'] == inv['surface_reviews']
    inv.pop('surface_reviews')
    path.write_text(json.dumps(inv))
    assert 'surface_reviews' not in migration._inventory()


@pytest.fixture
def both(ledger, monkeypatch):
    inv, plan, _, _ = ledger
    groups = {g['id']: g for g in plan['work_groups']}
    records = inv['surface_reviews']
    assert reviews.GROUPS.keys() <= records.keys()
    # Isolate review linkage from the installed machine or an unrelated
    # change on a development branch. Origin checks have separate coverage.
    pins = {reviews.digest(r['modules']): r['modules_sha256'] for r in records.values()}
    monkeypatch.setattr(reviews, 'module_digest', lambda modules, root=None: pins[reviews.digest(modules)])
    return inv, plan, groups, records


@pytest.mark.parametrize('change', ['wrong-profile', 'missing-node', 'wrong-model', 'second-input',
                                    'unsettled', 'reused-failure', 'missing-legacy', 'partial-host'])
def test_actions_require_their_own_complete_evidence(both, change):
    inv, plan, groups, records = both
    proof = records[reviews.CONTROLS]
    runs = proof['runs']
    if change == 'wrong-profile':
        runs['legacylayers']['dosbox'] = proof['inputs']['stable']
    elif change == 'missing-node':
        run = runs['layers']
        omitted = run['nodes'].pop().partition('::')[0]
        run['passed'] -= 1
        run['files'].pop(omitted)
        run['nodes_sha256'] = reviews.digest(run['nodes'])
    elif change == 'wrong-model':
        runs['actions']['model_results'][-1] = 'unknown'
    elif change == 'second-input':
        runs['layers']['macro_input_count'] = 2
    elif change == 'unsettled':
        runs['actions']['keys'][-1] += 1
    elif change == 'reused-failure':
        runs['legacylayers']['junit_sha256'] = proof['separate_legacy_attempt']['junit_sha256']
    elif change == 'missing-legacy':
        runs.pop('legacylayers')
    else:
        runs['host']['skipped'] = 1
    _bind(inv, groups[reviews.CONTROLS], proof)
    current, errors, stale = reviews.check_surfaces(inv)
    assert current == reviews.RAM_METHODS.keys() and errors and not stale


def test_shared_and_distinct_source_changes_reopen_only_affected_groups(both, monkeypatch):
    inv, plan, groups, records = both
    root = ROOT
    # Use the reviewed hashes as the baseline even on a newer source tree.
    originals = {}
    for record in records.values():
        for name, value in record['test_hashes'].items():
            assert originals.setdefault(name, value) == value
    monkeypatch.setattr(reviews, '_file', lambda root, path: originals[path])
    current, errors, stale = reviews.check_surfaces(inv, root=root, plan=plan)
    assert not errors and not stale and current == reviews.RAM_METHODS.keys() | reviews.CONTROL_METHODS.keys()
    helper = 'tests/test_qemu_runtime_memory_paired_native.py'
    pin = originals[helper]
    originals[helper] = '0' * 64
    current, errors, stale = reviews.check_surfaces(inv, root=root, plan=plan)
    assert current == reviews.CONTROL_METHODS.keys() and not errors and list(stale) == [reviews.RAM]
    originals[helper] = pin
    plan['environment_profiles']['native-dos']['inputs'].append('new-required-file')
    current, errors, stale = reviews.check_surfaces(inv, root=root, plan=plan)
    assert not current and not errors and set(stale) == reviews.GROUPS.keys()


def test_installed_report_names_scope_and_excludes_a_stale_action_group(both, monkeypatch):
    inv, _, groups, records = both
    proof = records[reviews.CONTROLS]
    monkeypatch.setattr(migration, '_inventory', lambda: inv)
    before = migration.migration_status(surface='debug-proof-check')
    summary = before['surface_reviews']['scopes'][reviews.CONTROLS]
    assert summary['methods'] == sorted(reviews.CONTROL_METHODS)
    assert summary['scope'] == 'keyboard-controls-and-host-models'
    assert summary['source_commit'] == proof['source_commit']
    assert summary['evidence_sha256'] == reviews.digest(proof)
    proof['modules_sha256'] = '0' * 64
    _bind(inv, groups[reviews.CONTROLS], proof)
    after = migration.migration_status(surface='debug-proof-check')
    assert after['public_methods'][0]['qualification'] == 'unqualified'
    assert reviews.CONTROLS in after['surface_reviews']['stale']
    assert list(after['surface_reviews']['scopes']) == [reviews.RAM]
    assert not after['default_switch_gate']['eligible'] and not after['dosbox_removal_permitted']
