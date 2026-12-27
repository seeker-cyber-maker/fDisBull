"""Guarded local DOS memory edits with real session and authored native peers."""
import base64
import hashlib

import pytest

from fdisbull.dosbox_rpc import DebuggerError
from test_qemu_runtime_memory import ram
from test_qemu_dos_source_admission import owned
import test_qemu_runtime_memory as runtime_fixture


ADDRESS = dict(space='linear', offset='0x000181AB')
BEFORE = b'\x00\xff\x7f'
AFTER = b'\x25\x00\x7f'


@pytest.fixture
def writable(ram, monkeypatch):
    monkeypatch.setattr(runtime_fixture, 'ADDRESS', 0x181ab)
    ram.session._channel = object()
    ram.ram[:3] = BEFORE
    ram.peer.mode = 'real'
    ram.peer.cpu.update(cs=0x1800, cs_base=0x18000, cs_limit=65535,
                        cs_attributes=0x9b, ip=0x100)
    return ram


def request(**changes):
    params = dict(address=ADDRESS, expected_sha256=hashlib.sha256(BEFORE).hexdigest(),
                  data_base64=base64.b64encode(AFTER).decode('ascii'))
    return dict(params, **changes)


def test_guarded_write_and_readback_share_one_stopped_owner(writable):
    s = writable.session
    previous = s.call('memory.read', dict(address=ADDRESS, length=3))
    assert base64.b64decode(previous['data_base64'], validate=True) == BEFORE
    result = s.call('memory.write', request(session_id=s.session_id))
    assert result['session_id'] == s.session_id
    assert result['address'] == ADDRESS and result['byte_count'] == 3
    assert result['before_sha256'] == previous['sha256']
    assert result['after_sha256'] == hashlib.sha256(AFTER).hexdigest()
    assert result['capture_epoch'] == s._runtime_epoch
    assert writable.writes == [(0x181ab, AFTER, 'virtual')]
    after = s.call('memory.read', dict(address=ADDRESS, length=3))
    assert base64.b64decode(after['data_base64'], validate=True) == AFTER
    assert after['state_revision'] == result['state_revision']
    assert not writable.closed


def test_stale_expected_hash_refuses_before_guest_write(writable):
    with pytest.raises(DebuggerError, match='expected_sha256'):
        writable.session.call('memory.write', request(expected_sha256='0' * 64))
    assert not writable.writes and not writable.closed


@pytest.mark.parametrize('changes', [
    dict(data_base64=''), dict(data_base64='!'), dict(data_base64='AA==AA=='),
    dict(data_base64=base64.b64encode(bytes(65537)).decode('ascii')),
    dict(expected_sha256=None), dict(expected_sha256='0' * 63),
    dict(expected_sha256='z' * 64), dict(view='execute'),
    dict(address=dict(space='physical', offset='0x000A0000')),
])
def test_invalid_request_refuses_before_native_io(writable, changes):
    with pytest.raises(ValueError):
        writable.session.call('memory.write', request(**changes))
    assert not writable.writes and not writable.peer.reads and not writable.closed


@pytest.mark.parametrize('fault', ['protected', 'running', 'layer', 'epoch'])
def test_invalid_context_refuses_before_write(writable, fault):
    if fault == 'protected':
        writable.peer.mode = 'protected'
    elif fault == 'running':
        writable.peer.running = True
    elif fault == 'layer':
        writable.session._layer_active = True
    else:
        writable.session._runtime_epoch = 'foreign'
    with pytest.raises(ValueError):
        writable.session.call('memory.write', request())
    assert not writable.writes


def test_foreign_session_refuses_before_native_io(writable):
    with pytest.raises(ValueError, match='session'):
        writable.session.call('memory.write', request(session_id='foreign'))
    assert not writable.writes and not writable.peer.reads


@pytest.mark.parametrize('fault', ['timeout', 'corrupt', 'epoch'])
def test_dispatched_write_with_unknown_result_quarantines_without_retry(writable, fault):
    if fault == 'epoch':
        writable.after_write = writable.session._advance_epoch
    else:
        writable.write_fault = fault
    with pytest.raises((TimeoutError, DebuggerError, ValueError)):
        writable.session.call('memory.write', request())
    assert len(writable.writes) == 1
    assert writable.closed
    assert writable.session.vm._fdisbull_control_quarantine == 'uncertain DOS memory write'
