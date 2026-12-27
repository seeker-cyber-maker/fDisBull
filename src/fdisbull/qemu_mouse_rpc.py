"""Stopped mode 13h DOS client calls backed by live CuteMouse observations."""
from .debug_errors import DebuggerError
from .qemu_input import _close_input_failure
from .qemu_video_frame_state import _refuse


STATE = 'input.mouse.state'
MOVE = 'input.mouse.move'
BUTTON = 'input.mouse.button'
METHODS = (STATE, MOVE, BUTTON)
CHANGES = frozenset((MOVE, BUTTON))
_MASK = {'left': 1, 'right': 2, 'middle': 4}


def available(capabilities, machine):
    """Describe profile support. Driver installation is verified at the stop."""
    if not (capabilities.get('video_frame_state_observe') and machine.get('boot_device') == 'floppy'):
        return []
    return list(METHODS) if capabilities.get('physical_input') else [STATE]


def require_int33(session, *, motion):
    """Check the selected launch profile. Actual driver state is checked at the stop."""
    vm = getattr(session, 'vm', None)
    if (getattr(session, 'backend_id', None) != 'qemu-dos'
            or (MOVE if motion else STATE) not in available(
                getattr(session, 'capabilities', {}), getattr(vm, 'machine_configuration', {}))):
        raise ValueError('INT33 mouse access requires the native QEMU DOS virtual/precise floppy profile')


def _validate(method, params):
    if method == STATE:
        if params:
            raise ValueError('input.mouse.state accepts only the optional session_id')
        return
    for field, bits in (('mode_id', 53), ('frame_id', 64)):
        if type(params.get(field)) is not int or not 0 < params[field] < 1 << bits:
            raise ValueError('Positioned mouse RPC requires a current ' + field)
    if method == MOVE:
        if type(params.get('step_toward', False)) is not bool:
            raise ValueError('INT33 step_toward must be boolean')
        if (set(params) - {'mode_id', 'frame_id', 'x', 'y', 'step_toward'}
                or type(params.get('x')) is not int or type(params.get('y')) is not int
                or not 0 <= params['x'] < 320 or not 0 <= params['y'] < 200):
            raise ValueError('input.mouse.move requires one 320x200 source pixel')
    elif (set(params) - {'mode_id', 'frame_id', 'pressed', 'button'}
          or type(params.get('pressed')) is not bool
          or params.get('button', 'left') not in ('left', 'right')):
        raise ValueError('input.mouse.button requires pressed and a left or right button')


def _mouse(observed, state):
    owned = pending = 0
    for item in state['leases'].values():
        if item['device'] != 'mouse':
            continue
        bit = _MASK[item['button']]
        if item['make'] != 'python_pending':
            owned |= bit
        if item['release'] is not None:
            pending |= bit
    x, y = observed['position']
    return dict(x=x, y=y, source_pixel=[x // 2, y],
                min_x=observed['minimum'][0], min_y=observed['minimum'][1],
                max_x=observed['maximum'][0], max_y=observed['maximum'][1],
                buttons=observed['buttons'], owned_buttons=owned,
                pending_release_buttons=pending, release_pending=bool(pending))


def mouse_rpc(session, method, params):
    """The parent control lock and deadline cover observation and one enqueue."""
    _validate(method, params)
    reader = session._dos_control_reader
    vm = reader.vm
    if method not in available(session.capabilities, vm.machine_configuration):
        raise ValueError('Mouse RPC requires the native virtual/precise DOS floppy profile')
    reader.stopped()
    state = session._input_storage()
    if not state['valid']:
        raise ValueError('Invalid mouse input owner')
    observed = session.observe_int33_mouse()
    reader.check()
    raster = observed['raster']
    if (observed['complete'] is not True or observed['run'] != session.run_id
            or observed['runtime_epoch'] != session._runtime_epoch
            or observed['checkpoint_epoch'] != session._checkpoint_epoch
            or raster['session_id'] != session.session_id
            or getattr(vm, '_physical_input', None) is not state or not state['valid']):
        raise DebuggerError('Inconsistent DOS mouse observation owner')
    reply = dict(mode_id=raster['mode_id'], frame_id=raster['frame_id'], observation=observed,
                 mouse=_mouse(observed, state), mouse_stage='stopped driver observation',
                 coordinate_space='guest_frame_pixels', guest_consumed=None)
    if method == STATE:
        return dict(vm.session_revision.snapshot(), **reply)
    if params['mode_id'] != raster['mode_id']:
        _refuse('stale_mode', 'STALE_MODE: Requested mouse mode is no longer retained')
    if params['frame_id'] != raster['frame_id']:
        _refuse('stale_frame', 'STALE_FRAME: Requested mouse frame is no longer retained')

    selector = dict(stream=raster['stream'], frame_id=raster['frame_id'])
    if method == MOVE:
        result = session.mouse_move_int33(params['x'], params['y'],
                                          step_toward=params.get('step_toward', False), **selector)
    else:
        button = params.get('button', 'left')
        if params['pressed']:
            result = session.mouse_button_down_int33(*reply['mouse']['source_pixel'], button=button, **selector)
        else:
            alias = state.get('dos_mouse_buttons', {}).get(button)
            if not alias or alias[0] != session._runtime_epoch:
                raise ValueError('No matching DOS mouse button press in this process epoch')
            lease = state['leases'].get(alias[1])
            if (not lease or lease.get('device') != 'mouse' or lease.get('button') != button
                    or lease.get('release') is not None or lease.get('make') == 'python_pending'):
                raise ValueError('The owned mouse button must be dispatched and held before release')
            result = session.mouse_button_up(alias[1])

    try:
        reader.check()
        if getattr(vm, '_physical_input', None) is not state or not state['valid']:
            raise DebuggerError('Lost the original DOS mouse input owner')
        if method == BUTTON and params['pressed']:
            token = result['lease']
            lease = state['leases'][token]
            if lease['device'] != 'mouse' or lease['button'] != button:
                raise DebuggerError('Mouse press differs from selected button')
            state.setdefault('dos_mouse_buttons', {})[button] = (session._runtime_epoch, token)
        delivery = 'already_at_target' if result['delivery'] == 'already_at_target' else 'queued'
        reply.update(accepted=True, delivery=delivery, native_result=result,
                     mouse=_mouse(observed, state), pending_edges=len(state['pending']))
        return dict(vm.session_revision.snapshot(), **reply)
    except BaseException as error:
        _close_input_failure(session, error, 'Uncertain DOS mouse action', vm=vm)
        raise
