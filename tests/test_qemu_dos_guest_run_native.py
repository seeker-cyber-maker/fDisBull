"""One DOS run request per guest-time interval, with independently observed progress."""
import json

import pytest

from fdisbull.cli import respond
from fdisbull.debugger import DebugWorkspace
from fdisbull.project import Project
from support.dos_process_fixture import com_exit, digest, resident_com
from support.qemu_clock_fixture import busy_clock
from test_qemu_clock_budget_native import (
    budget_receipt, clock_disk, clock_runtime, clock_witness, dword, observation,
)
from test_qemu_dos_native import create_boot_project, enter_loop
from test_qemu_dos_process_native import assert_completion, create_project, launch_options
from test_qemu_keyboard_type_native import assert_guest_bytes, expected_bytes, expected_plan, typing_witness


def measured(result, before, ms, *, outcome='guest_time'):
    normal = outcome == 'guest_time'
    budget = budget_receipt(result, ms * 1_000_000, before=before, reached=normal)
    assert result['outcome'] == outcome and result['deadline_reached'] is normal
    assert result['native_outcome'] == ('stopped' if normal else outcome)
    assert result['requested_guest_ms'] == ms
    assert result['clock_domain'] == 'QEMU_CLOCK_VIRTUAL'
    assert result['guest_elapsed_ns'] == budget['elapsed_ns']
    assert result['guest_elapsed_ms'] == budget['elapsed_ns'] / 1_000_000
    return budget


def test_com_guest_time_python_json_saved_script_and_early_stop(tmp_path, clock_witness, record_property):
    with clock_witness(busy_clock) as (project, debug, symbols):
        assert debug.capabilities['dos_run_guest_ms'] is True
        before = observation(debug)
        operator = debug.breakpoint(symbols['first_write_ip'])['breakpoint_id']
        script = dict(format='fdisbull-script-1', backend='qemu-dos',
                      steps=[dict(op='run', guest_ms=2), dict(op='run', guest_ms=1)])
        saved = project.debug_save_script('early.json', script)
        early = debug.script(script_id=saved['script_id'], timeout_ms=6000)
        assert not early['ok'] and early['completed_steps'] == 0 and len(early['steps']) == 1
        result = early['steps'][0]['result']
        assert result['breakpoints'] == [operator] and dword(debug, symbols, 'loop_count_ip') == 0
        first = measured(result, before, 2, outcome='breakpoint')
        debug.delete_breakpoint(operator)
        start = observation(debug)
        assert start['virtual_ns'] == first['stopped_ns']
        direct = measured(debug.run(guest_ms=3, timeout_ms=3000), start, 3)
        progress = [dword(debug, symbols, 'loop_count_ip')]
        workspace = DebugWorkspace()
        workspace.sessions[debug.run_id] = debug
        try:
            start = observation(debug)
            reply = respond(dict(method='debug-run', params=dict(project=str(project.path),
                run=debug.run_id, guest_ms=5, timeout_ms=3000)), debugger=workspace)
            assert reply['ok'], reply.get('error')
            client = measured(reply['result'], start, 5)
        finally:
            workspace.sessions.clear()
        progress.append(dword(debug, symbols, 'loop_count_ip'))
        start = observation(debug)
        commands = [dict(op='run', guest_ms=4, timeout_ms=3000, **{'as': 'budget'}),
                    dict(op='assert', value='$budget.outcome', equals='guest_time'),
                    dict(op='clock-observe', **{'as': 'after'}),
                    dict(op='assert', value='$after.virtual_ns', equals='$budget.clock_budget.stopped_ns')]
        saved = project.debug_save_script('clock.json', dict(script, steps=commands))
        report = debug.script(script_id=saved['script_id'], timeout_ms=6000)
        assert report['ok'] and report['completed_steps'] == 4 and report['script_sha256'] == saved['sha256']
        final = measured(report['steps'][0]['result'], start, 4)
        progress.append(dword(debug, symbols, 'loop_count_ip'))
        assert 0 < progress[0] < progress[1] < progress[2]
        assert len({b['token'] for b in (first, direct, client, final)}) == 4
        assert final['stopped_ns'] == observation(debug)['virtual_ns']
        database = project.path
    with Project(database) as project:
        path = tmp_path / 'guest-duration.json'
        project.debug_export(report['artifact'], path)
        assert json.loads(path.read_text())['steps'][0]['result']['clock_budget'] == final
    record_property('loop_counts', ','.join(map(str, progress)))


def test_budgeted_com_hook_requires_explicit_first_stop(clock_witness):
    from test_qemu_hooks_native import _register
    with clock_witness(busy_clock) as (_, debug, symbols):
        name, value = _register(debug)
        point = debug.hook(symbols['first_write_ip'], space='linear',
            actions=[dict(op='registers', registers={name: dict(expected=value, value=value)})])
        before = observation(debug)
        with pytest.raises(ValueError, match='stop_on_hook'):
            debug.run(guest_ms=5)
        assert observation(debug)['virtual_ns'] == before['virtual_ns']
        result = debug.run(guest_ms=5, stop_on_hook=True, timeout_ms=5000)
        measured(result, before, 5, outcome='hook')
        hit, = result['hook_hits']
        assert hit['hook'] == point['hook'] and hit['hit'] == 1
        assert dword(debug, symbols, 'loop_count_ip') == 0 and _register(debug) == (name, value)
        assert debug.vm._active_clock_budget is None


@pytest.mark.parametrize('resident', [False, True])
def test_dos_return_precedes_one_second(tmp_path, clock_runtime, clock_disk, resident):
    code = resident_com(exit_code=37)[0] if resident else com_exit(37)
    binary, project = create_project(tmp_path, code)
    with project:
        with project.debugger(clock_runtime['executable'], tmp_path, **launch_options(
                clock_runtime, clock_disk, qemu_clock='virtual')) as debug:
            before = observation(debug)
            result = debug.run(guest_ms=1000, timeout_ms=5000)
            measured(result, before, 1000, outcome='guest_tsr' if resident else 'guest_exit')
            assert_completion(debug, result, resident=resident, exit_code=37)
        assert debug.vm.process.poll() == 0
    assert binary.read_bytes() == code and digest(clock_disk['image']) == clock_disk['prepared_sha256']


def test_one_guest_budget_delivers_shifted_text_to_irq1(typing_witness, record_property):
    with typing_witness() as (_, debug, symbols):
        text = 'Aa!'
        expected = expected_bytes(expected_plan(text))
        before = observation(debug)
        armed = debug.keyboard.type(text, hold_ms=7, gap_ms=11)
        with pytest.raises(ValueError):
            debug.run(guest_ms=1)
        assert observation(debug)['virtual_ns'] == before['virtual_ns']
        assert_guest_bytes(debug, symbols, b'')
        result = debug.run(guest_ms=150, timeout_ms=5000)
        measured(result, before, 150)
        assert result['input_delivery']['token'] == armed['token']
        assert result['input_delivery']['state'] == 'dispatched'
        assert_guest_bytes(debug, symbols, expected)
        assert not debug.input_state()['pending_edges'] and not debug.input_state()['leases']
        record_property('observed_irq1_hex', expected.hex())


def test_raw_dos_guest_clock_leaves_the_boot_image_unchanged(tmp_path, clock_runtime):
    source, symbols, project = create_boot_project(tmp_path)
    original = digest(source)
    with project:
        with project.debugger(clock_runtime['executable'], tmp_path, backend='qemu-dos',
                qemu_clock='virtual', qemu_firmware=clock_runtime['firmware'], qemu_transport='pipe') as debug:
            enter_loop(debug, symbols)
            before = observation(debug)
            measured(debug.run(guest_ms=3, timeout_ms=5000), before, 3)
        assert debug.vm.process.poll() == 0
    assert digest(source) == original
