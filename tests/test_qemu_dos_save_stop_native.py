"""Native N24 automatic save boundaries on explicit outer public runs."""
import os
import struct
import pytest
from fdisbull.project import Project
from fdisbull.debug_script import execute_script
from test_qemu_dos_workspace_native import _inputs,_launch,_runtime_base,_word
from test_qemu_dos_save_operations_native import _setup,_initial_file_generation


def _runtime():
    runtime=_inputs();binary=os.environ.get('FDISBULL_QEMU_SAVE_STOP')
    if not binary:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS')=='1':pytest.fail('FDISBULL_QEMU_SAVE_STOP is required')
        pytest.skip('Supply FDISBULL_QEMU_SAVE_STOP')
    runtime['qemu']=binary
    return runtime


def _number(value):return int(value,0) if isinstance(value,str) else value


def _policy_receipt(result):
    assert result['outcome']=='save_boundary' and result.get('save_keep')
    keep=result['save_keep']
    assert keep['checkpoint'] and keep['workspace'] and keep['policy']
    return keep['policy']


@pytest.mark.parametrize('kind',['com','mz'])
def test_outer_run_stops_before_next_instruction_and_keeps_two_versions(tmp_path,kind):
    runtime=_runtime();directory,binary,source,marker=_setup(tmp_path,runtime,kind=kind)
    keeps=tmp_path/'keeps';keeps.mkdir()
    with Project.create(tmp_path/'project.fdb',binary,**({} if kind=='mz' else {'image':'com'})) as project:
        with _launch(project,runtime,directory) as debug:
            base=_runtime_base(debug)
            debug.workspace_keep_policy('SAVE.DAT',keeps,mode='save',safe_stop=True)
            first=debug.run(timeout_ms=30000)
            assert _policy_receipt(first)['outcome']=='kept'
            assert _number(debug.registers()['linear_pc'])==base+marker['first']-6
            assert _word(debug,base+marker['status'])==0
            assert sorted(p.read_bytes() for p in keeps.iterdir())==[b'AXZ']
            second=debug.run(timeout_ms=30000)
            assert _policy_receipt(second)['outcome']=='kept'
            assert _word(debug,base+marker['status'])==0xa11a
            assert sorted(p.read_bytes() for p in keeps.iterdir())==[b'AX!',b'AXZ']
            assert debug.run(timeout_ms=10000)['outcome']=='guest_exit'
    assert binary.read_bytes()==source and (directory/'ORIG.DAT').read_bytes()==b'original'
    assert not (directory/'SAVE.DAT').exists()


def test_temp_rename_auto_boundary_only_after_final_flush(tmp_path):
    runtime=_runtime();directory,binary,source,marker=_setup(tmp_path,runtime,variant='replace')
    keeps=tmp_path/'keeps';keeps.mkdir()
    with Project.create(tmp_path/'project.fdb',binary,image='com') as project:
        generation=_initial_file_generation(project,runtime,directory)
        with _launch(project,runtime,directory,generation=generation) as debug:
            debug.workspace_keep_policy('SAVE.DAT',keeps,mode='save',temporary_path='TEMP.DAT',safe_stop=True)
            result=debug.run(timeout_ms=30000)
            assert _policy_receipt(result)['outcome']=='kept'
            assert [p.read_bytes() for p in keeps.iterdir()]==[b'NEW']
            assert debug.run(timeout_ms=10000)['outcome']=='guest_exit'
    assert binary.read_bytes()==source and (directory/'ORIG.DAT').read_bytes()==b'original'


def test_checkpoint_and_project_reopen_dedup_and_disabled_policy(tmp_path):
    runtime=_runtime();directory,binary,source,marker=_setup(tmp_path,runtime)
    keeps=tmp_path/'keeps';keeps.mkdir();database=tmp_path/'project.fdb'
    with Project.create(database,binary,image='com') as project:
        with _launch(project,runtime,directory) as debug:
            policy=debug.workspace_keep_policy('SAVE.DAT',keeps,mode='save',safe_stop=True)['policy']['artifact']
            armed=debug.save_state()
            assert _policy_receipt(debug.run(timeout_ms=30000))['outcome']=='kept'
            assert [p.read_bytes() for p in keeps.iterdir()]==[b'AXZ']
    with Project(database) as project:
        with _launch(project,runtime,directory) as debug:
            debug.load_state(armed['artifact'],timeout_ms=60000)
            assert _policy_receipt(debug.run(timeout_ms=30000))['outcome']=='already-kept'
            assert [p.read_bytes() for p in keeps.iterdir()]==[b'AXZ']
            debug.workspace_keep_policy_enabled(policy,False)
            debug.load_state(armed['artifact'],timeout_ms=60000)
            assert debug.run(timeout_ms=30000)['outcome']=='guest_exit'
            assert [p.read_bytes() for p in keeps.iterdir()]==[b'AXZ']
    assert binary.read_bytes()==source and (directory/'ORIG.DAT').read_bytes()==b'original'


def test_user_breakpoint_before_flush_wins_without_automatic_keep(tmp_path):
    runtime=_runtime();directory,binary,source,marker=_setup(tmp_path,runtime)
    keeps=tmp_path/'keeps';keeps.mkdir()
    with Project.create(tmp_path/'project.fdb',binary,image='com') as project:
        with _launch(project,runtime,directory) as debug:
            base=_runtime_base(debug);debug.workspace_keep_policy('SAVE.DAT',keeps,mode='save',safe_stop=True)
            point=debug.breakpoint(base+marker['seek'])
            first=debug.run(timeout_ms=30000)
            assert first['outcome']=='breakpoint' and not first.get('save_keep')
            assert list(keeps.iterdir())==[]
            debug.delete_breakpoint(point['breakpoint_id'])
            assert _policy_receipt(debug.run(timeout_ms=30000))['outcome']=='kept'
    assert binary.read_bytes()==source


def test_checkpoint_during_flush_yields_one_boundary_after_restore(tmp_path):
    runtime=_runtime();directory,binary,source,marker=_setup(tmp_path,runtime)
    keeps=tmp_path/'keeps';keeps.mkdir()
    with Project.create(tmp_path/'project.fdb',binary,image='com') as project:
        with _launch(project,runtime,directory) as debug:
            debug.workspace_keep_policy('SAVE.DAT',keeps,mode='save',safe_stop=True)
            offset,segment=struct.unpack_from('<HH',debug._vectors_before,0x21*4)
            vector=segment*16+offset;point=debug.breakpoint(vector)
            for _ in range(32):
                result=debug.run(timeout_ms=30000)
                assert result['outcome']=='breakpoint' and not result.get('save_keep')
                state=debug.workspace_provenance_status()['native']
                assert state['pending']
                if state['pending-function']==0x0d:
                    break
                debug.delete_breakpoint(point['breakpoint_id'])
                assert debug.step(timeout_ms=10000)['outcome']=='step'
                point=debug.breakpoint(vector)
            else:pytest.fail('DOS flush entry was not observed within the bounded calls')
            saved=debug.save_state()
            debug.delete_breakpoint(point['breakpoint_id'])
            assert _policy_receipt(debug.run(timeout_ms=30000))['outcome']=='kept'
            assert [p.read_bytes() for p in keeps.iterdir()]==[b'AXZ']
            restored=debug.load_state(saved['artifact'],timeout_ms=60000)
            assert debug.workspace_provenance_status()['native']['pending-function']==0x0d
            debug.delete_breakpoint(restored['controls']['breakpoints'][point['breakpoint_id']])
            assert _policy_receipt(debug.run(timeout_ms=30000))['outcome']=='already-kept'
            assert [p.read_bytes() for p in keeps.iterdir()]==[b'AXZ']
    assert binary.read_bytes()==source


def test_breakpoint_at_return_site_never_fabricates_boundary_or_keep(tmp_path):
    runtime=_runtime();directory,binary,source,marker=_setup(tmp_path,runtime)
    keeps=tmp_path/'keeps';keeps.mkdir()
    with Project.create(tmp_path/'project.fdb',binary,image='com') as project:
        with _launch(project,runtime,directory) as debug:
            base=_runtime_base(debug);debug.workspace_keep_policy('SAVE.DAT',keeps,mode='save',safe_stop=True)
            point=debug.breakpoint(base+marker['first']-6)
            result=debug.run(timeout_ms=30000)
            assert result['outcome']=='breakpoint' and not result.get('save_keep')
            assert point['breakpoint_id'] in result['session']['stop_reason']['breakpoint_ids']
            assert list(keeps.iterdir())==[]
            debug.delete_breakpoint(point['breakpoint_id'])
            assert _policy_receipt(debug.run(timeout_ms=30000))['outcome']=='kept'
            assert [p.read_bytes() for p in keeps.iterdir()]==[b'AX!']
    assert binary.read_bytes()==source


@pytest.mark.parametrize('at_return', [True, False], ids=['hit', 'still-armed'])
def test_one_shot_conflict_preserves_the_guest_and_next_save(tmp_path, at_return, record_property):
    runtime = _runtime()
    directory, binary, source, marker = _setup(tmp_path, runtime)
    keeps = tmp_path / 'keeps'
    keeps.mkdir()
    with Project.create(tmp_path / 'project.fdb', binary, image='com') as project:
        with _launch(project, runtime, directory) as debug:
            owner = debug.vm.process
            debug.workspace_keep_policy('SAVE.DAT', keeps, mode='save', safe_stop=True)
            location = marker['first'] - 6 if at_return else marker['done']
            cs = debug.call('state.get_registers')['segments']['cs']
            address = dict(space='segmented', segment=cs, offset=f'0x{0x100 + location:08X}')
            point = debug.call('breakpoints.create', dict(kind='execution', once=True, address=address))
            identifier = point['breakpoint_id']
            result = debug.run(timeout_ms=30000)
            assert owner.poll() is None and not list(keeps.iterdir()) and 'save_keep' not in result
            assert result['save_boundary_conflict']
            if at_return:
                assert result['outcome'] == 'breakpoint'
                assert result['consumed_breakpoint']['breakpoint_id'] == identifier
                assert debug.call('session.status')['last_stop']['breakpoint_id'] == identifier
            else:
                assert result['outcome'] == 'stopped' and 'consumed_breakpoint' not in result
                assert result['save_stop_blocking_one_shots'] == [identifier]
                assert debug.call('breakpoints.delete', dict(breakpoint_id=identifier))['deleted']
            assert identifier not in debug.breakpoints
            next_save = debug.run(timeout_ms=30000)
            assert _policy_receipt(next_save)['outcome'] == 'kept'
            assert [p.read_bytes() for p in keeps.iterdir()] == [b'AX!']
            assert debug.run(timeout_ms=10000)['outcome'] == 'guest_exit'
            record_property('first_outcome', result['outcome'])
            record_property('second_keep', next_save['save_keep']['policy']['outcome'])
        assert owner.poll() == 0
    assert binary.read_bytes() == source and (directory / 'ORIG.DAT').read_bytes() == b'original'
    assert not (directory / 'SAVE.DAT').exists()


def test_hook_at_return_site_keeps_real_hook_cause_and_no_autokeep(tmp_path):
    runtime=_runtime();directory,binary,source,marker=_setup(tmp_path,runtime)
    keeps=tmp_path/'keeps';keeps.mkdir()
    with Project.create(tmp_path/'project.fdb',binary,image='com') as project:
        with _launch(project,runtime,directory) as debug:
            base=_runtime_base(debug);debug.workspace_keep_policy('SAVE.DAT',keeps,mode='save',safe_stop=True)
            hook=debug.hook(base+marker['first']-6,space='linear',once=False,max_hits=2,
                            actions=[{'op':'layers','layers':[]}])['hook']
            result=debug.run(timeout_ms=30000,stop_on_hook=True)
            assert result['outcome']=='hook' and not result.get('save_keep')
            assert len(result['hook_hits'])==1 and result['hook_hits'][0]['hook']==hook
            assert list(keeps.iterdir())==[]
            debug.delete_hook(hook)
    assert binary.read_bytes()==source


def test_script_run_suppresses_automatic_keeps(tmp_path):
    runtime=_runtime();directory,binary,source,marker=_setup(tmp_path,runtime)
    keeps=tmp_path/'keeps';keeps.mkdir()
    with Project.create(tmp_path/'project.fdb',binary,image='com') as project:
        with _launch(project,runtime,directory) as debug:
            debug.workspace_keep_policy('SAVE.DAT',keeps,mode='save',safe_stop=True)
            script={'format':'fdisbull-script-1','backend':'qemu-dos',
                    'steps':[{'op':'run','expect':'guest_exit','timeout_ms':30000}]}
            result=execute_script(debug,script,timeout_ms=60000)
            assert result['ok'] and list(keeps.iterdir())==[]
    assert binary.read_bytes()==source


def test_unarmed_script_loading_armed_checkpoint_suppresses_keep_until_public_run(tmp_path):
    runtime=_runtime();directory,binary,source,marker=_setup(tmp_path,runtime)
    keeps=tmp_path/'keeps';keeps.mkdir();database=tmp_path/'project.fdb'
    with Project.create(database,binary,image='com') as project:
        with _launch(project,runtime,directory) as debug:
            base=_runtime_base(debug)
            policy=debug.workspace_keep_policy('SAVE.DAT',keeps,mode='save',safe_stop=True)['policy']['artifact']
            point=debug.breakpoint(base+marker['done'])['breakpoint_id']
            armed=debug.save_state()['artifact']
            initial=debug.workspace_provenance_status()['policy']
            assert initial['policy']==policy and initial['enabled'] and initial['events']==[]
    assert not list(keeps.iterdir())

    with Project(database) as project:
        with _launch(project,runtime,directory) as debug:
            entry=debug.workspace_provenance_status()
            assert entry['binding'] is None and not entry['native']['active']
            script={'format':'fdisbull-script-1','backend':'qemu-dos','steps':[
                {'op':'load-state','artifact':armed,'timeout_ms':60000},
                {'op':'run','expect':'breakpoint','timeout_ms':30000}]}
            report=debug.script(script,timeout_ms=90000)
            assert report['ok'] and report['completed_steps']==2,report['error']
            loaded,ran=[step['result'] for step in report['steps']]
            assert loaded['artifact']==armed and loaded['guest_create_observer_restored']
            restored_point=loaded['controls']['breakpoints'][point]
            assert ran['outcome']=='breakpoint' and restored_point in ran['session']['stop_reason']['breakpoint_ids']
            assert not ran.get('save_keep') and not ran.get('save_stop')
            assert _number(debug.registers()['linear_pc'])==base+marker['done']
            assert _word(debug,base+marker['status'])==0xbeef
            observed=debug.workspace_provenance_status()
            assert observed['native']['valid'] and observed['native']['phase']=='ready'
            assert observed['policy']==initial and not list(keeps.iterdir())
            stop=observed['safe_stop']
            assert stop['state']=='idle' and stop['acknowledged'] and not stop['enabled'] and not stop['pending']
            debug.delete_breakpoint(restored_point)

            # The same session must release script suppression before an explicit public run.
            reloaded=debug.load_state(armed,timeout_ms=60000)
            debug.delete_breakpoint(reloaded['controls']['breakpoints'][point])
            assert debug.workspace_provenance_status()['policy']==initial and not list(keeps.iterdir())
            result=debug.run(timeout_ms=30000)
            kept=_policy_receipt(result)
            assert kept['outcome']=='kept' and kept['policy']==policy and kept['export']['durable']
            assert _number(debug.registers()['linear_pc'])==base+marker['first']-6
            final=debug.workspace_provenance_status()
            journal=final['policy']
            assert journal['reservations']==journal['completed']==1 and journal['pending']==0
            reserve,complete=journal['events']
            assert reserve==kept['reservation'] and reserve['sequence']==1
            assert complete['action']=='complete' and complete['sequence']==1 and complete['export']==kept['export']
            stop=final['safe_stop']
            assert stop['acknowledged'] and not stop['enabled'] and not stop['pending']
        assert debug.closed
    assert {p.name:p.read_bytes() for p in keeps.iterdir()}=={'00000001.SAV':b'AXZ'}
    assert binary.read_bytes()==source and (directory/'ORIG.DAT').read_bytes()==b'original'
    assert not (directory/'SAVE.DAT').exists()


def test_comparative_trial_does_not_publish_automatic_keeps(tmp_path, record_property):
    runtime = _runtime()
    directory, binary, source, marker = _setup(tmp_path, runtime)
    keeps = tmp_path / 'keeps'
    keeps.mkdir()
    with Project.create(tmp_path / 'project.fdb', binary, image='com') as project:
        with _launch(project, runtime, directory) as debug:
            base = _runtime_base(debug)
            debug.workspace_keep_policy('SAVE.DAT', keeps, mode='save', safe_stop=True)
            initial = debug.workspace_provenance_status()['policy']
            assert initial['enabled'] and initial['events'] == []
            assert initial['reservations'] == initial['completed'] == initial['pending'] == 0
            debug.breakpoint(base + marker['done'])
            route = {'format': 'fdisbull-script-1', 'backend': 'qemu-dos',
                     'steps': [{'op': 'run', 'expect': 'breakpoint', 'timeout_ms': 30000}]}
            address = project.regions(1)[0].start + marker['status']
            saved = debug.save_experiment('trial.json', script=route,
                                          observations=[dict(address=hex(address), length=2)])
            compared = debug.compare_experiment(saved['artifact'], layers=[], timeout_ms=60000)
            assert compared['ok'] and compared['baseline_restored'] and compared['comparison']['complete']
            assert compared['comparison']['observed_difference'] is False
            for arm in ('baseline', 'layer'):
                trial = compared[arm]
                assert trial['complete'] and _number(trial['registers']['linear_pc']) == base + marker['done']
                step, = trial['provenance']['raw_script_steps']
                result = step['result']
                assert result['outcome'] == 'breakpoint' and result['session']['stop_reason']['breakpoint_ids']
                assert not result.get('save_stop') and not result.get('save_keep')
                assert trial['memory'][0]['hex'] == 'efbe'
                record_property(arm + '_status', trial['memory'][0]['hex'])
            restored = debug.workspace_provenance_status()
            assert restored['policy'] == initial and not list(keeps.iterdir())
            assert restored['native']['event-count'] == 0 and _word(debug, base + marker['status']) == 0
            kept = _policy_receipt(debug.run(timeout_ms=30000))
            assert kept['outcome'] == 'kept' and kept['export']['durable']
            journal = debug.workspace_provenance_status()['policy']
            assert journal['completed'] == journal['reservations'] == 1 and journal['pending'] == 0
            reserved, completed = journal['events']
            assert reserved == kept['reservation'] and completed['export'] == kept['export']
            assert {p.name: p.read_bytes() for p in keeps.iterdir()} == {'00000001.SAV': b'AXZ'}
            record_property('explicit_kept_sha256', kept['export']['sha256'])
            owner = debug.vm.process
        assert owner.poll() == 0
    assert binary.read_bytes() == source and (directory / 'ORIG.DAT').read_bytes() == b'original'
    assert not (directory / 'SAVE.DAT').exists()


def test_invalid_save_does_not_trigger_automatic_keep(tmp_path):
    runtime=_runtime();directory,binary,source,marker=_setup(tmp_path,runtime,variant='gap')
    keeps=tmp_path/'keeps';keeps.mkdir()
    with Project.create(tmp_path/'project.fdb',binary,image='com') as project:
        with _launch(project,runtime,directory) as debug:
            debug.workspace_keep_policy('SAVE.DAT',keeps,mode='save',safe_stop=True)
            result=debug.run(timeout_ms=30000)
            assert result['outcome']=='guest_exit' and not result.get('save_keep')
            assert list(keeps.iterdir())==[]
    assert binary.read_bytes()==source


def test_keep_journal_failure_after_export_closes_without_replay(tmp_path,monkeypatch):
    from fdisbull.dos_keep_policy import KeepPolicyStore
    runtime=_runtime();directory,binary,source,marker=_setup(tmp_path,runtime)
    keeps=tmp_path/'keeps';keeps.mkdir();original=KeepPolicyStore._put
    def fail_completion(owner,kind,document):
        if document.get('action')=='complete':raise OSError('injected keep journal failure')
        return original(owner,kind,document)
    monkeypatch.setattr(KeepPolicyStore,'_put',fail_completion)
    with Project.create(tmp_path/'project.fdb',binary,image='com') as project:
        with _launch(project,runtime,directory) as debug:
            debug.workspace_keep_policy('SAVE.DAT',keeps,mode='save',safe_stop=True)
            with pytest.raises(OSError,match='injected keep journal failure') as raised:
                debug.run(timeout_ms=30000)
            effects=raised.value.result
            assert effects['execution']['outcome']=='save_boundary'
            assert effects['keep_effects']['outcome']=='needs-reconciliation'
            assert effects['keep_effects']['export']['durable']
            assert 'do not replay' in effects['disposition']
            assert debug.closed
            assert [p.read_bytes() for p in keeps.iterdir()]==[b'AXZ']
    assert binary.read_bytes()==source


def _disk_full_probe(directory,nasm):
    """One real DOS exclusive create and a 1024-byte write, then close/flush."""
    from support.dos_process_fixture import assemble
    code=assemble(directory,'disk-full-save',r'''
bits 16
org 100h
    push cs
    pop ds
    mov dx,filename
    xor cx,cx
    mov ax,5b00h
    int 21h
    jc failed
    mov bx,ax
    mov [handle],ax
    mov dx,payload
    mov cx,1024
    mov ah,40h
    int 21h
    mov [written],ax
    pushf
    pop word [flags]
    mov bx,[handle]
    mov ah,3eh
    int 21h
    mov dl,4
    mov ah,36h
    int 21h
    mov [free_after],bx
    mov ah,0dh
    int 21h
    mov word [status],0beefh
    jmp short done
failed:
    mov word [status],0deadh
done:
    nop
    mov ax,4c2ah
    int 21h
handle: dw 0
written: dw 0
flags: dw 0
free_after: dw 0ffffh
status: dw 0
filename: db 'D:\SAVE.DAT',0
payload: times 1024 db 05ah
    db 'FDSF'
    dw done-100h,status-100h,written-100h,flags-100h,free_after-100h
''',nasm)
    if code[-14:-10]!=b'FDSF':raise ValueError('Disk-full fixture marker missing')
    return code,dict(zip(('done','status','written','flags','free_after'),
                         struct.unpack_from('<5H',code,len(code)-10)))


@pytest.mark.parametrize('free_clusters',[1,0],ids=['short-write','full-disk'])
def test_real_disk_full_write_taints_and_never_automatically_keeps(tmp_path,monkeypatch,free_clusters):
    import hashlib
    import json
    import math
    from fdisbull import dos_workspace_fat as fat
    import fdisbull.dos_workspace_launch as launch
    from support.dos_process_fixture import digest
    runtime=_runtime();build=tmp_path/'build';build.mkdir();directory=tmp_path/'input';directory.mkdir()
    source,marker=_disk_full_probe(build,runtime['NASM']);binary=directory/'PROBE.COM';binary.write_bytes(source)
    # The complete C:/D: disk ends on a full 16-head, 63-sector cylinder.
    d_start=fat._align(fat._C_START_LBA+fat.FLOPPY_BYTES//fat.SECTOR,2048)
    cylinder=16*63
    volume_sectors=((d_start+8192+cylinder-1)//cylinder)*cylinder-d_start
    volume_bytes=volume_sectors*fat.SECTOR
    layout=fat._layout_fat16(volume_bytes)
    cluster_bytes=layout['spc']*fat.SECTOR
    assert cluster_bytes==512
    program_clusters=math.ceil(len(source)/cluster_bytes)
    filler_size=(layout['clusters']-program_clusters-free_clusters)*cluster_bytes
    assert 0<filler_size<16*1024*1024
    filler=directory/'ZZZZ.BIN';filler.write_bytes(b'F'*filler_size)
    source_hash=hashlib.sha256(source).hexdigest();filler_hash=digest(filler)
    real_build=fat.build_volume;observed=[]
    def small_real_volume(entries):
        volume=real_build(entries,size_bytes=volume_bytes)
        fat_start=layout['reserved']*fat.SECTOR
        free=sum(struct.unpack_from('<H',volume,fat_start+2*i)[0]==0
                 for i in range(2,layout['clusters']+2))
        assert free==free_clusters
        observed.append(free)
        return volume
    monkeypatch.setattr(launch,'build_volume',small_real_volume)
    keeps=tmp_path/'keeps';keeps.mkdir()
    with Project.create(tmp_path/'project.fdb',binary,image='com') as project:
        with _launch(project,runtime,directory) as debug:
            assert observed==[free_clusters]
            base=_runtime_base(debug)
            debug.workspace_keep_policy('SAVE.DAT',keeps,mode='save',safe_stop=True)
            point=debug.breakpoint(base+marker['done'])
            result=debug.run(timeout_ms=30000)
            assert result['outcome']=='breakpoint' and not result.get('save_keep')
            assert _word(debug,base+marker['status'])==0xbeef
            actual=_word(debug,base+marker['written']);carry=bool(_word(debug,base+marker['flags'])&1)
            free_after=_word(debug,base+marker['free_after'])
            if free_clusters:
                assert not carry and 0<actual<1024, f'expected short write: AX={actual} CF={carry}'
            else:
                assert carry or actual==0, f'expected disk-full failure: AX={actual} CF={carry}'
            assert free_after==0
            status=debug.workspace_provenance_status();native=status['native']
            assert not native['valid'] and native['phase']=='invalid'
            assert native['fault']=='DOS write failed or was short' and native['bytes-written']==0
            assert status['policy']['reservations']==status['policy']['completed']==0
            assert list(keeps.iterdir())==[]
            sealed=debug.workspace_seal(timeout_ms=60000)
            assert sealed['keep_policy']['status']=='not-ready'
            payload=debug.workspace_read('SAVE.DAT',sealed['workspace']['generation']['artifact'])['data']
            if not carry:
                assert payload==b'Z'*actual
            assert debug.workspace_provenance_status()['policy']['reservations']==0
            assert list(keeps.iterdir())==[]
            restored=debug.load_state(sealed['checkpoint'],timeout_ms=60000)
            after=debug.workspace_provenance_status()
            assert not after['native']['valid']
            assert after['policy']['reservations']==after['policy']['completed']==0
            assert list(keeps.iterdir())==[]
            witness={'free_clusters_before':free_clusters,'free_clusters_after':free_after,
                     'requested':1024,'ax':actual,'carry':carry,'file_size':len(payload),
                     'file_sha256':hashlib.sha256(payload).hexdigest(),'stop':result['outcome'],
                     'invalid_after_restore':not after['native']['valid']}
            (tmp_path/'disk-full-witness.json').write_text(json.dumps(witness,sort_keys=True))
            print('disk-full witness:',json.dumps(witness,sort_keys=True),flush=True)
            debug.delete_breakpoint(restored['controls']['breakpoints'][point['breakpoint_id']])
            debug.workspace_provenance_stop()
            assert debug.run(timeout_ms=10000)['outcome']=='guest_exit'
    assert hashlib.sha256(binary.read_bytes()).hexdigest()==source_hash
    assert digest(filler)==filler_hash and not (directory/'SAVE.DAT').exists()
