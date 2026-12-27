"""Real QEMU DOS session and project, with stopped native boundary peers."""
import base64
import hashlib

import pytest

from fdisbull.qemu_memory_rpc import memory_rpc
from fdisbull.qemu_session_revision import session_revision
from test_qemu_dos_source_admission import owned
from test_qemu_runtime_memory import ram


DATA = b'\x00\xff\x7f'
REQUEST = dict(address=dict(space='linear', offset='0x000181ab'), length=3)


@pytest.fixture
def real(ram):
    ram.peer.mode = 'real'
    ram.peer.cpu.update(cs=0x1800, cs_base=0x18000, cs_limit=65535, cs_attributes=0x9b, ip=0x100)
    ram.peer.memory_regions.append((0x181ab, DATA))
    return ram


@pytest.mark.parametrize('space', ['linear', 'physical', 'segmented'])
def test_read_keeps_address_transport_owner_and_native_evidence(real, space):
    s = real.session
    before = session_revision(s.vm).snapshot()
    address = (dict(space=space, segment='0x180a', offset='0x0000010b') if space == 'segmented'
               else dict(space=space, offset='0x000181ab'))
    result = memory_rpc(s, dict(address=address, length=3, view='ram'))
    target = 'physical' if space == 'physical' else 'virtual'
    assert real.peer.reads == [(0x181ab, 3, target)]
    assert result['address'] == (dict(space=space, segment='0x180A', offset='0x0000010B')
                                 if space == 'segmented' else dict(space=space, offset='0x000181AB'))
    assert result['native_result'] == dict(context='machine', address='0x181ab', space=target,
                                           hex=DATA.hex(), length=3)
    assert result['observation_address_context']['cpu_mode'] == 'real'
    assert result['byte_count'] == 3
    assert result['sha256'] == hashlib.sha256(DATA).hexdigest()
    assert base64.b64decode(result['data_base64'], validate=True) == DATA
    assert result['capture_epoch'] == s._runtime_epoch
    assert before == session_revision(s.vm).snapshot() == {key: result[key] for key in before}
    assert not real.writes


@pytest.mark.parametrize('changes', [
    *[dict(length=n) for n in (None, False, True, 0, -1, 65537, '3', 3.0)],
    *[dict(view=v) for v in ('execute', 'fetch', 'physical', None)],
    dict(expected_hex='00'), dict(address=0), dict(address={'space': 'linear'}),
    *[dict(address=dict(space='linear', offset=n)) for n in
      ('0x100', '0X00000001', '0x000g0000', 256, True, '0x0009fffe', '0xffffffff')],
    *[dict(address=dict(space=space, offset='0x00000100', segment='0x1800'))
      for space in ('linear', 'physical', 'selector', 'virtual')],
    dict(address=dict(space='segmented', segment='0x100', offset='0x00000100')),
    dict(address=dict(space='segmented', segment='0x0000', offset='0x0000fffe')),
    dict(address=dict(space='segmented', segment='0xffff', offset='0x00000010')),
    dict(address=dict(space='physical', offset='0x000a0000')),
])
def test_request_rejected_before_guest_observation(real, changes):
    with pytest.raises(ValueError):
        memory_rpc(real.session, dict(REQUEST, **changes))
    assert not real.peer.reads and not real.peer.register_reads and not real.peer.qmp_calls


def test_exact_segment_and_conventional_limit(real):
    result = memory_rpc(real.session, dict(address=dict(space='segmented', segment='0x9000',
                                                        offset='0x00000000'), length=65536))
    assert real.peer.reads == [(0x90000, 65536, 'virtual')]
    assert base64.b64decode(result['data_base64'], validate=True) == bytes(65536)


@pytest.mark.parametrize('fault', ['protected', 'running', 'stale', 'layer', 'source', 'paged'])
def test_context_refused_before_ram(real, fault):
    s = real.session
    if fault == 'protected':
        real.peer.mode = 'protected'
    elif fault == 'running':
        real.peer.running = True
    elif fault == 'stale':
        s._runtime_epoch = 'stale'
    elif fault == 'layer':
        s._layer_active = True
    elif fault == 'source':
        s.metadata['source_sha256'] = '0' * 64
    else:
        monitor = real.peer.monitor
        real.peer.monitor = lambda: monitor().replace('CR0=00000000', 'CR0=80000000')
    with pytest.raises(ValueError):
        memory_rpc(s, REQUEST)
    assert not real.peer.reads


@pytest.mark.parametrize('fault', ['short', 'cpu', 'epoch', 'socket', 'revision'])
def test_drift_or_incomplete_read_does_not_publish_or_retry(real, fault):
    def change(peer, address, length, space, data):
        if fault == 'short':
            return data[:-1]
        if fault == 'cpu':
            peer.cpu['ip'] += 1
        elif fault == 'epoch':
            real.session._runtime_epoch = 'other'
        elif fault == 'socket':
            peer.socket = object()
        else:
            session_revision(real.session.vm).effect()
        return data

    real.peer.on_memory = change
    with pytest.raises(ValueError):
        memory_rpc(real.session, REQUEST)
    assert real.peer.reads == [(0x181ab, 3, 'virtual')]


def test_replacement_between_observations_never_receives_read(real):
    real.peer.on_monitor = lambda peer: setattr(peer, 'socket', object())
    with pytest.raises(ValueError, match='owner'):
        memory_rpc(real.session, REQUEST)
    assert not real.peer.reads


def test_new_deadline_between_observations_stops_before_read(real):
    real.peer.on_monitor = lambda peer: setattr(peer, 'operation_deadline', 0)
    with pytest.raises(TimeoutError):
        memory_rpc(real.session, REQUEST)
    assert not real.peer.reads
