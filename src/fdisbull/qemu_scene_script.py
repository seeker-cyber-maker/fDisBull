"""Preflight and terminal conditions for composed QEMU DOS scene routes.

Keep inputs literal except opaque identifiers from the same script's text view.
The live methods retain sole authority over input and fresh scene qualification.
"""
import re

TEXT = frozenset({'text-observe', 'text-act', 'workflow-observe', 'workflow-act'})
FRAME = frozenset({'scene-navigation', 'scene-click'})
SPATIAL = frozenset({'spatial-action', 'assisted-travel'})
OPERATIONS = TEXT | FRAME | SPATIAL
ACTIONS = SPATIAL | {'text-act', 'workflow-act', 'scene-click', 'scene-act'}


def _literal(value):
    if isinstance(value, str) and value.startswith('$'):
        raise ValueError('QEMU scene route parameters must be literal except text observation IDs')
    if isinstance(value, dict):
        for child in value.values(): _literal(child)
    if isinstance(value, list):
        for child in value: _literal(child)


def _revision(value):
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{32}', value):
        raise ValueError('QEMU scene route requires a literal revision ID')


def _request(step, aliases):
    from .progressive_scenes import _text
    request = step['request']
    if (not isinstance(request, dict) or not {'target', 'context_token', 'verb'} <= request.keys()
            or request.keys() - {'target', 'context_token', 'verb', 'item'}):
        raise ValueError('Invalid text-act request')
    _text(request['verb'], 'Verb')
    _literal(request['verb'])
    token = request['context_token']
    match = re.fullmatch(r'\$([A-Za-z_][A-Za-z_0-9]*)\.context\.token', token) if isinstance(token, str) else None
    source = aliases.get(match[1]) if match else None
    if (not source or source['op'] != 'text-observe'
            or source.get('position_cursor', False) != step.get('position_cursor', False)
            or any(source[k] != step[k] for k in ('projection', 'resource_root'))):
        raise ValueError('text-act requires the same projection and root from an earlier text-observe')
    for field in ('target', 'item'):
        value = request.get(field)
        if field == 'item' and value is None: continue
        if not isinstance(value, str) or not re.fullmatch(
                rf'\${match[1]}\.(objects|inventory)\.(0|[1-9][0-9]{{0,5}})\.id', value):
            raise ValueError('Text target and item must reference object IDs from the same observation')


def _candidate_names(contexts, request):
    # Hidden objects may compress indices, but can never raise them. Exclude
    # impossible static selectors before a preceding effect, then let the
    # projection resolve the exact opaque IDs against its live observation.
    def candidates(context, reference):
        if reference is None:
            return [None]
        _, group, index, _ = reference.split('.')
        objects = [obj for obj in context['objects'] if obj['inventory'] == (group == 'inventory')]
        return objects[int(index):]

    names = set()
    for context in contexts:
        items = {obj['id'] if obj else None for obj in candidates(context, request.get('item'))}
        for obj in candidates(context, request['target']):
            names.update(binding['action'] for binding in obj['bindings']
                         if binding['verb'] == request['verb'] and binding['item'] in items)
    return names


def _check_frame_binding(bridge, projection, root, request):
    """Resolve the exact visible index without publishing a script observation."""
    from .qemu_text import _Projection
    current = _Projection(bridge, projection, root)._read()
    if current is None:
        raise ValueError('Frame text preflight needs one complete context')
    view, _, mapping, _ = current

    def resolve(reference):
        _, group, index, _ = reference.split('.')
        if int(index) >= len(view[group]):
            raise ValueError('Frame text reference is outside the visible projection')
        return mapping[view[group][int(index)]['id']]

    target = resolve(request['target'])
    item = resolve(request['item'])['id'] if request.get('item') is not None else None
    # _Projection._read has checked the driver position, raster, readiness
    # and dependencies for each offered binding. A second door with the same
    # verb cannot supply a missing binding on the requested door.
    offered = [b for b in target['bindings'] if b['verb'] == request['verb'] and b['item'] == item]
    if len(offered) != 1:
        raise ValueError('Frame text action is unavailable on the selected object')
    bridge.stable()


def _text_step(step, session, aliases):
    from .progressive_scenes import RUNTIME_WORKFLOW, _text
    from .qemu_scene_act import preflight as press
    from .runtime_scene_actions import workflow_slice_ms
    from .qemu_scenes import _identity, preflight
    from .qemu_text import _Bridge, _positioned
    from .operation_budget import request_deadline

    op, root = step['op'], step['resource_root']
    text = op.startswith('text-')
    position_cursor = step.get('position_cursor', False)
    if type(position_cursor) is not bool:
        raise ValueError('Workflow position_cursor must be a literal boolean')
    revision = step['projection' if text else 'workflow']
    _revision(revision)
    if not isinstance(root, str) or not root.strip() or '\0' in root:
        raise ValueError('Expected a literal resource_root')
    for key in ('action', 'research_context'):
        if step.get(key) is not None or key == 'action' and op == 'workflow-act':
            _text(step[key], key)
    if op == 'text-act':
        _request(step, aliases)
    if session is None: return
    bridge = _Bridge(session, _identity(session), request_deadline(session, 60000),
                     publish=False, position_cursor=position_cursor)
    bridge.stable()
    if text:
        info = session.project.debug_text_projection_info(revision, version=session.version['id'])
        if info['id'] != revision:
            raise ValueError('Projection revision differs')
        contexts = info['definition']['contexts']
        revision = info['definition']['workflow_revision']
    handle = bridge.workflow(revision, resource_root=root)
    if handle.revision != revision:
        raise ValueError('Workflow revision differs')
    handle._fresh()
    runtime = handle.info['definition']['format'] == RUNTIME_WORKFLOW
    if op.endswith('-act') and not runtime and not session.capabilities.get('scene_click'):
        raise ValueError('QEMU scripted input requires workflow-2 or a positioned native scene click')
    if text:
        for context in contexts:
            bridge._workflow_guard()
            preflight(session, context['scene_revision'], allow_frame_wait=True)
        if op == 'text-observe': return
        if not runtime:
            return _check_frame_binding(bridge, step['projection'], root, step['request'])
        names = _candidate_names(contexts, step['request'])
    else:
        if step.get('action') is None: return
        names = {step['action']}
    ready = False
    for name in sorted(names):
        bridge._workflow_guard()
        contract = handle._action(name)
        scene, target = contract['scene_revision'], contract['object_id']
        if op == 'workflow-observe':
            preflight(session, scene, object=target, allow_frame_wait=True)
            return
        if all(dep['status'] == 'resolved' for dep in contract['dependencies']):
            definition = session.project.debug_scene_info(scene, version=session.version['id'])
            if definition['id'] != scene:
                raise ValueError('Workflow scene revision changed before script admission')
            if runtime:
                press(session, scene, target, slice_ms=workflow_slice_ms(definition, target))
            else:
                if contract['kind'] != 'scene':
                    raise ValueError('Frame workflow requires a scene click')
                _positioned(session, scene, target, timeout_ms=step.get('timeout_ms'),
                            position_cursor=position_cursor)
            ready = True
    if not ready:
        raise ValueError('No matching workflow action with resolved dependencies')


def _frame(step, session):
    from .navigation_geometry import navigation_check
    from .qemu_coordinate_click import validate_coordinate_click
    from .qemu_int33_click import _DEFAULT_BUDGET_NS
    from .qemu_scene_act import _clear_input
    from .qemu_scene_interaction import _BoundScene
    from .qemu_wait import validate_qemu_wait_session
    from .runtime_scenes import validate_parameters

    scene = step['scene']
    _revision(scene)
    click = step['op'] == 'scene-click'
    if click:
        if type(step.get('position_cursor', False)) is not bool:
            raise ValueError('position_cursor must be a literal boolean')
        validate_parameters(scene, object=step['object'], compact=step.get('compact', False))
        if step['object'] is None or step.get('compact', False):
            raise ValueError('Scripted clicks require a named object and full evidence')
        if type(step.get('handle_popups', False)) is not bool:
            raise ValueError('handle_popups must be a literal boolean')
        if step.get('handle_popups') and not step.get('position_cursor'):
            raise ValueError('Scripted popup handling requires position_cursor=True')
        selection = {k: step.get(k) for k in ('delivery', 'session_id', 'frame_id', 'mode_id')}
        validate_coordinate_click(0, 0, **selection)
    else:
        point = step['point']
        if not isinstance(point, list) or len(point) != 2 or any(type(v) is not int or v < 0 for v in point):
            raise ValueError('Expected a literal navigation point')
    if session is None: return
    if not session.capabilities.get(step['op'].replace('-', '_')):
        raise ValueError('Native frame scene capability unavailable')
    bound = _BoundScene(session, scene, 5000)
    bound.stable()
    if bound.handle.revision != scene:
        raise ValueError('Frame scene revision differs')
    if not click:
        doc = bound.handle.info['definition'].get('navigation')
        if doc is None: raise ValueError('Scene has no navigation definition')
        navigation_check(doc, point, footprint=step.get('footprint'))
        return
    selected = bound.handle._object(step['object'])
    action = selected['action']
    hold = action.get('hold_ms', 80)
    if action['kind'] != 'click' or selected['guest_ms'] * 1_000_000 < hold * 1_000_000 + 2 * _DEFAULT_BUDGET_NS:
        raise ValueError('Expected a positioned click within the scene guest budget')
    validate_coordinate_click(*selected['point'], **selection, button=action.get('button', 'left'), hold_ms=hold)
    _clear_input(session, session.vm, initialize=False)
    validate_qemu_wait_session(session)
    current = session.frame_probe([])
    if any(current[key] != selection[key] for key in ('session_id', 'mode_id', 'frame_id')):
        raise ValueError('Script click requires the current retained raster')
    if step.get('handle_popups'):
        from .qemu_scene_interaction import _popup_plan
        pin = {key: selection[key] for key in ('session_id', 'mode_id', 'frame_id')}
        if _popup_plan(bound, selected, pin) is not None:
            return
    x, y = selected['point']
    if step.get('position_cursor'):
        from .qemu_scene_interaction import _motion_plan
        _motion_plan(bound, selected, selection)
    else:
        from .qemu_int33_mouse_control import _stopped_target
        cursor, target = _stopped_target(session, x, y, current['frame_identity']['stream'],
                                         current['frame_id'], bound.remaining())
        if cursor['position'] != target:
            raise ValueError('Script click requires an already positioned cursor')
    bound.stable()


def _spatial(step, session, policy):
    from .qemu_scene_act import _clear_input, preflight as press
    from .qemu_scenes import preflight
    from .qemu_spatial_actions import _action, _placement
    from .qemu_wait import validate_qemu_wait_session
    from .runtime_scene_actions import select
    from .scenes import encoded
    from .spatial_map import load_spatial_map

    if step['op'] == 'assisted-travel':
        plan = step['plan']
        _placement(plan)
        revision = plan['scene_revision']
        _revision(revision)
        if session is None: return
        if policy != ('assisted', False):
            raise ValueError('Placement requires assisted policy without fair play')
        preflight(session, revision)
        if session.project.debug_scene_info(revision, version=session.version['id'])['id'] != revision:
            raise ValueError('Placement scene revision differs')
        _clear_input(session, session.vm, initialize=False)
        validate_qemu_wait_session(session)
        from .assisted_travel import WIDTHS
        edit = plan['writes'][0]
        view = session.runtime_memory(edit['binding'], offset=edit['offset'], length=WIDTHS[edit['type']])
        if edit['offset'] < len(bytes.fromhex(view['expected_hex'])):
            raise ValueError('Placement cannot overwrite the identity witness')
        return
    if any(step.get(key) is not None for key in ('zone', 'actor_recipe', 'travel_plan')):
        raise ValueError('Physical spatial action refuses placement options')
    d, revision = step['definition'], step['map_revision']
    conditions = {} if step.get('conditions') is None else step['conditions']
    _revision(revision)
    _action(d, conditions, step.get('room_field', 'room'))
    if len(encoded([d, conditions])) > 65536 or d['map_revision'] != revision or type(d['version']) is not int:
        raise ValueError('Invalid spatial declaration size, revision or version')
    if session is None: return
    if policy[0] != 'physical': raise ValueError('Spatial action requires physical policy')
    version = session.version['id']
    info = load_spatial_map(session.project, revision, version=version)
    scene = info['document']['source']['context']
    manifest, obj = select(session.project, scene, version, d['id'])
    expected = {k: v for k, v in obj['action'].items() if k != 'kind'}
    if (info['id'] != revision or d['version'] != version or manifest['id'] != scene
            or encoded(d['inputs'][0]) != encoded(expected)):
        raise ValueError('Spatial map or pinned keyboard action differs')
    press(session, scene, d['id'], guest_ms=d['guest_ms'], slice_ms=d['slice_ms'])


def validate_route(steps, session):
    if not any(s['op'] in OPERATIONS for s in steps): return
    from .qemu_spatial_policy import _selected, _state
    policy = _state(session) if session is not None else None
    if session is not None:
        from .qemu_spatial_policy import _context
        _context(session)
    spatial = any(s['op'] in SPATIAL for s in steps)
    aliases = {}
    for step in steps:
        op = step['op']
        if op == 'spatial-policy' and spatial:
            _literal(step)
            if session is not None:
                policy = _selected(policy, step.get('mode'), step.get('fair_play'))
        if op in OPERATIONS:
            _literal({k: v for k, v in step.items() if k != 'request'})
            timeout = step.get('timeout_ms')
            if timeout is not None or 'timeout_ms' in step and op in SPATIAL:
                if type(timeout) is not int or not 1 <= timeout <= 60000:
                    raise ValueError('Expected literal timeout_ms in 1..60000')
            if op in TEXT: _text_step(step, session, aliases)
            elif op in FRAME: _frame(step, session)
            else: _spatial(step, session, policy)
        if 'as' in step: aliases[step['as']] = step


def require_completion(op, result):
    if op == 'workflow-observe':
        if 'observation' not in result: return
        result = result['observation']
    elif op == 'workflow-act':
        result = result['result']
    elif op == 'scene-navigation':
        if result.get('classification') == 'unknown':
            raise ValueError('Scene navigation is unknown')
        result = result['observation']
    if (result.get('complete') is not True
            or op in SPATIAL and result.get('ok') is not True
            or op == 'text-act' and result.get('status') != 'success'
            or op in ('workflow-act', 'scene-click') and result.get('status') != 'matched'):
        raise ValueError('QEMU scene route did not complete: ' + op)
