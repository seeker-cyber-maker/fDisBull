"""JSON workspace routing and captured startup directory contracts."""
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from fdisbull.debugger import DebugWorkspace
from test_qemu_workspace import session


def _workspace(tmp_path):
    workspace=DebugWorkspace();calls=[]
    fake=SimpleNamespace(run_id='run',project=SimpleNamespace(path=(tmp_path/'project.fdb').resolve()),metadata={'backend':'qemu-dos'})
    fake.workspace_read=lambda **kw:dict(generation='g',data=b'\x00\xff',size=2)
    fake.workspace_edit=lambda **kw:(calls.append(kw) or {'active':False})
    workspace.sessions['run']=fake
    return workspace,calls,fake.project.path


def test_json_read_and_edit_hex(tmp_path):
    workspace,calls,path=_workspace(tmp_path)
    result=workspace.invoke('debug-workspace-read',str(path),{'run':'run','path':'A.DAT'})
    assert result['data_hex']=='00ff' and 'data' not in result
    assert json.loads(json.dumps(result))['data_hex']=='00ff'
    params={'run':'run','generation':'g','operation':'write','path':'A.DAT',
            'data_hex':'00ff','expected_sha256':'a'*64}
    assert workspace.invoke('debug-workspace-edit',str(path),params)=={'active':False}
    assert calls==[{'generation':'g','operation':'write','path':'A.DAT','data':b'\x00\xff','expected_sha256':'a'*64}]


def test_json_save_output_preserves_explicit_attestation(tmp_path):
    workspace,calls,path=_workspace(tmp_path)
    session=workspace.sessions['run']
    session.workspace_save_output=lambda **kw:(calls.append(kw) or {'provenance':'caller-attested'})
    params={'run':'run','path':'SAVE.DAT','new_destination':str(tmp_path/'save.dat'),
            'closed_and_flushed':True,'timeout_ms':4000}
    assert workspace.invoke('debug-workspace-save-output',str(path),params)=={'provenance':'caller-attested'}
    assert calls==[{key:value for key,value in params.items() if key!='run'}]


@pytest.mark.parametrize('options',[{'data_hex':'0'}, {'data_hex':'gg'}, {'data_hex':3}, {'data_hex':'00','data':'00'}])
def test_json_edit_bad_hex_rejected_before_dispatch(tmp_path,options):
    workspace,calls,path=_workspace(tmp_path)
    with pytest.raises(ValueError):
        workspace.invoke('debug-workspace-edit',str(path),{'run':'run','generation':'g','operation':'create','path':'A',**options})
    assert calls==[]


def test_omitted_game_dir_uses_captured_startup_workspace(tmp_path,monkeypatch):
    import fdisbull.project
    initial=tmp_path/'initial';initial.mkdir();other=tmp_path/'later';other.mkdir()
    monkeypatch.chdir(initial);workspace=DebugWorkspace();monkeypatch.chdir(other)
    calls=[]
    class FakeProject:
        def __init__(self,path): self.path=Path(path).resolve()
        def debugger(self,**params):
            calls.append(params)
            return SimpleNamespace(run_id=str(len(calls)),status=lambda:{'ok':True})
        def __exit__(self,*args): pass
    monkeypatch.setattr(fdisbull.project,'Project',FakeProject)
    assert workspace.invoke('debug-launch','db',{'backend':'qemu-dos','executable':'qemu'})=={'ok':True}
    workspace.invoke('debug-launch','db',{'backend':'qemu-dos','executable':'qemu','game_dir':'explicit'})
    assert calls[0]['game_dir']==str(initial.resolve()) and calls[1]['game_dir']=='explicit'


def test_legacy_process_state_info_does_not_claim_workspace(session,monkeypatch):
    import fdisbull.qemu_dos_checkpoint as checkpoint
    bundle={'format':checkpoint.FORMAT,'fixture':'old'}
    sidecar=checkpoint._sha(checkpoint._json(bundle))
    artifact=session.project._debug_artifact(session.run_id,'legacy.qcow2','state',b'legacy',
                    {'format':checkpoint.FORMAT,'sidecar_sha256':sidecar})
    monkeypatch.setattr(checkpoint,'_unarchive',lambda data:(b'machine',bundle))
    info=session.project.debug_state_info(artifact['artifact'])
    assert info['metadata']['format']==checkpoint.FORMAT
    assert 'workspace' not in info['metadata']
    assert 'disk_read_profile' not in info and 'disk_read_profile' not in info['metadata']
    assert info['scope']=='stopped DOS process, private disk, layers and debugger controls'


@pytest.mark.parametrize('runtime,listing', [(None, {}), ([], {}), ({'machine': None}, {}),
                                              ({}, {'disk_read_profile': 'sync-pio'})])
def test_state_listing_refuses_invalid_or_unverified_disk_hint(session, monkeypatch, runtime, listing):
    import fdisbull.qemu_dos_checkpoint as checkpoint

    bundle = {'format': checkpoint.FORMAT, 'runtime': runtime}
    listing.update(format=checkpoint.FORMAT, sidecar_sha256=checkpoint._sha(checkpoint._json(bundle)))
    artifact = session.project._debug_artifact(session.run_id, 'hint.qcow2', 'state', b'fixture', listing)
    monkeypatch.setattr(checkpoint, '_unarchive', lambda data: (b'machine', bundle))
    with pytest.raises(ValueError, match='sidecar|machine configuration|disk read profile'):
        session.project.debug_state_info(artifact['artifact'])


def _failed_command(tmp_path, method, fault):
    from fdisbull.cli import respond
    workspace, calls, path = _workspace(tmp_path)

    def operate(**kwargs):
        calls.append(kwargs)
        raise fault

    setattr(workspace.sessions['run'], method.removeprefix('debug-').replace('-', '_'), operate)
    request = {'id': 7, 'method': method, 'params': {'project': str(path), 'run': 'run'}}
    reply = json.loads(json.dumps(respond(request, debugger=workspace)))
    assert calls == [{}] and reply['id'] == 7 and reply['ok'] is False
    assert reply['error']['type'] == type(fault).__name__ and reply['error']['message'] == str(fault)
    return reply['error']


@pytest.mark.parametrize('command', ['export', 'keep', 'save-output', 'provenance-capture'])
def test_json_known_workspace_failure_keeps_publication_evidence(tmp_path, command):
    from fdisbull.dos_file_layers import FORMAT as generation_format
    from fdisbull.qemu_dos_provenance import FORMAT as provenance_format
    from fdisbull.qemu_workspace_output import FORMAT as output_format

    failure = RuntimeError('write or cleanup failed')
    receipt = dict(format=generation_format, generation='g', dos_path='SAVE.DAT',
                   destination=str(tmp_path / 'kept.dat'), durable=True, artifact='receipt',
                   size=3, sha256='a' * 64, receipt_persisted=True,
                   publication='uncertain; do not replay',
                   cleanup_errors=[dict(operation='close-file', type='OSError', message='late close')])
    if command == 'save-output':
        failure.result = dict(format=output_format, checkpoint={'artifact': 'sealed'},
                              generation={'artifact': 'g'}, export=receipt, receipt_persisted=False,
                              publication='do not replay', close_error=dict(type='OSError', message='shutdown'))
    elif command == 'provenance-capture':
        failure.result = dict(format=provenance_format, checkpoint='sealed', generation={'artifact': 'g'},
                              export_published=False, receipt_persisted=False)
    else:
        failure.result = receipt
    error = _failed_command(tmp_path, 'debug-workspace-' + command, failure)
    assert error['result'] == failure.result
    if command in ('export', 'keep'):
        late_close = TimeoutError('file close timed out')
        late_close.result = receipt
        error = _failed_command(tmp_path, 'debug-workspace-' + command, late_close)
        assert error['result'] == receipt and receipt['publication'] == 'uncertain; do not replay'


@pytest.mark.parametrize('command,known', [('status', True), ('keep', False), ('read', False),
                                            ('save-output', True), ('export', True)])
def test_json_does_not_return_unrelated_workspace_error_details(tmp_path, command, known):
    from fdisbull.dos_file_layers import FORMAT
    fault = ValueError('refused')
    fault.result = dict(format=FORMAT if known else 'unknown', internal='private detail')
    if command != 'export':
        fault.result['publication'] = 'uncertain; do not replay'
    assert 'result' not in _failed_command(tmp_path, 'debug-workspace-' + command, fault)
    unrelated = RuntimeError('no public receipt')
    unrelated.result = fault.result
    with pytest.raises(RuntimeError, match='no public receipt'):
        _failed_command(tmp_path, 'debug-workspace-' + command, unrelated)


@pytest.mark.parametrize('command', ['export', 'keep', 'save-output', 'seal', 'run'])
def test_late_deadline_reports_an_already_completed_copy(tmp_path, command):
    from fdisbull.dos_file_layers import FORMAT as export_format
    from fdisbull.qemu_workspace import FORMAT as workspace_format
    from fdisbull.qemu_workspace_output import FORMAT as output_format
    receipt = dict(format=export_format, artifact='copy', durable=True, generation='g',
                   destination=str(tmp_path / 'written.dat'), sha256='c' * 64)
    failure = TimeoutError('outer deadline')
    policy = dict(outcome='kept', policy='id', export=receipt)
    sealed = dict(checkpoint='cp', workspace=dict(format=workspace_format, generation={'artifact': 'g'}))
    if command == 'run':
        failure.result = dict(save_keep=dict(**sealed, policy=policy), session={'private': 'omit'})
    elif command == 'seal':
        failure.result = dict(**sealed, keep_policy=policy, status={'private': 'omit'})
    elif command == 'save-output':
        failure.result = dict(format=output_format, artifact='output', export=receipt, checkpoint={'artifact': 'cp'})
    else:
        failure.result = receipt
    method = 'debug-run' if command == 'run' else 'debug-workspace-' + command
    effects = _failed_command(tmp_path, method, failure)['result']
    assert effects['publication'] == 'do not replay'
    if command in ('run', 'seal'):
        assert effects['checkpoint'] == 'cp' and effects['keep_policy'] == policy
        assert 'session' not in effects and 'status' not in effects and 'workspace' not in effects
    else:
        assert effects['receipt_persisted'] is True
        assert effects['artifact'] == ('output' if command == 'save-output' else 'copy')
    assert 'publication' not in receipt


def test_seal_failure_reports_only_checkpoint_and_pending_copy(tmp_path, session, monkeypatch):
    from fdisbull import qemu_workspace as workspace, qemu_dos_provenance as witness
    from fdisbull.dos_file_layers import FORMAT
    from test_qemu_dos_save_admission import configured_save
    debug = configured_save(session, tmp_path)
    directory = tmp_path / 'kept'
    directory.mkdir()
    debug.workspace_keep_policy('SAVE.DAT', directory, mode='save')
    sealed = dict(checkpoint='first', workspace={'generation': {'artifact': 'g'}}, status={'private': 'omit'})
    published = dict(format=FORMAT, generation='g', durable=True, artifact='written')
    monkeypatch.setattr(workspace, '_seal_workspace', lambda *a: sealed)
    pending = dict(policy='policy', outcome='needs-reconciliation', reservation={'sequence': 1}, export=published)

    def fail(*args):
        error = RuntimeError('journal failed')
        error.result = dict(**pending, internal_context={'private': 'omit'})
        raise error

    monkeypatch.setattr(witness, 'service_policy', fail)
    with pytest.raises(RuntimeError, match='journal failed') as caught:
        debug.workspace_seal()
    assert caught.value.result['checkpoint'] == sealed
    result = _failed_command(tmp_path, 'debug-workspace-seal', caught.value)['result']
    assert result == dict(format='fdisbull-qemu-keep-failure-1', checkpoint='first', generation='g',
                          publication='do not replay', keep_policy=pending)
    assert 'result' not in _failed_command(tmp_path, 'debug-workspace-read', ValueError('different'))


@pytest.mark.parametrize('format_name', ['fdisbull-dos-guest-create-1', 'fdisbull-dos-save-operations-1'])
def test_late_provenance_deadline_returns_stored_proof_without_observer_state(tmp_path, format_name):
    fault = TimeoutError('proof already written')
    public = dict(format=format_name, artifact='proof', generation='g', sha256='c' * 64,
                  guest_create_provenance=True, kind='workspace-guest-create-provenance')
    fault.result = dict(**public, binding={'internal': 'omit'}, native={'private': 'omit'})
    error = _failed_command(tmp_path, 'debug-workspace-provenance-capture', fault)
    assert error['result'] == dict(**public, receipt_persisted=True, export_published=False,
                                   publication='do not replay')
    for key in ('sha256', 'artifact', 'generation', 'kind', 'guest_create_provenance'):
        missing = TimeoutError('unrelated timeout')
        missing.result = {k: v for k, v in fault.result.items() if k != key}
        assert 'result' not in _failed_command(tmp_path, 'debug-workspace-provenance-capture', missing)


@pytest.mark.parametrize('operation', ['provenance-start', 'keep-policy', 'provenance-stop'])
def test_completed_observer_timeout_reports_only_the_owned_path_and_policy(tmp_path, operation):
    from fdisbull.qemu_dos_provenance import CHECKPOINT
    error = TimeoutError('deadline elapsed')
    policy = None if operation == 'provenance-start' else 'authorized'
    active = operation != 'provenance-stop'
    error.result = dict(format=CHECKPOINT, binding=dict(path='SAVE.DAT', policy_id=policy, private='omit'),
                        native=dict(active=active, private='omit'))
    record = _failed_command(tmp_path, 'debug-workspace-' + operation, error)['result']
    assert record == dict(format='fdisbull-qemu-witness-failure-1', operation=operation,
                          policy=policy, path='SAVE.DAT', active_at_return=active, publication='do not replay')


def test_deadline_after_real_export_retains_receipt_and_shutdown_fault(session, tmp_path, monkeypatch):
    from fdisbull import qemu_dos_history as history
    from test_qemu_workspace_edits import prepared_host
    from fdisbull.dos_file_layers import WorkspaceStore
    debug, _ = prepared_host(session, tmp_path)
    store = WorkspaceStore(debug)
    base = debug._dos_workspace['generation']['artifact']
    generation = store.create_file(base, 'FILE.DAT', b'written')['artifact']
    destination = tmp_path / 'copy.dat'
    clock = SimpleNamespace(monotonic=lambda: 1.0)
    release, write = debug.close, store.export_file
    calls = []

    def export(*args):
        calls.append('export')
        receipt = write(*args)
        clock.monotonic = lambda: 3.0
        return receipt

    def close():
        calls.append('close')
        release()
        raise OSError('shutdown journal failed')

    with monkeypatch.context() as patch:
        patch.setattr(history, 'request_deadline', lambda *a: 2.0)
        patch.setattr(history, 'time', clock)
        patch.setattr(debug, 'close', close)
        patch.setattr(debug, '_workspace_store', lambda: store)
        patch.setattr(store, 'export_file', export)
        with pytest.raises(TimeoutError, match='outer deadline') as caught:
            debug.workspace_export('FILE.DAT', destination, generation=generation)
    assert calls == ['export', 'close'] and debug.closed and destination.read_bytes() == b'written'
    result = _failed_command(tmp_path, 'debug-workspace-export', caught.value)['result']
    assert result['receipt_persisted'] and result['artifact'] == caught.value.result['artifact']
    assert result['durable'] and result['publication'] == 'do not replay'
    assert result['close_error'] == {'type': 'OSError', 'message': 'shutdown journal failed'}
