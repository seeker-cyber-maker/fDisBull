"""No QEMU needed. Real local DOS control dispatch over an authored peer."""
from copy import deepcopy
import struct
import time

import pytest

from fdisbull.debug_errors import DebuggerError
from fdisbull.qemu_dos_process import observe_mcbs
from test_qemu_dos_async_resume import owned, dispatches
from test_qemu_execution_rpc import wait
from test_qemu_pending_event_dos import pending_dos


@pytest.fixture
def client(owned, monkeypatch):
    s, p = owned.session, owned.peer
    p.ram[0x1fff0:0x1fff5] = struct.pack('<BHH', ord('Z'), 0x2000, 0x1000)
    p.ram[0x20000:0x20002] = b'\xcd\x20'
    p.ram[0x20016:0x20018] = struct.pack('<H', 0x1800)
    p.ram[0x10000:0x10005] = struct.pack('<BHH', ord('M'), 0, 0xffe)
    s._process['allocation'] = observe_mcbs(s._read, 0x1000)[1]
    owned.issued, owned.reads = [], []
    owned.reply = None
    owned.on_issue = owned.on_read = None
    owned.handle = object()

    def begin(deadline):
        assert not p.running and time.monotonic() < deadline
        owned.issued.append(deadline)
        p.running, p.runstate = True, 'running'
        if owned.on_issue:
            owned.on_issue()
        return owned.handle

    def poll(handle, deadline):
        assert not p.running and handle is owned.handle and time.monotonic() < deadline
        owned.reads.append(deadline)
        if owned.on_read:
            owned.on_read()
        return owned.reply

    monkeypatch.setattr(p, 'begin_continue', begin, raising=False)
    monkeypatch.setattr(p, 'poll_continue', poll, raising=False)

    def arm(kind='execution', *, once=False):
        address = (dict(space='segmented', segment='0x2000', offset='0x00000101') if kind == 'execution'
                   else dict(space='linear', offset='0x00020104'))
        return s.call('breakpoints.create', dict(address=address, kind=kind, once=once))['breakpoint_id']

    def stop(reply=b'T05thread:p01.01;', *, ip=0x101, status='debug'):
        p.running, p.runstate, p.ip = False, status, ip
        owned.reply = reply

    owned.arm, owned.stop = arm, stop
    return owned


def test_client_trap_defers_pending_events_until_the_next_status(pending_dos, client):
    s = pending_dos.session
    point = client.arm()
    start = s.call('execution.continue')
    client.stop()
    reply = wait(s, start)
    assert reply['stop_reason']['breakpoint_id'] == point
    assert not pending_dos.wire.cuts and not pending_dos.process.terminates
    assert s.call('session.status')['last_stop'] == reply['stop_reason']
    assert len(pending_dos.wire.cuts) == 1
    assert reply == wait(s, start) and len(pending_dos.wire.cuts) == 1


@pytest.mark.parametrize('where', ['dispatch', 'receipt', 'between'])
def test_bound_vm_never_retires_a_replacement_stream(pending_dos, client, where):
    from test_qemu_observation_cleanup import Resource
    s = pending_dos.session
    client.arm()
    other = Resource('unrelated')
    def replace():
        client.peer.socket = other
    if where == 'dispatch':
        client.on_issue = replace
    else:
        start = s.call('execution.continue')
        client.stop()
        if where == 'between':
            replace()
        else:
            client.on_read = replace
    with pytest.raises((DebuggerError, ValueError)):
        if where == 'dispatch':
            s.call('execution.continue')
        else:
            wait(s, start)
    assert client.process.terminates == client.process.waits == 1
    assert client.gdb_channel.closes == 1 and other.closes == 0
    assert not client.wire.cuts and len(client.issued) == 1


@pytest.mark.parametrize('corrupt', [False, True])
@pytest.mark.parametrize('signal', [b'T05thread:1;', b'T02thread:1;'])
def test_native_parent_requires_both_process_reports_before_publishing(pending_dos, client, corrupt, signal):
    s = pending_dos.session
    client.arm()
    start = s.call('execution.continue')
    struct.pack_into('<BHH', client.peer.ram, 0x10000, ord('Z'), 0, 0x7000)
    client.finish(code=37)
    if corrupt:
        client.serial.data[0] ^= 1
    client.reply = signal
    if signal.startswith(b'T02'):
        client.peer.runstate = 'paused'
    if corrupt:
        with pytest.raises((ValueError, DebuggerError)):
            wait(s, start)
        assert not client.wire.cuts and client.process.terminates == 1
    else:
        row = wait(s, start)
        assert row['stop_reason']['kind'] == 'guest_exit'
        assert row['stop_reason']['guest_exit']['code'] == 37 and len(client.wire.cuts) == 1
        assert row == wait(s, start) and len(client.wire.cuts) == 1
        assert row['state_revision'] == s.vm.session_revision.snapshot()['state_revision']


def test_independent_client_stop_retains_first_reply_without_using_qmp_continue(client):
    s = client.session
    point = client.arm()
    start = s.call('execution.continue')
    assert len(client.issued) == 1 and not dispatches(client.peer)
    assert wait(s, start)['running'] and not client.reads
    client.stop(None)
    client.peer.on_monitor = lambda: pytest.fail('registers before the original stop reply')
    pending = wait(s, start)
    assert pending['running'] and pending['awaiting_stop_reply']
    assert not pending['native_running']
    client.peer.on_monitor = None
    client.stop()
    received = wait(s, start)
    assert received['stop_reason'] == dict(kind='breakpoint', breakpoint_id=point,
                                           address=dict(space='linear', offset='0x20101'))
    assert received['native_stop']['native_reply'] == 'T05thread:p01.01;'
    assert received['stop_reason'] == s.call('session.status')['last_stop']
    received['stop_reason'].clear()
    assert wait(s, start)['stop_reason']['breakpoint_id'] == point
    assert len(client.issued) == 1 and len(client.reads) == 2 and not dispatches(client.peer)
    assert not client.closed and s.call('breakpoints.delete', dict(breakpoint_id=point))['deleted']


def test_diagnostics_wait_for_the_original_client_stop_reply(client):
    s, peer = client.session, client.peer
    point = client.arm()
    s.call('debugger.execute_command', dict(command='HELP'))
    first, = s.call('debug.output.read', dict(limit=1))['output']
    assert first['sequence'] == 1

    start = s.call('execution.continue')
    client.stop(None)
    pending = wait(s, start)
    assert pending['running'] and pending['awaiting_stop_reply'] and not pending['native_running']
    # QMP has stopped, but the pending operation still owns the GDB reply.
    streams = (peer.commands, peer.requests, peer.reads, client.issued, client.reads)
    before = tuple(map(len, streams))
    with pytest.raises(ValueError, match='stopped active DOS child'):
        s.call('debug.output.read', dict(limit=1))
    with pytest.raises(ValueError, match='stopped active DOS child'):
        s.call('debugger.execute_command', dict(command='CPU'))
    assert tuple(map(len, streams)) == before

    client.stop()
    received = wait(s, start)
    assert received['stop_reason']['breakpoint_id'] == point
    assert received['native_stop']['native_reply'] == 'T05thread:p01.01;'
    cpu = s.call('debugger.execute_command', dict(command='CPU'))
    assert 'EIP=00000101' in cpu['raw_output']
    page = s.call('debug.output.read', dict(limit=1))
    assert page['output'] == [first] and page['next_cursor'] == 'out-1'
    tail = s.call('debug.output.read', dict(cursor=page['next_cursor'], limit=2))
    second, = tail['output']
    assert second['sequence'] == 2 and second['message'] == cpu['raw_output']
    assert tail['next_cursor'] is None and tail['state_revision'] == received['state_revision']
    assert wait(s, start) == received
    assert len(client.issued) == 1 and len(client.reads) == 2 and not dispatches(peer)


@pytest.mark.parametrize('access,field', [('r', 'rwatch'), ('w', 'watch'), ('rw', 'awatch')])
def test_immediate_watchpoint_wins_over_an_execution_alias(client, access, field):
    s = client.session
    watched = client.arm(access)
    execution = client.arm()
    client.on_issue = lambda: client.stop(f'T05thread:1;{field}:20104;'.encode())
    start = s.call('execution.continue')
    terminal = wait(s, start)
    stop = terminal['stop_reason']
    assert stop['kind'] == 'watchpoint' and stop['breakpoint_ids'] == [watched]
    assert stop['watched_address'] == '0x20104' and stop['watch_access'] == access
    assert execution in s.breakpoints and watched in s.breakpoints
    assert not client.closed and len(client.issued) == len(client.reads) == 1


@pytest.mark.parametrize('arrived', [False, True])
def test_pause_never_relabels_a_matching_pc_or_a_competing_stop(client, arrived):
    s = client.session
    point = client.arm()
    start = s.call('execution.continue')
    if arrived:
        client.stop()
    else:
        client.peer.ip = 0x101
        client.reply = b'T02thread:p01.01;'
    pause = s.call('execution.pause')
    terminal = wait(s, pause)
    assert wait(s, start) == terminal and len(client.issued) == 1
    assert dispatches(client.peer) == ([] if arrived else ['stop'])
    if arrived:
        assert terminal['stop_reason']['breakpoint_id'] == point
    else:
        assert terminal['stop_reason'] == {'kind': 'pause'}


def test_immediate_publication_failure_keeps_received_stop_and_closes(client, monkeypatch):
    from fdisbull.qemu_execution_rpc import _Operation
    s = client.session
    client.arm()
    client.on_issue = client.stop
    original = _Operation.complete

    def change(op, session, status, paused):
        status['native_stop']['native_status'] = 'wrong'
        return original(op, session, status, paused)

    monkeypatch.setattr(_Operation, 'complete', change)
    with pytest.raises(DebuggerError) as failure:
        s.call('execution.continue')
    assert len(client.issued) == 1 and len(client.closed) == 1
    assert failure.value.result['native_stop']['native_reply'].startswith('T05')
    assert s._dos_async_pending is None and s._execution_rpc is None


def test_pre_continue_pause_without_packet_cannot_publish_a_stopped_machine(client):
    s, p = client.session, client.peer
    client.arm()
    client.on_issue = lambda: client.stop(None, status='paused')
    def catch_up():
        p.running, p.runstate = True, 'running'
    client.on_read = catch_up
    start = s.call('execution.continue')
    assert wait(s, start)['running'] and not s.vm.machine_stopped
    assert len(client.issued) == len(client.reads) == 1
    client.on_read = None
    client.reply = b'T02thread:p01.01;'
    pause = s.call('execution.pause')
    stop = wait(s, start)
    assert stop == wait(s, pause) and stop['stop_reason'] == dict(kind='pause')
    assert s.vm.machine_stopped and dispatches(p) == ['stop']
    assert len(client.issued) == 1 and len(client.reads) == 2


def test_stop_packet_takes_a_fresh_qmp_state_before_registers(client):
    s = client.session
    point = client.arm()
    client.on_issue = lambda: client.stop(status='paused')
    client.on_read = lambda: client.stop(status='debug')
    row = wait(s, s.call('execution.continue'))
    assert row['stop_reason']['breakpoint_id'] == point
    assert row['native_stop']['native_status'] == 'debug'
    assert len(client.issued) == len(client.reads) == 1


def test_still_running_after_received_stop_fails_before_inspection(client):
    s, p = client.session, client.peer
    client.arm()
    start = s.call('execution.continue')
    client.stop()

    def restart():
        p.running, p.runstate = True, 'running'

    client.on_read = restart
    with pytest.raises(DebuggerError) as failure:
        wait(s, start)
    assert failure.value.result['native_stop']['native_reply'].startswith('T05')
    assert client.closed and len(client.issued) == len(client.reads) == 1


def test_missing_stop_packet_is_bounded_across_separate_wait_requests(client, monkeypatch):
    s = client.session
    client.arm()
    start = s.call('execution.continue')
    client.stop(None)
    assert wait(s, start)['awaiting_stop_reply']
    clock = time.monotonic
    monkeypatch.setattr(time, 'monotonic', lambda: clock() + 20)
    with pytest.raises(TimeoutError):
        wait(s, start)
    assert len(client.issued) == 1 and not dispatches(client.peer) and client.closed


def test_running_wait_rejects_a_replaced_client_alias(client):
    s = client.session
    point = client.arm()
    start = s.call('execution.continue')
    s.breakpoints[point] = deepcopy(s.breakpoints[point])
    with pytest.raises(DebuggerError):
        wait(s, start)
    assert client.closed and not client.reads and len(client.issued) == 1


def test_async_controls_require_one_original_cpu_and_a_split_transport(client, monkeypatch):
    s = client.session
    def available():
        return s.call('agent.capabilities')['breakpoints']['async_persistent']
    assert available() is True
    client.arm()
    with monkeypatch.context() as changed:
        changed.setitem(s.vm.machine_configuration, 'cpus', 2)
        assert available() is False
        with pytest.raises(ValueError):
            s.call('execution.continue')
    monkeypatch.setattr(s.vm.gdb, 'poll_continue', None)
    assert available() is False
    with pytest.raises(ValueError):
        s.call('execution.continue')
    assert not client.issued and not dispatches(client.peer) and not client.closed


@pytest.mark.parametrize('armed', [False, True])
def test_async_continue_cannot_bypass_an_armed_save_stop(client, armed):
    s = client.session
    if armed:
        client.arm()
    s._dos_save_witness = dict(safe_stop=True)
    with pytest.raises(ValueError, match='save'):
        s.call('execution.continue')
    assert not client.issued and not dispatches(client.peer) and not client.closed


def test_only_persistent_client_points_enter_the_split_transport(client):
    s = client.session
    point = client.arm(once=True)
    with pytest.raises(ValueError):
        s.call('execution.continue')
    s.call('breakpoints.delete', dict(breakpoint_id=point))
    client.arm()
    with pytest.raises(ValueError, match='breakpoints'):
        s.resume()
    extra = s.breakpoint(0x20103)
    with pytest.raises(ValueError):
        s.call('execution.continue')
    s.delete_breakpoint(extra['breakpoint_id'])
    assert not client.issued and not dispatches(client.peer) and not client.closed


@pytest.mark.parametrize('failure', ['send', 'read', 'invalid', 'wrong-byte', 'bad-kind', 'duplicate',
                                     'bad-state', 'wrong-stop', 'owner', 'record', 'epoch', 'foreign-cpu'])
def test_uncertain_pending_owner_closes_without_replay(client, failure):
    s, p = client.session, client.peer
    point = client.arm('w')
    def lost():
        raise TimeoutError('uncertain transfer')
    if failure == 'send':
        client.on_issue = lost
    else:
        start = s.call('execution.continue')
        replies = dict(invalid=b'OK', duplicate=b'T05watch:20104;watch:20104;')
        client.stop(replies.get(failure, b'T05thread:1;watch:20104;'))
        if failure == 'read':
            client.on_read = lost
        elif failure == 'wrong-byte':
            client.reply = b'T05watch:20103;'
        elif failure == 'bad-kind':
            client.reply = b'T05rwatch:20104;'
        elif failure == 'bad-state':
            p.runstate = 'running'
        elif failure == 'wrong-stop':
            client.reply = b'T02watch:20104;'
        elif failure == 'foreign-cpu':
            client.reply = b'T05thread:p01.02;watch:20104;'
        elif failure == 'owner':
            client.on_read = lambda: setattr(s.vm, 'qmp', object())
        elif failure == 'record':
            client.on_read = lambda: s.breakpoints.update({point: deepcopy(s.breakpoints[point])})
        elif failure == 'epoch':
            s._runtime_epoch = 'replaced'
    with pytest.raises((DebuggerError, TimeoutError, ValueError)):
        s.call('execution.continue') if failure == 'send' else wait(s, start)
    assert len(client.issued) == 1 and not dispatches(p) and client.closed
    assert s._dos_async_pending is None
