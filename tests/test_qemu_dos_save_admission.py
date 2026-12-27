"""Host admission and immutable predecessor checks; packets are synthetic."""
from copy import deepcopy
import pytest
from fdisbull import qemu_dos_provenance as witness
from fdisbull.dos_file_layers import WorkspaceStore
from test_qemu_workspace import session
from test_qemu_dos_provenance import configured,document
from test_dos_save_operations import create


def configured_save(session,tmp_path):
    debug=configured(session,tmp_path);old=debug.vm.qmp
    vectors=bytearray(debug._vectors_before);vectors[0x84:0x88]=(0x12345678).to_bytes(4,'little')
    debug._vectors_before=bytes(vectors)
    debug.vm.qmp_commands|={witness.ARM_SAVE}
    class Qmp:
        info=old.info
        arms=[]
        def call(self,command,args=None):
            if command==witness.ARM_SAVE:
                self.arms.append(deepcopy(args));self.info=create()
                initial=bytes.fromhex(args['initial-payload-hex']);exists=args['initial-exists']
                self.info.update(phase='armed',events=[],token=args['token'],**{
                    'child-psp':args['child-psp'],'int21-vector':args['int21-vector'],
                    'source-ranges':args['source-ranges'],'dos-path':args['dos-path'],
                    'temporary-path':args['temporary-path'],'initial-exists':exists,
                    'initial-payload-hex':initial.hex(),'event-count':0,'write-count':0,
                    'bytes-written':0,'payload-hex':'','current-path':args['dos-path'] if exists else '',
                    'file-exists':exists,'final-exists':exists,'temporary-exists':False,
                    'file-offset':0,'final-size':len(initial),'file-open':False,
                    'create-seen':False,'close-seen':False,'flush-seen':False})
            elif command==witness.DISARM:self.info['active']=False
            return deepcopy(self.info)
    debug.vm.qmp=Qmp()
    return debug


def stage(debug,path='SAVE.DAT',data=b'data',authored=True):
    store=WorkspaceStore(debug);generation=debug._dos_workspace['generation']['artifact']
    if authored:ref=store.create_file(generation,path,data)
    else:
        entries=store.load(generation)['entries']+[dict(path=path,dos_path=path,type='file',data=data,
                    attributes=0x20,dos_date=0x21,dos_time=0)]
        ref=store.seal(entries,parent=generation)
    debug._dos_workspace['generation']=ref
    return ref


def prior_proof(debug,generation,data=b'data'):
    doc=document(data);doc.update(version=debug.version['id'],source_sha256=debug.metadata['source_sha256'],
        base_generation=debug._dos_workspace['base_generation']['artifact'],generation=generation)
    ref=debug._artifact('synthetic-prior.json',witness.KIND,witness._json(doc),{})
    return dict(artifact=ref['artifact'],sha256=ref['sha256'])


def test_save_mode_arms_distinct_native_command_and_binds_preimage(session,tmp_path):
    debug=configured_save(session,tmp_path);created=stage(debug)
    result=debug.workspace_provenance_start('SAVE.DAT',mode='save',temporary_path='TEMP.DAT')
    binding=result['binding'];assert binding['initial_exists'] and binding['initial_payload_hex']==b'data'.hex()
    assert binding['arm_generation']==created['artifact'] and binding['temporary_path']=='TEMP.DAT'
    assert debug.vm.qmp.arms[0]['temporary-path']=='D:\\TEMP.DAT'
    saved=witness.capture_checkpoint(debug);witness.validate_checkpoint(debug,saved)
    saved['binding']['initial_payload_hex']='00'
    with pytest.raises(ValueError):witness.validate_checkpoint(debug,saved)


def test_save_mode_requires_extension_without_native_effect(session,tmp_path):
    debug=configured_save(session,tmp_path);debug.vm.qmp_commands.remove(witness.ARM_SAVE)
    with pytest.raises(ValueError,match='N23'):debug.workspace_provenance_start('SAVE.DAT',mode='save')
    assert not debug.vm.qmp.arms and not debug.closed


def test_unproven_existing_save_requires_exact_stored_predecessor(session,tmp_path):
    debug=configured_save(session,tmp_path);ref=stage(debug,authored=False)
    with pytest.raises(ValueError,match='predecessor'):
        debug.workspace_provenance_start('SAVE.DAT',mode='save')
    proof=prior_proof(debug,ref['artifact'])
    result=debug.workspace_provenance_start('SAVE.DAT',mode='save',predecessor=proof)
    assert result['binding']['predecessor']==proof
    witness._verify_arm_preimage(debug,result['binding'])


@pytest.mark.parametrize('bad',['hash','bytes'])
def test_predecessor_mismatch_cannot_admit_existing_save(session,tmp_path,bad):
    debug=configured_save(session,tmp_path);ref=stage(debug,authored=False)
    proof=prior_proof(debug,ref['artifact'],data=b'wrong' if bad=='bytes' else b'data')
    if bad=='hash':proof['sha256']='0'*64
    with pytest.raises(ValueError):debug.workspace_provenance_start('SAVE.DAT',mode='save',predecessor=proof)
    assert not debug.vm.qmp.arms


@pytest.mark.parametrize('options',[{'path':'DATA.TXT'},
    {'path':'SAVE.DAT','temporary_path':'DATA.TXT'},
    {'path':'SAVE.DAT','temporary_path':'SAVE.DAT'},
    {'path':'SAVE.DAT','temporary_path':'TEMP.DAT'}])
def test_protected_or_existing_temporary_paths_refuse_before_arm(session,tmp_path,options):
    debug=configured_save(session,tmp_path);stage(debug,path='TEMP.DAT')
    with pytest.raises(ValueError):debug.workspace_provenance_start(mode='save',**options)
    assert not debug.vm.qmp.arms


def test_save_predecessor_cannot_admit_missing_file(session,tmp_path):
    debug=configured_save(session,tmp_path)
    with pytest.raises(ValueError,match='no current file'):
        debug.workspace_provenance_start('SAVE.DAT',mode='save',predecessor={'artifact':'none','sha256':'0'*64})
    assert not debug.vm.qmp.arms


def _replacement(debug, arm, generation, predecessor, *, rename=False):
    """Synthetic v2 replacement with a real persisted predecessor and generation."""
    from hashlib import sha256
    from fdisbull.dos_save_operations import FORMAT
    from test_dos_save_operations import event, packet

    final, temp = 'D:\\SAVE.DAT', 'D:\\TEMP.TMP'
    events = [event(0x5b if rename else 0x3c, (0, 3), (0, 0), path=temp if rename else final, ax=5),
              event(0x40, (0, 0), (3, 3), requested=3, accepted=3, ax=3),
              event(0x3e, (3, 3), (3, 3))]
    if rename:
        events += [event(0x41, (3, 3), (3, 3), path=final),
                   event(0x56, (3, 3), (3, 3), path=temp, destination=final)]
    events.append(event(0x0d, (3, 3), (3, 3)))
    data = b'new' if rename else b'old'
    native = packet(events, data, data, initial=b'old', temp=temp if rename else '')
    shared = dict(path='SAVE.DAT', source_sha256=debug.metadata['source_sha256'],
                  version=debug.version['id'], base_generation=debug._dos_workspace['base_generation']['artifact'],
                  observer_token=native['token'])
    binding = dict(**shared, mode='save', initial_exists=True, initial_payload_hex=b'old'.hex(),
                   temporary_path='TEMP.TMP' if rename else None, child_psp=native['child-psp'],
                   int21_vector=native['int21-vector'], source_ranges=native['source-ranges'],
                   arm_generation=arm, predecessor=predecessor)
    doc = dict(**shared, format=FORMAT, generation=generation, native=native, binding=binding,
               payload_sha256=sha256(data).hexdigest(), size=len(data))
    witness.validate_proof_document(doc)
    item = debug._artifact('replacement.json', witness.KIND, witness._json(doc), {})
    return dict(artifact=item['artifact'], sha256=item['sha256'])


def test_stored_rename_requires_absent_temporary_file_before_publication(session, tmp_path):
    from hashlib import sha256
    from fdisbull.dos_keep_policy import KeepPolicyStore
    debug = configured_save(session, tmp_path)
    arm = stage(debug, data=b'old')['artifact']
    store = WorkspaceStore(debug)
    good = store.write_file(arm, 'SAVE.DAT', b'new', expected_sha256=sha256(b'old').hexdigest())['artifact']
    bad = store.create_file(good, 'TEMP.TMP', b'stray')['artifact']
    prior = prior_proof(debug, arm, b'old')
    accepted = _replacement(debug, arm, good, prior, rename=True)
    rejected = _replacement(debug, arm, bad, prior, rename=True)
    destination = tmp_path / 'kept'
    destination.mkdir()
    policy = KeepPolicyStore(debug)
    base = debug._dos_workspace['base_generation']['artifact']
    key = policy.create('SAVE.DAT', destination, 'owner-token', base)['artifact']
    assert witness._stored_proof(debug, accepted)[1] == b'new'
    with pytest.raises(ValueError, match='Temporary save still exists'):
        debug.workspace_keep('SAVE.DAT', tmp_path / 'explicit.bin', generation=bad, provenance=rejected)
    with pytest.raises(ValueError, match='Temporary save still exists'):
        policy.apply(key, bad, rejected)
    debug._dos_workspace['generation'] = {'artifact': bad}
    with pytest.raises(ValueError, match='Temporary save still exists'):
        debug.workspace_provenance_start('SAVE.DAT', mode='save', predecessor=rejected)
    assert not debug.vm.qmp.arms and policy.status(key)['reservations'] == 0
    assert not list(destination.iterdir()) and not (tmp_path / 'explicit.bin').exists()
    assert policy.apply(key, good, accepted)['outcome'] == 'kept'
    assert (destination / '00000001.SAV').read_bytes() == b'new'


def test_reserve_room_for_new_save_before_creating_a_policy_or_arming(session, tmp_path):
    from fdisbull.dos_keep_policy import CONFIG_KIND
    debug = configured_save(session, tmp_path)
    generation = stage(debug, data=b'old')['artifact']
    refs = [prior_proof(debug, generation, b'old')]
    for _ in range(31):
        refs.append(_replacement(debug, generation, generation, refs[-1]))
    # Thirty-two records are readable. Adding a successor would make it unreadable.
    assert witness._stored_proof(debug, refs[-1])[1] == b'old'
    overlong = _replacement(debug, generation, generation, refs[-1])
    with pytest.raises(ValueError, match='predecessor'):
        witness._stored_proof(debug, overlong)
    destination = tmp_path / 'kept'
    destination.mkdir()
    with pytest.raises(ValueError, match='predecessor'):
        debug.workspace_keep_policy('SAVE.DAT', destination, mode='save', predecessor=refs[-1])
    assert not debug.vm.qmp.arms and not list(destination.iterdir())
    assert not debug.project.db.execute(
        'SELECT id FROM debug_artifacts WHERE kind=?', (CONFIG_KIND,)).fetchall()
    result = debug.workspace_provenance_start('SAVE.DAT', mode='save', predecessor=refs[-2])
    assert result['binding']['predecessor'] == refs[-2] and len(debug.vm.qmp.arms) == 1
    checkpoint = witness.capture_checkpoint(debug)
    witness.validate_checkpoint(debug, checkpoint)
    # A legacy observer could start with 32 predecessors, then create
    # an unreadable 33rd proof. Reject this record before native restore.
    legacy = deepcopy(checkpoint)
    legacy['binding']['predecessor'] = refs[-1]
    with pytest.raises(ValueError, match='predecessor'):
        witness.validate_checkpoint(debug, legacy)
    assert len(debug.vm.qmp.arms) == 1 and witness.capture_checkpoint(debug) == checkpoint
