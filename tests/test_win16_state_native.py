"""Opt-in whole-machine recovery on the generated Win16 Snake entry.

The checkpoint is taken before any GUI input. Its first instruction jumps
from the declared entry to a known address. The same jump must run once
from the initial image, an in-session restore and a reopened project.
"""
import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest

from fdisbull.project import Project
from fdisbull.win16_state import checkpoint_observation
from test_win16_native import SNAKE_EXE_SHA256, SNAKE_INITIAL_SHA256


def _digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _at_entry(session):
    assert session.metadata['win16_cpus'] == 1
    assert session.rpc.command[session.rpc.command.index('-smp') + 1] == '1'
    assert session.metadata['native_checkpoints'] is True
    assert session.registers()['project_address'] == 'ne:2:0xa568'
    assert session.memory('ne:2:0xa568', length=2)['hex'] == 'eb53'
    return checkpoint_observation(session)


def _one_jump(session):
    step = session.step(count=1, timeout_ms=20000)
    assert step['completed'] is True and len(step['events']) == 1
    state = session.registers()
    assert state['cpu_mode'] == 'protected16' and state['project_address'] == 'ne:2:0xa5bd'
    return state['project_address'], state['general']


def test_real_win16_same_and_reopened_cpu_bound_checkpoint(tmp_path, record_property):
    names = ('FDISBULL_NE_QEMU', 'FDISBULL_NE_KERNEL', 'FDISBULL_NE_INITRAMFS',
             'FDISBULL_NE_SNAKE_EXE', 'FDISBULL_NE_SNAKE_INITIAL')
    if not all(os.environ.get(k) for k in names):
        if os.environ.get('FDISBULL_REQUIRE_NE_STATE') == '1':
            pytest.fail('Missing Win16 checkpoint runtime or generated application input')
        pytest.skip('Select the Win16 checkpoint runtime and declared Snake application')
    qemu, kernel, runtime, source, initial = [Path(os.environ[k]).resolve(strict=True) for k in names]
    game = tmp_path / 'program'
    game.mkdir()
    for origin, name, expected in ((source, 'PROGRAM.EXE', SNAKE_EXE_SHA256),
                                   (initial, 'INITIAL.BIN', SNAKE_INITIAL_SHA256)):
        assert _digest(origin) == expected
        shutil.copyfile(origin, game / name)
        assert _digest(game / name) == expected
    database = tmp_path / 'entry.fdb'
    options = dict(backend='wine-qemu', kernel=kernel, initramfs=runtime, window=True,
                   files=['PROGRAM.EXE', 'INITIAL.BIN'], boot_timeout_ms=600000)
    with Project.create(database, game / 'PROGRAM.EXE', image='ne') as project:
        project.analyze(max_instructions=300)
        with project.debugger(str(qemu), game, win16_cpus=1, memory_mib=8192, **options) as live:
            first = live.rpc.process
            entry = _at_entry(live)
            saved = live.save_state('win16-entry.sav')
            artifact = saved['artifact']
            info = project.debug_state_info(artifact)
            assert info['metadata']['win16_cpus'] == 1 and info['native_size'] > 0
            assert _at_entry(live) == entry
            reference = _one_jump(live)
            restored = live.load_state(artifact)
            assert first.poll() is not None
            second = live.rpc.process
            assert second is not first
            assert restored['source_selector_requalified'] is True
            assert restored['target_execution_during_requalification'] is False
            assert _at_entry(live) == entry
            assert _one_jump(live) == reference
        assert second.poll() is not None
    with Project(database) as reopened:
        with pytest.raises(ValueError, match='CPU'):
            reopened.debugger(str(qemu), game, state=artifact, win16_cpus=2, **options)
        assert not reopened._live_debuggers
        with reopened.debugger(str(qemu), game, state=artifact, **options) as fresh:
            assert fresh.metadata['restored_from'] == artifact
            assert fresh.run_id != live.run_id
            assert _at_entry(fresh) == entry
            assert _one_jump(fresh) == reference
        assert fresh.rpc.process.poll() is not None
        assert reopened.debug_state_info(artifact) == info
    assert _digest(source) == _digest(game / 'PROGRAM.EXE') == SNAKE_EXE_SHA256
    assert _digest(initial) == _digest(game / 'INITIAL.BIN') == SNAKE_INITIAL_SHA256
    record_property('saved_machine_sha256', info['metadata']['native_sha256'])
    record_property('source_sha256', SNAKE_EXE_SHA256)
    record_property('step_address', reference[0])
    record_property('entry_sha256', hashlib.sha256(json.dumps(entry, sort_keys=True).encode()).hexdigest())
    record_property('owners_reaped', 3)
