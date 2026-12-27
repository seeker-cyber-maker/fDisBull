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
        if row['method'] in reviews.RAM_METHODS:
            row['review_sha256'] = pin


def _invalid(inv, plan):
    current, errors, stale = reviews.check_surfaces(inv, root=ROOT, plan=plan)
    assert not current and errors and not stale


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
    assert not current and not errors and list(stale) == [reviews.RAM]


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
        assert root is None and modules == proof['modules']
        return proof['modules_sha256'] if matches else '0' * 64

    monkeypatch.setattr(reviews, 'module_digest', current)
    row = 'debug-write-runtime-memory'
    good = migration.migration_status(surface=row, details=True)
    assert good['public_methods'][0]['qualification'] == 'qualified'
    assert set(good['surface_reviews']['current']) == reviews.RAM_METHODS.keys()
    matches = False
    bad = migration.migration_status(surface=row, details=True)
    assert bad['public_methods'][0]['qualification'] == 'unqualified'
    assert not bad['surface_reviews']['current'] and reviews.RAM in bad['surface_reviews']['stale']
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
