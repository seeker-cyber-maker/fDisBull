"""The live gate must reject drift even after a successful local qualification."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from fdisbull import dos_campaign_reviews as campaigns
from fdisbull import dos_candidate_review as candidate
from fdisbull import dos_migration as migration
from fdisbull import dos_surface_reviews as api
from scripts.audit_dos_qemu_coverage import PLAN, ROOT, audit
from support.dos_candidate import candidate_packages  # noqa: F401


def assert_closed(report):
    assert report['status'] == 'in_progress'
    assert not report['default_switch_gate']['eligible']
    assert report['default_switch_gate']['unqualified_surfaces'] > 0
    assert not report['default_candidate']['release_authorized']
    assert not report['dosbox_removal_permitted']
    assert not report['automatic_runtime_fallback']
    assert report['retained_fallback_backends'] == ['dosbox', 'dosbox-qemu']


def test_signed_drift_is_observable_in_a_filtered_result(candidate_review):
    live = migration.migration_status(surface='execution.step', details=True)
    assert live['status'] == 'qualified' and live['default_switch_gate']['eligible']
    assert live['reviewed_default_backend'] == live['default_backend'] == 'qemu-dos'
    assert live['runtime_validation'] == 'not_run'
    timing = live['campaign_reviews'][campaigns.COLD]['timing']
    assert (timing['ordinary']['final_ns'], timing['ordinary']['final_instructions']) == (-944512, -7379)
    assert not timing['ordinary']['exact_700ms']
    assert timing['ordinary']['arrival_bios_difference'] == 0
    assert [timing[key]['shared'] for key in ('ordinary', 'leveltime', 'sync_clock', 'sync_tick')] == [23, 17, 23, 18]
    for cut in ('leveltime', 'sync_tick', 'sync_clock'):
        item = timing[cut]
        assert item['exact_700ms'] and item['peak_ns'] == item['peak_instructions'] == 0
    step, = live['rpc_methods']
    assert step['review_sha256'] == candidate_review['groups'][api.CORE]['evidence']
    assert step['qualification'] == 'qualified' and step['current_status'] == 'partial'
    assert live['default_candidate']['previous_default_backend'] == 'dosbox'
    assert live['default_candidate']['reviewed_source'] == candidate_review['source']
    timing['ordinary']['final_ns'] = 0
    assert migration.migration_status()['campaign_reviews'][campaigns.COLD]['timing']['ordinary']['final_ns'] < 0


@pytest.mark.parametrize('damage', ['changed', 'link', 'missing'])
@pytest.mark.parametrize('filename', ['dos-default-review.json', 'dos-default-sources.json'])
def test_pins_checked_on_every_request(tmp_path, monkeypatch, damage, filename, candidate_review):
    package = Path(candidate.__file__).parent
    raw = (package / 'data' / filename).read_bytes()
    folder = tmp_path.resolve() / 'data'
    folder.mkdir()
    target = folder / filename
    target.write_bytes(raw)
    original = candidate._pinned

    def read(package, name, pin):
        return original(folder.parent if name == filename else package, name, pin)

    monkeypatch.setattr(candidate, '_pinned', read)
    assert migration.migration_status()['default_switch_gate']['eligible']
    if damage == 'changed':
        target.write_bytes(raw + b' ')
    elif damage == 'link':
        target.unlink()
        target.symlink_to(package / 'data' / filename)
    else:
        target.unlink()
    bad = migration.migration_status(surface='debug-step')
    assert_closed(bad)
    assert bad['default_switch_gate']['unqualified_campaigns'] == list(api.REQUIRED_CAMPAIGNS)
    assert bad['default_switch_gate']['unqualified_surfaces'] == 145
    assert filename in bad['surface_reviews']['errors'][0]
    assert not bad['surface_reviews']['current'] and not bad['surface_reviews']['scopes']
    assert bad['public_methods'][0]['qualification'] == 'unqualified'


@pytest.mark.parametrize('damage', [
    'claimed', 'held', 'wrong_owner', 'unsupported', 'substituted_profile',
    'no_standalone', 'wrong_timing', 'different_contract', 'missing_dependency',
])
def test_labels_cannot_replace_the_original_decision_binding(candidate_review, damage):
    # Exercise inner checks after the immutable file identity check.
    report = deepcopy(candidate_review)
    action = report['groups'][api.CORE]
    step = report['operations']['execution.step']
    if damage == 'claimed':
        action['independent'] = False
    elif damage == 'held':
        action['holds'] = ['needs a different source']
    elif damage == 'wrong_owner':
        step['group'] = api.RAM
    elif damage == 'unsupported':
        step['asserted_cases'] = 0
    elif damage == 'substituted_profile':
        report['profiles']['doom-sync-pio-native']['direct']['id'] = 'other'
    elif damage == 'no_standalone':
        report['support']['standalone']['independent'] = False
    elif damage == 'wrong_timing':
        report['measurements']['candidate_game_restores']['ordinary']['final_ns'] *= -1
    elif damage == 'different_contract':
        step['contract'] = '0' * 64
    else:
        action['requires'].pop()
    index = candidate._pinned(Path(candidate.__file__).parent, 'dos-default-sources.json', candidate.SOURCES_SHA256)
    with pytest.raises(ValueError):
        candidate._verify_decisions(api, campaigns, migration._inventory(), report, index, None)


def test_dependencies_reopen_without_dropping_unrelated_checks(monkeypatch, candidate_review):
    # The stopped panel is a direct input of the display scope only. The
    # fallback rehearsal and then the hardware group both depend on it.
    read = api._file

    def drift(root, path):
        return '0' * 64 if path == 'native_runtime/qemu-spectator.m' else read(root, path)

    monkeypatch.setattr(api, '_file', drift)
    live = migration.migration_status(surface='native-display-window')
    assert_closed(live)
    gate = live['default_switch_gate']
    assert gate['unqualified_surfaces'] == 2
    assert gate['unqualified_campaigns'] == [api.FALLBACK]
    assert live['campaign_reviews'][api.FALLBACK]['implementation_matches'] is False
    assert set(live['surface_reviews']['scopes']) == api.GROUPS.keys() - {api.DISPLAY, api.HARDWARE}
    assert live['extra_surfaces'][0]['qualification'] == 'unqualified'
    assert 'review_sha256' not in live['extra_surfaces'][0]


def test_source_audit_tracks_additional_inputs_without_importing_them(monkeypatch):
    import scripts.audit_dos_qemu_coverage as audit_module

    original = audit_module._review_validator
    validator = original()
    read = validator._file
    changed = 'tests/test_qemu_spectator_native.py'
    monkeypatch.setattr(validator, '_file', lambda root, path: '0' * 64 if path == changed else read(root, path))
    monkeypatch.setattr(audit_module, '_review_validator',
                        lambda module='dos_surface_reviews': validator if module == 'dos_surface_reviews'
                        else original(module))
    plain = audit()
    assert plain['stale_reviews'][api.DISPLAY].endswith(changed)
    assert not plain['errors'] and plain['open_surfaces'] == 2
    assert plain['open_campaigns'] == [api.FALLBACK]
    strict = audit(require_current_reviews=True)
    assert strict['errors'] and strict['stale_reviews'] == plain['stale_reviews']


def test_neither_a_changed_plan_nor_missing_player_can_pass(monkeypatch, candidate_review):
    plan = json.loads((ROOT / PLAN).read_bytes())
    plan['test_sets']['counted-step-owned']['argv'].remove('--maxfail=1')
    proof = candidate.evaluate(api, campaigns, migration._inventory(), root=ROOT, plan=plan)
    assert not proof['verified'] and proof['errors']
    find = api.find_spec
    monkeypatch.setattr(api, 'find_spec', lambda name: None if name == 'fdisbull_player' else find(name))
    report = migration.migration_status()
    assert_closed(report)
    assert report['default_switch_gate']['unqualified_surfaces'] == 145
    assert set(report['default_switch_gate']['unqualified_campaigns']) == set(api.REQUIRED_CAMPAIGNS)


def test_source_review_binds_all_three_distributions_and_retains_original_hashes(candidate_review):
    index = candidate._pinned(Path(candidate.__file__).parent, 'dos-default-sources.json', candidate.SOURCES_SHA256)
    assert index['source'] == candidate_review['source'] and index['tree'] == candidate_review['tree']
    assert set(index['selections']) == set(api.GROUPS) | set(api.REQUIRED_CAMPAIGNS)
    assert index['integration'].keys() <= index['files'].keys()
    for group, labels in index['selections'].items():
        assert labels and set(labels) <= candidate_review['profiles'].keys()
        for pkg, prefix in api.ROOTS.items():
            _, owners = index['files'][f'{prefix}/{pkg}/__init__.py']
            assert group in index['scopes'][owners]
    for path, pin in index['integration'].items():
        previous, _ = index['files'][path]
        assert api._file(ROOT, path) == pin and pin != previous
    for path in ('src/fdisbull/debugger.py', 'src/fdisbull/dos_default.py', 'src/fdisbull/qemu_dos_process.py'):
        assert path not in index['integration'] and api._file(ROOT, path) == index['files'][path][0]


@pytest.mark.parametrize(('package', 'filename'), [
    ('fdisbull', 'dos_session.py'), ('fdisbull_player', '__main__.py'),
])
def test_live_gate_checks_default_session_and_player_entry(monkeypatch, candidate_review, package, filename):
    read = api._file

    def drift(root, path):
        return '0' * 64 if (root.name, path) == (package, filename) else read(root, path)

    monkeypatch.setattr(api, '_file', drift)
    report = migration.migration_status()
    assert_closed(report)
    assert report['surface_reviews']['stale'][api.FALLBACK] == 'changed implementation or package origin'


@pytest.mark.parametrize('filename', ['test_dos_default.py', 'test_dos_default_candidate_native.py'])
def test_source_review_checks_default_launch_witnesses(monkeypatch, filename):
    read = api._file
    changed = 'tests/' + filename
    monkeypatch.setattr(api, '_file', lambda root, path: '0' * 64 if path == changed else read(root, path))
    proof = candidate.evaluate(api, campaigns, migration._inventory(), root=ROOT,
                               plan=json.loads((ROOT / PLAN).read_bytes()))
    assert proof['stale'][api.CORE].endswith(changed)
    assert 'execution.step' not in proof['verified']
    assert not proof['campaigns'][api.FALLBACK]['implementation_matches']


def test_changed_reader_bytes_and_import_origin_close_gate(tmp_path, monkeypatch, candidate_review):
    package = Path(candidate.__file__).parent
    index = candidate._pinned(package, 'dos-default-sources.json', candidate.SOURCES_SHA256)
    path = tmp_path.resolve() / 'dos_candidate_review.py'
    path.write_bytes((package / path.name).read_bytes() + b'\n# modified\n')
    with pytest.raises(api.StaleReview, match='changed candidate reader'):
        candidate._reader_identity(api, path.parent, index)
    monkeypatch.setattr(candidate.__spec__, 'origin', str(path))
    report = migration.migration_status()
    assert_closed(report)
    assert report['default_switch_gate']['unqualified_surfaces'] == 145


def test_missing_registry_at_import_still_reports_all_decisions(monkeypatch, candidate_review):
    expected = set(api.GROUPS)
    for name in api.PROFILE_METHODS:
        monkeypatch.delitem(api.GROUPS, name)
    report = migration.migration_status()
    assert_closed(report)
    assert len(expected) == 18
    assert set(report['surface_reviews']['stale']) == expected | set(api.REQUIRED_CAMPAIGNS)
    assert report['default_switch_gate']['unqualified_surfaces'] == 145
    assert report['default_switch_gate']['unqualified_campaigns'] == list(api.REQUIRED_CAMPAIGNS)
