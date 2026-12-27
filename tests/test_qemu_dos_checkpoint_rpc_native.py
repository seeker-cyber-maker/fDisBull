"""The original COM writes one counter. Compare it before and after restoring."""
from base64 import b64decode
import os

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import digest
from support.dos_workspace_fixture import workspace_probe
from test_qemu_dos_workspace_native import _inputs, _launch, _mz, _open, _runtime_base, _word
from test_qemu_dosbox_parity_native import _exit_code, _owned_process, _qemu_launch_options, parity_inputs


# 0100 MOV AX,1234h / MOV [0120h],AX / INC word [0120h] / exit 37.
PROGRAM = bytes.fromhex('b83412a32001ff062001b8254ccd21').ljust(0x22, b'\0')


def _observe(debug):
    regs = debug.call('state.get_registers')
    address = dict(space='segmented', segment=regs['segments']['ds'], offset='0x00000120')
    value = debug.call('memory.read', dict(address=address, length=2, view='ram'))
    return (int(regs['instruction_pointer'], 16),
            int.from_bytes(b64decode(value['data_base64'], validate=True), 'little'))


def _step(debug):
    assert debug.call('execution.step', dict(mode='into'))['stop_reason']['kind'] == 'step'
    return _observe(debug)


def _restore(debug, saved):
    session, original = debug.session_id, debug.vm.process
    reply = debug.call('state.load', dict(session_id=session, artifact=saved['artifact'], sha256=saved['sha256']))
    assert reply['completed'] and reply['source_binding_restored'] and not reply['host_files_restored']
    assert reply['previous_session_id'] == session and original.poll() == 0
    assert reply['session_id'] == debug.session_id != session and debug.vm.process is not original
    assert reply['sha256'] == saved['sha256'] and reply['artifact'] == saved['artifact']
    with pytest.raises(ValueError, match='session_id'):
        debug.call('state.save', dict(session_id=session))
    with pytest.raises(ValueError, match='session_id'):
        debug.call('state.load', dict(session_id=session, artifact=saved['artifact']))
    assert debug.call('agent.capabilities')['session_id'] == debug.session_id
    assert _observe(debug) == (0x106, 0x1234)


def test_full_dos_checkpoint_resumes_once_hot_and_after_project_reopen(tmp_path, parity_inputs, record_property):
    tool = os.environ.get('FDISBULL_QEMU_IMG')
    if not tool:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1':
            pytest.fail('QEMU DOS checkpoint RPC requires FDISBULL_QEMU_IMG')
        pytest.skip('Select FDISBULL_QEMU_IMG for checkpoint RPC')
    game = tmp_path / 'game'
    game.mkdir()
    source = game / 'RESUME.COM'
    source.write_bytes(PROGRAM)
    record_property('source_sha256', digest(source))
    db = tmp_path / 'resume.fdb'
    options = dict(_qemu_launch_options(parity_inputs), qemu_checkpoint_tool=tool)
    with Project.create(db, source, image='com') as project:
        for qemu in (False, True):
            with (project.debugger(str(parity_inputs['qemu']), game, **options) if qemu else
                  project.debugger(str(parity_inputs['dosbox']), game, backend='dosbox')) as debug:
                first = _owned_process(debug, qemu=qemu)
                assert _step(debug)[0] == 0x103
                assert _step(debug) == (0x106, 0x1234)
                if qemu:
                    caps = debug.call('agent.capabilities')['checkpoints']
                    assert caps['methods'] == ['state.save', 'state.load'] and not caps['accepts_paths']
                    sid = debug.session_id
                    saved = debug.call('state.save', dict(session_id=sid, name='before-increment.qcow2'))
                    assert saved['session_id'] == sid and saved['completed']
                    assert saved['storage'] == 'project-artifact'
                    with pytest.raises(ValueError, match='full QEMU'):
                        debug.call('state.load', dict(session_id=sid, artifact=legacy['artifact']))
                    with pytest.raises(ValueError, match='SHA-256'):
                        debug.call('state.load', dict(session_id=sid, artifact=saved['artifact'], sha256='0'*64))
                    assert debug.vm.process is first and first.poll() is None
                    assert debug.session_id == sid and _observe(debug) == (0x106, 0x1234)
                else:
                    legacy = saved = debug.save_state(name='before-increment.sav')
                assert project.debug_state_info(saved['artifact'])['sha256'] == saved['sha256']
                assert _step(debug) == (0x10a, 0x1235)
                if qemu:
                    _restore(debug, saved)
                else:
                    debug.load_state(saved['artifact'])
                assert _observe(debug) == (0x106, 0x1234)
                assert _step(debug) == (0x10a, 0x1235)
                last = _owned_process(debug, qemu=qemu)
                assert _exit_code(debug.run(timeout_ms=10000), qemu=qemu) == 37
                record_property(('qemu' if qemu else 'dosbox') + '_state_sha256', saved['sha256'])
            assert first.poll() == last.poll() == 0 and source.read_bytes() == PROGRAM
    with Project(db) as reopened, reopened.debugger(str(parity_inputs['qemu']), game, **options) as debug:
        assert _observe(debug)[0] == 0x100
        _restore(debug, saved)
        final = debug.vm.process
        assert _step(debug) == (0x10a, 0x1235)
        assert _exit_code(debug.run(timeout_ms=10000), qemu=True) == 37
    assert final.poll() == 0 and source.read_bytes() == PROGRAM
    record_property('checkpoint_continuation_word', 0x1235)


@pytest.mark.parametrize('kind', ['com', 'mz'])
def test_local_checkpoint_restores_the_open_file_and_controls(tmp_path, kind, record_property):
    runtime = _inputs()
    build, root = tmp_path / 'build', tmp_path / 'private'
    build.mkdir()
    root.mkdir()
    com, markers = workspace_probe(build, runtime['NASM'])
    binary = root / ('PROBE.COM' if kind == 'com' else 'PROBE.EXE')
    binary.write_bytes(com if kind == 'com' else _mz(com))
    (root / 'EXIST.BIN').write_bytes(b'ABCD')
    (root / 'GONE.BIN').write_bytes(b'original')
    original = {p.name: digest(p) for p in root.iterdir()}
    record_property('source_sha256', original[binary.name])
    db = tmp_path / 'resume.fdb'
    with Project.create(db, binary, **({'image': kind} if kind == 'com' else {})) as project:
        with _launch(project, runtime, root) as debug:
            first, sid = debug.vm.process, debug.session_id
            base = _runtime_base(debug)
            point = debug.breakpoint(base + markers['open_ready'])['breakpoint_id']
            assert debug.run(timeout_ms=20000)['outcome'] == 'breakpoint'
            assert [h['position'] for h in _open(debug)['handles'] if h['dos_name'] == 'EXIST.BIN'] == [2]
            saved = debug.call('state.save', dict(session_id=sid))
            generation = saved['native_result']['metadata']['workspace']['generation']['artifact']
            assert saved['session_id'] == sid
            record_property('qemu_state_sha256', saved['sha256'])
    assert first.poll() == 0
    preserved = root.rename(tmp_path / 'preserved')
    with Project(db) as project, _launch(project, runtime, root, generation=generation) as debug:
        second, current = debug.vm.process, debug.session_id
        with pytest.raises(ValueError, match='session_id'):
            debug.call('state.load', dict(session_id=sid, artifact=saved['artifact']))
        restored = debug.call('state.load', dict(session_id=current, artifact=saved['artifact']))
        final = debug.vm.process
        assert second.poll() == 0 and final is not second
        assert restored['previous_session_id'] == current and restored['session_id'] not in (current, sid)
        assert restored['sha256'] == saved['sha256'] and restored['source_binding_restored']
        assert not restored['host_files_restored'] and restored['native_result']['workspace_restored']
        rebound = restored['native_result']['controls']['breakpoints'][point]
        debug.delete_breakpoint(rebound)
        opened = [h for h in _open(debug)['handles'] if h['dos_name'] == 'EXIST.BIN']
        assert len(opened) == 1 and opened[0]['size'] == 4 and opened[0]['position'] == 2
        record_property('restored_file_position', opened[0]['position'])
        done = debug.breakpoint(base + markers['done'])['breakpoint_id']
        assert debug.run(timeout_ms=15000)['outcome'] == 'breakpoint'
        continuation = debug.memory(base + markers['second_read'], length=2)['hex']
        assert continuation == '4344' and _word(debug, base + markers['status']) == 0xbeef
        record_property('restored_file_read_hex', continuation)
        debug.delete_breakpoint(done)
        assert debug.run(timeout_ms=10000)['outcome'] == 'guest_exit'
    assert final.poll() == 0 and not root.exists()
    assert {p.name: digest(p) for p in preserved.iterdir()} == original
