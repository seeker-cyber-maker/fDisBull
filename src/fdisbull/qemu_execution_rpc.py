"""Operation IDs for QEMU DOS process control, local to one live debugger.

QMP does not supply DOSBox-X operation IDs. A continue and its optional
pause share one verified native stop. Only the current pair is retained.
"""
from contextlib import contextmanager, nullcontext
from functools import wraps
from copy import deepcopy
import time
import uuid

from .debug_errors import DebuggerError
from .operation_budget import deadline_scope


METHODS = ('execution.continue', 'execution.pause', 'execution.wait', 'execution.step')


def _owner(session):
    vm = session.vm
    return (id(vm), id(vm.lock), id(vm.process), id(vm.qmp), id(vm.gdb),
            id(getattr(vm.qmp, 'socket', None)), id(getattr(vm.gdb, 'socket', None)),
            id(vm.session_revision), session.session_id, id(session.project),
            session.run_id, id(session._process), id(session._channel),
            getattr(session, '_checkpoint_epoch', None))


def _identity(status):
    return {k: status[k] for k in ('session_id', 'state_revision', 'state_revision_scope')}


def control_lifetime(session):
    return (session.vm.session_revision, session.run_id, session._runtime_epoch,
            getattr(session, '_checkpoint_epoch', None))


def remember_stop(session, reason):
    """A last stop is historical. Later breakpoint edits may change the revision."""
    session._last_dos_stop = (control_lifetime(session), deepcopy(reason))


def return_reason(term):
    """Only the parent's observed DOS result is available from the helper."""
    return dict(kind='guest_tsr' if term['resident'] else 'guest_exit', guest_exit=dict(
        code=term['code'], resident=term['resident'], type=term['type'],
        psp=f"0x{term['psp_segment']:04X}", parent_psp=f"0x{term['parent_psp_segment']:04X}",
        source=term['source'], stage=term['stage']))


class _Operation:
    def __init__(self, session):
        self.owner = _owner(session)
        # Keep original object identities alive even if a transport reconnects.
        vm = session.vm
        self._native = (vm.process, vm.lock, vm.session_revision,
                        getattr(vm.qmp, 'socket', None), getattr(vm.gdb, 'socket', None))
        self.epoch = session._runtime_epoch
        self.controls = self.dispatch_context = None
        self.start = 'op-' + uuid.uuid4().hex
        self.pause = None
        self.result = None

    def check_owner(self, session):
        if self.owner != _owner(session):
            raise DebuggerError('Execution operation lost its original DOS owner')

    def check(self, session):
        self.check_owner(session)
        if (self.epoch != session._runtime_epoch
                or session._process.get('capture_epoch') != self.epoch):
            raise ValueError('Execution operation belongs to another DOS process lifetime')

    def complete(self, session, status, paused):
        if self.result is not None or self.owner != _owner(session):
            raise DebuggerError('Execution stop lost its original DOS owner')
        returned = status.get('process_stop')
        if returned is not None:
            kind = returned['outcome']
            process = returned['process']
            term = process['termination']
            if (kind not in ('guest_exit', 'guest_tsr') or process != status['process']
                    or process['capture_epoch'] != session._runtime_epoch
                    or term['resident'] != (kind == 'guest_tsr')):
                raise DebuggerError('Missing verified DOS process completion')
            # Only a nonce-bound helper return can transfer this operation
            # across the process exit epoch. AH=4Dh observes the parent's
            # result, not the child's requested AL or final instruction.
            self.epoch = session._runtime_epoch
            reason = return_reason(term)
            state = 'exited'
        else:
            self.check(session)
            # A request can race another native stop. Do not reclassify
            # debug, shutdown, or unknown states as an explicit pause.
            native = status['native_state']['status']
            reason = (dict(kind='pause') if paused and native == 'paused'
                      else dict(kind='stopped', native_status=native))
            state = 'stopped'
        if self.controls is not None:
            observed = self.controls.complete(session, status, returned is not None)
            if observed is not None:
                reason = observed
        self.result = dict(_identity(status), state=state, stop_reason=reason)
        if self.controls is not None:
            self.result['native_stop'] = deepcopy(self.controls.receipt)
        remember_stop(session, reason)


def _bound(session, vm):
    deadlines = (getattr(session, '_rpc_deadline', None), getattr(session, '_deadline', None),
                 *(getattr(obj, 'operation_deadline', None) for obj in (vm, vm.qmp, vm.gdb)))
    return min((x for x in deadlines if x is not None), default=float('inf'))


def _retire(session, context, error, result=None):
    """Close only the dispatched owner, preserving any replacement."""
    op = context['execution_owner']
    if getattr(session, '_execution_rpc', None) is op:
        session._execution_rpc = None
    if getattr(session, '_dos_async_pending', None) is context:
        session._dos_async_pending = None
    session._close_async_failure(error, context, 'uncertain DOS execution operation', result=result)


@contextmanager
def _locked(session, vm, owner, deadline, *, observing=False):
    lock = vm.lock
    bound = min(deadline, _bound(session, vm))
    remaining = min(10, bound - time.monotonic())
    if remaining <= 0 or not lock.acquire(timeout=remaining):
        raise TimeoutError('DOS execution RPC deadline expired before lock admission')
    try:
        if getattr(session, '_execution_rpc_observing', False) or (
                not observing and getattr(session, '_execution_rpc_busy', False)):
            raise ValueError('Cannot dispatch reentrant DOS execution control')
        context = getattr(session, '_dos_async_pending', None)
        if context is not None and context.get('execution_owner') is not None:
            try:
                session._async_owner_current(context, check_deadline=False)
                context['execution_owner'].check(session)
            except (DebuggerError, ValueError) as error:
                _retire(session, context, error)
                raise
        if (session.closed or session.vm is not vm or _owner(session) != owner
                or vm.process is None or vm.process.poll() is not None or vm.qmp is None
                or vm.gdb is None or getattr(vm, '_fdisbull_control_quarantine', None)):
            raise DebuggerError('DOS execution RPC requires the original live machine')
        bound = min(bound, _bound(session, vm))
        if time.monotonic() >= bound:
            raise TimeoutError('DOS execution RPC deadline expired at admission')
        flag = '_execution_rpc_observing' if observing else '_execution_rpc_busy'
        setattr(session, flag, True)
        try:
            with (deadline_scope(session, bound) if bound < float('inf') else nullcontext()):
                yield
        finally:
            setattr(session, flag, False)
    finally:
        lock.release()


def observe_status(function):
    """Finish only after the native deadline and pending-event checks pass."""
    @wraps(function)
    def invoke(session, *args, **kwargs):
        context = getattr(session, '_dos_async_pending', None)
        op = context and context.get('execution_owner')
        if op is None or op is getattr(session, '_starting_execution_rpc', None):
            return function(session, *args, **kwargs)
        vm = context['vm']
        with _locked(session, vm, op.owner, _bound(session, vm), observing=True):
            if getattr(session, '_dos_async_pending', None) is not context:
                raise DebuggerError('DOS operation changed before status observation')
            result = None
            try:
                result = function(session, *args, **kwargs)
                if getattr(session, '_execution_rpc', None) is not op:
                    raise DebuggerError('DOS execution operation changed during stop')
                if result['state'] != 'running' and not result.get('awaiting_stop_reply'):
                    op.complete(session, result, context.get('pause_sent', False))
                else:
                    op.check(session)
                return result
            except BaseException as error:
                # An admission refusal leaves a still-owned run observable.
                # Native failures already close it. A late finalizer error
                # after a stop must not publish a successful operation.
                if result is not None or getattr(session, '_dos_async_pending', None) is not context:
                    _retire(session, context, error, result)
                raise
    return invoke


def require_live_owner(session):
    context = getattr(session, '_dos_async_pending', None)
    if context is not None and session.vm is not context['vm']:
        error = DebuggerError('DOS execution operation lost its original VM')
        _retire(session, context, error)
        raise error
    if session.closed or session.vm is None:
        raise DebuggerError('DOS execution session is closed')


def execution_rpc(session, method, params):
    if params is not None and type(params) is not dict:
        raise ValueError('Execution RPC parameters must be an object')
    params = dict(params or {})
    require_live_owner(session)
    vm, owner = session.vm, _owner(session)
    deadline = _bound(session, vm)
    if params.pop('session_id', session.session_id) != session.session_id:
        raise ValueError('Execution RPC belongs to another session')
    if method == 'execution.wait':
        if (set(params) != {'operation_id', 'timeout_ms'} or type(params['operation_id']) is not str
                or not params['operation_id'] or type(params['timeout_ms']) is not int
                or not 0 <= params['timeout_ms'] <= 600000):
            raise ValueError('Execution wait requires an operation_id and timeout_ms in 0..600000')
        return _wait(session, vm, owner, deadline, params['operation_id'], params['timeout_ms'])
    if method == 'execution.step':
        from .qemu_step_rpc import step_rpc
        with _locked(session, vm, owner, deadline):
            if getattr(session, '_dos_async_pending', None) is not None or session._process['state'] != 'active':
                raise ValueError('Step requires a stopped active DOS child')
            result = step_rpc(session, params)
            remember_stop(session, result['stop_reason'])
            return result
    if params:
        raise ValueError('Execution control accepts only the optional session_id')
    with _locked(session, vm, owner, deadline):
        pending = getattr(session, '_dos_async_pending', None)
        if method == 'execution.continue':
            if pending is not None or session._process['state'] != 'active':
                raise ValueError('Continue requires a stopped active DOS child')
            if getattr(session, '_layer_active', None):
                raise ValueError('Clear active layers before asynchronous DOS execution')
            op = _Operation(session)
            from .qemu_dos_async_controls import select_controls
            op.controls = select_controls(session)
            session._starting_execution_rpc = op
            try:
                status = session.resume()
            finally:
                session._starting_execution_rpc = None
            context, op.dispatch_context = op.dispatch_context, None
            try:
                if status['state'] == 'running':
                    if context is None or session._dos_async_pending is not context:
                        raise DebuggerError('Continue lost its original pending DOS operation')
                    op.check(session)
                else:
                    op.complete(session, status, False)
            except BaseException as error:
                if context is not None and context['dispatched']:
                    _retire(session, context, error, status)
                raise
            session._execution_rpc = op
            return dict(_identity(status), state='running', operation_id=op.start)

        op = getattr(session, '_execution_rpc', None)
        if (op is None or op.result is not None or pending is None
                or pending.get('execution_owner') is not op or op.pause is not None):
            raise ValueError('Pause requires an outstanding execution.continue')
        op.check(session)
        op.pause = 'op-' + uuid.uuid4().hex
        try:
            status = session.pause()
        except BaseException as error:
            if pending.get('pause_sent') or op.result is not None:
                _retire(session, pending, error)
            else:
                op.pause = None
            raise
        return dict(_identity(status), operation_id=op.pause)


def _wait(session, vm, owner, deadline, identifier, timeout_ms):
    # The poll interval is distinct from the native I/O deadline. A zero
    # interval asks for one observation. It never requests a QMP stop.
    until = time.monotonic() + timeout_ms / 1000
    while True:
        with _locked(session, vm, owner, deadline):
            op = getattr(session, '_execution_rpc', None)
            if op is None or identifier not in (op.start, op.pause):
                raise ValueError('Unknown or superseded execution operation_id')
            op.check(session)
            if op.result is not None:
                return deepcopy(op.result)
            pending = getattr(session, '_dos_async_pending', None)
            if pending is None or pending.get('execution_owner') is not op:
                raise DebuggerError('Execution wait lost its pending native owner')
            status = session.status()
            if op.result is not None:
                return deepcopy(op.result)
            op.check(session)
            remaining = until - time.monotonic()
            if remaining <= 0:
                if status.get('awaiting_stop_reply'):
                    return dict(_identity(status), running=True, awaiting_stop_reply=True, native_running=False)
                return dict(_identity(status), running=True)
            deadline = min(deadline, _bound(session, vm))
            delay = min(0.01, remaining, deadline - time.monotonic())
        # Never hold the machine lock while waiting for another caller to pause.
        if delay > 0:
            time.sleep(delay)
