"""A new DOS capability cannot silently vanish from the migration ledger."""
import ast
import inspect
import json
from pathlib import Path
import re
from types import SimpleNamespace

import pytest

from fdisbull.cli import main, respond
from fdisbull import dos_surface_reviews as reviews
from fdisbull.debugger import DebugSession, DebugWorkspace
from fdisbull.dos_campaign_reviews import COMBINED_REVIEWS
from fdisbull.dos_surface_reviews import VENDOR_REVIEWS
from fdisbull.dos_migration import migration_status
from scripts.dosbox_rpc_census import census


ROOT = Path(__file__).resolve().parents[1]


def _assert_switch_gate(report):
    gate = report['default_switch_gate']
    qualified = report['surface_reviews']
    assert gate['eligible'] is False and report['status'] == 'in_progress'
    assert 'local evaluation only' in gate['action'].lower()
    assert gate['unqualified_surfaces'] == sum(report['inventory_counts'].values()) - len(qualified['current'])
    assert gate['unqualified_campaigns'] == [
        name for name in reviews.REQUIRED_CAMPAIGNS
        if not report.get('campaign_reviews', {}).get(name, {}).get('implementation_matches')]
    assert report['default_backend'] == 'qemu-dos'
    assert report['reviewed_default_backend'] == 'dosbox'
    assert report['default_candidate'] == {
        'scope': 'new-com-mz-launches',
        'reviewed_base': '291f11df54fec361d86d6212fd78b4bb7c896ce9',
        'release_authorized': False,
    }
    assert report['retained_fallback_backends'] == ['dosbox', 'dosbox-qemu']
    assert report['automatic_runtime_fallback'] is report['policy']['automatic_runtime_fallback'] is False
    assert report['dosbox_removal_permitted'] is report['policy']['dosbox_retirement_allowed'] is False


def _core_status(report, key):
    scope = report['surface_reviews']['scopes'].get(reviews.CORE)
    return 'qualified' if scope and key in scope['methods'] else 'unqualified'


def test_every_reported_surface_has_an_explicit_verified_qualification():
    report = migration_status(details=True)
    current = set(report['surface_reviews']['current'])
    rows = [row for section in ('public_methods', 'rpc_methods', 'extra_surfaces') for row in report[section]]
    for row in rows:
        name = row.get('method', row.get('id'))
        assert row['qualification'] == ('qualified' if name in current else 'unqualified'), name
    assert sum(r['qualification'] == 'unqualified' for r in rows) == report['default_switch_gate']['unqualified_surfaces']


@pytest.mark.parametrize('label', [None, 'pending'])
def test_incomplete_labels_are_unqualified_in_filtered_json_without_mutating_inventory(monkeypatch, label):
    from copy import deepcopy
    from fdisbull import dos_migration as migration

    inventory = deepcopy(migration._inventory())
    item = next(row for row in inventory['extra_surfaces'] if row['id'] == 'hardware-and-driver-compatibility')
    if label is None:
        item.pop('qualification', None)
    else:
        item['qualification'] = label
    before = deepcopy(item)
    monkeypatch.setattr(migration, '_inventory', lambda: inventory)
    response = respond({'method': 'dos-migration', 'params': {'surface': item['id']}})
    assert response['ok']
    selected, = response['result']['extra_surfaces']
    assert selected['qualification'] == 'unqualified'
    assert response['result']['default_switch_gate']['eligible'] is False
    assert item == before


def test_unreviewed_campaign_label_cannot_clear_the_installed_gate(monkeypatch):
    from copy import deepcopy
    from fdisbull import dos_migration as migration

    ledger = deepcopy(migration._inventory())
    name = 'desqview-task-switching'
    row = next(c for c in ledger['required_campaigns'] if c['id'] == name)
    row.update(qualification='qualified', review={'independent': True, 'passed': 99})
    monkeypatch.setattr(migration, '_inventory', lambda: ledger)
    status = migration.migration_status()
    assert name in status['default_switch_gate']['unqualified_campaigns']
    assert status['campaign_reviews'][name]['implementation_matches'] is False
    assert not status['default_switch_gate']['eligible'] and not status['dosbox_removal_permitted']
    assert row['qualification'] == 'qualified'


@pytest.mark.parametrize('change', ['removed', 'duplicated'])
def test_incomplete_campaign_inventory_keeps_the_missing_gate_open(monkeypatch, change):
    from copy import deepcopy
    from fdisbull import dos_migration as migration

    ledger = deepcopy(migration._inventory())
    items = ledger['required_campaigns']
    name = items.pop(0)['id']
    if change == 'duplicated':
        items.append(dict(items[-1]))
    monkeypatch.setattr(migration, '_inventory', lambda: ledger)
    report = migration.migration_status()
    assert name in report['default_switch_gate']['unqualified_campaigns']
    assert not report['default_switch_gate']['eligible']
    assert any('campaign inventory' in e for e in report['surface_reviews']['errors'])


def test_windows_review_is_bound_to_the_loaded_module_set(tmp_path, monkeypatch):
    from fdisbull import dos_migration as migration
    from copy import deepcopy
    import hashlib
    packages = {name: ['__init__'] for name in ('fdisbull', 'fdisbull_core', 'fdisbull_player')}
    packages['fdisbull'].append('debugger')
    files = {}
    for package, names in packages.items():
        folder = tmp_path / package
        folder.mkdir()
        for name in names:
            path = folder / (name + '.py')
            path.write_text('# selected ' + name)
            files[f'{package}/{path.name}'] = hashlib.sha256(path.read_bytes()).hexdigest()
    digest = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    from fdisbull import dos_campaign_reviews as campaigns
    from fdisbull.dos_surface_reviews import digest as pin

    guest = tmp_path / 'fdisbull/agent.c'
    guest.write_bytes(b'fixture resource')
    record = dict(source_commit='a'*40, evidence_sha256='f'*64, modules=packages, modules_sha256=digest,
                  guest_files={'agent.c': hashlib.sha256(guest.read_bytes()).hexdigest()})
    monkeypatch.setattr(campaigns, 'WINDOWS_BINDING_SHA256', pin(record))
    ledger = deepcopy(migration._inventory())
    campaign = next(c for c in ledger['required_campaigns'] if c['id'] == 'windows-shared-core-regression')
    campaign.update(qualification='qualified', review=record)
    monkeypatch.setattr(migration, '_inventory', lambda: ledger)
    monkeypatch.setattr(migration, '_package_root', lambda package: tmp_path / package)
    def check(ok):
        report = migration.migration_status()
        gate = report['default_switch_gate']
        assert (campaign['id'] not in gate['unqualified_campaigns']) is ok
        _assert_switch_gate(report)
        if not ok:
            assert not gate['eligible']
        assert report['runtime_validation'] == 'not_run'
        detail = report['campaign_reviews'][campaign['id']]
        assert detail['implementation_matches'] is ok
        assert detail['source_commit'] == 'a'*40
        assert campaign['qualification'] == 'qualified'
    check(True)
    guest.write_bytes(b'changed resource')
    check(False)
    guest.write_bytes(b'fixture resource')
    check(True)
    record['evidence_sha256'] = 'e' * 64
    check(False)
    record['evidence_sha256'] = 'f' * 64
    check(True)
    path = tmp_path/'fdisbull/debugger.py'
    path.write_text('# modified')
    check(False)
    path.write_text('# selected debugger')
    check(True)
    shadow = tmp_path/'fdisbull/debugger'
    shadow.mkdir()
    (shadow/'__init__.py').write_text('raise AssertionError("do not import me")')
    check(False)
    (shadow/'__init__.py').unlink()
    check(True)
    packages['fdisbull'].append('../outside')
    check(False)
    packages['fdisbull'].pop()
    packages['fdisbull'].append('debugger')
    check(False)
    packages['fdisbull'].pop()
    (tmp_path/'fdisbull_core/__init__.py').unlink()
    check(False)
    campaign.pop('review')
    status = migration.migration_status()
    assert not status['campaign_reviews'][campaign['id']]['implementation_matches']
    assert campaign['id'] in status['default_switch_gate']['unqualified_campaigns']


def public_dos_routes():
    tree = ast.parse(inspect.getsource(DebugWorkspace))
    found = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        for key, value in zip(node.keys, node.values):
            if (isinstance(key, ast.Constant) and isinstance(key.value, str)
                    and key.value.startswith('debug-') and isinstance(value, ast.Constant)
                    and isinstance(value.value, str) and hasattr(DebugSession, value.value)):
                found[key.value] = value.value
    return found


def test_every_public_dos_route_is_classified_once():
    report = migration_status(details=True)
    actual = public_dos_routes()
    declared = report['public_methods']
    assert len({row['method'] for row in declared}) == len(declared)
    assert {row['method']: row['operation'] for row in declared} == actual
    assert len(declared) == 85
    assert actual['debug-step'] == 'step'
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    assert 'tests/test_debug_launch_cleanup.py' in plan['test_sets']['inventory-and-public-host']['argv']
    assert actual['debug-tracking'] == 'tracking_status'
    # Refusing routes are intentional compatibility behavior, not missing ports.
    for row in declared:
        if row['method'] in ('debug-write-memory', 'debug-write-registers'):
            assert row['legacy_status'] == 'explicitly_refused'


def test_native_protocol_and_host_consumers_have_no_unclassified_dos_methods():
    report = migration_status(details=True)
    declared = {row['method'] for row in report['rpc_methods']}
    assert len(declared) == len(report['rpc_methods'])
    # Full-source replay includes unchanged upstream diagnostics outside every
    # patch hunk. It validates declarations and dispatch, with pinned inputs.
    discovered = set(census(ROOT)['methods'])
    modules = {Path(inspect.getfile(cls)) for cls in DebugSession.__mro__ if cls is not object}
    modules.update(ROOT / ('src/fdisbull/' + name) for name in (
        'dosbox_rpc.py', 'debug_state.py', 'runtime_observations.py',
        'debug_wait.py', 'screenshot_codecs.py', 'runtime_code.py', 'keyboard_input.py',
        'frame_coherence.py', 'runtime_source_matching.py'))
    for path in modules:
        if not path.is_file():
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr in ('call', '_keyboard_call') and node.args
                    and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
                method = node.args[0].value
                if node.func.attr == '_keyboard_call':
                    method = 'input.keyboard.' + method
                # No namespace allowlist: a new diagnostic family must not
                # disappear just because its prefix was absent historically.
                if re.fullmatch(r'[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+', method):
                    discovered.add(method)
    assert discovered == declared


def test_slices_are_dependency_ordered_and_witnesses_exist():
    report = migration_status(details=True)
    seen = set()
    for item in report['slices']:
        assert item['id'] not in seen
        assert set(item['depends_on']) <= seen
        assert item['gate']
        for path in item['witness_tests']:
            assert (ROOT / path).is_file(), path
        seen.add(item['id'])
    for key in ('rpc_methods', 'public_methods', 'extra_surfaces'):
        assert all(row['slice'] in seen for row in report[key])


def test_restore_and_input_witnesses_keep_host_and_guest_checks_separate():
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    sets = plan['test_sets']
    witnesses = {item['id']: set(item['witness_tests']) for item in migration_status(details=True)['slices']}
    for family, host, native, name in (
        ('core', 'inventory-and-public-host', 'tracking-lifetime-paired', 'paired_tracking_lifetime'),
        ('clock-media-input', 'keyboard-client-host', 'keyboard-client-paired', 'paired_key_consumption'),
        ('qualification', 'inventory-and-public-host', 'real-game-qemu-only', 'qemu_dice_idle_process'),
    ):
        test = f'tests/test_{name}.py'
        guest = f'tests/test_{name}_native.py'
        assert {test, guest} <= witnesses[family]
        assert test in sets[host]['argv'] and guest not in sets[host]['argv']
        assert guest in sets[native]['argv']
    admission = 'tests/test_qemu_process_restore_header.py'
    assert admission in witnesses['histories'] and admission in sets['checkpoint-host']['argv']
    paged = 'tests/test_dosbox_paged_identity_native.py'
    assert paged in witnesses['qualification'] and paged in sets['paged-identity-legacy']['argv']
    for name, flag, parents in (
        ('tracking-lifetime-paired', 'PAIRED_TRACKING', {'paired-dos'}),
        ('paged-identity-legacy', 'DOSBOX_PAGED_IDENTITY', {'dosbox-layer-identity', 'protected-legacy'}),
    ):
        spec = sets[name]
        assert {'--require-native', '--maxfail=1'} <= set(spec['argv'])
        profile = plan['environment_profiles'][spec['environment_profile']]
        assert set(profile['extends']) == parents
        assert profile['require'][f'FDISBULL_REQUIRE_{flag}'] == '1'


def test_history_and_coordinate_witnesses_require_their_actual_guests():
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    groups = {item['id']: item for item in plan['work_groups']}
    profiles = plan['environment_profiles']
    report = migration_status(details=True)
    witnesses = {item['id']: set(item['witness_tests']) for item in report['slices']}
    for group, family, selection, profile, filenames in (
        ('histories-and-trials', 'histories', 'histories-paired', 'paired-history-clients',
         ('paired_history_deadline', 'paired_cpu_undo_routes', 'paired_timeline_routes', 'paired_history_experiment')),
        ('histories-and-trials', 'histories', 'history-script-stop-native', 'native-layers',
         ('qemu_history_script_stop',)),
        ('coordinate-mouse', 'clock-media-input', 'coordinate-client-paired', 'native-workflows',
         ('paired_public_coordinate',)),
    ):
        assert selection in groups[group]['existing_test_sets']
        spec = plan['test_sets'][selection]
        assert spec['environment_profile'] == profile and '--maxfail=1' in spec['argv']
        assert ('--require-native' in spec['argv']) == selection.endswith('-paired')
        for filename in filenames:
            path = f'tests/test_{filename}_native.py'
            assert path in witnesses[family] and path in spec['argv']
    listed = set().union(*witnesses.values())
    for group in ('coordinate-mouse', 'histories-and-trials'):
        for name in groups[group]['existing_test_sets']:
            for node in plan['test_sets'][name]['argv']:
                if node.startswith('tests/'):
                    assert node.split('::')[0] in listed
    assert set(profiles['paired-history-clients']['extends']) == {'paired-dos', 'native-layers', 'frame-dosbox'}
    assert profiles['native-layers']['require']['FDISBULL_REQUIRE_QEMU_LAYERS'] == '1'
    assert profiles['frame-dosbox']['require']['FDISBULL_REQUIRE_FRAME_NATIVE'] == '1'
    assert profiles['native-workflows']['require']['FDISBULL_REQUIRE_QEMU_MOUSE'] == '1'
    _assert_switch_gate(report)


def test_checkpoint_script_key_and_frame_clients_keep_runtime_requirements():
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    profiles = plan['environment_profiles']
    groups = {item['id']: set(item['existing_test_sets']) for item in plan['work_groups']}
    report = migration_status(details=True)
    witnesses = {item['id']: set(item['witness_tests']) for item in report['slices']}
    for name, profile, filename, section, owners in (
        ('checkpoint-alias-paired', 'paired-state-clients', 'checkpoint_clients', 'checkpoints',
         ('checkpoint-contract',)),
        ('checkpoint-snake-rpc-paired', 'paired-dos-fallback', 'snake_checkpoint_rpc', 'checkpoints',
         ('checkpoint-contract',)),
        ('input-redraw-paired', 'paired-keyboard', 'frame_consumption', 'clock-media-input',
         ('clock-and-physical-input', 'coherent-frames')),
        ('script-key-recovery-paired', 'paired-keyboard', 'script_key_recovery', 'clock-media-input',
         ('clock-and-physical-input',)),
    ):
        choice = plan['test_sets'][name]
        path = f'tests/test_paired_{filename}_native.py'
        assert choice['environment_profile'] == profile and path in witnesses[section]
        assert {'--require-native', '--maxfail=1', path} <= set(choice['argv'])
        assert all(name in groups[group] for group in owners)
    assert set(profiles['paired-state-clients']['extends']) == {'paired-dos', 'dosbox-process-identity'}
    assert 'FDISBULL_QEMU_IMG' in profiles['paired-state-clients']['inputs']
    fallback = profiles['paired-dos-fallback']
    assert 'paired-dos' in fallback['extends'] and 'FDISBULL_QEMU_IMG' in fallback['inputs']
    assert fallback['require']['FDISBULL_REQUIRE_DOSBOX_FALLBACK_REHEARSAL'] == '1'
    assert 'FDISBULL_FREEDOS_RUNTIME' in profiles['paired-dos']['inputs']
    cold = next(x for x in plan['required_campaigns'] if x['id'] == 'cold-restore-and-epoch')
    assert 'checkpoint-snake-rpc-paired' in cold['existing_test_sets']
    assert profiles['paired-keyboard']['require']['FDISBULL_REQUIRE_QEMU_PAIRED_KEYBOARD'] == '1'
    assert plan['test_sets']['clock-input-legacy']['environment_profile'] == 'dosbox-paged-identity'
    assert {'source-host', 'layers-native'} <= groups['clock-and-physical-input']


def test_exact_surface_and_slice_discovery_fit_the_default_wire_budget(tmp_path):
    from fdisbull.output_limits import DEFAULT_INLINE_BYTES, OutputPolicy, output_policy_context

    all_rows = migration_status(details=True)
    sections = ('rpc_methods', 'public_methods', 'extra_surfaces')
    policy = OutputPolicy(DEFAULT_INLINE_BYTES, artifact_dir=tmp_path / 'unused')

    def lookup(**filters):
        frame = dict(id='m' * 254, method='dos-migration', params=dict(details=True, **filters))
        encoded = policy.render(respond(frame))
        assert len(encoded.encode('ascii')) + 1 <= DEFAULT_INLINE_BYTES
        response = json.loads(encoded)
        assert response['ok'] and response['id'] == frame['id']
        result = response['result']
        assert result.get('format') == all_rows['format'], filters
        assert result['inventory_counts'] == all_rows['inventory_counts']
        assert result['default_switch_gate'] == all_rows['default_switch_gate']
        for field in ('default_backend', 'reviewed_default_backend', 'default_candidate', 'status'):
            assert result[field] == all_rows[field]
        return result

    with output_policy_context(policy):
        slices = {item['id']: item for item in all_rows['slices']}
        for key, expected in slices.items():
            result = lookup(slice=key)
            assert result['slices'] == [expected]
            local_ids = {r.get('method', r.get('id')) for section in sections
                         for r in all_rows[section] if r['slice'] == key}
            reviews = all_rows['surface_reviews']
            matching = {name: scope for name, scope in reviews['scopes'].items()
                        if not local_ids.isdisjoint(scope['methods'])}
            assert result['surface_reviews'] == dict(reviews, scopes=matching)
            assert result['campaign_reviews'] == all_rows['campaign_reviews']
            for group in sections:
                assert result[group] == [entry for entry in all_rows[group] if entry['slice'] == key]
        for group in sections:
            for row in all_rows[group]:
                key = row.get('method', row.get('id'))
                result = lookup(surface=key)
                assert result['surface_reviews'] == all_rows['surface_reviews']
                assert result['slices'] == [slices[row['slice']]], key
                assert result[group] == [row] and not any(result[g] for g in sections if g != group)
    assert not (tmp_path / 'unused').exists()


def test_default_and_fallback_remain_explicit_at_every_gate_state():
    report = migration_status()
    assert report['native_backend'] == 'qemu-dos'
    _assert_switch_gate(report)
    assert report['runtime_validation'] == 'not_run'
    assert 'public_methods' not in report  # The ordinary summary stays compact.
    report['default_backend'] = 'accidental-caller-mutation'
    report['default_candidate']['release_authorized'] = True
    _assert_switch_gate(migration_status())


def test_candidate_reopens_the_reviewed_dispatcher_without_rewriting_the_ledger():
    from fdisbull import dos_migration as migration

    ledger = migration._inventory()
    assert ledger['default_backend'] == 'dosbox'
    assert all('debugger' in proof['modules']['fdisbull'] for proof in ledger['surface_reviews'].values())
    assert all(row['qualification'] == 'qualified' for section in
               ('public_methods', 'rpc_methods', 'extra_surfaces', 'required_campaigns') for row in ledger[section])
    report = migration_status()
    _assert_switch_gate(report)
    evidence = report['surface_reviews']
    assert evidence['current'] == [] and evidence['scopes'] == {} and evidence['errors'] == []
    assert evidence['stale'].keys() == ledger['surface_reviews'].keys() == reviews.GROUPS.keys()
    assert report['default_switch_gate']['unqualified_surfaces'] == 145
    assert report['default_switch_gate']['unqualified_campaigns'] == list(reviews.REQUIRED_CAMPAIGNS)


def test_even_complete_review_results_cannot_authorize_a_local_candidate(monkeypatch):
    from fdisbull import dos_campaign_reviews as campaigns, dos_migration as migration

    # Isolate the policy decision from the changed module identities checked above.
    methods = {name for group in reviews.GROUPS.values() for name in group}
    monkeypatch.setattr(reviews, 'check_surfaces', lambda inventory: (methods, [], {}))
    monkeypatch.setattr(migration, '_review_matches', lambda review: True)
    monkeypatch.setattr(campaigns, 'windows_resources_current', lambda *args: True)
    for module, name in ((campaigns, 'check_programs'), (campaigns, 'check_combined'),
                         (reviews, 'check_fallback'), (reviews, 'check_vendor')):
        monkeypatch.setattr(module, name, lambda *args: ('current', None))
    report = migration_status()
    assert report['default_switch_gate']['unqualified_surfaces'] == 0
    assert report['default_switch_gate']['unqualified_campaigns'] == []
    assert set(report['surface_reviews']['current']) == methods
    _assert_switch_gate(report)


def test_diagnostic_rpc_consumers_require_a_reviewed_disposition():
    report = migration_status(details=True)
    methods = {r['method']: r for r in report['rpc_methods']}
    output, diagnostic = methods['debug.output.read'], methods['debugger.execute_command']
    assert output['qualification'] == diagnostic['qualification'] == _core_status(report, 'debug.output.read')
    assert output['current_status'] == 'partial'
    assert 'debug-diagnostics' in output['native_route']
    assert "call('debug.output.read')" in output['native_route']
    assert 'out-N' in output['native_route'] and 'CURSOR_EXPIRED' in output['native_route']
    assert 'process-log bytes' in output['native_route']
    assert diagnostic['current_status'] == 'partial'
    assert "call('debugger.execute_command')" in diagnostic['native_route']
    from fdisbull.qemu_diagnostic_rpc import CAPACITY, COMMANDS
    assert str(CAPACITY) in output['native_route']
    assert list(COMMANDS) == diagnostic['legacy_contract']['allowed_commands']
    assert diagnostic['legacy_contract']['allowed_commands'] == ['HELP', 'CPU', 'PIC']
    assert diagnostic['legacy_contract']['requires_stopped'] is True
    assert 'runtime_source_matching._descriptors' in diagnostic['consumers']
    status = 'reviewed-local' if reviews.CORE in reviews.DECISIONS else 'open'
    assert output['disposition']['status'] == diagnostic['disposition']['status'] == status
    _assert_switch_gate(report)


@pytest.mark.parametrize(('method', 'family', 'group'), [
    ('layers.configure', 'layer', 'layers-and-controls'),
    ('video.screenshot', 'video', 'coherent-frames'),
    ('video.probe', 'video', 'coherent-frames'),
    ('frame.step', 'video', 'coherent-frames'),
    ('state.save', 'checkpoint', 'checkpoint-contract'),
    ('state.load', 'checkpoint', 'checkpoint-contract'),
    ('session.stop', 'shutdown', 'core-control'),
    ('execution.timing', 'timing', 'clock-and-physical-input'),
    ('input.keyboard.frame_edges', 'frame-key', 'coherent-frames'),
    ('debugger.execute_command', 'diagnostic', 'core-control'),
    ('debug.output.read', 'diagnostic', 'core-control'),
])
def test_local_client_only_qualifies_under_its_reviewed_profile(method, family, group):
    report = migration_status(surface=method)
    row, = report['rpc_methods']
    assert f"QemuDOSProcessSession.call('{method}')" in row['native_route']
    scope = report['surface_reviews']['scopes'].get(group)
    assert row['current_status'] == 'partial'
    if scope:
        assert method in scope['methods'] and row['qualification'] == 'qualified'
    else:
        assert row['qualification'] == 'unqualified'
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    section = next(g for g in plan['work_groups'] if g['id'] == group)
    assert method in section['surface_ids']
    for profile in ('host', 'paired'):
        name = f'{family}-client-{profile}'
        assert name in section['existing_test_sets']
        argv = plan['test_sets'][name]['argv']
        assert all((ROOT / item.split('::')[0]).is_file() for item in argv if item.startswith('tests/'))
        if profile == 'paired':
            assert '--require-native' in argv and '--maxfail=1' in argv


def test_stable_fetch_evidence_keeps_the_layers_comparison():
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    stable = plan['test_sets']['trace-stable']
    layers = plan['test_sets']['trace-legacy']
    assert layers['environment_profile'] == 'dosbox-trace'
    assert stable['environment_profile'] != layers['environment_profile']
    profile = plan['environment_profiles'][stable['environment_profile']]
    assert profile['require']['FDISBULL_REQUIRE_DOSBOX_STABLE_TRACE'] == '1'
    for spec in (stable, layers):
        assert {'tests/test_execution_event_native.py', '--require-native'} <= set(spec['argv'])
    group = next(g for g in plan['work_groups'] if g['id'] == 'trace-events')
    assert {'trace-stable', 'trace-legacy'} <= set(group['existing_test_sets'])
    fallback = next(c for c in plan['required_campaigns'] if c['id'] == 'dosbox-fallback-rehearsal')
    assert 'trace-stable' in fallback['existing_test_sets']


def test_persistent_fetch_checks_separate_native_replay_and_stable_comparison():
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    profiles = plan['environment_profiles']
    assert profiles['qemu-fetch']['require']['FDISBULL_REQUIRE_QEMU_TRACE'] == '1'
    assert 'FDISBULL_QEMU_TRACE' in profiles['qemu-fetch']['inputs']
    assert not profiles['qemu-fetch'].get('extends')
    native = plan['test_sets']['trace-fetch-native']
    paired = plan['test_sets']['trace-fetch-paired']
    checkpoint = profiles[native['environment_profile']]
    assert checkpoint['extends'] == ['qemu-fetch']
    assert {'FDISBULL_QEMU_IMG', 'NASM'} <= set(checkpoint['inputs'])
    assert all('DOSBOX' not in key for spec in (checkpoint, profiles['qemu-fetch'])
               for key in spec['inputs'])
    assert set(profiles[paired['environment_profile']]['extends']) == {'qemu-fetch', 'dosbox-stable-trace'}
    assert '--require-native' not in native['argv'] and '--require-native' in paired['argv']
    assert any(arg.endswith('::test_native_qemu_smc_replay_keeps_both_encodings') for arg in native['argv'])
    assert any(arg.endswith('::test_native_dosbox_qemu_smc_translation_bound_bytes_and_context')
               for arg in paired['argv'])
    group = next(g for g in plan['work_groups'] if g['id'] == 'trace-events')
    assert {'trace-fetch-native', 'trace-fetch-paired'} <= set(group['existing_test_sets'])
    assert group['qualification'] == 'qualified' and group['review_sha256']
    campaigns = {item['id']: item['existing_test_sets'] for item in plan['required_campaigns']}
    assert 'trace-fetch-native' in campaigns['cold-restore-and-epoch']
    assert 'trace-fetch-paired' in campaigns['dosbox-fallback-rehearsal']


# Keep inventory decisions outside the behavioral suites they qualify.
def test_score_service_discovery_and_selection_match_the_inventory():
    report = migration_status(surface='udl-uil-block-services')
    row, = report['extra_surfaces']
    assert row['status'] == 'partial'
    assert 'debug-block-service' in row['native_route']
    _assert_switch_gate(report)
    assert (row['qualification'] == 'qualified') == (row['id'] in report['surface_reviews']['current'])
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    section, = [g for g in plan['work_groups'] if row['id'] in g['surface_ids']]
    assert section['id'] == 'planned-block-services'
    assert section['qualification'] == 'qualified' and section['review_sha256']
    for suffix in ('lab', 'host', 'native'):
        assert 'block-services-' + suffix in section['existing_test_sets']


def test_screenshot_selection_and_operation_status_match_the_inventory():
    for surface in ('debug-screenshot', 'debug-screenshot-hooks'):
        report = migration_status(surface=surface)
        row, = report['public_methods']
        assert 'advance_source_frames' in row['native_route']
        assert (row['qualification'] == 'qualified') == (surface in report['surface_reviews']['current'])
        _assert_switch_gate(report)
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    groups = {entry['id']: entry for entry in plan['work_groups']}
    for group in ('screenshot-hooks', 'coherent-frames'):
        for kind in ('host', 'paired', 'cold'):
            name = 'screenshot-source-' + kind
            assert name in groups[group]['existing_test_sets']
            args = plan['test_sets'][name]['argv']
            assert all((ROOT / p).is_file() for p in args if p.startswith('tests/'))
    cold = next(item for item in plan['required_campaigns'] if item['id'] == 'cold-restore-and-epoch')
    assert 'screenshot-source-cold' in cold['existing_test_sets']
    assert cold['qualification'] == 'qualified' and cold['review_sha256'] == COMBINED_REVIEWS[cold['id']][1]


def test_independent_games_do_not_replace_either_reference_or_fallback():
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    games = next(item for item in plan['required_campaigns'] if item['id'] == 'real-game-comparison')
    assert {'real-game-qemu-only', 'real-game-paired', 'fallback-paired'} <= set(games['existing_test_sets'])
    assert games['qualification'] == 'qualified' and games['review_sha256'] == COMBINED_REVIEWS[games['id']][1]
    independent = plan['test_sets']['real-game-qemu-only']
    profile = plan['environment_profiles'][independent['environment_profile']]
    assert not profile.get('extends') and not any('DOSBOX' in key for key in profile['inputs'])
    assert profile['require']['FDISBULL_REQUIRE_QEMU_DOS_OS'] == '1'
    assert profile['pytest_flag'] == '--require-qemu-games' and profile['pytest_flag'] in independent['argv']
    assert '--require-native' not in independent['argv']
    assert all((ROOT / arg.split('::')[0]).is_file() for arg in independent['argv'] if arg.startswith('tests/'))
    paired = plan['test_sets']['real-game-paired']
    assert '--require-native' in paired['argv'] and '--require-qemu-games' not in paired['argv']
    assert {'tests/test_qemu_dos_game_parity_native.py', 'tests/test_qemu_dos_workloads_native.py'} <= set(paired['argv'])


def test_retained_raster_and_coordinate_clicks_have_independent_reviews():
    report = migration_status(details=True)
    rows = {row.get('method'): row for key in ('rpc_methods', 'public_methods')
            for row in report[key]}
    clicks = {'input.mouse.click', 'debug-click', 'debug-click-frame'}
    verified = report['surface_reviews']['scopes'].get('coordinate-mouse')
    if verified:
        assert set(verified['methods']) == clicks and verified['scope'] == 'observed-int33-mode-13h'
    frames = report['surface_reviews']['scopes'].get('coherent-frames')
    if frames:
        assert frames['scope'] == 'retained-rasters-and-frame-input'
        assert not clicks.intersection(frames['methods'])
    for method in clicks | {'debug-frame-probe', 'frame.step', 'video.probe'}:
        assert rows[method]['current_status'] == 'partial'
        scope = verified if method in clicks else frames
        expected = 'qualified' if scope and method in scope['methods'] else 'unqualified'
        assert rows[method]['qualification'] == expected
        assert rows[method]['native_route']
    extras = {row['id']: row for row in report['extra_surfaces']}
    for name in ('python-frame-rgba', 'remote-tool-consumers'):
        assert extras[name]['status'] == 'partial' and extras[name]['native_route']
        scope = frames if name == 'python-frame-rgba' else report['surface_reviews']['scopes'].get('remote-consumers')
        expected = 'qualified' if scope and name in scope['methods'] else 'unqualified'
        assert extras[name].get('qualification', 'unqualified') == expected
    _assert_switch_gate(report)


def test_work_plan_partitions_every_inventory_obligation_once():
    report = migration_status(details=True)
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    rows = [r for key in ('rpc_methods', 'public_methods', 'extra_surfaces') for r in report[key]]
    identifiers = [r.get('method', r.get('id')) for r in rows]
    planned = [name for group in plan['work_groups'] for name in group['surface_ids']]
    assert len(planned) == len(set(planned))
    assert set(planned) == set(identifiers)
    assert {key: plan['coverage'][key] for key in report['inventory_counts']} == report['inventory_counts']
    assert plan['coverage']['total'] == len(rows) == 145
    from fdisbull.qemu_dos_process import QemuDOSProcessSession
    present = {row['method'] for row in report['public_methods']
               if hasattr(QemuDOSProcessSession, row['operation'])}
    assert present == {row['method'] for row in report['public_methods']
                       if row['current_status'] == 'partial'}
    assert plan['audit']['public_methods_present'] == len(present)
    assert plan['audit']['public_methods_absent'] == len(report['public_methods']) - len(present)
    control = next(group for group in plan['work_groups'] if group['id'] == 'core-control')
    assert {'debug-step', 'execution.step'} <= set(control['surface_ids'])
    assert 'debug-stop-native' in control['existing_test_sets']
    initial = plan['test_sets']['debug-stop-native']
    assert initial['environment_profile'] == 'debug-stop'
    assert initial['argv'][-1] == 'tests/test_qemu_debug_stop_ack_native.py'
    assert plan['environment_profiles']['debug-stop']['require'] == {'FDISBULL_REQUIRE_QEMU_DEBUG_STOP_ACK': '1'}
    legacy = plan['test_sets']['public-step-legacy']
    assert legacy['environment_profile'] == 'dosbox-trace'
    assert 'tests/test_dos_step.py' in legacy['argv']
    paired = plan['test_sets']['public-call-paired']
    assert {'public-step-legacy', 'public-call-paired'} <= set(control['existing_test_sets'])
    assert {'--require-native', '--maxfail=1', 'tests/test_paired_public_call_native.py'} <= set(paired['argv'])
    profile = plan['environment_profiles'][paired['environment_profile']]
    assert profile['require']['FDISBULL_REQUIRE_PAIRED_PUBLIC_CALL'] == '1'
    assert 'tests/test_paired_public_call.py' in plan['test_sets']['dos-execution-host']['argv']
    identity = plan['test_sets']['legacy-process-identity']
    assert 'legacy-process-identity' in control['existing_test_sets']
    assert 'tests/test_dos_guest_exit.py' in identity['argv']
    profile = plan['environment_profiles'][identity['environment_profile']]
    assert profile['require']['FDISBULL_REQUIRE_COLD_DOS_GUEST_EXIT_IDENTITY'] == '1'
    combined = plan['test_sets']['layers-identity-legacy']
    parents = plan['environment_profiles'][combined['environment_profile']]['extends']
    assert set(parents) == {identity['environment_profile'], legacy['environment_profile']}
    assert '--require-native' in combined['argv']
    assert combined['argv'][-1].startswith('tests/test_dosbox_layers_identity.py::test_native_')
    assert report['inventory_counts']['rpc_methods'] == 37
    reviewed = [row for row in rows if row.get('qualification') == 'qualified']
    assert report['default_switch_gate']['unqualified_surfaces'] == len(rows) - len(reviewed)
    assert {row.get('method', row.get('id')) for row in reviewed} == set(report.get('surface_reviews', {}).get('current', []))
    declared_count = sum(len(g['surface_ids']) for g in plan['work_groups'] if g['qualification'] == 'qualified')
    assert plan['policy']['qualified_surfaces_added'] == declared_count
    assert len(reviewed) <= declared_count
    declared = [r['id'] for r in plan['required_campaigns'] if r.get('qualification') == 'qualified']
    assert 'dosbox-fallback-rehearsal' in declared
    reviewed = {*VENDOR_REVIEWS, *COMBINED_REVIEWS}
    if reviews.PROGRAMS in reviews.DECISIONS:
        reviewed.add(reviews.PROGRAMS)
    assert reviewed <= set(declared)
    assert set(declared) <= {'windows-shared-core-regression', 'dosbox-fallback-rehearsal', *reviewed}
    assert plan['policy']['qualified_campaigns_added'] == len(declared)


def test_catalog_is_projectless_and_filterable(tmp_path, capsys):
    assert main(['dos-migration', '--surface', 'debug-layer-enable']) == 0
    reply = json.loads(capsys.readouterr().out)
    assert reply['ok']
    _assert_switch_gate(reply['result'])
    assert reply['result']['public_methods'][0]['slice'] == 'layers-hooks'
    reply = respond({'method': 'dos-migration', 'params': {'slice': 'checkpoints'}},
                    default_project=str(tmp_path / 'does-not-exist.fdb'))
    assert reply['ok']
    assert {row['slice'] for row in reply['result']['public_methods']} == {'checkpoints'}
    for options in ({'surface': 'missing'}, {'slice': 'missing'}, {'details': 1}):
        with pytest.raises(ValueError):
            migration_status(**options)


def test_missing_operation_reports_slice_without_fallback(tmp_path):
    workspace = DebugWorkspace()
    path = (tmp_path / 'project.fdb').resolve()
    workspace.sessions['one'] = SimpleNamespace(project=SimpleNamespace(path=path),
        metadata={'backend': 'qemu-dos'})
    with pytest.raises(ValueError, match='slice=layers-hooks.*No fallback was launched'):
        workspace.invoke('debug-layer-enable', path, {'run': 'one', 'layer': 'test'})


def test_native_method_audit_tracks_callable_routes_without_promoting_them():
    from fdisbull.qemu_dos_process import QemuDOSProcessSession

    report = migration_status(details=True)
    rows = report['public_methods']
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    present = [row for row in rows if callable(getattr(QemuDOSProcessSession, row['operation'], None))]
    assert plan['audit']['public_methods_present'] == len(present)
    assert plan['audit']['public_methods_absent'] == len(rows) - len(present)
    assert all(row['current_status'] == 'partial' and row['native_route'] for row in present)
    adapters = {'assisted_travel', 'spatial_action', 'scene_navigation', 'scene_click',
                'workflow_observe', 'workflow_act', 'text_observe', 'text_act'}
    assert adapters <= {row['operation'] for row in present}
    scope = report['surface_reviews']['scopes'].get('scene-workflows')
    for row in present:
        if row['operation'] in adapters:
            assert (row['qualification'] == 'qualified') == bool(scope and row['method'] in scope['methods'])
    group = next(group for group in plan['work_groups'] if group['id'] == 'scene-workflows')
    click = next(row for row in present if row['operation'] == 'scene_click')
    assert 'handle_popups' in click['native_route']
    for name in ('workflow-adapters-host', 'workflow-adapters-native'):
        suffix = '_native' if name.endswith('-native') else ''
        assert f'tests/test_qemu_scene_popup{suffix}.py' in plan['test_sets'][name]['argv']
        assert name in group['existing_test_sets']
        spec = plan['test_sets'][name]
        assert spec['environment_profile'] in plan['environment_profiles']
        assert all((ROOT / path).is_file() for path in spec['argv'] if path.startswith('tests/'))


def test_retained_scene_frame_wait_selects_the_guest_witness():
    from test_qemu_scene1_frame_wait_native import GATE

    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    spec = plan['test_sets']['runtime-scene1-frame-wait-native']
    profile = plan['environment_profiles'][spec['environment_profile']]
    assert profile['require'][GATE] == '1' and 'native-clock' in profile['extends']
    assert 'tests/test_qemu_scene1_frame_wait_native.py' in spec['argv']


def test_standalone_core_control_selects_the_authored_native_case():
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    spec = plan['test_sets']['core-control-paired-native']
    profiles = plan['environment_profiles']
    profile = profiles[spec['environment_profile']]
    assert profile['require']['FDISBULL_REQUIRE_QEMU_CORE_CONTROL'] == '1'
    assert 'paired-dos' in profile['extends']
    assert 'native-dos' in profiles['paired-dos']['extends'] and 'dosbox' in profiles['paired-dos']['extends']
    assert profiles['native-dos']['require']['FDISBULL_REQUIRE_QEMU_DOS_OS'] == '1'
    assert '--maxfail=1' in spec['argv'] and '--require-native' in spec['argv']
    assert 'tests/test_qemu_core_control_paired_native.py' in spec['argv']


def test_large_page_restore_requires_its_own_reference_when_selected(tmp_path, monkeypatch):
    import test_dosbox_pse_checkpoint_format_native as archive
    import test_qemu_le_remap_tracking_native as remap

    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    spec = plan['test_sets']['protected-remap-tracking-paired']
    assert 'tests/test_dosbox_pse_checkpoint_format_native.py' in spec['argv']
    profile = plan['environment_profiles'][spec['environment_profile']]
    assert 'paired-code-layers' in profile['extends']
    key = 'FDISBULL_DOSBOX_LARGE_PAGE_CANDIDATE'
    assert key in profile['inputs']
    flag = 'FDISBULL_REQUIRE_DOSBOX_LARGE_PAGE_CANDIDATE'
    assert profile['require'][flag] == '1'
    monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv(flag, raising=False)
    with pytest.raises(pytest.skip.Exception):
        remap.test_dosbox_large_page_candidate_paired_unassisted(tmp_path, {})
    with pytest.raises(pytest.skip.Exception, match=key):
        archive._candidate()
    monkeypatch.setenv(flag, '1')
    with pytest.raises(pytest.fail.Exception, match=key):
        archive._candidate()
    with pytest.raises(pytest.fail.Exception, match=key):
        remap.test_dosbox_large_page_candidate_paired_unassisted(tmp_path, {})


def test_driver_and_preview_witnesses_keep_their_distinct_qualification_gates():
    report = migration_status(details=True)
    rows = {r['id']: r for r in report['extra_surfaces']}
    display = 'native-display-window'
    scope = report['surface_reviews']['scopes'].get(display)
    assert (rows[display].get('qualification') == 'qualified') == bool(scope)
    if scope:
        assert scope['methods'] == [display] and scope['scope'] == 'macos-stopped-view-only-display'
    _assert_switch_gate(report)
    assert rows['hardware-and-driver-compatibility']['status'] == 'partial'
    assert rows['native-display-window']['status'] == 'partial'
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    for group, key, flag in (
        ('hardware-driver-campaigns', 'memory-services-native', 'FDISBULL_REQUIRE_QEMU_MEMORY_SERVICES'),
        ('hardware-driver-campaigns', 'qemm-edr-native', 'FDISBULL_REQUIRE_QEMM_NATIVE'),
        ('hardware-driver-campaigns', 'desqview-native', 'FDISBULL_REQUIRE_DESQVIEW_NATIVE'),
        ('native-display-window', 'appkit-window-native', 'FDISBULL_REQUIRE_QEMU_WINDOW'),
        ('native-display-window', 'retained-preview-native', 'FDISBULL_REQUIRE_QEMU_SPECTATOR'),
    ):
        section = next(g for g in plan['work_groups'] if g['id'] == group)
        approved = group == display or group in reviews.DECISIONS
        assert section['qualification'] == ('qualified' if approved else 'unqualified')
        assert key in section['existing_test_sets']
        spec = plan['test_sets'][key]
        assert plan['environment_profiles'][spec['environment_profile']]['require'][flag] == '1'
        assert all((ROOT / path).is_file() for path in spec['argv'] if path.startswith('tests/'))


def test_private_vendor_campaigns_pin_images_and_require_separate_native_evidence():
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    campaigns = {item['id']: item for item in plan['required_campaigns']}
    for name, label, key in [('qemm-and-protected-v86', 'QEMM', 'qemm-edr-native'),
                             ('desqview-task-switching', 'DESQVIEW', 'desqview-native')]:
        expected = 'qualified' if name in VENDOR_REVIEWS else 'unqualified'
        assert campaigns[name]['qualification'] == expected
        assert key in campaigns[name]['existing_test_sets']
        assert key in campaigns['cold-restore-and-epoch']['existing_test_sets']
        spec = plan['test_sets'][key]
        tests = [f'tests/test_qemu_{label.lower()}_native.py']
        if label == 'DESQVIEW':
            tests.append('tests/test_qemu_desqview_pressure_native.py')
        assert spec['argv'] == ['python', '-m', 'pytest', '-q', *tests]
        profile = plan['environment_profiles'][spec['environment_profile']]
        variable = f'FDISBULL_{label}_IMAGE'
        assert {variable, variable + '_SHA256', 'FDISBULL_QEMU_DOS', 'FDISBULL_QEMU_IMG',
                'FDISBULL_QEMU_DOS_FIRMWARE'} <= set(profile['inputs'])
        assert profile['require'][f'FDISBULL_REQUIRE_{label}_NATIVE'] == '1'
    paired = plan['test_sets']['qemm-game-paired']
    assert '--require-native' in paired['argv']
    assert (ROOT / paired['argv'][-1]).is_file()
    assert set(plan['environment_profiles'][paired['environment_profile']]['extends']) == {
        'native-qemm-edr', 'paired-dos'}
    assert 'qemm-game-paired' in campaigns['real-game-comparison']['existing_test_sets']
    for method in ('state.get_registers', 'memory.read'):
        report = migration_status(surface=method)
        row, = report['rpc_methods']
        assert 'QEMM' in row['native_route'] and row['qualification'] == _core_status(report, method)


def test_dos_process_execution_inventory_links_scoped_routes_and_paired_gate():
    from fdisbull.qemu_execution_rpc import METHODS

    report = migration_status(details=True)
    rows = {row['method']: row for row in report['rpc_methods']}
    assert set(METHODS) == {'execution.continue', 'execution.wait', 'execution.pause', 'execution.step'}
    for method in METHODS:
        entry = rows[method]
        assert entry['qualification'] == _core_status(report, method) and entry['current_status'] == 'partial'
        assert f"QemuDOSProcessSession.call('{method}')" in entry['native_route']
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    for group in ('core-control', 'source-and-protected-dos'):
        item = next(g for g in plan['work_groups'] if g['id'] == group)
        if group == 'source-and-protected-dos' or group in reviews.DECISIONS:
            assert item['qualification'] == 'qualified' and item['review_sha256']
        else:
            assert item['qualification'] == 'unqualified'
        for key in ('dos-execution-host', 'dos-execution-paired-native'):
            assert key in item['existing_test_sets']
            spec = plan['test_sets'][key]
            assert all((ROOT / path).is_file() for path in spec['argv'] if path.startswith('tests/'))
    spec = plan['test_sets']['dos-execution-paired-native']
    profile = plan['environment_profiles'][spec['environment_profile']]
    assert '--maxfail=1' in spec['argv'] and '--require-native' in spec['argv']
    for name in ('QEMU_DOS_OS', 'QEMU_EXECUTION_RPC', 'QEMU_MZ_PAIRED', 'PAIRED_DOS_STEPS', 'QEMU_CORE_CONTROL'):
        assert profile['require']['FDISBULL_REQUIRE_' + name] == '1'


def test_dos_keyboard_rpc_profiles_have_separate_host_and_bios_evidence():
    from fdisbull.qemu_keyboard_rpc import FRAME_EDGES, METHODS
    report = migration_status(details=True)
    methods = {row['method']: row for row in report['rpc_methods']}
    for name in (*METHODS, 'agent.capabilities'):
        assert f"QemuDOSProcessSession.call('{name}')" in methods[name]['native_route']
        group = ('core-control' if name == 'agent.capabilities' else
                 'coherent-frames' if name == FRAME_EDGES else 'clock-and-physical-input')
        scope = report['surface_reviews']['scopes'].get(group)
        expected = 'qualified' if scope and name in scope['methods'] else 'unqualified'
        assert methods[name]['qualification'] == expected
    assert methods['agent.capabilities']['qualification'] == _core_status(report, 'agent.capabilities')
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    for group in ('core-control', 'clock-and-physical-input'):
        rows = next(g for g in plan['work_groups'] if g['id'] == group)
        assert {'keyboard-client-host', 'keyboard-client-paired'} <= set(rows['existing_test_sets'])
    test = plan['test_sets']['keyboard-client-paired']
    assert '--maxfail=1' in test['argv'] and '--require-native' in test['argv']
    profile = plan['environment_profiles'][test['environment_profile']]
    for flag in ('FDISBULL_REQUIRE_QEMU_PAIRED_KEYBOARD', 'FDISBULL_REQUIRE_QEMU_CLOCK'):
        assert profile['require'][flag] == '1'


def test_standalone_interrupt_and_mouse_checks_do_not_require_a_legacy_executable():
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    profiles = plan['environment_profiles']
    for name, group, flag, test in (
        ('dos-interrupt-native', 'core-control', 'FDISBULL_REQUIRE_QEMU_DOS_INTERRUPTS',
         'tests/test_qemu_dos_interrupt_native.py'),
        ('mouse-interaction-native', 'coordinate-mouse', 'FDISBULL_REQUIRE_QEMU_MOUSE',
         'tests/test_qemu_mouse_rpc_native.py::test_qemu_position_query_survives_replacement'),
    ):
        spec = plan['test_sets'][name]
        assert test in spec['argv'] and '--maxfail=1' in spec['argv']
        assert '--require-native' not in spec['argv']
        pending = [spec['environment_profile']]
        assert profiles[pending[0]]['require'][flag] == '1'
        seen = set()
        while pending:
            profile = pending.pop()
            if profile in seen:
                continue
            seen.add(profile)
            assert not any('DOSBOX' in key for key in profiles[profile].get('inputs', []))
            pending.extend(profiles[profile].get('extends', []))
        rows = next(g for g in plan['work_groups'] if g['id'] == group)
        assert name in rows['existing_test_sets']


def test_mouse_client_calls_are_scoped_to_pinned_driver_evidence():
    from fdisbull.qemu_mouse_rpc import METHODS
    report = migration_status(details=True)
    calls = {row['method']: row for row in report['rpc_methods']}
    timing = report['surface_reviews']['scopes'].get('clock-and-physical-input')
    for method in METHODS:
        row = calls[method]
        assert f"QemuDOSProcessSession.call('{method}')" in row['native_route']
        assert 'CuteMouse' in row['native_route']
        if timing:
            assert method in timing['methods'] and row['qualification'] == 'qualified'
        else:
            assert row['qualification'] == 'unqualified'
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    for group in ('coordinate-mouse', 'clock-and-physical-input', 'hardware-driver-campaigns'):
        item = next(g for g in plan['work_groups'] if g['id'] == group)
        assert {'mouse-client-host', 'mouse-client-paired', 'snake-mouse-native',
                'snake-mouse-paired'} <= set(item['existing_test_sets'])
    native = plan['test_sets']['snake-mouse-native']
    live = plan['environment_profiles'][native['environment_profile']]
    assert not live.get('extends') and not any('DOSBOX' in name for name in live['inputs'])
    assert live['require'] == {'FDISBULL_REQUIRE_QEMU_MOUSE': '1', 'FDISBULL_REQUIRE_QEMU_CLOCK': '1'}
    assert '--require-native' not in native['argv']
    assert '--require-native' in plan['test_sets']['snake-mouse-paired']['argv']
    spec = plan['test_sets']['mouse-client-paired']
    profile = plan['environment_profiles'][spec['environment_profile']]
    assert {'FDISBULL_CTMOUSE_EXE', 'FDISBULL_DOSBOX'} <= set(profile['inputs'])
    assert profile['require']['FDISBULL_REQUIRE_QEMU_MOUSE'] == '1'
    assert all((ROOT / p).is_file() for p in spec['argv'] if p.startswith('tests/'))


@pytest.mark.parametrize(('name', 'base'), [
    ('real-game-paired', 'paired-dos'),
    ('fallback-paired', 'paired-dos-fallback'),
])
def test_game_recovery_checks_the_selected_dos_console_before_the_round(name, base):
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    profiles = plan['environment_profiles']
    spec = plan['test_sets'][name]
    assert profiles[spec['environment_profile']]['extends'] == [base, 'dosbox-direct-restore']
    assert profiles['dosbox-direct-restore']['require']['FDISBULL_REQUIRE_DOSBOX_CONSOLE_WAIT'] == '1'
    assert '--require-native' in spec['argv'] and '--maxfail=1' in spec['argv']
    files = [arg for arg in spec['argv'] if arg.startswith('tests/')]
    assert files[0] == 'tests/test_dosbox_console_wait_native.py'
    game = 'test_dos_game_fallback_native' if name == 'fallback-paired' else 'test_qemu_dos_game_parity_native'
    assert 'tests/' + game + '.py' in files[1:]
    # The independent QEMU run and the two-reference Snake client have no
    # dependency on the DOSBox console wait used by the tic-tac-toe game.
    assert files[0] not in plan['test_sets']['real-game-qemu-only']['argv']
    assert plan['test_sets']['checkpoint-snake-rpc-paired']['environment_profile'] == 'paired-dos-fallback'


def test_explicit_fallback_has_distinct_guest_and_native_rehearsals():
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    campaign = next(g for g in plan['required_campaigns'] if g['id'] == 'dosbox-fallback-rehearsal')
    assert campaign['qualification'] == 'qualified' and campaign['review_sha256']
    report = migration_status()
    decision = report['campaign_reviews'][campaign['id']]
    assert decision['implementation_matches'] == (
        campaign['id'] not in report['default_switch_gate']['unqualified_campaigns'])
    if decision['implementation_matches']:
        assert decision['evidence_sha256'] == campaign['review_sha256']
        assert decision['scope'] == 'local-explicit-dosbox-fallback'
    assert plan['policy']['default_backend'] == report['reviewed_default_backend'] == 'dosbox'
    _assert_switch_gate(report)
    direct = plan['test_sets']['direct-restore-legacy']
    assert direct['environment_profile'] == 'dosbox-direct-restore'
    assert 'tests/test_dosbox_direct_restore_native.py' in direct['argv']
    assert 'tests/test_qemu_five_dice_idle_native.py' in plan['test_sets']['real-game-qemu-only']['argv']
    for name in ('fallback-host', 'fallback-paired', 'fallback-dosbox-qemu', 'direct-restore-legacy'):
        assert name in campaign['existing_test_sets']
        spec = plan['test_sets'][name]
        assert all((ROOT / p).is_file() for p in spec['argv'] if p.startswith('tests/'))
    assert {'tests/test_dos_state_format_separation.py', 'tests/test_dos_fallback_selection.py'} <= set(
        plan['test_sets']['fallback-host']['argv'])
    bridge = plan['environment_profiles']['dosbox-in-qemu']
    assert 'FDISBULL_DOS_QEMU_MEMORY_MIB' in bridge['inputs']
    assert bridge['require']['FDISBULL_REQUIRE_DOS_QEMU_MEMORY'] == '1'
    assert bridge['require']['FDISBULL_REQUIRE_DOS_QEMU'] == '1'
    pair = plan['environment_profiles']['paired-dos-fallback']
    assert pair['require']['FDISBULL_REQUIRE_DOSBOX_FALLBACK_REHEARSAL'] == '1'


def test_scoped_dos_control_calls_stay_linked_to_both_evidence_levels():
    from fdisbull.qemu_dos_control_rpc import METHODS
    report = migration_status(details=True)
    methods = {row['method']: row for row in report['rpc_methods']}
    assert set(METHODS) == {'session.status', 'state.get_registers', 'state.set_register',
                            'memory.read', 'memory.write',
                            'breakpoints.create', 'breakpoints.delete'}
    for name in (*METHODS, 'breakpoints.list'):
        row = methods[name]
        assert f"QemuDOSProcessSession.call('{name}')" in row['native_route']
        assert row['qualification'] == _core_status(report, name) and row['current_status'] == 'partial'
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    group = next(g for g in plan['work_groups'] if g['id']=='core-control')
    for name in ('dos-control-host','dos-control-paired-native'):
        assert name in group['existing_test_sets']
        spec = plan['test_sets'][name]
        assert all((ROOT / p).is_file() for p in spec['argv'] if p.startswith('tests/'))
        profile = plan['environment_profiles'][spec['environment_profile']]
        if name.endswith('-native'):
            assert '--require-native' in spec['argv'] and '--maxfail=1' in spec['argv']
            assert profile['require']['FDISBULL_REQUIRE_QEMU_CONTROL_RPC']=='1'
            assert profile['require']['FDISBULL_REQUIRE_QEMU_DOS_OS']=='1'


def test_stopped_file_positions_keep_reference_and_cold_restore_separate():
    report = migration_status(surface='debug-workspace-status', details=True)
    row, = report['extra_surfaces']
    assert 'include_guest_files' in row['native_route'] and row['status'] == 'partial'
    review = report['surface_reviews']
    assert ('debug-workspace-status' in review['current']) == (row['qualification'] == 'qualified')
    if row['qualification'] == 'qualified':
        scope = review['scopes']['workspace-files']
        assert scope['scope'] == 'checkpointed-freedos-files'
        assert row['review_sha256'] == scope['evidence_sha256']
    else:
        assert 'workspace-files' in review['stale'] or review['errors']
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    group = next(g for g in plan['work_groups'] if g['id'] == 'workspace-files')
    for name, profile, path in (
        ('workspace-history-native', 'native-workspace', 'tests/test_qemu_workspace_handles_native.py'),
        ('workspace-handles-reference', 'dosbox-nasm', 'tests/test_qemu_workspace_handles_reference.py'),
    ):
        batch = plan['test_sets'][name]
        assert name in group['existing_test_sets'] and batch['environment_profile'] == profile
        assert path in row['tests'] and path in batch['argv']
    assert '--require-native' in plan['test_sets']['workspace-handles-reference']['argv']
    _assert_switch_gate(report)


def test_workspace_frame_and_producer_batches_retain_explicit_runtime_selection():
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    cold = next(c for c in plan['required_campaigns'] if c['id'] == 'cold-restore-and-epoch')
    assert cold['qualification'] == 'qualified' and cold['review_sha256'] == COMBINED_REVIEWS[cold['id']][1]
    for name, profile, test in (
        ('workspace-timeline-native', 'native-workspace', 'tests/test_qemu_workspace_timeline_native.py'),
        ('checkpoint-producer-native', 'native-checkpoint-producers', 'tests/test_qemu_image_native.py'),
    ):
        row = plan['test_sets'][name]
        assert row['environment_profile'] == profile and test in row['argv']
        assert name in cold['existing_test_sets'] and (ROOT / test).is_file()
    pins = plan['environment_profiles']['native-checkpoint-producers']
    assert pins['require']['FDISBULL_REQUIRE_QEMU_IMAGE_IDENTITY'] == '1'
    assert {'FDISBULL_QEMU_IMAGE_BASELINE', 'FDISBULL_QEMU_SB16', 'FDISBULL_QEMU_IMAGE_EXPECTED_OLD',
            'FDISBULL_QEMU_IMAGE_EXPECTED_NEW'} <= set(pins['inputs'])


@pytest.mark.parametrize('replacement', ['a' * 64, 'b' * 63, 'g' * 64])
def test_two_producer_selection_requires_distinct_native_digests(monkeypatch, replacement):
    from test_qemu_image_native import runtime
    for key in ('FDISBULL_QEMU_IMAGE_BASELINE', 'FDISBULL_QEMU_SB16', 'FDISBULL_QEMU_DOS_BOOT_IMAGE',
                'FDISBULL_QEMU_DOS_MCOPY', 'NASM', 'FDISBULL_QEMU_DOS_FIRMWARE', 'FDISBULL_QEMU_IMG'):
        monkeypatch.setenv(key, 'unused')
    monkeypatch.setenv('FDISBULL_REQUIRE_QEMU_IMAGE_IDENTITY', '1')
    monkeypatch.setenv('FDISBULL_QEMU_IMAGE_EXPECTED_OLD', 'a' * 64)
    monkeypatch.setenv('FDISBULL_QEMU_IMAGE_EXPECTED_NEW', replacement)
    with pytest.raises(pytest.fail.Exception, match='distinct'):
        runtime()
    monkeypatch.setenv('FDISBULL_QEMU_IMAGE_EXPECTED_NEW', 'b' * 64)
    assert runtime()['FDISBULL_QEMU_IMAGE_EXPECTED_NEW'] == 'b' * 64


@pytest.mark.parametrize('details', [False, True])
def test_exact_surface_implies_its_slice_without_narrowing_the_review_gate(details):
    overall = migration_status()
    report = migration_status(surface='protected-v86-memory', details=details)
    row, = report['extra_surfaces']
    matching = [item for item in migration_status(details=details)['slices'] if item['id'] == row['slice']]
    assert len(matching) == 1 and report['slices'] == matching
    assert report == migration_status(surface=row['id'], slice=row['slice'], details=details)
    assert report['default_switch_gate'] == overall['default_switch_gate']
    assert report['inventory_counts'] == overall['inventory_counts']
    assert report['runtime_validation'] == 'not_run'
    other = next(item['id'] for item in overall['slices'] if item['id'] != row['slice'])
    with pytest.raises(ValueError, match='selected slice'):
        migration_status(surface=row['id'], slice=other, details=details)


def test_desqview_second_application_uses_its_own_profile_and_retains_monitor_only_case():
    plan = json.loads((ROOT / 'docs/DOS_QEMU_PARITY_WORK.json').read_text())
    key = 'desqview-game-native'
    original = plan['test_sets']['desqview-native']
    spec = plan['test_sets'][key]
    path = 'tests/test_qemu_desqview_game_native.py'
    assert spec['argv'] == ['python', '-m', 'pytest', '-q', path]
    profiles = plan['environment_profiles']
    profile = profiles[spec['environment_profile']]
    monitor = profiles[original['environment_profile']]
    assert profile['require'] == monitor['require'] == {'FDISBULL_REQUIRE_DESQVIEW_NATIVE': '1'}
    dice = plan['test_sets']['desqview-dice-native']
    dice_path = 'tests/test_qemu_desqview_dice_native.py'
    assert dice['argv'] == ['python', '-m', 'pytest', '-q', dice_path]
    assert dice['environment_profile'] == spec['environment_profile']
    assert 'FDISBULL_QEMU_DOS_MCOPY' not in monitor['inputs']
    assert profile['inputs'] == [*monitor['inputs'], 'FDISBULL_QEMU_DOS_MCOPY']
    campaigns = {row['id']: row for row in plan['required_campaigns']}
    for name in ('cold-restore-and-epoch', 'desqview-task-switching'):
        expected = 'qualified' if name in {*VENDOR_REVIEWS, *COMBINED_REVIEWS} else 'unqualified'
        assert campaigns[name]['qualification'] == expected
        assert {key, 'desqview-native', 'desqview-dice-native'} <= set(campaigns[name]['existing_test_sets'])
    for name in ('hardware-and-driver-compatibility', 'protected-v86-memory'):
        row, = migration_status(surface=name, details=True)['extra_surfaces']
        assert {path, dice_path} <= set(row['tests']) and row['status'] == 'partial'
