"""Separate physical key edges and menu observations in the DESQview tests."""
from types import SimpleNamespace

import pytest

from support import desqview_guest as guest


def control(monkeypatch, ready_at):
    calls, slices = [], []
    def down(key):
        calls.append(('down', key))
        return {'lease': key + '-lease'}
    def state():
        return dict(pending_edges=2 if len(slices) % ready_at else 0, valid=True, leases={},
                    last_delivery=dict(delivery='qmp_accepted', edge_count=2))
    def advance(debug, ms):
        slices.append((ms, len(calls)))
    monkeypatch.setattr(guest, 'run', advance)
    return SimpleNamespace(keyboard_key_down=down,
        keyboard_key_up=lambda lease: calls.append(('up', lease)), input_state=state), calls, slices


@pytest.mark.parametrize('ready_at', [1, 8])
def test_tap_never_requeues_while_waiting_for_ack(monkeypatch, ready_at):
    debug, calls, slices = control(monkeypatch, ready_at)
    guest.tap(debug, 'shift', '.')
    assert calls == [('down', 'shift'), ('down', '.'), ('up', '.-lease'), ('up', 'shift-lease')]
    assert [n for _, n in slices] == [2] * ready_at + [4] * ready_at
    assert sum(ms for ms, _ in slices) <= 3200


def test_release_dispatch_has_room_for_status_and_ack_without_longer_key_hold(monkeypatch):
    debug, calls, slices = control(monkeypatch, 8)
    guest.tap(debug, 'shift', '.')
    held, released = [ms for ms, _ in slices[:8]], [ms for ms, _ in slices[8:]]
    assert held == [190] * 8
    assert released[0] >= 2 * held[0]
    assert len(released) == 8 and min(released) > 0 and sum(released) == sum(held)
    assert len(calls) == 4


def test_timeout_after_release_dispatch_is_terminal(monkeypatch):
    debug, calls, slices = control(monkeypatch, 1)
    def lost_reply(debug, ms):
        slices.append((ms, len(calls)))
        if len(calls) == 4:
            raise TimeoutError('no acknowledgement')
    monkeypatch.setattr(guest, 'run', lost_reply)
    with pytest.raises(TimeoutError, match='no acknowledgement'):
        guest.tap(debug, 'shift', '.')
    assert calls == [('down', 'shift'), ('down', '.'), ('up', '.-lease'), ('up', 'shift-lease')]
    assert [n for _, n in slices] == [2, 4]


def test_deferred_tap_exhaustion_never_resends(monkeypatch):
    debug, calls, slices = control(monkeypatch, 9)
    with pytest.raises(TimeoutError):
        guest.tap(debug, 'shift', '.')
    assert len(calls) == 2 and sum(ms for ms, _ in slices) <= 1600


@pytest.mark.parametrize('change', [dict(valid=False), dict(leases={'other': True}),
    dict(last_delivery=dict(delivery='not_dispatched', edge_count=2)),
    dict(last_delivery=dict(delivery='qmp_accepted', edge_count=1))])
def test_empty_queue_alone_does_not_prove_acceptance(monkeypatch, change):
    debug, calls, slices = control(monkeypatch, 1)
    state = debug.input_state
    debug.input_state = lambda: {**state(), **change}
    with pytest.raises(AssertionError):
        guest.tap(debug, 'shift', '.')
    assert len(calls) <= 4 and len(slices) <= 2


def _menu_key(delivery_outcomes, *, defer_first=True):
    """Optionally defer the initial make, then report the same accepted lease."""
    calls, windows = [], []
    class Menu:
        def keyboard_key_down(self, key):
            calls.append(('down', key))
            return dict(lease='owned-alt')

        def keyboard_key_up(self, lease):
            calls.append(('up', lease))

        def run(self, *, timeout_ms):
            windows.append((timeout_ms, len(calls)))
            if len(calls) == 2:
                return dict(outcome='timeout', timed_out=True)
            return delivery_outcomes[len(windows) - 1]

        def tracking_status(self):
            return dict(fenced=False)

        def input_state(self):
            waiting = defer_first and len(windows) == 1
            last = dict(delivery='not_dispatched' if waiting else 'qmp_accepted', edge_count=1)
            return dict(valid=True, pending_edges=int(waiting), leases={'owned-alt': {}} if len(calls) == 1 else {},
                        last_delivery=last, guest_consumed=None)

    return Menu(), calls, windows


def test_menu_modifier_waits_past_an_internal_tracking_stop_before_release():
    interrupted = dict(outcome='tracking-budget', timed_out=True)
    no_run = dict(outcome='timeout', timed_out=True,
                  session=dict(stop_reason=dict(origin='deadline-before-dispatch')))
    elapsed = dict(outcome='timeout', timed_out=True, session=dict(stop_reason=dict(kind='timeout')))
    debug, calls, windows = _menu_key([interrupted, interrupted, no_run, elapsed])
    guest.tap(debug, 'alt')
    assert calls == [('down', 'alt'), ('up', 'owned-alt')]
    assert windows == [(190, 1)] * 4 + [(540, 2)]


def test_menu_modifier_recognizes_progress_in_a_later_tracking_window():
    # The pressure case reached a new tracking stop in every interval.
    outcomes = [dict(outcome='tracking-budget', timed_out=True, internal_tracking_stops=count)
                for count in (6, 6, 5, 6, 5, 6, 4, 6)]
    debug, calls, windows = _menu_key(outcomes, defer_first=False)
    guest.tap(debug, 'alt')
    assert calls == [('down', 'alt'), ('up', 'owned-alt')]
    assert windows == [(190, 1), (190, 1), (540, 2)]


def test_menu_modifier_ignores_tracking_before_acceptance_and_unexecuted_windows():
    progress = dict(outcome='tracking-budget', timed_out=True, internal_tracking_stops=3)
    stalled = dict(outcome='tracking-budget', timed_out=True, internal_tracking_stops=0)
    no_run = dict(outcome='timeout', timed_out=True,
                  session=dict(stop_reason=dict(origin='deadline-before-dispatch')))
    debug, calls, windows = _menu_key([progress, progress, stalled, no_run, progress])
    guest.tap(debug, 'alt')
    assert calls == [('down', 'alt'), ('up', 'owned-alt')]
    assert windows == [(190, 1)] * 5 + [(540, 2)]


def test_menu_modifier_rejects_a_changed_lease():
    debug, calls, windows = _menu_key([dict(outcome='timeout')], defer_first=False)
    state = debug.input_state
    debug.input_state = lambda: {**state(), 'leases': {'another-alt': {}}}
    with pytest.raises(AssertionError):
        guest.tap(debug, 'alt')
    assert calls == [('down', 'alt')]


def test_menu_modifier_exhaustion_never_dispatches_a_second_chord():
    debug, calls, windows = _menu_key([dict(outcome='tracking-budget', timed_out=True)] * 8)
    with pytest.raises(TimeoutError, match='Alt'):
        guest.keys(debug, 'alt', 'z')
    assert calls == [('down', 'alt')]
    assert windows == [(190, 1)] * 8


def test_no_menu_command_before_observation(monkeypatch):
    calls = []
    def missing(debug, *needles):
        assert needles == ('Open Window', 'Switch Windows')
        raise TimeoutError
    monkeypatch.setattr(guest, 'screen', missing)
    monkeypatch.setattr(guest, 'tap', lambda debug, key: calls.append(key))
    monkeypatch.setattr(guest, 'run', lambda debug, ms: None)
    with pytest.raises(TimeoutError):
        guest.keys(None, 'alt', 's')
    assert calls == ['alt']


def test_screen_checks_the_last_budgeted_observation(monkeypatch):
    slices = []
    monkeypatch.setattr(guest, 'run', lambda debug, ms: slices.append(ms))
    def read(*args):
        title = 'Open Window' if len(slices) == 10 else 'Starting'
        return title.ljust(2000).encode('utf-16-le')
    monkeypatch.setattr(guest, 'read', read)
    guest.screen(None, 'Open Window')
    assert sum(slices) == 3500
