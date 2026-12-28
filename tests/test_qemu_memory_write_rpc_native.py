"""One local memory.write request makes an authored COM return the same value."""
import base64
import hashlib
import os

import pytest

from fdisbull.dosbox_rpc import DebuggerError
from fdisbull.project import Project
from support.dos_process_fixture import digest
from test_qemu_dosbox_parity_native import _launch_qemu, _owned_process, parity_inputs


# MOV AX,[0200h] / MOV AH,4Ch / INT 21h. The source initializes DS:0200h to zero.
PROGRAM = bytes.fromhex('a10002 b44c cd21').ljust(0x102, b'\0')


@pytest.mark.skipif(os.environ.get('FDISBULL_REQUIRE_QEMU_CONTROL_RPC') != '1',
                    reason='Requires paired stopped DOS controls')
def test_paired_stopped_write_changes_guest_exit_without_changing_source(tmp_path, parity_inputs):
    assert os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1'
    source = tmp_path / 'WRITE.COM'
    source.write_bytes(PROGRAM)
    outcomes = []
    with Project.create(tmp_path / 'write.fdb', source, image='com') as project:
        project.analyze(max_instructions=16)
        for qemu in (False, True):
            session = (_launch_qemu(project, parity_inputs, tmp_path) if qemu else
                       project.debugger(str(parity_inputs['dosbox']), tmp_path, backend='dosbox'))
            with session as debug:
                owned = _owned_process(debug, qemu=qemu)
                entry = debug.call('state.get_registers')
                assert entry['instruction_pointer'] == '0x00000100'
                ds = entry['segments']['ds']
                address = dict(space='segmented', segment=ds, offset='0x00000200')
                before = debug.call('memory.read', dict(address=address, length=2))
                assert base64.b64decode(before['data_base64'], validate=True) == b'\0\0'
                with pytest.raises(DebuggerError, match='expected_sha256'):
                    debug.call('memory.write', dict(address=address, expected_sha256='0' * 64,
                                                    data_base64='JQA='))
                assert base64.b64decode(debug.call('memory.read', dict(
                    address=address, length=2))['data_base64'], validate=True) == b'\0\0'
                changed = debug.call('memory.write', dict(
                    address=address, expected_sha256=before['sha256'], data_base64='JQA='))
                assert changed['session_id'] == debug.session_id
                assert changed['byte_count'] == 2
                assert changed['before_sha256'] == before['sha256']
                assert changed['after_sha256'] == hashlib.sha256(b'\x25\0').hexdigest()
                after = debug.call('memory.read', dict(address=address, length=2))
                assert base64.b64decode(after['data_base64'], validate=True) == b'\x25\0'
                assert changed['state_revision'] == after['state_revision']
                operation = debug.call('execution.continue')
                done = debug.call('execution.wait', dict(operation_id=operation['operation_id'],
                                                         timeout_ms=5000))
                assert done['state'] == 'exited' and done['stop_reason']['kind'] == 'guest_exit'
                reason = done['stop_reason']['guest_exit']
                outcomes.append(reason['code' if qemu else 'requested_exit_code'])
            assert owned.poll() == 0 and source.read_bytes() == PROGRAM
    assert outcomes == [37, 37]
    assert digest(parity_inputs['boot_image']) == parity_inputs['boot_sha256']
