"""Paired public memory RPCs against an authored, self-modifying data word."""
import base64
import hashlib
import os

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import digest
from test_qemu_dosbox_parity_native import (
    _com_fixture, _ip, _launch_qemu, _owned_process, _word, parity_inputs,
)

pytestmark = pytest.mark.skipif(os.environ.get('FDISBULL_REQUIRE_QEMU_CONTROL_RPC') != '1',
                                reason='Opt in to paired QEMU DOS control RPCs')


def _read_word(debug, cs, expected, *, qemu):
    linear = 16 * cs + 0x120
    revisions = []
    for space in ('segmented', 'linear', 'physical'):
        address = (dict(space=space, segment=f'0x{cs:04x}', offset='0x00000120')
                   if space == 'segmented' else dict(space=space, offset=f'0x{linear:08x}'))
        result = debug.call('memory.read', dict(address=address, length=2))
        assert result['session_id'] == debug.session_id
        assert result['byte_count'] == 2
        assert result['address'] == {k: '0x' + v[2:].upper() if k != 'space' else v
                                     for k, v in address.items()}
        assert base64.b64decode(result['data_base64'], validate=True) == expected
        assert result['sha256'] == hashlib.sha256(expected).hexdigest()
        revisions.append(result['state_revision'])
        if qemu:
            assert result['state_revision_scope'] == 'cooperative-session-control-v1'
            assert result['observation_address_context']['paging_enabled'] is False
            assert result['native_result'] == dict(
                context='machine', address=hex(linear), length=2, hex=expected.hex(),
                space='physical' if space == 'physical' else 'virtual')
    assert len(set(revisions)) == 1
    return revisions[0]


def _observe(project, runtime, directory, *, qemu):
    session = (_launch_qemu(project, runtime, directory) if qemu
               else project.debugger(str(runtime['dosbox']), directory, backend='dosbox'))
    with session as debug:
        owned = _owned_process(debug, qemu=qemu)
        initial = debug.registers()
        assert _ip(initial) == 0x100
        cs = _word(initial, 'cs')
        assert cs == _word(initial, 'ds')
        if qemu:
            params = dict(address=dict(space='linear', offset=f'0x{cs * 16 + 0x120:08x}'), length=2)
            for invalid in (dict(session_id='stale'), dict(view='execute'), dict(length=65537)):
                with pytest.raises(ValueError):
                    debug.call('memory.read', dict(params, **invalid))
            assert _ip(debug.registers()) == 0x100
        before = _read_word(debug, cs, b'\x90\x90', qemu=qemu)
        base = 16 * cs + 0x100 if qemu else debug.static_base
        point = debug.breakpoint(base + 10)
        result = debug.run(timeout_ms=5000, **({} if qemu else {'fast_forward': True}))
        assert result['outcome'] == 'breakpoint'
        assert _ip(debug.registers()) == 0x10a
        after = _read_word(debug, cs, b'\x35\x12', qemu=qemu)
        assert after != before
        assert _ip(debug.registers()) == 0x10a
        debug.delete_breakpoint(point['breakpoint_id'])
    assert owned.poll() is not None


def test_paired_raw_memory_read_follows_guest_store_and_preserves_stop(tmp_path, parity_inputs):
    source = tmp_path / 'TARGET.COM'
    source.write_bytes(_com_fixture())
    with Project.create(tmp_path / 'memory.fdb', source, image='com') as project:
        project.analyze(max_instructions=32)
        for qemu in (False, True):
            _observe(project, parity_inputs, tmp_path, qemu=qemu)
            assert source.read_bytes() == _com_fixture()
    assert digest(parity_inputs['boot_image']) == parity_inputs['boot_sha256']
