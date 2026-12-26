"""Opt-in normal-speed context sampling on the same authored DOS loop."""
import os

import pytest

from fdisbull.project import Project
from fdisbull.z_controller import ZController


RUST_CASES = [
    pytest.param(
        'FDISBULL_NATIVE_RUST_DOS_BIN' if native else 'RUST_DOS_BIN',
        dict(backend='rust-dos', deterministic=True, native_extensions=native, real_mode=real),
        id=('fork' if native else 'ordinary') + ('-real' if real else '-v86'),
    )
    for native in (False, True) for real in (True, False)
]


def open_loop(tmp_path, variable, options):
    executable = os.environ.get(variable)
    if not executable:
        pytest.skip(f'requires {variable}')
    game = tmp_path / 'game'
    game.mkdir()
    program = game / 'SPIN.COM'
    # Same loop as test_rust_dos_deterministic: NOP, then increment AX forever.
    program.write_bytes(bytes.fromhex('90 40 ebfd'))
    db = tmp_path / 'spin.fdb'
    with Project.create(db, program, image='com') as project:
        project.analyze()
    actions = tmp_path / 'actions.py'
    actions.write_text('ACTIONS = {}\n')
    return ZController.open(db, executable, game, actions, debugger_options=options)


def sample(controller):
    reply = controller.handle({'verb': 'sample-contexts', 'params': {'probes': 3, 'guest_ms': 2}})
    assert reply['ok'], reply
    result = reply['result']
    assert result['format'] == 'fdisbull-execution-context-samples-1'
    assert result['fast_forward'] is False
    assert not result['errors']
    return result


def assert_preserved(controller, before):
    result = sample(controller)
    assert result['status'] == 'stopped' and result['completed_probes'] == 0
    assert result['stop']['kind'] == before['stop']['reason']
    assert len(result['observations']) == 1
    assert result['observations'][0]['stop_seq'] == before['stop_seq']
    after = controller.ctx.d.status()
    assert after['state'] == 'paused'
    for key in ('stop', 'stop_seq', 'icount', 'cs_ip'):
        assert after[key] == before[key]
    assert after['activity']['emulated_ns'] == before['activity']['emulated_ns']


@pytest.mark.parametrize('variable,options', [
    pytest.param('FDISBULL_DOSBOX', dict(backend='dosbox'), id='dosbox'),
    *RUST_CASES,
])
def test_live_sample_contexts(tmp_path, variable, options):
    with open_loop(tmp_path, variable, options) as controller:
        session = controller.ctx.d
        if options['backend'] == 'dosbox':
            # The original DOSBox-X sampler leaves a startup stop alone.
            # Step over the authored NOP to enter its sampling window.
            before = session.status()['state_revision']
            kept = sample(controller)
            assert kept['initial_stop']['kind'] == 'startup'
            assert kept['status'] == 'stopped' and kept['completed_probes'] == 0
            assert session.status()['state_revision'] == before
            session.step()
        start = session.status()
        if options['backend'] == 'rust-dos':
            reported = controller.handle({'verb': 'session-status'})['result']
            assert reported['stop_reason'] == 'program_start'
            assert reported['guest_time_ns'] == start['activity']['emulated_ns']
        initial = session.registers()
        result = sample(controller)
        assert result['status'] == 'sampled' and result['completed_probes'] == 3
        rows = result['observations']
        assert [row['index'] for row in rows] == [0, 1, 2, 3]
        end = session.status()
        for row, regs in [(rows[0], initial), (rows[-1], session.registers())]:
            assert row['cpu_mode'] == regs.get('native_cpu_mode', regs['cpu_mode'])
            assert row['cs'] == regs['segments']['cs']
            assert row['ip'] == regs['instruction_pointer']
        elapsed = [row['observed_guest_ms'] for row in rows[1:]]
        assert all(ms > 0 for ms in elapsed)
        if options['backend'] == 'dosbox':
            assert end['state'] == 'stopped'
            assert all(ms >= 2 for ms in elapsed)
            return

        assert start['stop']['reason'] == 'program_start'
        assert end['state'] == 'paused' and end['stop']['reason'] == 'time'
        reported = controller.handle({'verb': 'session-status'})['result']
        assert reported['stop_reason'] == 'time'
        assert reported['guest_time_ns'] == end['activity']['emulated_ns']
        # Deterministic runs target whole milliseconds from the previous stop.
        assert rows[0]['cpu_mode'] == ('real' if options['real_mode'] else 'v86')
        assert rows[0]['guest_ns'] == start['activity']['emulated_ns']
        assert rows[-1]['guest_ns'] == end['activity']['emulated_ns']
        assert rows[-1]['stop_seq'] == end['stop_seq']
        for prior, row in zip(rows, rows[1:]):
            assert row['guest_ns'] // 1_000_000 == prior['guest_ns'] // 1_000_000 + 2
            assert row['observed_guest_ms'] == (row['guest_ns'] - prior['guest_ns']) / 1_000_000
        assert_preserved(controller, end)


@pytest.mark.parametrize('variable,options', RUST_CASES)
def test_live_sample_preserves_debugger_breakpoint(tmp_path, variable, options):
    with open_loop(tmp_path, variable, options) as controller:
        session = controller.ctx.d
        point = session.breakpoint('1000:0101')
        hit = session.run(guest_ms=100)
        assert hit['outcome'] == 'breakpoint'
        stopped = session.status()
        assert stopped['stop']['breakpoint'] == point['breakpoint_id']
        assert_preserved(controller, stopped)
        assert session.delete_breakpoint(point)['deleted'] == point['breakpoint_id']


@pytest.mark.parametrize('variable,options', RUST_CASES)
def test_breakpoint_inside_the_first_interval_ends_the_whole_request(tmp_path, variable, options):
    with open_loop(tmp_path, variable, options) as controller:
        session = controller.ctx.d
        point = session.breakpoint('1000:0101')
        start = session.status()
        result = sample(controller)
        assert result['completed_probes'] == 1 and result['status'] == 'stopped'
        assert result['stop']['kind'] == 'breakpoint'
        assert result['stop']['breakpoint_id'] == point['breakpoint_id']
        stopped = session.status()
        assert stopped['stop']['reason'] == 'breakpoint'
        assert stopped['stop_seq'] > start['stop_seq']
        assert stopped['stop_seq'] == result['observations'][-1]['stop_seq']
        assert int(result['observations'][-1]['ip'], 16) == 0x101
        assert_preserved(controller, stopped)
        # A retained recipe must not run the next timed interval when
        # sampling returns a preserved stop instead of a full series.
        recipe = controller.handle({'verb': 'capture-action', 'params': {
            'name': 'observe', 'execute': True,
            'steps': [{'verb': 'sample-contexts'},
                      {'verb': 'run', 'params': {'guest_ms': 10, 'fast_forward': False}}]}})
        assert not recipe['ok'] and recipe['samples']['status'] == 'stopped'
        assert recipe['recipe_progress'][-1]['active_step'] == 0
        assert session.status()['stop'] == stopped['stop']
        assert session.delete_breakpoint(point)['deleted'] == point['breakpoint_id']
