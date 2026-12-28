"""Changed sources, receipts and selectors must reopen the affected DOS methods."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from fdisbull import dos_migration as migration
from fdisbull.dos_campaign_reviews import COMBINED_REVIEWS, WINDOWS
from fdisbull import dos_surface_reviews as reviews
from scripts.audit_dos_qemu_coverage import PLAN, ROOT


@pytest.fixture
def ledger():
    plan = json.loads((ROOT / PLAN).read_text())
    inv = json.loads((ROOT / plan['inventory']).read_text())
    group, = [g for g in plan['work_groups'] if g['id'] == reviews.RAM]
    proof = inv['surface_reviews'][reviews.RAM]
    return inv, plan, group, proof


@pytest.fixture
def historical_files(monkeypatch):
    """Isolate 291f11df evidence mutations from the local dispatcher changes."""
    # Recreate only the affected module inputs to the real aggregate hash.
    # Keep file presence, module origins, package membership and all validators live.
    modules = {
        'cli.py': '97d9d1e5907c95d5325d61bb6c120a6dbede104b7cd15c7e1ab14dd66ba92f99',
        'debugger.py': 'ae259b8239d7ee014a4d4d29cc6c8243d80dee6cbfa60e4ea72434ce0fc56b39',
        'dos_migration.py': '048037b5c73c9fc18b38752add89793c7c940a15797f73772ab031e1fc105ffc',
        'dos_tools.py': '5aafad0e31b0876d51bf78ca96c92e35f40ca1ad04be6ba50ba7976d00503c83',
        'freedos_runtime.py': 'cbb23ee3ee3ea7c03bb33b15fa4c26e1f508d7f85e7095758a7157613f5a4333',
        'ida_dosbox.py': 'e73455388a7374fab4e38246db7efaa87477e964452e609f1a5d6cb0e4f29aa9',
        'qemu_dos_process.py': '954f046702d6f9eb9c39f559b965312708f4d796ef4f91b95bd0e891848d5949',
        'qemu_machine.py': 'a68254e7263fa1f53459f18a54dfcf16b7194446224fe49c7ded783934f44fa9',
        'text_host.py': 'e1d0282c9e201fd04391eea266742478b52f3e3aea3fcc82e02f252bc323858d',
        'z_controller.py': '8bca00ef5e05867e441f1109adb597f6334143c1d87c5cc63baceefaf89a351a',
        'z_qemu.py': 'ec4dcbb86d8ae68c523edfc80143089a53928e3f71ad3f82197e01e4eb72a6f2',
    }
    # Freeze the historical helper hashes before any test changes a receipt.
    inventory = migration._inventory()
    records = [*inventory['surface_reviews'].values(),
               *(item['review'] for item in inventory['required_campaigns'])]
    tests = {}
    for record in records:
        for path, value in record.get('test_hashes', {}).items():
            assert tests.setdefault(path, value) == value
    serialized = json.dumps(tests, sort_keys=True, separators=(',', ':')).encode()
    assert sha256(serialized).hexdigest() == '21d828ea5fd4f3d9f5ba53df170377602c4c827c313d3e582f64c4c438830688'
    original = reviews._file

    def read(parent, relative):
        actual = original(parent, relative)
        if parent.name == 'fdisbull':
            return modules.get(relative, actual)
        if parent == ROOT and relative.startswith('tests/'):
            return tests.get(relative, actual)
        return actual

    monkeypatch.setattr(reviews, '_file', read)


def test_live_candidate_module_digest_reopens_the_reviewed_surfaces(ledger):
    inventory, plan, _, _ = ledger
    proof = inventory['surface_reviews'][reviews.CORE]
    assert 'debugger' in proof['modules']['fdisbull']
    assert reviews.module_digest(proof['modules'], ROOT) != proof['modules_sha256']
    current, errors, stale = reviews.check_surfaces(inventory, root=ROOT, plan=plan)
    assert not errors and not current and stale.keys() == reviews.GROUPS.keys()


def _bind(inv, group, proof):
    """Refresh outer hashes to exercise validation inside the record."""
    group['review_sha256'] = pin = reviews.digest(proof)
    for row in inv['public_methods'] + inv['rpc_methods'] + inv['extra_surfaces']:
        if row.get('method', row.get('id')) in group['surface_ids']:
            row['review_sha256'] = pin


def _methods_except(*excluded):
    return {method for group, methods in reviews.GROUPS.items() if group not in excluded for method in methods}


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
def test_reviewed_inputs_become_stale_together(ledger, historical_files, change):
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


def test_a_report_reads_shared_files_once_and_sees_the_next_change(ledger, historical_files, monkeypatch):
    inv, _, _, _ = ledger
    real = reviews._file
    calls = []
    altered = False

    def read(parent, relative):
        path = parent / relative
        calls.append(path)
        value = real(parent, relative)
        if altered and parent.name == 'fdisbull' and relative == 'cli.py':
            return '0' * 64
        return value

    monkeypatch.setattr(reviews, '_file', read)
    current, errors, stale = reviews.check_surfaces(inv)
    assert current == _methods_except() and not errors and not stale
    assert calls and len(calls) == len(set(calls))
    calls.clear()
    altered = True
    current, errors, stale = reviews.check_surfaces(inv)
    assert not errors and not current and stale.keys() == reviews.GROUPS.keys()
    assert sum(p.name == 'cli.py' and p.parent.name == 'fdisbull' for p in calls) == 1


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


def _module_pins(inventory):
    # The status command validates campaign decisions and method groups in
    # the same request. Keep the unmodified origins available to both.
    records = list(inventory['surface_reviews'].values())
    records.extend(item['review'] for item in inventory['required_campaigns']
                   if item['id'] in {*reviews.VENDOR_REVIEWS, *COMBINED_REVIEWS}
                   and item['qualification'] == 'qualified')
    return {reviews.digest(r['modules']): r['modules_sha256'] for r in records}


def test_filtered_status_and_counts_reopen_together(ledger, monkeypatch):
    inv, _, _, proof = ledger
    monkeypatch.setattr(migration, '_inventory', lambda: inv)
    matches = True
    pins = _module_pins(inv)

    def current(modules, root=None, *, read=None):
        assert root is None
        if modules != proof['modules']:
            return pins[reviews.digest(modules)]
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
def review_groups(ledger, historical_files, monkeypatch):
    inv, plan, _, _ = ledger
    groups = {g['id']: g for g in plan['work_groups']}
    records = inv['surface_reviews']
    assert reviews.GROUPS.keys() <= records.keys()
    # Isolate review linkage from the installed machine or an unrelated
    # change on a development branch. Origin checks have separate coverage.
    pins = _module_pins(inv)
    monkeypatch.setattr(reviews, 'module_digest', lambda modules, root=None, *, read=None: pins[reviews.digest(modules)])
    return inv, plan, groups, records


@pytest.mark.parametrize('change', ['wrong-profile', 'missing-node', 'wrong-model', 'second-input',
                                    'unsettled', 'reused-failure', 'missing-legacy', 'partial-host'])
def test_actions_require_their_own_complete_evidence(review_groups, change):
    inv, plan, groups, records = review_groups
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
    assert current == _methods_except(reviews.CONTROLS) and errors and not stale


def test_shared_and_distinct_source_changes_reopen_only_affected_groups(review_groups, monkeypatch):
    inv, plan, groups, records = review_groups
    root = ROOT
    # Use the reviewed hashes as the baseline even on a newer source tree.
    originals = {'tests/fixtures/frame_capture.S': records[reviews.MOUSE]['inputs']['frame_fixture']}
    for record in records.values():
        for key in ('test_hashes', 'native_inputs'):
            for name, value in record.get(key, {}).items():
                assert originals.setdefault(name, value) == value
    monkeypatch.setattr(reviews, '_file', lambda root, path: originals[path])
    current, errors, stale = reviews.check_surfaces(inv, root=root, plan=plan)
    expected = _methods_except()
    assert not errors and not stale and current == expected
    helper = 'tests/test_qemu_runtime_memory_paired_native.py'
    pin = originals[helper]
    originals[helper] = '0' * 64
    current, errors, stale = reviews.check_surfaces(inv, root=root, plan=plan)
    assert current == expected - reviews.RAM_METHODS.keys() and not errors and list(stale) == [reviews.RAM]
    originals[helper] = pin
    plan['environment_profiles']['native-dos']['inputs'].append('new-required-file')
    current, errors, stale = reviews.check_surfaces(inv, root=root, plan=plan)
    assert not current and not errors and set(stale) == reviews.GROUPS.keys()


def test_installed_report_names_scope_and_excludes_a_stale_action_group(review_groups, monkeypatch):
    inv, _, groups, records = review_groups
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
    assert set(after['surface_reviews']['scopes']) == reviews.GROUPS.keys() - {reviews.CONTROLS}
    assert not after['default_switch_gate']['eligible'] and not after['dosbox_removal_permitted']


@pytest.mark.parametrize('change', [
    'missing-proof', 'different-slice', 'different-firmware', 'different-legacy', 'skip',
    'server', 'unmatched-dta', 'early-reservation', 'trial-error', 'wrong-byte',
    'wrong-reload', 'unpaired-readback', 'missing-full-disk', 'missing-helper',
])
def test_workspace_review_cannot_be_replaced_by_counts_or_a_rehashed_row(review_groups, change):
    inv, plan, groups, records = review_groups
    proof = records[reviews.WORKSPACE]
    files = proof['runs']
    if change == 'missing-proof':
        proof['contracts'].pop('debug-workspace-provenance-capture')
    elif change == 'different-slice':
        row = next(r for r in inv['extra_surfaces'] if r['id'] == 'debug-workspace-keep')
        row['slice'] = 'workflows'
        proof['contracts'][row['id']]['row_sha256'] = reviews.contract(row)
    elif change == 'different-firmware':
        proof['inputs']['layers_firmware'] = '0' * 64
    elif change == 'different-legacy':
        files['stable']['dosbox'] = proof['inputs']['layers']
    elif change == 'skip':
        files['host']['skipped'] = 1
    elif change == 'server':
        files['json']['servers'] = 2
    elif change == 'unmatched-dta':
        proof['paired']['search-mz']['active_right_dta'] = '0'
    elif change == 'early-reservation':
        proof['publication']['rewind']['reservations_before_public_run'] = '1'
    elif change == 'trial-error':
        proof['publication']['trial']['layer_status'] = 'adde'
    elif change == 'wrong-byte':
        proof['publication']['second']['kept_sha256'] = proof['publication']['first']['kept_sha256']
    elif change == 'wrong-reload':
        proof['paired']['freecom']['reloaded_sha256'] = '0' * 64
    elif change == 'unpaired-readback':
        proof['handle_controls']['layer-com']['guest_readback'] = proof['handle_controls']['baseline-com']['guest_readback']
    elif change == 'missing-full-disk':
        row = files['native']
        node = next(n for n in row['nodes'] if n.endswith('[full-disk]'))
        row['nodes'].remove(node)
        row['files'][node.split('::')[0]] -= 1
        row['passed'] -= 1
        row['nodes_sha256'] = reviews.digest(row['nodes'])
    else:
        proof['test_hashes'].pop('tests/support/dos_guest_receiver.py')
    for ref in files.values():
        for field, key in (('comparisons_sha256', 'paired'), ('publication_sha256', 'publication'),
                           ('readbacks_sha256', 'handle_controls')):
            if field in ref:
                ref[field] = reviews.digest(proof[key])
    _bind(inv, groups[reviews.WORKSPACE], proof)
    current, errors, stale = reviews.check_surfaces(inv, root=ROOT, plan=plan)
    assert errors and not stale and current == _methods_except(reviews.WORKSPACE)


def test_workspace_review_binds_only_the_native_extra_rows(review_groups, monkeypatch):
    from fdisbull.qemu_dos_process import QemuDOSProcessSession
    inv, _, groups, records = review_groups
    for name, method in reviews.WORKSPACE_METHODS.items():
        assert name.startswith('debug-workspace-') and callable(getattr(QemuDOSProcessSession, method))
    monkeypatch.setattr(migration, '_inventory', lambda: inv)
    report = migration.migration_status(surface='debug-workspace-keep', details=True)
    assert report['extra_surfaces'][0]['qualification'] == 'qualified'
    assert not report['public_methods'] and not report['rpc_methods']
    scope = report['surface_reviews']['scopes'][reviews.WORKSPACE]
    assert scope['scope'] == 'checkpointed-freedos-files' and len(scope['methods']) == 14
    proof = records[reviews.WORKSPACE]
    proof['modules_sha256'] = '0' * 64
    _bind(inv, groups[reviews.WORKSPACE], proof)
    changed = migration.migration_status(surface='debug-workspace-keep', details=True)
    assert changed['extra_surfaces'][0]['qualification'] == 'unqualified'
    assert changed['surface_reviews']['stale'] == {reviews.WORKSPACE: 'changed implementation'}
    assert set(changed['surface_reviews']['current']) == _methods_except(reviews.WORKSPACE)
    assert (changed['default_switch_gate']['unqualified_surfaces']
            == report['default_switch_gate']['unqualified_surfaces'] + 14)
    assert not changed['default_switch_gate']['eligible'] and not changed['dosbox_removal_permitted']


@pytest.mark.parametrize('change', ['lost-stop', 'ran-suffix', 'timing', 'trial', 'state',
                                    'undo', 'held-key', 'server', 'missing-method', 'missing-test'])
def test_history_review_requires_correlated_stops_and_recovery(review_groups, change):
    inv, plan, groups, records = review_groups
    proof = records[reviews.HISTORIES]
    cases, runs = proof['workflows'], proof['runs']
    if change == 'lost-stop':
        cases['interrupted']['history_stop'] = 'step'
    elif change == 'ran-suffix':
        cases['interrupted']['completed_steps'] = '1'
    elif change == 'timing':
        cases['timeline']['qemu-dos_frame_unit'] = cases['timeline']['dosbox_frame_unit']
    elif change == 'trial':
        cases['experiment']['observations_sha256'] = '0' * 64
    elif change == 'state':
        cases['experiment'].pop('qemu-dos_mismatch_checkpoint_sha256')
    elif change == 'undo':
        cases['undo']['undone_word'] = '4661'
    elif change == 'held-key':
        cases['timeline']['bios_report_prefix_sha256'] = '0' * 64
    elif change == 'server':
        runs['paired']['servers'] = 7
    elif change == 'missing-method':
        proof['contracts'].pop('debug-timeline-stop')
    else:
        runs['stop']['nodes'][0] += '_different'
        runs['stop']['nodes_sha256'] = reviews.digest(runs['stop']['nodes'])
    runs['paired']['observations_sha256'] = reviews.digest({k: v for k, v in cases.items() if k != 'interrupted'})
    runs['stop']['observations_sha256'] = reviews.digest(cases['interrupted'])
    _bind(inv, groups[reviews.HISTORIES], proof)
    current, errors, stale = reviews.check_surfaces(inv)
    assert errors and not stale and current == _methods_except(reviews.HISTORIES)


@pytest.mark.parametrize('change', ['release', 'hold', 'owner', 'wrong-button', 'mapping', 'phase', 'policy',
                                    'clock', 'fixture', 'server', 'redraw', 'popup', 'missing', 'rpc-to-public'])
def test_mouse_review_requires_independent_driver_and_release_evidence(review_groups, change):
    inv, plan, groups, records = review_groups
    proof = records[reviews.MOUSE]
    cases, runs = proof['clicks'], proof['runs']
    public = cases['routes-layers']['input.mouse.click']
    if change == 'release':
        public['press-stop']['qemu_caller_releases'] = '2'
    elif change == 'hold':
        public['hold-stop']['qemu_interrupted_hold_elapsed_ns'] = '300000000'
    elif change == 'owner':
        public['complete']['owners_reaped'] = '1'
    elif change == 'wrong-button':
        public['complete']['guest_button_masks'] = '1,0,1,0'
    elif change == 'mapping':
        public['complete']['guest_position'] = '160,90'
    elif change == 'phase':
        public['hold-stop']['qemu_left_verified_hold_ns'] = '300000000'
    elif change == 'policy':
        public['press-stop']['dosbox_release'] = 'manual'
    elif change == 'clock':
        proof['separate_legacy_attempt']['protected_runtime']['backend_sha256'] = proof['inputs']['layers']
    elif change == 'fixture':
        runs['clock']['protected_runtime']['fixture_sha256'] = '0' * 64
    elif change == 'server':
        runs['snake']['servers'] = 1
    elif change == 'redraw':
        cases['controller']['redraw']['guest_ticks'] = '2'
    elif change == 'popup':
        cases['interaction']['popup']['interrupt'] = cases['interaction']['popup']['recover']
    elif change == 'missing':
        cases['routes-stable']['debug-click-frame'].pop('hold-stop')
    else:
        row, = [r for r in inv['rpc_methods'] if r['method'] == 'input.mouse.click']
        inv['rpc_methods'].remove(row)
        inv['public_methods'].append(row)
    for key, result in cases.items():
        runs[key]['observations_sha256'] = reviews.digest(result)
    _bind(inv, groups[reviews.MOUSE], proof)
    current, errors, stale = reviews.check_surfaces(inv)
    assert errors and not stale and current == _methods_except(reviews.MOUSE)


@pytest.mark.parametrize(('group', 'row', 'section'), [
    (reviews.HISTORIES, 'debug-delta-recover', 'public_methods'),
    (reviews.MOUSE, 'input.mouse.click', 'rpc_methods'),
    (reviews.CHECKPOINT, 'state.load', 'rpc_methods'),
    (reviews.CHECKPOINT, 'debug-load-anchor-stone', 'public_methods'),
    (reviews.SCENE, 'debug-scene-act', 'public_methods'),
    (reviews.DISPLAY, 'native-display-window', 'extra_surfaces'),
    (reviews.CONSUMERS, 'remote-tool-consumers', 'extra_surfaces'),
])
def test_mixed_public_and_rpc_counts_reopen_with_their_review(review_groups, monkeypatch, group, row, section):
    inv, _, groups, records = review_groups
    monkeypatch.setattr(migration, '_inventory', lambda: inv)
    before = migration.migration_status(surface=row)
    assert before[section][0]['qualification'] == 'qualified'
    assert set(before['surface_reviews']['scopes'][group]['methods']) == reviews.GROUPS[group].keys()
    proof = records[group]
    proof['modules_sha256'] = '0' * 64
    _bind(inv, groups[group], proof)
    after = migration.migration_status(surface=row)
    assert after[section][0]['qualification'] == 'unqualified'
    assert set(after['surface_reviews']['current']) == _methods_except(group)
    assert after['surface_reviews']['stale'] == {group: 'changed implementation'}
    assert (after['default_switch_gate']['unqualified_surfaces']
            == before['default_switch_gate']['unqualified_surfaces'] + len(reviews.GROUPS[group]))
    assert not after['default_switch_gate']['eligible'] and not after['dosbox_removal_permitted']


@pytest.mark.parametrize(('group', 'key', 'path', 'change'), [
    (reviews.CONSUMERS, 'client', ('console', 'cp437_tail'), '20'),
    (reviews.CONSUMERS, 'client', ('console', 'dos_entrypoint'), 'module'),
    (reviews.CONSUMERS, 'client', ('game', 'json_runs_ended'), '1'),
    (reviews.CONSUMERS, 'client', ('game', 'json_winning_turn'), '4'),
    (reviews.CONSUMERS, 'client', ('player', 'host_and_player_pairs'), '1'),
    (reviews.CONSUMERS, 'offline', ('offline_restored_pixels',), '0' * 64),
    (reviews.CONSUMERS, 'bridge', ('bridge_fork_identity_bound',), 'True'),
    (reviews.CONSUMERS, 'fallback', ('delivery', 'attempts'), 2),
    (reviews.CONSUMERS, 'fallback', ('delivery', 'dispatch', 'guest_consumed'), True),
    (reviews.CONSUMERS, 'fallback', ('delivery', 'scheduled', 'dispatch_ns'), 1),
    (reviews.CONSUMERS, 'fallback', ('screen', 'modes', 5, 'columns'), 40),
    (reviews.CONSUMERS, 'fallback', ('programs', 'snake', 'foreign_refusals'), '0'),
    (reviews.CONSUMERS, 'z-native', ('queued', 2, 1), 0),
    (reviews.CONSUMERS, 'z-paired', ('second.png_paired_pixels',), '1'),
    (reviews.CONSUMERS, 'z-mouse', (1, 'driver_edges'), '2,1'),
    (reviews.CONSUMERS, 'snake', ('stale_mouse_refusals',), '0'),
    (reviews.DISPLAY, 'panel', ('helper_reaped',), 'False'),
    (reviews.DISPLAY, 'panel', ('stopped_refreshes',), '0'),
    (reviews.DISPLAY, 'panel', ('nonactivating_show_hide_cycles',), '0'),
    (reviews.DISPLAY, 'panel', ('baseline_sha256',), '0' * 64),
    (reviews.DISPLAY, 'preview', ('restart',), 'old-stream'),
    (reviews.DISPLAY, 'preview', ('owners_reaped',), [1, 2, 1]),
    (reviews.CHECKPOINT, 'input-stable', ('strict_dosbox_cold_exit',), False),
    (reviews.CHECKPOINT, 'input-layers', ('cold', 'dosbox', 'guest_exit_observed'), False),
    (reviews.CHECKPOINT, 'child-stable', ('guest-interval', 'initial_ds_matches_child', 'qemu-dos'), 'True'),
    (reviews.CHECKPOINT, 'tsr-layers', ('resident-before-iret/0003', 'result', 'handler_ax'), 0),
    (reviews.CHECKPOINT, 'alias-layers', ('cross_backend_refusals',), '1'),
    (reviews.CHECKPOINT, 'client-stable', ('counter', 'checkpoint_continuation_word'), '4660'),
    (reviews.CHECKPOINT, 'rpc-stable', ('future_turn_queued',), '1'),
    (reviews.CHECKPOINT, 'rpc-layers', ('stale_session_refused',), 'False'),
    (reviews.CHECKPOINT, 'pio', ('sync_retries',), [1] * 9),
    (reviews.CHECKPOINT, 'image-reverse', ('constructor_calls_after_refusal',), '1'),
    (reviews.CHECKPOINT, 'script', ('cases', 'state_anchor', 'persisted'), False),
    (reviews.SCENE, 'action', ('cases', 'first_stop', 'pending_release'), False),
    (reviews.SCENE, 'action', ('cases', 'saved_script', 'makes'), 2),
    (reviews.SCENE, 'frame', ('cases', 'frame', 'stop_polls'), 2),
    (reviews.SCENE, 'wait', ('cases', 'restore', 'stale_refused'), False),
    (reviews.SCENE, 'wait', ('cases', 'timeout', 'overshoot_ns'), 1),
    (reviews.SCENE, 'wait', ('cases', 'breakpoint', 'release_outstanding'), False),
    (reviews.SCENE, 'workflow-stable', ('both', 'guest_edges'), [1] + [0] * 8),
    (reviews.SCENE, 'workflow-layers', ('recover', 'guest_edges'), [6] + [0] * 8),
    (reviews.SCENE, 'workflow-layers', ('player', 'matched_player_moves'), '4'),
    (reviews.SCENE, 'independent', ('transfer', 'restored_score'), '0'),
    (reviews.TRACE, 'pair', ('operator', 'qemu_translated_count'), '8'),
    (reviews.TRACE, 'replay', ('epoch', 'hot_replacement_cursor_refused'), 'False'),
    (reviews.TIMING, 'chord-stable', ('qemu_explicit_releases',), '0'),
    (reviews.TIMING, 'layers', ('rule-again', 'rule_applications'), '2'),
    (reviews.TIMING, 'snake', ('stale_mouse_refusals',), '0'),
    (reviews.FRAMES, 'held-stable', ('bios', 'released', 'count'), 2),
    (reviews.FRAMES, 'draw-layers', ('qemu_guest_consumed',), '0'),
    (reviews.FRAMES, 'video-stable', ('restored_video_rgba_sha256',), '0' * 64),
    (reviews.HOOKS, 'cold', ('planar', 'epoch_continuation', 'file_and_key'), '00'),
    (reviews.HOOKS, 'compare', ('mode13', 'qemu_interrupted_ip'), '285'),
    (reviews.HOOKS, 'independent', ('key_events_before_after',), '1,2'),
    (reviews.BLOCKS, 'native', ('regions', 'score_rounds_text_bytes'), '28,1,6'),
    (reviews.BLOCKS, 'native', ('sessions', 'independent_score_runs'), '1'),
])
def test_rehashed_observations_cannot_replace_guest_results(review_groups, group, key, path, change):
    inv, _, groups, records = review_groups
    proof = records[group]
    facts = cursor = proof['observations'][key]
    for name in path[:-1]:
        cursor = cursor[name]
    assert cursor[path[-1]] != change
    cursor[path[-1]] = change
    proof['runs'][key]['observations_sha256'] = reviews.digest(facts)
    _bind(inv, groups[group], proof)
    current, errors, stale = reviews.check_surfaces(inv)
    assert errors and not stale and current == _methods_except(group)
    if group in (reviews.CHECKPOINT, reviews.SCENE, reviews.DISPLAY, reviews.CONSUMERS):
        assert 'changed independent review' not in errors[0]


@pytest.mark.parametrize(('group', 'run', 'field'), [
    (reviews.CONSUMERS, 'client', 'server_imports_sha256'),
    (reviews.CONSUMERS, 'z-host', 'revision'),
    (reviews.CONSUMERS, 'z-paired', 'dosbox'),
    (reviews.CONSUMERS, 'bridge', 'qemu'),
    (reviews.CONSUMERS, 'fallback', 'leader_reaped'),
    (reviews.CONSUMERS, 'cold', 'prior_sha256'),
    (reviews.DISPLAY, 'panel', 'test_revision'),
    (reviews.DISPLAY, 'panel', 'runner_sha256'),
    (reviews.DISPLAY, 'legacy', 'platform_result'),
    (reviews.DISPLAY, 'host', 'dosbox'),
    (reviews.CHECKPOINT, 'rpc-layers', 'test_build'),
    (reviews.CHECKPOINT, 'rpc-stable', 'owners'),
    (reviews.CHECKPOINT, 'native', 'cold_children'),
    (reviews.CHECKPOINT, 'script', 'postflight'),
    (reviews.CHECKPOINT, 'image-first', 'replacement'),
    (reviews.SCENE, 'actions-host', 'machine_qemu'),
    (reviews.SCENE, 'wait', 'worker_ms'),
    (reviews.SCENE, 'frame', 'group_gone'),
    (reviews.SCENE, 'action', 'deadline_s'),
    (reviews.TIMING, 'keyboard-stable', 'dosbox'),
    (reviews.FRAMES, 'renderer', 'cold_imports_sha256'),
    (reviews.HOOKS, 'source-host', 'test_update'),
    (reviews.HOOKS, 'cold', 'server_imports_sha256'),
    (reviews.BLOCKS, 'native', 'servers'),
    (reviews.TRACE, 'pair', 'observations_sha256'),
])
def test_installed_review_requires_runtime_and_owner_identity(review_groups, group, run, field):
    inv, _, groups, records = review_groups
    proof = records[group]
    proof['runs'][run].pop(field)
    _bind(inv, groups[group], proof)
    current, errors, stale = reviews.check_surfaces(inv)
    assert errors and not stale and current == _methods_except(group)


@pytest.mark.parametrize(('group', 'record'), [
    (reviews.CONSUMERS, 'prior_attempts'),
    (reviews.CONSUMERS, 'console'),
    (reviews.CHECKPOINT, 'prior_register_refusal'),
    (reviews.SCENE, 'prior_host'),
    (reviews.SCENE, 'separate_legacy_attempt'),
    (reviews.CONTROLS, 'movement_attempts'),
    (reviews.WORKSPACE, 'prior_register_refusal'),
    (reviews.MOUSE, 'prior_mouse_timeout'),
    (reviews.TIMING, 'prior_mouse_timeout'),
    (reviews.TIMING, 'separate_legacy_attempt'),
])
def test_refresh_retains_previous_attempts(review_groups, group, record):
    inv, _, groups, records = review_groups
    proof = records[group]
    proof.pop(record)
    _bind(inv, groups[group], proof)
    current, errors, stale = reviews.check_surfaces(inv)
    assert errors and not stale and current == _methods_except(group)


def test_changed_native_inputs_distinguish_shared_and_local_owners(review_groups, monkeypatch):
    inv, plan, groups, records = review_groups
    expected = {'tests/fixtures/frame_capture.S': records[reviews.MOUSE]['inputs']['frame_fixture']}
    for proof in records.values():
        for key in ('test_hashes', 'native_inputs'):
            for path, value in proof.get(key, {}).items():
                assert expected.setdefault(path, value) == value
    monkeypatch.setattr(reviews, '_file', lambda root, path: expected[path])
    for path, owners in (
        ('tests/fixtures/frame_capture.S', {reviews.FRAMES, reviews.MOUSE, reviews.SCENE}),
        ('native/qemu-ide-pio/manifest.json', {reviews.CHECKPOINT}),
        ('native/qemu-ide-pio/sync-pio-read.patch', {reviews.CHECKPOINT}),
        ('tests/test_paired_snake_checkpoint_rpc_native.py', {reviews.CHECKPOINT}),
        ('tests/test_output_limits.py', {reviews.SCENE, reviews.CONSUMERS}),
        ('scripts/qemu_dos_offline.py', {reviews.CONSUMERS}),
        ('tests/test_qemu_consumer_refusal.py', {reviews.CONSUMERS}),
        ('tests/test_qemu_checkpoint_script.py', {reviews.CHECKPOINT, reviews.SCENE}),
        ('tests/test_qemu_scene_act.py', {reviews.MOUSE, reviews.TIMING, reviews.SCENE, reviews.CONSUMERS}
         | ({reviews.HARDWARE} if reviews.HARDWARE in records else set())),
        ('tests/fixtures/dos_block_regions.asm', {reviews.BLOCKS}),
        ('tests/test_qemu_native_window_native.py', {reviews.DISPLAY}),
        ('experimental/dosbox-x/layers/headless-agent.patch', {reviews.DISPLAY}),
        (next(iter(records[reviews.TRACE]['native_inputs'])), {reviews.TRACE}),
        ('tests/test_qemu_screenshot_source.py', {reviews.FRAMES, reviews.HOOKS}),
    ):
        before = expected[path]
        expected[path] = '0' * 64
        current, errors, stale = reviews.check_surfaces(inv, root=ROOT, plan=plan)
        assert not errors and stale.keys() == owners and current == _methods_except(*owners)
        expected[path] = before


@pytest.mark.parametrize(('group', 'fixture'), [
    (reviews.BLOCKS, 'dos_guest/score_service.asm'),
    (reviews.DISPLAY, 'native_runtime/qemu-spectator.m'),
    (reviews.CONSUMERS, 'dos_guest/broker.py'),
    (reviews.CONSUMERS, 'dos_guest/offline_keys.asm'),
])
def test_installed_native_data_is_part_of_the_review(review_groups, monkeypatch, group, fixture):
    inv, _, _, _ = review_groups
    read = reviews._file
    monkeypatch.setattr(reviews, '_file',
                        lambda root, path: '0' * 64 if path == fixture else read(root, path))
    current, errors, stale = reviews.check_surfaces(inv)
    assert current == _methods_except(group) and not errors
    assert stale == {group: 'changed src/fdisbull/' + fixture}


@pytest.mark.parametrize('group', sorted(reviews.OBSERVED_GROUPS))
def test_new_profiles_keep_their_own_provenance_and_scope(review_groups, monkeypatch, group):
    inv, _, _, records = review_groups
    monkeypatch.setattr(migration, '_inventory', lambda: inv)
    report = migration.migration_status(details=True)
    review = report['surface_reviews']
    scope = review['scopes'][group]
    assert set(scope['methods']) == reviews.GROUPS[group].keys()
    assert scope['evidence_sha256'] == reviews.digest(records[group])
    assert set(review['current']) == _methods_except()
    assert report['default_switch_gate']['unqualified_surfaces'] == 145 - len(review['current'])
    # A Windows campaign follows its own guest resources and installed modules.
    expected = {reviews.FALLBACK, *reviews.VENDOR_REVIEWS, *COMBINED_REVIEWS}
    if reviews.PROGRAMS in reviews.DECISIONS:
        expected.add(reviews.PROGRAMS)
    if report['campaign_reviews'].get(WINDOWS, {}).get('implementation_matches'):
        expected.add(WINDOWS)
    assert set(report['default_switch_gate']['unqualified_campaigns']) == set(reviews.REQUIRED_CAMPAIGNS) - expected
    assert report['campaign_reviews'][reviews.FALLBACK]['implementation_matches'] is True
    assert report['default_switch_gate']['eligible'] is False
    assert report['default_candidate']['release_authorized'] is False
    assert not report['dosbox_removal_permitted']


@pytest.mark.parametrize(('group', 'key', 'field', 'value'), [
    (reviews.CHECKPOINT, 'script', 'total_ms', 420000),
    (reviews.CHECKPOINT, 'script', 'group_gone', False),
    (reviews.CHECKPOINT, 'script', 'owners', 3),
    (reviews.SCENE, 'wait', 'worker_ms', 200000),
    (reviews.SCENE, 'action', 'deadline_s', dict(case_s=60, cases_s=130, whole_s=181)),
    (reviews.SCENE, 'action', 'worker_exit', 1),
    (reviews.SCENE, 'frame', 'leader_reaped', False),
])
def test_supervised_runs_require_bounded_cleanup(review_groups, group, key, field, value):
    inv, _, groups, records = review_groups
    proof = records[group]
    proof['runs'][key][field] = value
    _bind(inv, groups[group], proof)
    current, errors, stale = reviews.check_surfaces(inv)
    assert current == _methods_except(group) and not stale
    assert len(errors) == 1 and 'incomplete supervised run or changed deadline' in errors[0]


@pytest.mark.parametrize('group', [reviews.CHECKPOINT, reviews.SCENE])
def test_source_audit_preserves_the_record_reviewed_before_disposition(review_groups, group):
    inv, plan, groups, records = review_groups
    proof = records[group]
    proof['review']['observations_sha256'] = '0' * 64
    _bind(inv, groups[group], proof)
    current, errors, stale = reviews.check_surfaces(inv, root=ROOT, plan=plan)
    assert current == _methods_except(group) and not stale
    assert len(errors) == 1 and 'different record submitted for review' in errors[0]


@pytest.mark.parametrize('change', ['missing', 'hidden', 'another', 'artifact', 'skip', 'cleanup', 'duplicate'])
def test_linux_guard_dispositions_apply_to_exactly_one_legacy_skip(review_groups, change):
    inv, _, groups, records = review_groups
    proof = records[reviews.DISPLAY]
    legacy = proof['runs']['legacy']
    guard = legacy['platform_result']
    if change == 'missing':
        legacy['skipped'] = 2
    elif change == 'hidden':
        legacy['skipped'] = 0
    elif change == 'another':
        guard['node'] = legacy['nodes'][0]
    elif change == 'artifact':
        guard['artifacts_sha256'] = 'a' * 64
    elif change == 'skip':
        guard['skipped'] = 1
    elif change == 'cleanup':
        guard['removed'] = False
    else:
        guard['junit_sha256'] = legacy['junit_sha256']
    _bind(inv, groups[reviews.DISPLAY], proof)
    current, errors, stale = reviews.check_surfaces(inv)
    assert not stale and current == _methods_except(reviews.DISPLAY)
    assert len(errors) == 1 and 'changed independent review' not in errors[0]


def _local_fallback(inv):
    return next(c for c in inv['required_campaigns'] if c['id'] == reviews.FALLBACK)['review']


@pytest.mark.parametrize('group', [reviews.TRACE, reviews.DISPLAY, reviews.CHECKPOINT, reviews.CONSUMERS])
def test_fallback_reopens_with_each_required_profile(review_groups, monkeypatch, group):
    inv, _, groups, records = review_groups
    records[group]['modules_sha256'] = '0' * 64
    _bind(inv, groups[group], records[group])
    monkeypatch.setattr(migration, '_inventory', lambda: inv)
    status = migration.migration_status()
    assert status['surface_reviews']['stale'] == {group: 'changed implementation'}
    assert reviews.FALLBACK in status['default_switch_gate']['unqualified_campaigns']
    decision = status['campaign_reviews'][reviews.FALLBACK]
    assert decision['implementation_matches'] is False and group in decision['reason']


@pytest.mark.parametrize('path,value', [
    (('com', 'code'), 0),
    (('com', 'distinct_receiver'), False),
    (('com', 'dispatches'), 2),
    (('com', 'guest_consumed'), True),
    (('core', 'cases', 0, 'qemu_initial_stack_word'), 'a69f'),
    (('core', 'cases', 1, 'qemu-dos_child_status'), '0003'),
    (('core', 'run', 'passed'), 15),
    (('selections', 'trace-stable', 'passed'), 4),
    (('linux_check_sha256',), '0' * 64),
    (('previous_screen',), '0' * 64),
    (('previous_bridge',), '0' * 64),
    (('independent',), False),
])
def test_rehashing_both_campaign_labels_cannot_replace_observations(review_groups, path, value):
    inv, plan, _, _ = review_groups
    claimed = cursor = _local_fallback(inv)
    for field in path[:-1]:
        cursor = cursor[field]
    assert cursor[path[-1]] != value
    cursor[path[-1]] = value
    meta = next(g for g in plan['required_campaigns'] if g['id'] == reviews.FALLBACK)
    meta['review_sha256'] = reviews.digest(claimed)
    status, why = reviews.check_fallback(inv, _methods_except(), declaration=meta, plan=plan)
    assert status == 'invalid' and why and why != 'changed independent fallback review'


@pytest.mark.parametrize('change', ['arguments', 'requirements', 'reference', 'missing', 'duplicate'])
def test_changed_fallback_contract_or_inherited_profile_is_not_current(review_groups, change):
    inv, plan, _, _ = review_groups
    meta = next(g for g in plan['required_campaigns'] if g['id'] == reviews.FALLBACK)
    if change == 'arguments':
        plan['test_sets']['core-paired']['argv'].append('-x')
    elif change == 'reference':
        plan['environment_profiles']['dosbox-direct-restore']['require']['FDISBULL_REQUIRE_DOSBOX_CONSOLE_WAIT'] = '0'
    elif change == 'requirements':
        meta['accept'].pop()
    elif change == 'duplicate':
        meta['existing_test_sets'].append('core-paired')
    else:
        meta['existing_test_sets'].remove('core-paired')
    status, why = reviews.check_fallback(inv, _methods_except(), declaration=meta, plan=plan)
    assert status == ('invalid' if change in ('duplicate', 'missing') else 'stale') and why


def _vendor(ledger, name):
    inv, plan, _, _ = ledger
    actual, = [item for item in inv['required_campaigns'] if item['id'] == name]
    declaration, = [item for item in plan['required_campaigns'] if item['id'] == name]
    return inv, plan, actual['review'], declaration


@pytest.mark.parametrize('name', reviews.VENDOR_REVIEWS)
def test_vendor_campaign_matches_historical_product_and_source_plan(ledger, historical_files, name):
    inv, plan, proof, declaration = _vendor(ledger, name)
    status = migration.migration_status()
    assert status['campaign_reviews'][name]['evidence_sha256'] == reviews.digest(proof)
    assert status['campaign_reviews'][name]['implementation_matches'] is True
    assert name not in status['default_switch_gate']['unqualified_campaigns']
    assert reviews.check_vendor(inv, _methods_except(), name, root=ROOT, declaration=declaration,
                                plan=plan) == ('current', None)


@pytest.mark.parametrize('name', reviews.VENDOR_REVIEWS)
@pytest.mark.parametrize('damage', ['helper', 'profile', 'module', 'dependency', 'omitted', 'fixture'])
def test_vendor_review_reopens_on_input_or_dependency_drift(ledger, historical_files, name, damage):
    inv, plan, proof, declaration = _vendor(ledger, name)
    current = _methods_except()
    if damage == 'helper':
        proof['test_hashes']['tests/support/vendor_receiver.py'] = '0' * 64
    elif damage == 'profile':
        plan['environment_profiles']['native-dos']['require']['FDISBULL_REQUIRE_QEMU_DOS_OS'] = '0'
    elif damage == 'module':
        proof['modules_sha256'] = '0' * 64
    elif damage == 'fixture':
        proof['native_inputs'][next(iter(proof['native_inputs']))] = '0' * 64
    elif damage == 'dependency':
        current = _methods_except(reviews.CHECKPOINT)
    else:
        del proof['runs']['scheduler']
    declaration['review_sha256'] = reviews.digest(proof)
    status, why = reviews.check_vendor(inv, current, name, root=ROOT, declaration=declaration, plan=plan)
    assert status == ('invalid' if damage == 'omitted' else 'stale')
    assert why and why != 'changed independent vendor decision'


@pytest.mark.parametrize(('path', 'replacement'), [
    (('observations', 'dv', 'transition', 'generations'), [3, 3]),
    (('observations', 'dv-src', 'relocation', 'same_task_and_process'), False),
    (('observations', 'dv', 'relocation', 'changed_physical_extents'), 0),
    (('observations', 'dvgame', 'distinct_retired_tasks'), 5),
    (('observations', 'dvgame-src', 'file_reverted'), False),
    (('observations', 'dvdice', 'scores'), [0, 0, 37]),
    (('observations', 'dvdice-src', 'scored_after_consumed_key'), False),
    (('observations', 'dvdice-src', 'continuation_sha256'), '0' * 64),
    (('runs', 'dv-src', 'origin'), 'staged'),
    (('runs', 'dvgame-src', 'import_layer'), 'wheel'),
    (('runs', 'dvdice-src', 'import_roots'), []),
    (('runs', 'dvgame-src', 'tests_sha256'), '0' * 64),
    (('observations', 'dvgame', 'image_sha256'), '0' * 64),
    (('observations', 'dvdice-src', 'prepared_sha256'), '0' * 64),
    (('runs', 'dvgame', 'group_gone'), False),
    (('runs', 'dvdice-src', 'imports_sha256'), '0' * 64),
    (('menu_intervals', 'dvgame', 'windows_max'), 9),
    (('prior_attempts', 'pressure', 'delivery'), 'accepted'),
    (('prior_attempts', 'menu', 'guest_consumed'), True),
    (('prior_attempts', 'menu', 'next_command'), True),
    (('prior_attempts', 'tracking', 'release_sent'), True),
    (('prior_attempts', 'tracking', 'tracking_stops'), [6] * 8),
    (('prior_attempts', 'tracking', 'guest_consumed'), True),
    (('menu_intervals', 'dv-src', 'tracked_release'), -1),
    (('inputs', 'dv'), '0' * 64),
])
def test_desqview_requires_same_input_and_real_recovery_in_both_origins(ledger, historical_files, path, replacement):
    inv, plan, proof, declaration = _vendor(ledger, reviews.DESQVIEW)
    target = proof
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = replacement
    declaration['review_sha256'] = reviews.digest(proof)
    status, why = reviews.check_vendor(inv, _methods_except(), reviews.DESQVIEW,
                                       root=ROOT, declaration=declaration, plan=plan)
    assert status == 'invalid' and why and why != 'changed independent vendor decision'

@pytest.mark.parametrize(('path', 'replacement'), [
    (('qemm', 'qemm', 'driver_sha256'), '0' * 64),
    (('qemm-src', 'service', 'entries', 'tsr', 'exec_live_ranges'), 1),
    (('qemm', 'service', 'qpi', 'pages'), 271),
    (('jem', 'service', 'ems', 0, 'changed'), 3),
    (('jem-src', 'service', 'ems', 1, 'restored'), [1, 2, 3, 4]),
    (('qemm', 'service', 'ems', 0, 'fresh'), 4),
    (('qemm-src', 'service', 'devices', 'saved_file_cursor'), 0),
    (('jem', 'service', 'control', 'split'), [5, 2]),
    (('qemm', 'service', 'hma', 'release'), []),
    (('qgame', 'game', 'matched'), 6),
    (('jpair-src', 'game', 'three_runtime_observations_sha256'), '0' * 64),
    (('qref-src', 'reference', 'ref'), 'layers'),
    (('qpair', 'ledger', 'queued', 'pending', 'stale_release_refused'), False),
    (('jpair', 'ledger', 'ordinary', 'readback'), '0' * 64),
    (('qledger', 'ledger', 'queued', 'pending', 'ring'), [30, 30]),
    (('qledger-src', 'ledger', 'queued-speaker', 'speaker', 1, 'divisor'), 1193),
    (('jem', 'ledger', 'ordinary-speaker', 'fresh_window'), False),
    (('jem-src', 'ledger', 'ordinary-speaker', 'speaker', 0, 'hz'), 10**400),
    (('qledger', 'ledger', 'ordinary-speaker', 'speaker', 0, 'hz'), True),
    (('v86', 'switch', 'directions', 'jemmex', 'refused'), False),
    (('v86-src', 'switch', 'directions', 'qemm', 'ended'), 2),
    (('v86-src', 'switch', 'servers'), []),
    (('v86-src', 'switch', 'servers', 1, 'imports_sha256'), '0' * 64),
])
def test_v86_campaign_checks_both_managers_and_cold_futures(ledger, historical_files, path, replacement):
    inv, plan, proof, declaration = _vendor(ledger, reviews.V86_MANAGER)
    target = proof['observations']
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = replacement
    declaration['review_sha256'] = reviews.digest(proof)
    status, why = reviews.check_vendor(inv, _methods_except(), reviews.V86_MANAGER,
                                       root=ROOT, declaration=declaration, plan=plan)
    assert status == 'invalid' and why and why != 'changed independent vendor decision'

@pytest.mark.parametrize(('path', 'value'), [
    (('counter', 'rule_applications'), '2'),
    (('lost', 'reported_termination'), 'True'),
    (('observation', 'refused_observations'), '0'),
    (('execution-layers', 'mz', 'full-page', 'fixups'), 3),
    (('execution-stable', 'mz', 'odd-tail', 'qemu', 'live_bytes'), 81926),
    (('execution-stable', 'mz', 'original', 'dosbox', 'allocated'), 1024),
    (('execution-layers', 'mz', 'odd-tail', 'qemu', 'entry'), 0),
    (('execution-stable', 'children', 1, 'qemu-dos_child_status'), '0000'),
    (('execution-layers', 'mz', 'odd-tail', 'before_sha256'), '0' * 64),
    (('execution-stable', 'word', 'dosbox_initial_stack_word'), 'unknown'),
    (('returned-stable', 0, 'resident_sha256'), 'missing'),
    (('returned-layers', 0, 'qemu', 'flags'), 0x7202),
    (('returned-stable', 1, 'dosbox', 'initial'), 'efbe'),
    (('returned-layers', 0, 'qemu', 'exit'), 0),
])
def test_dos_source_checks_the_observations_even_with_new_digests(review_groups, path, value):
    inv, plan, groups, records = review_groups
    proof = records[reviews.DOS_SOURCE]
    target = proof['observations']
    for key in path[:-1]:
        target = target[key]
    assert target[path[-1]] != value
    target[path[-1]] = value
    proof['runs'][path[0]]['observations_sha256'] = reviews.digest(proof['observations'][path[0]])
    _bind(inv, groups[reviews.DOS_SOURCE], proof)
    current, errors, stale = reviews.check_surfaces(inv, root=ROOT, plan=plan)
    assert current == _methods_except(reviews.DOS_SOURCE) and not stale and len(errors) == 1
    assert 'changed independent' not in errors[0] and 'different linked observations' not in errors[0]


@pytest.mark.parametrize('damage', ['foreign row', 'source tree', 'test origin', 'owner cleanup', 'input roles', 'duplicate field', 'build identity'])
def test_dos_source_rejects_rebound_or_incomplete_receipts(review_groups, damage):
    inv, plan, groups, records = review_groups
    proof = records[reviews.DOS_SOURCE]
    if damage == 'input roles':
        proof['runs']['execution-layers']['inputs'] = []
    elif damage == 'build identity':
        proof['runs']['core']['revision'] = '0' * 8
    elif damage == 'duplicate field':
        proof['runs']['tsr-stable']['linked_fields']['retained'].append('passed')
    elif damage == 'foreign row':
        proof['runs']['tsr-layers']['reviewed_sha256'] = proof['runs']['tsr-stable']['reviewed_sha256']
    elif damage == 'source tree':
        proof['source_tree'] = '0' * 40
    elif damage == 'test origin':
        proof['runs']['lost']['import_roots'] = []
    else:
        proof['runs']['execution-layers']['group_gone'] = False
    proof['review']['observations_sha256'] = reviews.digest({k: v for k, v in proof.items() if k != 'review'})
    _bind(inv, groups[reviews.DOS_SOURCE], proof)
    current, errors, stale = reviews.check_surfaces(inv, root=ROOT, plan=plan)
    assert current == _methods_except(reviews.DOS_SOURCE) and not stale and len(errors) == 1
    assert 'changed independent' not in errors[0] and 'different linked observations' not in errors[0]


@pytest.mark.parametrize(('path', 'value'), [
    (('paging', 0, 'fixup_fragments'), [3, 1]),
    (('paging', 1, 'restored'), False),
    (('paging', 2, 'physical'), [0, 0]),
    (('remap', 'restored'), 31),
    (('remap', 'original_binding_reused'), True),
    (('remap', 'mode_targets', 'pae-2m', 1, 1), 0x810400),
    (('remap', 'export_children'), 7),
    (('game', 'execution_proven'), True),
    (('game', 'target_object'), 2),
    (('game', 'fresh_binding'), False),
    (('client', 'qemu_layer_stops'), '1111/1111'),
    (('client', 'restored_layer_generation'), '0'),
    (('commands', 2, 'answers'), '[1, 1]'),
    (('commands', 6, 'normalized_return'), 'False'),
])
def test_layer_review_checks_observations_after_rehash(review_groups, path, value):
    inv, plan, groups, records = review_groups
    group = reviews.LAYER_CONTROL
    proof = records[group]
    target = proof['observations']
    for key in path[:-1]:
        target = target[key]
    assert target[path[-1]] != value
    target[path[-1]] = value
    proof['runs'][path[0]]['observations_sha256'] = reviews.digest(proof['observations'][path[0]])
    _bind(inv, groups[group], proof)
    current, errors, stale = reviews.check_surfaces(inv, root=ROOT, plan=plan)
    assert current == _methods_except(group) and not stale and len(errors) == 1
    assert 'changed independent' not in errors[0] and 'different linked observations' not in errors[0]


@pytest.mark.parametrize('damage', ['older image', 'wrong exporter', 'missing helper', 'full game', 'case',
                                     'parent', 'missing observer', 'no cleanup', 'reference swap'])
def test_layer_review_rejects_incomplete_or_substituted_evidence(review_groups, damage):
    inv, plan, groups, records = review_groups
    group = reviews.LAYER_CONTROL
    proof = records[group]
    runs = proof['runs']
    if damage == 'older image':
        runs['remap']['qemu'] = proof['inputs']['qemu']
    elif damage == 'wrong exporter':
        runs['remap']['processes']['interpreters'] -= 1
    elif damage == 'missing helper':
        proof['test_hashes'].pop('tests/support/le_remap_qemu.py')
    elif damage == 'full game':
        runs['game']['supplying_selection'] = 'protected-doom-code-native'
    elif damage == 'case':
        runs['game']['selected_node'] = runs['game']['nodes'][0]
    elif damage == 'parent':
        runs['protected']['reviewed_run'] = 'layers'
    elif damage == 'missing observer':
        runs['paging']['processes'].pop('files_sha256')
    elif damage == 'no cleanup':
        runs['identity']['leader_reaped'] = False
    elif damage == 'reference swap':
        runs['client']['dosbox'] = proof['inputs']['stable']
    proof['review']['observations_sha256'] = reviews.digest({k: v for k, v in proof.items() if k != 'review'})
    _bind(inv, groups[group], proof)
    current, errors, stale = reviews.check_surfaces(inv, root=ROOT, plan=plan)
    assert current == _methods_except(group) and not stale and len(errors) == 1
    assert 'changed independent' not in errors[0]


def test_layer_review_requires_the_actual_supplying_game_selection(review_groups):
    inv, plan, groups, records = review_groups
    group = reviews.LAYER_CONTROL
    selected = plan['test_sets']['doom-qemu-only']
    selected['argv'][-1] += '::test_native_original_doom_hud_and_no_input_control'
    current, errors, stale = reviews.check_surfaces(inv, root=ROOT, plan=plan)
    expected = {group: 'changed supplying game selection'}
    # Hardware selects this game directly. The layer review uses the
    # supplying game campaign. Each must lose its own decision.
    if reviews.HARDWARE in records:
        expected[reviews.HARDWARE] = 'changed selected arguments or profiles'
    assert not errors and stale == expected
    assert current == _methods_except(*expected)
