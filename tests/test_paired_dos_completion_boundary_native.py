"""The same resident COM can be the selected program or its EXEC child."""
import os
import shutil
import struct

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import digest, nested_exec, prepare_dos_baseline, resident_com
from test_qemu_dosbox_parity_native import (
    _ip, _launch_qemu, _memory_bytes, _owned_process, _word, parity_inputs,
)
from test_qemu_scene_act_native import stored_script


def _barrier(debug, qemu, psp, ip):
    # Project addresses for DOSBox-X, owned machine addresses for QEMU.
    base = 16 * psp + 0x100 if qemu else debug.static_base
    # The selected TSR interrupt has less than 15 bytes of mapped lookahead.
    point = debug.breakpoint(base + ip - 0x100, **({} if qemu else {'view': 'execute'}))
    result = debug.run(timeout_ms=5000, **({} if qemu else {'fast_forward': True}))
    assert result['outcome'] == 'breakpoint' and not result['timed_out'], result
    assert result['stop']['trigger'] == 'breakpoint' and 'guest_exit' not in result['stop']
    assert 'guest_exit' not in result['session']['stop_reason']
    regs = debug.registers()
    assert (_word(regs, 'cs'), _ip(regs)) == (psp, ip)
    if qemu:
        selected = debug.dos_process_info()
        assert selected['state'] == 'active' and selected['termination'] is None
        assert int(str(selected['psp_segment']), 0) == psp
    debug.delete_breakpoint(point['breakpoint_id'])
    return regs


def _child_return(debug, qemu, psp, parent, symbols, resident):
    # Stop on EXEC itself, and again on the first parent instruction after
    # DOS returns. No parent code has fetched or interpreted the status yet.
    signature = bytes.fromhex('b8004bcd21')
    assert parent.count(signature) == 1
    execute = 0x100 + parent.index(signature) + 3
    pre = _barrier(debug, qemu, psp, execute)
    assert _word(pre, 'ax', 'eax', 'rax') == 0x4b00

    def read(address, length):
        return _memory_bytes(debug, address, length, qemu=qemu)

    vector = resident['interrupt'] * 4
    marker = 16 * psp + symbols['marker_ip']
    status = 16 * psp + symbols['child_status_ip']
    old = read(vector, 4)
    assert read(marker, 2) == read(status, 2) == bytes(2)
    _barrier(debug, qemu, psp, execute + 2)
    assert read(marker, 2) == read(status, 2) == bytes(2)
    pointer = read(vector, 4)
    assert pointer != old
    offset, child = struct.unpack('<HH', pointer)
    assert child > 1 and child != psp and offset == resident['handler_ip']
    assert read(child * 16 + offset, len(resident['handler'])) == resident['handler']
    resumed = _barrier(debug, qemu, psp, symbols['after_child_ip'])
    assert _word(resumed, 'ax', 'eax', 'rax') == 0x6a5b
    assert read(marker, 2) == b'\xef\xbe'
    code, kind = read(status, 2)
    assert kind == 3
    if resident['exit_code'] is not None:
        assert code == resident['exit_code']


def _mismatch(project, debug, qemu, psp, *, resident, code):
    # Deliberately request the other terminal category. The report must retain
    # the real stop and must not dispatch even a passive suffix.
    actual, wrong = ('guest_tsr', 'guest_exit') if resident else ('guest_exit', 'guest_tsr')
    backend = 'qemu-dos' if qemu else 'dosbox'
    run = dict(op='run', expect=wrong, timeout_ms=5000)
    if not qemu:
        run['fast_forward'] = True
    doc = dict(format='fdisbull-script-1', steps=[run, dict(op='registers')])
    if qemu:
        doc['backend'] = backend
    saved = project.debug_save_script(backend + '-opposite.json', doc)
    report = debug.script(script_id=saved['script_id'], timeout_ms=12000)
    assert not report['ok'] and report['completed_steps'] == 0, report
    assert report['requested_steps'] == 2 and len(report['steps']) == 1
    assert report['error']['message'] == f'Run expected {wrong}, observed {actual}'
    result = report['steps'][0]['result']
    assert result['outcome'] == result['stop']['trigger'] == actual
    assert not result['timed_out'] and result['stop']['context'] == 'dos-process'
    assert result['stop']['instruction_completed'] is None
    info = result['session']['stop_reason']['guest_exit']
    assert info == result['stop']['guest_exit'] and info['resident'] is resident
    if qemu:
        process = debug.dos_process_info()
        assert result['session']['state'] == 'stopped'
        assert process == result['process'] and process['termination'] == info
        assert process['state'] == ('resident' if resident else 'exited')
        assert int(str(info['psp_segment']), 0) == psp
        observed_code = info['code']
    else:
        assert result['session']['state'] == 'exited'
        assert debug.status()['last_stop']['guest_exit'] == info
        assert int(info['psp'], 16) == psp
        observed_code = info['requested_exit_code']
    if code is not None:  # Legacy INT 27h does not specify a return code.
        assert observed_code == code
    return saved, doc, report


@pytest.mark.parametrize('interrupt27', [False, True], ids=['ah31', 'int27'])
@pytest.mark.parametrize('nested', [False, True], ids=['selected-resident', 'nested-resident'])
def test_selected_completion_boundary(tmp_path, parity_inputs, interrupt27, nested):
    code, resident = resident_com(interrupt27=interrupt27)
    game = tmp_path / 'game'
    game.mkdir()
    runtime = parity_inputs
    if nested:
        nasm = os.environ.get('NASM') or shutil.which('nasm')
        if not nasm:
            if os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1':
                pytest.fail('Nested EXEC requires NASM')
            pytest.skip('Set NASM for nested EXEC')
        selected, symbols = nested_exec(tmp_path, nasm, resident=True)
        (game / 'RESIDENT.COM').write_bytes(code)
        boot = tmp_path / 'nested'
        boot.mkdir()
        disk = prepare_dos_baseline(runtime['boot_image'], boot / 'baseline.img', runtime['mcopy'],
                                    extra_files={'RESIDENT.COM': code})
        runtime = dict(runtime, boot=disk)
    else:
        selected = code
    target = game / 'TARGET.COM'
    target.write_bytes(selected)
    database = tmp_path / 'boundary.fdb'
    reports = []
    with Project.create(database, target, image='com') as project:
        project.analyze(max_instructions=128)
        for qemu in (False, True):
            session = (_launch_qemu(project, runtime, game) if qemu else
                       project.debugger(str(runtime['dosbox']), game, backend='dosbox'))
            with session as debug:
                owner = _owned_process(debug, qemu=qemu)
                initial = debug.registers()
                psp = _word(initial, 'ds')
                assert psp == _word(initial, 'cs') and _ip(initial) == 0x100
                if nested:
                    _child_return(debug, qemu, psp, selected, symbols, resident)
                else:
                    instruction = b'\xcd\x27' if interrupt27 else b'\xcd\x21'
                    entry = 0x100 + code.rindex(instruction)
                    regs = _barrier(debug, qemu, psp, entry)
                    if not interrupt27:
                        assert _word(regs, 'ax', 'eax', 'rax') == 0x3100 | resident['exit_code']
                reports.append(_mismatch(project, debug, qemu, psp, resident=not nested,
                                         code=17 if nested else resident['exit_code']))
            assert owner.poll() == 0
    with Project(database) as reopened:
        for saved, doc, report in reports:
            stored_script(reopened, saved, doc, report)
    assert target.read_bytes() == selected
    if nested:
        assert (game / 'RESIDENT.COM').read_bytes() == code
    assert digest(runtime['boot']['image']) == runtime['boot']['prepared_sha256']
    assert digest(runtime['boot_image']) == runtime['boot_sha256']
