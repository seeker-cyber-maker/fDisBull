"""One shared client and original guest INT33 reads on both local runtimes."""
import os
from pathlib import Path
import struct

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import assemble, digest
from support.qemu_dos_mouse_fixture import prepare_mouse_disk
from test_qemu_clock_budget_native import clock_disk, clock_runtime
from test_qemu_dos_mouse_coordinate_native import _park, _settle_boot_events, coordinate_fixture
from test_qemu_dos_mouse_native import mouse_inputs
from test_qemu_dos_process_native import com_address, launch_options
from test_qemu_dosbox_parity_native import _exit_code, _ip, _owned_process, _word


def _exercise(debug, offsets, qemu):
    if qemu:
        info = debug.dos_process_info()
        locations = {name: com_address(info, offset) for name, offset in offsets.items()}
        methods = debug.call('agent.capabilities')['input']['mouse_rpc']
        assert set(methods) == {'input.mouse.' + k for k in ('state', 'move', 'button')}
    else:
        locations = {name: debug.static_base + offset - 0x100 for name, offset in offsets.items()}

    def park(name):
        _park(debug, locations[name], qemu=qemu)

    def sample(name):
        view = {'space': 'physical'} if qemu else {}
        data = debug.memory(locations[name], length=6, **view)
        return struct.unpack('<HHH', bytes.fromhex(data['hex']))

    rows = {}
    def observe(name):
        result = debug.call('input.mouse.state', dict(session_id=debug.session_id))
        m = result['mouse']
        assert (m['x'], m['y'], m['buttons']) == sample(name)
        assert not m['release_pending']
        if qemu:
            assert m['source_pixel'] == [m['x'] // 2, m['y']]
            assert result['observation']['authority']['complete']
            assert result['observation']['vector_authority']['complete']
        rows[name] = sample(name)
        return result

    def send(method, **params):
        if qemu:
            selector = debug.call('input.mouse.state')
        else:
            selector = debug.screenshot()['metadata']
        response = debug.call('input.mouse.' + method, dict(
            session_id=debug.session_id, mode_id=selector['mode_id'], frame_id=selector['frame_id'], **params))
        assert response['accepted'] and response['delivery'] == 'queued'
        assert response['session_id'] == debug.session_id
        if qemu:
            assert response['guest_consumed'] is None and response['pending_edges']
        return response

    park('ready')
    if qemu:
        _settle_boot_events(debug)
        with pytest.raises(ValueError, match='active retained source raster'):
            debug.call('input.mouse.state')
        debug.video_frame_start()
        assert debug.video_frame_advance()['advance_completed']
        old = observe('origin')
        assert debug.video_frame_advance()['advance_completed']
        stale = dict(session_id=debug.session_id, mode_id=old['mode_id'], frame_id=old['frame_id'])
        with pytest.raises(ValueError, match='STALE_FRAME'):
            debug.call('input.mouse.move', dict(stale, x=160, y=90))
        assert debug.input_state()['pending_edges'] == 0
    else:
        debug.run(guest_ms=75, timeout_ms=5000, fast_forward=True)
    observe('origin')
    motion = send('move', x=160, y=90)
    if qemu:
        assert motion['native_result']['counts'] == [2, 4]
        with pytest.raises(ValueError, match='neutral owned input queue'):
            send('button', button='left', pressed=True)
    park('motion_landed')
    landed = debug.call('input.mouse.state')['mouse']
    assert (landed['x'], landed['y'], landed['buttons']) == (320, 90, 0)
    for name, button, pressed, stop in [
            ('left_press', 'left', True, 'pressed'), ('clip_origin', 'left', False, 'clip_ready'),
            ('right_press', 'right', True, 'clipped'), ('right_release', 'right', False, 'done')]:
        result = send('button', button=button, pressed=pressed)
        if qemu and not pressed:
            assert result['mouse']['release_pending']
        park(stop)
        observe(name)
    if qemu:
        park('alternate_vector')
        with pytest.raises(ValueError, match='resident dispatcher bytes differ'):
            debug.call('input.mouse.state')
        assert debug.input_state()['pending_edges'] == 0
    park('stationary_ready')
    observe('stationary_origin')
    send('button', button='left', pressed=True)
    park('stationary_pressed')
    observe('stationary_press')
    send('button', button='left', pressed=False)
    park('stationary_done')
    observe('stationary_release')
    if qemu:
        park('mode12_ready')
        with pytest.raises(ValueError):
            debug.call('input.mouse.state')
        assert not debug.input_state()['leases']
    result = debug.run(timeout_ms=5000, **({} if qemu else {'fast_forward': True}))
    assert _exit_code(result, qemu=qemu) == 42
    return rows


def test_paired_live_driver_and_guest_mouse_observations(
        tmp_path, clock_runtime, clock_disk, mouse_inputs, record_property):
    dosbox, baseline, binary, code, offsets = coordinate_fixture(tmp_path, clock_runtime, clock_disk, mouse_inputs)
    for label, path in [('source', binary), ('driver', mouse_inputs['driver']), ('dosbox', dosbox),
                        ('qemu', clock_runtime['executable']), ('freedos', clock_disk['image'])]:
        record_property(label + '_sha256', digest(path))
    observed = []
    with Project.create(tmp_path / 'client.fdb', binary, image='com') as project:
        project.analyze(max_instructions=4096)
        for qemu in (False, True):
            exe = clock_runtime['executable'] if qemu else dosbox
            options = launch_options(clock_runtime, baseline, qemu_clock='virtual',
                                     qemu_retrace='precise') if qemu else {'backend': 'dosbox'}
            with project.debugger(str(exe), tmp_path, **options) as debug:
                owner = _owned_process(debug, qemu=qemu)
                observed.append(_exercise(debug, offsets, qemu))
            assert owner.poll() == 0
    assert observed[0] == observed[1] == dict(
        origin=(318, 88, 0), left_press=(320, 90, 1), clip_origin=(320, 90, 0),
        right_press=(320, 90, 2), right_release=(320, 90, 0), stationary_origin=(300, 80, 0),
        stationary_press=(300, 80, 1), stationary_release=(300, 80, 0))
    assert binary.read_bytes() == code and digest(clock_disk['image']) == clock_disk['prepared_sha256']
    record_property('matched_mouse_stops', len(observed[0]))


def test_paired_mouse_query_step_and_pending_store(
        tmp_path, clock_runtime, clock_disk, mouse_inputs, record_property):
    """One INT 33h position query on the same COM, with no host mouse input."""
    _query_case(tmp_path, clock_runtime, clock_disk, mouse_inputs, record_property, paired=True)


@pytest.mark.skipif(os.environ.get('FDISBULL_REQUIRE_QEMU_MOUSE') != '1',
                    reason='Select the standalone CuteMouse comparison')
def test_qemu_position_query_survives_replacement(
        tmp_path, clock_runtime, clock_disk, mouse_inputs, record_property):
    _query_case(tmp_path, clock_runtime, clock_disk, mouse_inputs, record_property, paired=False)


def _query_case(tmp_path, clock_runtime, clock_disk, mouse_inputs, record_property, *, paired):
    if paired and not os.environ.get('FDISBULL_DOSBOX'):
        if os.environ.get('FDISBULL_REQUIRE_QEMU_MOUSE') == '1':
            pytest.fail('Select the DOSBox-X reference for paired query stepping')
        pytest.skip('Select the paired DOSBox-X reference')
    dosbox = Path(os.environ['FDISBULL_DOSBOX']).expanduser().resolve(strict=True) if paired else None
    disk = prepare_mouse_disk(clock_disk['image'], tmp_path / 'ctmouse.img',
                              mouse_inputs['driver'], clock_runtime['mcopy'])
    program = assemble(tmp_path, 'query', """
        bits 16
        org 100h
        mov ax,13h
        int 10h
        xor ax,ax
    reset:
        int 33h
        cmp ax,0ffffh
        jne failed
        mov cx,300
        mov dx,80
        mov ax,4
        int 33h
        mov bx,0ffffh
        mov cx,bx
        mov dx,bx
        mov ax,3
    query:
        int 33h
        mov [sample],cx
        mov [sample+2],dx
        mov [sample+4],bx
    done:
        mov ax,4c2ah
        int 21h
    failed:
        mov ax,4c01h
        int 21h
    sample:
        dw 0ffffh,0ffffh,0ffffh
        dw reset,query,done,sample
    """, clock_runtime['nasm'])
    reset, query, done, sample = struct.unpack('<HHHH', program[-8:])
    site = query - 0x100
    assert program[site:site+2] == b'\xcd\x33'
    game = tmp_path / 'game'
    game.mkdir()
    binary = game / 'QUERY.COM'
    binary.write_bytes(program)
    observations = []
    with Project.create(tmp_path / 'mouse-step.fdb', binary, image='com') as project:
        project.analyze(max_instructions=32)
        for qemu in ((False, True) if paired else (True,)):
            exe = clock_runtime['executable'] if qemu else dosbox
            options = launch_options(clock_runtime, disk, qemu_clock='virtual', qemu_retrace='precise',
                                     qemu_checkpoint_tool=mouse_inputs['checkpoint']) if qemu else {'backend': 'dosbox'}
            with project.debugger(str(exe), game, **options) as debug:
                owner = _owned_process(debug, qemu=qemu)
                base = (com_address(debug.dos_process_info(), 0x100) if qemu else debug.static_base) - 0x100
                _park(debug, base + reset, qemu=qemu)
                assert _word(debug.registers(), 'rax', 'eax') == 0
                with pytest.raises(ValueError):
                    debug.step(mode='over')
                assert _ip(debug.registers()) == reset
                _park(debug, base + query, qemu=qemu)
                before = debug.registers()
                assert _ip(before) == query and _word(before, 'rax', 'eax') == 3
                if qemu:
                    saved = debug.save_state()
                    original_epoch = debug.dos_process_info()['capture_epoch']
                result = debug.step(mode='over', timeout_ms=5000)
                if qemu:
                    assert result['kind'] == 'interrupt' and result['step_over_completed'] is True
                    assert result['model'] == 'real16-dos-int33-position-v1'
                    assert result['before']['interrupt']['driver_sha256'] == disk['driver_sha256']
                    assert result['control']['released'] and result['outcome'] == 'breakpoint'
                else:
                    assert result['completed'] and result['interrupt'] == dict(vector=0x33, ax=3)
                after = debug.registers()
                assert _ip(after) == query + 2
                for names in (('cs',), ('ss',), ('sp', 'esp', 'rsp')):
                    assert _word(before, *names) == _word(after, *names)
                registers = tuple(_word(after, 'e'+name, 'r'+name) for name in ('cx', 'dx', 'bx'))
                assert registers == (300, 80, 0)
                assert debug.memory(base + sample, length=6)['hex'] == 'ff' * 6
                _park(debug, base + done, qemu=qemu)
                data = bytes.fromhex(debug.memory(base + sample, length=6)['hex'])
                assert struct.unpack('<HHH', data) == registers
                observations.append(registers)
                if qemu:
                    restored = debug.load_state(saved['artifact'])
                    assert restored['source_binding_restored'] and restored['capture_epoch'] != original_epoch
                    assert owner.poll() == 0 and debug.vm.process is not owner
                    owner = debug.vm.process
                    assert _ip(debug.registers()) == query
                    reply = debug.call('execution.step', {'mode': 'over'})
                    assert reply['step_over_completed'] and reply['outcome'] == 'breakpoint'
                    assert reply['native_result']['before']['interrupt'] == result['before']['interrupt']
                    assert _ip(reply['registers']) == query + 2
                    assert debug.memory(base + sample, length=6)['hex'] == 'ff' * 6
                    _park(debug, base + done, qemu=True)
                    assert debug.memory(base + sample, length=6)['hex'] == data.hex()
                stopped = debug.run(timeout_ms=5000, **({} if qemu else {'fast_forward': True}))
                assert _exit_code(stopped, qemu=qemu) == 42
            assert owner.poll() == 0
    assert observations == [(300, 80, 0)] * (2 if paired else 1)
    assert digest(clock_disk['image']) == clock_disk['prepared_sha256']
    assert digest(disk['image']) == disk['prepared_sha256'] and binary.read_bytes() == program
    record_property('mouse_driver_sha256', disk['driver_sha256'])
    record_property('query_source_sha256', digest(binary))
