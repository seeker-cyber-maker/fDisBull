"""Observe one interrupted Ctrl+A and three new A presses in a private DOS COM.

Use the paired-keyboard inputs and --require-native --maxfail=1. DOSBox-X
keeps the two pending releases. QEMU cancels the native suffix and retains
two held leases. Only the guest observations should be identical.
"""
import json
import os
from pathlib import Path
import struct

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import assemble, digest
from test_qemu_clock_budget_native import budget_receipt, clock_disk, clock_runtime
from test_qemu_dos_process_native import com_address, launch_options, process_record
from test_qemu_dosbox_keyboard_parity_native import _park, _window
from test_qemu_dosbox_parity_native import _exit_code, _owned_process
from test_qemu_input_schedule_native import dispatched
from test_qemu_keyboard_press_native import assert_press, assert_transition as press_transition
from test_qemu_keyboard_type_native import assert_typing, assert_transition as type_transition


_CHORD = dict(key='a', modifiers=('ctrl',), hold_ms=60, gap_ms=20)
_TEXT = dict(text='aaA', hold_ms=20, gap_ms=20)
_SAMPLE = struct.Struct('<5B4H4B')
_SYMBOLS = ('ready', 'first', 'done', 'sample', 'sample_end')
_ASSEMBLY = r'''
bits 16
org 100h
    push cs
    pop ds
    mov ax,3515h
    int 21h
    mov [old15],bx
    mov [old15+2],es
    mov dx,check_edge
    mov ax,2515h
    int 21h
    call modifiers
ready:
    nop
poll:
    mov ah,1
    int 16h
    jz idle
    xor ah,ah
    int 16h
    xor bx,bx
    mov bl,[consumed]
    cmp bl,4
    jae bad_word
    shl bx,1
    cmp ax,[expected_words+bx]
    jne bad_word
    mov [words+bx],ax
    shr bx,1
    push bx
    call modifiers
    pop bx
    mov [flags+bx],al
    inc byte [consumed]
    cmp bl,0
    jne poll
first:
    nop
    jmp poll
bad_word:
    mov al,[consumed]
    inc al
    mov [word_error],al
    cmp al,1
    je first                  ; expose the mismatch at the armed stop
    jmp done
idle:
    call modifiers
    cmp byte [consumed],4
    jne poll
    ; Continue checking for extra input for at least two full BIOS ticks
    ; after the last word, including the final key and Shift releases.
    mov ax,40h
    mov es,ax
    mov ax,[es:6ch]
    cmp byte [settling],0
    jne elapsed
    mov [last_tick],ax
    inc byte [settling]
elapsed:
    sub ax,[last_tick]
    cmp ax,3
    jb poll
done:
    nop
    lds dx,[old15]
    mov ax,2515h
    int 21h
    push cs
    pop ds
    mov ax,3515h
    int 21h
    cmp bx,[old15]
    jne failed
    mov ax,es
    cmp ax,[old15+2]
    jne failed
    mov ax,4c2ah
    int 21h
failed:
    mov ax,4c2bh
    int 21h
modifiers:
    mov ah,2
    int 16h
    and al,0fh
    mov [active],al
    ret

; Both test BIOSes route IRQ1 through INT 15h AH=4Fh. Check only the fixed
; test sequence. No scan bytes are stored. Chain with caller flags intact.
check_edge:
    pushf
    cmp ah,4fh
    jne chain
    cmp byte [cs:edge_error],0
    jne chain
    push bx
    xor bx,bx
    mov bl,[cs:matched]
    cmp bl,12
    jae unexpected
    cmp al,[cs:expected_edges+bx]
    jne unexpected
    inc byte [cs:matched]
    jmp restore_bx
unexpected:
    inc bl
    mov [cs:edge_error],bl
restore_bx:
    pop bx
chain:
    popf
    jmp far [cs:old15]

old15: dd 0
settling: db 0
last_tick: dw 0
expected_edges: db 1dh,1eh,9eh,9dh, 1eh,9eh, 1eh,9eh, 2ah,1eh,9eh,0aah
expected_words: dw 1e01h,1e61h,1e61h,1e41h
sample:
matched: db 0
edge_error: db 0
consumed: db 0
word_error: db 0
active: db 0ffh
words: times 4 dw 0
flags: times 4 db 0ffh
sample_end:
db 'KEY2'
dw ready,first,done,sample,sample_end
'''


def _symbols(code):
    assert code[-14:-10] == b'KEY2'
    offsets = dict(zip(_SYMBOLS, struct.unpack('<5H', code[-10:]), strict=True))
    assert 0x100 <= offsets['ready'] < offsets['first'] < offsets['done'] < offsets['sample']
    assert offsets['sample_end'] == 0x100 + len(code) - 14
    assert offsets['sample_end'] - offsets['sample'] == _SAMPLE.size
    assert all(code[offsets[name] - 0x100] == 0x90 for name in ('ready', 'first', 'done'))
    return offsets


def _check_guest(raw, row, phase, *, edges, count, active):
    matched, edge_error, consumed, word_error, current, *values = _SAMPLE.unpack(raw)
    sample = row[phase] = dict(matched=matched, first_bad_edge=edge_error,
                               consumed=consumed, first_bad_word=word_error,
                               current=current, words=values[:4], modifiers=values[4:])
    assert edge_error == word_error == 0, (phase, sample)
    assert (matched, consumed, current) == (edges, count, active), (phase, sample)
    expected = [0x1e01, 0x1e61, 0x1e61, 0x1e41][:count] + [0] * (4 - count)
    assert values[:4] == expected, (phase, sample)
    assert values[4:] == [4, 0, 0, 2][:count] + [255] * (4 - count), (phase, sample)


def _before_deadline(debug, address, stops, phase, *, qemu):
    point = debug.breakpoint(address)['breakpoint_id']
    try:
        if qemu:
            result = debug.clock_advance(500_000_000, timeout_ms=5000)
            elapsed = result['clock_budget']['elapsed_ns']
        else:
            result = debug.run(guest_ms=500, fast_forward=True, timeout_ms=5000)
            assert result['requested_guest_ms'] == 500 and result['fast_forward']
            elapsed = result['guest_elapsed_ms'] * 1_000_000
        reason = result['session']['stop_reason']
        ids = reason.get('breakpoint_ids') if qemu else [reason.get('breakpoint_id')]
        stops[phase] = dict(outcome=result['outcome'], expected_id=point, observed_ids=ids,
                            elapsed_ns=elapsed, requested_ns=500_000_000)
        if qemu:
            budget_receipt(result, 500_000_000, reached=False)
        assert result['outcome'] == 'breakpoint' and result['timed_out'] is False, result
        assert ids == [point] and 0 <= elapsed < 500_000_000, stops[phase]
        return result
    finally:
        debug.delete_breakpoint(point)


def _check_idle(debug, *, qemu):
    state = debug.keyboard.state()
    if qemu:
        assert state['valid'] and state['pending_edges'] == 0 and state['leases'] == {}
    else:
        assert state['keyboard']['pending_events'] == state['keyboard']['owned_keys'] == 0


def _resolve_qemu(debug, armed, result, trace, sample):
    delivery = result['input_delivery']
    state = debug.keyboard.state()
    trace['interruption'] = dict(state=delivery['state'], pending=state['pending_edges'],
                                 held=len(state['leases']), delivered=delivery['press']['dispatched_count'])
    cancelled = press_transition(result, armed, **_CHORD, state='cancelled', dispatched_count=2)
    steps = cancelled['press']['steps']
    assert steps[1]['dispatch_ns'] <= cancelled['terminal_ns'] < steps[2]['deadline_ns']
    ctrl, key = [step['lease'] for step in steps[:2]]
    assert state['pending_edges'] == 2
    assert [e['sequence'] for e in state['pending']] == armed['sequences'][2:]
    assert [e['lease'] for e in state['pending']] == [key, ctrl]
    assert set(state['leases']) == {ctrl, key}
    for lease, name in ((ctrl, 'ctrl'), (key, 'a')):
        assert state['leases'][lease] == dict(device='keyboard', key=name,
                                             make='native_dispatched', release='python_pending')
    resolved = debug.input_cancel_pending()
    assert resolved['schedule']['token'] == armed['token']
    assert resolved['schedule']['requires_resolution'] is False
    assert resolved['cancelled_edges'] == 2 and resolved['cancelled_leases'] == []
    assert set(resolved['retained_dispatched_holds']) == {ctrl, key}
    trace['cancelled_releases'] = resolved['cancelled_edges']

    # Advance past the original release deadlines with no replacement queued.
    # An automatic release or suffix replay must be visible in the guest.
    guard = _window(debug, 100, qemu=True)
    trace['nominal_end_ns'] = steps[2]['deadline_ns'] + steps[3]['delay_ns']
    trace['guard_end_ns'] = guard['clock_budget']['stopped_ns']
    assert trace['guard_end_ns'] > trace['nominal_end_ns']
    state = debug.keyboard.state()
    assert state['pending_edges'] == 0 and set(state['leases']) == {ctrl, key}
    assert all(v['make'] == 'native_dispatched' and v['release'] is None
               for v in state['leases'].values())
    sample('held_past_deadline', edges=2, count=1, active=4)

    trace['explicit_releases'] = []
    for lease, name in ((key, 'a'), (ctrl, 'ctrl')):
        up = debug.keyboard.key_up(lease)
        assert up['key'] == name and up['lease'] == lease
        release = debug.input_schedule(2_000_000)
        assert release['sequences'] == [up['sequence']] and release['token'] != armed['token']
        assert up['sequence'] not in armed['sequences']
        receipt = dispatched(_window(debug, 40, qemu=True), release)
        assert receipt['sequences'] == [up['sequence']]
        trace['explicit_releases'].append(name)
        if name == 'a':
            assert set(debug.keyboard.state()['leases']) == {ctrl}
            sample('only_ctrl', edges=3, count=1, active=4)


def _observe(debug, offsets, trace, *, qemu):
    if qemu:
        info = process_record(debug)
        locations = {name: com_address(info, offset) for name, offset in offsets.items()}
    else:
        locations = {name: debug.static_base + offset - 0x100 for name, offset in offsets.items()}
    observations = trace['guest'] = {}
    stops = trace['stops'] = {}

    def sample(phase, **expected):
        space = {'space': 'physical'} if qemu else {}
        memory = debug.memory(locations['sample'], length=_SAMPLE.size, **space)
        _check_guest(bytes.fromhex(memory['hex']), observations, phase, **expected)

    _park(debug, locations['ready'], qemu=qemu)
    _check_idle(debug, qemu=qemu)
    sample('ready', edges=0, count=0, active=0)
    armed = debug.keyboard.press(**_CHORD)
    if qemu:
        assert_press(armed, **_CHORD, state='armed', dispatched_count=0)
    else:
        assert armed['delivery'] == 'queued' and armed['keyboard']['pending_events'] == 4
    sample('armed', edges=0, count=0, active=0)
    result = _before_deadline(debug, locations['first'], stops, 'first', qemu=qemu)
    sample('first', edges=2, count=1, active=4)
    if qemu:
        _resolve_qemu(debug, armed, result, trace, sample)
    else:
        state = debug.keyboard.state()['keyboard']
        trace['interruption'] = dict(state='queued', pending=state['pending_events'],
                                     held=state['owned_keys'], queued_ms=state['queued_guest_ms'])
        assert state['pending_events'] == state['owned_keys'] == 2, state
        assert state['queued_guest_ms'] == _CHORD['hold_ms'] + 2, state
        # Match QEMU's three recovery windows, without resubmitting either key.
        elapsed = _window(debug, 180, qemu=False)['guest_elapsed_ms']
        trace['recovery_elapsed_ms'] = elapsed
        assert elapsed >= 180
    _check_idle(debug, qemu=qemu)
    sample('released', edges=4, count=1, active=0)

    typed = debug.keyboard.type(**_TEXT)
    if qemu:
        assert_typing(typed, **_TEXT, state='armed', dispatched_count=0)
        assert typed['token'] != armed['token']
    else:
        assert typed['delivery'] == 'queued' and typed['keyboard']['pending_events'] == 8
    sample('typed_armed', edges=4, count=1, active=0)
    result = _before_deadline(debug, locations['done'], stops, 'done', qemu=qemu)
    sample('done', edges=12, count=4, active=0)
    if qemu:
        type_transition(result, typed, **_TEXT, state='dispatched', dispatched_count=8)
    _check_idle(debug, qemu=qemu)
    options = {} if qemu else {'fast_forward': True}
    trace['exit_code'] = _exit_code(debug.run(timeout_ms=5000, **options), qemu=qemu)
    assert trace['exit_code'] == 42


@pytest.fixture(scope='module', autouse=True)
def require_paired_keyboard(request):
    if os.environ.get('FDISBULL_REQUIRE_QEMU_PAIRED_KEYBOARD') != '1':
        pytest.skip('Requires the paired-keyboard native profile')
    assert os.environ.get('FDISBULL_REQUIRE_QEMU_CLOCK') == '1'
    assert request.config.getoption('--require-native')
    assert request.config.option.maxfail == 1
    assert not getattr(request.config.option, 'numprocesses', None)


def test_native_paired_interrupted_ctrl_a_and_repeated_a(
        tmp_path, clock_runtime, clock_disk, record_property):
    dosbox = Path(os.environ['FDISBULL_DOSBOX']).expanduser().resolve(strict=True)
    assert dosbox.is_file() and os.access(dosbox, os.X_OK)
    code = assemble(tmp_path, 'key-consumption', _ASSEMBLY, clock_runtime['nasm'])
    offsets = _symbols(code)
    binary = tmp_path / 'KEYCHECK.COM'
    binary.write_bytes(code)
    rows = {}
    hashes = dict(source_sha256=digest(binary), boot_sha256=clock_disk['prepared_sha256'],
                  dosbox_sha256=digest(dosbox), qemu_sha256=digest(clock_runtime['executable']))
    for name, value in hashes.items():
        record_property(name, value)
    try:
        with Project.create(tmp_path / 'key-consumption.fdb', binary, image='com') as project:
            project.analyze(max_instructions=512)
            for qemu in (False, True):
                options = launch_options(clock_runtime, clock_disk, qemu_clock='virtual') if qemu else {'backend': 'dosbox'}
                executable = clock_runtime['executable'] if qemu else dosbox
                trace = rows['qemu' if qemu else 'dosbox'] = {}
                owner = None
                try:
                    with project.debugger(str(executable), tmp_path, **options) as debug:
                        owner = _owned_process(debug, qemu=qemu)
                        _observe(debug, offsets, trace, qemu=qemu)
                finally:
                    if owner is not None:
                        trace.update(pid=owner.pid, owner_returncode=owner.poll())
                assert trace['owner_returncode'] == 0
                assert binary.read_bytes() == code
                assert digest(clock_disk['image']) == hashes['boot_sha256']
        for phase, sample in rows['dosbox']['guest'].items():
            assert rows['qemu']['guest'][phase] == sample, phase
        record_property('matched_edges', rows['qemu']['guest']['done']['matched'])
        record_property('bios_words', rows['qemu']['guest']['done']['words'])
        record_property('bios_modifiers', rows['qemu']['guest']['done']['modifiers'])
    finally:
        receipt = dict(**hashes, rows=rows, chord=_CHORD, follow_up=_TEXT)
        (tmp_path / 'key-consumption-receipt.json').write_text(
            json.dumps(receipt, indent=2, sort_keys=True) + '\n')
