"""Explicit, one-owner shutdown for a stopped local DOS process session."""
from copy import deepcopy
import time
import uuid

from .debug_errors import DebuggerError
from .qemu_checkpoint import _stopped
from .qemu_dos_control_rpc import _status
from .qemu_execution_rpc import _bound, _locked, _owner, control_lifetime


SCOPE = 'owned-machine'


def _terminal(session, params, *, wait):
    saved = getattr(session, '_dos_stop_receipt', None)
    if saved is None or not session.closed:
        raise DebuggerError('No completed local DOS machine stop')
    owner, child, revision, operation, receipt = saved
    if (session.vm is not owner or owner.process is not child or owner.session_revision is not revision
            or session.run_id != receipt['run'] or session.session_id != receipt['session_id']):
        raise DebuggerError('DOS stop belongs to a different machine')
    if wait:
        if (type(params) is not dict or set(params) - {'session_id', 'operation_id', 'timeout_ms'}
                or type(params.get('operation_id')) is not str or params['operation_id'] != operation['operation_id']
                or type(params.get('timeout_ms')) is not int or not 0 <= params['timeout_ms'] <= 600000
                or type(params.get('session_id', session.session_id)) is not str
                or params.get('session_id', session.session_id) != session.session_id):
            raise ValueError('Expected the completed DOS stop operation, matching session and timeout_ms')
        return deepcopy(receipt)
    return deepcopy(operation)


def wait_for_stop(session, params):
    """Read the completed close. No channel, machine or guest action remains."""
    return _terminal(session, params, wait=True)


def stop(session, params):
    """Close the owned VM only after explicit admission. Never inject DOS exit."""
    if type(params) is dict:
        params = params.copy()
    if (type(params) is not dict or set(params) != {'scope', 'session_id'}
            or type(params['scope']) is not str or params['scope'] != SCOPE
            or type(params['session_id']) is not str or params['session_id'] != session.session_id):
        raise ValueError('session.stop requires the current session_id and scope=owned-machine')
    requested = params['session_id']
    if session.closed:
        return _terminal(session, params, wait=False)
    vm = session.vm
    owner = _owner(session)
    lifetime = control_lifetime(session)
    deadline = min(_bound(session, vm), time.monotonic() + 30)
    with _locked(session, vm, owner, deadline):
        if requested != session.session_id:
            raise DebuggerError('DOS session changed before stop admission')
        if (getattr(session, '_dos_async_pending', None) is not None
                or control_lifetime(session) != lifetime or session.project.db.in_transaction):
            raise ValueError('Finish outstanding execution and transactions before DOS machine stop')
        status = _status(session)
        process = status['process']
        restored = getattr(vm, '_checkpoint_restored_stopped', False) is True
        if (status['machine_state'] != 'stopped' or not _stopped(status['native_state'], allow_prelaunch=restored)
                or process['state'] not in ('active', 'exited', 'resident')
                or process.get('machine_closed') or process['capture_epoch'] != session._runtime_epoch):
            raise ValueError('session.stop requires a stopped and observed DOS process')
        completed = process['state'] in ('exited', 'resident')
        reason = deepcopy(status['last_stop']) if completed else dict(kind='session_closed', scope=SCOPE)
        if (session.vm is not vm or _owner(session) != owner or control_lifetime(session) != lifetime
                or session._process != process or vm.process.poll() is not None
                or getattr(session, '_dos_async_pending', None) is not None or session.project.db.in_transaction):
            raise DebuggerError('DOS machine changed before shutdown')
        if time.monotonic() >= min(deadline, _bound(session, vm)):
            raise TimeoutError('DOS machine stop expired before close')
        child, run, revision = vm.process, session.run_id, vm.session_revision
        operation_id = 'stop-' + uuid.uuid4().hex
        session.close()
        code = child.poll()
        if (not session.closed or session.vm is not vm or vm.process is not child or session.run_id != run
                or vm.session_revision is not revision or vm.qmp is not None or vm.gdb is not None
                or type(code) is not int or code != 0 or not session._process.get('machine_closed')):
            raise DebuggerError('DOS shutdown did not confirm clean exit of the original machine')
        identity = revision.snapshot()
        operation = dict(identity, operation_id=operation_id, scope=SCOPE)
        receipt = dict(operation, format='fdisbull-qemu-dos-stop-1', run=run,
                       state='exited', machine_state='closed', running=False, session_terminal=True,
                       process_reaped=True, process_returncode=code, stop_reason=reason,
                       dos_process_state=session._process['state'], guest_stop_complete=completed)
        try:
            session._event('dos-session-stop', receipt)
            if (session.vm is not vm or vm.process is not child or vm.session_revision is not revision
                    or session.run_id != run or not session.closed):
                raise DebuggerError('DOS stop lost the terminal owner during persistence')
            if time.monotonic() >= deadline:
                raise TimeoutError('DOS machine stop exceeded its original deadline')
        except BaseException as error:
            error.result = deepcopy(receipt)
            raise
        session._dos_stop_receipt = (vm, child, revision, operation, receipt)
        return deepcopy(operation)
