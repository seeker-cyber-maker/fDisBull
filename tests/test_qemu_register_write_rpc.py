"""Guarded local DOS full general register edit on a real session boundary."""
from copy import deepcopy

import pytest

from fdisbull.dosbox_rpc import DebuggerError
from test_qemu_dos_async_resume import owned
from test_qemu_register_rpc import _BANK, _MONITOR


@pytest.fixture
def writable(owned, monkeypatch):
    peer = owned.peer
    bank = deepcopy(_BANK)
    bank.update(cs='0x2000', ss='0x2000', esp='0xfffe', eip='0x100',
                cr0='0x10', cr3='0x0', cr4='0x0')
    original_call = peer.call
    writes = []

    def call(command, *args, **kwargs):
        result = original_call(command, *args, **kwargs)
        return _MONITOR if command == 'human-monitor-command' else result

    def set_register(name, value):
        writes.append((name, value))
        bank[name] = hex(value)

    monkeypatch.setattr(peer, 'call', call)
    monkeypatch.setattr(peer, 'registers', lambda: dict(bank))
    peer.register_description = [dict(name=name, size=4) for name in bank]
    monkeypatch.setattr(peer, 'set_register', set_register, raising=False)
    owned.writes = writes
    owned.bank = bank
    return owned


def test_full_general_register_write_uses_native_guard_and_readback(writable):
    session = writable.session
    result = session.call('state.set_register', dict(register='EAX', value=37,
                                                     session_id=session.session_id))
    assert result['completed'] and result['session_id'] == session.session_id
    assert result['register'] == 'EAX' and result['value'] == 37
    assert result['before'] == '0x89ABCDEF' and result['after'] == '0x00000025'
    assert writable.writes == [('eax', 37)]
    assert session.call('state.get_registers')['general']['eax'] == '0x00000025'
    assert not writable.closed


@pytest.mark.parametrize('params', [
    {}, dict(register='AX', value=37), dict(register='CS', value=37),
    dict(register='EIP', value=0x100), dict(register='FLAGS', value=0x202),
    dict(register='eax', value=37), dict(register='EAX', value=True),
    dict(register='EAX', value='37'), dict(register='EAX', value=-1),
    dict(register='EAX', value=1 << 32), dict(register='EAX', value=37, expected=0),
])
def test_invalid_request_refuses_before_native_io(writable, params):
    with pytest.raises(ValueError):
        writable.session.call('state.set_register', params)
    assert not writable.writes and not writable.peer.commands and not writable.closed


@pytest.mark.parametrize('fault', ['running', 'epoch', 'protected'])
def test_ambiguous_context_refuses_before_write(writable, fault):
    if fault == 'running':
        writable.peer.running = True
    elif fault == 'epoch':
        writable.session._runtime_epoch = 'foreign'
    else:
        call = writable.peer.call
        writable.peer.call = lambda command, *a, **kw: (
            _MONITOR.replace('CR0=00000010', 'CR0=00000011')
            if command == 'human-monitor-command' else call(command, *a, **kw))
    with pytest.raises((ValueError, DebuggerError)):
        writable.session.call('state.set_register', dict(register='EAX', value=37))
    assert not writable.writes


def test_foreign_session_refuses_before_native_io(writable):
    with pytest.raises(ValueError, match='session'):
        writable.session.call('state.set_register', dict(register='EAX', value=37,
                                                         session_id='foreign'))
    assert not writable.writes and not writable.peer.commands


def test_native_expected_value_guard_refuses_stale_observation(writable, monkeypatch):
    session = writable.session
    write = session.write_registers

    def drift(edits):
        writable.bank['eax'] = '0x7'
        return write(edits)

    monkeypatch.setattr(session, 'write_registers', drift)
    with pytest.raises(DebuggerError, match='guard'):
        session.call('state.set_register', dict(register='EAX', value=37))
    assert not writable.writes and writable.closed


@pytest.mark.parametrize('fault', ['timeout', 'epoch'])
def test_uncertain_dispatched_write_quarantines_original_machine(writable, monkeypatch, fault):
    peer, session = writable.peer, writable.session

    def set_register(name, value):
        writable.writes.append((name, value))
        writable.bank[name] = hex(value)
        if fault == 'timeout':
            raise TimeoutError('Acknowledgement lost after register write')
        session._advance_epoch()

    monkeypatch.setattr(peer, 'set_register', set_register, raising=False)
    with pytest.raises((TimeoutError, DebuggerError, ValueError)):
        session.call('state.set_register', dict(register='EAX', value=37))
    assert writable.writes == [('eax', 37)]
    assert writable.closed
    assert writable.vm._fdisbull_control_quarantine == 'uncertain DOS register write'
