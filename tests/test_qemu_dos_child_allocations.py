"""Recognize direct DOS child allocations independently of the stopped segment registers."""
import struct

import pytest

from fdisbull.debug_errors import DebuggerError
from test_qemu_register_rpc import mapped_registers, owned


def children(peer):
    # Initial process MCB is at 1fff, size 1000. A child has its own
    # primary block, an environment allocation and a now-free neighbor.
    peer.ram[0x1fff0:0x1fff5] = struct.pack('<BHH', ord('M'), 0x2000, 0x100)
    peer.ram[0x2002e:0x20032] = struct.pack('<HH', 0xf00, 0x2000)
    peer.ram[0x21000:0x21005] = struct.pack('<BHH', ord('M'), 0, 0xeff)
    for mcb, owner, size, kind in [(0x3000, 0x3001, 0x20, 'M'),
                                   (0x3021, 0x3001, 0x10, 'M'),
                                   (0x3032, 0, 0x20, 'Z')]:
        peer.ram[16*mcb:16*mcb+5] = struct.pack('<BHH', ord(kind), owner, size)
        start = 16 * (mcb + 1)
        peer.ram[start:start+2] = b'\xcd\x20'
        peer.ram[start+0x16:start+0x18] = struct.pack('<H', 0x2000)


def test_stopped_child_candidates_do_not_use_ds_or_adopt_child_ownership(mapped_registers):
    s, p = mapped_registers.session, mapped_registers.peer
    children(p)
    default = s.dos_process_info()
    assert 'child_allocations' not in default and mapped_registers.register_reads == 0
    found = s.dos_process_info(include_children=True)
    assert found['psp_segment'] == default['psp_segment'] == 0x2000
    child, = found['child_allocations']
    assert child == dict(psp_segment=0x3001, parent_psp_segment=0x2000,
                         mcb_segment=0x3000, paragraphs=0x20)
    assert mapped_registers.register_reads == 1 and not p.requests
    child['psp_segment'] = 0
    assert s.dos_process_info() == default
    assert s.dos_process_info(include_children=True)['child_allocations'][0]['psp_segment'] == 0x3001


@pytest.mark.parametrize('change', ['freed', 'parent', 'signature', 'too-small'])
def test_child_link_requires_a_current_primary_psp(mapped_registers, change):
    s, p = mapped_registers.session, mapped_registers.peer
    children(p)
    if change == 'freed':
        p.ram[0x30001:0x30003] = bytes(2)
    elif change == 'parent':
        p.ram[0x30026] ^= 1
    elif change == 'signature':
        p.ram[0x30010] ^= 1
    else:
        p.ram[0x30000:0x30005] = struct.pack('<BHH', ord('Z'), 0x3001, 0xf)
    assert s.dos_process_info(include_children=True)['child_allocations'] == []


@pytest.mark.parametrize('fault', ['broken-chain', 'layer', 'wrong-parent', 'epoch', 'closed'])
def test_uncertain_child_source_never_returns_a_partial_list(mapped_registers, fault, monkeypatch):
    s, p = mapped_registers.session, mapped_registers.peer
    children(p)
    if fault == 'broken-chain':
        p.ram[0x30320] = 0
    elif fault == 'layer':
        monkeypatch.setattr(s, '_layer_active', ['layer'], raising=False)
    elif fault == 'wrong-parent':
        p.ram[0x20016] ^= 1
    elif fault == 'closed':
        s._process['state'] = 'exited'
    else:
        s._runtime_epoch = 'changed'
    with pytest.raises((DebuggerError, ValueError)):
        s.dos_process_info(include_children=True)
    assert not p.requests


@pytest.mark.parametrize('change', ['revision', 'mapping', 'epoch'])
def test_child_scan_refuses_change_during_psp_read(mapped_registers, change):
    s, p = mapped_registers.session, mapped_registers.peer
    children(p)
    hits = []

    def drift(address, length):
        if address != 0x30010:
            return
        hits.append(address)
        if change == 'revision':
            s.vm.session_revision.effect()
        elif change == 'mapping':
            s._process['source_mapping']['live_ranges'].clear()
        else:
            s._runtime_epoch += '-stale'
    p.on_memory = drift
    with pytest.raises((DebuggerError, ValueError)):
        s.dos_process_info(include_children=True)
    assert hits == [0x30010] and not p.requests and not s.closed


@pytest.mark.parametrize('invalid', [1, None, 'yes', {}])
def test_include_children_is_boolean(mapped_registers, invalid):
    with pytest.raises(ValueError, match='include_children'):
        mapped_registers.session.dos_process_info(include_children=invalid)
    assert mapped_registers.register_reads == 0 and not mapped_registers.peer.reads
