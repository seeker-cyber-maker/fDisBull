"""Host-only journal tests; synthetic receipts do not assert guest provenance."""
import hashlib
import json
import os
import pytest

from test_qemu_workspace import session
from test_qemu_workspace_edits import prepared_host
from fdisbull.dos_file_layers import WorkspaceStore
from fdisbull.dos_keep_policy import KeepPolicyStore, PROVENANCE, PROVENANCE_KIND


def setup(session, tmp_path):
    debug, source = prepared_host(session, tmp_path)
    destination = tmp_path / 'kept'; destination.mkdir()
    base = debug._dos_workspace['generation']['artifact']
    store = KeepPolicyStore(debug)
    policy = store.create('D:\\SAVE.DAT', destination, 'observer-token', base)['artifact']
    return debug, store, policy, base, destination


def proof(debug, base, data, *, path='SAVE.DAT'):
    ws = WorkspaceStore(debug)
    generation = ws.create_file(base, path, data)['artifact']
    def event(sequence, function, handle=5, ax=0, requested=0, accepted=0):
        return dict(sequence=sequence,function=function,handle=handle,ax=ax,requested=requested,
                    accepted=accepted,carry=False,**{'caller-pc':0x1000,'return-pc':0x1002})
    events=[event(1,0x5b,ax=5)]
    if data: events.append(event(len(events)+1,0x40,ax=len(data),requested=len(data),accepted=len(data)))
    events.extend([event(len(events)+1,0x3e),event(len(events)+2,0x0d)])
    native={'api-version':1,'model':'qemu-pc-dos-save-witness-v1','active':True,'valid':True,
            'epoch':1,'generation':1,'event-count':len(events),'write-count':int(bool(data)),
            'bytes-written':len(data),'child-psp':0x100,'created-handle':5,'events':events,
            'payload-hex':data.hex(),'token':'observer-token','dos-path':'D:\\'+path,
            'source-ranges':[{'start':0x1000,'size':0x100}],'phase':'ready','pending':False,'create-seen':True,
            'close-seen':True,'flush-seen':True,'commit-seen':False}
    doc = dict(format=PROVENANCE, path=path, source_sha256=debug.metadata['source_sha256'],
               version=debug.version['id'], base_generation=base, generation=generation,
               payload_sha256=hashlib.sha256(data).hexdigest(), size=len(data),
               observer_token='observer-token', native=native)
    ref = debug._artifact('proof.json', PROVENANCE_KIND, json.dumps(doc).encode(), {})
    return generation, dict(artifact=ref['artifact'], sha256=ref['sha256'])


def test_policy_versions_deduplicate_and_survive_new_store(session, tmp_path):
    debug, store, policy, base, dest = setup(session, tmp_path)
    g1, p1 = proof(debug, base, b'first')
    result = store.apply(policy, g1, p1)
    assert result['outcome'] == 'kept' and (dest/'00000001.SAV').read_bytes() == b'first'
    assert KeepPolicyStore(debug).apply(policy, g1, p1)['outcome'] == 'already-kept'
    g2, p2 = proof(debug, base, b'second')
    assert store.apply(policy, g2, p2)['outcome'] == 'kept'
    assert (dest/'00000002.SAV').read_bytes() == b'second'
    assert store.status(policy)['completed'] == 2
    store.set_enabled(policy, False)
    with pytest.raises(ValueError, match='disabled'): store.apply(policy, g1, p1)
    store.set_enabled(policy, True)
    assert store.apply(policy, g1, p1)['outcome'] == 'already-kept'


def test_journal_survives_new_run_and_checkpoint_cursor_change(session,tmp_path):
    from test_qemu_dos_history import Harness
    debug, store, policy, base, dest = setup(session, tmp_path)
    gen, ref = proof(debug, base, b'checkpointed')
    store.apply(policy, gen, ref)
    # A different run represents the host after a checkpoint restore; the
    # policy journal is not an in-guest checkpoint or a native restore test.
    restored = Harness(debug.project, run_id='restored-run')
    restored._artifact = lambda *args: restored.project._debug_artifact(restored.run_id,*args)
    fresh = KeepPolicyStore(restored)
    assert fresh.status(policy)['completed'] == 1
    assert fresh.apply(policy, gen, ref)['outcome'] == 'already-kept'
    assert (dest/'00000001.SAV').read_bytes() == b'checkpointed'


def test_wrong_provenance_or_corrupted_output_refuses(session, tmp_path):
    debug, store, policy, base, dest = setup(session, tmp_path)
    gen, ref = proof(debug, base, b'bytes')
    with pytest.raises(ValueError, match='provenance'):
        store.apply(policy, gen, dict(ref, sha256='0'*64))
    store.apply(policy, gen, ref)
    (dest/'00000001.SAV').write_bytes(b'wrong')
    with pytest.raises(ValueError, match='differ'): store.apply(policy, gen, ref)
    (dest/'00000001.SAV').unlink()
    with pytest.raises(FileNotFoundError): store.apply(policy, gen, ref)


def test_failure_keeps_pending_and_never_replays(session, tmp_path, monkeypatch):
    debug, store, policy, base, dest = setup(session, tmp_path)
    gen, ref = proof(debug, base, b'bytes')
    calls=[]
    def fail(*args, **kwargs):
        calls.append(1); raise OSError('unknown publication')
    monkeypatch.setattr(store.workspace, 'export_file', fail)
    with pytest.raises(OSError) as error: store.apply(policy, gen, ref)
    assert error.value.result['outcome'] == 'needs-reconciliation'
    assert KeepPolicyStore(debug).apply(policy, gen, ref)['outcome'] == 'needs-reconciliation'
    assert len(calls) == 1 and not list(dest.iterdir())


def test_replaced_directory_and_symlink_refuse(session, tmp_path):
    debug, store, policy, base, dest = setup(session, tmp_path)
    gen, ref = proof(debug, base, b'bytes')
    renamed = dest.with_name('moved'); dest.rename(renamed); dest.mkdir()
    with pytest.raises(ValueError, match='identity'): store.apply(policy, gen, ref)
    dest.rmdir(); dest.symlink_to(renamed, target_is_directory=True)
    with pytest.raises(OSError): store.apply(policy, gen, ref)
    assert not list(renamed.iterdir())


def test_preexisting_collision_remains_pending(session, tmp_path):
    debug, store, policy, base, dest = setup(session, tmp_path)
    gen, ref = proof(debug, base, b'bytes')
    (dest/'00000001.SAV').write_bytes(b'original')
    with pytest.raises(FileExistsError): store.apply(policy, gen, ref)
    assert (dest/'00000001.SAV').read_bytes() == b'original'
    assert store.apply(policy, gen, ref)['outcome'] == 'needs-reconciliation'


def test_completion_receipt_failure_leaves_published_bytes_and_no_replay(session, tmp_path, monkeypatch):
    debug, store, policy, base, dest = setup(session, tmp_path)
    gen, ref = proof(debug, base, b'published')
    original = store._put
    def fail_complete(kind, doc):
        if doc.get('action') == 'complete': raise OSError('journal unavailable')
        return original(kind, doc)
    monkeypatch.setattr(store, '_put', fail_complete)
    with pytest.raises(OSError) as error: store.apply(policy, gen, ref)
    assert error.value.result['outcome'] == 'needs-reconciliation'
    assert error.value.result['export']['durable'] is True
    assert error.value.result['export']['sha256'] == hashlib.sha256(b'published').hexdigest()
    assert (dest/'00000001.SAV').read_bytes() == b'published'
    assert KeepPolicyStore(debug).apply(policy, gen, ref)['outcome'] == 'needs-reconciliation'
    assert len(list(dest.iterdir())) == 1


def test_caller_transaction_refused_before_reservation(session, tmp_path):
    debug, store, policy, base, dest = setup(session, tmp_path)
    gen, ref = proof(debug, base, b'data')
    with debug.project.transaction(True):
        with pytest.raises(ValueError, match='transaction'): store.apply(policy, gen, ref)
    assert store.status(policy)['reservations'] == 0 and not list(dest.iterdir())


def test_forged_provenance_field_rejected(session, tmp_path):
    debug, store, policy, base, dest = setup(session, tmp_path)
    gen, ref = proof(debug, base, b'data')
    row = debug.project.db.execute('SELECT data FROM debug_artifacts WHERE id=?',(ref['artifact'],)).fetchone()
    doc = json.loads(bytes(row['data'])); doc['observer_token'] = 'different'
    bad = debug._artifact('bad.json', PROVENANCE_KIND, json.dumps(doc).encode(), {})
    with pytest.raises(ValueError, match='provenance|Provenance|misbound'):
        store.apply(policy, gen, dict(artifact=bad['artifact'], sha256=bad['sha256']))
    assert store.status(policy)['reservations'] == 0 and not list(dest.iterdir())


@pytest.mark.parametrize('change', ['invalid', 'missing_flush', 'payload', 'order', 'short_write'])
def test_synthetic_native_proof_tampering_refuses_before_reservation(session,tmp_path,change):
    debug, store, policy, base, dest = setup(session, tmp_path)
    gen, ref = proof(debug, base, b'data')
    row = debug.project.db.execute('SELECT data FROM debug_artifacts WHERE id=?',(ref['artifact'],)).fetchone()
    doc = json.loads(bytes(row['data'])); native=doc['native']
    if change == 'invalid': native['valid']=False
    elif change == 'missing_flush': native['flush-seen']=False
    elif change == 'payload': native['payload-hex']=b'fake'.hex()
    elif change == 'order': native['events'][1]['function']=0x3e
    else: native['events'][1]['accepted']=1
    bad=debug._artifact('bad-native.json',PROVENANCE_KIND,json.dumps(doc).encode(),{})
    with pytest.raises(ValueError): store.apply(policy,gen,dict(artifact=bad['artifact'],sha256=bad['sha256']))
    assert store.status(policy)['reservations']==0 and not list(dest.iterdir())


def test_directory_swap_between_check_and_export_refuses(session,tmp_path,monkeypatch):
    debug, store, policy, base, dest = setup(session,tmp_path)
    gen, ref = proof(debug,base,b'data')
    original = store.workspace.export_file
    moved = dest.with_name('original-directory')
    def swap_then_export(*args,**kwargs):
        dest.rename(moved)
        dest.mkdir()
        return original(*args,**kwargs)
    monkeypatch.setattr(store.workspace,'export_file',swap_then_export)
    with pytest.raises(ValueError,match='identity') as error:
        store.apply(policy,gen,ref)
    assert error.value.result['outcome']=='needs-reconciliation'
    assert not list(dest.iterdir()) and not list(moved.iterdir())
    assert store.status(policy)['pending']==1


def test_v2_proof_policy_deduplicates_and_checks_actual_generation(session,tmp_path):
    from test_dos_save_operations import create
    debug,store,policy,base,dest=setup(session,tmp_path)
    ws=WorkspaceStore(debug);generation=ws.create_file(base,'SAVE.DAT',b'abc')['artifact']
    native=create();native['token']='observer-token'
    doc=dict(format='fdisbull-dos-save-operations-1',path='SAVE.DAT',
        source_sha256=debug.metadata['source_sha256'],version=debug.version['id'],
        base_generation=base,generation=generation,payload_sha256=hashlib.sha256(b'abc').hexdigest(),
        size=3,observer_token='observer-token',native=native,
        binding=dict(mode='save',initial_exists=False,initial_payload_hex='',temporary_path=None,
            path='SAVE.DAT',observer_token='observer-token',child_psp=0x200,int21_vector=0x12345678,
            source_ranges=native['source-ranges'],arm_generation=base,base_generation=base,
            source_sha256=debug.metadata['source_sha256'],version=debug.version['id'],predecessor=None))
    for mutation in ('missing_arm','wrong_arm','missing_predecessor','wrong_predecessor'):
        from copy import deepcopy
        bad=deepcopy(doc)
        if mutation=='missing_arm': bad['binding'].pop('arm_generation')
        elif mutation=='wrong_arm': bad['binding']['arm_generation']='missing-generation'
        elif mutation=='missing_predecessor': bad['binding']['predecessor']={'artifact':'missing','sha256':'0'*64}
        else:
            bad['binding']['predecessor']={'artifact':generation,'sha256':'0'*64}
        invalid=debug._artifact('bad-v2.json',PROVENANCE_KIND,json.dumps(bad).encode(),{})
        with pytest.raises(ValueError):
            store.apply(policy,generation,dict(artifact=invalid['artifact'],sha256=invalid['sha256']))
        assert store.status(policy)['reservations']==0 and not list(dest.iterdir())
    artifact=debug._artifact('save-v2.json',PROVENANCE_KIND,json.dumps(doc).encode(),{})
    ref=dict(artifact=artifact['artifact'],sha256=artifact['sha256'])
    assert store.apply(policy,generation,ref)['outcome']=='kept'
    assert store.apply(policy,generation,ref)['outcome']=='already-kept'
    assert (dest/'00000001.SAV').read_bytes()==b'abc'


@pytest.mark.parametrize('predecessor_kind',['missing','wrong_kind'])
def test_v2_existing_preimage_requires_valid_stored_predecessor(session,tmp_path,predecessor_kind):
    from test_dos_save_operations import event,packet
    debug,store,policy,base,dest=setup(session,tmp_path)
    ws=WorkspaceStore(debug);arm=ws.create_file(base,'SAVE.DAT',b'old')['artifact']
    generation=ws.write_file(arm,'SAVE.DAT',b'new',expected_sha256=hashlib.sha256(b'old').hexdigest())['artifact']
    f='D:\\SAVE.DAT';events=[event(0x3c,(0,3),(0,0),path=f,ax=5),
        event(0x40,(0,0),(3,3),requested=3,accepted=3,ax=3),
        event(0x3e,(3,3),(3,3)),event(0x0d,(3,3),(3,3))]
    native=packet(events,b'new',b'new',initial=b'old');native['token']='observer-token'
    reference=dict(artifact='missing',sha256='0'*64)
    if predecessor_kind=='wrong_kind':
        other=debug._artifact('wrong.json','unrelated',b'{}',{})
        reference=dict(artifact=other['artifact'],sha256=other['sha256'])
    doc=dict(format='fdisbull-dos-save-operations-1',path='SAVE.DAT',source_sha256=debug.metadata['source_sha256'],
        version=debug.version['id'],base_generation=base,generation=generation,
        payload_sha256=hashlib.sha256(b'new').hexdigest(),size=3,observer_token='observer-token',native=native,
        binding=dict(mode='save',initial_exists=True,initial_payload_hex=b'old'.hex(),temporary_path=None,
        path='SAVE.DAT',observer_token='observer-token',child_psp=0x200,int21_vector=0x12345678,
        source_ranges=native['source-ranges'],arm_generation=arm,base_generation=base,
        source_sha256=debug.metadata['source_sha256'],version=debug.version['id'],predecessor=reference))
    proof_ref=debug._artifact('save-v2.json',PROVENANCE_KIND,json.dumps(doc).encode(),{})
    with pytest.raises(ValueError): store.apply(policy,generation,dict(artifact=proof_ref['artifact'],sha256=proof_ref['sha256']))
    assert store.status(policy)['reservations']==0 and not list(dest.iterdir())


def test_directory_handoff_closes_new_fd_when_previous_close_fails(tmp_path, monkeypatch):
    from fdisbull import dos_keep_policy
    real_open, real_close = os.open, os.close
    opened, closed = [], []
    failure = OSError('previous directory close failed')

    def track_open(*args, **kwargs):
        fd = real_open(*args, **kwargs)
        opened.append(fd)
        return fd

    def close(fd):
        closed.append(fd)
        real_close(fd)
        if len(closed) == 1:
            raise failure

    with monkeypatch.context() as patch:
        patch.setattr(os, 'open', track_open)
        patch.setattr(os, 'close', close)
        with pytest.raises(OSError) as caught:
            dos_keep_policy._directory(tmp_path)
    assert caught.value is failure
    assert len(opened) == 2 and closed == opened


@pytest.mark.parametrize('fault', ['read', 'changed-bytes', 'close-only'])
def test_kept_readback_preserves_first_failure(session, tmp_path, monkeypatch, fault):
    debug, store, policy, base, dest = setup(session, tmp_path)
    gen, ref = proof(debug, base, b'bytes')
    store.apply(policy, gen, ref)
    if fault == 'changed-bytes':
        (dest / '00000001.SAV').write_bytes(b'wrong')
    real_open, real_read, real_close = os.open, os.read, os.close
    descriptors, closed = {}, []
    failure = OSError('read failed')

    def track_open(path, flags, *args, **kwargs):
        fd = real_open(path, flags, *args, **kwargs)
        if path == '00000001.SAV':
            descriptors.update({fd: 'close-file', kwargs['dir_fd']: 'close-directory'})
        return fd

    def read(fd, length):
        if descriptors.get(fd) == 'close-file' and fault == 'read':
            raise failure
        return real_read(fd, length)

    def close(fd):
        real_close(fd)
        if fd in descriptors:
            closed.append(descriptors[fd])
            raise OSError(descriptors[fd])

    with monkeypatch.context() as patch:
        patch.setattr(os, 'open', track_open)
        patch.setattr(os, 'read', read)
        patch.setattr(os, 'close', close)
        with pytest.raises(ValueError if fault == 'changed-bytes' else OSError) as caught:
            store.apply(policy, gen, ref)
    assert closed == ['close-file', 'close-directory']
    if fault == 'read':
        assert caught.value is failure
    elif fault == 'changed-bytes':
        assert 'Kept output bytes differ' in str(caught.value)
    else:
        assert str(caught.value) == 'close-file'
    secondary = closed[1:] if fault == 'close-only' else closed
    assert caught.value.cleanup_errors == [
        dict(operation=op, type='OSError', message=op) for op in secondary]
    assert store.status(policy)['completed'] == 1


def test_durable_export_close_failure_stays_pending_after_reopen(session, tmp_path, monkeypatch):
    from fdisbull.project import Project
    from test_qemu_dos_history import Harness
    debug, store, policy, base, dest = setup(session, tmp_path)
    payload = b'published'
    gen, ref = proof(debug, base, payload)
    target = dest / '00000001.SAV'
    real_link, real_close = os.link, os.close
    links, faults = [], []

    def link(src, dst, **kwargs):
        if dst == target.name:
            links.append(dst)
        return real_link(src, dst, **kwargs)

    def close(fd):
        staged = links and os.path.samestat(os.fstat(fd), target.stat())
        real_close(fd)
        if staged:
            faults.append(fd)
            raise OSError('save descriptor close failed')

    monkeypatch.setattr(os, 'link', link)
    with monkeypatch.context() as patch:
        patch.setattr(os, 'close', close)
        with pytest.raises(OSError, match='save descriptor close failed') as caught:
            store.apply(policy, gen, ref)
    result = caught.value.result
    assert len(faults) == 1 and result['outcome'] == 'needs-reconciliation'
    export = result['export']
    assert export['durable'] is True and export['receipt_persisted'] is True
    assert export['publication'] == 'uncertain; do not replay'
    assert export['destination'] == str(target) and export['generation'] == gen
    assert export['sha256'] == hashlib.sha256(payload).hexdigest()
    assert export['cleanup_errors'] == [dict(operation='close-file', type='OSError',
                                             message='save descriptor close failed')]
    with Project(debug.project.path) as reopened:
        fresh = KeepPolicyStore(Harness(reopened, run_id='after-close-failure'))
        _, receipt = fresh._read(export['artifact'], 'workspace-export-receipt')
        assert receipt['durable'] and receipt['sha256'] == export['sha256']
        status = fresh.status(policy)
        assert status['pending'] == status['reservations'] == 1 and status['completed'] == 0
        assert fresh.apply(policy, gen, ref) == dict(outcome='needs-reconciliation',
                                                    policy=policy, reservation=result['reservation'])
        assert fresh.status(policy) == status
    assert links == [target.name] and list(dest.iterdir()) == [target]
    assert target.read_bytes() == payload


@pytest.mark.parametrize('fault', ['missing-export', 'bad-export', 'duplicate-completion',
                                   'duplicate-reservation', 'unknown-action', 'stale-sequence'])
def test_reopened_journal_requires_matching_reservation_completion_and_receipt(session, tmp_path, fault):
    from fdisbull.dos_keep_policy import EVENT_KIND
    debug, store, policy, base, dest = setup(session, tmp_path)
    generation, ref = proof(debug, base, b'committed')
    kept = store.apply(policy, generation, ref)
    reserve, complete = store.status(policy)['events']
    before = (dest / '00000001.SAV').stat()
    identifier = kept['export']['artifact']
    with debug.project.transaction(True):
        if fault == 'missing-export':
            store.db.execute('DELETE FROM debug_artifacts WHERE id=?', (identifier,))
        elif fault == 'bad-export':
            dishonest = dict(kept['export'], generation='other')
            dishonest.pop('artifact')
            raw = json.dumps(dishonest, sort_keys=True, separators=(',', ':')).encode()
            store.db.execute('UPDATE debug_artifacts SET data=?,sha256=? WHERE id=?',
                             (raw, hashlib.sha256(raw).hexdigest(), identifier))
        else:
            event = {'duplicate-completion': complete, 'duplicate-reservation': reserve,
                     'unknown-action': dict(complete, action='unrecognized'),
                     'stale-sequence': dict(reserve, sequence=4, filename='00000004.SAV')}[fault]
            store._put(EVENT_KIND, event)
    from fdisbull.project import Project
    from test_qemu_dos_history import Harness
    with Project(debug.project.path) as reopened:
        fresh = KeepPolicyStore(Harness(reopened, run_id='check-damaged-journal'))
        with pytest.raises(ValueError, match='keep (journal|artifact|export)'):
            fresh.status(policy)
        with pytest.raises(ValueError, match='keep (journal|artifact|export)'):
            fresh.apply(policy, generation, ref)
    target, = dest.iterdir()
    assert target.name == '00000001.SAV' and target.read_bytes() == b'committed'
    after = target.stat()
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)
