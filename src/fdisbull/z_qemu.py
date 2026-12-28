"""Z actions on one original COM/MZ process using the QEMU virtual clock."""


READS = frozenset({'session.status', 'agent.capabilities', 'state.get_registers', 'execution.timing',
                   'input.keyboard.state', 'breakpoints.list', 'memory.read'})
_LAUNCH = ('dos_boot_image', 'dos_mcopy', 'dos_startup_batch', 'dos_arguments', 'dos_directory',
           'freedos_runtime', 'qemu_firmware', 'qemu_transport', 'qemu_clock', 'qemu_retrace', 'qemu_checkpoint_tool',
           'boot_timeout_ms')


def add_options(command):
    group = command.add_argument_group('QEMU DOS process')
    group.add_argument('--dos-boot-image', help='FreeDOS disk to stage on a private copy')
    group.add_argument('--dos-mcopy', help='mcopy executable for DOS staging')
    group.add_argument('--dos-startup-batch', help='Existing startup batch, by default FDAUTO.BAT')
    group.add_argument('--dos-arguments', help='DOS command tail as one string')
    group.add_argument('--dos-directory', help='Private DOS workspace for a directory launch')
    group.add_argument('--freedos-runtime', help='Prepared FreeDOS component for a directory launch')
    group.add_argument('--qemu-firmware', help='Firmware directory for the selected QEMU')
    group.add_argument('--qemu-retrace', choices=['standard', 'precise'],
                       help='Select precise retrace for opt-in observed INT 33h clicks')
    group.add_argument('--qemu-clock', choices=['virtual'], help='Use QEMU virtual time for run and input')
    group.add_argument('--qemu-transport', choices=['pipe', 'unix'], help='QEMU control transport, default pipe')
    group.add_argument('--qemu-checkpoint-tool', help='Matching qemu-img for private disk checkpoints')
    group.add_argument('--boot-timeout-ms', type=int, help='QEMU DOS startup deadline in milliseconds')


def native_defaults(options):
    launch = dict(options)
    if launch.get('qemu_clock') is None:
        launch['qemu_clock'] = 'virtual'
    if launch.get('qemu_transport') is None:
        launch['qemu_transport'] = 'pipe'
    return launch


def launch_options(args):
    selected = {name: args[name] for name in _LAUNCH if args.get(name) is not None}
    if args['backend'] is None:
        # Only the opened project can establish whether this is a DOS launch.
        return selected
    if args['backend'] != 'qemu-dos':
        if selected:
            raise ValueError('--' + next(iter(selected)).replace('_', '-') + ' requires --backend qemu-dos')
        return {}
    if not (selected.get('dos_boot_image') or selected.get('freedos_runtime')):
        raise ValueError('QEMU DOS needs --dos-boot-image or a prepared --freedos-runtime')
    return native_defaults(selected)


def unavailable(session):
    from .qemu_dos_checkpoint_rpc import available as checkpoint_available
    from .z_qemu_mouse import available as mouse_available

    disabled = {'serializer-candidates', 'serializer-discovery', 'invoke-native',
                'capture-native-call', 'invoke-captured-call', 'native-capture-watch'}
    from .z_qemu_samples import available
    if not available(session):
        disabled.add('sample-contexts')
    caps = session.capabilities
    if not mouse_available(session):
        disabled.add('session-click')
    if not checkpoint_available(session):
        disabled.update(('session-save', 'session-restore'))
    if not caps.get('dos_run_guest_ms'):
        disabled.update(('run', 'session-press'))
    if not (caps.get('virtual_keyboard_press') and caps.get('physical_input')):
        disabled.add('session-press')
    if not caps.get('screenshot'):
        disabled.update(('frame', 'expect-frame', 'capture-action'))
    return disabled


def describe(listing):
    builtins = listing['builtins']
    builtins['call'] = 'Read the current QEMU DOS session through ' + ', '.join(sorted(READS))
    if 'run' in builtins:
        builtins['run'] = ('Advance 1..60000 virtual milliseconds with one timer. '
                           'fast_forward is recorded only. Earlier and competing stops stay visible.')
    if 'sample-contexts' in builtins:
        builtins['sample-contexts'] = ('Observe the stopped DOS CPU, then 1..64 intervals of 1..100 virtual ms. '
            'Stops and pending input prevent continuation. Optional linear_bytes uses the numeric IP only.')
    if 'session-click' in builtins:
        builtins['session-click'] = ('Pass delivery=observed-int33 to run motion, press, hold and release '
                                     'against the retained mode 13h raster. Inspect incomplete clicks.')
        signature = listing['builtin_parameters']['session-click']
        signature['required'].append('delivery')
        signature['optional']['timeout_ms'] = 3000
    if 'session-save' in builtins:
        builtins['session-save'] = 'Save the stopped process, private disk and guest controls in this project'
        builtins['session-restore'] = ('Replace the guest from a verified slot. '
                                       'Host files and authored state stay unchanged.')


def check_read(method, params=None):
    if not isinstance(method, str) or method not in READS:
        raise ValueError('QEMU DOS controller call requires a supported observation')
    if method == 'memory.read':
        from .qemu_memory_rpc import _request
        _request(params)
    elif params is not None and (type(params) is not dict or params):
        raise ValueError(method + ' takes no parameters on the QEMU DOS controller')


def _check_pending(schedule, guest_ms):
    # Only the first scheduled callback has a deadline at arm time.
    # Subsequent delays begin when the preceding edge actually dispatches.
    if schedule and schedule.get('state') == 'armed' and 'press' in schedule:
        nominal = sum(edge['delay_ns'] for edge in schedule['press']['steps'])
        if guest_ms * 1_000_000 <= nominal:
            raise ValueError('QEMU run is too short to finish the scheduled key release')


def _input_owner(session):
    owner = session.vm, session.run_id, session.session_id
    state = session.input_state()
    if (session.vm is not owner[0] or session.run_id != owner[1] or session.session_id != owner[2]
            or state.get('valid') is not True or state.get('run') != owner[1]
            or not state.get('session_id')):
        raise ValueError('QEMU DOS input needs a live queue on this run')
    return (*owner, state['session_id']), state.get('schedule')


def _delivery(value, owner):
    # The native PS/2 queue and the debugger have different session IDs.
    if (value.get('run') != owner[1] or value.get('session_id') != owner[3]
            or value.get('context') != 'machine'):
        raise ValueError('QEMU input owner changed. Inspect the guest before sending further input')
    summary = {key: value[key] for key in ('state', 'delivery', 'edge_count', 'requires_resolution',
                                           'dispatch_ns', 'reason') if key in value}
    if 'press' in value:
        summary.update({key: value['press'][key] for key in
                        ('key', 'modifiers', 'dispatched_count', 'undispatched_count')})
    summary['guest_consumed'] = None
    return summary


def _same_machine(session, owner):
    if session.vm is not owner[0] or session.run_id != owner[1] or session.session_id != owner[2]:
        raise ValueError('QEMU machine changed during this operation. Do not replay the request')


def keyboard(session, *, key=None, modifiers=()):
    owner, _ = _input_owner(session)
    params = {'session_id': owner[2]}
    if key is not None:
        params.update(key=key, modifiers=','.join(modifiers))
    method = 'input.keyboard.state' if key is None else 'input.keyboard.press'
    # The stopped keyboard RPC checks the VM, ownership and accepted queue.
    reply = session.call(method, params)
    _same_machine(session, owner)
    if reply['session_id'] != owner[2]:
        raise ValueError('QEMU keyboard reply belongs to a different machine')
    native = reply['native_result']
    if native.get('run') != owner[1] or native.get('session_id') != owner[3]:
        raise ValueError('QEMU keyboard reply belongs to a different queue. Do not repeat the key')
    fields = ('pending_events', 'owned_keys', 'queued_guest_ms', 'frame_keys')
    result = dict(backend='qemu-dos', run=owner[1], state_revision=reply['state_revision'],
                  keyboard={k: reply['keyboard'][k] for k in fields if k in reply['keyboard']},
                  guest_consumed=None)
    scheduled = native if key is not None else native.get('schedule')
    if scheduled is not None:
        result['schedule'] = _delivery(scheduled, owner)
    if key is not None:
        if not (reply.get('accepted') is True and reply.get('delivery') == 'queued'
                and scheduled.get('state') == 'armed'):
            raise ValueError('Unconfirmed QEMU keyboard arm. Do not repeat the key')
        result.update(key=key, modifiers=list(modifiers), accepted=True, delivery='queued')
    return result


def run(session, *, guest_ms, timeout_ms, fast_forward, stop_on_hook):
    owner, scheduled = _input_owner(session)
    _check_pending(scheduled, guest_ms)
    # Legacy recipes express a speed preference. The fixed virtual
    # profile has no DOSBox rate switch, so record that request locally.
    native = session.run(guest_ms=guest_ms, timeout_ms=timeout_ms, stop_on_hook=stop_on_hook)
    _same_machine(session, owner)
    if native['run'] != owner[1] or native['requested_guest_ms'] != guest_ms:
        raise ValueError('QEMU timed run receipt changed. Inspect the guest before continuing')
    fields = ('backend', 'run', 'timed_out', 'outcome', 'native_outcome', 'requested_guest_ms',
              'guest_elapsed_ms', 'guest_elapsed_ns', 'clock_domain', 'deadline_reached')
    result = {key: native[key] for key in fields}
    result.update(fast_forward_requested=fast_forward, fast_forward_effective=None)
    for key in ('stop', 'breakpoints', 'hook_hits'):
        if key in native:
            result[key] = native[key]
    if 'input_delivery' in native:
        result['input_delivery'] = _delivery(native['input_delivery'], owner)
    if native['outcome'] in ('guest_exit', 'guest_tsr'):
        from .qemu_execution_rpc import return_reason
        result['guest_exit'] = return_reason(native['process']['termination'])['guest_exit']
    return result


def release(ctx, *, key=None, modifiers=(), button=None):
    """Resolve exactly the interrupted chord named by the operator, without running."""
    from .qemu_input import _key
    from .qemu_keyboard_press import validate_keyboard_press_parameters

    if button is not None:
        if key is not None or modifiers:
            raise ValueError('Choose one interrupted keyboard chord or mouse button')
        from .z_qemu_mouse import release_button
        return release_button(ctx, button)
    validate_keyboard_press_parameters(key, modifiers=modifiers)
    session = ctx.d
    vm = session.vm
    if not vm.lock.acquire(timeout=5):
        raise TimeoutError('QEMU machine is busy')
    try:
        owner, schedule = _input_owner(session)
        if session.vm is not vm or not schedule:
            raise ValueError('No interrupted press on the current machine')
        _delivery(schedule, owner)
        press = schedule.get('press') or {}
        if (schedule.get('state') != 'cancelled' or schedule.get('requires_resolution') is not True
                or press.get('key') != _key(key)[0] or press.get('modifiers') != list(modifiers)):
            raise ValueError('Name the exact interrupted QEMU key and modifiers from session-keyboard')
        state = session.input_state()
        _same_machine(session, owner)
        steps = press['steps']
        prefix = press['dispatched_count']
        pending = steps[prefix:]
        # Match the entire unsent suffix, including the release order of
        # held modifiers. Never cancel a different queued operation.
        remaining = {edge['lease'] for edge in pending}
        held = [edge['lease'] for edge in pending if not edge['down']
                and state['leases'].get(edge['lease'], {}).get('make') == 'native_dispatched']
        if (state['session_id'] != owner[3] or state['schedule'] != schedule
                or not 0 <= prefix < len(steps) or set(state['leases']) != remaining
                or any(item['device'] != 'keyboard' for item in state['leases'].values())
                or [(item['sequence'], item['lease']) for item in state['pending']]
                   != [(edge['sequence'], edge['lease']) for edge in pending]):
            raise ValueError('QEMU input queue no longer matches the interrupted chord')
        cancelled = session.input_cancel_pending()
        _same_machine(session, owner)
        if (cancelled['session_id'] != owner[3] or cancelled['cancelled_edges'] != len(pending)
                or set(cancelled['retained_dispatched_holds']) != set(held)):
            raise ValueError('QEMU cancellation could not corroborate the remaining holds')
        for lease in held:
            session.keyboard_key_up(lease)
            _same_machine(session, owner)
        after = session.input_state()
        if (after['session_id'] != owner[3] or after['pending_edges'] != len(held)
                or [item['lease'] for item in after['pending']] != held
                or any(item['event']['data']['down'] is not False for item in after['pending'])):
            raise ValueError('QEMU did not retain the expected release edges')
        return dict(backend='qemu-dos', run=owner[1], key=key, modifiers=list(modifiers),
                    cancelled_edges=len(pending), releases_queued=len(held),
                    dispatched_count=prefix, guest_consumed=None)
    finally:
        vm.lock.release()


def checkpoint(session, saved=None):
    request = dict(session_id=session.session_id)
    if saved is not None:
        request.update(artifact=saved['artifact'], sha256=saved['sha256'])
    reply = session.call('state.save' if saved is None else 'state.load', request)
    if reply['completed'] is not True or session.session_id != reply['session_id']:
        raise ValueError('QEMU checkpoint lost the selected machine')
    if saved is not None and (reply.get('previous_session_id') != request['session_id']
                              or session.session_id == request['session_id']
                              or reply.get('host_files_restored') is not False
                              or reply.get('source_binding_restored') is not True):
        raise ValueError('QEMU checkpoint did not restore the DOS process on a replacement machine')
    return reply


class Plan:
    """Check ordered recipe steps without dispatching an input or a run."""
    def __init__(self, ctx):
        self.pending = ctx.d._input_schedule_bound()
        self.minimum_ns = 0

    def admit(self, verb, params):
        if verb == 'run':
            if params['guest_ms'] * 1_000_000 <= self.minimum_ns:
                raise ValueError('QEMU run is too short to finish the scheduled key release')
            self.pending = False
            self.minimum_ns = 0
        elif verb in ('session-press', 'session-save', 'session-restore', 'session-click', 'sample-contexts'):
            if self.pending:
                raise ValueError('A QEMU key is pending. Advance the guest before ' + verb)
            if verb == 'session-press':
                from .qemu_keyboard_press import _plan

                press = _plan(params['key'], params.get('modifiers', ()), 40, 40)
                self.minimum_ns = sum(item['delay-ns'] for item in press['steps'])
                self.pending = True
