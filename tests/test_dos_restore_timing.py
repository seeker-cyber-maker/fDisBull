"""Validate signed arrival measurements separately from immutable review pins."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from fdisbull import dos_campaign_reviews as campaigns
from fdisbull import dos_surface_reviews as api


DATA = Path(campaigns.__file__).parent / 'data'
EXACT = ('leveltime', 'sync_tick', 'sync_clock')


@pytest.fixture(scope='module')
def records():
    ledger = json.loads((DATA / 'dos-migration.json').read_bytes())
    report = json.loads((DATA / 'dos-default-review.json').read_bytes())
    return ({v['id']: v['review'] for v in ledger['required_campaigns'] if v['id'] in campaigns.COMBINED_REVIEWS},
            report['measurements']['candidate_game_restores'])


@pytest.fixture
def candidate(records):
    return deepcopy(records[1])


def test_original_decisions_and_current_measurement(records):
    historical, measurement = records
    for key, (_, pin) in campaigns.COMBINED_REVIEWS.items():
        review = historical[key]
        assert api.digest(review) == pin
        assert campaigns._restores(api, review) is None
        clock, = review['observations']['clock']
        assert clock['final_delta'] == dict(virtual_ns=464640, instruction_count=3630)
        assert clock['arrival_bios_differences'] == 1 and clock['common_tics'] == 22
    assert campaigns.check_candidate_timing(api, measurement) is None
    clock = measurement['ordinary']
    assert (clock['final_ns'], clock['final_instructions']) == (-944512, -7379)
    assert clock['arrival_bios_difference'] == 0 and clock['shared'] == 23


@pytest.mark.parametrize('direction', [-1, 0, 1])
def test_ordinary_offset_is_signed_and_independent_of_cpu_difference(records, candidate, direction):
    # The final arrival may coincide even when an earlier shared tick differed.
    ns, count = direction * 128, direction
    summary = candidate['ordinary']
    summary.update(final_ns=ns, final_instructions=count, arrival_bios_difference=summary['shared'])
    campaigns.check_candidate_timing(api, candidate)
    review = deepcopy(records[0][campaigns.COLD])
    clock, = review['observations']['clock']
    clock.update(final_delta=dict(virtual_ns=ns, instruction_count=count), arrival_bios_differences=0)
    campaigns._restores(api, review)
    assert api.digest(review) != campaigns.COMBINED_REVIEWS[campaigns.COLD][1]
    clock['cpu_differences'] = []
    with pytest.raises(ValueError):
        campaigns._restores(api, review)


def test_positive_measurement_can_reproduce_earlier_classification(candidate):
    ordinary = candidate['ordinary']
    ordinary.update(final_ns=464640, final_instructions=3630, arrival_bios_difference=1)
    candidate['historical_rule_matched'] = True
    campaigns.check_candidate_timing(api, candidate)
    candidate['historical_rule_matched'] = False
    with pytest.raises(ValueError, match='historical comparison'):
        campaigns.check_candidate_timing(api, candidate)


@pytest.mark.parametrize('name', EXACT)
@pytest.mark.parametrize('change', [
    dict(final_ns=128, final_instructions=1),
    dict(peak_ns=128, peak_instructions=1),
    dict(arrival_bios_difference=1),
    dict(exact_700ms=False),
])
def test_exact_cuts_reject_divergence(candidate, name, change):
    candidate[name].update(change)
    with pytest.raises(ValueError):
        campaigns.check_candidate_timing(api, candidate)


@pytest.mark.parametrize('key,index', [('tick', 0), ('sync', 0), ('sync', 1)])
def test_historical_zero_peaks_cannot_hide_signed_offsets(records, key, index):
    review = deepcopy(records[0][campaigns.COLD])
    cut = review['observations'][key][index]
    cut['final_delta'] = dict(virtual_ns=-128, instruction_count=-1)
    with pytest.raises(ValueError):
        campaigns._restores(api, review)


@pytest.mark.parametrize('change', [
    dict(exact_700ms=True), dict(shared=22), dict(ticks=[502, 520, 541], shared=22),
    dict(ticks=[502, 502, 542], shared=41), dict(arrival_bios_difference=-1),
    dict(arrival_bios_difference=24), dict(arrival_bios_difference=False),
    dict(final_instructions=7379), dict(final_ns=0), dict(final_ns=-944512.0),
    dict(peak_ns=944511), dict(peak_instructions=7378), dict(peak_ns=-944512),
])
def test_ordinary_inconsistent_summary(candidate, change):
    candidate['ordinary'].update(change)
    with pytest.raises(ValueError):
        campaigns.check_candidate_timing(api, candidate)


@pytest.mark.parametrize('change', [
    dict(clock_fields=[]), dict(historical_rule_matched=True), dict(observations=''),
    dict(capture_sha256=['a' * 64] * 2), dict(group=campaigns.GAMES),
    dict(windows=[[70, 300, 81, 300000000, 2343750, 6]] * 4), dict(sync_tick={}),
])
def test_incomplete_or_mislabelled_receipt(candidate, change):
    candidate.update(change)
    with pytest.raises(ValueError):
        campaigns.check_candidate_timing(api, candidate)
