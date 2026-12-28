"""Admission of successive application startup waits on a controlled clock."""
from types import SimpleNamespace
import pytest

import test_win16_native as runner


def _accepted(site):
    return dict(outcome='exception', session={'stop_reason': dict(
        exception_code=0xc0000005, first_chance=1, project_address=site)})


@pytest.mark.parametrize('last', ['pause', 'unexpected'])
def test_all_startup_events_share_one_interval(tmp_path, monkeypatch, last):
    elapsed = [0]
    calls = []
    sites = sorted(runner.SNAKE_STARTUP_INT21)
    events = iter([*map(_accepted, sites), {'outcome': 'slice'} if last == 'pause' else
                   dict(outcome='exception', session={'stop_reason': {'exception_code': 1}})])
    monkeypatch.setattr(runner, 'time', SimpleNamespace(monotonic_ns=lambda: elapsed[0]))

    def run(*, timeout_ms):
        calls.append(timeout_ms)
        elapsed[0] += 190_000_000
        return next(events)

    def mark(stage, **details):
        elapsed[0] += 10_000_000

    report = {'source_sha256': runner.SNAKE_EXE_SHA256}
    session = SimpleNamespace(run=run)
    if last == 'pause':
        assert runner._continue_to_slice(session, mark, tmp_path, report, interval_ms=7500)['outcome'] == 'slice'
    else:
        with pytest.raises(RuntimeError, match='Unexpected Win16 exception'):
            runner._continue_to_slice(session, mark, tmp_path, report, interval_ms=7500)
    assert calls == [7500, 7300, 7100, 6900, 6700]
    assert report['forwarded_startup_int21'] == sites
    assert report['startup_slice_requests_ms'] == [calls]


@pytest.mark.parametrize('elapsed_ns', [1_499_500_000, 1_500_000_000, 2_000_000_000])
def test_exhausted_interval_never_continues_past_an_accepted_event(tmp_path, monkeypatch, elapsed_ns):
    elapsed, calls = [0], []
    monkeypatch.setattr(runner, 'time', SimpleNamespace(monotonic_ns=lambda: elapsed[0]))

    def run(*, timeout_ms):
        calls.append(timeout_ms)
        if len(calls) > 1:
            pytest.fail('Continued after interval expiration')
        elapsed[0] += elapsed_ns
        return _accepted(sorted(runner.SNAKE_STARTUP_INT21)[0])

    report = {'source_sha256': runner.SNAKE_EXE_SHA256}
    with pytest.raises(TimeoutError, match='interval expired'):
        runner._continue_to_slice(SimpleNamespace(run=run), lambda *a, **k: None,
                                  tmp_path, report, interval_ms=1500)
    assert calls == [1500] and report['startup_slice_requests_ms'] == [calls]


def test_expired_status_cannot_authorize_forwarding_a_known_event(tmp_path, monkeypatch):
    receipt = {'source_sha256': runner.SNAKE_EXE_SHA256}
    event = _accepted(sorted(runner.SNAKE_STARTUP_INT21)[0])
    event['session']['stop_reason']['host_deadline_expired'] = True
    calls = []

    def run(*, timeout_ms):
        calls.append(timeout_ms)
        if len(calls) != 1:
            pytest.fail('Expired status forwarded a previous stop')
        return event

    monkeypatch.setattr(runner, '_retain_unknown_av', lambda *args: {'retained': True})
    with pytest.raises(RuntimeError, match='before continuation'):
        runner._continue_to_slice(SimpleNamespace(run=run), lambda *a, **k: None, tmp_path, receipt)
    assert calls == [1500] and not receipt['forwarded_startup_int21']
    assert receipt['first_unknown_av'] == {'retained': True}
