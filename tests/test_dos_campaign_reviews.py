"""An earlier campaign or a matching number of calls cannot supply a later decision."""
from copy import deepcopy
import json

import pytest

from fdisbull import dos_campaign_reviews as combined
from fdisbull import dos_migration as migration
from fdisbull import dos_surface_reviews as reviews
from scripts.audit_dos_qemu_coverage import PLAN, ROOT
from test_dos_surface_reviews import historical_inputs  # noqa: F401
from support.dos_candidate import candidate_packages  # noqa: F401


def _item(table, name):
    return next(r for r in table['required_campaigns'] if r['id'] == name)


@pytest.fixture(params=[combined.COLD, combined.GAMES])
def campaign(request):
    name = request.param
    plan = json.loads((ROOT / PLAN).read_text())
    inventory = json.loads((ROOT / plan['inventory']).read_text())
    decision = _item(inventory, name)['review']
    verified = {m for group in reviews.GROUPS.values() for m in group}
    return name, decision, inventory, plan, verified


def _audit(data):
    name, _, inventory, plan, verified = data
    return combined.check_combined(reviews, inventory, verified, name, root=ROOT,
                                   declaration=_item(plan, name), plan=plan)


def test_live_candidate_requires_separate_review_from_its_predecessor(campaign, candidate_review):
    name, decision, _, _, _ = campaign
    assert 'debugger' in decision['modules']['fdisbull']
    assert reviews.module_digest(decision['modules'], ROOT) != decision['modules_sha256']
    status, reason = _audit(campaign)
    assert status == 'stale' and reason
    report = migration.migration_status(surface='debug-step')
    summary = report['campaign_reviews'][name]
    assert summary['implementation_matches'] is True
    assert summary['evidence_sha256'] == candidate_review['campaigns'][name]['evidence']
    assert summary['evidence_sha256'] != reviews.digest(decision)
    assert name not in report['default_switch_gate']['unqualified_campaigns']
    assert report['default_switch_gate']['eligible'] is True


def test_complete_campaign_selection_and_linked_sources(campaign, historical_files):
    name, decision, _, plan, _ = campaign
    assert _audit(campaign) == ('current', None)
    direct = {r['selection'] for r in decision['runs'].values()}
    linked = {r['selection'] for runs in decision['links'].values() for r in runs.values()}
    assert direct.isdisjoint(linked)
    assert linked | direct == set(_item(plan, name)['existing_test_sets'])
    assert (len(direct), len(linked)) == ((5, 36) if name == combined.COLD else (10, 13))


@pytest.mark.parametrize('change', ['receipt', 'link', 'profile', 'input', 'fact', 'process', 'closure'])
def test_outer_rehash_does_not_replace_independent_review(campaign, change):
    name, decision, _, plan, _ = campaign
    row = decision['runs']['sync']
    if change == 'receipt':
        row['junit_sha256'] = decision['runs']['clock']['junit_sha256']
    elif change == 'link':
        decision['links'].pop(reviews.CHECKPOINT)
    elif change == 'profile':
        row['selection'] = decision['runs']['tick']['selection']
    elif change == 'input':
        decision['inputs']['pio'] = decision['inputs']['qemu']
    elif change == 'fact':
        decision['observations']['clock'][0]['cpu_differences'] = []
        decision['runs']['clock']['observations_sha256'] = reviews.digest(decision['observations']['clock'])
    elif change == 'process':
        row['group_gone'] = False
    else:
        decision['test_hashes'].pop('tests/support/doom_le_qemu.py')
    decision['observations_sha256'] = reviews.digest(
        {k: v for k, v in decision.items() if k not in ('observations_sha256', 'decision', 'independent')})
    _item(plan, name)['review_sha256'] = reviews.digest(decision)
    assert _audit(campaign) == ('invalid', 'changed independent campaign decision')


@pytest.mark.parametrize('change', ['parent', 'vendor', 'policy', 'inherited', 'direct', 'implementation',
                                    'helper', 'native'])
def test_stale_campaign_gates_reopen(campaign, historical_files, change, monkeypatch):
    name, decision, inventory, plan, verified = campaign
    if change == 'parent':
        verified.difference_update(reviews.GROUPS[reviews.CHECKPOINT])
    elif change == 'vendor':
        _item(inventory, reviews.V86_MANAGER)['qualification'] = 'unqualified'
    elif change == 'policy':
        _item(plan, name)['accept'].pop()
    elif change == 'inherited':
        profiles = plan['environment_profiles']
        profile = next(profiles[plan['test_sets'][key]['environment_profile']]
                       for key in _item(plan, name)['existing_test_sets']
                       if profiles[plan['test_sets'][key]['environment_profile']].get('extends'))
        profiles[profile['extends'][0]].setdefault('require', {})['UNREVIEWED'] = '1'
    elif change == 'direct':
        plan['test_sets'][decision['runs']['clock']['selection']]['argv'].append('-x')
    elif change == 'implementation':
        original = reviews.module_digest

        def changed(modules, *args, **kwargs):
            if modules == decision['modules']:
                return '0' * 64
            return original(modules, *args, **kwargs)

        monkeypatch.setattr(reviews, 'module_digest', changed)
    else:
        path = ('tests/support/doom_le_qemu.py' if change == 'helper'
                else 'dos_guest/process_loader.asm')
        original = reviews._file
        monkeypatch.setattr(reviews, '_file', lambda root, key: '0' * 64 if key == path else original(root, key))
    status, reason = _audit(campaign)
    assert status == 'stale' and reason


def test_installed_status_tracks_the_same_reviewed_record(campaign, candidate_review, monkeypatch):
    name, decision, inventory, _, _ = campaign
    monkeypatch.setattr(migration, '_inventory', lambda: deepcopy(inventory))
    result = migration.migration_status(surface='debug-step')
    status = result['campaign_reviews'][name]
    bound = candidate_review['campaigns'][name]
    assert status['implementation_matches'] and status['evidence_sha256'] == bound['evidence']
    assert bound['prior'] == reviews.digest(decision)
    assert name not in result['default_switch_gate']['unqualified_campaigns']
    assert not result['dosbox_removal_permitted']
    _item(inventory, reviews.V86_MANAGER)['qualification'] = 'unqualified'
    result = migration.migration_status(surface='debug-step')
    assert not result['campaign_reviews'][name]['implementation_matches']
    assert {name, reviews.V86_MANAGER} <= set(result['default_switch_gate']['unqualified_campaigns'])
    assert not result['default_switch_gate']['eligible']


def test_profile_registry_rejects_unknown_keys_and_redirects(tmp_path, monkeypatch):
    package = tmp_path / 'fdisbull'
    data = package / 'data'
    data.mkdir(parents=True)
    target = data / 'dos-review-decisions.json'
    monkeypatch.setattr(reviews, '__file__', str(package / 'dos_surface_reviews.py'))
    assert reviews._decisions() == {}
    valid = {reviews.CORE: '1' * 64}
    target.write_text(json.dumps(valid))
    assert reviews._decisions() == valid
    alternative = tmp_path / 'other'
    secondary = alternative / 'src/fdisbull/data/dos-review-decisions.json'
    secondary.parent.mkdir(parents=True)
    assert reviews._decisions(alternative) == {}
    secondary.write_text(json.dumps({reviews.CORE: '2' * 64}))
    assert reviews._decisions(alternative) != reviews._decisions()
    for value in (None, [], {'other': '1' * 64}, {reviews.CORE: '1' * 63}, {reviews.HARDWARE: True}):
        target.write_text(json.dumps(value))
        assert reviews._decisions() == {}
    target.write_text('{"unfinished":')
    assert reviews._decisions() == {}
    other = tmp_path / 'external.json'
    other.write_text(json.dumps(valid))
    target.unlink()
    target.symlink_to(other)
    assert reviews._decisions() == {}


@pytest.mark.parametrize('name', [reviews.CORE, reviews.HARDWARE])
def test_matching_labels_cannot_create_profile_evidence(name):
    inventory = json.loads((ROOT / 'src/fdisbull/data/dos-migration.json').read_text())
    methods = reviews.PROFILE_METHODS[name]
    proof = inventory['surface_reviews'].get(name, {})
    if proof:
        # Even a consistently rehashed edit to a nested observation needs
        # independent review, including the local decision registry.
        assert reviews.digest(proof) == reviews.DECISIONS[name]
        key = 'counted' if name == reviews.CORE else 'msdos'
        if name == reviews.CORE:
            proof['observations'][key]['cases'][-1]['dispatches'] = 2
        else:
            proof['observations'][key][1]['released_stage'] = '3'
        proof['runs'][key]['observations_sha256'] = reviews.digest(proof['observations'][key])
        proof['review']['observations_sha256'] = reviews.digest({k: v for k, v in proof.items() if k != 'review'})
    else:
        proof = dict(review=dict(decision='qualified', independent=True))
        inventory['surface_reviews'][name] = proof
    for section in ('public_methods', 'extra_surfaces', 'rpc_methods'):
        for row in inventory[section]:
            if row.get('method', row.get('id')) in methods:
                row.update(qualification='qualified', review_sha256=reviews.digest(proof))
    verified, errors, _ = reviews.check_surfaces(inventory)
    assert errors and set(methods).isdisjoint(verified)


def test_step_observations_do_not_admit_a_fourth_dispatch():
    pcs = ['0x7c32', '0x7c33', '0x7c2e']
    cases = [dict(pcs=pcs, dispatches=3, ordinary=3, complete=True, terminal='step') for _ in range(3)]
    cases += [dict(pcs=pcs[:2], dispatches=2, ordinary=1, complete=False, terminal='breakpoint'),
              dict(pcs=pcs[:1], dispatches=1, ordinary=0, complete=False, terminal='watchpoint')]
    run = dict(source_commit='d789393a18b3e31cdb8f82bffdba00a65e5d2f00',
               origin='linux-arm64-export', qemu=reviews._COUNTED_PRODUCER, passed=5,
               nodes_sha256=reviews._COUNTED_NODES,
               junit_sha256='754b427b065527f7a0181d686cc0461f842cd1b5646d9c07af8e2b63617dd029',
               events_sha256='b21d1752b7c9aae50e03739aa971e5b1b5ff00017675b9bd4d2368d633bac5b4')
    facts = dict(reaped=5, logs=10, records=33, mappings=66, admitted_source_files=162, source_entries=8198,
                 machine=dict(cpu_model='486', cpus=1, memory_mib=32, boot_device='floppy'), cases=cases)
    facts.update(reviews._COUNTED_RECEIPTS, controller_commit='ca4449ca31695f76c26e5908da0de8ab1532271d',
                 records_sha256='3' * 64, worker_limits=dict(adopted=5, aggregate=275, cleanup=10, export_reserve=30,
                    kill=5, log=262144, output=536870912, post=120, pre=120, report_reserve=5, term=10, work=45, worker=300))
    inputs = dict(linux_qemu=run['qemu'], qemu='b' * 64)
    reviews._check_counted(run, facts, inputs)
    for name in reviews._COUNTED_RECEIPTS:
        with pytest.raises(ValueError, match='counted-step review'):
            reviews._check_counted(run, {**facts, name: '0' * 64}, inputs)
    with pytest.raises(ValueError, match='counted-step review'):
        reviews._check_counted(run, dict(facts, worker_limits={}), inputs)
    with pytest.raises(ValueError, match='counted-step producer'):
        reviews._check_counted(dict(run, nodes_sha256='0' * 64), facts, inputs)
    for ix, case in enumerate(cases):
        changed = deepcopy(facts)
        changed['cases'][ix]['dispatches'] = case['dispatches'] + 1
        with pytest.raises(ValueError, match='counted-step outcome'):
            reviews._check_counted(run, changed, inputs)


def test_resident_program_decision_needs_every_supplying_profile(monkeypatch):
    inv = json.loads((ROOT / 'src/fdisbull/data/dos-migration.json').read_text())
    name = reviews.PROGRAMS
    row = _item(inv, name)
    if name in reviews.DECISIONS:
        # Isolate linkage from the source and wheel checks in the other tests.
        verified = {op for group in reviews.GROUPS.values() for op in group}
        for parent in (reviews.CORE, reviews.DOS_SOURCE, reviews.LAYER_CONTROL, reviews.TRACE):
            state, reason = combined.check_programs(reviews, inv, verified - reviews.GROUPS[parent].keys())
            assert state == 'stale' and reason
        row['review']['links'][reviews.CORE].pop('legacyid')
    else:
        row.update(qualification='qualified', review=dict(independent=True, decision='qualified'))
    monkeypatch.setattr(migration, '_inventory', lambda: deepcopy(inv))
    report = migration.migration_status()
    assert name in report['default_switch_gate']['unqualified_campaigns']
    assert report['campaign_reviews'][name]['implementation_matches'] is False
    assert report['default_switch_gate']['eligible'] is False
