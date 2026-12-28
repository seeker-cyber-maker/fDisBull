"""Coverage references are independent of runtime and qualification."""
import json

import pytest

from scripts.audit_dos_qemu_coverage import DECISION, PLAN, ROOT, audit


def test_disagreement_about_campaign_qualification_is_not_a_pass(sample, tmp_path):
    sample('-q', 'tests/test_one.py')
    inventory = json.loads((tmp_path/'inventory.json').read_text())
    plan = json.loads((tmp_path/PLAN).read_text())
    campaign = dict(id='windows-shared-core-regression', qualification='qualified')
    inventory['required_campaigns'] = [campaign]
    plan['required_campaigns'] = [dict(campaign, qualification='unqualified', existing_test_sets=[])]
    (tmp_path/'inventory.json').write_text(json.dumps(inventory))
    (tmp_path/PLAN).write_text(json.dumps(plan))
    report = audit(tmp_path)
    assert any('campaign qualification' in e for e in report['errors'])
    assert campaign['id'] in report['open_campaigns']
    plan['required_campaigns'][0]['qualification'] = 'qualified'
    (tmp_path/PLAN).write_text(json.dumps(plan))
    report = audit(tmp_path)
    assert any('Windows review' in e for e in report['errors'])
    assert campaign['id'] in report['open_campaigns']


def test_matching_fallback_labels_without_local_receipts_remain_open(sample, tmp_path):
    sample('-q', 'tests/test_one.py')
    inventory = json.loads((tmp_path / 'inventory.json').read_text())
    plan = json.loads((tmp_path / PLAN).read_text())
    name = 'dosbox-fallback-rehearsal'
    campaign = dict(id=name, qualification='qualified', review={'passed': 1386})
    inventory['required_campaigns'] = [campaign]
    plan['required_campaigns'] = [dict(campaign, existing_test_sets=[])]
    (tmp_path / 'inventory.json').write_text(json.dumps(inventory))
    (tmp_path / PLAN).write_text(json.dumps(plan))
    result = audit(tmp_path)
    assert name in result['open_campaigns']
    assert any('invalid local fallback review' in e for e in result['errors'])


def test_omitting_a_campaign_from_both_product_ledgers_cannot_hide_it(sample, tmp_path):
    sample('-q', 'tests/test_one.py')
    inventory = json.loads((tmp_path / 'inventory.json').read_text())
    inventory['format'] = 'fdisbull-dosbox-qemu-migration-inventory-1'
    (tmp_path / 'inventory.json').write_text(json.dumps(inventory))
    report = audit(tmp_path)
    assert any('campaign inventory' in e for e in report['errors'])
    assert 'desqview-task-switching' in report['open_campaigns']
    assert len(report['open_campaigns']) == 7


def test_matching_labels_cannot_qualify_a_campaign_without_a_validator(sample, tmp_path):
    sample('-q', 'tests/test_one.py')
    inventory = json.loads((tmp_path / 'inventory.json').read_text())
    plan = json.loads((tmp_path / PLAN).read_text())
    name = 'unknown-review-format'
    campaign = dict(id=name, qualification='qualified', review={'passed': 99, 'independent': True})
    inventory['required_campaigns'] = [campaign]
    plan['required_campaigns'] = [dict(campaign, existing_test_sets=[])]
    (tmp_path / 'inventory.json').write_text(json.dumps(inventory))
    (tmp_path / PLAN).write_text(json.dumps(plan))
    report = audit(tmp_path)
    assert name in report['open_campaigns']
    assert any('no campaign review validator' in e for e in report['errors'])


def test_changed_windows_sources_reopen_without_invalidating_the_plan(sample, tmp_path):
    from scripts.audit_dos_qemu_coverage import _digest

    sample('-q', 'tests/test_one.py')
    inventory = json.loads((tmp_path/'inventory.json').read_text())
    plan = json.loads((tmp_path/PLAN).read_text())
    name = 'windows-shared-core-regression'
    keys = ['windows-pe32', 'windows-win16']
    source = json.loads((ROOT / PLAN).read_text())
    record = next(r for r in source['required_campaigns'] if r['id'] == name)
    pinned = json.loads((ROOT / source['inventory']).read_text())
    campaign = next(r for r in pinned['required_campaigns'] if r['id'] == name)
    # In the synthetic tree, start with the last qualified pair even if
    # the real installation has since reopened this campaign.
    if campaign['qualification'] == 'unqualified':
        record = dict(record, qualification='qualified', review=record['previous_review'])
        campaign = dict(campaign, qualification='qualified', review=campaign['previous_review'])
    plan['required_campaigns'] = [dict(record, groups=['group'])]
    inventory['required_campaigns'] = [campaign]
    for key in keys:
        profile = source['test_sets'][key]
        plan['test_sets'][key] = profile
        env = profile['environment_profile']
        plan['environment_profiles'][env] = source['environment_profiles'][env]
        for test in profile['argv'][4:]:
            (tmp_path/test).write_text('def test_a(): pass')
    (tmp_path/'tests/conftest.py').write_text('')
    (tmp_path/PLAN).write_text(json.dumps(plan))
    def save():
        (tmp_path/'inventory.json').write_text(json.dumps(inventory))
    save()
    report = audit(tmp_path)
    assert report['errors'] == []
    assert list(report['stale_reviews']) == report['open_campaigns'] == [name]
    strict = audit(tmp_path, require_current_reviews=True)
    assert strict['stale_reviews'] == report['stale_reviews']
    assert any('stale' in e for e in strict['errors'])
    campaign['review']['evidence_sha256'] = _digest('mismatch')
    save()
    report = audit(tmp_path)
    assert report['stale_reviews'] == {}
    assert any('ledger and evidence disagree' in e for e in report['errors'])


def test_matching_vendor_labels_cannot_replace_a_reviewed_installation(sample, tmp_path):
    sample('tests/test_one.py')
    inventory = json.loads((tmp_path / 'inventory.json').read_text())
    plan = json.loads((tmp_path / PLAN).read_text())
    name = 'desqview-task-switching'
    item = dict(id=name, qualification='qualified', review={'independent': True, 'passed': 99})
    inventory['required_campaigns'] = [item]
    plan['required_campaigns'] = [dict(item, existing_test_sets=[])]
    (tmp_path / 'inventory.json').write_text(json.dumps(inventory))
    (tmp_path / PLAN).write_text(json.dumps(plan))
    report = audit(tmp_path)
    assert name in report['open_campaigns']
    assert any('invalid vendor review' in message for message in report['errors'])


def test_retired_doom_comparisons_have_native_sunset_selections():
    plan = json.loads((ROOT / PLAN).read_text())
    doom = audit()['doom_sets']
    for name in ('doom-gameplay-paired', 'doom-leveltime-paired', 'protected-doom-code-paired'):
        # Keep the historical selector and make accidental execution visible.
        assert 'QEMU half only' in doom[name]['scope']
        assert doom[name]['referenced_by'] == []
    native = plan['test_sets']['protected-doom-code-native']
    profile = plan['environment_profiles'][native['environment_profile']]
    assert profile['require'] == {'FDISBULL_REQUIRE_DOOM_QEMU_ONLY': '1'}
    assert not profile.get('extends') and 'FDISBULL_DOSBOX' not in profile['inputs']
    path = 'tests/test_doom_qemu_only_native.py'
    assert native['argv'] == ['python', '-m', 'pytest', '-q',
                              path + '::test_native_original_doom_protected_capture_after_cold_restore']
    assert doom['protected-doom-code-native']['referenced_by'] == ['layers-and-controls']
    assert 'real-game-comparison' in doom['doom-qemu-only']['referenced_by']
    assert plan['test_sets']['doom-qemu-only']['argv'] == ['python', '-m', 'pytest', '-q', path]


def test_current_plan_is_resolvable_and_keeps_matrix():
    plan = json.loads((ROOT / PLAN).read_text())
    report = audit()
    assert report['errors'] == []
    assert report['test_sets'] == len(plan['test_sets'])
    assert report['witnesses_without_direct_selection'] == {}
    assert report['surfaces'] == plan['coverage']['total']
    controller = plan['test_sets']['counted-step-owned']
    assert '--maxfail=1' in controller['argv']
    profile = plan['environment_profiles'][controller['environment_profile']]
    assert profile['require']['FDISBULL_REQUIRE_QEMU_STEP_COUNT'] == '1'
    assert (ROOT / profile['controller_contract']).is_file()
    assert report['restricted_sets']['trace-host']['deselected_prefixes'] == [
        'tests/test_qemu_dos_trace_contract.py::test_native_']
    assert 'tests/test_qemu_dos_trace_contract.py' not in report['witnesses_only_restricted']
    doom = report['doom_sets']
    assert all('QEMU half only' in doom[name]['scope'] for name in (
        'doom-gameplay-paired', 'doom-bda-window-sweep-native', 'doom-paired-exit-audio-native'))
    assert 'review separately' in doom['doom-save-cross-engine-native']['scope']
    for name in ('doom-inputs-host', 'doom-qemu-only', 'doom-dosbox-quit-capture-native'):
        assert 'no paired exemption' in doom[name]['scope']


def test_candidate_does_not_inherit_the_baseline_source_decisions():
    plan = json.loads((ROOT / PLAN).read_text())
    inventory = json.loads((ROOT / plan['inventory']).read_text())
    assert plan['policy']['default_backend'] == inventory['default_backend'] == 'dosbox'
    groups = {row['id'] for row in plan['work_groups'] if row['qualification'] == 'qualified'}
    campaigns = {row['id'] for row in plan['required_campaigns'] if row['qualification'] == 'qualified'}
    assert len(groups) == 18 and len(campaigns) == 7

    # Every reviewed group includes the dispatcher changed by the candidate.
    # A structurally valid plan must still fail the current-evidence check.
    strict = audit(require_current_reviews=True)
    assert strict['open_surfaces'] == strict['surfaces'] == 145
    assert strict['open_campaigns'] == sorted(campaigns)
    assert set(strict['stale_reviews']) == groups | campaigns
    assert sorted(strict['errors']) == sorted(
        f'{name}: stale review ({reason})' for name, reason in strict['stale_reviews'].items())


@pytest.fixture
def sample(tmp_path):
    def write(path, text):
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)

    write(DECISION, 'test')
    write('tests/test_one.py', 'raise AssertionError("never import")\ndef test_a(): pass\n')
    write('tests/test_extra.py', 'def test_b(): pass\n')
    write('inventory.json', json.dumps(dict(
        rpc_methods=[], public_methods=[dict(method='a', qualification='unqualified')],
        extra_surfaces=[dict(id='b', tests=['tests/test_extra.py'])], required_campaigns=[],
        slices=[dict(id='core', witness_tests=['tests/test_one.py'])])))

    def run(*args):
        write(PLAN, json.dumps(dict(
            inventory='inventory.json', evidence_added_by_this_reconciliation=[],
            work_groups=[dict(id='group', surface_ids=['a', 'b'], source_paths=[], existing_test_sets=['host'])],
            required_campaigns=[], supporting_work=[], environment_profiles={'host': {'inputs': []}},
            test_sets={'host': dict(environment_profile='host', argv=['python', '-m', 'pytest', *args])})))
        return audit(tmp_path)
    return run


@pytest.mark.parametrize('owner', ['work_groups', 'required_campaigns'])
@pytest.mark.parametrize('profile', ['direct', 'nested', 'flag'])
def test_audit_refuses_retired_paired_doom_gates_but_retains_history(sample, tmp_path, owner, profile):
    sample('tests/test_one.py')
    target = tmp_path / PLAN
    plan = json.loads(target.read_text())
    name = 'doom-hud-paired'
    plan['environment_profiles'].update({
        'dosbox': {'inputs': ['FDISBULL_DOSBOX']},
        'direct': {'extends': ['dosbox']},
        'nested': {'extends': ['direct']},
        'flag': {'inputs': []},
    })
    flags = ['--require-native'] if profile == 'flag' else []
    plan['test_sets'][name] = dict(environment_profile=profile, scope='paired HUD',
                                   argv=['python', '-m', 'pytest', *flags, 'tests/test_one.py'])
    target.write_text(json.dumps(plan))
    retired = audit(tmp_path)
    assert retired['errors'] == [] and retired['doom_sets'][name]['referenced_by'] == []
    if owner == 'required_campaigns':
        plan[owner].append(dict(id='game', existing_test_sets=[name]))
        inventory = tmp_path / 'inventory.json'
        source = json.loads(inventory.read_text())
        source['required_campaigns'].append(dict(id='game', qualification='unqualified'))
        inventory.write_text(json.dumps(source))
    else:
        plan[owner][0]['existing_test_sets'].append(name)
    target.write_text(json.dumps(plan))
    report = audit(tmp_path)
    assert any(name in message and 'retired paired Doom' in message for message in report['errors'])


@pytest.mark.parametrize(('name', 'scope', 'expected'), [
    ('doom-reference-native', 'unpaired HUD', 'no paired exemption'),
    ('doom-crossload-paired', 'paired save', 'review separately'),
    ('doom-save-cross-engine-native', 'paired save', 'review separately'),
])
def test_audit_preserves_unpaired_reference_and_cross_engine_reviews(sample, tmp_path, name, scope, expected):
    sample('tests/test_one.py')
    target = tmp_path / PLAN
    plan = json.loads(target.read_text())
    plan['environment_profiles']['reference'] = {'inputs': ['FDISBULL_DOSBOX']}
    plan['test_sets'][name] = dict(environment_profile='reference', scope=scope,
                                   argv=['python', '-m', 'pytest', 'tests/test_one.py'])
    plan['work_groups'][0]['existing_test_sets'].append(name)
    target.write_text(json.dumps(plan))
    report = audit(tmp_path)
    assert report['errors'] == []
    assert expected in report['doom_sets'][name]['scope']


def test_source_archive_reports_history_and_full_checkout_requires_it(sample, tmp_path):
    sample('tests/test_one.py')
    plan = json.loads((tmp_path / PLAN).read_text())
    plan['evidence_added_by_this_reconciliation'] = ['receipt.json']
    plan['required_campaigns'] = [dict(id='campaign', existing_test_sets=[],
                                       historical_records=['record.md#section', 'tests'])]
    (tmp_path / PLAN).write_text(json.dumps(plan))
    inventory = json.loads((tmp_path / 'inventory.json').read_text())
    inventory['required_campaigns'] = [dict(id='campaign', qualification='unqualified')]
    (tmp_path / 'inventory.json').write_text(json.dumps(inventory))
    report = audit(tmp_path)
    assert report['errors'] == []
    assert report['unavailable_history'] == ['receipt.json', 'record.md#section']
    strict = audit(tmp_path, require_history=True)
    assert strict['errors'] == [f'missing historical record: {ref}' for ref in report['unavailable_history']]
    (tmp_path / 'receipt.json').write_text('{}')
    (tmp_path / 'record.md').write_text('# Section')
    assert audit(tmp_path, require_history=True)['errors'] == []


def test_source_archive_still_requires_sources_and_controller(sample, tmp_path):
    sample('tests/test_one.py')
    plan = json.loads((tmp_path / PLAN).read_text())
    plan['environment_profiles']['host']['controller_contract'] = 'controller.md'
    plan['work_groups'][0]['source_paths'] = ['source.py']
    plan['evidence_added_by_this_reconciliation'] = ['source.py']
    (tmp_path / PLAN).write_text(json.dumps(plan))
    assert audit(tmp_path)['errors'] == ['missing file: controller.md', 'missing file: source.py']


def test_omitted_status_is_open_and_node_selection_is_restricted(sample):
    report = sample('tests/test_one.py::test_a[param]')
    assert not report['errors']
    assert report['omitted_qualification'] == ['b']
    assert report['open_surfaces'] == 2
    assert report['witnesses_without_direct_selection'] == {'tests/test_extra.py': ['b']}
    assert report['witnesses_only_restricted'] == ['tests/test_one.py']


def test_deselect_prefixes_apply_per_selection(sample):
    rejected = sample('tests/test_one.py::test_a[param]', '--deselect', 'tests/test_one.py::test_')
    assert rejected['directly_named_files'] == 0
    narrowed = sample('tests/test_one.py', '--deselect=tests/test_one.py::test_a')
    assert narrowed['witnesses_only_restricted'] == ['tests/test_one.py']
    assert sample('tests/test_one.py', '--deselect=tests/test_one.py')['directly_named_files'] == 0


def test_excluding_one_parameter_does_not_suppress_the_parent(sample):
    report = sample('tests/test_one.py::test_a', '--deselect=tests/test_one.py::test_a[first]')
    assert report['errors'] == []
    assert report['witnesses_only_restricted'] == ['tests/test_one.py']


def test_nested_deselection_prefix_requires_the_correct_class(sample, tmp_path):
    (tmp_path / 'tests/test_one.py').write_text(
        'class TestSuite:\n    def test_a(self): pass\n    async def test_b(self): pass\n')
    report = sample('tests/test_one.py', '--deselect=tests/test_one.py::TestSuite::test_b')
    assert report['errors'] == []
    stale = sample('tests/test_one.py', '--deselect=tests/test_one.py::TestSuite::test_c')
    assert 'no static name matches deselection' in stale['errors'][0]


def test_broken_or_unsupported_references_never_count_as_whole_files(sample):
    report = sample('tests/test_one.py::test_removed', 'tests/test_missing.py')
    assert len(report['errors']) == 2
    assert report['directly_named_files'] == 0
    filtered = sample('tests/test_one.py', '-k', 'test_a')
    assert filtered['errors'] and filtered['directly_named_files'] == 0


def test_stale_deselection_is_reported(sample):
    report = sample('tests/test_one.py', '--deselect=tests/test_one.py::test_retired_')
    assert 'no static name matches deselection' in report['errors'][0]
    other = sample('tests/test_one.py', '--deselect=tests/test_extra.py')
    assert 'deselection outside selection' in other['errors'][0]


def _effective_profile(plan, name):
    profile = plan['environment_profiles'][name]
    inputs, required = set(), {}
    for parent in profile.get('extends', []):
        inherited, flags = _effective_profile(plan, parent)
        inputs.update(inherited)
        required.update(flags)
    inputs.update(profile.get('inputs', []))
    required.update(profile.get('require', {}))
    return inputs, required


def test_movement_and_legacy_clock_selectors_match_their_fixtures():
    plan = json.loads((ROOT / PLAN).read_text())
    expected = {
        'movement-native': set(),
        'clock-input-native': {'KEYBOARD_PRESS', 'KEYBOARD_TYPE', 'MOUSE_CLICK'},
        'renderer-frame-native': {'DISPLAY_PROBE', 'VGA_CONFIGURATION'},
        'mapped-mouse-native': {'MAPPED_MOUSE', 'MOUSE_CLICK'},
    }
    for name, components in expected.items():
        test = plan['test_sets'][name]
        inputs, flags = _effective_profile(plan, test['environment_profile'])
        assert {'FDISBULL_QEMU_CLOCK', 'FDISBULL_QEMU_DOS_BOOT_IMAGE',
                'FDISBULL_QEMU_DOS_MCOPY', 'NASM'} <= inputs, name
        assert flags['FDISBULL_REQUIRE_QEMU_CLOCK'] == '1'
        legacy = {key for key in inputs if key.startswith('FDISBULL_QEMU_') and key.endswith('_LEGACY')}
        assert legacy == {f'FDISBULL_QEMU_{component}_LEGACY' for component in components}, name
        if name == 'movement-native':
            assert 'FDISBULL_DOSBOX' in inputs and '--require-native' in test['argv']
    shared, _ = _effective_profile(plan, 'native-clock')
    assert not any(key.endswith('_LEGACY') for key in shared)


@pytest.mark.parametrize('name', [
    'workspace-handles-reference', 'qemm-ledger-reference',
    'protected-paged-le-code-paired', 'protected-remap-tracking-paired',
    'clock-input-legacy', 'checkpoint-legacy', 'renderer-frame-legacy',
])
def test_assembly_prerequisites_are_explicit_for_reference_sets(name):
    plan = json.loads((ROOT / PLAN).read_text())
    test = plan['test_sets'][name]
    inputs, _ = _effective_profile(plan, test['environment_profile'])
    tools = {'FDISBULL_AS', 'FDISBULL_LD'} if name.endswith('-legacy') else {'NASM'}
    assert tools | {'FDISBULL_DOSBOX'} <= inputs
    assert '--require-native' in test['argv']


@pytest.mark.parametrize('changed', ['previous_review', 'latest_evidence'])
def test_reopened_windows_records_are_bound_but_cannot_close_a_campaign(sample, tmp_path, changed):
    from scripts.audit_dos_qemu_coverage import _digest

    sample('-q', 'tests/test_one.py')
    inventory = json.loads((tmp_path / 'inventory.json').read_text())
    plan = json.loads((tmp_path / PLAN).read_text())
    name = 'windows-shared-core-regression'
    earlier = {'source_commit': 'a' * 40}
    evidence = {'outcome': 'stopped'}
    inventory['required_campaigns'] = [dict(id=name, qualification='unqualified',
        previous_review={'evidence_sha256': _digest(earlier)}, latest_evidence_sha256=_digest(evidence))]
    plan['required_campaigns'] = [dict(id=name, qualification='unqualified', existing_test_sets=[],
        previous_review=earlier, latest_evidence=evidence)]
    (tmp_path / 'inventory.json').write_text(json.dumps(inventory))
    (tmp_path / PLAN).write_text(json.dumps(plan))
    result = audit(tmp_path, require_current_reviews=True)
    assert result['open_campaigns'] == [name] and not result['errors'] and not result['stale_reviews']
    plan['required_campaigns'][0][changed]['modified'] = True
    (tmp_path / PLAN).write_text(json.dumps(plan))
    result = audit(tmp_path)
    assert result['open_campaigns'] == [name]
    assert any('reopened Windows evidence' in error for error in result['errors'])
