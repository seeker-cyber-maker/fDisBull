"""The ordinary DOS project API through Linux/QEMU, including native state IO."""
import hashlib
import json
import os
from collections import Counter
from pathlib import Path

import pytest

from fdisbull.project import Project
from test_dos_loader import mz_file


def inputs():
    names=('FDISBULL_MACHINE_QEMU','FDISBULL_DOS_KERNEL','FDISBULL_DOS_INITRAMFS')
    if any(not os.environ.get(n) for n in names):
        if os.environ.get('FDISBULL_REQUIRE_DOS_QEMU')=='1':pytest.fail('Missing DOS/QEMU acceptance inputs')
        pytest.skip('Supply FDISBULL_MACHINE_QEMU, FDISBULL_DOS_KERNEL and FDISBULL_DOS_INITRAMFS')
    return [os.environ[n] for n in names]


def test_dos_qemu_preflight_rejects_implicit_private_assets_before_launch(tmp_path):
    binary=tmp_path/'GAME.EXE';binary.write_bytes(mz_file())
    with Project.create(tmp_path/'game.fdb',binary) as project:
        with pytest.raises(ValueError,match='requires kernel'):
            project.debugger('missing',tmp_path,backend='dosbox-qemu')
        secret=tmp_path/'private.sav';secret.write_bytes(b'private')
        with pytest.raises(ValueError,match='databases or saved states'):
            project.debugger('missing',tmp_path,backend='dosbox-qemu',kernel='k',initramfs='i',files=['GAME.EXE','private.sav'])
        assert project.debug_runs()['runs']==[]


def test_dos_qemu_alias_upload_budget_is_checked_before_spawn(tmp_path):
    # A valid small MZ module with a large uninterpreted overlay remains an MZ;
    # duplicating its executable name must still fit the explicit upload budget.
    binary=tmp_path/'AGI';binary.write_bytes(mz_file()+bytes(32*1024*1024))
    with Project.create(tmp_path/'large.fdb',binary) as project:
        with pytest.raises(ValueError,match='including executable alias exceeds'):
            project.debugger('/does/not/exist',tmp_path,backend='dosbox-qemu',kernel='missing',initramfs='missing')
        assert project.debug_runs()['runs']==[]


@pytest.mark.parametrize(('requested', 'configured'), [(None, 4096), (1536, 1536)])
def test_dos_qemu_memory_selection_reaches_the_vm_launcher(tmp_path, monkeypatch, requested, configured):
    from fdisbull.wine_rpc import WineQemuRPC

    def capture(_rpc, _executable, _kernel, _initramfs, *, memory_mib=4096, **_options):
        selected.append(memory_mib)
        raise RuntimeError('authored stop before VM launch')

    selected = []
    monkeypatch.setattr(WineQemuRPC, '__init__', capture)
    binary = tmp_path / 'TEST.COM'
    binary.write_bytes(bytes.fromhex('90b82a4ccd21'))
    launcher = tmp_path / 'authored-qemu'
    launcher.write_text('fixture')
    with Project.create(tmp_path / 'project.fdb', binary, image='com') as project:
        with pytest.raises(RuntimeError, match='authored stop before VM launch'):
            project.debugger(launcher, tmp_path, backend='dosbox-qemu', kernel='k',
                             initramfs='i', memory_mib=requested)
        with pytest.raises(ValueError, match='requires a Windows guest or explicit dosbox-qemu'):
            project.debugger(launcher, tmp_path, backend='dosbox', memory_mib=1536)
        with pytest.raises(ValueError, match='memory_mib'):
            project.debugger(launcher, tmp_path, backend='dosbox-qemu', kernel='k',
                             initramfs='i', memory_mib=True)
        assert selected == [configured] and project.debug_runs()['runs'] == []


@pytest.mark.parametrize('issued,reported,expected', [
    (False, None, False), (True, None, False), (False, True, False),
    (True, False, False), (True, 1, False), (True, True, True),
])
def test_dos_guest_load_requires_explicit_confirmation_of_the_saved_process(
        tmp_path, issued, reported, expected):
    from fdisbull.dos_qemu import DOSQemuRPC

    path = tmp_path / 'authored.sav'
    path.write_bytes(b'opaque test state')
    identity = dict(psp=0x1200, sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    params = dict(path=str(path))
    if issued:
        params['dos_process_identity'] = identity
    native = dict(loaded=True)
    if reported is not None:
        native['dos_process_identity_bound'] = reported

    def bridge(command, args, **options):
        assert command == 'dos.load' and args['sha256'] == identity['sha256']
        assert args['params'] == (dict(dos_process_identity=identity) if issued else {})
        return native

    rpc = object.__new__(DOSQemuRPC)
    rpc._bridge = bridge
    result = rpc.call('state.load', params)
    assert result['dos_process_identity_bound'] is expected
    assert result['loaded'] and params['path'] == str(path)


def test_dos_guest_load_refuses_stale_identity_before_upload(tmp_path, monkeypatch):
    from fdisbull.dos_qemu import DOSQemuRPC

    path = tmp_path / 'changed.sav'
    path.write_bytes(b'changed')
    rpc = object.__new__(DOSQemuRPC)
    monkeypatch.setattr(rpc, '_bridge', lambda *args, **kwargs: pytest.fail('unexpected upload'))
    with pytest.raises(ValueError, match='does not match native state'):
        rpc.call('state.load', dict(path=str(path), dos_process_identity=dict(psp=0x1200, sha256='0'*64)))


def test_real_dos_qemu_selected_memory_preserves_com_save_restore_and_exit(tmp_path, record_property):
    qemu, kernel, runtime = inputs()
    selected = os.environ.get('FDISBULL_DOS_QEMU_MEMORY_MIB')
    if not selected:
        if os.environ.get('FDISBULL_REQUIRE_DOS_QEMU_MEMORY') == '1':
            pytest.fail('Fallback campaign requires FDISBULL_DOS_QEMU_MEMORY_MIB')
        pytest.skip('Select the DOS bridge memory cap with FDISBULL_DOS_QEMU_MEMORY_MIB')
    memory_mib = int(selected)
    game = tmp_path / 'game'
    game.mkdir()
    binary = game / 'PARITY.COM'
    code = bytes.fromhex('90b82a4ccd21')
    binary.write_bytes(code)
    with Project.create(tmp_path / 'com.fdb', binary, image='com') as project:
        project.analyze(max_instructions=8)
        with project.debugger(qemu, game, backend='dosbox-qemu', kernel=kernel,
                              initramfs=runtime, memory_mib=memory_mib) as debug:
            vm = debug.rpc.vm
            assert debug.metadata['guest_memory_mib'] == vm.machine_configuration['memory_mib'] == memory_mib
            assert vm.command[vm.command.index('-m') + 1] == f'{memory_mib}M'
            assert vm.machine_configuration['network'] == 'none'
            record_property('bridge_memory_mib', memory_mib)
            for key in ('qemu', 'kernel', 'initramfs'):
                record_property('bridge_' + key + '_sha256', vm.inputs[key]['sha256'])
            record_property('bridge_dosbox_sha256', debug.metadata['emulator_sha256'])
            members = json.dumps(debug.rpc.hello['resources'], sort_keys=True, separators=(',', ':'))
            record_property('bridge_resources_sha256', hashlib.sha256(members.encode()).hexdigest())
            before = debug.registers()
            saved = debug.save_state()
            assert debug.load_state(saved['artifact'])['sha256'] == saved['sha256']
            after = debug.registers()
            for key in ('general', 'segments', 'instruction_pointer', 'flags', 'cpu_mode'):
                assert after[key] == before[key]
            run = debug.run(timeout_ms=10000, guest_ms=1000, fast_forward=True)
            assert run['outcome'] == 'guest_exit' and not run['timed_out']
            guest_exit = run['session']['stop_reason']['guest_exit']
            assert guest_exit['requested_exit_code'] == 42 and not guest_exit['resident']
            record_property('bridge_exit_code', guest_exit['requested_exit_code'])
        assert vm.process.poll() == 0
        parent = project.debug_state_info(saved['artifact'])
        options = dict(backend='dosbox-qemu', kernel=kernel, initramfs=runtime)
        # The fork API has no RAM parameter. It must open a new machine with
        # the parent's allocation and edit only the saved exit-code operand.
        change = dict(address='1000:0102', expected_hex='2a', data_hex='25')
        fork = project.debug_fork_state(saved['artifact'], qemu, game, memory=[change], **options)
        assert fork['run'] != saved['run'] and fork['artifact'] != saved['artifact']
        assert fork['sha256'] != saved['sha256']
        metadata = fork['metadata']
        assert metadata['guest_memory_mib'] == memory_mib
        assert ('dos_process_identity' in metadata) == ('dos_process_identity' in parent['metadata'])
        record_property('bridge_fork_memory_mib', metadata['guest_memory_mib'])
        for key in ('emulator_sha256', 'runtime_inputs', 'source_files', 'files'):
            assert metadata[key] == parent['metadata'][key]
        assert metadata['source_files'] == [dict(path=binary.name, sha256=hashlib.sha256(code).hexdigest())]
        derivation = metadata['derivation']
        assert derivation['parent_artifact'] == saved['artifact']
        assert derivation['parent_sha256'] == saved['sha256']
        assert derivation['guest_execution_during_edits'] is False
        assert derivation['edits'] == dict(registers=[], memory=[
            dict(project_address='0x10102', before_hex='2a', after_hex='25', verified=True)])
        close = project.debug_events(fork['run'])['events'][-1]
        assert close['operation'] == 'close'
        assert close['evidence']['closed'] and close['evidence']['process_reaped']
        assert close['evidence']['process_returncode'] == 0

    # A new project and a third owner must consume the derived bytes. Also
    # restore the original in that owner to distinguish preserved parent data.
    with Project(tmp_path / 'com.fdb') as project:
        assert project.debug_state_info(saved['artifact']) == parent
        with project.debugger(qemu, game, memory_mib=memory_mib, **options) as receiver:
            assert receiver.run_id not in (fork['run'], saved['run'])
            receiver.load_state(saved['artifact'])
            assert receiver.memory(change['address'], length=1)['hex'] == '2a'
            restored = receiver.load_state(fork['artifact'])
            assert receiver.memory(change['address'], length=1)['hex'] == '25'
            bound = restored['dos_process_identity_bound']
            assert bound is (metadata.get('dos_process_identity') is not None)
            record_property('bridge_fork_identity_bound', bound)
            point = receiver.breakpoint('1000:0104')['breakpoint_id']
            stopped = receiver.run(timeout_ms=10000, guest_ms=1000, fast_forward=True)
            assert stopped['outcome'] == 'breakpoint' and not stopped['timed_out']
            regs = receiver.registers()
            assert int(regs['ip'], 16) == 0x104 and int(regs['general']['eax'], 16) & 0xffff == 0x4c25
            record_property('bridge_fork_exit_operand', 37)
            receiver.delete_breakpoint(point)
            # An unbound receiver can prove the INT 21h arguments only. A
            # strict exit run also requires a confirmed saved process identity.
            if os.environ.get('FDISBULL_REQUIRE_COLD_DOS_GUEST_EXIT_IDENTITY') == '1':
                assert bound, 'The guest did not bind the saved DOS process'
            if bound:
                result = receiver.run(timeout_ms=10000, guest_ms=1000, fast_forward=True)
                assert result['outcome'] == 'guest_exit' and not result['timed_out']
                exit_info = result['session']['stop_reason']['guest_exit']
                assert exit_info['requested_exit_code'] == 37 and not exit_info['resident']
                record_property('bridge_fork_exit_code', exit_info['requested_exit_code'])
        assert receiver.rpc.process.poll() == 0
        assert project.debug_state_info(saved['artifact']) == parent
    assert binary.read_bytes() == code


@pytest.mark.parametrize('filename',['AGI','A long executable.SAV'])
def test_real_dos_qemu_structural_mz_alias_stays_in_guest(tmp_path,filename):
    qemu,kernel,runtime=inputs()
    binary=tmp_path/filename
    binary.write_bytes(mz_file(bytes.fromhex('b81300cd10b83412ebfe')+bytes(512),ss=0,sp=0x200))
    original=binary.read_bytes()
    with Project.create(tmp_path/'alias.fdb',binary) as project:
        project.analyze(max_instructions=8)
        with project.debugger(qemu,tmp_path,backend='dosbox-qemu',kernel=kernel,initramfs=runtime) as debug:
            assert debug.metadata['source_filename']==filename and debug.metadata['target_aliased']
            assert not (tmp_path/debug.metadata['target']).exists()
            bp=debug.breakpoint('1000:0008')
            assert debug.run(timeout_ms=10000,fast_forward=True)['outcome']=='breakpoint'
            assert int(debug.registers()['general']['eax'],16)==0x1234
            debug.delete_breakpoint(bp['breakpoint_id'])
            debug.run(guest_ms=60,timeout_ms=10000,fast_forward=True)
            state=debug.save_state()
            trace=debug.trace(count=4)
            frame=debug.screenshot('alias.png')
            layer=debug.layer_patch('temporary capture layer','1000:0006',expected_hex='3412',data_hex='7856',kind='execute')['layer']
            debug.screenshot_hooks(dict(suspend_layers=[layer],pre=[dict(op='run',guest_ms=60,fast_forward=True)]))
            prepared=debug.screenshot('prepared-alias.png')
            assert prepared['metadata']['screenshot_hooks']['capture_layers']==[]
            assert prepared['screenshot_hooks']['restore']==dict(ok=True,active=[layer])
            debug.screenshot_hooks({});debug.layers([])
            debug.load_state(state['artifact'])
            assert int(debug.registers()['general']['eax'],16)==0x1234
        assert debug.rpc.process.poll() is not None
        project.debug_export(trace['artifact'],tmp_path/'trace.json')
        project.debug_export(frame['artifact'],tmp_path/'frame.png')
        assert len(json.loads((tmp_path/'trace.json').read_text())['events'])==4
        assert (tmp_path/'frame.png').read_bytes().startswith(b'\x89PNG\r\n\x1a\n')
    assert binary.read_bytes()==original


def _export_dos_evidence(project, run, where):
    where.mkdir(parents=True, exist_ok=True)
    artifacts = [a for a in project.debug_artifacts(version=1, run=run)['artifacts']
                 if a['kind'] != 'state']
    # Automatic observations can share a label, even when their bytes differ.
    # Keep stable filenames for unique traces and screenshots.
    counts = Counter(a['name'].casefold() for a in artifacts)
    for artifact in artifacts:
        name = artifact['name']
        if counts[name.casefold()] > 1:
            name = artifact['id'] + '-' + name
        project.debug_export(artifact['id'], where / name)


def test_dos_qemu_exports_repeated_observations_without_clobbering(tmp_path):
    binary = tmp_path / 'SAMPLE.EXE'
    binary.write_bytes(mz_file())
    database = tmp_path / 'export.fdb'
    where = tmp_path / 'evidence'
    with Project.create(database, binary) as project:
        with project.transaction(True):
            project.db.execute('INSERT INTO debug_runs VALUES (?,?,?,?,?,?)',
                               ('run', 1, 'now', 'then', 'closed', '{}'))
        for payload in (b'{"seq":1}', b'{"seq":2}'):
            project._debug_artifact('run', 'runtime-tracking.json', 'runtime-tracking', payload, {})
        for _ in range(2):
            project._debug_artifact('run', 'automatic-code-0.bin', 'memory-snapshot', b'code', {})
        project._debug_artifact('run', 'dos-trace.json', 'trace', b'{}', {})
        project._debug_artifact('run', 'private-dos.sav', 'state', b'private', {})
    with Project(database) as project:
        _export_dos_evidence(project, 'run', where)
        assert (where / 'dos-trace.json').read_bytes() == b'{}'
        assert sorted(p.read_bytes() for p in where.iterdir()) == sorted(
            [b'{"seq":1}', b'{"seq":2}', b'code', b'code', b'{}'])
        with pytest.raises(FileExistsError):
            _export_dos_evidence(project, 'run', where)


def test_real_dos_qemu_same_api_layers_watches_states_grid_click_machine_context_and_restart(tmp_path):
    qemu,kernel,runtime=inputs()
    # Mode 13h; DS=CS; AX immediate; BX reads that immediate as data;
    # store BX; poll mouse, increment counter when left held, store x/y.
    code=bytes.fromhex('b81300cd100e1fb811118b1e0800891e000190b80300cd33f7c301007404ff060001890e020189160401ebe7')
    binary=tmp_path/'DOS.EXE';binary.write_bytes(mz_file(code+bytes(512-len(code)),ss=0,sp=0x200))
    database=tmp_path/'dos.fdb'
    with Project.create(database,binary) as project:
        project.analyze(max_instructions=64)
        original=project.disassembly(address='1000:0007',lines=1)['instructions']
        with project.debugger(qemu,tmp_path,backend='dosbox-qemu',kernel=kernel,initramfs=runtime) as debug:
            assert [c['id'] for c in debug.contexts()['contexts']]==['dos-cpu','machine']
            overlay=debug.layer_patch('fetch immediate','1000:0008',expected_hex='1111',data_hex='2222',kind='execute')
            bp=debug.breakpoint('1000:0012')
            assert debug.run(timeout_ms=10000)['outcome']=='breakpoint'
            regs=debug.registers()['general']
            assert int(regs['eax'],16)==0x2222 and int(regs['ebx'],16)==0x1111
            assert debug.memory('1000:0007',length=3)['hex']=='b81111'
            debug.delete_breakpoint(bp['breakpoint_id'])
            debug.run(guest_ms=100,timeout_ms=10000,fast_forward=True)
            snapshot=debug.save_state('private-dos.sav')
            ram=debug.layer_patch('RAM marker','1000:0120',expected_hex='00',data_hex='29',kind='ram')
            assert debug.memory('1000:0120',length=1)['hex']=='29'
            debug.layers([overlay['layer']])
            assert debug.memory('1000:0120',length=1)['hex']=='00'
            debug.load_state(snapshot['artifact'])
            with pytest.raises(ValueError,match='No complete framebuffer'):
                debug.screenshot('invalidated-frame.png')
            assert debug.rpc.process.poll() is None
            debug.run(guest_ms=50,timeout_ms=10000,fast_forward=True)
            frame=debug.screenshot('dos-grid8.png',grid=True,grid_step=8)
            assert (frame['metadata']['width'],frame['metadata']['height'])==(320,200)
            click=debug.click_frame(80,80,name='dos-click.png',grid_step=8,hold_ms=30)
            assert click['frame']['metadata']['coordinate_grid']['target']==[80,80]
            watch=debug.breakpoint('1000:0100',access='w',length=2)
            stopped=debug.run(timeout_ms=10000,fast_forward=True)
            assert stopped['outcome']=='breakpoint' and stopped['session']['stop_reason'].get('data_access'),stopped
            for item in watch['breakpoints']:debug.delete_breakpoint(item['breakpoint_id'])
            assert int.from_bytes(bytes.fromhex(debug.memory('1000:0100',length=2)['hex']),'little')>0x1111
            debug.run(guest_ms=100,timeout_ms=10000,fast_forward=True)
            trace=debug.trace('dos-trace.json',count=96,timeout_ms=10000)
            assert trace['metadata']['complete']
            debug.machine.pause()
            assert debug.machine.registers()['cpu_mode']=='long'
            assert debug.machine.memory(0x5000,length=16)['space']=='physical'
            with pytest.raises(ValueError,match='Resume the machine'):
                debug.registers()
            debug.machine.resume()
            assert debug.registers()['cpu_mode']=='real'
            debug.load_state(snapshot['artifact'])
            assert debug.memory('1000:0100',length=2)['hex']=='1111'
            run=debug.run_id
        assert debug.rpc.process.poll() is not None
        assert project.disassembly(address='1000:0007',version=1,lines=1)['instructions']==original
        child=project.patch('1000:0007','90')['version']
        assert project.debug_artifacts(version=child)['artifacts']==[]
    with Project(database) as project:
        output=tmp_path/'trace-export.json';project.debug_export(trace['artifact'],output)
        assert len(json.loads(output.read_text())['events'])==96
        image=tmp_path/'frame.png';project.debug_export(frame['artifact'],image)
        assert image.read_bytes().startswith(b'\x89PNG\r\n\x1a\n')
        evidence=os.environ.get('FDISBULL_DOS_QEMU_EVIDENCE')
        if evidence:
            _export_dos_evidence(project,run,Path(evidence))
        # Native DOS state remains usable after a whole owned VM is replaced.
        with project.debugger(qemu,tmp_path,backend='dosbox-qemu',kernel=kernel,initramfs=runtime,version=1) as debug:
            debug.load_state(snapshot['artifact'])
            assert debug.memory('1000:0100',length=2)['hex']=='1111'


def test_real_remote_disconnect_during_qemu_boot_reaps_pending_machine(tmp_path):
    import socket,threading,time
    from fdisbull.ida_dosbox import Endpoint,DOSRemoteDebugger
    qemu,kernel,runtime=inputs()
    binary=tmp_path/'WAIT.EXE';binary.write_bytes(mz_file(bytes.fromhex('ebfe')+bytes(510),ss=0,sp=0x200))
    database=tmp_path/'wait.fdb'
    with Project.create(database,binary):pass
    endpoint=Endpoint(database,qemu,tmp_path,backend='dosbox-qemu',kernel=kernel,initramfs=runtime)
    failures=[]
    with endpoint:
        client=DOSRemoteDebugger(socket.create_connection(endpoint.address,timeout=3), password=Path(endpoint.password_file).read_text().strip())
        def launch():
            try:client.start(binary.name,bits=16)
            except (OSError,ValueError,AttributeError) as error:failures.append(type(error).__name__)
        thread=threading.Thread(target=launch);thread.start()
        deadline=time.monotonic()+15
        while endpoint._spawned is None and time.monotonic()<deadline:time.sleep(.02)
        assert endpoint._spawned is not None
        client.close()
    thread.join(5)
    assert not thread.is_alive() and not endpoint.thread.is_alive()
    assert endpoint._spawned.poll() is not None and failures
