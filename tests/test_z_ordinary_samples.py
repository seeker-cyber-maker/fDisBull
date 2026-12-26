"""Opt-in ordinary-speed Rust-DOS sampling of two authored COM programs."""
from contextlib import contextmanager
import os

import pytest

from fdisbull.project import Project
from fdisbull.z_controller import ZController


pytestmark = pytest.mark.parametrize('real', [True, False], ids=['real', 'v86'])
SPIN = bytes.fromhex('90 40 eb fd')  # NOP, then increment AX forever.
EXIT = bytes.fromhex('b8 2a 4c cd 21')  # DOS exit with code 42.


@contextmanager
def ordinary_owner(tmp_path, real, code=SPIN):
    executable = os.environ.get('FDISBULL_NATIVE_RUST_DOS_BIN')
    if not executable:
        pytest.skip('requires FDISBULL_NATIVE_RUST_DOS_BIN')
    game = tmp_path / 'game'
    game.mkdir()
    program = game / 'DEMO.COM'
    program.write_bytes(code)
    db = tmp_path / 'demo.fdb'
    with Project.create(db, program, image='com') as project:
        project.analyze()
    actions = tmp_path / 'actions.py'
    actions.write_text('ACTIONS = {}\n')
    options = dict(backend='rust-dos', deterministic=False, native_extensions=True, real_mode=real)
    with ZController.open(db, executable, game, actions, debugger_options=options) as owner:
        session = owner.ctx.d
        assert session.deterministic is False
        # Distinguish an older binary from a client that dropped an offered feature.
        version = session.probe._json_request('GET', '/api/version', timeout=2.0)
        listing = owner.handle({'verb': 'list'})['result']
        if 'ordinary_sample_v1' not in version['features']:
            assert 'sample-contexts' in listing['unavailable_builtins']
            pytest.skip('fork lacks ordinary_sample_v1')
        assert session._native_feature('ordinary_sample_v1')
        assert 'sample-contexts' in listing['builtins']
        assert listing['builtin_parameters']['sample-contexts']['optional'] == {
            'probes': 12, 'guest_ms': 1, 'timeout_ms': 5000, 'linear_bytes': 0}
        assert 'call' in listing['builtins']
        assert 'call' not in listing.get('unavailable_builtins', [])
        assert listing['builtin_parameters']['call']['read_only'] is True
        # Reading a diagnostic is allowed. A raw command must never
        # advance the guest before the first ordinary sample.
        denied = owner.handle({'verb': 'call', 'params': {'method': 'execution.resume'}})
        assert denied['ok'] is False and 'Unsupported Rust-DOS call method' in denied['error']['message']
        probe = owner.handle({'verb': 'call', 'params': {'method': 'session.status'}})
        assert probe['ok'] and probe['result']['run'] == session.run_id
        capabilities = owner.handle({'verb': 'call', 'params': {'method': 'agent.capabilities'}})
        assert capabilities['ok'] and capabilities['result'] == probe['result']['capabilities']
        keyboard = owner.handle({'verb': 'call', 'params': {'method': 'input.keyboard.state'}})
        assert keyboard['ok'] and keyboard['result']['run'] == session.run_id
        assert keyboard['result']['keyboard']['owned_keys'] == 0
        entry = session.status()
        for key in ('run', 'instance', 'state_seq', 'stop_seq', 'icount'):
            assert entry[key] == probe['result'][key]
        assert entry['stop']['reason'] == 'program_start'
        assert entry['cpu_mode'] == ('real' if real else 'v86')
        yield owner


def sample(owner, guest_ms=2):
    reply = owner.handle({'verb': 'sample-contexts', 'params': {'probes': 3, 'guest_ms': guest_ms}})
    assert reply['ok'], reply
    result = reply['result']
    assert result['format'] == 'fdisbull-execution-context-samples-1'
    assert result['clock'] == 'ordinary' and result['fast_forward'] is False
    assert result['selector_candidates'] == [] and result['errors'] == []
    return result


def assert_preserved(owner, before):
    result = sample(owner)
    assert result['status'] == 'stopped' and result['completed_probes'] == 0
    assert result['stop']['kind'] == before['stop']['reason']
    assert [row['stop_seq'] for row in result['observations']] == [before['stop_seq']]
    after = owner.ctx.d.status()
    assert after['state'] == 'paused'
    for key in ('stop', 'stop_seq', 'state_seq', 'icount', 'cs_ip'):
        assert after[key] == before[key]
    assert after['activity']['emulated_ns'] == before['activity']['emulated_ns']


def test_ordinary_series_uses_relative_guest_intervals(tmp_path, real):
    with ordinary_owner(tmp_path, real) as owner:
        start = owner.ctx.d.status()
        result = sample(owner)
        assert result['status'] == 'sampled' and result['completed_probes'] == 3
        rows = result['observations']
        assert [row['index'] for row in rows] == [0, 1, 2, 3]
        assert rows[0]['stop']['kind'] == 'program_start'
        end = owner.ctx.d.status()
        assert end['state'] == 'paused' and end['stop']['reason'] == 'sample_time'
        for row, status in ((rows[0], start), (rows[-1], end)):
            regs = status['stop']['registers']
            assert row['cpu_mode'] == status['cpu_mode']
            assert (row['cs'], row['ip'], row['flags'], row['esp']) == (
                regs['cs'], regs['ip'], regs['eflags'], regs['esp'])
            assert row['guest_ns'] == status['activity']['emulated_ns']
            assert row['stop_seq'] == status['stop_seq']
            assert row['stop']['op'] == status['stop']['op']
        assert len({row['stop']['op'] for row in rows}) == len(rows)
        for prior, row in zip(rows, rows[1:]):
            assert row['stop']['kind'] == 'sample_time'
            assert row['state_seq'] == row['stop_seq'] > prior['stop_seq']
            assert row['requested_guest_ms'] == 2
            elapsed_ns = row['guest_ns'] - prior['guest_ns']
            assert elapsed_ns >= 2_000_000  # Ordinary batches may overshoot.
            assert row['observed_guest_ms'] == elapsed_ns / 1_000_000
        assert_preserved(owner, end)


def test_ordinary_breakpoint_interrupts_recipe(tmp_path, real):
    with ordinary_owner(tmp_path, real) as owner:
        session = owner.ctx.d
        point = session.breakpoint('1000:0101')
        reply = owner.handle({'verb': 'capture-action', 'params': {
            'name': 'observe', 'execute': True,
            'steps': [{'verb': 'sample-contexts', 'params': {'probes': 3, 'guest_ms': 100}},
                      {'verb': 'run', 'params': {'guest_ms': 10, 'fast_forward': False}}]}})
        assert not reply['ok'] and reply['error']['type'] == 'SamplingInterrupted'
        assert reply['recipe_progress'][-1]['active_step'] == 0
        result = reply['samples']
        assert result['status'] == 'stopped' and result['completed_probes'] == 1
        assert result['stop']['kind'] == 'breakpoint' and not result['errors']
        assert result['stop']['breakpoint_id'] == point['breakpoint_id']
        stopped = session.status()
        assert stopped['stop']['reason'] == 'breakpoint'
        assert stopped['stop_seq'] == result['observations'][-1]['stop_seq']
        assert int(result['observations'][-1]['ip'], 16) == 0x101
        assert_preserved(owner, stopped)
        assert session.delete_breakpoint(point)['deleted'] == point['breakpoint_id']


def test_ordinary_exit_ends_series(tmp_path, real):
    with ordinary_owner(tmp_path, real, EXIT) as owner:
        result = sample(owner, guest_ms=100)
        assert result['status'] == 'stopped' and result['completed_probes'] == 1
        assert result['stop']['kind'] == 'program_exit'
        assert [row['index'] for row in result['observations']] == [0]
        stopped = owner.ctx.d.status()
        assert stopped['state'] == 'paused' and stopped['program'] == ''
        assert stopped['stop']['reason'] == 'program_exit'
        assert stopped['stop_seq'] == result['stop']['seq']
