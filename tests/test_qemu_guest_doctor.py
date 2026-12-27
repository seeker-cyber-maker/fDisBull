"""Admission and isolation for an explicitly selected FreeDOS doctor profile."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from fdisbull.doctor import doctor
from fdisbull.project import Project


@pytest.mark.parametrize('absent', [
    ('freedos_runtime',), ('dos_mcopy',), ('qemu_checkpoint_tool',),
    ('freedos_runtime', 'dos_mcopy'), ('freedos_runtime', 'qemu_checkpoint_tool'),
    ('dos_mcopy', 'qemu_checkpoint_tool'),
])
def test_partial_guest_profile_never_degrades_to_the_core(tmp_path, monkeypatch, absent):
    args = dict(freedos_runtime=tmp_path/'unused', dos_mcopy=sys.executable, qemu_checkpoint_tool=sys.executable)
    monkeypatch.setenv('FDISBULL_FREEDOS_RUNTIME', str(tmp_path/'implicit'))
    monkeypatch.setattr(subprocess, 'Popen', lambda *a, **kw: pytest.fail('Unexpected launch'))
    output = tmp_path/'evidence'
    report = doctor(backend='qemu-dos', executable=sys.executable, output=output,
                    **{k: v for k, v in args.items() if k not in absent})
    assert report['status'] == 'failed' and report['guest_os_validation'] == 'not_run'
    assert report['checks'][-1]['name'] == 'FreeDOS input admission'
    assert 'together' in report['checks'][-1]['error']
    assert report['process_cleanup']['spawned'] == 0
    assert json.loads((output/'receipt.json').read_text()) == report


@pytest.mark.parametrize('profile', ['dosbox', 'dosbox-qemu', 'wine-qemu'])
def test_guest_options_do_not_route_to_other_doctors(tmp_path, profile):
    with pytest.raises(ValueError, match='qemu-dos'):
        doctor(backend=profile, executable='unavailable', freedos_runtime=tmp_path)


@pytest.mark.parametrize('bad', ['missing', 'empty', 'malformed', 'wrong-type'])
def test_invalid_runtime_never_launches_a_machine(bad, tmp_path, monkeypatch):
    runtime = tmp_path / 'component'
    if bad == 'malformed':
        runtime.mkdir()
        (runtime/'manifest.json').write_text('{}')
    if bad == 'wrong-type':
        runtime = False
    if bad == 'empty':
        runtime = ''
    monkeypatch.setattr(subprocess, 'Popen', lambda *a, **kw: pytest.fail('Unexpected launch'))
    result = doctor(backend='qemu-dos', executable=sys.executable, freedos_runtime=runtime,
                    dos_mcopy=sys.executable, qemu_checkpoint_tool=sys.executable)
    assert result['status'] == 'failed' and not result['native_state_restored']
    assert result['checks'][-1]['name'] == 'FreeDOS input admission'
    assert result['process_cleanup'] == dict(spawned=0, reaped=True, forced=False)


def test_failed_profile_is_reported_by_cli_without_dosbox(tmp_path):
    import fdisbull
    env = {k: v for k, v in os.environ.items() if 'DOSBOX' not in k.upper()}
    env['PYTHONPATH'] = str(Path(fdisbull.__file__).resolve().parent.parent)
    call = subprocess.run([sys.executable, '-B', '-m', 'fdisbull', 'doctor', '--backend', 'qemu-dos',
                           '--executable', sys.executable, '--freedos-runtime', str(tmp_path)],
                          cwd=tmp_path, env=env, capture_output=True, text=True, timeout=20)
    assert call.returncode == 1, call.stderr
    reply = json.loads(call.stdout)
    assert reply['ok'] and reply['result']['status'] == 'failed'
    assert reply['result']['process_cleanup']['spawned'] == 0


def test_guest_program_matches_the_readable_source(tmp_path):
    import fdisbull
    from fdisbull.qemu_guest_doctor import PROGRAM
    from support.dos_process_fixture import assemble
    nasm = os.environ.get('NASM') or shutil.which('nasm')
    if not nasm:
        if os.environ.get('FDISBULL_REQUIRE_DOS_MODE_FIXTURES') == '1':
            pytest.fail('Select NASM to verify the packaged FreeDOS program')
        pytest.skip('Select NASM to compare the packaged program')
    source = (Path(fdisbull.__file__).parent / 'dos_guest' / 'qemu_doctor.asm').read_text()
    assert assemble(tmp_path, 'check', source, nasm) == PROGRAM
    assert sha256(PROGRAM).hexdigest() == '0135b3fdabdbf0cc89d9127dc243bfb98a4cba8a8e5105f32bc27dd5321e8509'


def test_dos_guest_doctor_is_discoverable_without_launching_or_selecting_a_dosbox(monkeypatch):
    from fdisbull.capabilities import capabilities
    monkeypatch.setattr(subprocess, 'Popen', lambda *a, **kw: pytest.fail('Catalog started a tool'))
    report = capabilities()
    item, = [row for row in report['capabilities'] if row['id'] == 'debug.qemu-dos']
    assert 'dos-backend' not in item['requires'] and 'qemu-system' in item['requires']
    assert item['runtime_validation'] == 'not_run' and item['implementation'] == 'partial'
    assert 'cli:doctor --backend qemu-dos' in item['interfaces']
    assert 'cli:z-controller --backend qemu-dos' in item['interfaces']
    assert {'qemu_guest_doctor.py', 'z_qemu.py'} <= set(item['providers'])
    assert 'dosbox_rpc.py' not in item['providers']
    assert item['guest_inputs'] == ['freedos_runtime', 'dos_mcopy', 'qemu_checkpoint_tool']
    assert all(report['sources'][name]['status'] == 'read' for name in item['providers'])


@pytest.mark.parametrize('marker', ['checkout', 'worktree', 'broken-link'])
def test_private_doctor_output_keeps_temporary_objects_out_of_git(tmp_path, monkeypatch, marker):
    from fdisbull.target_storage import _disposable_store, TargetStore

    repo = tmp_path / 'checkout'
    scratch = repo / 'work' / 'private'
    scratch.mkdir(parents=True)
    if marker == 'checkout':
        (repo / '.git').mkdir()
    elif marker == 'worktree':
        (repo / '.git').write_text('gitdir: elsewhere')
    else:
        (repo / '.git').symlink_to(tmp_path / 'missing')
    output = tmp_path / 'doctor'
    output.mkdir()
    unrelated = tmp_path / 'other-projects'
    monkeypatch.setenv('FDISBULL_TARGET_STORE', str(unrelated))
    database = scratch / 'private.fdb'
    binary = scratch / 'TEST.COM'
    binary.write_bytes(bytes.fromhex('b8254ccd21'))
    with pytest.raises(RuntimeError, match='interrupted'):
        with _disposable_store(database, scratch / 'objects', private_output=output):
            with Project.create(database, binary, image='com') as project:
                created = project.db.store.root
                assert created.parent == output and created.stat().st_mode & 0o077 == 0
            with Project(database) as project:
                assert project.db.store.root == created
                assert project.regions(1)[0].data == binary.read_bytes()
            raise RuntimeError('interrupted')
    assert not list(output.iterdir()) and not (scratch / 'objects').exists()
    assert not unrelated.exists() and TargetStore().root == unrelated
    for invalid in (None, scratch):
        with pytest.raises(ValueError, match='outside Git'):
            with _disposable_store(database, scratch / 'objects', private_output=invalid):
                pytest.fail('admitted a store in Git')
    assert not (scratch / 'objects').exists()


def test_disposable_store_matches_only_the_selected_project_and_unwinds_on_failure(tmp_path, monkeypatch):
    from fdisbull.target_storage import _disposable_store
    source, target = tmp_path / 'ONE.COM', tmp_path / 'doctor.fdb'
    source.write_bytes(bytes.fromhex('b8254ccd21'))
    normal, private = tmp_path / 'normal-objects', tmp_path / 'private-objects'
    monkeypatch.setenv('FDISBULL_TARGET_STORE', str(normal))
    with pytest.raises(RuntimeError, match='stop'):
        with _disposable_store(target, private):
            with Project.create(target, source, image='com') as p:
                assert p.db.store.root == private and not normal.exists()
            with Project(target) as p:
                assert p.db.store.root == private and p.regions(1)[0].data == source.read_bytes()
            with Project.create(tmp_path / 'other.fdb', source, image='com') as p:
                assert p.db.store.root == normal
            assert os.environ['FDISBULL_TARGET_STORE'] == str(normal)
            raise RuntimeError('stop')
    with Project(target) as p:
        assert p.db.store.root == normal
    assert normal.is_dir() and private.is_dir()


@pytest.fixture
def boot_peer(monkeypatch):
    from types import SimpleNamespace
    from fdisbull import qemu_guest_doctor as guest
    from fdisbull.qemu_pending_events import BOUNDARY, COMMAND, MODEL

    order = []
    vm = SimpleNamespace(transport='pipe', qmp_commands={COMMAND}, process=SimpleNamespace(poll=lambda: None),
                         session_revision=SimpleNamespace(snapshot=lambda: dict(state_revision=5)))
    status = dict(session_id='origin', state='stopped', state_revision=6, process=dict(state='active'),
                  native_state=dict(running=False), pending_events=dict(model=MODEL, boundary=BOUNDARY,
                                                                   **{'event-count': 1}))
    monkeypatch.setattr(guest.time, 'sleep', lambda s: order.append(('sleep', s)))
    cpu = [dict(ip=0x100), dict(ip=0x100)]

    def call(action, params):
        assert params == dict(session_id='origin')
        order.append(action)
        return status

    debug = SimpleNamespace(vm=vm, session_id='origin', registers=lambda: cpu.pop(0),
                            _runtime_lifetime=lambda: {'epoch': 'boot'}, call=call)
    return guest, debug, order, cpu, status


@pytest.mark.parametrize('pipe, extension', [(True, True), (False, True), (True, False)])
def test_deferred_boot_event_precedes_the_strict_dos_read(boot_peer, pipe, extension):
    guest, debug, order, _, status = boot_peer
    if not pipe:
        debug.vm.transport = 'unix'
    if not extension:
        debug.vm.qmp_commands.clear()
    if not (pipe and extension):
        del status['pending_events']
    receipt = guest._settle_boot(debug)
    if pipe and extension:
        assert order == ['session.status']
        assert receipt['pending_events'] == 1 and receipt['wait_ms'] == 0
    else:
        assert order == [('sleep', 1.1), 'session.status']
        assert receipt['pending_events'] is None and receipt['wait_ms'] == 1100
    assert receipt['revision_after'] == receipt['revision_before'] + 1


@pytest.mark.parametrize('change', ['cpu', 'running', 'session', 'batch', 'count', 'lifetime', 'owner'])
def test_invalid_boot_boundary_does_not_reissue_or_downgrade(boot_peer, change):
    guest, debug, order, cpu, status = boot_peer
    if change == 'cpu':
        cpu[1]['ip'] += 1
    elif change == 'running':
        status['native_state']['running'] = True
    elif change == 'session':
        status['session_id'] = 'other'
    elif change == 'batch':
        del status['pending_events']
    elif change == 'count':
        status['pending_events']['event-count'] = True
    elif change == 'lifetime':
        epochs = iter(('first', 'new'))
        debug._runtime_lifetime = lambda: next(epochs)
    else:
        call = debug.call
        def swap(*args):
            debug.vm.process = object()
            return call(*args)
        debug.call = swap
    with pytest.raises(RuntimeError):
        guest._settle_boot(debug)
    assert order == ['session.status']


@pytest.mark.parametrize('change', ['revision', 'session', 'error'])
def test_file_observation_never_joins_a_different_register_revision_or_retries(change):
    from types import SimpleNamespace
    from fdisbull.qemu_guest_doctor import FIRST, _observe

    calls = []

    def call(method, params=None):
        calls.append(method)
        if method == 'state.get_registers':
            return dict(session_id='origin', state_revision=2, instruction_pointer=hex(FIRST),
                        segments=dict(ds='0x0123'))
        assert params['session_id'] == 'origin'
        if change == 'error':
            raise RuntimeError('read failed')
        return dict(session_id='other' if change == 'session' else 'origin',
                    state_revision=3 if change == 'revision' else 2)

    with pytest.raises(RuntimeError, match='different observations|read failed'):
        _observe(SimpleNamespace(call=call), FIRST, b'AB\0\0')
    assert calls == ['state.get_registers', 'memory.read']
