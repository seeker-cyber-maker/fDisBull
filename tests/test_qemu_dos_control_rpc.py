"""Public local calls on the DOS process peer, including mixed control APIs."""
import time
from types import SimpleNamespace

import pytest

from fdisbull.dosbox_rpc import DebuggerError
from test_qemu_dos_async_resume import owned, dispatches
from test_qemu_execution_rpc import wait
from test_qemu_pending_event_dos import pending_dos


def query(session):
    return session.call('session.status', {'session_id': session.session_id})


def test_status_keeps_verified_entry_then_last_step_while_running(owned, monkeypatch):
    s,p = owned.session,owned.peer
    s._process['entry'] = dict(cs=p.cs, ip=p.ip)
    s._dos_guest_command = 'AP.COM'
    first = query(s)
    assert first['last_stop'] == dict(kind='startup', address=dict(
        space='segmented', segment='0x2000', offset='0x00000100'))
    assert first['target']['command'] == 'AP.COM'
    assert first['state'] == first['machine_state'] == 'stopped'
    assert [row[0] for row in p.commands] == ['query-status']
    assert not p.requests and not p.reads
    def step(command, timeout_ms, **kwargs):
        assert command == 's'
        p.ip += 1
        return b'T05thread:01;', False
    monkeypatch.setattr(p, 'execute', step)
    entered = s.call('execution.step', {'mode':'into'})
    point = s.breakpoint(0x20114)['breakpoint_id']
    stopped = query(s)
    assert stopped['last_stop'] == entered['stop_reason']
    assert stopped['state_revision'] > entered['state_revision']
    stopped['last_stop']['kind'] = 'edited'
    s.delete_breakpoint(point)
    start = s.call('execution.continue')
    running = query(s)
    assert running['state'] == running['machine_state'] == 'running'
    assert running['last_stop'] == entered['stop_reason']
    pause = s.call('execution.pause')
    assert query(s)['last_stop'] == wait(s,pause)['stop_reason'] == wait(s,start)['stop_reason']
    assert dispatches(p) == ['cont','stop']


@pytest.mark.parametrize('category', [0, 3])
@pytest.mark.parametrize('through_rpc', [True, False])
def test_selected_return_seen_by_status_preserves_machine_and_wait(owned, category, through_rpc):
    s,p = owned.session,owned.peer
    if through_rpc:
        start = s.call('execution.continue')
    else:
        s.resume()
    owned.finish(category=category)
    reply = query(s)
    assert reply['state'] == 'exited'
    assert reply['machine_state'] == s.status()['state'] == 'stopped'
    assert reply['last_stop']['kind'] == ('guest_tsr' if category else 'guest_exit')
    assert reply['last_stop']['guest_exit']['code'] == 37
    assert reply['process']['state'] == ('resident' if category else 'exited')
    if through_rpc:
        assert wait(s,start)['stop_reason'] == reply['last_stop']
    reply['last_stop'].clear()
    assert query(s)['last_stop']['guest_exit']['code'] == 37
    assert dispatches(p) == ['cont'] and owned.serial.reads == 1
    assert len(list(s.project.db.execute("SELECT 1 FROM debug_events WHERE operation='dos-process-return'"))) == 1


def test_restore_or_other_lifetime_cannot_repeat_an_earlier_reason(owned):
    s = owned.session
    start = s.call('execution.continue')
    s.call('execution.pause')
    assert query(s)['last_stop'] == wait(s,start)['stop_reason']
    s._checkpoint_epoch = 2
    assert query(s).get('last_stop') is None
    s._runtime_epoch = s._process['capture_epoch'] = 'other'
    assert query(s).get('last_stop') is None


@pytest.mark.parametrize('method', ['session.status', 'memory.read','state.get_registers',
                                    'breakpoints.create','breakpoints.delete'])
def test_local_dispatch_rejects_wrong_session_and_expired_deadline_before_io(owned,method):
    s,p=owned.session,owned.peer
    with pytest.raises(ValueError,match='session'):
        s.call(method,{'session_id':'foreign'})
    s._rpc_deadline=time.monotonic()-1
    with pytest.raises(TimeoutError):
        s.call(method,{})
    assert not (p.commands or p.reads or p.requests)


def test_foreign_process_during_query_is_not_adopted(owned):
    s,p=owned.session,owned.peer
    def change():
        s.vm.process = SimpleNamespace(poll=lambda: None)
    p.on_query=change
    with pytest.raises(DebuggerError):
        query(s)
    assert len(p.commands)==1 and not p.requests and not p.reads


def test_status_copies_live_capabilities_and_metadata(owned):
    s = owned.session
    s.capabilities['probe'] = {'ok': True}
    response = query(s)
    response['mapping']['source_sha256'] = 'replaced'
    response['capabilities']['probe']['ok'] = False
    assert s.metadata['source_sha256'] == s.project.meta['source_sha256']
    assert s.capabilities['probe']['ok'] is True


def test_status_detects_foreign_machine_before_reading_its_revision(owned):
    s = owned.session
    s.call('execution.continue')
    s.vm = foreign = SimpleNamespace(operation_deadline=123)
    with pytest.raises(DebuggerError, match='original VM'):
        s.call('session.status')
    assert vars(foreign) == {'operation_deadline':123}
    assert len(owned.closed) == 1 and s._dos_async_pending is None


@pytest.mark.parametrize('method', ['memory.read','state.get_registers'])
def test_replacing_gdb_during_query_never_reads_replacement(owned, method):
    p,vm,s = owned.peer,owned.vm,owned.session
    foreign = SimpleNamespace(socket=object(),operation_deadline=123,
                              registers=lambda: pytest.fail('read from replacement'))
    vm.debugger = lambda: vm.gdb
    p.on_query = lambda: setattr(vm,'gdb',foreign)
    params = {} if method.startswith('state') else dict(address=dict(space='linear',offset='0x00020100'),length=1)
    with pytest.raises(DebuggerError):
        s.call(method,params)
    assert len(p.commands) == 1 and foreign.operation_deadline == 123
    assert not p.reads


@pytest.mark.parametrize('running,status', [(None,'paused'),(0,'paused'),(False,'running')])
def test_registers_need_verified_stop_before_gdb(owned,monkeypatch,running,status):
    p,s = owned.peer,owned.session
    monkeypatch.setattr(p,'call',lambda *a,**kw: dict(running=running,status=status))
    monkeypatch.setattr(p,'registers',lambda: pytest.fail('inspected unverified vCPU'))
    with pytest.raises(DebuggerError):
        s.call('state.get_registers')


def test_rpc_status_preserves_verified_layered_direct_return(pending_dos):
    o=pending_dos
    s=o.session
    s.resume()
    s._layer_active=['authored-layer']
    o.finish()
    status = s.call('session.status')
    assert status['state']=='exited' and status['machine_state']=='closed'
    assert status['last_stop']['kind']=='guest_exit'
    assert o.process.terminates==o.process.waits==1 and not o.wire.cuts


def test_registers_refuse_replaced_monitor_before_second_transport(owned, monkeypatch):
    p, vm = owned.peer, owned.vm
    original = p.registers
    def replace():
        vm.qmp = SimpleNamespace(socket=object(), operation_deadline=123,
                                 call=lambda *a, **k: pytest.fail('foreign QMP'))
        return original()
    monkeypatch.setattr(p,'registers',replace)
    with pytest.raises(DebuggerError):
        owned.session.call('state.get_registers')
    assert [cmd[0] for cmd in p.commands] == ['query-status']
    assert vm.qmp.operation_deadline == 123


def test_failed_stopped_admission_restores_every_deadline(owned):
    p, vm, s = owned.peer, owned.vm, owned.session
    deadline = time.monotonic()+10
    s._rpc_deadline = deadline
    s._deadline = deadline+1
    vm.operation_deadline = deadline+2
    p.operation_deadline = deadline+3
    p.running = True
    with pytest.raises(ValueError, match='Pause'):
        s.call('state.get_registers')
    assert p.commands[-1][2] == deadline
    assert (s._rpc_deadline,s._deadline,vm.operation_deadline,p.operation_deadline) == (
        deadline,deadline+1,deadline+2,deadline+3)
    assert s._dos_control_reader is None


def test_list_refuses_another_session_before_io(owned):
    with pytest.raises(ValueError,match='another session'):
        owned.session.call('breakpoints.list',{'session_id':'stale'})
    assert not owned.peer.commands
