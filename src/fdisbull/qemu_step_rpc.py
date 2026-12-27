"""One synchronous DOS stepping request under the execution dispatcher's lock."""
from copy import deepcopy

from .debug_errors import DebuggerError
from .qemu_session_revision import session_revision
from .qemu_register_rpc import projected_registers
from .qemu_step_over import KEYBOARD_READ_MODEL, _advanced_keyboard, _native_stop, interrupt_profile


def _user_breakpoint(session, native):
    # A private return trap may share a PC with a public breakpoint. Never pick
    # one ID from an ambiguous stop, or promote a hook's backing alias.
    ids = native.get('breakpoints')
    if type(ids) is not list or len(ids) != 1 or type(ids[0]) is not str:
        return None
    identifier = ids[0]
    if (identifier == getattr(session, '_return_breakpoint', None)
            or any(hook['breakpoint_id'] == identifier
                   for hook in getattr(session, '_qemu_hooks', {}).values())
            or not _native_stop(native, 'breakpoint', ids)):
        return None
    alias = session.breakpoints.get(identifier)
    if (alias and alias.get('owner') == 'user' and alias.get('access') == 'x'
            and native['registers'].get('linear_pc') == hex(alias['address'])):
        return identifier
    return None


def stop_reason(session, native):
    reason = dict(kind=native['outcome'])
    stop = native['session']['stop_reason']
    if stop.get('address') is not None:
        reason['address'] = dict(space='linear', offset=stop['address'])
    if 'consumed_breakpoint' in native:
        # Step-over copies its native event after the user alias has gone.
        # Only re-project the detached stop already recorded by this owner.
        from .qemu_execution_rpc import control_lifetime
        saved = getattr(session, '_last_dos_stop', None)
        receipt = native['consumed_breakpoint']
        if (reason['kind'] != 'breakpoint' or saved is None or saved[0] != control_lifetime(session)
                or type(receipt) is not dict or saved[1].get('consumed_breakpoint') != receipt
                or native['session']['state'] != 'stopped' or stop.get('classification_complete', True) is not True
                or receipt['native_reply'] != stop.get('native_reply')
                or receipt['breakpoint_ids'] != native['breakpoints']
                or receipt['breakpoint_ids'] != stop['breakpoint_ids']
                or stop.get('breakpoint_id') != saved[1].get('breakpoint_id')
                or receipt['address'] != stop['address'] or receipt['address'] != native['registers']['linear_pc']
                or stop['kind'] != 'breakpoint' or native.get('timed_out') is not False):
            raise DebuggerError('One-shot breakpoint differs from the observed DOS stop')
        return deepcopy(saved[1])
    if reason['kind'] == 'breakpoint':
        identifier = _user_breakpoint(session, native)
        if identifier is not None:
            reason['breakpoint_id'] = identifier
    elif (reason['kind'] == 'watchpoint' and stop['kind'] == 'watchpoint'
          and stop.get('watched_address') is not None and stop.get('watch_access') in ('r', 'w', 'rw')):
        # The machine also reports coincident execution controls at this PC.
        # Retain only public data aliases that cover the reported access.
        watched = int(stop['watched_address'], 16)
        hooks = {item['breakpoint_id'] for item in getattr(session, '_qemu_hooks', {}).values()}
        ids = []
        for identifier in stop['breakpoint_ids']:
            alias = session.breakpoints.get(identifier)
            if (identifier not in hooks and alias and alias.get('owner') == 'user'
                    and alias['access'] == stop['watch_access']
                    and alias['address'] <= watched < alias['address'] + alias['length']):
                ids.append(identifier)
        reason.update(watched_address=stop['watched_address'], watch_access=stop['watch_access'],
                      breakpoint_ids=ids)
        if len(ids) == 1:
            alias = session.breakpoints[ids[0]]
            if alias['length'] > 1:
                # The system stub reports the watchpoint base (vaddr).
                # A matching range cannot identify a byte or access width.
                reason.update(watch_range=dict(start=hex(alias['address']), length=alias['length']),
                              access_address=None, access_length=None)
    return reason


def _verified_read(result, response):
    """Corroborate the buffered word against the original stop, without another read."""
    queue = result['before']['interrupt'].get('keyboard')
    after = result.get('after')
    expected = _advanced_keyboard(queue)
    if expected is None or type(after) is not dict or response.get('register_projection') != 'real16':
        return False
    observed = after.get('keyboard')
    expected.update(consumed_word=queue['front_word'], returned_ax=queue['legacy_ax'])
    return (type(observed) is dict and observed == expected
            and all(type(observed[k]) is type(v) for k, v in expected.items())
            and all(type(word) is int for word in observed.get('remaining_words', []))
            and int(response['registers']['general']['eax'], 16) & 0xffff == queue['legacy_ax'])


def _verified_over(result, native, response):
    from .qemu_step_transfer import MODEL as TRANSFER_MODEL, verified
    from . import qemu_step_loop
    if result['kind'] != result['before'].get('kind'):
        return False
    if result['kind'] == 'loop' or result.get('model') == qemu_step_loop.MODEL or 'loop' in result['before']:
        return (qemu_step_loop.verified(result, response) and result['control']['released'] is True
                and _native_stop(native, 'breakpoint', [result['control']['breakpoint_id']]))
    if result['kind'] == 'transfer' or result.get('model') == TRANSFER_MODEL or 'transfer' in result['before']:
        return _native_stop(native, 'step', []) and verified(result, response)
    if result['kind'] == 'native-step':
        return _native_stop(native, 'step', [])
    control = result.get('control')
    if not isinstance(control, dict):
        return False
    if result['kind'] == 'interrupt':
        profile = interrupt_profile(result['before']['interrupt'])
        if profile != (result.get('model'), control.get('owner')):
            return False
        if profile[0] == KEYBOARD_READ_MODEL and not _verified_read(result, response):
            return False
    elif result['kind'] != 'call':
        return False
    return (control.get('released') is True and control.get('breakpoint_id')
            and _native_stop(native, 'breakpoint', [control['breakpoint_id']]))


def step_rpc(session, params):
    """Project the first native stop without polling, rerunning or reading a later CPU."""
    if (type(params) is not dict or set(params) != {'mode'}
            or type(params['mode']) is not str or params['mode'] not in ('into', 'over')):
        raise ValueError('execution.step requires only mode=into or mode=over')
    mode = params['mode']
    vm = session.vm
    revision = session_revision(vm)
    result = session.step(mode=mode)
    try:
        if session.vm is not vm or session_revision(vm) is not revision:
            raise DebuggerError('QEMU step session owner changed')
        native = result['native_result'] if mode == 'over' else result
        state = native['session']
        stop = state['stop_reason']
        outcome = native['outcome']
        registers = native['registers']
        if (type(outcome) is not str or not outcome or result['outcome'] != outcome
                or type(native['timed_out']) is not bool or result['timed_out'] is not native['timed_out']
                or state['state'] not in ('stopped', 'closed', 'exited')
                or not isinstance(stop, dict) or not stop.get('kind')
                or registers is not None and not isinstance(registers, dict)):
            raise DebuggerError('QEMU step lacks a consistent native observation')
        if outcome == 'step' and (not _native_stop(native, 'step', [])
                                  or not registers.get('registers')):
            raise DebuggerError('QEMU step lacks a classified native step stop')
        # Hooks, scheduler stops and guest returns can supersede a lower-level
        # trap. Keep its original reason and all alias IDs in native_result.
        reason = stop_reason(session, native)
        guest_exit = outcome in ('guest_exit', 'guest_tsr')
        if guest_exit:
            process = native['process']
            termination = stop.get('guest_exit')
            resident = outcome == 'guest_tsr'
            if (stop.get('kind') != outcome or not isinstance(termination, dict)
                    or termination.get('resident') is not resident
                    or process['state'] != ('resident' if resident else 'exited')
                    or process['termination'] != termination
                    or process['capture_epoch'] != session._runtime_epoch):
                raise DebuggerError('QEMU step lacks DOS return evidence')
            # The helper's current PC and registers belong to the parent.
            reason = dict(kind=outcome, guest_exit=deepcopy(stop['guest_exit']))
            registers = None
        identity = revision.snapshot()
        response = dict(context='machine', mode=mode, state='exited' if guest_exit else state['state'], **identity,
                        outcome=outcome, timed_out=native['timed_out'], stop_reason=reason,
                        registers=None if registers is None else dict(deepcopy(registers), **identity),
                        native_result=result)
        if registers is not None:
            # A step has already executed. Never retry or fetch a later CPU
            # merely to fill an unavailable legacy register projection.
            try:
                projection = projected_registers(registers, session=session)
            except DebuggerError:
                response['register_projection'] = 'native-only'
            else:
                projection.pop('native_result')
                response['registers'].update(projection)
                response['register_projection'] = 'real16'
        if mode == 'over':
            complete = result['step_over_completed']
            if type(complete) is not bool or complete and not _verified_over(result, native, response):
                raise DebuggerError('QEMU step-over has inconsistent completion evidence')
            response['step_over_completed'] = complete
        return response
    except (KeyError, TypeError, AttributeError) as cause:
        error = DebuggerError('QEMU step returned incomplete native evidence')
        error.result = result
        raise error from cause
    except DebuggerError as error:
        error.result = result
        raise
