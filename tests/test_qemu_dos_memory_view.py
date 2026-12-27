"""The optional static view maps an entire DOS image interval before reading RAM."""
import base64
import hashlib

import pytest

from fdisbull.debug_errors import DebuggerError
from test_qemu_dos_async_resume import owned
from test_qemu_register_rpc import mapped_registers
from test_qemu_dos_project_breakpoint import source


@pytest.mark.parametrize('form', ['linear', 'split', 'combined'])
def test_static_memory_reads_current_bytes_at_the_selected_project_site(source, form):
    s, p = source.session, source.peer
    cs = (source.base-0x100)//16
    params = {'linear':dict(address=source.base+1), 'split':dict(address=hex(source.base+1), cs=cs),
              'combined':dict(address=f'{cs:04x}:0101')}[form]
    data = b'\x70\x80\xfe'
    p.ram[0x20101:0x20104] = data
    before = s.vm.session_revision.snapshot()
    result = s.memory(view='static', length=3, **params)
    assert result['hex'] == data.hex() and result['byte_count'] == 3
    assert base64.b64decode(result['data_base64'], validate=True) == data
    assert result['sha256'] == hashlib.sha256(data).hexdigest()
    assert result['project_address'] == hex(source.base+1)
    assert result['view'] == 'ram' and result['address_view'] == 'static'
    assert result['address'] == dict(space='linear', offset='0x00020101')
    assert result['native_result'] == dict(context='machine', address='0x20101', length=3,
                                           space='virtual', hex=data.hex())
    assert result['capture_epoch'] == s._runtime_epoch
    assert before == s.vm.session_revision.snapshot() and before.items() <= result.items()
    assert [(a, n, space) for a, n, space, _ in p.reads if a >= 0x20100] == [(0x20101, 3, 'virtual')]
    assert not p.requests


def test_native_address_space_is_unchanged(source):
    s, p = source.session, source.peer
    for descriptor in ({}, {'space':'virtual'}, {'space':'physical', 'view':'native'}):
        space = descriptor.get('space', 'physical')
        value = s.memory(source.base, length=3, **descriptor)
        assert value == dict(context='machine', address=hex(source.base), space=space,
                             length=3, hex=bytes(p.ram[source.base:source.base+3]).hex())
    assert not source.register_reads and not p.requests


@pytest.mark.parametrize('fault', ['before', 'partial', 'truncated', 'overlap', 'length', 'large',
                                   'boolean', 'negative', 'wrong-selector', 'layer', 'task', 'v86',
                                   'physical', 'virtual', 'unknown-view', 'stale', 'retired'])
def test_static_memory_admission_never_reads_unresolved_target_bytes(source, fault):
    s, p = source.session, source.peer
    args = dict(address=source.base, view='static', length=6)
    ranges = s._process['source_mapping']['live_ranges']
    if fault == 'before':
        args['address'] -= 1
    elif fault == 'partial':
        ranges[0]['length'] = 5
    elif fault == 'truncated':
        args['length'] = 7
    elif fault == 'overlap':
        ranges.append(dict(runtime_address=0x20103, length=2, project_address=source.base+3))
    elif fault == 'layer':
        s._layer_active = ['changed']
    elif fault == 'task':
        s._dos_task_binding = {'active': True}
    elif fault == 'v86':
        s._process['v86_context'] = {'cpu_mode':'v86'}
    elif fault == 'stale':
        s._runtime_epoch += '-expired'
    elif fault == 'retired':
        s._process['source_mapping']['live'] = False
    elif fault == 'wrong-selector':
        args['cs'] = 0xfffe
    elif fault == 'unknown-view':
        args['view'] = 'project'
    elif fault in ('physical','virtual'):
        args['space'] = fault
    else:
        args['length'] = {'length':0,'large':65537,'boolean':True,'negative':-1}[fault]
    with pytest.raises((DebuggerError, ValueError)):
        s.memory(**args)
    assert not any(a >= 0x20100 for a, *_ in p.reads) and not p.requests
    assert not s.closed


@pytest.mark.parametrize('fault', ['range', 'parent', 'layer', 'allocation'])
def test_control_change_during_psp_check_prevents_the_data_read(source, fault):
    s, p = source.session, source.peer
    def change(addr, count):
        if addr != 0x20000:
            return
        if fault == 'range':
            s._process['source_mapping']['live_ranges'].clear()
        elif fault == 'parent':
            s._process['parent_psp_segment'] += 1
        elif fault == 'layer':
            s._layer_exec = ['late']
        else:
            s._process['allocation']['end'] -= 32
    p.on_memory = change
    with pytest.raises((ValueError, DebuggerError)):
        s.memory(source.base, length=6, view='static')
    assert any(addr == 0x20000 for addr, *_ in p.reads)
    assert all(addr != 0x20100 for addr, *_ in p.reads)
    assert not p.requests and not s.closed


@pytest.mark.parametrize('fault', ['mapping', 'revision', 'channel', 'parent', 'process', 'epoch'])
def test_static_memory_does_not_retry_uncertain_reads(source, fault):
    s, p = source.session, source.peer
    original = p.socket
    def drift(addr, count):
        if addr != 0x20100:
            return
        if fault == 'mapping':
            s._process['source_mapping']['live_ranges'][0]['length'] = 2
        elif fault == 'revision':
            s.vm.session_revision.effect()
        elif fault == 'channel':
            p.socket = object()
        elif fault == 'parent':
            s._process['parent_psp_segment'] ^= 1
        elif fault == 'process':
            s._process = dict(s._process)
        else:
            s._runtime_epoch += '-other'
    p.on_memory = drift
    try:
        with pytest.raises((ValueError, DebuggerError)):
            s.memory(source.base, length=6, view='static')
        assert sum(addr == 0x20100 for addr, *_ in p.reads) == 1 and not p.requests
    finally:
        p.socket = original
