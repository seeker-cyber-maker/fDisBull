"""Persistent segmented execution controls for a stopped initial DOS image."""
from copy import deepcopy
import re
import time
import uuid

from .debug_errors import DebuggerError
from .qemu_dos_trace import _ownership
from .qemu_execution_rpc import _bound, _owner
from .qemu_machine import MachineContext, _machine_operation_guard
from .qemu_step_over import require_no_step_over


def _address(address):
    if (type(address) is not dict or set(address) != {'space', 'segment', 'offset'}
            or address['space'] != 'segmented'
            or type(address['segment']) is not str or not re.fullmatch(r'0x[0-9a-fA-F]{4}', address['segment'])
            or type(address['offset']) is not str or not re.fullmatch(r'0x[0-9a-fA-F]{8}', address['offset'])):
        raise ValueError('Execution breakpoints require segmented 0xNNNN:0xNNNNNNNN addresses')
    segment, offset = int(address['segment'], 16), int(address['offset'], 16)
    linear = segment * 16 + offset
    if offset > 0xffff or not 0x500 <= linear < 0xa0000:
        raise ValueError('Execution breakpoint must be in unwrapped 16-bit conventional RAM')
    return linear, dict(space='segmented', segment=f'0x{segment:04X}', offset=f'0x{offset:08X}')


def _source(session, linear, epoch):
    if (getattr(session, '_dos_task_binding', None) or getattr(session, '_dos_task_monitor', None)
            or (getattr(session, '_dos_scheduler', None) or {}).get('enabled')):
        raise ValueError('Segmented execution breakpoints do not qualify task views')
    registers = session.registers()
    state = registers['address_state']
    if (registers['cpu_mode'] != 'real' or state.get('cpu_mode') != 'real'
            or state.get('code_bits') != 16 or state.get('paging') is not False
            or state.get('register_context_match') is not True or state.get('machine_vcpus') != 1):
        raise ValueError('Segmented execution breakpoints require a single unpaged real-mode DOS CPU')
    cache = state['segments']['cs']
    cs = int(registers['registers']['cs'], 16)
    if (not 0 <= cs <= 0xffff or int(cache['selector'], 16) != cs
            or int(cache['base'], 16) != cs * 16 or int(cache['limit'], 16) != 0xffff
            or not 0 <= int(registers['instruction_pointer'], 16) <= 0xffff):
        raise ValueError('Segmented execution breakpoints require an ordinary real-mode CS cache')
    _ownership(session, dict(capture_epoch=epoch))
    process = session._process
    allocation = process['allocation']
    if not (allocation['start'] <= linear < allocation['end'] and any(
            row['runtime_address'] <= linear < row['runtime_address'] + row['length']
            for row in process['source_mapping']['live_ranges'])):
        raise ValueError('Execution breakpoint is outside the live DOS source image')


class _PinnedAliases:
    """Use the normal machine alias operations with only the admitted registry and GDB."""

    def __init__(self, session, identifier):
        self.identifier = identifier
        self.session, self.vm = session, session.vm
        self.remote, self.qmp = self.vm.gdb, self.vm.qmp
        self.owner, self.epoch = _owner(session), session._runtime_epoch
        self.deadline = _bound(session, self.vm)
        self.breakpoints = session.breakpoints
        self.record = self.breakpoints.get(identifier)
        self.before = deepcopy(self.breakpoints)
        self.dispatched = False

    def check(self, expected):
        session = self.session
        if (session.vm is not self.vm or _owner(session) != self.owner
                or session.closed or self.vm.process.poll() is not None
                or self.vm.gdb is not self.remote or self.vm.qmp is not self.qmp
                or session._runtime_epoch != self.epoch or session._process['capture_epoch'] != self.epoch
                or session._process['state'] != 'active' or session.breakpoints is not self.breakpoints
                or self.breakpoints != expected or getattr(session, '_dos_async_pending', None) is not None
                or getattr(self.vm, '_fdisbull_control_quarantine', None)):
            raise DebuggerError('DOS breakpoint owner, epoch or alias registry changed')
        if self.record is not None and self.identifier in expected and (
                self.breakpoints[self.identifier] is not self.record
                or rpc_address(session, self.identifier, self.record) is None):
            raise DebuggerError('DOS breakpoint alias identity changed')
        if (self.identifier == session._return_breakpoint or any(
                row['breakpoint_id'] == self.identifier for row in getattr(session, '_qemu_hooks', {}).values())):
            raise ValueError('Cannot change a private breakpoint')
        require_no_step_over(self.vm, 'changing DOS execution breakpoints')
        if time.monotonic() >= min(self.deadline, _bound(session, self.vm)):
            raise TimeoutError('DOS breakpoint operation exceeded its deadline')

    def _stopped(self):
        self.check(self.before)
        status = self.qmp.call('query-status')
        self.check(self.before)
        if status.get('running') is not False:
            raise ValueError('DOS execution breakpoints require a verified stopped machine')
        self.dispatched = True
        return self.remote


def rpc_address(session, identifier, record):
    """RPC ownership is local to this VM and never enters portable controls."""
    binding = getattr(session.vm, '_dos_rpc_points', {}).get(identifier)
    if (binding is None or binding['record'] is not record
            or binding['session'] != session.session_id or binding['epoch'] != session._runtime_epoch
            or record != binding['expected']):
        return None
    return deepcopy(binding['address'])


def breakpoint_rpc(session, method, params):
    """Called only after the dispatcher admits a session lifetime and holds the VM lock."""
    if type(params) is not dict:
        raise ValueError('Breakpoint parameters must be an object')
    creating = method == 'breakpoints.create'
    if creating:
        if (set(params) - {'kind', 'address', 'once'} or params.get('kind') != 'execution'
                or params.get('once', False) is not False):
            raise ValueError('Only persistent execution breakpoints are supported')
        linear, address = _address(params.get('address'))
        # A restore can restart the numeric machine-bp counter at one.
        identifier = 'bp-' + uuid.uuid4().hex
    elif method == 'breakpoints.delete':
        identifier = params.get('breakpoint_id')
        if (set(params) != {'breakpoint_id'} or type(identifier) is not str
                or not re.fullmatch(r'bp-[0-9a-f]{32}', identifier)):
            raise ValueError('Deletion requires an RPC-created breakpoint ID')
        existing = session.breakpoints.get(identifier)
        original = rpc_address(session, identifier, existing)
        if original is None:
            raise ValueError('Unknown RPC breakpoint ID')
        linear, address = _address(original)
    else:
        raise ValueError('Unknown breakpoint operation')

    pinned = _PinnedAliases(session, identifier)
    pinned.check(pinned.before)
    record = dict(kind=1, address=linear, access='x', length=1, owner='user')
    aliases = [key for key, row in pinned.before.items() if row['kind'] == 1 and row['address'] == linear]
    if creating:
        if identifier in pinned.before or len(pinned.before) >= 256 or aliases:
            raise ValueError('Duplicate or over-budget execution breakpoint')
        _source(session, linear, pinned.epoch)
        pinned.check(pinned.before)
        _machine_operation_guard(pinned.vm, 'breakpoint', (linear,), dict(access='x', length=1))
    elif aliases != [identifier] or pinned.before.get(identifier) != record:
        raise ValueError('Breakpoint is shared, private or outside its RPC lifetime')

    expected = dict(pinned.before)
    try:
        if creating:
            native = MachineContext._create_machine_breakpoint(
                pinned, linear, access='x', length=1, owner='user', identifier=identifier)
            expected[identifier] = record
            fields = dict(kind='execution', address=deepcopy(address), once=False)
        else:
            native = MachineContext.delete_breakpoint(pinned, identifier)
            del expected[identifier]
            fields = dict(deleted=True)
        pinned.check(expected)
        # Prune direct-API removals on every mutation, bounded by the alias budget.
        bindings = {key: value for key, value in getattr(pinned.vm, '_dos_rpc_points', {}).items()
                    if pinned.breakpoints.get(key) is value['record']}
        if creating:
            bindings[identifier] = dict(record=pinned.breakpoints[identifier], expected=record,
                                        epoch=pinned.epoch, session=session.session_id, address=address)
        pinned.vm._dos_rpc_points = bindings
        return dict(**pinned.vm.session_revision.snapshot(), **fields, breakpoint_id=identifier,
                    context='machine', native_result=native, alias=dict(record, rpc_address=deepcopy(address)))
    except BaseException as error:
        if pinned.dispatched:
            pinned.vm._fdisbull_control_quarantine = 'uncertain DOS execution breakpoint'
            try:
                pinned.vm.close()
            except BaseException as cleanup:
                error.machine_cleanup_error = type(cleanup).__name__
        raise
