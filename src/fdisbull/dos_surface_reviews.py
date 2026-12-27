"""Validate the reviewed DOS surface contracts without starting an emulator.

The packaged inventory carries the evidence. The source audit also checks
the owning work group, its pytest selections, profiles and test helpers.
"""
from __future__ import annotations

from collections import Counter
import hashlib
from importlib.machinery import PathFinder
from importlib.util import find_spec
import json
from pathlib import Path
import re
import sys


ROOTS = {'fdisbull': 'src', 'fdisbull_player': 'player', 'fdisbull_core': 'packages/fdisbull-core/src'}
RAM = 'runtime-memory-adapter'
RAM_METHODS = {'debug-bind-runtime-memory': 'bind_runtime_memory',
               'debug-runtime-memory': 'runtime_memory',
               'debug-write-runtime-memory': 'write_runtime_memory'}
# Each lane needs its own receipt. A successful collection or an unexecuted
# declaration in the work plan is never a substitute for an observation.
RAM_RUNS = {'source-host': 'source-host', 'protected': 'protected-source-native',
            'host': 'runtime-memory-host', 'native': 'runtime-memory-native',
            'stable': 'runtime-memory-paired', 'layers': 'runtime-memory-paired',
            'stable-routes': 'runtime-memory-routes', 'layers-routes': 'runtime-memory-routes'}
# The initial review is deliberately narrow. Each of these six observations
# contributes a different part of the bind, read or write contract.
REQUIRED_NODES = {
    'runtime-memory-native': {
        'tests/test_qemu_runtime_memory_native.py::test_native_flat_le_ram_write_witness_consumption_and_cold_owner_restore',
        'tests/test_qemu_runtime_memory_native.py::test_native_paged_linear_refuses_while_explicit_physical_witness_remains_available',
    },
    'runtime-memory-paired': {
        'tests/test_qemu_runtime_memory_paired_native.py::test_paired_five_dice_physical_scorecard',
        'tests/test_qemu_runtime_memory_paired_native.py::test_paired_snake_linear_growth_and_reset',
        'tests/test_qemu_runtime_memory_paired_native.py::test_paired_authored_scratch_preimage_retirement_and_exit',
    },
    'runtime-memory-routes': {
        'tests/test_paired_runtime_memory_routes_native.py::test_paired_status_json_script_and_reopened_state',
    },
}
TEST_SUPPORT = {'tests/conftest.py', 'tests/support/dos_process_fixture.py',
                'tests/support/qemu_child_python.py', 'tests/test_qemu_game_cli_native.py',
                'tests/test_qemu_dos_workloads_native.py', 'tests/test_qemu_dosbox_parity_native.py'}


CONTROLS = 'macro-movement-proof'
CONTROL_METHODS = {'debug-macro': 'macro', 'debug-move': 'move', 'debug-proof-check': 'proof_check'}
CONTROL_RUNS = {
    'host': ['macro-host', 'movement-host', 'proof-host'],
    'direct': ['macro-native', 'movement-native'],
    'native-layers': ['movement-native'],
    'actions': ['application-actions-paired', 'application-interruptions-paired'],
    'layers': ['application-actions-paired', 'application-interruptions-paired'],
    'legacylayers': ['workflow-legacy'],
    'clock': ['clock-input-native'],
    'history': ['histories-native'],
}
CONTROL_ACTIONS = {
    'tests/test_qemu_macro_run_paired_native.py::test_paired_five_dice_timed_macro_and_saved_script',
    'tests/test_qemu_model_proof_paired_native.py::test_paired_paused_snake_tick_public_and_saved_model_checks',
    'tests/test_qemu_movement_game_native.py::test_paired_snake_steps_release_before_the_next_movement',
    'tests/test_qemu_macro_stop_paired_native.py::test_paired_macro_first_key_stop_and_cleanup',
    'tests/test_qemu_move_stop_paired_native.py::test_paired_script_move_preserves_first_irq_stop',
}
CONTROL_DIRECT = {
    'tests/test_qemu_macros_native.py::test_native_macro_public_input_wait_saved_script_and_cold_evidence',
    'tests/test_qemu_macros_native.py::test_native_macro_partial_input_stops_once_and_retains_native_receipt',
    'tests/test_qemu_movement_native.py::test_authored_hold_progress_release_and_two_tick_settle[qemu]',
    'tests/test_qemu_movement_native.py::test_authored_hold_progress_release_and_two_tick_settle[dosbox]',
    'tests/test_qemu_movement_native.py::test_native_first_irq_breakpoint_preserves_stop_without_release_or_resume',
    'tests/test_qemu_movement_native.py::test_native_caller_hold_remains_owned_after_movement_rejection',
    'tests/test_qemu_movement_native.py::test_guest_update_window_detects_obstacle_and_releases[qemu]',
    'tests/test_qemu_movement_native.py::test_guest_update_window_detects_obstacle_and_releases[dosbox]',
}
WORKSPACE = 'workspace-files'
WORKSPACE_METHODS = {'debug-workspace-' + name: 'workspace_' + name.replace('-', '_') for name in (
    'status', 'files', 'read', 'seal', 'edit', 'export', 'keep', 'save-output',
    'provenance-start', 'provenance-status', 'provenance-capture', 'provenance-stop',
    'keep-policy', 'keep-policy-enabled',
)}
WORKSPACE_RUNS = {
    'host': 'workspace-host', 'helper-host': 'workspace-helper-host',
    'native': 'workspace-native', 'history': 'workspace-history-native',
    'timeline': 'workspace-timeline-native', 'json': 'workspace-json-native',
    'handles': 'workspace-handles-reference',
    'stable': 'workspace-io-reference', 'layers': 'workspace-io-reference',
}
WORKSPACE_SUPPORT = {
    'tests/conftest.py', 'tests/support/dos_workspace_fixture.py',
    'tests/support/dos_workspace_slots.py', 'tests/support/dos_guest_receiver.py',
    'tests/support/dos_process_fixture.py', 'tests/support/qemu_child_python.py',
    'tests/test_qemu_game_cli_native.py', 'tests/test_qemu_dosbox_parity_native.py',
}
GROUPS = {RAM: RAM_METHODS, CONTROLS: CONTROL_METHODS, WORKSPACE: WORKSPACE_METHODS}


class StaleReview(ValueError):
    """The evidence describes another source tree, selection or installation."""


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _hash(value, length=64):
    return type(value) is str and re.fullmatch(r'[0-9a-f]{%d}' % length, value) is not None


def _check(ok, reason):
    if not ok:
        raise ValueError(reason)


def _current(ok, reason):
    if not ok:
        raise StaleReview(reason)


def contract(row):
    return digest({k: v for k, v in row.items() if k not in ('qualification', 'review_sha256')})


def selection(plan, group, sets):
    """Include inherited input requirements, even for unmodified argv."""
    profiles = {}

    def add(key, parents):
        _check(key not in parents, 'cyclic environment profile')
        profile = plan['environment_profiles'][key]
        profiles[key] = profile
        for parent in profile.get('extends', []):
            add(parent, parents | {key})

    tests = {name: plan['test_sets'][name] for name in sorted(set(sets))}
    for item in tests.values():
        add(item['environment_profile'], set())
    return digest(dict(tests=tests, profiles=profiles, requirements=group['minimum_acceptance'],
                       source_paths=group['source_paths']))


def _file(root, relative):
    path = root / relative
    _current(path.is_file() and path.resolve() == path, f'missing or redirected {relative}')
    return hashlib.sha256(path.read_bytes()).hexdigest()


def module_digest(modules, root=None):
    """Check flat package sources and the selected import, without importing it."""
    _check(type(modules) is dict and modules.keys() == ROOTS.keys(), 'incomplete package set')
    hashes = {}
    for name, names in modules.items():
        _check(type(names) is list and '__init__' in names and names == sorted(set(names))
               and all(type(n) is str and n.isidentifier() for n in names), 'invalid package members')
        if root is None:
            spec = find_spec(name)
            _current(spec and spec.origin and spec.submodule_search_locations, f'missing {name}')
            parent = Path(spec.origin).parent
            _current(parent.name == name and spec.origin == str(parent / '__init__.py')
                     and list(spec.submodule_search_locations) == [str(parent)], f'redirected {name}')
        else:
            parent = root / ROOTS[name] / name
        for part in names:
            module = name if part == '__init__' else name + '.' + part
            path = parent / (part + '.py')
            spec = PathFinder.find_spec(module, [str(parent.parent if part == '__init__' else parent)])
            _current(spec and spec.origin == str(path), f'shadowed {module}')
            if root is None and module in sys.modules:
                loaded = sys.modules[module]
                _current(getattr(loaded, '__file__', None) == str(path)
                         and getattr(getattr(loaded, '__spec__', None), 'origin', None) == str(path),
                         f'different loaded {module}')
            hashes[f'{name}/{path.name}'] = _file(parent, path.name)
    return digest(hashes)


def _pair_result(key, run, inputs):
    profile, _, routes = key.partition('-')
    _check(run['qemu'] == inputs['qemu'] and run['dosbox'] == inputs[profile]
           and _hash(run['observations_sha256']), f'different runtime or missing observations for {key}')
    apps = ('status',) if routes else ('status', 'dice', 'snake')
    _check(run['applications'] == {app: inputs[app] for app in apps}, f'different inputs for {key}')
    if routes:
        checkpoints = run['checkpoints']
        _check(checkpoints.keys() == {'qemu-dos', 'dosbox'} and all(map(_hash, checkpoints.values()))
               and len(set(checkpoints.values())) == 2 and _hash(run['server_imports_sha256'])
               and run['stale_writes_refused'] == 6 and run['direct_exit'] == run['restored_exit'] == 42,
               f'incomplete restore evidence for {key}')
    else:
        _check(run['scratch_exits'] == [42, 37] and run['dice_total'] == 37
               and run['snake_growth_reset'] is True, f'incomplete RAM observations for {key}')


def _run_result(key, name, run, tests):
    counts = run['files']
    _check(run['selection'] == name and type(run['passed']) is int and run['passed'] > 0
           and all(type(run[k]) is int and run[k] == 0 for k in ('failures', 'errors', 'skipped'))
           and all(_hash(run[k]) for k in ('junit_sha256', 'nodes_sha256', 'events_sha256', 'imports_sha256'))
           and type(counts) is dict and all(k in tests and type(n) is int and n > 0 for k, n in counts.items())
           and sum(counts.values()) == run['passed'], f'incomplete run {key}')
    if key.endswith('host') or (isinstance(name, list) and key in ('legacylayers', 'clock', 'history')):
        return
    nodes = run['nodes']
    _check(type(nodes) is list and len(nodes) == len(set(nodes)) == run['passed']
           and digest(nodes) == run['nodes_sha256']
           and all(n.partition('::')[2] for n in nodes)
           and Counter(n.partition('::')[0] for n in nodes) == counts, f'incomplete native nodes {key}')
    if isinstance(name, str) and name in REQUIRED_NODES:
        _check(set(nodes) == REQUIRED_NODES[name], f'changed RAM nodes for {key}')


def _proof(group, proof, rows):
    methods = GROUPS[group]
    if group == RAM:
        schema, scope, section = 'fdisbull-ram-review-1', 'ordinary-witnessed-ram', 'dos-process'
        required_runs = RAM_RUNS
    elif group == WORKSPACE:
        schema, scope, section = 'fdisbull-workspace-review-1', 'checkpointed-freedos-files', 'layers-hooks'
        required_runs = WORKSPACE_RUNS
    else:
        schema, scope, section = 'fdisbull-action-review-1', 'keyboard-controls-and-host-models', 'workflows'
        required_runs = CONTROL_RUNS
    _check(proof['format'] == schema and _hash(proof['source_commit'], 40)
           and _hash(proof['source_tree'], 40), 'invalid review identity')
    _check(proof['contracts'].keys() == methods.keys(), 'incomplete surface contracts')
    for name, operation in methods.items():
        row, item = rows[name], proof['contracts'][name]
        if group == WORKSPACE:
            _check(row['id'] == name and row['native_route'].startswith('QemuDOSWorkspaceMixin.' + operation),
                   f'changed native file method {name}')
        else:
            _check(row['operation'] == operation, f'changed operation for {name}')
        _check(row['slice'] == section
               and item['disposition'].strip() and item['row_sha256'] == contract(row),
               f'changed contract for {name}')
    review = proof['review']
    _check(review['decision'] == 'qualified' and review['scope'] == scope
           and review['independent'] is True and review['note'].strip() and proof['differences'].strip(),
           'missing review decision')
    runs = proof['runs']
    _check(runs.keys() == required_runs.keys(), 'missing reviewed run')
    _check(all(_hash(proof[k]) for k in ('modules_sha256', 'selection_sha256', 'packages_sha256',
                                          'artifacts_sha256')), 'missing review digest')
    _check(proof['wheels'].keys() == ROOTS.keys() and all(map(_hash, proof['wheels'].values())),
           'missing wheel identity')
    _check({'runtime_observations', 'qemu_runtime_memory', 'qemu_dos_process', 'debugger',
            '__main__', 'cli', 'debug_script'} <=
           set(proof['modules']['fdisbull']), 'missing reviewed implementation')
    tests = proof['test_hashes']
    support = WORKSPACE_SUPPORT if group == WORKSPACE else TEST_SUPPORT
    _check(support <= tests.keys() and all(
        re.fullmatch(r'tests/(?:support/)?[A-Za-z0-9_]+\.py', path) and _hash(value)
        for path, value in tests.items()), 'invalid test sources')
    required = {'qemu', 'firmware', 'boot', 'mcopy', 'qemu_img', 'nasm', 'freedos', 'stable', 'layers',
                'qemu_layers', 'layers_firmware', 'machine_qemu'}
    if group == WORKSPACE:
        required.update(('save_operations', 'provenance', 'save_stop'))
    else:
        required.update(('dice', 'snake', 'status' if group == RAM else 'attt'))
    inputs = proof['inputs']
    _check(required <= inputs.keys() and all(map(_hash, inputs.values())), 'missing runtime inputs')
    _check(inputs['stable'] != inputs['layers'], 'two distinct DOSBox-X profiles required')
    _check(len({r['junit_sha256'] for r in runs.values()}) == len(runs), 'reused run receipt')
    for key, name in required_runs.items():
        _run_result(key, name, runs[key], tests)
    if group == RAM:
        _ram_outcomes(runs, inputs)
    elif group == WORKSPACE:
        _workspace_outcomes(proof, runs, inputs)
    else:
        _control_outcomes(proof, runs, inputs)


def _ram_outcomes(runs, inputs):
    for profile in ('stable', 'layers'):
        for end in ('', '-routes'):
            key = profile + end
            _pair_result(key, runs[key], inputs)
    _check(runs['stable']['observations_sha256'] == runs['layers']['observations_sha256'],
           'different paired RAM observations')
    for end in ('', '-routes'):
        _check(runs['stable' + end]['nodes'] == runs['layers' + end]['nodes'],
               'different paired selections')


def _control_outcomes(proof, runs, inputs):
    _check({'legacy_keyboard_type', 'legacy_keyboard_press', 'legacy_mouse_click',
            'legacy_retrace', 'as', 'ld'} <= inputs.keys(), 'missing clock or build inputs')
    _check({'qemu_movement', 'movement', 'input_macros', 'qemu_macros', 'proofs', 'qemu_proofs'}
           <= set(proof['modules']['fdisbull']), 'missing control implementation')
    _check({'tests/support/observed_movement_fixture.py', 'tests/test_qemu_scene_act_native.py',
            'tests/test_qemu_movement_native.py', 'tests/test_qemu_dos_game_parity_native.py'}
           <= proof['test_hashes'].keys(), 'missing control test fixture')
    _check(set(runs['direct']['nodes']) == CONTROL_DIRECT
           and set(runs['native-layers']['nodes']) == {n for n in CONTROL_DIRECT if n.endswith('[dosbox]')},
           'missing movement or macro boundary')
    for key in ('legacylayers', 'native-layers', 'direct', 'host'):
        reference = 'layers' if key.endswith('layers') else 'stable'
        _check(runs[key]['dosbox'] == inputs[reference], f'different reference for {key}')
    for key, profile in (('actions', 'stable'), ('layers', 'layers')):
        run = runs[key]
        _check(set(run['nodes']) == CONTROL_ACTIONS and run['dosbox'] == inputs[profile]
               and run['qemu'] == inputs['qemu'] and _hash(run['observations_sha256'])
               and run['applications'] == {n: inputs[n] for n in ('dice', 'snake', 'attt')},
               f'different paired control profile for {key}')
        _check(run['short_run_refused'] is True and run['score'] == 37
               and run['ticks'] == [0, 1, 2] and run['keys'] == [0, 1, 2]
               and run['draws'] == [1, 2, 3] and run['irq_runs'] == 1
               and run['cleanup_guest_ms'] == 0 and run['macro_input_count'] == 1
               and run['macro_suffix_skipped'] is True, f'missing guest evidence for {key}')
        _check(run['model_results'] == ['equivalent_under_assumptions', 'counterexample']
               and run['solver'].startswith('Z3 ') and run['solver'] == runs['actions']['solver'],
               f'missing host model evidence for {key}')
    _check(runs['actions']['observations_sha256'] == runs['layers']['observations_sha256'],
           'different paired control outcomes')
    attempt = proof.get('separate_legacy_attempt')
    if attempt is not None:
        _check(attempt['reference'] == 'stable' and attempt['failed'] == 1
               and _hash(attempt['junit_sha256']) and attempt['reason'].strip()
               and attempt['junit_sha256'] not in {r['junit_sha256'] for r in runs.values()},
               'invalid supplemental reference attempt')


def _workspace_outcomes(proof, runs, inputs):
    """Bind the private FAT profile to guest-visible behavior and its host journal."""
    _check({'qemu_workspace', 'qemu_workspace_output', 'qemu_dos_history', 'qemu_dos_provenance',
            'qemu_save_stop', 'dos_save_operations', 'dos_keep_policy', 'dos_file_layers',
            'dos_workspace_guest', 'dos_workspace_fat', 'qemu_experiments'} <= set(proof['modules']['fdisbull']),
           'incomplete workspace implementation')
    _check(all(inputs[k] == inputs['qemu'] for k in ('qemu_layers', 'save_stop', 'save_operations', 'provenance'))
           and inputs['layers_firmware'] == inputs['firmware'], 'different workspace producer')
    for key in ('native', 'history', 'timeline', 'json'):
        _check(runs[key]['qemu'] == inputs['qemu'], f'different QEMU for {key}')
    for key in ('handles', 'stable', 'layers'):
        _check(runs[key]['dosbox'] == inputs['stable' if key == 'stable' else 'layers'],
               f'different DOSBox-X for {key}')
    for key, servers in (('json', 3), ('history', 2)):
        _check(runs[key]['servers'] == servers and _hash(runs[key]['server_imports_sha256']),
               f'incomplete command servers for {key}')
    _check(runs['stable']['nodes'] == runs['layers']['nodes'] and len(runs['stable']['nodes']) == 6,
           'different reference cases')
    _check({n.partition('::')[2] for n in runs['json']['nodes']} == {
        'test_public_workspace_json_seal_edit_keep_and_export',
        'test_json_witnessed_save_publishes_only_authorized_revision[proof]',
        'test_json_witnessed_save_publishes_only_authorized_revision[policy]'}, 'missing public file route')
    native = {n.partition('::')[2] for n in runs['native']['nodes']}
    _check({'test_workspace_dirty_handle_and_findnext_cursor_restore',
            'test_attested_output_refuses_dirty_open_handle_without_closing_owner',
            'test_unarmed_script_loading_armed_checkpoint_suppresses_keep_until_public_run',
            'test_comparative_trial_does_not_publish_automatic_keeps',
            'test_keep_journal_failure_after_export_closes_without_replay',
            'test_temp_replaces_eligible_prior_file_by_delete_and_rename',
            'test_freecom_config_copy_and_reopen[qemu-dos]',
            'test_real_disk_full_write_taints_and_never_automatically_keeps[short-write]',
            'test_real_disk_full_write_taints_and_never_automatically_keeps[full-disk]'} <= native,
           'missing workspace failure or recovery case')
    history = {n.partition('::')[2] for n in runs['history']['nodes']}
    _check('test_rewind_scripted_save_keeps_only_on_explicit_root_run' in history
           and all(f'{name}[{image}]' in history for image in ('com', 'mz') for name in (
               'test_cold_workspace_history_keeps_open_file_and_search_per_branch',
               'test_cold_aliased_handles_and_failed_candidate', 'test_reopen_file_experiment_on_staged_generation',
               'test_cold_two_directory_searches_and_relative_reopen')), 'missing file-aware history')
    _check(len(runs['timeline']['nodes']) == 4 and len(runs['handles']['nodes']) == 4,
           'incomplete file controls')

    paired = proof['paired']
    _check(paired.keys() == {'search-com', 'search-mz', 'cycles-com', 'cycles-mz', 'replace-com', 'freecom'}
           and all(_hash(case['program_sha256']) for case in paired.values())
           and len({case['program_sha256'] for case in paired.values()}) == 6
           and all(runs[key]['comparisons_sha256'] == digest(paired)
                   for key in ('native', 'history', 'stable', 'layers')), 'inconsistent paired file observations')
    for image in ('com', 'mz'):
        result = paired['search-' + image]
        _check(result['exhausted_searches'] == '2' and result['active_right_dta'] == result['right_cwd'] == '1'
               and result['guest_exit'] == '42' and _hash(result['inputs_sha256'])
               and result['guest_readback_sha256'] == hashlib.sha256(b'LARB').hexdigest(),
               f'different search continuation for {image}')
    for variant in ('cycles-com', 'cycles-mz', 'replace-com'):
        result = paired[variant]
        value = b'NEW' if variant == 'replace-com' else b'AX!'
        _check(f'test_current_drive_save_reopens_and_replays[{variant}]' in native
               and result['guest_status'] == '48879' and result['guest_exit'] == '42'
               and result['final_save_sha256'] == hashlib.sha256(value).hexdigest()
               and (variant == 'replace-com' or result['first_save_sha256'] == hashlib.sha256(b'AXZ').hexdigest()),
               f'incomplete save observation for {variant}')
    shell = paired['freecom']
    _check(_hash(shell['shell_sha256']) and _hash(shell['fixture_sha256']) and shell['exit_code'] == '42'
           and shell['fixture_sha256'] == shell['saved_sha256'] == shell['reloaded_sha256'],
           'different FreeCOM configuration after restore')
    controls = proof['handle_controls']
    _check(controls.keys() == {'baseline-com', 'baseline-mz', 'layer-com', 'layer-mz'}
           and runs['history']['readbacks_sha256'] == runs['handles']['readbacks_sha256'] == digest(controls),
           'different independent handle controls')
    for image in ('com', 'mz'):
        plain, layer = controls['baseline-' + image], controls['layer-' + image]
        _check(_hash(plain['program_sha256']) and plain['program_sha256'] == layer['program_sha256']
               and plain['guest_readback'] == b'd3L>adefRA!3'.hex()
               and layer['guest_readback'] == b'd3L>bdefRB!3'.hex()
               and all(_hash(plain[k]) and _hash(layer[k]) and plain[k] != layer[k]
                       for k in ('left_sha256', 'right_sha256')), 'missing handle-dependent readback')

    effects = proof['publication']
    one, two, undo = effects['first'], effects['second'], effects['rewind']
    _check(all(runs[key]['publication_sha256'] == digest(effects) for key in ('json', 'native', 'history'))
           and _hash(one['source_sha256']) and one['source_sha256'] == two['source_sha256'] == undo['source_sha256'],
           'different witnessed application or policy evidence')
    for result, route, count, value in ((one, 'proof', '11', b'AXZ'), (two, 'policy', '17', b'AX!')):
        _check(result['qemu_sha256'] == inputs['qemu'] and result['late_arm_refused'] == '1'
               and result['save_route'] == route and result['save_events'] == count
               and result['kept_sha256'] == hashlib.sha256(value).hexdigest() and result['guest_exit_code'] == '42',
               f'incomplete publication evidence for {route}')
    trial = effects['trial']
    _check(undo['history_nodes'] == '2' and undo['reservations_before_public_run'] == '0'
           and undo['completed_keeps'] == '1' and undo['host_file_unchanged_after_rewinds'] == 'True'
           and undo['kept_sha256'] == one['kept_sha256'] == trial['explicit_kept_sha256']
           and trial['baseline_status'] == trial['layer_status'] == 'efbe'
           and effects['server']['paged_file_reads'] == '1' and effects['server']['durable_exports'] == '3'
           and all(_hash(effects['server'][k]) for k in ('source_sha256', 'guest_output_sha256', 'staged_output_sha256')),
           'unconfirmed script, trial, history or explicit file outcome')


def _source(plan, group, root, proof):
    name = group['id']
    methods = GROUPS[name]
    runs = {RAM: RAM_RUNS, WORKSPACE: WORKSPACE_RUNS, CONTROLS: CONTROL_RUNS}[name]
    selections = {key: [value] if isinstance(value, str) else value for key, value in runs.items()}
    sets = {item for values in selections.values() for item in values}
    _check(set(group['surface_ids']) == methods.keys()
           and len(group['surface_ids']) == len(methods), 'wrong owner group')
    _check(sets <= set(group['existing_test_sets']), 'missing reviewed test set')
    _current(selection(plan, group, sets) == proof['selection_sha256'], 'changed selection or profile')
    for key, tests in selections.items():
        selected = {arg.partition('::')[0] for test in tests for arg in plan['test_sets'][test]['argv']
                    if arg.startswith('tests/')}
        _check(selected == proof['runs'][key]['files'].keys(), f'different selected sources {key}')
    for path, pin in proof['test_hashes'].items():
        _current(_file(root, path) == pin, f'changed {path}')


def check_surfaces(inventory, *, root=None, plan=None):
    """Return explicitly covered IDs only. Any inconsistent set stays open."""
    rows = [r for key in ('public_methods', 'rpc_methods', 'extra_surfaces') for r in inventory[key]]
    named = {row.get('method', row.get('id')): row for row in rows}
    claimed = {k for k, row in named.items() if row.get('qualification') == 'qualified'}
    errors, stale, verified = [], {}, set()
    reviews = inventory.get('surface_reviews', {})
    groups = {} if plan is None else {g['id']: g for g in plan['work_groups']}
    if len(rows) != len(named):
        return verified, ['duplicate surface identifier'], stale
    if type(reviews) is not dict:
        return verified, ['invalid surface review table'], stale
    known = {name for methods in GROUPS.values() for name in methods}
    if reviews.keys() - GROUPS.keys() or claimed - known:
        errors.append('unknown or missing surface review')
    if plan is not None:
        declared = {k for k, g in groups.items() if g.get('qualification') == 'qualified'}
        if declared != reviews.keys():
            errors.append('surface review differs between inventory and plan')
        if plan.get('policy', {}).get('qualified_surfaces_added', len(claimed)) != len(claimed):
            errors.append('surface review count differs from inventory')
    public = {row.get('method') for row in inventory['public_methods']}
    extras = {row.get('id') for row in inventory['extra_surfaces']}
    for group, methods in GROUPS.items():
        if group not in reviews and not claimed.intersection(methods):
            continue
        try:
            if group == WORKSPACE:
                _check(methods.keys() <= extras, 'workspace reviews require native-only file rows')
            else:
                _check(methods.keys() <= public, 'reviewed operations must be public methods')
            proof = reviews[group]
            pin = digest(proof)
            _check(claimed >= methods.keys() and all(
                named[n].get('review_sha256') == pin for n in methods), 'surface review mismatch')
            _proof(group, proof, named)
            if plan is not None:
                owner = groups[group]
                _check(owner.get('qualification') == 'qualified' and owner.get('review_sha256') == pin,
                       'work plan review mismatch')
                _source(plan, owner, root, proof)
            _current(module_digest(proof['modules'], root) == proof['modules_sha256'],
                     'changed implementation')
            verified.update(methods)
        except StaleReview as error:
            stale[group] = str(error)
        except (AttributeError, ImportError, KeyError, OSError, TypeError, ValueError) as error:
            errors.append(f'{group}: invalid review ({error})')
    return verified, errors, stale
