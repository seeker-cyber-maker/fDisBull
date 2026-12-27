"""Switch between a DESQview memory monitor and a separate DOS application."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from fdisbull.desqview_runtime import prepare_profile
from fdisbull.project import Project
from fdisbull.qemm_runtime import _FATVolume
from support.desqview_guest import MEMBER, tap, keys, observe, observe_program, program, read, run, screen, seek
from support.dos_guest_receiver import receive
from support.dos_process_fixture import digest
from test_qemu_desqview_native import assert_recovered, desqview_disk, reject_prior_evidence, retired
from test_qemu_dos_game_parity_native import _ATTT, _ATTT_SHA256


def _disk(folder, original, *, program=_ATTT, pin=_ATTT_SHA256):
    """Add one pinned original COM to a new copy. Never replace a guest file."""
    name = program.name
    assert name in ('ATTT.COM', 'DICE.COM')
    entry_name = name[:-4].encode('ascii').ljust(8) + b'COM'
    tool = os.environ.get('FDISBULL_QEMU_DOS_MCOPY')
    if not tool:
        if os.environ.get('FDISBULL_REQUIRE_DESQVIEW_NATIVE') == '1':
            pytest.fail('Select mcopy to prepare the game copy of the private DESQview disk')
        pytest.skip('Supply mcopy for DESQview application preparation')
    raw = original.read_bytes()
    assert len(raw) == 32 * 1024 * 1024
    assert sha256(raw).hexdigest() == os.environ['FDISBULL_DESQVIEW_IMAGE_SHA256']
    volume = _FATVolume(raw)
    assert volume.boot_drive == 'C:' and volume.bits == 16
    for offset in range(0, len(volume.root), 32):
        entry = volume.root[offset:offset+32]
        if entry[0] == 0:
            break
        assert entry[:11].upper() not in (entry_name, b'FDLOG   DAT')
    source = folder / name
    with source.open('xb') as f:
        f.write(program.read_bytes())
    assert digest(source) == pin
    os.utime(source, (978307200, 978307200))
    image = folder / 'desqview-game.img'
    with image.open('xb') as f:
        f.write(raw)
    subprocess.run([tool, '-m', '-i', str(image) + '@@' + str(volume.offset), str(source), '::' + name],
                   check=True, capture_output=True, stdin=subprocess.DEVNULL, timeout=20,
                   env={**os.environ, 'TZ': 'UTC'})
    updated = _FATVolume(image.read_bytes())
    assert updated.read('\\' + name, maximum=65536) == source.read_bytes()
    for path in (MEMBER, r'\DV\DV.COM', r'\DV\DV.EXE', r'\DV\DESQVIEW.DIR', r'\DV\DESQVIEW.DVO',
                 r'\DAUTO.BAT', r'\DCONFIG.SYS', r'\COMMAND.COM'):
        assert volume.read(path, maximum=4194304) == updated.read(path, maximum=4194304)
    return image


def _machine(project, image, pin, *, program=_ATTT, application_pin=_ATTT_SHA256):
    path = '\\' + program.name
    profile = prepare_profile(image, qemm=True, qemm_config_name='DCONFIG.SYS', startup=r'\DAUTO.BAT',
        modules=[r'\DV\DV.COM', MEMBER, r'\DV\DESQVIEW.DIR', r'\DV\DESQVIEW.DVO', path])
    assert profile['boot_image']['sha256'] == pin
    assert [m['sha256'] for m in profile['members'] if m['guest_path'] == 'C:' + path] == [application_pin]
    return project.machine(os.environ['FDISBULL_QEMU_DOS'], boot_image=image, guest_profile=profile,
        transport='pipe', firmware=os.environ['FDISBULL_QEMU_DOS_FIRMWARE'],
        checkpoint_tool=os.environ['FDISBULL_QEMU_IMG'])


def _command(debug, line):
    for char in line + '\n':
        chord = {'>': ('shift', '.'), ' ': ('space',), '\n': ('enter',)}.get(char, (char,))
        tap(debug, *chord)
    run(debug, 700)


def _cells(debug):
    raw = read(debug, 0xb8000, 4000, 'physical')[::2].decode('cp437')
    return [raw[i:i+80].replace('\0', ' ') for i in range(0, len(raw), 80)]


def _await_text(debug, label, accept):
    # Poll, never repeat input. Keep the contents of the user's disk and
    # screen out of reports, including timeout messages.
    for attempt in range(17):
        if attempt:
            run(debug, 230)
        rows = _cells(debug)
        if accept(rows):
            return rows
    raise AssertionError(f'Missing DESQview observation: {label}')


def _board(debug, expected, player, points):
    # The small window clips the text board. Use DESQview Zoom to expose
    # all nine cells, both score fields and the two horizontal dividers.
    def complete(rows):
        cells = ''.join(rows[y][x] for y in (10, 14, 18) for x in (30, 39, 48))
        return (cells == expected and all(rows[y][27:52] == '█' * 25 for y in (12, 16))
                and rows[4].split() == [str(points), 'PLAYER', str(player), '0'])
    rows = _await_text(debug, 'game board and score', complete)
    return dict(board=''.join(rows[y][x] for y in (10, 14, 18) for x in (30, 39, 48)),
                player=int(rows[4].split()[2]), points=int(rows[4].split()[0]))


def _file_output(rows):
    # Zoom removes the frame. In the smaller window the last physical
    # line is the CP437 bottom border. Ignore older TYPE results.
    if rows[-1].rstrip() == '╚' + '═' * 78 + '╝':
        rows = rows[:-1]
    lines = [row.strip(' ║│') for row in rows]
    locations = [i for i, line in enumerate(lines) if line == r'C:\>type fdlog.dat']
    if locations:
        tail = [line for line in lines[locations[-1]+1:] if line]
        if len(tail) == 2 and tail[1] == 'C:\\>':
            return tail[0]
    return None


def test_readback_uses_the_last_completed_type_command():
    command, prompt = r'C:\>type fdlog.dat', r'C:\>'
    old = [command, 'dvone', '', prompt]
    bordered = ['║' + line.ljust(78) + '║' for line in old]
    assert _file_output([*bordered, '╚' + '═' * 78 + '╝']) == 'dvone'
    assert _file_output(old + [command, 'dvtwo', '', prompt]) == 'dvtwo'
    assert _file_output(old + [command, 'dvtwo']) is None
    assert _file_output(old + [command, prompt]) is None
    assert _file_output([r'C:\>echo dvone>fdlog.dat', '', prompt]) is None


def _read_file(debug, expected):
    _command(debug, 'type fdlog.dat')
    rows = _await_text(debug, 'file readback and fresh prompt', lambda rows: _file_output(rows) == expected)
    return _file_output(rows)


# A prior observation on the selected 32 MiB layout suggests this linear
# location. It is only a candidate for a stop. Accept it only after fresh
# current-task, process, source and physical checks on both sides of restore.
_GAME_CANDIDATE = 0x20920
_AFTER_READ = 0x723 - 0x100 + 5


def _keyboard_return(debug, key, address):
    marker = debug.breakpoint(address)['breakpoint_id']
    try:
        # One physical make and break. Do not repeat either while waiting.
        lease = debug.keyboard_key_down(key)['lease']
        debug.keyboard_key_up(lease)
        for _ in range(6):
            stopped = debug.run(timeout_ms=1300)
            if stopped['outcome'] == 'breakpoint':
                assert marker in stopped['session']['stop_reason']['breakpoint_ids']
                break
            assert stopped['outcome'] in ('tracking-budget', 'timeout')
        else:
            raise TimeoutError('No DOS application keyboard return on this layout')
    finally:
        debug.delete_breakpoint(marker)
    assert not debug.input_state()['pending_edges'] and not debug.input_state()['leases']


def _game_key(project, debug, key, monitor):
    code = _ATTT.read_bytes()
    assert digest(_ATTT) == _ATTT_SHA256
    assert code[_AFTER_READ-5:_AFTER_READ] == bytes.fromhex('b80c08cd21')
    _keyboard_return(debug, key, _GAME_CANDIDATE + _AFTER_READ)
    view = observe_program(project, debug, code, _GAME_CANDIDATE, path=r'\ATTT.COM',
                           pin=_ATTT_SHA256, stop_offset=_AFTER_READ, ranges=2, verified_bytes=1736)
    assert view['epoch'] == monitor['epoch']
    assert all(view[k] != monitor[k] for k in ('handle', 'task', 'process', 'episode'))
    assert int(debug.registers()['registers']['rax'], 0) & 0xff == ord(key)

    # The program owns a mutable gap between its two verified source ranges.
    # Read it through both address spaces without treating it as source code.
    a, b = sorted(view['bindings'], key=lambda item: item['linear_start'])
    assert (a['linear_start'], a['length']) == (_GAME_CANDIDATE, 3)
    assert (b['linear_start'], b['length']) == (_GAME_CANDIDATE + 22, len(code)-22)
    physical = a['physical_start']
    assert b['physical_start'] == physical + 22 and physical // 4096 == (physical + 21) // 4096
    window = view.pop('window')
    assert read(debug, physical + 3, 19, 'physical') == window[3:22]
    assert window[3:12] == b'xx oo    ' and list(window[16:22]) == [1, 0, 1, 0, 0, 4]
    return view


def _confirm_game(project, debug, monitor):
    # Q selects an occupied cell. The screen and game counters must not change.
    view = _game_key(project, debug, 'q', monitor)
    run(debug, 680)
    _board(debug, 'xx oo    ', 1, 0)
    return view


def _play(project, debug, monitor, prior, *, change_file):
    keys(debug, 'alt', 's', '2')
    screen(debug, 'BudgetDOS')
    keys(debug, 'alt', 'z')
    mid = _board(debug, 'xx oo    ', 1, 0)
    fresh = _confirm_game(project, debug, monitor)
    assert fresh['handle'] == prior['handle'] and fresh['process'] == prior['process']
    assert all(prior[k] != fresh[k] for k in ('task', 'epoch', 'episode'))
    assert fresh['generation'] == fresh['process_generation'] == 0
    assert not fresh['created'] and not fresh['process_created']
    reject_prior_evidence(project, prior, fresh)
    final = _game_key(project, debug, 'e', monitor)
    assert all(final[k] == fresh[k] for k in ('task', 'process', 'handle', 'epoch', 'episode'))
    run(debug, 680)
    win = _await_text(debug, 'winner and score', lambda rows: (
        rows[11].split() == ['1', 'PLAYER', '1', '0'] and rows[12].strip() == 'WINS'))
    keys(debug, 'enter')
    reset = _board(debug, ' ' * 9, 2, 1)
    keys(debug, 'escape')
    _await_text(debug, 'return to prompt', lambda rows: rows[24].strip() == 'C:\\>')
    observed = dict(mid=mid, winner=int(win[11].split()[2]), reset=reset,
                    file=_read_file(debug, 'dvone'))
    if change_file:
        _command(debug, 'echo dvtwo>fdlog.dat')
        observed['changed'] = _read_file(debug, 'dvtwo')
    return observed, fresh['task']


def _restore(project, debug, control):
    owner = debug.vm.process
    restored = debug.load_state(control['artifact'])
    assert owner.poll() is not None
    assert restored['sha256'] == control['checkpoint'] and restored['checkpoint_epoch'] == 1
    assert not restored['source_binding_restored']
    assert restored['registers'] == control['cpu'] == debug.registers()
    prior = control['prior']
    fresh = observe(project, debug, program(control['image']), prior['base'])
    assert_recovered(project, dict(prior, window=bytes.fromhex(prior['window'])), fresh)
    screen(debug, 'Native═Target', 'Expanded Memory')
    return fresh


def _receiver(control):
    image = Path(control['image'])
    assert digest(image) == control['pin']
    with Project(control['database']) as project, _machine(project, image, control['pin']) as debug:
        assert debug.run_id != control['run']
        fresh = _restore(project, debug, control)
        assert fresh['epoch'] != control['hot_epoch']
        state, game = _play(project, debug, fresh, control['game'], change_file=False)
        owner = debug.vm.process
    assert owner.poll() is not None
    return dict(pid=os.getpid(), task=fresh['task'], game=game, epoch=fresh['epoch'], run=debug.run_id, state=state)


def test_desqview_application_io(tmp_path, desqview_disk, record_property):
    """A monitor and an independent game window on one disposable DOS disk."""
    image = _disk(tmp_path, desqview_disk)
    member = program(image)
    pin = digest(image)
    database = tmp_path / 'game.fdb'
    with Project.create(database, image, arch='x86', bits=32, base=0, entry=0) as project, \
            _machine(project, image, pin) as debug:
        run(debug, 5200)
        screen(debug, 'Open Window', 'Quit DESQview')
        keys(debug, 'enter')
        screen(debug, 'Native Target', 'Native Anchor')
        keys(debug, 'n', 't')
        screen(debug, 'Native═Target', 'Expanded Memory')
        first = observe(project, debug, member, seek(debug, member))
        keys(debug, 'alt', 'o', 'n', 'd')
        run(debug, 1600)
        screen(debug, 'BudgetDOS', r'C:\COMMAND.COM /E:2048')
        _command(debug, 'echo dvone>fdlog.dat')
        initial_file = _read_file(debug, 'dvone')
        _command(debug, 'attt')
        keys(debug, 'alt', 'z')
        _board(debug, ' ' * 9, 1, 0)
        keys(debug, 'q', '4', 'w', '5')
        mid = _board(debug, 'xx oo    ', 1, 0)
        game = _confirm_game(project, debug, first)
        keys(debug, 'alt', 'z')
        screen(debug, 'BudgetDOS')
        keys(debug, 'alt', 's')
        screen(debug, 'Switch Windows', 'Native Target')
        keys(debug, '1')
        screen(debug, 'Native═Target', 'Expanded Memory')
        prior = observe(project, debug, member, seek(debug, member, expected_base=first['base']))
        assert all(first[k] == prior[k] for k in ('base', 'task', 'handle', 'process', 'episode', 'epoch'))
        cpu = debug.registers()
        saved = debug.save_state(name='two-windows.qcow2')
        assert not saved['metadata']['runtime_tracking_controls_serialized']
        control = dict(database=str(database), image=str(image), pin=pin, run=debug.run_id, cpu=cpu,
                       artifact=saved['artifact'], checkpoint=saved['sha256'],
                       prior=dict(prior, window=prior['window'].hex()), game=game)
        hot = _restore(project, debug, control)
        control['hot_epoch'] = hot['epoch']
        state, hot_game = _play(project, debug, hot, game, change_file=True)
        assert state['mid'] == mid and state['file'] == initial_file
        owner = debug.vm.process
    assert owner.poll() is not None
    assert digest(image) == pin
    cold = receive(__file__, control)
    assert cold['run'] != control['run'] and cold['epoch'] not in (prior['epoch'], hot['epoch'])
    assert state == dict(cold['state'], changed='dvtwo')
    assert digest(image) == pin and digest(_ATTT) == _ATTT_SHA256
    with Project(database) as project:
        tasks = {prior['task'], hot['task'], cold['task'], game['task'], hot_game, cold['game']}
        assert len(tasks) == 6
        for task in tasks:
            retired(project, task)
        runs = project.debug_runs()['runs']
        assert len(runs) == 2 and all(row['ended'] is not None for row in runs)
    record_property('application_sha256', _ATTT_SHA256)
    record_property('prepared_sha256', pin)
    record_property('checkpoint_sha256', saved['sha256'])
    record_property('continuations', json.dumps(dict(initial_file=initial_file, initial_board=mid,
                    hot=state, cold=cold['state']), sort_keys=True))
    record_property('identity_scope', 'MS.COM monitor and ATTT.COM keyboard return in three epochs')
    record_property('game_verified_code_bytes', 1736)
    record_property('game_observations', 5)
    record_property('distinct_retired_tasks', len(tasks))


if __name__ == '__main__':
    print(json.dumps(_receiver(json.load(sys.stdin))))
