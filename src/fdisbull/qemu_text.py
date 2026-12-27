"""Stopped projections and one physical action per native request.

The request-local facade offers witnessed key presses and physical scene
clicks. Positioning needs an explicit opt-in. Generic workflow callbacks stay
off the public machine.
"""
from contextlib import contextmanager
import hmac
from pathlib import Path
import secrets
import time

from .debug_errors import DebuggerError
from .operation_budget import request_deadline
from .progressive_scenes import ProgressiveSceneSessionMixin, RUNTIME_WORKFLOW, _encoded, _text
from .qemu_scene_act import _action_scope, _clear_input, _same_clock
from .qemu_scenes import _admit, _identity, preflight
from .qemu_spatial_policy import _context, _policy_scope, _state
from .runtime_scene_actions import workflow_slice_ms
from .scenes import SceneHandle
from .text_projection import RUNTIME_PROJECTION, TextProjectionHandle


def _frame_identity(check):
    frame = check['frame']
    return {key: frame.get(key) for key in
            ('source', 'session_id', 'frame_identity', 'mode_id', 'frame_id', 'state_revision')}


def _positioned(session, scene, target, check=None, *, timeout_ms=None, position_cursor=False):
    """Admit a single named physical click without moving the cursor."""
    from .qemu_coordinate_click import validate_coordinate_click
    from .qemu_int33_mouse_control import _stopped_target
    from .qemu_scene_interaction import _BoundScene, _click_reserve, _pending, _ready
    from .qemu_wait import validate_qemu_wait_session

    if not session.capabilities.get('scene_click') or not target:
        raise ValueError('Expected a named native scene click')
    bound = _BoundScene(session, scene, timeout_ms or 60000)
    selected = bound.handle._object(target)
    action = selected['action']
    if (bound.handle.revision != scene or selected['id'] != target or action['kind'] != 'click'
            or selected['guest_ms'] * 1_000_000 < _click_reserve(selected)):
        raise ValueError('Expected a positioned scene click within its guest budget')
    _clear_input(session, bound.owner, initialize=False)
    validate_qemu_wait_session(session)
    observed, clock = bound.observe(target)
    if (_pending(session, clock) or not _ready(observed, None)
            or observed['complete'] is not True):
        raise ValueError('Positioned scene click requires a ready object and a new outcome')
    if check is not None and (check['scene_revision'] != scene or check['manifest_sha256'] != bound.pin[1]
            or _frame_identity(check) != _frame_identity(observed)
            or not _same_clock(check['workflow_clock'], clock)):
        raise ValueError('Workflow recognition and input require the same stopped raster')
    frame = observed['frame']
    selection = {k: frame[k] for k in ('session_id', 'mode_id', 'frame_id')}
    x, y = selected['point']
    validate_coordinate_click(x, y, delivery='observed-int33', button=action.get('button', 'left'),
                              hold_ms=action.get('hold_ms', 80), **selection)
    if position_cursor:
        from .qemu_scene_interaction import _motion_plan
        cursor = _motion_plan(bound, selected, selection)
    else:
        cursor, position = _stopped_target(session, x, y, frame['frame_identity']['stream'],
                                           frame['frame_id'], bound.remaining())
        if cursor['position'] != position:
            raise ValueError('Workflow needs the cursor already on its stopped raster target')
    if (any(cursor['raster'][k] != v for k, v in selection.items())
            or cursor['raster']['stream'] != frame['frame_identity']['stream']
            or cursor['clock']['epoch'] != clock['epoch']
            or cursor['clock']['virtual_ns'] != clock['virtual_ns']
            or not _same_clock(clock, session.clock_observe())):
        raise ValueError('Workflow cursor and recognized raster differ')
    bound.stable()
    return bound, selected, selection


def _offered(bridge, contract, check):
    if (contract['kind'] != 'scene' or not bridge.native.capabilities.get('scene_click')
            or check.get('status') != 'matched'
            or any(d['status'] != 'resolved' for d in contract['dependencies'])):
        return False
    try:
        _positioned(bridge.native, contract['scene_revision'], contract['object_id'], check,
                    position_cursor=bridge.position_cursor)
    except (ValueError, DebuggerError):
        # A frame can remain readable when the guest driver, cursor or action
        # is ineligible. Never turn a passive listing into a pointer motion.
        bridge.stable()
        return False
    return True


class _Scene:
    def __init__(self, bridge, revision):
        self.bridge, self.revision = bridge, revision
        self.info = bridge.project.debug_scene_info(revision, version=bridge.version['id'])
        if self.info['id'] != revision:
            raise ValueError('Workflow scene revision changed')

    def check(self, object=None):
        bridge, session = self.bridge, self.bridge.native
        bridge.stable()
        if self.info['definition']['format'] == 'fdisbull-scene-1':
            preflight(session, self.revision, object=object, allow_frame_wait=True)
            handle = SceneHandle(session, self.revision)
            # Avoid diagnostic screenshots and popup input during recognition.
            clock = session.clock_observe() if session.capabilities.get('scene_click') else None
            result = handle._observe(object)
            if clock is not None:
                if not _same_clock(clock, session.clock_observe()):
                    raise ValueError('Workflow frame recognition crossed a stopped clock')
                result['workflow_clock'] = {k: clock.get(k) for k in ('epoch', 'virtual_ns', 'counter')}
            if bridge.publish:
                result = handle._store(result)
            self.checked = result
        else:
            result = session.scene_check(self.revision, object=object)
        bridge.stable()
        if (result['scene_revision'] != self.revision or result['manifest_sha256'] != self.info['sha256']
                or result['object_id'] != object):
            raise ValueError('Workflow observation differs from pinned scene or object')
        return result

    def act(self, target, **options):
        bridge = self.bridge
        if self.info['definition']['format'] == 'fdisbull-scene-1':
            return self._click(target, **options)
        if self.info['definition']['format'] != 'fdisbull-scene-3':
            raise ValueError('QEMU workflow input requires scene-3')
        # Text dispatch checks every context after the workflow's own check.
        # Rehash once more after that last recognition, before issuing input.
        if hasattr(bridge, 'text_workflow'):
            bridge.active_workflow._fresh()
        bridge.stable()
        info = bridge.project.debug_scene_info(self.revision, version=bridge.version['id'])
        if info['sha256'] != self.info['sha256'] or info['id'] != self.revision:
            raise ValueError('Workflow scene changed before dispatch')
        interval = workflow_slice_ms(info, target)
        # Invalidate previously issued tokens even on an uncertain first stop.
        bridge.native._text_generation = getattr(bridge.native, '_text_generation', 0) + 1
        return bridge.native.scene_act(self.revision, target, slice_ms=interval, **options)

    def _click(self, target, *, timeout_ms=None):
        from .qemu_scene_interaction import _dispatch_click

        bridge, check = self.bridge, self.checked
        if (target != check['object_id'] or check.get('initial_outcome') is not False
                or check.get('complete') is not True or check['status'] != 'matched'):
            raise ValueError('Expected a fresh, ready scene click')
        if hasattr(bridge, 'text_frame') and bridge.text_frame != _frame_identity(check):
            raise ValueError('Text selection differs from the workflow raster')
        bridge.stable()
        bound, selected, selection = _positioned(bridge.native, self.revision, target, check,
                                                 timeout_ms=timeout_ms, position_cursor=bridge.position_cursor)

        def authorize(observed, clock, *, initial):
            # The first effect must start at the recognized frame. The
            # positioning loop verifies each newer raster and clock at the
            # end of the corresponding packet, before another input.
            if initial and (observed['frame']['frame_identity'] != check['frame']['frame_identity']
                            or not _same_clock(clock, check['workflow_clock'])):
                raise ValueError('Workflow raster changed before input')
            bridge.active_workflow._fresh()
            bridge.stable()
            if not _same_clock(clock, bridge.native.clock_observe()):
                raise ValueError('Workflow clock changed before input')
            if initial:
                bridge.native._text_generation = getattr(bridge.native, '_text_generation', 0) + 1

        return _dispatch_click(bound, selected, selection, 100, False, bridge.position_cursor,
                               workflow_check=authorize)


class _Bridge(ProgressiveSceneSessionMixin):
    def __init__(self, native, seed, deadline, *, publish=True, position_cursor=False):
        self.native, self.seed, self.deadline = native, seed, deadline
        self.publish, self.position_cursor = publish, position_cursor
        self.project, self.version, self.run_id = native.project, native.version, native.run_id
        self._runtime_epoch = native._runtime_epoch
        self._spatial_mode, self._fair_play = _state(native)
        self._allow_assisted_travel = False

    def _workflow_guard(self):
        if time.monotonic() >= self.deadline:
            raise TimeoutError('QEMU workflow deadline expired')

    def stable(self):
        self._workflow_guard()
        if (_identity(self.native) != self.seed
                or _state(self.native) != (self._spatial_mode, self._fair_play)):
            raise ValueError('Workflow owner, policy or capture epoch changed')
        # Also rejects active layers, task views and mixed source identities.
        _admit(self.native)

    def workflow(self, workflow, *, resource_root):
        self.active_workflow = super().workflow(workflow, resource_root=resource_root)
        if self.position_cursor and (self.active_workflow.info['definition']['format'] == RUNTIME_WORKFLOW
                                     or not self.native.capabilities.get('scene_click')):
            raise ValueError('position_cursor requires a native frame workflow with scene_click')
        return self.active_workflow

    def scene(self, revision):
        return _Scene(self, revision)

    def projection(self, projection, resource_root):
        handle = _Projection(self, projection, resource_root)
        self.text_workflow = True
        if not hasattr(self.native, '_projection_secret'):
            self.native._projection_secret = secrets.token_bytes(32)
        # A restore can recreate the same board within the same run. A new
        # context token must not make an old target or inventory ID usable.
        channel = [handle.info['id'], str(Path(resource_root).resolve()),
                   self.native._runtime_lifetime()]
        if self.position_cursor:
            channel.append('position_cursor')
        handle.secret = hmac.digest(self.native._projection_secret, _encoded(channel), 'sha256')
        return handle


class _Projection(TextProjectionHandle):
    def _context_identity(self, check):
        if self.info['definition']['format'] != RUNTIME_PROJECTION:
            if super()._context_identity(check) is None:
                return None
            return dict(raster=_frame_identity(check), clock=check.get('workflow_clock'),
                        generation=getattr(self.session.native, '_text_generation', 0))
        if check.get('capture_context_verified') is not True:
            return None
        context = check['observation_context']
        clock = context['clock']
        # Sequence is a read count, not a change of guest state.
        return dict(epoch=context['capture_epoch'], address=context['address_context'],
                    clock_epoch=clock['epoch'], virtual_ns=clock['virtual_ns'],
                    counter=clock['before']['counter'],
                    generation=getattr(self.session.native, '_text_generation', 0))

    def _read(self):
        result = super()._read()
        if result is None:
            return None
        observation, _, mapping, check = result
        runtime = self.info['definition']['format'] == RUNTIME_PROJECTION
        if runtime:
            # Bind live witnesses even if a binding name is later reused.
            context = observation['context']
            context['token'] = self._opaque([context['token'], check['manifest_sha256'],
                [(c['binding'], c['offset'], c['length'], c['hex']) for c in check['memory_captures']]])
        else:
            self.session.text_frame = _frame_identity(check)
        candidates = {}

        def available(binding):
            name = binding['action']
            if name not in candidates:
                contract = self.workflow._action(name)
                if runtime:
                    candidates[name] = all(d['status'] == 'resolved' for d in contract['dependencies'])
                else:
                    candidates[name] = _offered(self.session, contract, check)
            return candidates[name]

        for obj in observation['objects'] + observation['inventory']:
            target = mapping[obj['id']]
            availability = check['objects'][target['scene_object']]
            ready = availability['ready'] is True and availability['enabled'] is True
            target['bindings'] = [b for b in target['bindings'] if ready and available(b)]
            obj['verbs'] = list(dict.fromkeys(b['verb'] for b in target['bindings']))
        self.session.stable()
        return result


@contextmanager
def _request(session, operation, name, timeout_ms=10000, *, position_cursor=False):
    _text(name, 'Workflow or projection')
    if type(position_cursor) is not bool:
        raise ValueError('position_cursor must be boolean')
    if type(timeout_ms) is not int or not 1 <= timeout_ms <= 60000:
        raise ValueError('Workflow timeout_ms must be an integer in 1..60000')
    deadline = request_deadline(session, timeout_ms)
    owner, seed = session.vm, _identity(session)
    options = {'position_cursor': True} if position_cursor else {}
    with _action_scope(session, owner, seed, deadline, (name,), options, operation=operation) as deadline:
        if getattr(session, '_qemu_workflow_active', False):
            raise ValueError('QEMU workflow request already active')
        session._qemu_workflow_active = True
        try:
            with _policy_scope(session):
                bridge = _Bridge(session, seed, deadline, position_cursor=position_cursor)
                bridge.stable()
                _context(session)
                session._runtime_paused()
                bridge.stable()
                yield bridge
        finally:
            session._qemu_workflow_active = False


class QemuTextMixin:
    def workflow_observe(self, workflow, *, resource_root, action=None, research_context=None,
                         position_cursor=False):
        if action is not None: _text(action, 'Action')
        if research_context is not None: _text(research_context, 'Research context')
        with _request(self, 'workflow_observe', workflow, position_cursor=position_cursor) as bridge:
            handle = bridge.workflow(workflow, resource_root=resource_root)
            result = handle.observe(action, context=research_context)
            result['input_profile'] = None
            if handle.info['definition']['format'] == RUNTIME_WORKFLOW:
                result['input_profile'] = 'scene-3'
            elif action is not None and _offered(bridge, result['action'], result['observation']):
                result['input_profile'] = 'scene-1-motion-click' if position_cursor else 'scene-1-positioned-click'
            bridge.stable()
            return result

    def workflow_act(self, workflow, action, *, resource_root, timeout_ms=None, position_cursor=False):
        _text(action, 'Action')
        budget = 60000 if timeout_ms is None else timeout_ms
        with _request(self, 'workflow_act', workflow, budget, position_cursor=position_cursor) as bridge:
            handle = bridge.workflow(workflow, resource_root=resource_root)
            if (handle.info['definition']['format'] != RUNTIME_WORKFLOW
                    and not self.capabilities.get('scene_click')):
                raise ValueError('QEMU workflow input requires workflow-2 or a positioned native scene click')
            return handle.act(action, timeout_ms=timeout_ms)

    def text_observe(self, projection, *, resource_root, position_cursor=False):
        with _request(self, 'text_observe', projection, position_cursor=position_cursor) as bridge:
            return bridge.projection(projection, resource_root).observe()

    def text_act(self, projection, request, *, resource_root, position_cursor=False):
        if (not isinstance(request, dict) or set(request) - {'target', 'item', 'context_token', 'verb'}
                or any(not isinstance(request.get(k), str) or not 1 <= len(request[k]) <= 256
                       for k in ('target', 'context_token', 'verb'))
                or request.get('item') is not None and (not isinstance(request['item'], str)
                                                        or not 1 <= len(request['item']) <= 256)):
            raise ValueError('Invalid QEMU text action request')
        with _request(self, 'text_act', projection, 60000, position_cursor=position_cursor) as bridge:
            handle = bridge.projection(projection, resource_root)
            if (handle.info['definition']['format'] != RUNTIME_PROJECTION
                    and not self.capabilities.get('scene_click')):
                raise ValueError('QEMU text input requires projection-2 or a positioned native scene click')
            return handle.act(request)
