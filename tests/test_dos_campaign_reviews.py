"""An earlier campaign or a matching number of calls cannot supply a later decision."""
from copy import deepcopy
import json

import pytest

from fdisbull import dos_campaign_reviews as combined
from fdisbull import dos_migration as migration
from fdisbull import dos_surface_reviews as reviews
from scripts.audit_dos_qemu_coverage import PLAN, ROOT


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


def test_complete_campaign_selection_and_linked_sources(campaign):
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
def test_stale_campaign_gates_reopen(campaign, change, monkeypatch):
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


def test_installed_status_tracks_the_same_reviewed_record(campaign, monkeypatch):
    name, decision, inventory, _, _ = campaign
    monkeypatch.setattr(migration, '_inventory', lambda: deepcopy(inventory))
    result = migration.migration_status(surface='debug-step')
    status = result['campaign_reviews'][name]
    assert status['implementation_matches'] and status['evidence_sha256'] == reviews.digest(decision)
    assert name not in result['default_switch_gate']['unqualified_campaigns']
    assert not result['dosbox_removal_permitted']
    _item(inventory, reviews.V86_MANAGER)['qualification'] = 'unqualified'
    result = migration.migration_status(surface='debug-step')
    assert not result['campaign_reviews'][name]['implementation_matches']
    assert {name, reviews.V86_MANAGER} <= set(result['default_switch_gate']['unqualified_campaigns'])
    assert not result['default_switch_gate']['eligible']
