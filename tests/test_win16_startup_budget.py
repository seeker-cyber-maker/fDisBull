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


@pytest.mark.parametrize('result', ['ready', 'unpainted', 'no-visible-client-window', 'capture-failed'])
def test_only_one_stopped_frame_decides_readiness(tmp_path, result):
    from PIL import Image

    calls = []
    events = []

    def advance(session, *, startup, interval_ms):
        calls.append(('advance', startup, interval_ms))
        return 7

    def screenshot(name, *, hooks):
        calls.append(('screenshot', hooks))
        if result not in ('ready', 'unpainted'):
            raise runner.WindowsCaptureUnavailable({'available': False, 'reason': result})
        return {'artifact': 'stopped-client'}

    def export(artifact, path):
        assert artifact == 'stopped-client'
        image = Image.new('RGB', (160, 120))
        if result == 'ready':
            image.paste((0, 0, 170), (0, 0, 160, 40))
            image.paste((0, 170, 0), (30, 64, 38, 72))
            image.paste((85, 255, 85), (38, 64, 46, 72))
        image.save(path)

    def observe():
        return runner._startup_frame(SimpleNamespace(screenshot=screenshot),
                                     SimpleNamespace(debug_export=export), tmp_path, advance,
                                     lambda stage, **row: events.append((stage, row)))

    if result == 'ready':
        frame, image = observe()
        assert frame['artifact'] == 'stopped-client' and runner._snake_frame_ready(image)
        assert events[0][0] == 'actual-ne-client-frame'
    elif result == 'unpainted':
        with pytest.raises(RuntimeError, match='No painted'):
            observe()
        assert events[0][0] == 'visible-window-child-view-not-yet-painted'
    else:
        with pytest.raises(runner.WindowsCaptureUnavailable) as failure:
            observe()
        assert failure.value.capture_receipt['reason'] == result
        expected = 'window-not-yet-available' if result == 'no-visible-client-window' else 'startup-capture-failed'
        assert events[0][0] == expected and events[0][1]['reason'] == result
    assert len(events) == 1 and events[0][1]['pause_sequence'] == 7
    assert calls == [('advance', True, 18_000), ('screenshot', False)]


@pytest.mark.parametrize('problem', ['pending', 'unknown', 'expired'])
def test_no_readiness_capture_after_unverified_startup(tmp_path, monkeypatch, problem):
    calls, elapsed, receipt = [], [0], {'source_sha256': runner.SNAKE_EXE_SHA256}
    monkeypatch.setattr(runner, 'time', SimpleNamespace(monotonic_ns=lambda: elapsed[0]))
    monkeypatch.setattr(runner, '_retain_unknown_av', lambda *args: {'retained': True})

    def run(*, timeout_ms):
        calls.append(timeout_ms)
        assert len(calls) == 1
        if problem == 'expired':
            elapsed[0] = 18_000_000_000
            return _accepted(sorted(runner.SNAKE_STARTUP_INT21)[0])
        if problem == 'unknown':
            return _accepted(None)
        return dict(outcome='timeout', session=dict(state='stopped', stop_reason=dict(kind='timeout'),
                    pause_helper=dict(mechanism='observed-target32-ntdll-export', pending=True)))

    def advance(session, **kwargs):
        result = runner._continue_to_slice(session, lambda *a, **k: None, tmp_path, receipt, **kwargs)
        return runner._verified_pause(result, None)

    error = TimeoutError if problem == 'expired' else RuntimeError
    with pytest.raises(error):
        runner._startup_frame(SimpleNamespace(run=run), None, tmp_path, advance, None)
    assert calls == [18_000] and receipt['startup_slice_requests_ms'] == [calls]
    if problem == 'unknown':
        assert receipt['first_unknown_av'] == {'retained': True} and not receipt['forwarded_startup_int21']
