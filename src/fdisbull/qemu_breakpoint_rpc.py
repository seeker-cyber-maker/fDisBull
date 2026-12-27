"""Execution points and persistent data controls on a stopped DOS image."""
from copy import deepcopy
import re
import time
from typing import NamedTuple
import uuid

from .debug_errors import DebuggerError
from .qemu_dos_trace import _ownership
from .qemu_execution_rpc import _bound, _owner
from .qemu_machine import MachineContext, _machine_operation_guard
from .qemu_step_over import require_no_step_over


_KINDS = {'x': 1, 'w': 2, 'r': 3, 'rw': 4}


def _address(address, access):
    if access != 'x':
        if (type(address) is not dict or set(address) != {'space', 'offset'}
                or address['space'] != 'linear' or type(address['offset']) is not str
                or not re.fullmatch(r'0x[0-9a-fA-F]{8}', address['offset'])):
            raise ValueError('Data watchpoints require a linear 0xNNNNNNNN address')
        linear = int(address['offset'], 16)
        if not 0x500 <= linear < 0xa0000:
            raise ValueError('Data watchpoint must be in conventional RAM above the BIOS data area')
        return linear, dict(space='linear', offset=f'0x{linear:08X}')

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


def image_available(session):
    process = getattr(session, '_process', None) or {}
    return (process.get('state') == 'active' and not process.get('machine_closed')
            and (process.get('source_mapping') or {}).get('live') is True and not process.get('v86_context')
            and not getattr(session, '_dos_task_binding', None) and not getattr(session, '_dos_task_monitor', None)
            and not (getattr(session, '_dos_scheduler', None) or {}).get('enabled'))


def _image(session):
    if not image_available(session):
        raise ValueError('DOS breakpoints require an active source image without a task view')
    process = session._process
    return (process['psp_segment'], process['parent_psp_segment'], session._ready['first_mcb_segment'],
            process['allocation'], process['source_mapping'])


def _source(session, linear, epoch):
    registers = session.registers()
    state = registers['address_state']
    if (registers['cpu_mode'] != 'real' or state.get('cpu_mode') != 'real'
            or state.get('code_bits') != 16 or state.get('paging') is not False
            or state.get('register_context_match') is not True or state.get('machine_vcpus') != 1):
        raise ValueError('DOS image breakpoints require a single unpaged real-mode DOS CPU')
    cache = state['segments']['cs']
    cs = int(registers['registers']['cs'], 16)
    if (not 0 <= cs <= 0xffff or int(cache['selector'], 16) != cs
            or int(cache['base'], 16) != cs * 16 or int(cache['limit'], 16) != 0xffff
            or not 0 <= int(registers['instruction_pointer'], 16) <= 0xffff):
        raise ValueError('DOS image breakpoints require an ordinary real-mode CS cache')
    _ownership(session, dict(capture_epoch=epoch))
    process = session._process
    allocation = process['allocation']
    if not (allocation['start'] <= linear < allocation['end'] and any(
            row['runtime_address'] <= linear < row['runtime_address'] + row['length']
            for row in process['source_mapping']['live_ranges'])):
        raise ValueError('Breakpoint is outside the live DOS source image')


class _PinnedAliases:
    """Use the normal machine alias operations with only the admitted registry and GDB."""

    def __init__(self, session, identifier, *, retiring=False, expired_epoch=None):
        self.retiring = retiring
        self.expired_epoch = expired_epoch
        self.state = 'active'
        if expired_epoch is not None:
            self.state = session._process['state']
            if self.state not in ('exited', 'resident') or not session._process.get('termination'):
                raise DebuggerError('One-shot expiry requires an observed DOS process return')
        self.identifier = identifier
        self.session, self.vm = session, session.vm
        self.remote, self.qmp = self.vm.gdb, self.vm.qmp
        self.owner, self.epoch = _owner(session), session._runtime_epoch
        self.deadline = _bound(session, self.vm)
        self.breakpoints = session.breakpoints
        self.record = self.breakpoints.get(identifier)
        self.records = dict(self.breakpoints)
        self.before = deepcopy(self.breakpoints)
        self.bindings = getattr(self.vm, '_dos_rpc_points', None)
        self.original_bindings = {key: (binding, binding['record'])
                                  for key, binding in (self.bindings or {}).items()}
        self.bound_values = deepcopy(self.bindings)
        self.static_proof = None
        self.image = None
        self.dispatched = False

    def check(self, expected):
        session = self.session
        if (session.vm is not self.vm or _owner(session) != self.owner
                or session.closed or self.vm.process.poll() is not None
                or self.vm.gdb is not self.remote or self.vm.qmp is not self.qmp
                or session._runtime_epoch != self.epoch or session._process['capture_epoch'] != self.epoch
                or session._process['state'] != self.state or session.breakpoints is not self.breakpoints
                or self.breakpoints != expected or getattr(session, '_dos_async_pending', None) is not None
                or getattr(self.vm, '_fdisbull_control_quarantine', None)):
            raise DebuggerError('DOS breakpoint owner, epoch or alias registry changed')
        if (getattr(self.vm, '_dos_rpc_points', None) is not self.bindings
                or self.bindings != self.bound_values
                or any(key in expected and self.breakpoints.get(key) is not record
                       for key, record in self.records.items())
                or any(self.bindings.get(key) is not binding or binding.get('record') is not record
                       for key, (binding, record) in self.original_bindings.items())):
            raise DebuggerError('DOS breakpoint alias identity or client binding changed')
        if self.static_proof is not None:
            from .qemu_dos_project import original_view
            if (session.version is not self.version or session.version.get('id') != self.version_id
                    or not original_view(session)):
                raise DebuggerError('Static DOS breakpoint version or view changed')
        if self.image is not None and self.image != _image(session):
            raise DebuggerError('DOS breakpoint source allocation or mapping changed')
        if self.record is not None and self.identifier in expected and (
                self.breakpoints[self.identifier] is not self.record
                or rpc_address(session, self.identifier, self.record, epoch=self.expired_epoch) is None):
            raise DebuggerError('DOS breakpoint alias identity changed')
        if (self.identifier == session._return_breakpoint or any(
                row['breakpoint_id'] == self.identifier for row in getattr(session, '_qemu_hooks', {}).values())):
            raise ValueError('Cannot change a private breakpoint')
        if self.retiring and getattr(session, '_step_over_context', None) is not None:
            from .qemu_step_over import guard_step_over_owner
            guard_step_over_owner(session)
        else:
            require_no_step_over(self.vm, 'changing DOS breakpoints')
        if time.monotonic() >= min(self.deadline, _bound(session, self.vm)):
            raise TimeoutError('DOS breakpoint operation exceeded its deadline')

    def _stopped(self):
        self.check(self.before)
        revision = self.vm.session_revision.snapshot()
        status = self.qmp.call('query-status')
        self.check(self.before)
        if self.vm.session_revision.snapshot() != revision:
            raise DebuggerError('DOS breakpoint session changed during the final status check')
        if type(status) is not dict or status.get('running') is not False or status.get('status') == 'running':
            raise ValueError('DOS breakpoints require a verified stopped machine')
        if self.static_proof is not None:
            self.static_proof()
            self.check(self.before)
            if self.vm.session_revision.snapshot() != revision:
                raise DebuggerError('DOS control changed during final static verification')
        self.dispatched = True
        return self.remote


def rpc_address(session, identifier, record, *, epoch=None):
    """RPC ownership is local to this VM and never enters portable controls."""
    binding = getattr(session.vm, '_dos_rpc_points', {}).get(identifier)
    if (binding is None or binding['record'] is not record
            or binding['session'] != session.session_id
            or binding['epoch'] != (session._runtime_epoch if epoch is None else epoch)
            or record != binding['expected']):
        return None
    return deepcopy(binding['address'])


class _OneShots(NamedTuple):
    vm: object
    owner: tuple
    epoch: str
    registry: dict
    points: dict


def armed_once(session):
    """Capture the exact controls before dispatch, never a replacement registry."""
    bindings = getattr(session.vm, '_dos_rpc_points', {})
    if not bindings:
        return None
    points = {}
    for identifier, binding in bindings.items():
        record = session.breakpoints.get(identifier)
        if record is None or not binding['expected'].get('once'):
            continue
        if (record.get('once') is not True or record['access'] != 'x'
                or rpc_address(session, identifier, record) is None):
            raise DebuggerError('One-shot breakpoint lost its original DOS owner')
        points[identifier] = (binding, record)
    if points:
        return _OneShots(session.vm, _owner(session), session._runtime_epoch, session.breakpoints, points)


def _remove_once(session, captured, identifier, *, expired=False):
    vm, owner, epoch, registry, points = captured
    binding, record = points[identifier]
    if expired and session._runtime_epoch == epoch:
        raise DebuggerError('One-shot expiry requires a verified process transition')
    if (session.vm is not vm or _owner(session) != owner or session.breakpoints is not registry
            or registry.get(identifier) is not record or vm._dos_rpc_points.get(identifier) is not binding
            or not expired and session._runtime_epoch != epoch):
        raise DebuggerError('One-shot execution owner changed before removal')
    pinned = _PinnedAliases(session, identifier, retiring=True, expired_epoch=epoch if expired else None)
    pinned.check(pinned.before)
    expected = dict(pinned.before)
    del expected[identifier]
    shared = any(other['kind'] == 1 and other['address'] == record['address'] for other in expected.values())
    MachineContext.delete_breakpoint(pinned, identifier)
    pinned.check(expected)
    if vm._dos_rpc_points.get(identifier) is not binding:
        raise DebuggerError('One-shot binding changed during removal')
    del vm._dos_rpc_points[identifier]
    return 'alias-preserved' if shared else 'native-removed'


def expire_once(session, captured, result):
    """Drop unvisited controls only after the selected DOS return is established."""
    if captured is None:
        return
    result['expired_breakpoints'] = []
    for identifier in captured.points:
        _remove_once(session, captured, identifier, expired=True)
        result['expired_breakpoints'].append(identifier)


def retire_once(session, captured, result, reason):
    """Release an arrived user execution alias without stepping a displaced instruction."""
    if captured is None or result['outcome'] != 'breakpoint' or result.get('timed_out') is not False:
        return
    vm, points = captured.vm, captured.points
    try:
        stop = result['session']['stop_reason']
        ids = stop['breakpoint_ids']
        hits = [key for key in ids if key in points]
        if not hits:
            return
        identifier = hits[0]
        address = hex(points[identifier][1]['address'])
        reply = stop.get('native_reply')
        if (len(hits) != 1 or result['session']['state'] != 'stopped' or stop['kind'] != 'breakpoint'
                or stop.get('classification_complete', True) is not True
                or result.get('breakpoints') != ids or result['registers']['linear_pc'] != address
                or stop.get('address') != address or result.get('layer_conflict')
                or type(reply) is not str or not re.fullmatch(r'S05|T05(?:;.*|thread:.*)?', reply)
                or re.search(r'(?:^|;)(?:watch|rwatch|awatch):', reply)):
            raise DebuggerError('One-shot execution breakpoint hit lacks a verified native trap')
        disposition = _remove_once(session, captured, identifier)
        receipt = dict(breakpoint_id=identifier, address=address, breakpoint_ids=list(ids),
                       native_reply=reply, disposition=disposition)
        if len(ids) == 1 and not result.get('automatic_breakpoints'):
            reason['breakpoint_id'] = stop['breakpoint_id'] = identifier
        result['consumed_breakpoint'] = receipt
        reason['consumed_breakpoint'] = deepcopy(receipt)
    except BaseException as error:
        error.result = result
        vm._fdisbull_control_quarantine = 'uncertain one-shot breakpoint removal'
        try:
            vm.close()
        except BaseException as cleanup:
            error.machine_cleanup_error = type(cleanup).__name__
        raise


def breakpoint_rpc(session, method, params):
    """Called only after the dispatcher admits a session lifetime and holds the VM lock."""
    if type(params) is not dict:
        raise ValueError('Breakpoint parameters must be an object')
    static = method == 'debug-breakpoint'
    creating = static or method == 'breakpoints.create'
    length = 1
    if static:
        identifier = 'bp-' + uuid.uuid4().hex
        access, length, once = params['access'], params['length'], params['once']
    elif creating:
        kind, once = params.get('kind'), params.get('once', False)
        if (set(params) - {'kind', 'address', 'once'} or type(kind) is not str
                or kind not in ('execution', 'r', 'w', 'rw') or type(once) is not bool
                or once and kind != 'execution'):
            raise ValueError('Expected an execution point or a persistent r, w or rw watchpoint')
        access = 'x' if kind == 'execution' else kind
        linear, address = _address(params.get('address'), access)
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
        access, once, length = existing['access'], existing.get('once', False), existing['length']
        linear, address = _address(original, access)
    else:
        raise ValueError('Unknown breakpoint operation')

    pinned = _PinnedAliases(session, identifier)
    pinned.check(pinned.before)
    if creating:
        pinned.image = deepcopy(_image(session))
        revision = pinned.vm.session_revision.snapshot()
    if static:
        from .qemu_dos_project import prepare_point
        pinned.version, pinned.version_id = session.version, session.version['id']
        linear, address, project, pinned.static_proof = prepare_point(session, params)
        kind = 'execution' if access == 'x' else access
        pinned.check(pinned.before)
    record = dict(kind=_KINDS[access], address=linear, access=access, length=length, owner='user')
    if once:
        record['once'] = True
    # The remote can report only one watch class per access. Do not arm
    # overlapping data aliases. Execution controls occupy a separate class.
    aliases = [key for key, row in pinned.before.items()
               if (row['kind'] == 1) == (access == 'x')
               and row['address'] < linear+length and linear < row['address'] + row['length']]
    if creating:
        if identifier in pinned.before or len(pinned.before) >= 256 or aliases:
            raise ValueError('Overlapping or over-budget DOS breakpoint')
        if not static:
            _source(session, linear, pinned.epoch)
        pinned.check(pinned.before)
        if pinned.vm.session_revision.snapshot() != revision:
            raise DebuggerError('DOS control changed during breakpoint source verification')
        _machine_operation_guard(pinned.vm, 'breakpoint', (linear,), dict(access=access, length=length))
    elif aliases != [identifier] or pinned.before.get(identifier) != record:
        raise ValueError('Breakpoint is shared, private or outside its RPC lifetime')

    expected = dict(pinned.before)
    try:
        if creating:
            native = MachineContext._create_machine_breakpoint(
                pinned, linear, access=access, length=length, owner='user', identifier=identifier)
            if once:
                pinned.breakpoints[identifier]['once'] = True
            expected[identifier] = record
            fields = dict(kind=kind, address=deepcopy(address), once=once)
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
        result = dict(**pinned.vm.session_revision.snapshot(), **fields, breakpoint_id=identifier,
                      context='machine', native_result=native, alias=dict(record, rpc_address=deepcopy(address)))
        if static:
            bindings[identifier]['project'] = deepcopy(project)
            result.update(native, **project, runtime_address=deepcopy(address))
            if access != 'x':
                result['breakpoints'] = [dict(native, **project)]
        return result
    except BaseException as error:
        if pinned.dispatched:
            pinned.vm._fdisbull_control_quarantine = 'uncertain DOS breakpoint'
            try:
                pinned.vm.close()
            except BaseException as cleanup:
                error.machine_cleanup_error = type(cleanup).__name__
        raise
