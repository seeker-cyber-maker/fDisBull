"""Bounded DOS LOOP from an authored COM and the unmodified Snake renderer."""
import pytest

from fdisbull.project import Project
from support.dos_process_fixture import digest
from test_paired_public_call_native import _keyboard_case, _points, _script_results
from test_qemu_dos_interrupt_native import video_runtime
from test_qemu_dos_workloads_native import SNAKE, SNAKE_SHA, _base, _physical, _snake_park, _tree
from test_qemu_dosbox_parity_native import _exit_code, _ip, _owned_process, _qemu_launch_options, _word


def _cx(regs):
    return _word(regs, 'cx', 'ecx', 'rcx')


def _observe(debug, *, qemu, target, early=None, script=False):
    """The public legacy step wrapper rejects LOOP. Use an explicit exit stop."""
    previous = _points(debug)
    if qemu:
        assert debug.capabilities['loop_step_over'] == 'real16-dos-loop-over-v1'
    else:
        before = debug.call('session.status')
        with pytest.raises(ValueError, match='ordinary mapped'):
            debug.step(mode='over')
        assert before == debug.call('session.status')
    if early is not None:
        operator = debug.breakpoint(early)['breakpoint_id']
    armed = _points(debug)
    if qemu:
        if script:
            doc = dict(format='fdisbull-script-1', backend='qemu-dos',
                       steps=[dict(op='step', mode='over'), dict(op='step', mode='into')])
            saved = debug.project.debug_save_script('loop.json', doc)
            report = debug.script(script_id=saved['script_id'], timeout_ms=10000)
            result, following = _script_results(report, saved, early is not None)
            if early is not None:
                assert 'LOOP' in str(report['error']) and following is None
            else:
                assert following['outcome'] == 'step'
        else:
            response = debug.call('execution.step', {'mode':'over'})
            result = response['native_result']
            assert response['outcome'] == 'breakpoint' and response['register_projection'] == 'real16'
            assert response['step_over_completed'] is (early is None)
        assert result['kind'] == 'loop' and result['outcome'] == 'breakpoint'
        assert result['step_over_completed'] is (early is None)
        assert result['control']['released'] and result['instruction_completed'] is None
        assert result['control']['address'] == hex(target)
        if early is None:
            assert result['after']['cx'] == 0 and result['after']['linear'] == target
        else:
            assert result['native_result']['breakpoints'] == [operator]
    else:
        exit_id = debug.breakpoint(target)['breakpoint_id']
        stop = debug.run(timeout_ms=10000)
        assert stop['outcome'] == 'breakpoint'
        assert stop['session']['stop_reason']['breakpoint_id'] == (exit_id if early is None else operator)
        debug.delete_breakpoint(exit_id)
    assert _points(debug) == armed
    if early is not None:
        debug.delete_breakpoint(operator)
    assert _points(debug) == previous


def _authored(directory, runtime, qemu, *, initial, early, script=False):
    # MOV CX,count / XOR BX,BX / INC BX / LOOP 105 / NOP / exit 37.
    image = b'\xb9' + initial.to_bytes(2, 'little') + bytes.fromhex('31db 43 e2fd 90 b8254c cd21')

    def exercise(debug, entry, base, reach, qemu):
        reach(0x106)
        before = debug.registers()
        assert (_cx(before), _word(before, 'bx', 'ebx', 'rbx')) == (initial, 1)
        _observe(debug, qemu=qemu, target=base+0x108, early=base+0x105 if early else None, script=script)
        end = debug.registers()
        assert _word(end, 'sp', 'esp', 'rsp') == _word(before, 'sp', 'esp', 'rsp')
        assert all(_word(end, reg) == _word(before, reg) for reg in ('cs', 'ss'))
        values = _ip(end), _cx(end), _word(end, 'bx', 'ebx', 'rbx')
        assert values == ((0x105, initial-1, 1) if early else (0x108 + int(script), 0, initial))
        assert _exit_code(debug.run(timeout_ms=10000), qemu=qemu) == 37
        return values

    return _keyboard_case(directory, runtime, qemu, exercise, image=image)


def _render(directory, runtime, qemu):
    # The original MZ renderer takes one word per cell at 064Ah and calls
    # draw_cell. At 064Eh the first cell has already been painted.
    assert digest(SNAKE) == SNAKE_SHA
    root = directory / 'game'
    root.mkdir(parents=True)
    binary = root / 'SNAKE.EXE'
    binary.write_bytes(SNAKE.read_bytes())
    source = _tree(root)
    with Project.create(directory / 'snake.fdb', binary, image='mz') as project:
        project.analyze(max_instructions=6000)
        options = dict(_qemu_launch_options(runtime), qemu_clock='virtual') if qemu else {'backend':'dosbox'}
        with project.debugger(str(runtime['qemu' if qemu else 'dosbox']), root, **options) as debug:
            owner = _owned_process(debug, qemu=qemu)
            _snake_park(debug, 0x64e, qemu=qemu)
            before = debug.registers()
            assert _ip(before) == 0x64e and _cx(before) == 3
            assert _word(before, 'es') == 0xa000
            # Top row across tail, middle, head, including each one-pixel gutter.
            line = 0xa0000 + 104 * 320 + 56
            cell = b'\x02' * 7 + b'\0'
            assert _physical(debug, line, 24, qemu=qemu) == bytes(16) + cell
            _observe(debug, qemu=qemu, target=_base(debug, qemu=qemu)+0x650)
            after = debug.registers()
            assert (_ip(after), _cx(after)) == (0x650, 0)
            assert _word(after, 'si', 'esi', 'rsi') == _word(before, 'si', 'esi', 'rsi') + 4
            assert all(_word(before, key) == _word(after, key) for key in ('cs', 'ss', 'es'))
            assert _word(after, 'sp', 'esp', 'rsp') == _word(before, 'sp', 'esp', 'rsp')
            rows = [_physical(debug, line + y*320, 24, qemu=qemu) for y in range(8)]
            assert rows == [cell * 3] * 7 + [bytes(24)]
        assert owner.poll() == 0
    assert _tree(root) == source and digest(binary) == digest(SNAKE) == SNAKE_SHA
    assert digest(runtime['boot_image']) == runtime['boot_sha256']
    assert digest(runtime['boot']['image']) == runtime['boot']['prepared_sha256']
    return b''.join(rows)


@pytest.mark.parametrize('count,early,script', [(0, False, False), (1, False, False), (3, False, True), (3, True, True)])
def test_mapped_loop_script_and_wrapping_counter(tmp_path, video_runtime, count, early, script, record_property):
    result = _authored(tmp_path / 'qemu', video_runtime, True, initial=count, early=early, script=script)
    record_property('entry_cx', count)
    record_property('stop_ip', hex(result[0]))
    record_property('stopped_cx', result[1])
    record_property('stopped_bx', result[2])
    record_property('guest_exit', 37)


def test_render_original_snake_body(tmp_path, video_runtime, record_property):
    pixels = _render(tmp_path / 'qemu', video_runtime, True)
    assert pixels.count(2) == 147
    record_property('renderer_ip', '0x64e-0x650')
    record_property('painted_pixels', pixels.count(2))
    record_property('source_sha256', SNAKE_SHA)
    record_property('emulator_sha256', digest(video_runtime['qemu']))
