"""One original physical-keyboard ATTT round on a selected paged DOS disk."""
import base64
from hashlib import sha256
from pathlib import Path

from test_qemu_dos_game_parity_native import _play_one_move, _text_screen


def observe(debug, directory, label):
    info = debug.dos_process_info()
    mapping = info['source_mapping']
    assert not mapping['live'] and not mapping['live_ranges']
    # Read the independently selected stopped window. A historical load
    # address cannot itself establish that the original source is live.
    address = dict(space='linear', offset=f"0x{mapping['runtime_base']:08x}")
    result = debug.call('memory.read', dict(address=address, length=22))
    image = base64.b64decode(result['data_base64'], validate=True)
    assert result['page_readback']['passes'] == 2
    screen = _text_screen(debug, qemu=True, diagnostic_dir=Path(directory), label=label)
    board = image[3:12].decode('ascii')
    state = dict(board=board, player=image[16], winner=image[17],
                 starts=image[18], wins=[image[19], image[20]], turns=image[21])
    if state['winner']:
        assert 'WINS' in screen
    return dict(label=label, state=state, text_sha256=sha256(screen.encode()).hexdigest())


def input_boundary(debug):
    info = debug.dos_process_info()
    address = info['source_mapping']['runtime_base'] + 0x723 - 0x100
    registers = debug.call('state.get_registers')
    assert registers['cpu_mode'] == 'v86' and int(registers['instruction_pointer'], 16) == 0x723
    assert int(registers['segments']['cs'], 16) == info['psp_segment']
    assert debug.memory(address, length=5, space='virtual')['hex'] == 'b80c08cd21'
    keyboard = debug.keyboard_state()
    assert keyboard['pending_edges'] == 0 and not keyboard['leases']
    assert not keyboard['keyboard']['native']['held']


def start(debug, directory):
    first = debug.clock_advance(750_000_000, timeout_ms=5000)
    assert first['clock_budget']['deadline_reached']
    rows = [observe(debug, directory, 'initial')]
    assert rows[0]['state'] == dict(board=' ' * 9, player=1, winner=0, starts=1, wins=[0, 0], turns=0)
    for key, board in [('q', 'x        '), ('4', 'x  o     '), ('w', 'xx o     ')]:
        _play_one_move(debug, key, qemu=True)
        rows.append(observe(debug, directory, key))
        assert rows[-1]['state']['board'] == board
    # A clock-only stop can land inside the BIOS while DOS waits for a key.
    # Keep the checkpoint fence on ATTT's own MOV AX,080Ch / INT 21h.
    info = debug.dos_process_info()
    address = info['source_mapping']['runtime_base'] + 0x723 - 0x100
    point = debug.breakpoint(address)['breakpoint_id']
    try:
        assert debug.keyboard_press('5', hold_ms=1, gap_ms=1)
        stopped = debug.clock_advance(750_000_000, timeout_ms=5000)
        assert stopped['outcome'] == 'breakpoint'
        assert point in stopped['session']['stop_reason']['breakpoint_ids']
        assert stopped['input_delivery']['state'] == 'dispatched'
        input_boundary(debug)
    finally:
        debug.delete_breakpoint(point)
    rows.append(observe(debug, directory, '5'))
    assert rows[-1]['state'] == dict(board='xx oo    ', player=1, winner=0, starts=1, wins=[0, 0], turns=4)
    return rows


def finish(debug, directory):
    _play_one_move(debug, 'e', qemu=True)
    win = observe(debug, directory, 'win')
    assert win['state'] == dict(board='xxxoo    ', player=1, winner=1, starts=1, wins=[1, 0], turns=5)
    _play_one_move(debug, 'space', qemu=True)
    reset = observe(debug, directory, 'reset')
    assert reset['state'] == dict(board=' ' * 9, player=2, winner=0, starts=2, wins=[1, 0], turns=0)
    debug.keyboard_press('escape', hold_ms=80, gap_ms=80)
    terminal = debug.run(timeout_ms=5000)
    assert terminal['outcome'] == 'guest_exit' and terminal['process']['termination']['code'] == 0
    return [win, reset]
