"""Host-only admission and failure contracts for attested workspace output."""
from copy import deepcopy
import pytest

from test_qemu_workspace import session
from test_qemu_workspace_edits import prepared_host


@pytest.mark.parametrize('destination',[None,1,b'/private/output.dat','relative.dat','/bad\0name'])
def test_invalid_output_destination_refuses_before_native_observation(session,tmp_path,monkeypatch,destination):
    from fdisbull import qemu_workspace_output as output
    debug,_=prepared_host(session,tmp_path)
    def unexpected(*args):
        raise AssertionError('Invalid destination reached native observation')
    monkeypatch.setattr(output,'_boundary',unexpected)
    with pytest.raises(ValueError,match='absolute new host destination'):
        debug.workspace_save_output('SAVE.DAT',destination,closed_and_flushed=True)


@pytest.mark.parametrize('attestation', [False, None, 1, 'true'])
def test_literal_attestation_refuses_before_checkpoint_or_export(session,tmp_path,monkeypatch,attestation):
    debug,root=prepared_host(session,tmp_path)
    calls=[]
    monkeypatch.setattr(debug,'workspace_seal',lambda **kwargs:calls.append('seal'))
    before=deepcopy(debug._dos_workspace)
    destination=tmp_path/'output.dat'
    with pytest.raises((ValueError,TypeError)):
        debug.workspace_save_output('SAVE.DAT',destination,closed_and_flushed=attestation)
    assert not calls and not destination.exists()
    assert debug._dos_workspace==before


def test_missing_attestation_refuses_before_seal(session,tmp_path,monkeypatch):
    debug,root=prepared_host(session,tmp_path)
    calls=[]
    monkeypatch.setattr(debug,'workspace_seal',lambda **kwargs:calls.append('seal'))
    with pytest.raises(ValueError,match='attestation'):
        debug.workspace_save_output('SAVE.DAT',tmp_path/'output.dat')
    assert not calls and not (tmp_path/'output.dat').exists()


def _qualified(debug):
    from fdisbull import qemu_workspace_output as output
    runtime=dict(format=output.RUNTIME_FORMAT,version=output.VERSION,files={
        'system.img':dict(sha256=output.QUALIFIED_IMAGE_SHA256),
        'source/kernel.zip':dict(sha256=output.LOCK['kernel']),
        'source/freecom.zip':dict(sha256=output.LOCK['freecom'])})
    debug._workspace_runtime_component=runtime
    state=debug._dos_workspace
    state['runtime_descriptor']=deepcopy(runtime)
    state['runtime_component_sha256']=output._sha(output._json(runtime))
    debug._process={'state':'active'};debug._ready=dict(list_of_lists_segment=0x100,
        list_of_lists_offset=0x20,child_psp=0x300)
    debug._nonce=bytes(range(16));debug._runtime_epoch='epoch-1'
    debug.layers=lambda:dict(active=[])
    debug.registers=lambda:dict(registers={'rip':'0x100'},instruction_pointer='0x100',
        linear_pc='0x1100',cpu_mode='real',address_state=dict(paging=False,
        register_context_match=True,machine_vcpus=1,code_bits=16,a20=True,control=dict(CR0='0x0')))
    return debug


def test_physical_reader_rejects_outside_low_ram_and_selects_physical(session):
    from fdisbull import qemu_workspace_output as output
    calls=[]
    class Remote:
        def memory(self,address,length,*,space,timeout_ms):
            calls.append((address,length,space,timeout_ms));return b'X'*length
    session.vm.debugger=lambda:Remote()
    session._history_remaining_ms=lambda:123
    assert output._read_physical(session,0x9ffff,1)==b'X'
    assert calls==[(0x9ffff,1,'physical',123)]
    for address,length in [(0x9ffff,2),(0xa0000,1),(-1,1),(0,0),(True,1),(0,True)]:
        with pytest.raises(ValueError): output._read_physical(session,address,length)
    assert len(calls)==1


def test_physical_reader_rejects_short_reply(session):
    from fdisbull import qemu_workspace_output as output
    class Remote:
        def memory(self,*a,**kw): return b''
    session.vm.debugger=lambda:Remote();session._history_remaining_ms=lambda:100
    with pytest.raises(ValueError,match='incomplete'):output._read_physical(session,0,1)


@pytest.mark.parametrize('change',['image','source_package','descriptor','source','version'])
def test_runtime_identity_mismatch_refused(session,tmp_path,change):
    from fdisbull import qemu_workspace_output as output
    debug,_=prepared_host(session,tmp_path);_qualified(debug)
    if change=='image': debug._workspace_runtime_component['files']['system.img']['sha256']='0'*64
    elif change=='source_package':debug._workspace_runtime_component['files']['source/kernel.zip']['sha256']='0'*64
    elif change=='descriptor':debug._dos_workspace['runtime_component_sha256']='0'*64
    elif change=='source':debug._dos_workspace['source_sha256']='0'*64
    else:debug._dos_workspace['version']=-1
    with pytest.raises(ValueError,match='runtime|workspace'):
        output._admit_runtime(debug)


@pytest.mark.parametrize('change',['protected','paging','cpus','context','layer','task','sync','pending','held'])
def test_context_refuses_unsafe_execution_and_input(session,tmp_path,change):
    from fdisbull import qemu_workspace_output as output
    debug,_=prepared_host(session,tmp_path);_qualified(debug)
    initial=debug.registers()
    if change=='protected':initial['address_state']['control']['CR0']='0x1'
    elif change=='paging':initial['address_state']['paging']=True
    elif change=='cpus':initial['address_state']['machine_vcpus']=2
    elif change=='context':initial['address_state']['register_context_match']=False
    elif change=='layer':debug.layers=lambda:dict(active=['layer'])
    elif change=='task':debug._dos_task_views={'other':{}}
    elif change=='sync':debug.vm._clock_sync={}
    elif change=='pending':debug.vm._physical_input=dict(pending=['edge'],leases={},valid=True)
    elif change=='held':debug.vm._physical_input=dict(pending=[],leases={'a':1},valid=True)
    debug.registers=lambda:deepcopy(initial)
    with pytest.raises(ValueError):output._context(debug)


@pytest.mark.parametrize('epoch',[None,'',42])
def test_context_requires_runtime_epoch(session,tmp_path,epoch):
    from fdisbull import qemu_workspace_output as output
    debug,_=prepared_host(session,tmp_path);_qualified(debug)
    debug._runtime_epoch=epoch
    with pytest.raises(ValueError,match='epoch'):output._context(debug)


@pytest.mark.parametrize('open_count,dirty_count',[(1,0),(0,1),(1,1)])
def test_boundary_refuses_any_global_open_or_dirty(session,monkeypatch,open_count,dirty_count):
    from fdisbull import qemu_workspace_output as output
    monkeypatch.setattr(output,'_context',lambda owner:dict(process=dict(
        list_of_lists_segment=1,list_of_lists_offset=2,child_psp=3)))
    monkeypatch.setattr(output,'observe_guest_files',lambda *a:dict(
        ordinary_open_count=open_count,dirty_buffer_count=dirty_count))
    with pytest.raises(ValueError,match='open|dirty'):output._boundary(session)


def test_boundary_rejects_cpu_change_during_double_observation(session,monkeypatch):
    from fdisbull import qemu_workspace_output as output
    values=iter([dict(process=dict(list_of_lists_segment=1,list_of_lists_offset=2,child_psp=3),pc=1),
                 dict(process=dict(list_of_lists_segment=1,list_of_lists_offset=2,child_psp=3),pc=2)])
    monkeypatch.setattr(output,'_context',lambda owner:next(values))
    monkeypatch.setattr(output,'observe_guest_files',lambda *a:dict(ordinary_open_count=0,dirty_buffer_count=0))
    with pytest.raises(ValueError,match='changed'):output._boundary(session)


def _orchestration(session,tmp_path,monkeypatch):
    from fdisbull import qemu_workspace_output as output
    from fdisbull.dos_file_layers import WorkspaceStore
    debug,root=prepared_host(session,tmp_path);_qualified(debug)
    store=WorkspaceStore(debug);base=debug._dos_workspace['generation']['artifact']
    entry=store.create_file(base,'SAVE.DAT',b'guest-content')
    generation=entry['artifact']
    saved=debug._artifact('snapshot.qcow2','state',b'checkpoint',{})
    monkeypatch.setattr(output,'_seal_workspace',lambda owner:dict(checkpoint=saved['artifact'],
        workspace=dict(generation=dict(artifact=generation))))
    boundary=dict(context=dict(pc='same',epoch='epoch-1'),files=dict(ordinary_open_count=0,dirty_buffer_count=0))
    monkeypatch.setattr(output,'_boundary',lambda owner:deepcopy(boundary))
    return debug,root,output,boundary,saved,generation


def test_success_returns_attestation_and_exact_export(session,tmp_path,monkeypatch):
    debug,root,output,boundary,saved,generation=_orchestration(session,tmp_path,monkeypatch)
    target=tmp_path/'out.bin'
    result=output.save_output(debug,'D:\\SAVE.DAT',target,closed_and_flushed=True)
    assert target.read_bytes()==b'guest-content'
    assert result['provenance']=='caller-attested' and result['guest_create_provenance'] is False
    assert result['file_state_before']==result['file_state_after']==boundary['files']
    assert result['checkpoint']['artifact']==saved['artifact'] and result['generation']['artifact']==generation
    assert result['export']['durable'] and result['artifact']


@pytest.mark.parametrize('changed',['pc','epoch','files'])
def test_postseal_change_prevents_publication(session,tmp_path,monkeypatch,changed):
    debug,root,output,boundary,saved,generation=_orchestration(session,tmp_path,monkeypatch)
    altered=deepcopy(boundary)
    if changed=='files':altered['files']['dirty_buffer_count']=1
    else:altered['context'][changed]='different'
    sequence=iter([boundary,altered]);monkeypatch.setattr(output,'_boundary',lambda owner:next(sequence))
    target=tmp_path/'out.bin'
    with pytest.raises(ValueError,match='changed') as error:
        output.save_output(debug,'SAVE.DAT',target,closed_and_flushed=True)
    assert not target.exists() and debug.closed
    assert error.value.result['checkpoint']==saved['artifact']
    assert error.value.result['export_published'] is False


def test_output_receipt_failure_exposes_durable_effect_without_replay(session,tmp_path,monkeypatch):
    debug,root,output,boundary,saved,generation=_orchestration(session,tmp_path,monkeypatch)
    original=debug._artifact
    def failing(name,kind,*args,**kwargs):
        if kind==output.KIND:raise OSError('receipt persistence failed')
        return original(name,kind,*args,**kwargs)
    debug._artifact=failing
    target=tmp_path/'out.bin'
    with pytest.raises(OSError) as error:output.save_output(debug,'SAVE.DAT',target,closed_and_flushed=True)
    assert target.read_bytes()==b'guest-content' and debug.closed
    assert error.value.result['export']['durable'] and error.value.result['receipt_persisted'] is False
    assert error.value.result['publication']=='do not replay'


@pytest.mark.parametrize('path', ['MISSING.DAT','GAME.COM'])
def test_postseal_path_refusal_identifies_checkpoint_without_export(session,tmp_path,monkeypatch,path):
    debug,root,output,boundary,saved,generation=_orchestration(session,tmp_path,monkeypatch)
    # GAME.COM is protected already at admission; exercise a path that becomes
    # protected in the sealed generation by adding it after the current check.
    if path=='GAME.COM':
        monkeypatch.setattr(output,'_select_output',lambda *a: (_ for _ in ()).throw(ValueError('protected')))
        path='LATER.DAT'
    target=tmp_path/'out.bin'
    with pytest.raises(ValueError) as error:
        output.save_output(debug,path,target,closed_and_flushed=True)
    assert not target.exists()
    assert error.value.result['checkpoint']==saved['artifact']
    assert error.value.result['export_published'] is False
    assert error.value.result['receipt_persisted'] is False


def test_postseal_observer_error_reports_checkpoint_without_export(session,tmp_path,monkeypatch):
    debug,root,output,boundary,saved,generation=_orchestration(session,tmp_path,monkeypatch)
    calls=[]
    def observe(owner):
        calls.append(None)
        if len(calls)==2: raise ValueError('observer failed')
        return boundary
    monkeypatch.setattr(output,'_boundary',observe)
    target=tmp_path/'out.bin'
    with pytest.raises(ValueError) as error:
        output.save_output(debug,'SAVE.DAT',target,closed_and_flushed=True)
    assert not target.exists() and debug.closed
    assert error.value.result['checkpoint']==saved['artifact']
    assert error.value.result['export_published'] is False
    assert error.value.result['receipt_persisted'] is False


def test_generation_receipt_failure_reports_checkpoint_without_export(session,tmp_path,monkeypatch):
    debug,root,output,boundary,saved,generation=_orchestration(session,tmp_path,monkeypatch)
    def fail_receipt(*args):
        raise OSError('generation receipt unavailable')
    monkeypatch.setattr(output,'_generation_receipt',fail_receipt)
    target=tmp_path/'out.bin'
    with pytest.raises(OSError,match='generation receipt unavailable') as error:
        output.save_output(debug,'SAVE.DAT',target,closed_and_flushed=True)
    assert not target.exists()
    assert error.value.result['checkpoint']==saved['artifact']
    assert error.value.result['generation']['artifact']==generation
    assert error.value.result['export_published'] is False
    assert error.value.result['receipt_persisted'] is False


@pytest.mark.parametrize('kind',['scheduled','clock_budget','frame_key'])
def test_context_rejects_additional_active_input_and_clock_owners(session,tmp_path,kind):
    from fdisbull import qemu_workspace_output as output
    debug,_=prepared_host(session,tmp_path);_qualified(debug)
    if kind=='scheduled':
        debug.vm._physical_input=dict(pending=[],leases={},valid=True,schedule=dict(bound=True))
    elif kind=='clock_budget':debug.vm._active_clock_budget={'token':'active'}
    else:debug.vm._frame_key_owner={'held':['a']}
    with pytest.raises(ValueError):output._context(debug)


def _child_files():
    def entry(handle, sft_index, position, refs):
        return dict(handle=handle, sft_index=sft_index, kind='file', references=refs,
                    access='read-write', drive=3, dos_name='SLOT.DAT', position=position, size=600)
    return dict(child_psp=0x300, handles=[dict(handle=0, kind='device'),
        entry(5, 7, 2, 2), entry(6, 8, 511, 1), entry(7, 7, 2, 2)],
        ordinary_open_count=3, dirty_buffer_count=2, sharing='unknown', locks='unknown',
        flush_boundary='unknown', consistency='two observations', open_sft=[{'other': True}])


def test_status_reports_only_child_file_cursors_on_request(session, tmp_path, monkeypatch):
    from fdisbull import qemu_workspace_output as output
    from fdisbull.debugger import DebugWorkspace

    debug, _ = prepared_host(session, tmp_path)
    _qualified(debug)
    server = DebugWorkspace()
    server.sessions[debug.run_id] = debug
    seen = []
    snapshot = _child_files()

    def scan(read, segment, offset, psp):
        seen.append((segment, offset, psp))
        return snapshot

    monkeypatch.setattr(output, 'observe_guest_files', scan)
    old = deepcopy(debug._dos_workspace)
    plain = debug.workspace_status()
    assert 'guest_files' not in plain and not seen
    reply = server.invoke('debug-workspace-status', debug.project.path,
                          dict(run=debug.run_id, include_guest_files=True))
    observed = reply.pop('guest_files')
    assert plain == reply and plain['live_guest_visibility'] is False
    assert observed['capture_epoch'] == 'epoch-1' and observed['child_psp'] == 0x300
    assert observed['run'] == debug.run_id and observed['linear_pc'] == '0x1100'
    assert observed['system_open_file_entries'] == 3 and observed['system_dirty_buffers'] == 2
    assert observed['flush_boundary'] == observed['sharing'] == observed['locks'] == 'unknown'
    assert 'open_sft' not in observed and 'buffers' not in observed
    first, second = observed['cursors']
    assert first['handles'] == [5, 7] and first['position'] == 2
    assert second['handles'] == [6] and second['position'] == 511
    assert first['dos_name'] == second['dos_name'] == 'SLOT.DAT'
    assert first['path'] is second['path'] is None
    assert seen == [(0x100, 0x20, 0x300)]
    assert debug._dos_workspace == old and plain == debug.workspace_status(include_guest_files=False)
    assert snapshot == _child_files()
    # Observing positions never authorizes a write, flush or host export.
    with pytest.raises(ValueError, match='open files'):
        output._boundary(debug)


@pytest.mark.parametrize('value', [0, 1, 'false', None, {}, []])
def test_status_requires_explicit_boolean_before_observation(session, tmp_path, monkeypatch, value):
    from fdisbull import qemu_workspace_output as output
    debug, _ = prepared_host(session, tmp_path)
    monkeypatch.setattr(output, '_context', lambda owner: pytest.fail('reached stopped guest'))
    with pytest.raises(ValueError, match='include_guest_files'):
        debug.workspace_status(include_guest_files=value)


@pytest.mark.parametrize('problem', ['partial', 'other-runtime', 'epoch-change', 'missing-reference'])
def test_status_never_guesses_positions(session, tmp_path, problem, monkeypatch):
    from fdisbull import qemu_workspace_output as output
    debug, _ = prepared_host(session, tmp_path)
    _qualified(debug)
    old = debug.workspace_status()
    if problem == 'partial':
        debug._qemu_cpu_delta_history = dict(valid=False, frozen=True)
    if problem == 'other-runtime':
        debug._workspace_runtime_component['files']['system.img']['sha256'] = '0' * 64

    def scan(*args):
        if problem == 'epoch-change':
            debug._runtime_epoch = 'new-owner'
        elif problem in ('partial', 'other-runtime'):
            pytest.fail('ineligible guest reached the file observer')
        snapshot = _child_files()
        if problem == 'missing-reference':
            for handle in snapshot['handles']:
                if handle.get('sft_index') == 7:
                    handle['references'] = 1
        return snapshot

    monkeypatch.setattr(output, 'observe_guest_files', scan)
    with pytest.raises(ValueError, match='partial CPU|runtime|context changed|reference count'):
        debug.workspace_status(include_guest_files=True)
    assert debug.workspace_status() == old


def test_passive_file_status_keeps_a_released_frame_owner_but_export_stays_blocked(
        session, tmp_path, monkeypatch):
    from fdisbull import qemu_workspace_output as output
    debug, _ = prepared_host(session, tmp_path)
    _qualified(debug)
    owner = dict(held=[], generation=4)
    debug.vm._frame_key_owner = owner
    queries = []

    def query():
        queries.append(True)
        return {'active': True, 'generation': 4, 'held': [], 'foreign-held': []}

    debug._frame_keys_query = query
    monkeypatch.setattr(output, 'observe_guest_files', lambda *args: _child_files())
    result = debug.workspace_status(include_guest_files=True)
    assert len(queries) == 2 and debug.vm._frame_key_owner is owner
    assert owner == dict(held=[], generation=4)
    assert result['guest_files']['cursors'][0]['handles'] == [5, 7]
    assert 'frame_key_state' not in result['guest_files']
    with pytest.raises(ValueError, match='frame keys'):
        output._boundary(debug)
    assert len(queries) == 2 and debug.vm._frame_key_owner is owner


@pytest.mark.parametrize('case', ['held', 'foreign-held', 'changed-generation', 'inactive'])
def test_file_positions_refuse_inconsistent_or_held_frame_keys(session, tmp_path, monkeypatch, case):
    from fdisbull import qemu_workspace_output as output
    debug, _ = prepared_host(session, tmp_path)
    _qualified(debug)
    debug.vm._frame_key_owner = dict(held=[], generation=4)
    state = {'active': case != 'inactive', 'generation': 4, 'held': [], 'foreign-held': []}
    if case in ('held', 'foreign-held'):
        state[case] = ['a']
    debug._frame_keys_query = lambda: state

    def observe(*args):
        assert case == 'changed-generation'
        state['generation'] += 1
        return _child_files()

    monkeypatch.setattr(output, 'observe_guest_files', observe)
    with pytest.raises(ValueError, match='frame keys|context changed'):
        debug.workspace_status(include_guest_files=True)


@pytest.mark.parametrize('fault', ['observer', 'changed', 'file-close', 'receipt'])
def test_shutdown_failure_keeps_primary_capture_effects(session, tmp_path, monkeypatch, fault):
    import hashlib
    import os
    debug, _, output, boundary, saved, generation = _orchestration(session, tmp_path, monkeypatch)
    target = tmp_path / 'out.bin'
    artifact, release, shutdown = debug._artifact, os.close, debug.close
    exports, failures, closes = [], [], []

    def record(name, kind, *args, **kwargs):
        if kind == output.KIND and fault == 'receipt':
            raise RuntimeError('output journal failed')
        item = artifact(name, kind, *args, **kwargs)
        if kind == 'workspace-export-receipt':
            exports.append(item['artifact'])
        return item

    def close_file(fd):
        release(fd)
        if exports and not failures and fault == 'file-close':
            failures.append(fd)
            raise OSError('export close failed')

    def close_vm():
        closes.append(True)
        shutdown()
        raise OSError('shutdown interrupted')

    def observe(owner):
        if not observations:
            observations.append(True)
            return boundary
        if fault == 'observer':
            raise ValueError('second observation failed')
        if fault == 'changed':
            return dict(boundary, context={'pc': 'changed'})
        return boundary

    observations = []
    kind, message = {'observer': (ValueError, 'second observation failed'),
                     'changed': (ValueError, 'changed during checkpoint'),
                     'file-close': (OSError, 'export close failed'),
                     'receipt': (RuntimeError, 'output journal failed')}[fault]
    with monkeypatch.context() as patch:
        patch.setattr(output, '_boundary', observe)
        patch.setattr(debug, '_artifact', record)
        patch.setattr(debug, 'close', close_vm)
        patch.setattr(os, 'close', close_file)
        with pytest.raises(kind, match=message) as caught:
            output.save_output(debug, 'SAVE.DAT', target, closed_and_flushed=True)
    effects = caught.value.result
    assert debug.closed and closes == [True]
    assert effects['close_error'] == {'type': 'OSError', 'message': 'shutdown interrupted'}
    assert effects['format'] == output.FORMAT and effects['receipt_persisted'] is False
    assert effects['generation']['artifact'] == generation
    if fault in ('changed', 'observer'):
        assert effects['checkpoint'] == saved['artifact']
        assert effects['export_published'] is False and not exports and not target.exists()
        return
    assert effects['checkpoint']['artifact'] == saved['artifact']
    assert target.read_bytes() == b'guest-content'
    receipt = effects['export']
    assert exports == [receipt['artifact']] and receipt['durable']
    assert receipt['sha256'] == hashlib.sha256(target.read_bytes()).hexdigest()
    assert effects['publication'] == 'do not replay'
    if fault == 'file-close':
        assert len(failures) == 1 and receipt['receipt_persisted'] is True
        assert [detail['operation'] for detail in receipt['cleanup_errors']] == ['close-file']
