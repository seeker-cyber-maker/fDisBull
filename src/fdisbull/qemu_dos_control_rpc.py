"""Local DOS debugger calls sharing the execution facade's original VM lock."""
from contextlib import contextmanager, nullcontext
from copy import deepcopy
import time

from .debug_errors import DebuggerError
from . import qemu_diagnostic_rpc, qemu_dos_layer_rpc, qemu_keyboard_rpc, qemu_mouse_rpc
from .qemu_execution_rpc import (_bound, _locked, _owner, control_lifetime,
                                 remember_stop, require_live_owner, return_reason)


METHODS = ('session.status', 'state.get_registers', 'state.set_register', 'memory.read', 'memory.write',
           'breakpoints.create', 'breakpoints.delete')
LOCAL_METHODS = (METHODS + ('agent.capabilities', 'execution.timing', 'layers.configure') + qemu_keyboard_rpc.METHODS
                 + qemu_mouse_rpc.METHODS + qemu_diagnostic_rpc.METHODS)


def _virtual_timing(session):
    profile = session.vm.machine_configuration.get('clock_profile')
    return bool(session.capabilities.get('source_trace_clock')
                and isinstance(profile, dict) and profile.get('profile') == 'virtual')


def _timing(session, params):
    """Whole elapsed ticks use the stopped virtual clock, never the instruction count."""
    if params:
        raise ValueError('QEMU execution.timing is read-only and accepts only the optional session_id')
    if not _virtual_timing(session):
        raise ValueError('QEMU execution.timing requires the explicit virtual clock')
    reader = session._dos_control_reader
    revision = reader.vm.session_revision
    identity = revision.snapshot()
    reader.stopped()
    observed = session._clock_snapshot()
    reader.check()
    if reader.vm.session_revision is not revision or revision.snapshot() != identity:
        raise DebuggerError('DOS timing observation crossed a session revision')
    ns = observed['virtual_ns']
    return dict(identity, guest_ticks=ns // 1_000_000, guest_ticks_unit='ms',
                guest_ticks_source=observed['virtual_clock']['domain'],
                virtual_ns=ns, clock_epoch=observed['epoch'], clock_sequence=observed['sequence'],
                fast_forward=None, cpu_cycle_max=None, cpu_cycle_auto_adjust=None,
                cpu_cycle_auto_detect=None, cpu_cycle_auto_adjust_skipped=None)


def _capabilities(session, params):
    from .qemu_dos_checkpoint import disk_read_hint
    from .qemu_dos_checkpoint_rpc import available as checkpoint_available
    if params:
        raise ValueError('agent.capabilities accepts only the optional session_id')
    caps = deepcopy(session.capabilities)
    from .qemu_breakpoint_rpc import image_available
    from .qemu_dos_async_controls import available as async_controls
    image = image_available(session)
    keyboard = qemu_keyboard_rpc.available(caps)
    mouse = qemu_mouse_rpc.available(caps, session.vm.machine_configuration)
    video = deepcopy(caps.get('video', {}))
    # The ordinary stopped display remains available separately. These
    # methods require the caller's explicitly opened source-raster stream.
    video['methods'] = []
    if caps.get('frame_contract') is True:
        if video.get('pixel_probe') is True:
            video['methods'].append('video.probe')
        if video.get('screenshot_encodings'):
            video['methods'].append('video.screenshot')
        if caps.get('frame_step') is True:
            video['methods'].append('frame.step')
    return dict(session.vm.session_revision.snapshot(), format='fdisbull-qemu-dos-capabilities-1',
                backend=session.backend_id, context='machine', debugger=True,
                video=video,
                breakpoints=dict(execution=image, data_access=image, once=image, data_length=1,
                                 once_kinds=['execution'] if image else [],
                                 async_persistent=async_controls(session),
                                 execution_space='segmented', data_space='linear',
                                 scope='stopped real-mode process with a verified live source image'),
                layers=dict(methods=['layers.configure'] if qemu_dos_layer_rpc.available(session) else [],
                            requires_expected_generation=True, requires_session_id=True, storage='project-source'),
                diagnostics=dict(commands=list(qemu_diagnostic_rpc.COMMANDS),
                                 output_capacity=qemu_diagnostic_rpc.CAPACITY, scope='stopped VM owner'),
                timing=dict(guest_ticks=_virtual_timing(session), fast_forward=False, stopped_only=True,
                            source='QEMU_CLOCK_VIRTUAL' if _virtual_timing(session) else None),
                checkpoints=dict(methods=['state.save', 'state.load'] if checkpoint_available(session) else [],
                                 storage='project-artifact', requires_session_id=True,
                                 restores_host_files=False, accepts_paths=False,
                                 **disk_read_hint(session.vm.machine_configuration)),
                lifecycle=dict(dos_guest_exit=bool(caps.get('dos_process_exit')),
                               session_stop=dict(scope='owned-machine', requires_session_id=True,
                                                 stopped_only=True, terminates_guest_program=False)),
                input=dict(keyboard_rpc=keyboard, keyboard_held_leases=qemu_keyboard_rpc.DOWN in keyboard,
                           mouse_rpc=mouse, mouse_step_toward=qemu_mouse_rpc.MOVE in mouse,
                           mouse_scope='CuteMouse 2.1b4 mode 13h with an active retained source raster',
                           keyboard='qemu-pc-us-ascii' if qemu_keyboard_rpc.TYPE in keyboard else None,
                           scope='stopped active DOS process, one owned VM input queue'),
                native_capabilities=caps)


def startup_stop(process):
    entry = process['entry']
    return dict(kind='startup', address=dict(
        space='segmented', segment=f"0x{entry['cs']:04X}", offset=f"0x{entry['ip']:08X}"))


def _status(session):
    # Only this single status observation may reconcile a pending process
    # return. Querying registers here would inspect the parent after exit.
    result = deepcopy(session.status())
    process = result['process']
    state = result['state']
    native = result['native_state']
    if (type(native.get('running')) is not bool or state not in ('running', 'stopped', 'closed')
            or (state == 'running') != native['running']
            or (state == 'closed' and (not process.get('machine_closed')
                                       or not result.get('process_stop')))
            or (not native['running'] and native.get('status') == 'running')
            or process.get('capture_epoch') != session._runtime_epoch):
        raise DebuggerError('DOS status lacks a current process and machine observation')
    result = dict(result, machine_state=state)
    command = getattr(session, '_dos_guest_command', None)
    if command:
        result['target'] = dict(command=command)
    previous = getattr(session, '_last_dos_stop', None)
    if process['state'] in ('resident', 'exited'):
        term = process['termination']
        if (not term or term['resident'] is not (process['state'] == 'resident')
                or term['psp_segment'] != process['psp_segment']
                or term['parent_psp_segment'] != process['parent_psp_segment']):
            raise DebuggerError('DOS status lacks verified selected-process return evidence')
        # The DOS selection ended even when the machine remains available.
        result['state'] = 'exited'
        result['last_stop'] = return_reason(term)
    elif previous is not None and previous[0] == control_lifetime(session):
        result['last_stop'] = deepcopy(previous[1])
    elif (process['state'] == 'active' and state == 'stopped'
          and getattr(session, '_checkpoint_entry_clean', False)
          and not getattr(session, '_checkpoint_epoch', None)
          and getattr(session, '_epoch_number', 0) == 1 and 'entry' in process):
        result['last_stop'] = startup_stop(process)
        remember_stop(session, result['last_stop'])
    return result


class _StoppedReader:
    """Never select a reconnect or replacement between stopped observations."""
    def __init__(self, session, vm, owner, deadline):
        self.session, self.vm, self.owner = session, vm, owner
        self.qmp, self.remote = vm.qmp, vm.gdb
        self.lifetime, self.deadline = control_lifetime(session), deadline
        self.channels = (self.qmp.socket, self.remote.socket)

    def check(self):
        session, vm = self.session, self.vm
        if (session.vm is not vm or session.closed or vm.qmp is not self.qmp
                or vm.gdb is not self.remote or _owner(session) != self.owner
                or control_lifetime(session) != self.lifetime or vm.process.poll() is not None
                or any(x is None for x in self.channels)
                or session._process.get('capture_epoch') != session._runtime_epoch
                or session._process.get('state') != 'active'
                or getattr(session, '_dos_async_pending', None) is not None):
            raise DebuggerError('Stopped DOS control lost its original owner')
        if time.monotonic() >= min(self.deadline, _bound(session, vm)):
            raise TimeoutError('Stopped DOS control exceeded its deadline')

    def stopped(self):
        self.check()
        state = self.qmp.call('query-status')
        self.check()
        if (type(state) is not dict or type(state.get('running')) is not bool
                or not state['running'] and state.get('status') == 'running'):
            raise DebuggerError('Stopped DOS control lacks verified native state')
        if state['running']:
            raise ValueError('Pause the DOS machine before inspecting it')
        self.vm.machine_stopped = True
        return self

    @property
    def architecture(self):
        self.check()
        return self.remote.architecture

    def registers(self):
        self.check()
        registers = self.remote.registers()
        self.check()
        return registers

    @property
    def register_description(self):
        self.check()
        return self.remote.register_description

    def set_register(self, *args, **kwargs):
        self.check()
        result = self.remote.set_register(*args, **kwargs)
        self.check()
        return result

    def memory(self, *args, **kwargs):
        self.check()
        data = self.remote.memory(*args, **kwargs)
        self.check()
        return data


@contextmanager
def _native_limits(session, vm, owner, deadline):
    """Tighten both transports for composed reads and restore original objects."""
    installed = []
    try:
        for target, attr in ((session, '_deadline'), (vm, 'operation_deadline'),
                             (vm.qmp, 'operation_deadline'), (vm.gdb, 'operation_deadline')):
            previous = getattr(target, attr, None)
            installed.append((target, attr, previous))
            setattr(target, attr, deadline if previous is None else min(previous, deadline))
        session._dos_control_reader = _StoppedReader(session, vm, owner, deadline)
        yield
    finally:
        session._dos_control_reader = None
        for target, attr, previous in reversed(installed):
            setattr(target, attr, previous)


def _dispatch(session, method, params):
    if method == 'session.status':
        if params:
            raise ValueError('session.status accepts only the optional session_id')
        return _status(session)
    if (getattr(session, '_dos_async_pending', None) is not None
            or session._process['state'] != 'active'
            or session._process['capture_epoch'] != session._runtime_epoch):
        raise ValueError('Control requires a stopped active DOS child')
    if method == 'agent.capabilities':
        return _capabilities(session, params)
    if method == 'execution.timing':
        return _timing(session, params)
    if method == 'layers.configure':
        return qemu_dos_layer_rpc.configure(session, params)
    if method in qemu_diagnostic_rpc.METHODS:
        return qemu_diagnostic_rpc.diagnostic_rpc(session, method, params)
    if method in qemu_keyboard_rpc.METHODS:
        return qemu_keyboard_rpc.keyboard_rpc(session, method, params)
    if method in qemu_mouse_rpc.METHODS:
        return qemu_mouse_rpc.mouse_rpc(session, method, params)
    if method == 'state.get_registers':
        from .qemu_register_rpc import register_rpc
        return register_rpc(session, params)
    if method == 'state.set_register':
        from .qemu_register_rpc import register_write_rpc
        return register_write_rpc(session, params)
    if method == 'debug-dos-process':
        from .qemu_dos_project import child_allocations
        if params:
            raise ValueError('Child allocation observation accepts no extra parameters')
        return child_allocations(session)
    if method == 'debug-memory':
        from .qemu_dos_project import read_memory
        return read_memory(session, params)
    if method == 'memory.read':
        from .qemu_memory_rpc import memory_rpc
        return memory_rpc(session, params)
    if method == 'memory.write':
        from .qemu_memory_rpc import memory_write_rpc
        return memory_write_rpc(session, params)
    if method in ('breakpoints.create', 'breakpoints.delete', 'debug-breakpoint'):
        from .qemu_breakpoint_rpc import breakpoint_rpc
        return breakpoint_rpc(session, method, params)
    raise ValueError('Unknown local DOS control')


def control_rpc(session, method, params, *, dos_register_view=False):
    if dos_register_view and method != 'state.get_registers':
        raise ValueError('Only a stopped register read can request the DOS view')
    if params is not None and type(params) is not dict:
        raise ValueError('DOS control parameters must be an object')
    params = dict(params or {})
    if method == 'layers.configure':
        params = qemu_dos_layer_rpc.request(params)
    if type(params.get('address')) is dict:
        params['address'] = dict(params['address'])
    require_live_owner(session)
    if method in qemu_mouse_rpc.CHANGES and 'session_id' not in params:
        raise ValueError('Positioned mouse RPC requires the retained session_id')
    requested = params.pop('session_id', session.session_id)
    if type(requested) is not str or requested != session.session_id:
        raise ValueError('DOS control belongs to another session')
    vm = session.vm
    owner = _owner(session)
    lifetime = control_lifetime(session)
    deadline = min(_bound(session, vm), time.monotonic() + 30)
    with _locked(session, vm, owner, deadline):
        if control_lifetime(session) != lifetime:
            raise DebuggerError('DOS process lifetime changed during control admission')
        bound = min(deadline, _bound(session, vm))
        # Status has its own pending-event owner, including verified closure
        # after a direct layered resume. Never restore a closed transport.
        scope = nullcontext() if method == 'session.status' else _native_limits(session, vm, owner, bound)
        with scope:
            result = _dispatch(session, method, params)
            if dos_register_view:
                from .qemu_register_rpc import dos_view
                result = dos_view(session, result)
            try:
                if (method == 'session.status' and session.vm is vm
                        and result.get('machine_state') == 'closed'
                        and vm.session_revision is lifetime[0] and result['state'] == 'exited'
                        and result['process_stop'].get('outcome') == result['last_stop']['kind']):
                    return result
                if (session.vm is not vm or _owner(session) != owner or session.closed
                        or vm.process.poll() is not None
                        or (lifetime != control_lifetime(session) and not (
                            method == 'session.status' and result.get('state') == 'exited'
                            and result.get('process_stop') is not None))):
                    raise DebuggerError('DOS control lost the original machine or process')
                if time.monotonic() >= min(bound, _bound(session, vm)):
                    raise TimeoutError('DOS control exceeded its original deadline')
                return result
            except BaseException as error:
                error.result = result
                if method in qemu_keyboard_rpc.CHANGES or method in qemu_mouse_rpc.CHANGES:
                    from .qemu_input import _close_input_failure
                    _close_input_failure(session, error, 'Uncertain DOS input receipt', vm=vm)
                if method in ('breakpoints.create', 'breakpoints.delete', 'debug-breakpoint', 'memory.write', 'layers.configure',
                              'state.set_register'):
                    vm._fdisbull_control_quarantine = (
                        'uncertain DOS layer receipt' if method == 'layers.configure'
                        else 'uncertain DOS memory write' if method == 'memory.write'
                        else 'uncertain DOS register write' if method == 'state.set_register'
                        else 'uncertain DOS breakpoint mutation')
                    try:
                        vm.close()
                    except BaseException as cleanup:
                        error.machine_cleanup_error = type(cleanup).__name__
                raise
