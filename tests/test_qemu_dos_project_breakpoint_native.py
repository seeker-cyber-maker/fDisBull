"""Explicit static execution points and data ranges on stopped DOS processes."""
import json
import os

import pytest

from fdisbull.cli import respond
from fdisbull.debugger import DebugWorkspace
from fdisbull.project import Project
from support.dos_process_fixture import digest, mz_exit
from test_qemu_dos_process_native import launch_options, process_disk, process_runtime
from test_qemu_dosbox_parity_native import _exit_code, _ip, _memory_bytes, _owned_process, _word


@pytest.fixture
def runtime(process_runtime, process_disk, request):
    if os.environ.get('FDISBULL_REQUIRE_QEMU_CONTROL_RPC') != '1':
        pytest.skip('Select DOS project controls')
    assert os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1'
    assert request.config.option.maxfail == 1 and not getattr(request.config.option, 'numprocesses', None)
    options = launch_options(process_runtime, process_disk, qemu_clock='virtual',
                             qemu_checkpoint_tool=os.environ['FDISBULL_QEMU_IMG'])
    yield process_runtime['executable'], options
    assert digest(process_disk['image']) == process_disk['prepared_sha256']
    assert digest(process_runtime['boot_image']) == process_disk['source_sha256']


def _wait(debug):
    start = debug.call('execution.continue')
    row = debug.call('execution.wait', dict(operation_id=start['operation_id'], timeout_ms=5000))
    assert row.get('running') is not True
    assert debug.call('execution.wait', dict(operation_id=start['operation_id'], timeout_ms=0)) == row
    return row['stop_reason']


def observe_relocated(path, executable, options, *, qemu, high_load):
    image, _ = mz_exit(high_load=high_load)
    game = path/'game'
    game.mkdir(parents=True)
    source, db = game/'POINTS.EXE', path/'points.fdb'
    source.write_bytes(image)
    with Project.create(db, source, image='mz') as project:
        project.analyze(max_instructions=32)
        base = project.regions(1)[0].start
    workspace = DebugWorkspace()
    owner = None

    def invoke(method, **params):
        request = dict(method=method, params=dict(project=str(db), **params))
        reply = json.loads(json.dumps(respond(request, debugger=workspace), allow_nan=False))
        assert reply['ok'], reply.get('error')
        return reply['result']

    try:
        doc = dict(format='fdisbull-script-1', steps=[dict(op='breakpoint', address=base+0x2c, view='static')])
        if qemu:
            doc['backend'] = 'qemu-dos'
        saved = invoke('debug-save-script', name='after-store.json', script=doc)
        run = invoke('debug-launch', executable=str(executable), game_dir=str(game), **options)['run']
        debug = workspace.sessions[run]
        owner = _owned_process(debug, qemu=qemu)
        entry = invoke('debug-registers', run=run, view='dos')
        load = _word(entry, 'cs') - 2
        assert int(entry['project_address'], 16) == base + 0x20
        point = invoke('debug-breakpoint', run=run, address=base+0x21, view='static')
        assert int(point['project_address'], 16) == base+0x21 and point['bytes_verified']
        assert bytes.fromhex(point['runtime_bytes']) == b'\xb8' + (load + 7).to_bytes(2, 'little')
        if qemu:
            assert int(point['address'], 16) == 16 * load + 0x21
            assert _wait(debug)['breakpoint_id'] == point['breakpoint_id']
        else:
            assert debug.run(timeout_ms=5000)['outcome'] == 'breakpoint'
        first = debug.registers(view='dos')
        assert _ip(first) == 1 and int(first['project_address'], 16) == base+0x21
        invoke('debug-delete-breakpoint', run=run, breakpoint_id=point['breakpoint_id'])
        report = invoke('debug-script', run=run, script_id=saved['script_id'])
        assert report['ok'] and report['completed_steps'] == 1 and report['script_sha256'] == saved['sha256']
        point = report['steps'][0]['result']
        assert int(point['project_address'], 16) == base+0x2c and point['bytes_verified']
        assert debug.run(timeout_ms=5000)['outcome'] == 'breakpoint'
        second = debug.registers(view='dos')
        assert _ip(second) == 12 and int(second['project_address'], 16) == base+0x2c
        assert _word(second, 'ds') - load == 7
        debug.delete_breakpoint(point['breakpoint_id'])
        assert _memory_bytes(debug, load*16+0x70, 2, qemu=qemu) == b'\xef\xbe'
        assert _exit_code(debug.run(timeout_ms=5000), qemu=qemu) == 42
        return first['project_address'], second['project_address']
    finally:
        workspace.close()
        assert source.read_bytes() == image
        if owner is not None:
            assert owner.poll() == 0


@pytest.mark.parametrize('high_load', [False, True])
def test_mz_public_project_breakpoints(tmp_path, runtime, high_load, record_property):
    observe_relocated(tmp_path/'qemu', *runtime, qemu=True, high_load=high_load)
    record_property('project_offsets', '21,2c')
    record_property('high_load', high_load)
    record_property('guest_exit', 42)


# A store below the watched range, two interior accesses and a store above it.
def range_image(access):
    body = 'c6062f0155 '
    body += {'w':'c60631016b c606330161', 'r':'a03101 a03301', 'rw':'c60631016b a03301'}[access]
    return bytes.fromhex(body + ' c606340175 b8254c cd21').ljust(0x30, b'\0') + b'\0B\0D\0'


def watch_range(path, executable, options, *, qemu, access, restore=False):
    path.mkdir(parents=True)
    program = range_image(access)
    binary = path/'WATCH.COM'
    binary.write_bytes(program)
    seen = []
    with Project.create(path/'watch.fdb', binary, image='com') as project:
        project.analyze(max_instructions=32)
        base = project.regions(1)[0].start
        with project.debugger(str(executable), path, **options) as debug:
            original = _owned_process(debug, qemu=qemu)
            machine = _word(debug.registers(), 'cs') * 16 + 0x130
            record = debug.breakpoint(base+0x30, view='static', length=4, access=access)
            controls = [row['breakpoint_id'] for row in record['breakpoints']]
            assert len(controls) == (1 if qemu else 4) and record['length'] == 4
            for index, offset in enumerate((1, 3)):
                if qemu and not index:
                    stop = _wait(debug)
                else:
                    native = debug.run(timeout_ms=5000)
                    stop = debug.call('session.status')['last_stop'] if qemu else native['session']['stop_reason']
                if qemu:
                    assert stop['kind'] == 'watchpoint' and stop['breakpoint_ids'] == controls
                    assert stop['watch_access'] == access
                    assert int(stop['watched_address'], 16) == machine
                    assert stop['watch_range'] == dict(start=hex(machine), length=4)
                    assert stop['access_address'] is None and stop['access_length'] is None
                else:
                    assert stop['kind'] == 'breakpoint' and stop['breakpoint_id'] == controls[offset]
                    assert int(stop['data_access']['address'], 16) == machine + offset
                data = _memory_bytes(debug, machine-1, 6, qemu=qemu)
                assert data == bytes([0x55, 0, 0x42 if access == 'r' else 0x6b, 0,
                                      0x61 if access == 'w' and index else 0x44, 0])
                if access == 'r' or (index and access == 'rw'):
                    assert _word(debug.registers(), 'eax', 'rax') & 0xff == data[offset+1]
                seen.append((offset, data))
                if qemu and not index and restore:
                    sid = debug.session_id
                    saved = debug.call('state.save', dict(session_id=sid))
                    loaded = debug.call('state.load', dict(session_id=sid, artifact=saved['artifact'], sha256=saved['sha256']))
                    assert loaded['source_binding_restored'] and original.poll() == 0 and debug.session_id != sid
                    old = controls[0]
                    fresh = loaded['native_result']['controls']['breakpoints'][old]
                    assert old != fresh
                    for key in (old, fresh):
                        with pytest.raises(ValueError):
                            debug.call('breakpoints.delete', dict(breakpoint_id=key))
                    rows = debug.call('breakpoints.list')['breakpoints']
                    current = next(r for r in rows if r['breakpoint_id'] == fresh)
                    assert 'project_address' not in current and 'rpc_address' not in current
                    assert current['length'] == 4 and current['access'] == access
                    controls = [fresh]
            for key in controls:
                debug.delete_breakpoint(key)
            final = _owned_process(debug, qemu=qemu)
            assert _exit_code(debug.run(timeout_ms=5000), qemu=qemu) == 37
        assert original.poll() == final.poll() == 0
    assert binary.read_bytes() == program
    return seen


@pytest.mark.parametrize('access', ['w', 'r', 'rw'])
def test_range_watch_survives_restore_with_new_identity(tmp_path, runtime, record_property, access):
    rows = watch_range(tmp_path/'qemu', *runtime, qemu=True, access=access, restore=True)
    assert [offset for offset, _ in rows] == [1, 3]
    record_property('access', access)
    record_property('guest_offsets', '1,3')
    record_property('reported_watch_base', '130')
    record_property('guest_exit', 37)


def test_word_store_crosses_first_byte_of_project_range(tmp_path, runtime, record_property):
    # Store 1234h at 012Fh. Its upper byte is the first byte in the watch.
    image = bytes.fromhex('c7062f013412 b8254c cd21').ljust(0x34, b'\0')
    binary = tmp_path/'WORD.COM'
    binary.write_bytes(image)
    executable, options = runtime
    with Project.create(tmp_path/'word.fdb', binary, image='com') as project:
        project.analyze(max_instructions=8)
        with project.debugger(str(executable), tmp_path, **options) as debug:
            owner = debug.vm.process
            watched = _word(debug.registers(), 'cs') * 16 + 0x130
            point = debug.breakpoint(project.regions(1)[0].start+0x30, view='static', access='w', length=4)
            stop = _wait(debug)
            assert stop['kind'] == 'watchpoint' and stop['breakpoint_ids'] == [point['breakpoint_id']]
            assert stop['watched_address'] == hex(watched) and stop['watch_range'] == dict(start=hex(watched), length=4)
            assert stop['access_address'] is None and stop['access_length'] is None
            assert _memory_bytes(debug, watched-1, 5, qemu=True) == bytes.fromhex('3412000000')
            assert debug.call('breakpoints.delete', dict(breakpoint_id=point['breakpoint_id']))['deleted']
            assert _exit_code(debug.run(timeout_ms=5000), qemu=True) == 37
        assert owner.poll() == 0
    assert binary.read_bytes() == image
    record_property('observed_bytes', '3412000000')
    record_property('guest_exit', 37)


def original_board(path, executable, options, *, qemu):
    from test_qemu_dos_game_parity_native import _ATTT, _ATTT_SHA256, _round_state
    assert digest(_ATTT) == _ATTT_SHA256
    path.mkdir(parents=True)
    binary = path/'ATTT.COM'
    binary.write_bytes(_ATTT.read_bytes())
    with Project.create(path/'board.fdb', binary, image='com') as project:
        project.analyze(max_instructions=4096)
        base = project.regions(1)[0].start
        with project.debugger(str(executable), path, **options) as debug:
            owner = _owned_process(debug, qemu=qemu)
            # The original program requests a DOS read at 0723h. Stop
            # before entering the keyboard callback, then arm the board.
            point = debug.breakpoint(base+0x623, view='static')
            assert point['runtime_bytes'].lower() == 'b80c08'
            stopped = _wait(debug)
            assert stopped['breakpoint_id'] == point['breakpoint_id']
            debug.delete_breakpoint(point['breakpoint_id'])
            site = debug.registers(view='dos')
            assert _ip(site) == 0x723 and int(site['project_address'], 16) == base+0x623
            first = _round_state(debug, qemu=qemu)
            assert first['board'] == ' ' * 9 and first['turns'] == 0
            watch = debug.breakpoint(base+3, view='static', access='w', length=9)
            controls = [x['breakpoint_id'] for x in watch['breakpoints']]
            assert len(controls) == (1 if qemu else 9)
            if qemu:
                assert debug.clock_advance(750_000_000, timeout_ms=5000)['clock_budget']['deadline_reached']
            else:
                assert debug.run(timeout_ms=5000, guest_ms=750, fast_forward=True)['outcome'] == 'guest_time'
            assert bytes.fromhex(debug.memory(base+3, view='static', length=9)['hex']) == b' ' * 9
            assert debug.keyboard_press('w', hold_ms=40, gap_ms=40)
            if qemu:
                event = debug.clock_advance(750_000_000, timeout_ms=5000)
                assert event['outcome'] == 'watchpoint'
                reason = debug.call('session.status')['last_stop']
                assert reason['watch_range']['length'] == 9 and reason['breakpoint_ids'] == controls
            else:
                event = debug.run(timeout_ms=5000, guest_ms=750, fast_forward=True)
                assert event['session']['stop_reason']['breakpoint_id'] == controls[1]
            board = _round_state(debug, qemu=qemu)['board']
            assert board == ' x       '
            assert bytes.fromhex(debug.memory(base+3, view='static', length=9)['hex']) == board.encode('ascii')
            for key in controls:
                debug.delete_breakpoint(key)
            if qemu:
                # The board write preempts the timed key release. Discard
                # just that undelivered edge and release the existing hold.
                assert event['input_delivery']['state'] == 'cancelled'
                held = debug.input_state()['leases']
                assert len(held) == 1
                lease, = held
                assert held[lease]['key'] == 'w'
                resolved = debug.input_cancel_pending()
                assert resolved['cancelled_edges'] == 1 and resolved['retained_dispatched_holds'] == [lease]
                debug.keyboard_key_up(lease)
                debug.input_schedule(1_000_000)
                resumed = debug.clock_advance(750_000_000, timeout_ms=5000)
                assert resumed['clock_budget']['deadline_reached'] and resumed['input_delivery']['state'] == 'dispatched'
                assert not debug.input_state()['pending_edges'] and not debug.input_state()['leases']
            else:
                assert debug.run(timeout_ms=5000, guest_ms=750, fast_forward=True)['outcome'] == 'guest_time'
                keys = debug.keyboard_state()['keyboard']
                assert keys['pending_events'] == keys['owned_keys'] == 0
            last = _round_state(debug, qemu=qemu)
            assert last == dict(board=board, player=2, winner=0, starts=1, wins=[0, 0], turns=1)
            public = bytes.fromhex(debug.memory(base+3, view='static', length=19)['hex'])
            assert public[:9] == board.encode('ascii') and public[13:] == bytes([2, 0, 1, 0, 0, 1])
        assert owner.poll() == 0
    assert digest(binary) == digest(_ATTT) == _ATTT_SHA256
    return last


def test_original_tic_tac_toe_await_then_watch_second_square(tmp_path, runtime, record_property):
    result = original_board(tmp_path/'qemu', *runtime, qemu=True)
    record_property('board', result['board'])
    record_property('turns', result['turns'])
    record_property('next_player', result['player'])


def test_static_once_and_maximum_watch_at_last_byte(tmp_path, runtime, record_property):
    # Twice increment the last byte of a 256-byte buffer and return its value.
    # 0103 inc byte [02ff] / 0107 loop 0103 / 0109 mov al,[02ff].
    image = bytes.fromhex('b90200 fe06ff02 e2fa a0ff02 b44c cd21').ljust(0x200, b'\0')
    binary = tmp_path/'TWICE.COM'
    binary.write_bytes(image)
    executable, options = runtime
    with Project.create(tmp_path/'twice.fdb', binary, image='com') as project:
        project.analyze(max_instructions=12)
        start = project.regions(1)[0].start
        with project.debugger(str(executable), tmp_path, **options) as debug:
            owner = debug.vm.process
            base = _word(debug.registers(), 'cs') * 16
            once = debug.breakpoint(start+3, view='static', once=True)['breakpoint_id']
            data = debug.breakpoint(start+0x100, view='static', access='w', length=256)
            assert data['length'] == 256 and len(data['breakpoints']) == 1
            first = debug.run(timeout_ms=5000)
            assert first['outcome'] == 'breakpoint' and first['consumed_breakpoint']['breakpoint_id'] == once
            assert all(item['breakpoint_id'] != once for item in debug.call('breakpoints.list')['breakpoints'])
            assert _memory_bytes(debug, base+0x2ff, 1, qemu=True) == b'\0'
            for count in (1, 2):
                result = debug.run(timeout_ms=5000)
                assert result['outcome'] == 'watchpoint'
                stop = debug.call('session.status')['last_stop']
                assert stop['breakpoint_ids'] == [data['breakpoint_id']]
                assert stop['watch_range'] == dict(start=hex(base+0x200), length=256)
                assert _memory_bytes(debug, base+0x200, 256, qemu=True) == bytes(255) + bytes([count])
            debug.delete_breakpoint(data['breakpoint_id'])
            assert _exit_code(debug.run(timeout_ms=5000), qemu=True) == 2
        assert owner.poll() == 0
    assert binary.read_bytes() == image
    record_property('watch_bytes', 256)
    record_property('last_byte', 2)
    record_property('guest_exit', 2)
