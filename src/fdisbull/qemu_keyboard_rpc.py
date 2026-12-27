"""Stopped local keyboard calls for a selected QEMU DOS process."""
from copy import deepcopy
import re

from .debug_errors import DebuggerError
from .qemu_input import _close_input_failure, _key
from .qemu_keyboard_press import validate_keyboard_press_parameters
from .qemu_keyboard_type import validate_keyboard_type_parameters


STATE = 'input.keyboard.state'
DOWN = 'input.keyboard.down'
UP = 'input.keyboard.up'
PRESS = 'input.keyboard.press'
TYPE = 'input.keyboard.type'
FRAME_EDGES = 'input.keyboard.frame_edges'
METHODS = (STATE, DOWN, UP, PRESS, TYPE, FRAME_EDGES)
CHANGES = frozenset(METHODS[1:])


def available(capabilities):
    methods = [STATE]
    if capabilities.get('physical_input'):
        methods.extend((DOWN, UP))
        if capabilities.get('virtual_keyboard_press'):
            methods.append(PRESS)
        if capabilities.get('virtual_keyboard_type'):
            methods.append(TYPE)
    if capabilities.get('frame_key_ownership'):
        methods.append(FRAME_EDGES)
    return methods


def _parameters(method, params):
    if method == STATE:
        if params:
            raise ValueError('input.keyboard.state accepts only the optional session_id')
        return {}
    if method == FRAME_EDGES:
        from .debug_timeline import validate_edges
        if set(params) != {'edges'}:
            raise ValueError('Frame input requires just the edges array')
        validate_edges(params['edges'])
        return [dict(key=_key(edge['key'])[0], pressed=edge['pressed']) for edge in params['edges']]
    if method in (DOWN, UP):
        expected = {'lease', 'key'} if method == DOWN else {'lease'}
        if (set(params) != expected or type(params['lease']) is not str
                or not re.fullmatch('[0-9a-f]{32}', params['lease'])):
            raise ValueError('Expected a 32-digit lowercase hexadecimal keyboard lease and exact fields')
        if method == DOWN:
            _key(params['key'])
        return params
    key = 'text' if method == TYPE else 'key'
    if key not in params or set(params) - {key, 'modifiers', 'hold_ms', 'gap_ms'}:
        raise ValueError('Expected a keyboard ' + key + ' and optional timing fields')
    modifiers = params.get('modifiers', '')
    if type(modifiers) is not str:
        raise ValueError('Keyboard RPC modifiers require comma-separated names')
    arguments = {k: v for k, v in params.items() if k != 'modifiers'}
    if method == TYPE:
        if modifiers:
            raise ValueError('Text cannot include keyboard modifiers')
        validate_keyboard_type_parameters(**arguments)
    else:
        arguments['modifiers'] = modifiers.split(',') if modifiers else []
        validate_keyboard_press_parameters(**arguments)
    return arguments


def _summary(state):
    # Pending timed edges can be cancelled at a stop. Host queue occupancy
    # and confirmed makes are observable. No remaining wall time is implied.
    pending = sum(item['event']['type'] == 'key' for item in state['pending'])
    held = sum(item['device'] == 'keyboard' and item['make'] != 'python_pending'
               for item in state['leases'].values())
    result = deepcopy(state.get('keyboard', {}))
    result.update(pending_events=pending, owned_keys=held, queued_guest_ms=None if pending else 0)
    return result


def keyboard_rpc(session, method, params):
    """Use the original stopped control owner, existing queue and native input paths."""
    args = _parameters(method, params)
    if method not in available(session.capabilities):
        raise ValueError('Selected QEMU profile cannot supply ' + method)
    reader = session._dos_control_reader
    reader.stopped()
    vm = reader.vm
    epoch = session._runtime_epoch
    state = session._input_storage()
    if not state['valid']:
        raise ValueError('QEMU keyboard owner is invalid')
    if method == STATE:
        result = session.keyboard_state()
        reader.check()
        if (getattr(vm, '_physical_input', None) is not state or not state['valid']
                or result['session_id'] != state['session_id']):
            raise DebuggerError('QEMU keyboard observation lost its input owner')
        return dict(vm.session_revision.snapshot(), keyboard=_summary(result), native_result=result,
                    guest_consumed=None)

    # Client names and VM lease tokens have separate lifetimes. A direct
    # Python hold must never be releasable by an RPC alias.
    if method in (DOWN, UP):
        alias = args['lease']
        aliases = {key: token for key, token in state.get('dos_keyboard_aliases', {}).items()
                   if token in state['leases']}
        name = epoch + ':' + alias
        if method == DOWN:
            if name in aliases:
                raise ValueError('DOS keyboard lease is already owned')
            result = session.keyboard_key_down(args['key'])
        else:
            if name not in aliases:
                raise ValueError('Unknown, consumed or unrelated DOS keyboard lease')
            result = session.keyboard_key_up(aliases[name])
    elif method == FRAME_EDGES:
        # This is the single dispatcher for the native batch and its
        # history journal. It checks the actual PS/2 capacity and ownership.
        result = session.frame_inputs(args)
    elif method == PRESS:
        result = session.keyboard_press(**args)
    else:
        result = session.keyboard_type(**args)

    # Once accepted, a failed readback cannot be retried as another make.
    try:
        reader.check()
        if getattr(vm, '_physical_input', None) is not state or not state['valid']:
            raise DebuggerError('QEMU keyboard action lost its input owner')
        if method == FRAME_EDGES:
            # Frame holds are distinct from the queued make/break leases.
            # Project the accepted receipt without another device request.
            keyboard = _summary(state)
            keyboard.update(frame_keys=list(result['held']),
                            frame_edge_capacity=result['native']['edge-capacity'])
            return dict(vm.session_revision.snapshot(), keyboard=keyboard, accepted=True,
                        delivery='hardware_edges_at_paused_boundary', guest_consumed=None,
                        native_result=result)
        if method == DOWN:
            token = result['lease']
            lease = state['leases'][token]
            if lease['device'] != 'keyboard' or lease['key'] != _key(args['key'])[0]:
                raise DebuggerError('DOS keyboard make differs from request')
            aliases[name] = token
            state['dos_keyboard_aliases'] = aliases
        elif method == UP and state['leases'][aliases[name]]['release'] is None:
            raise DebuggerError('DOS keyboard release lacks a pending edge')
        reply = dict(vm.session_revision.snapshot(), keyboard=_summary(state),
                     accepted=True, delivery='queued', guest_consumed=None, native_result=result)
        if method in (DOWN, UP):
            reply.update(lease=alias, key=result['key'])
        return reply
    except BaseException as error:
        _close_input_failure(session, error, 'Uncertain DOS keyboard action', vm=vm)
        raise
