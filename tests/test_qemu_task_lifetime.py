"""Task authority across precommit reads, refused rebinds and fresh VM restore."""
from copy import deepcopy

import pytest

from fdisbull.dosbox_rpc import DebuggerError
from fdisbull.qemu_dos_tasks import COMMAND, require_task, restore_task_checkpoint
from fdisbull.qemu_dos_task_views import private_reader, selected_view, verify_task_views
from fdisbull.qemu_layers import QemuLayerSessionMixin
from test_qemu_task_commit_hook import Session


class MemorySession(Session, QemuLayerSessionMixin):
    pass


@pytest.fixture
def session():
    s = MemorySession()
    s._runtime_epoch = 'run:process:1'
    s._process = dict(state='active', capture_epoch=s._runtime_epoch)
    s._nonce = bytes.fromhex(s.a['process_nonce'])
    return s


@pytest.mark.parametrize('change', ['exited', 'resident', 'closed', 'stale-epoch', 'new-nonce'])
def test_stale_task_records_cannot_authorize_reads_or_registration(session, change):
    s = session
    if change in ('exited', 'resident'):
        s._runtime_epoch = 'run:process:2'
        s._process.update(state=change, capture_epoch=s._runtime_epoch, termination={'code': 42})
    elif change == 'closed':
        s._process['machine_closed'] = True
    elif change == 'stale-epoch':
        s._runtime_epoch = 'run:process:2'
    else:
        s._nonce = bytes(16)
    before = list(s.vm.qmp.calls)
    for call in (s.dos_task_observe, lambda: s.dos_task_memory(0x1000),
                 lambda: s.dos_task_layers(task=s.a['task_id']),
                 lambda: s.dos_task_register(cookie=3, incarnation=1)):
        with pytest.raises(ValueError, match='active DOS child|helper lifetime'):
            call()
    assert s.vm.qmp.calls == before


@pytest.mark.parametrize('address,uuid', [(0x6000, '11'*16), (0x5000, 'ff'*16)])
def test_foreign_monitor_refused_without_poisoning_the_frontier(session, address, uuid):
    before = deepcopy(session.vm._dos_task_frontier)
    with pytest.raises(ValueError, match='different monitor'):
        session.dos_task_bind(anchor_address=address, expected_monitor=uuid)
    assert session.vm._dos_task_frontier == before
    assert session.dos_task_observe()['task_id'] == session.a['task_id']


def test_private_read_requires_committed_sequence_even_with_identical_key(session):
    peer = session.vm.qmp
    peer.publish(session.a)
    peer.calls.clear()
    with pytest.raises(ValueError, match='not committed'):
        session.dos_task_memory(0x1000, length=1)
    assert not any(name == 'x-fdisbull-task-layer-read' for name, _ in peer.calls)
    peer.commit()
    assert session.dos_task_memory(0x1000, length=1)['hex'] == '00'


def test_private_read_accepts_registered_inactive_view_and_rejects_retired(session):
    peer = session.vm.qmp
    peer.responses['x-fdisbull-task-layer-read'] = {'generation':0, 'active':False, 'data-hex':'ab'}
    b = session.b['task_id']
    assert session.dos_task_memory(0x1000, length=1, task=b)['hex'] == 'ab'
    assert session.dos_task_retire(b)['retired']
    with pytest.raises(ValueError, match='Retired'):
        session.dos_task_memory(0x1000, length=1, task=b)


@pytest.mark.parametrize('fault', ['changed-after-read', 'inactive-chunk'])
def test_multichunk_read_rejects_selection_drift(session, fault):
    peer = session.vm.qmp
    call = peer.call
    def read(method, arguments=None):
        value = call(method, arguments)
        if method == 'x-fdisbull-task-layer-read' and arguments['address'] == 0x2000:
            if fault == 'changed-after-read':
                peer.publish(session.b)
                peer.commit()
            else:
                value['active'] = False
        return value
    peer.call = read
    with pytest.raises(DebuggerError, match='selection changed'):
        session.dos_task_memory(0x1000, length=4097)


def test_inactive_page_cannot_supply_selected_source_provenance(session):
    session.vm.qmp.responses['x-fdisbull-task-layer-read'] = {
        'generation': 0, 'data-hex':'00', 'active':False}
    with pytest.raises(DebuggerError, match='selection'):
        private_reader(session.vm, session.a, 0)(0x1000, 1)


@pytest.mark.parametrize('lookup', [selected_view, require_task])
def test_task_switch_between_anchor_and_view_lookup_is_refused(session, lookup):
    peer = session.vm.qmp
    call = peer.call
    def observe(method, arguments=None):
        if method == 'x-fdisbull-task-layer-observe':
            peer.publish(session.b)
            peer.commit()
        return call(method, arguments)
    peer.call = observe
    with pytest.raises(DebuggerError, match='changed'):
        lookup(session)


def test_fresh_private_monitor_epoch_must_match_context(session):
    session._dos_task_monitor['native_epoch'] = 2
    session.vm.qmp.after_status = lambda raw: raw.update(epoch=2)
    with pytest.raises(DebuggerError, match='architectural task owner'):
        session.dos_task_observe()
    assert session.closed


@pytest.mark.parametrize('fault', ['sequence', 'lifetime', 'native-epoch', 'wrong-binding', None])
def test_cold_restore_requires_one_anchor_and_private_selection(session, fault):
    vm, peer = session.vm, session.vm.qmp
    saved = peer.call(COMMAND, {'anchor-address':0x5000})
    fresh = dict(saved, epoch=2, **{'context-generation':3})
    call = peer.call
    def restored(method, arguments=None):
        if method == COMMAND:
            return deepcopy(fresh)
        return call(method, arguments)
    peer.call = restored
    if fault == 'wrong-binding':
        with pytest.raises(DebuggerError, match='bound lifetime'):
            restore_task_checkpoint(vm, saved, session.b)
        return
    restore_task_checkpoint(vm, saved, session.a)
    if fault == 'sequence':
        peer.committed += 2
    if fault == 'lifetime':
        peer.selected = (session.b['monitor_uuid'], session.b['cookie'], session.b['incarnation'])
    arguments = dict(uuid=session.a['monitor_uuid'], cookie=1, incarnation=1)
    previous = peer.call('x-fdisbull-task-layer-observe', arguments)
    peer.after_status = lambda raw: raw.update(epoch=3 if fault == 'native-epoch' else 2, generation=2)
    # Even exact VMState/sidecar agreement cannot substitute for agreement
    # between the restored private view and the fresh architectural anchor.
    views = dict(views=[dict(binding=session.a, native=previous)])
    if fault is None:
        assert verify_task_views(vm, views)[0]['selected']
    else:
        with pytest.raises(DebuggerError, match='restored monitor anchor'):
            verify_task_views(vm, views)
