"""An authored COM reads the same edited full register on both DOS owners."""
import os

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import digest
from test_qemu_dosbox_parity_native import _launch_qemu, _owned_process, parity_inputs


PROGRAM = bytes.fromhex('b4 4c cd 21')  # MOV AH,4Ch; INT 21h


@pytest.mark.skipif(os.environ.get('FDISBULL_REQUIRE_QEMU_CONTROL_RPC') != '1',
                    reason='Requires paired stopped DOS controls')
def test_paired_general_register_setter_controls_guest_exit(tmp_path, parity_inputs):
    assert os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1'
    source = tmp_path / 'SETREG.COM'
    source.write_bytes(PROGRAM)
    outcomes = []
    with Project.create(tmp_path / 'setreg.fdb', source, image='com') as project:
        project.analyze(max_instructions=8)
        for qemu in (False, True):
            session = (_launch_qemu(project, parity_inputs, tmp_path) if qemu else
                       project.debugger(str(parity_inputs['dosbox']), tmp_path, backend='dosbox'))
            with session as debug:
                owned = _owned_process(debug, qemu=qemu)
                entry = debug.call('state.get_registers')
                assert entry['instruction_pointer'] == '0x00000100'
                changed = debug.call('state.set_register', dict(register='EAX', value=37))
                assert changed['completed'] and changed['session_id'] == debug.session_id
                after = debug.call('state.get_registers')
                assert after['general']['eax'] == '0x00000025'
                operation = debug.call('execution.continue')
                done = debug.call('execution.wait', dict(operation_id=operation['operation_id'],
                                                         timeout_ms=5000))
                assert done['state'] == 'exited' and done['stop_reason']['kind'] == 'guest_exit'
                reason = done['stop_reason']['guest_exit']
                outcomes.append(reason['code' if qemu else 'requested_exit_code'])
            assert owned.poll() == 0 and source.read_bytes() == PROGRAM
    assert outcomes == [37, 37]
    assert digest(parity_inputs['boot_image']) == parity_inputs['boot_sha256']
