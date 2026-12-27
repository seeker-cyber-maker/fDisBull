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
