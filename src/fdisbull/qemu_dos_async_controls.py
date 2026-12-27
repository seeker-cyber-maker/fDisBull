"""Single-flight GDB continue for persistent client controls on one DOS child."""
from copy import deepcopy
import re
import time

from .debug_errors import DebuggerError
from .qemu_breakpoint_rpc import image_available, rpc_address
from .qemu_execution_rpc import _bound
from .qemu_step_rpc import stop_reason


def available(session):
    vm = session.vm
    cpus = vm.machine_configuration.get('cpus')
    remote = getattr(vm, 'gdb', None)
    return (image_available(session) and type(cpus) is int and cpus == 1
            and all(callable(getattr(remote, name, None)) for name in ('begin_continue', 'poll_continue')))


def select_controls(session):
    """Only explicit local operation IDs may opt into the GDB stop route."""
    user = set(session.breakpoints) - {session._return_breakpoint}
    if not user:
        return None
    vm = session.vm
    if (not available(session) or getattr(session, '_qemu_hooks', None)
            or getattr(session, '_automatic_runtime_tracker', None) is not None
            or any(session.breakpoints[key].get('once') or rpc_address(session, key, session.breakpoints[key]) is None
                   for key in user)):
        raise ValueError('Remove machine breakpoints or use a bounded run. Async controls must be persistent client points')
    from .qemu_scene_act import _clear_input
    _clear_input(session, vm, initialize=False)
    if session._input_schedule_bound():
        raise ValueError('Resolve scheduled input before continuing to a client breakpoint')
    return _Controls(session, user)


def _packet(reply):
    """Support only the single-CPU system stub's stop fields, preserving raw evidence."""
    if type(reply) is not bytes or len(reply) > 1024 or not re.fullmatch(
            rb'S[0-9A-Fa-f]{2}|T[0-9A-Fa-f]{2}(?:[a-z]+:[a-zA-Z0-9.]+;)*', reply):
        raise DebuggerError('Unsupported asynchronous GDB stop')
    fields = {}
    for part in reply[3:].decode('ascii').split(';'):
        if not part:
            continue
        name, value = part.split(':')
        if (name in fields or name not in ('thread', 'watch', 'rwatch', 'awatch')
                or name == 'thread' and not re.fullmatch(r'(?:p0*1\.)?0*1', value)
                or name != 'thread' and not re.fullmatch('[0-9a-fA-F]{1,16}', value)):
            raise DebuggerError('Invalid asynchronous stop field')
        fields[name] = value
    fields.pop('thread', None)
    signal = int(reply[1:3], 16)
    if len(fields) > 1 or fields and signal != 5:
        raise DebuggerError('Inconsistent asynchronous watchpoint signal')
    return signal, fields


class _Controls:
    def __init__(self, session, user):
        self.vm, self.remote = session.vm, session.vm.gdb
        self.authority = getattr(session.vm, 'observation_authority', None)
        self.close_vm = self.vm.close
        if self.authority is not None:
            from .qemu_observation_authority import capture_cleanup_owner
            self.resources = capture_cleanup_owner(self.vm, session)
        self.parent, self.epoch = session._return_breakpoint, session._runtime_epoch
        self.registry = session.breakpoints
        self.records = dict(self.registry)
        self.expected = deepcopy(self.registry)
        self.aliases = {key: rpc_address(session, key, self.registry[key]) for key in user}
        self.pending = self.receipt = self.reason = None
        self.first_missing = None

    def close_original(self):
        if self.authority is None:
            return self.close_vm()
        if getattr(self.vm, 'observation_authority', None) is not self.authority:
            from .qemu_machine import _close_observation_owner
            return _close_observation_owner(self.vm, self.resources)
        if self.authority._cleanup_owner is None:
            self.authority._cleanup_owner = self.resources
        self.close_vm()

    def check(self, session, *, returned=False):
        if (session.vm is not self.vm or self.vm.gdb is not self.remote
                or getattr(self.vm, 'observation_authority', None) is not self.authority
                or session.breakpoints is not self.registry
                or set(self.registry) != (set(self.aliases) if returned else set(self.records))
                or any(record is not self.records[key] or record != self.expected[key]
                       for key, record in self.registry.items())):
            raise DebuggerError('Asynchronous DOS control identity changed')
        if not returned and (session._return_breakpoint != self.parent or session._runtime_epoch != self.epoch
                or not available(session) or getattr(session, '_qemu_hooks', None)
                or any(rpc_address(session, key, self.registry[key]) != address for key, address in self.aliases.items())):
            raise DebuggerError('Asynchronous DOS control lifetime changed')

    def issue(self, session):
        self.check(session)
        if self.pending is not None:
            raise DebuggerError('DOS continue already issued')
        self.pending = self.remote.begin_continue(_bound(session, self.vm))
        self.check(session)

    def collect(self, session, status):
        """QMP can report stopped before the corresponding GDB packet arrives."""
        self.check(session)
        if self.pending is None or self.receipt is not None:
            raise DebuggerError('No original DOS continue to observe')
        reply = self.remote.poll_continue(self.pending, _bound(session, self.vm))
        if reply is not None:
            status['native_stop'] = dict(native_reply=reply[:1024].decode('ascii', 'replace'),
                                         classification_complete=False)
        self.check(session)
        if reply is None:
            # Bound an incomplete stopped reply across calls, independently
            # of time spent running or waiting for another client poll.
            now = time.monotonic()
            if self.first_missing is None:
                self.first_missing = now
            elif now - self.first_missing >= 5:
                raise TimeoutError('Missing GDB stop reply for a stopped DOS guest')
            status['awaiting_stop_reply'] = True
            return False
        self.signal, self.fields = _packet(reply)
        return True

    def observe(self, session, status, registers, *, paused, parent):
        self.check(session)
        pc = registers['linear_pc']
        state = status['native_state']['status']
        if state not in ('paused', 'debug') or not isinstance(pc, str):
            raise DebuggerError('Asynchronous GDB reply lacks a matching stopped CPU')
        raw = status['native_stop']
        kind, ids = 'stopped', []
        if self.signal == 5 and state == 'debug':
            if self.fields:
                field, value = next(iter(self.fields.items()))
                address = int(value, 16)
                access = {'watch': 'w', 'rwatch': 'r', 'awatch': 'rw'}[field]
                ids = [key for key in self.aliases if self.records[key]['access'] == access
                       and self.records[key]['address'] <= address
                       < self.records[key]['address'] + self.records[key]['length']]
                if len(ids) != 1:
                    raise DebuggerError('Unmatched asynchronous data stop')
                kind = 'watchpoint'
                raw.update(watched_address=hex(address), watch_access=access)
            else:
                ids = [key for key, item in self.records.items()
                       if item['access'] == 'x' and hex(item['address']) == pc]
                if len(ids) > 1:
                    raise DebuggerError('Ambiguous asynchronous execution stop')
                if ids:
                    kind = 'breakpoint'
        elif self.fields:
            raise DebuggerError('A data stop conflicts with the native pause')
        raw.update(kind=kind, address=pc, breakpoint_ids=ids, native_status=state, classification_complete=True)
        self.receipt = deepcopy(raw)
        if parent:
            # The helper may have returned immediately before a native
            # pause. Publication still requires matching DOS reports.
            return
        if self.parent in ids:
            raise DebuggerError('DOS return breakpoint outside the helper context')
        if kind != 'stopped':
            self.reason = stop_reason(session, dict(outcome=kind, timed_out=False,
                session=dict(state='stopped', stop_reason=raw), breakpoints=ids, registers=registers))
        elif paused and state == 'paused' and self.signal == 2:
            self.reason = dict(kind='pause')
        else:
            self.reason = dict(kind='stopped', native_status=state)

    def complete(self, session, status, returned):
        self.check(session, returned=returned)
        if (self.receipt is None or status.get('native_stop') != self.receipt
                or self.receipt['native_status'] != status['native_state']['status']
                or (self.reason is None) != returned):
            raise DebuggerError('Asynchronous DOS stop changed before publication')
        return deepcopy(self.reason)
