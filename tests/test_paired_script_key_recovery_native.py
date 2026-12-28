"""Recover caller-owned Ctrl+A after a saved script hits the COM's first BIOS read.

The initial script only arms the chord. A script that fails after queueing its
own input must close the session. Keeping these calls separate lets the caller
inspect and resolve the original holds without a replacement guest.
"""
import os
from pathlib import Path

from fdisbull.project import Project
from support.dos_process_fixture import assemble, digest
from test_paired_key_consumption_native import (
    _ASSEMBLY, _CHORD, _SAMPLE, _TEXT, _before_deadline, _check_guest, _check_idle,
    _resolve_qemu, _symbols, require_paired_keyboard,
)
from test_qemu_clock_budget_native import budget_receipt, clock_disk, clock_runtime
from test_qemu_dos_process_native import com_address, launch_options, process_record
from test_qemu_dosbox_keyboard_parity_native import _park, _window
from test_qemu_dosbox_parity_native import _exit_code, _ip, _owned_process
from test_qemu_keyboard_press_native import assert_press
from test_qemu_keyboard_type_native import assert_transition
from test_qemu_scene_act_native import stored_script


def _exercise(project, debug, offsets, *, qemu):
    base = com_address(process_record(debug), 0x100) if qemu else debug.static_base
    addresses = {name: base + offset - 0x100 for name, offset in offsets.items()}
    observed, records = {}, []

    def sample(phase, **expected):
        view = {'space': 'physical'} if qemu else {}
        raw = debug.memory(addresses['sample'], length=_SAMPLE.size, **view)['hex']
        _check_guest(bytes.fromhex(raw), observed, phase, **expected)

    def script(name, *steps):
        declaration = dict(format='fdisbull-script-1', steps=list(steps))
        if qemu:
            declaration['backend'] = 'qemu-dos'
        saved = project.debug_save_script(name + '.json', declaration)
        report = debug.script(script_id=saved['script_id'], timeout_ms=10000)
        assert report['script_sha256'] == saved['sha256']
        assert report['requested_steps'] == len(steps) and report['input_cleanup'] is None
        records.append((saved, declaration, report))
        return report

    _park(debug, addresses['ready'], qemu=qemu)
    _check_idle(debug, qemu=qemu)
    sample('ready', edges=0, count=0, active=0)
    arm = script('arm', dict(op='keyboard.press', **_CHORD))
    assert arm['ok'] and arm['completed_steps'] == 1
    armed = arm['steps'][0]['result']
    if qemu:
        assert_press(armed, **_CHORD, state='armed', dispatched_count=0)
    else:
        assert armed['delivery'] == 'queued' and armed['keyboard']['pending_events'] == 4
    sample('armed', edges=0, count=0, active=0)

    point = debug.breakpoint(addresses['first'])['breakpoint_id']
    # DOSBox-X rejects the early run. QEMU permits a passive queue read
    # after clock-advance, then must refuse the very first new physical edge.
    advance = (dict(op='clock-advance', delta_ns=500_000_000, timeout_ms=5000) if qemu else
               dict(op='run', guest_ms=500, timeout_ms=5000, fast_forward=True, expect='guest_time'))
    failed = script('until-first', advance, dict(op='keyboard.state'), dict(op='keyboard.key-down', key='b'))
    assert not failed['ok'] and not debug.closed
    assert failed['completed_steps'] == failed['error']['index'] == (2 if qemu else 0)
    assert failed['error']['op'] == ('keyboard.key-down' if qemu else 'run')
    assert len(failed['steps']) == failed['completed_steps'] + 1
    stop = failed['steps'][0]['result']
    assert stop['outcome'] == 'breakpoint' and not stop['timed_out']
    reason = stop['session']['stop_reason']
    assert (reason['breakpoint_ids'] if qemu else [reason['breakpoint_id']]) == [point]
    assert _ip(debug.registers()) == offsets['first']
    sample('first', edges=2, count=1, active=4)
    assert debug.delete_breakpoint(point)['deleted']
    if qemu:
        budget_receipt(stop, 500_000_000, reached=False)
        assert 'clock interruption' in failed['error']['message'] and 'result' not in failed['steps'][-1]
        state = failed['steps'][1]['result']
        assert state['pending_edges'] == len(state['leases']) == 2
        assert state['last_delivery'] == stop['input_delivery'] and state['last_delivery']['requires_resolution']
        recovery = {}
        # Prove both holds survive past the old deadlines, then release A
        # and Ctrl separately. The helper also checks both intermediate polls.
        _resolve_qemu(debug, armed, stop, recovery, sample)
        assert recovery['explicit_releases'] == ['a', 'ctrl']
    else:
        assert failed['error']['message'] == 'Run expected guest_time, observed breakpoint'
        assert stop['requested_guest_ms'] == 500 and 0 <= stop['guest_elapsed_ms'] < 500
        state = debug.keyboard.state()['keyboard']
        assert state['pending_events'] == state['owned_keys'] == 2
        assert state['queued_guest_ms'] == _CHORD['hold_ms'] + 2
        # The timer already owns both breaks. Run it once without a new press.
        assert _window(debug, 180, qemu=False)['guest_elapsed_ms'] >= 180
    _check_idle(debug, qemu=qemu)
    sample('released', edges=4, count=1, active=0)

    follow = script('follow-up', dict(op='keyboard.type', **_TEXT))
    assert follow['ok'] and follow['completed_steps'] == 1
    typed = follow['steps'][0]['result']
    if qemu:
        assert typed['state'] == 'armed' and typed['token'] != armed['token']
    else:
        assert typed['delivery'] == 'queued' and typed['keyboard']['pending_events'] == 8
    sample('typed', edges=4, count=1, active=0)
    last = _before_deadline(debug, addresses['done'], {}, 'done', qemu=qemu)
    if qemu:
        assert_transition(last, typed, **_TEXT, state='dispatched', dispatched_count=8)
    sample('done', edges=12, count=4, active=0)
    _check_idle(debug, qemu=qemu)
    exited = debug.run(timeout_ms=5000, **({} if qemu else {'fast_forward': True}))
    assert _exit_code(exited, qemu=qemu) == 42
    return observed, records


def test_paired_saved_ctrl_a_first_stop_and_caller_recovery(
        tmp_path, clock_runtime, clock_disk, record_property):
    code = assemble(tmp_path, 'key-consumption', _ASSEMBLY, clock_runtime['nasm'])
    offsets = _symbols(code)
    binary = tmp_path / 'KEYCHECK.COM'
    binary.write_bytes(code)
    engines = {'dosbox': Path(os.environ['FDISBULL_DOSBOX']).expanduser().resolve(strict=True),
               'qemu': clock_runtime['executable']}
    observations = {}
    for name, executable in engines.items():
        qemu = name == 'qemu'
        pin = digest(executable)
        options = launch_options(clock_runtime, clock_disk, qemu_clock='virtual') if qemu else {'backend': 'dosbox'}
        database = tmp_path / (name + '.fdb')
        with Project.create(database, binary, image='com') as project:
            project.analyze(max_instructions=512)
            with project.debugger(str(executable), tmp_path, **options) as debug:
                run, owner = debug.run_id, _owned_process(debug, qemu=qemu)
                assert debug.metadata['source_sha256'] == digest(binary)
                assert (debug.metadata['runtime_inputs']['qemu_image']['sha256'] if qemu else
                        debug.metadata['emulator_sha256']) == pin
                observations[name], records = _exercise(project, debug, offsets, qemu=qemu)
                assert _owned_process(debug, qemu=qemu) is owner
            assert owner.poll() == 0
        with Project(database) as project:
            for saved, declaration, report in records:
                stored_script(project, saved, declaration, report)
            events = project.debug_events(run, limit=10000)['events']
            assert len(events) < 10000
            operations = [event['operation'] for event in events]
            if qemu:
                assert operations.count('input.schedule-arm') == operations.count('input.schedule-result') == 4
                assert operations.count('input.cancel_pending') == 1
                assert operations.count('keyboard.key_up') == 2 and 'keyboard.key_down' not in operations
            else:
                assert operations.count('keyboard.press') == operations.count('keyboard.type') == 1
                assert 'keyboard.down' not in operations and 'keyboard.up' not in operations
        assert digest(executable) == pin and binary.read_bytes() == code
        record_property(name + '_sha256', pin)
        record_property(name + '_interruption_script_sha256', records[1][0]['sha256'])
        record_property(name + '_completed_before_refusal', records[1][2]['completed_steps'])
        record_property(name + '_explicit_releases', operations.count('keyboard.key_up' if qemu else 'keyboard.up'))
    for phase, sample in observations['dosbox'].items():
        assert observations['qemu'][phase] == sample
    assert digest(clock_disk['image']) == clock_disk['prepared_sha256']
    assert digest(clock_runtime['boot_image']) == clock_disk['source_sha256']
    record_property('source_sha256', digest(binary))
    record_property('boot_sha256', clock_disk['prepared_sha256'])
    record_property('prefix_edges', observations['qemu']['first']['matched'])
    record_property('resolved_edges', observations['qemu']['released']['matched'])
    record_property('matched_edges', observations['qemu']['done']['matched'])
    record_property('bios_words_consumed', observations['qemu']['done']['consumed'])
