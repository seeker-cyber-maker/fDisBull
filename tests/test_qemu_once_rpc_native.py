"""Admit temporary client controls only for one stopped real-mode DOS program."""
from contextlib import contextmanager
import os

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import digest
from test_qemu_dos_process_native import assert_completion, launch_options, process_disk, process_runtime


# Set CX to two. Visit INC byte [0120] twice. Exit with the resulting byte.
LOOP = bytes.fromhex('b90200 fe062001 e2fa a02001 b44c cd21').ljust(33, b'\0')
# Call 010Ch, then DOS exit 37. The temporary return point is at 0103h.
CALL = bytes.fromhex('e80900 b8254ccd21').ljust(12, b'\x90') + bytes.fromhex('43 c3')


@pytest.fixture
def launch(tmp_path, process_runtime, process_disk, request, record_property):
    if os.environ.get('FDISBULL_REQUIRE_QEMU_CONTROL_RPC') != '1':
        pytest.skip('Select the DOS control RPC checks')
    assert os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1'
    assert request.config.option.maxfail == 1 and not getattr(request.config.option, 'numprocesses', None)
    options = launch_options(process_runtime, process_disk, qemu_clock='virtual',
                             qemu_checkpoint_tool=os.environ['FDISBULL_QEMU_IMG'])

    @contextmanager
    def run(code):
        program = tmp_path / 'ONCE.COM'
        program.write_bytes(code)
        with Project.create(tmp_path / 'one.fdb', program, image='com') as project:
            project.analyze(max_instructions=32)
            with project.debugger(process_runtime['executable'], tmp_path, **options) as debug:
                first = debug.vm.process
                caps = debug.call('agent.capabilities')['breakpoints']
                assert caps['once'] is True and caps['once_kinds'] == ['execution']
                yield debug
                final = debug.vm.process
            assert final.poll() == first.poll() == 0
        assert program.read_bytes() == code
        assert digest(process_disk['image']) == process_disk['prepared_sha256']
        assert digest(process_runtime['boot_image']) == process_disk['source_sha256']
        record_property('program_sha256', digest(program))
        record_property('qemu_sha256', digest(process_runtime['executable']))

    return run


def points(debug):
    return debug.call('breakpoints.list')['breakpoints']


def arm(debug, ip):
    address = dict(space='segmented', segment=debug.call('state.get_registers')['segments']['cs'],
                   offset=f'0x{ip:08X}')
    created = debug.call('breakpoints.create', dict(kind='execution', address=address, once=True))
    selected = [row for row in points(debug) if row['breakpoint_id'] == created['breakpoint_id']]
    assert created['once'] and len(selected) == 1 and selected[0]['once']
    assert selected[0]['rpc_address'] == address
    return created['breakpoint_id']


@pytest.mark.parametrize('route', ['run', 'step', 'timer'])
def test_one_stop_on_two_visits(launch, route, record_property):
    with launch(LOOP) as debug:
        initial = points(debug)
        point = arm(debug, 0x103)
        if route == 'step':
            row = debug.call('execution.step', dict(mode='into'))
            assert row['stop_reason'] == debug.call('session.status')['last_stop']
            result = row['native_result']
        else:
            result = debug.run(timeout_ms=10000, **({'guest_ms': 100} if route == 'timer' else {}))
        assert result['outcome'] == 'breakpoint'
        native = result['session']['stop_reason']
        assert native['breakpoint_ids'] == [point] and native['breakpoint_id'] == point
        assert result['consumed_breakpoint']['disposition'] == 'native-removed'
        assert points(debug) == initial
        stop = debug.call('session.status')['last_stop']
        assert stop['breakpoint_id'] == point and stop['consumed_breakpoint'] == result['consumed_breakpoint']
        result['consumed_breakpoint'].clear()
        assert debug.call('session.status')['last_stop'] == stop
        assert int(debug.call('state.get_registers')['instruction_pointer'], 16) == 0x103
        done = debug.run(timeout_ms=10000)
        assert_completion(debug, done, exit_code=2)
        record_property('visit_count', done['process']['termination']['code'])


@pytest.mark.parametrize('ip', [0x10c, 0x103])
def test_call_over_releases_both_controls_without_conflating_the_return(launch, ip):
    with launch(CALL) as debug:
        initial = points(debug)
        point = arm(debug, ip)
        hit = debug.call('execution.step', dict(mode='over'))
        assert hit['outcome'] == 'breakpoint' and not hit['step_over_completed']
        assert hit['native_result']['control']['released']
        assert points(debug) == initial
        reason = hit['stop_reason']
        assert debug.call('session.status')['last_stop'] == reason
        receipt = reason['consumed_breakpoint']
        assert receipt['breakpoint_id'] == point
        if ip == 0x103:
            assert 'breakpoint_id' not in reason and receipt['disposition'] == 'alias-preserved'
            assert set(receipt['breakpoint_ids']) == {point, hit['native_result']['control']['breakpoint_id']}
        else:
            assert reason['breakpoint_id'] == point and receipt['disposition'] == 'native-removed'
        assert int(hit['registers']['instruction_pointer'], 16) == ip
        assert_completion(debug, debug.run(timeout_ms=10000), exit_code=37)


def test_earlier_data_access_cannot_consume_the_coincident_pc(launch):
    with launch(LOOP) as debug:
        initial = points(debug)
        point = arm(debug, 0x107)
        watched = int(debug.registers()['linear_pc'], 16) + 0x20
        guard = debug.call('breakpoints.create', dict(kind='w',
            address=dict(space='linear', offset=f'0x{watched:08X}')))['breakpoint_id']
        hit = debug.run(timeout_ms=10000)
        assert hit['outcome'] == 'watchpoint' and 'consumed_breakpoint' not in hit
        assert debug.call('session.status')['last_stop']['breakpoint_ids'] == [guard]
        assert point in [row['breakpoint_id'] for row in points(debug)]
        debug.call('breakpoints.delete', dict(breakpoint_id=guard))
        hit = debug.run(timeout_ms=10000)
        assert hit['outcome'] == 'breakpoint' and hit['consumed_breakpoint']['breakpoint_id'] == point
        assert points(debug) == initial
        assert_completion(debug, debug.run(timeout_ms=10000), exit_code=2)


def test_live_once_refuses_checkpoint_replacement_and_history_until_resolved(launch):
    with launch(LOOP) as debug:
        sid, vm = debug.session_id, debug.vm
        snapshot = debug.call('state.save', dict(session_id=sid))
        point = arm(debug, 0x103)
        now = debug.clock_observe()['virtual_ns']
        count = debug.project.db.execute('SELECT count(*) FROM debug_artifacts').fetchone()[0]
        with pytest.raises(ValueError, match='one-shot'):
            debug.call('state.save', dict(session_id=sid))
        with pytest.raises(ValueError, match='one-shot'):
            debug.call('state.load', dict(session_id=sid, artifact=snapshot['artifact']))
        with pytest.raises(ValueError, match='one-shot'):
            debug.rewind_start()
        assert debug.project.db.execute('SELECT count(*) FROM debug_artifacts').fetchone()[0] == count
        assert debug.vm is vm and debug.session_id == sid and debug.clock_observe()['virtual_ns'] == now
        assert debug.call('breakpoints.delete', dict(breakpoint_id=point))['deleted']
        restored = debug.call('state.load', dict(session_id=sid, artifact=snapshot['artifact']))
        assert restored['source_binding_restored'] and debug.session_id != sid and vm.process.poll() == 0
        assert_completion(debug, debug.run(timeout_ms=10000), exit_code=2)


def test_unvisited_one_shot_expires_on_process_exit_before_restore(launch):
    with launch(LOOP) as debug:
        before = debug.save_state()
        old = debug.vm.process
        first, second = arm(debug, 0x11e), arm(debug, 0x11f)
        terminated = debug.run(timeout_ms=10000)
        assert_completion(debug, terminated, exit_code=2)
        assert debug.vm.process.poll() is None and 'consumed_breakpoint' not in terminated
        assert first not in debug.breakpoints and second not in debug.breakpoints
        assert set(terminated['expired_breakpoints']) == {first, second}
        loaded = debug.load_state(before['artifact'])
        assert loaded['source_binding_restored'] and old.poll() == 0
        assert_completion(debug, debug.run(timeout_ms=10000), exit_code=2)
