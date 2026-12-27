"""Game-space footprint queries and positioned physical scene clicks.

The persisted scene supplies predicates and geometry, never live input authority.
The retained raster, its owner and (for clicks) the stopped driver are checked
again for each invocation. Only explicit, calibrated INT33 positioning can request motion.
"""
from contextvars import ContextVar
from copy import deepcopy
import time

from .navigation_geometry import navigation_check
from .operation_budget import request_deadline
from .qemu_clock import clock_timer_stop_is_ordinary
from .qemu_coordinate_click import validate_coordinate_click
from .qemu_frame_contract import FRAME_SOURCE
from .qemu_int33_click import _DEFAULT_BUDGET_NS
from .qemu_scene_act import _clear_input, _same_clock
from .qemu_scene_wait import MAX_EVIDENCE_BYTES, MAX_POLLS, _publication_identity, _scope
from .qemu_scenes import _identity, preflight
from .qemu_wait import validate_qemu_wait_session
from .runtime_scenes import validate_parameters
from .scene_values import compact_result
from .scenes import SceneError, SceneHandle, _predicates, encoded, points


FORMAT = 'fdisbull-qemu-scene-click-1'

# The standalone Player can verify an authored snapshot against a fresh
# native frame. Only its own text operation sees this owner-local reference.
_player_reference = ContextVar('player_frame_reference', default=None)


def _pixels(predicate):
    op, data = next(iter(predicate.items()))
    if op in ('all', 'any'):
        for part in data:
            _pixels(part)
    elif op == 'not':
        _pixels(data)
    elif op not in ('constant', 'pixels'):
        raise ValueError('Native frame interactions require pixel or constant predicates')


def _bounded(value):
    if len(encoded(value)) > MAX_EVIDENCE_BYTES:
        raise ValueError('Native scene interaction evidence exceeds 8 MiB')


def _pin(session, scene):
    project, version = session.project, session.version['id']
    count = project.db.execute('SELECT count(*) FROM debug_scenes WHERE version=?', (version,)).fetchone()[0]
    if count > 256:
        raise ValueError('Native frame interaction exceeds the 256-scene catalog limit')
    info = project.debug_scene_info(scene, version=version)
    doc = info['definition']
    if doc['format'] != 'fdisbull-scene-1' or not points(doc['match']):
        raise ValueError('Native frame interactions require a scene-1 pixel match')
    for predicate in _predicates(doc):
        _pixels(predicate)
    # Match the catalog actually read by SceneHandle, including other groups.
    others = []
    for other in project.debug_scenes(version=version)['scenes']:
        candidate = other['definition']
        if (other['scene'] != info['scene'] and candidate['format'] == 'fdisbull-scene-1'
                and candidate['video'] == doc['video']):
            _pixels(candidate['match'])
            others.append((other['id'], other['sha256']))
    if len(others) > 63:
        raise ValueError('Native frame interaction exceeds 64 frame candidates')
    row, reference = project._scene_snapshot(doc['reference'], version)
    if reference.get('source') != FRAME_SOURCE or reference.get('mode_id') != doc['mode_id']:
        raise ValueError('Expected an owned native source raster from this run')
    binding = _player_reference.get()
    if binding is not None:
        if (binding['owner'] is not session.vm or binding['identity'] != _identity(session)
                or binding['scene'] != (info['id'], info['sha256'], row['sha256'], reference['pixel_sha256'])
                or session._spatial_mode != 'physical' or not session._fair_play):
            raise ValueError('Player frame owner or scene changed')
        reference = binding['reference']
    elif row['run'] != session.run_id:
        raise ValueError('Expected an owned native source raster from this run')
    return info['id'], info['sha256'], sorted(others), reference


def _same_source(reference, frame):
    """A later retained frame must belong to the same session, stream and mode."""
    return (frame['source'] == FRAME_SOURCE and frame['session_id'] == reference['session_id']
            and frame['mode_id'] == reference['mode_id']
            and frame['frame_identity'] == dict(reference['frame_identity'], frame_id=frame['frame_id'])
            and frame['frame_id'] >= reference['frame_id'])


class _BoundScene:
    def __init__(self, session, scene, timeout_ms):
        self.session, self.scene = session, scene
        self.started = time.monotonic()
        self.deadline = request_deadline(session, timeout_ms)
        self.owner, self.seed = session.vm, _identity(session)
        self.authority = getattr(self.owner, 'observation_authority', None)
        self.policy = (session._spatial_mode, session._fair_play)
        self.pin = _pin(session, scene)
        self.handle = SceneHandle(session, self.pin[0])

    def remaining(self):
        remaining = int((self.deadline - time.monotonic()) * 1000)
        if remaining <= 0:
            raise TimeoutError('Native frame interaction host deadline expired')
        return remaining

    def stable(self):
        self.remaining()
        s = self.session
        if (s.vm is not self.owner or getattr(self.owner, 'observation_authority', None) is not self.authority
                or _identity(s) != self.seed or (s._spatial_mode, s._fair_play) != self.policy):
            raise ValueError('Frame interaction owner, source, policy or restore epoch changed')
        preflight(s, self.scene, allow_frame_wait=True)
        if s._process.get('state') != 'active' or _pin(s, self.scene) != self.pin:
            raise ValueError('Frame interaction process or scene catalog changed')
        self.remaining()

    def observe(self, target=None, *, outcome=None, popup_outcome=False):
        s = self.session
        self.stable()
        before = s.clock_observe()
        self.stable()
        observed = self.handle._observe(target, extra=outcome, popup_outcome=popup_outcome)
        self.stable()
        if observed.get('error'):
            raise ValueError('Native frame observation failed: ' + observed['error'])
        after = s.clock_observe()
        self.stable()
        frame = observed['frame']
        reference = self.pin[-1]
        identity = frame['frame_identity']
        if (not _same_clock(before, after) or identity['clock_epoch'] != before['epoch']
                or not _same_source(reference, frame)
                or identity['runtime_epoch'] != s._runtime_epoch
                or identity['checkpoint_epoch'] != s._checkpoint_epoch
                or observed['manifest_sha256'] != self.pin[1]):
            raise ValueError('Scene observation crossed its stopped clock or retained raster identity')
        observed['source_identity'] = dict(run=s.run_id, version=s.version['id'],
            source_sha256=s.metadata['source_sha256'], version_sha256=s.metadata['version_sha256'],
            runtime_epoch=s._runtime_epoch, clock_epoch=after['epoch'], virtual_ns=after['virtual_ns'])
        _bounded(observed)
        return observed, after


def _pending(session, clock):
    return (getattr(session, '_automatic_internal_pending', None) is not None
            or clock.get('virtual_clock', {}).get('native', {}).get('pending-stop'))


def _ordinary(run):
    return (clock_timer_stop_is_ordinary(run) and not run.get('hook_hits')
            and not run.get('layer_conflict') and not run.get('save_boundary_conflict'))


_MAX_PACKETS = 32


def _unavailable(owner, error, result):
    """Keep evidence when an input may already have reached the guest."""
    result.update(status='unavailable', complete=False, error=str(error))
    if 'observation' in result:
        result['retained_observation'] = result.pop('observation')
    if isinstance(result.get('input'), dict):
        result['next_action'] = result['input'].get('next_action')
    if not getattr(owner, '_fdisbull_control_quarantine', None):
        owner._fdisbull_control_quarantine = 'uncertain native scene click, do not replay'
        try:
            owner.close()
        except BaseException as cleanup:
            result['cleanup_error'] = type(cleanup).__name__
    error.scene_click_result = result
    if not isinstance(error, Exception):
        raise
    raise SceneError(result) from error


def _click_reserve(item):
    return item['action'].get('hold_ms', 80) * 1_000_000 + 2 * _DEFAULT_BUDGET_NS


def _observe_click(bound, selected, popup):
    if popup is None:
        return bound.observe(selected['id'])
    return bound.observe(selected['id'], outcome=popup['outcome'])


def _ready(observed, popup):
    if observed.get('initial_outcome') is not False:
        return False
    if popup is None:
        return observed['status'] == 'matched'
    return (observed['status'] == 'blocked' and observed['handlers'] == [popup['name']]
            and observed['scene_matched'] is True and observed.get('predicate_matched') is False)


def _popup_plan(bound, selected, selection):
    """Check both legs passively. Recompute target motion after dismissal."""
    from .qemu_coordinate_click import _packets, _preflight
    from .qemu_int33_click import _require_edge_capacity
    from .qemu_int33_mouse_control import _calibrated_counts
    from .scenes import region

    doc = bound.handle.info['definition']
    handlers = {}
    locations = set()
    if not doc['handlers']:
        raise ValueError('Native popup handling requires a declared handler')
    for candidate in doc['handlers']:
        point = tuple(candidate['point']) if candidate['action']['kind'] == 'click' else None
        if point is None or not points(candidate['when']) or not points(candidate['outcome']):
            raise ValueError('Expected a popup click with pixel guards and a pixel postcondition')
        if candidate['name'] in handlers or point in locations:
            raise ValueError('Popup handlers require distinct names and click points')
        validate_coordinate_click(*point, delivery='observed-int33', **selection,
                                  button=candidate['action'].get('button', 'left'),
                                  hold_ms=candidate['action'].get('hold_ms', 80))
        handlers[candidate['name']] = candidate
        locations.add(point)
    for obj in doc['objects']:
        mask = region(obj['area'], doc['width'], doc['height'])
        if any(mask.getpixel(point) for point in locations):
            raise ValueError('Popup point overlaps a named action area')
    observed, clock = bound.observe(selected['id'], popup_outcome=True)
    if (_pending(bound.session, clock)
            or any(observed['frame'][key] != value for key, value in selection.items())):
        raise ValueError('Popup handling requires the exact stopped frame')
    if observed['status'] == 'matched' and not observed['handlers']:
        if observed.get('initial_outcome') is not False:
            raise ValueError('Scene target outcome already matched before popup preflight')
        return None
    matches = observed['handlers']
    handler = handlers.get(matches[0]) if len(matches) == 1 else None
    if handler is None or not _ready(observed, handler):
        raise ValueError('Popup identity or initial outcome is ambiguous or unavailable')

    button = handler['action'].get('button', 'left')
    cursor, landing, counts = _preflight(bound.session, *handler['point'], selection['mode_id'],
        selection['frame_id'], selection['session_id'], bound.remaining(), button=button)
    # Both planned clicks must fit before the first one can change the scene.
    target_button = selected['action'].get('button', 'left')
    _require_edge_capacity(cursor, target_button, clicks=2 if target_button == button else 1)
    x, y = selected['point']
    target = [2 * x, y]
    if any(not low <= value <= high for low, value, high in
           zip(cursor['minimum'], target, cursor['maximum'], strict=True)):
        raise ValueError('Scene target is outside the stopped guest clip range')
    # A same-column motion preserves the low bit of the raw coordinate.
    raw = [cursor['raw_position'][0] + counts[0], landing[1]]
    projected = dict(cursor, position=landing, raw_position=raw)
    first = len(_packets(counts))
    second = len(_packets(_calibrated_counts(projected, target)))
    reserved = _click_reserve(selected) + second * _DEFAULT_BUDGET_NS
    available = selected['guest_ms'] * 1_000_000 - reserved
    if (first + second > _MAX_PACKETS
            or available < _click_reserve(handler) + first * _DEFAULT_BUDGET_NS):
        raise ValueError('Popup and target exceed the combined motion or guest budget')
    bound.stable()
    return handler, available


def _popup_click(bound, selected, selection, slice_ms):
    """Dismiss at most one popup, retaining its independent receipt on all paths."""
    s, handle = bound.session, bound.handle
    _clear_input(s, bound.owner)
    validate_qemu_wait_session(s)
    plan = _popup_plan(bound, selected, selection)
    if plan is None:
        return _click(bound, selected, selection, slice_ms, False, True)
    popup, available = plan
    limit = selected['guest_ms'] * 1_000_000
    first = None
    try:
        first = _click(bound, selected, selection, slice_ms, False, True,
                       popup=popup, limit_ns=available)
        after = first['after']
        landing = dict(selection, frame_id=after['frame']['frame_id'])
        target = _click(bound, selected, landing, slice_ms, False, True,
                        limit_ns=limit-first['guest_elapsed_ns'], previous=first)
    except SceneError as error:
        if first is None:
            first, target = error.result, None
        else:
            target = error.result
    except Exception as error:
        if first is None:
            raise
        target = dict(status='unavailable', complete=False, input=None, error=str(error))

    # Store the two phases independently and link them. Never label a handler
    # press as an object click, even when a stop interrupts its release.
    if target is None:
        result = dict(status=first['status'], complete=False, input=None,
                      next_action=first.get('next_action'))
        for key in ('stop', 'error', 'cleanup_error'):
            if key in first:
                result[key] = first[key]
    else:
        result = dict(target)
        if 'observation' in result:
            result['target_observation'] = result.pop('observation')
    prefix = dict(name=popup['name'], status=first['status'], complete=first.get('complete') is True,
                  input_attempted=bool(first.get('input') or first.get('positioning', {}).get('steps')),
                  observation=first.get('observation'), guest_elapsed_ns=first.get('guest_elapsed_ns', 0))
    if prefix['observation'] is None:
        prefix['receipt'] = first
    elapsed = prefix['guest_elapsed_ns'] + result.get('guest_elapsed_ns', 0)
    result.update(format=FORMAT, action_object=selected['id'], scene_revision=handle.revision,
        run=s.run_id, manifest_sha256=bound.pin[1], popup=prefix, requested_virtual_ns=limit,
        guest_elapsed_ns=elapsed, guest_elapsed_ms=elapsed/1_000_000)
    try:
        _bounded(result)
        result = handle._store(result)
        bound.remaining()
    except BaseException as error:
        _unavailable(bound.owner, error, result)
    if result['status'] != 'matched' or not result.get('complete'):
        raise SceneError(result)
    return result


def _motion_plan(bound, selected, selection):
    """Validate the stopped origin and entire packet budget without moving."""
    from .qemu_coordinate_click import _packets, _preflight
    cursor, _, counts = _preflight(bound.session, *selected['point'], selection['mode_id'],
                                    selection['frame_id'], selection['session_id'], bound.remaining(),
                                    button=selected['action'].get('button', 'left'))
    packets = len(_packets(counts))
    if (packets > _MAX_PACKETS
            or _click_reserve(selected) + packets * _DEFAULT_BUDGET_NS > selected['guest_ms'] * 1_000_000):
        raise ValueError('Scene cursor positioning exceeds its packet or guest budget')
    return cursor


def _position(bound, selected, before, clock, result, advance, reserve, *, popup=None, previous=None,
              workflow_check=None):
    """Move only with independently verified stopped driver and frame feedback."""
    from .qemu_coordinate_click import _move, _packets, _preflight, _motion_next_action
    from .qemu_int33_click import _click_owner

    s, owner = bound.session, bound.owner
    x, y = selected['point']
    frame = before['frame']

    def cursor():
        _clear_input(s, owner)
        seen, target, counts = _preflight(s, x, y, frame['mode_id'], frame['frame_id'],
                                          frame['session_id'], bound.remaining(),
                                          button=selected['action'].get('button', 'left'))
        bound.stable()
        if (seen['raster']['stream'] != frame['frame_identity']['stream']
                or seen['clock']['epoch'] != clock['epoch']
                or seen['clock']['virtual_ns'] != clock['virtual_ns'] + result['guest_elapsed_ns']):
            raise ValueError('INT33 cursor and scene are from different stopped observations')
        return seen, target, counts

    origin, target, counts = cursor()
    packets = _packets(counts)
    if previous is not None:
        released = previous['input']['release']['observed']
        if (_click_owner(origin) != _click_owner(released)
                or len(packets) + len(previous['positioning']['steps']) > _MAX_PACKETS
                or any(released[k] != origin[k] for k in
                       ('position', 'raw_position', 'button_edges', 'driver_mickeys',
                        'minimum', 'maximum', 'mickeys_per_eight_units',
                        'sensitivity_coefficients', 'position_remainders'))):
            raise ValueError('Popup dismissal changed the mouse owner, calibration or landing')
    if len(packets) > _MAX_PACKETS:
        raise ValueError('Scene positioning exceeds 32 relative motion packets')
    if reserve + len(packets)*_DEFAULT_BUDGET_NS > result['requested_virtual_ns']:
        raise ValueError('Scene guest budget cannot cover motion and click')
    movement = result['positioning'] = dict(target=target, origin=origin['position'],
        planned=len(packets), total_counts=list(counts), steps=[], landing=None)
    seen = origin
    for index, packet in enumerate(packets):
        if index:
            # Recompute the outstanding path from the actual cursor. A change
            # in owner, calibration, counters or residuals is never corrected.
            fresh, _, pending = cursor()
            if (_click_owner(fresh) != _click_owner(origin) or _packets(pending) != packets[index:]
                    or any(fresh[k] != seen[k] for k in
                           ('position', 'raw_position', 'button_edges', 'driver_mickeys'))):
                result['status'] = 'position-unconfirmed'
                return None
            seen = fresh
        if (result['guest_elapsed_ns'] + (len(packets)-index)*_DEFAULT_BUDGET_NS + reserve
                > result['requested_virtual_ns']):
            result['status'] = 'timeout'
            return None
        _clear_input(s, owner)
        # Reuse the same four-count calibration, QMP sequence/lease checks,
        # raw and visible coordinate checks as the public coordinate click.
        step = dict(counts=list(packet), motion_progress=dict(verified=[]))
        movement['steps'].append(step)
        try:
            seen, outcome = _move(s, owner, step, seen, [packet], bound.remaining())
        finally:
            result['next_action'] = _motion_next_action(owner, step) if step.get('motion') else None
        step['outcome'] = outcome or 'confirmed'
        execution = (step.get('motion') or {}).get('execution')
        if execution is not None and not advance(execution):
            return None
        if outcome is not None:
            result['status'] = 'timeout' if outcome == 'deadline_exhausted' else 'position-unconfirmed'
            return None
        bound.stable()
        _clear_input(s, owner)
        observed, now = _observe_click(bound, selected, popup)
        latest = observed['frame']
        step['scene_status'] = observed['status']
        step['initial_outcome'] = observed.get('initial_outcome')
        if (now['virtual_ns'] != seen['clock']['virtual_ns'] or now['epoch'] != clock['epoch']
                or _pending(s, now) or latest['frame_id'] <= frame['frame_id']
                or latest['frame_id'] != seen['raster']['frame_id']
                or latest['frame_identity']['stream'] != seen['raster']['stream']):
            result['status'] = 'position-unconfirmed'
            return None
        if not _ready(observed, popup):
            result.update(status='scene-changed', after=observed)
            return None
        if workflow_check is not None:
            workflow_check(observed, now, initial=False)
        frame = latest
        _bounded(result)
    if seen['position'] != target:
        result['status'] = 'position-unconfirmed'
        return None
    if result['guest_elapsed_ns'] + reserve > result['requested_virtual_ns']:
        result['status'] = 'timeout'
        return None
    if packets:
        movement['landing_observation'] = bound.handle._store(observed)['observation']
    movement['landing'] = dict(position=seen['position'], frame_id=frame['frame_id'],
                               virtual_ns=seen['clock']['virtual_ns'])
    return frame


def _click(bound, selected, selection, slice_ms, compact, position_cursor, *,
           popup=None, limit_ns=None, previous=None, workflow_check=None):
    s, owner, handle = bound.session, bound.owner, bound.handle
    if popup is not None:
        selected = dict(selected, point=popup['point'], action=popup['action'], outcome=popup['outcome'])
    action = selected['action']
    hold = action.get('hold_ms', 80)
    limit = selected['guest_ms'] * 1_000_000 if limit_ns is None else limit_ns
    reserve = _click_reserve(selected)
    if limit < reserve:
        raise ValueError('Scene guest budget cannot cover the positioned click')
    _clear_input(s, owner)
    validate_qemu_wait_session(s)
    before, clock = _observe_click(bound, selected, popup)
    if previous is not None and before['source_identity'] != previous['after']['source_identity']:
        raise ValueError('Popup postcondition and object do not share a stopped clock')
    if _pending(s, clock):
        raise ValueError('Scene click refuses pending native stops')
    if any(before['frame'][key] != value for key, value in selection.items()):
        raise ValueError('Scene click requires the exact current retained raster')
    if not _ready(before, popup):
        if before['status'] == 'matched':
            before['status'] = 'scene-changed' if popup else 'outcome-already-matched'
        before.update(format=FORMAT, input=None, complete=False)
        failure = handle._store(before)
        raise SceneError(compact_result(failure) if compact else failure)
    checked = handle._store(before)
    result = dict(format=FORMAT, scene_revision=handle.revision, manifest_sha256=bound.pin[1], run=s.run_id,
        action_object=selected['id'], outcome_phase=selected.get('outcome_phase', 'unspecified'),
        before_observation=checked['observation'], source_identity=before['source_identity'],
        status='incomplete', complete=False, input=None, polls=[], runs=[], guest_elapsed_ns=0,
        requested_virtual_ns=limit, delivery='observed-int33', causal_attribution=None)
    if popup is not None:
        del result['action_object']
        result.update(handler_name=popup['name'], outcome_phase='interface')
    start = current = clock['virtual_ns']

    def advance(run):
        nonlocal current
        if not _ordinary(run):
            result.update(status='stopped', stop=run)
            return False
        budget = run['clock_budget']
        if (budget['epoch'] != clock['epoch'] or budget['start_ns'] != current
                or type(budget['stopped_ns']) is not int or budget['stopped_ns'] <= current):
            raise ValueError('Scene click lacks measured continuous virtual clock progress')
        current = budget['stopped_ns']
        result.update(guest_elapsed_ns=current-start, guest_elapsed_ms=(current-start)/1_000_000)
        return True

    def poll():
        while current-start <= limit and len(result['polls']) < MAX_POLLS:
            _clear_input(s, owner)
            observed, now = bound.observe(outcome=selected['outcome'])
            if now['virtual_ns'] != current or now['epoch'] != clock['epoch'] or _pending(s, now):
                raise ValueError('Scene click postcondition clock changed or stop pending')
            result['after'] = observed
            frame_id = observed['frame']['frame_id']
            result['polls'].append(dict(frame_id=frame_id, matched=observed['predicate_matched']))
            _bounded(result)
            still_visible = (popup is not None and observed['status'] == 'blocked'
                             and observed['handlers'] == [popup['name']])
            if observed['status'] in ('blocked', 'unavailable', 'ambiguous') and not still_visible:
                result.update(status=observed['status'])
                return
            if not still_visible and frame_id > landing['frame_id'] and observed['predicate_matched'] is True:
                result.update(status='matched', complete=True)
                return
            delta = min(slice_ms * 1_000_000, limit - (current-start))
            if delta <= 0 or len(result['polls']) >= MAX_POLLS:
                break
            _clear_input(s, owner)
            run = s._clock_advance_with_hooks(delta, timeout_ms=bound.remaining())
            result['runs'].append(run)
            if not advance(run):
                return
            if run.get('input_delivery') is not None:
                raise ValueError('Unexpected input dispatch during scene postcondition wait')
        result.update(status='timeout')

    def press(landing):
        bound.stable()
        _clear_input(s, owner)
        # The positioned primitive refuses motion and rechecks neutral input,
        # exact stream/frame, driver identity, clip range and actual landing.
        click = result['input'] = s.mouse_click_int33(*selected['point'],
            stream=landing['frame_identity']['stream'], frame_id=landing['frame_id'],
            button=action.get('button', 'left'), minimum_hold_ms=hold, timeout_ms=bound.remaining())
        result['next_action'] = click['next_action']
        for phase in ('press', 'hold', 'release'):
            section = click.get(phase)
            if section is None or not advance(section['execution']):
                break
        if result['status'] != 'stopped':
            if click['complete'] is not True or click['outcome'] != 'completed':
                result.update(status='input-unconfirmed')
            elif (click['effect'] != 'press_and_release_observed' or click['verified_hold_ns'] < hold*1_000_000
                  or click['lease_state'] is not None or click['next_action'] is not None
                  or any(not click[k]['observed_edge_at_target'] for k in ('press', 'release'))):
                raise ValueError('Incomplete observed INT33 click evidence')
            else:
                poll()

    bound.stable()
    _clear_input(s, owner)
    try:
        landing = before['frame']
        if workflow_check is not None:
            workflow_check(before, clock, initial=True)
        if position_cursor:
            landing = _position(bound, selected, before, clock, result, advance, reserve,
                                popup=popup, previous=previous, workflow_check=workflow_check)
        if landing is not None:
            press(landing)
        if not _publication_identity(s, bound.seed, result.get('stop')):
            raise ValueError('Scene click owner changed before publication')
        if result['status'] != 'stopped':
            bound.stable()
        _bounded(result)
        result = handle._store(result)
        bound.remaining()
    except BaseException as error:
        if result['input'] is None:
            result['input'] = getattr(error, 'int33_click', None) or getattr(error, 'result', None)
            if result['input'] is None and not result.get('positioning', {}).get('steps'):
                raise
        _unavailable(owner, error, result)
    if compact:
        result = compact_result(result)
    if not result['complete']:
        raise SceneError(result)
    return result


class QemuSceneInteractionMixin:
    def scene_navigation(self, scene, point, *, footprint=None):
        validate_parameters(scene)
        point, footprint = deepcopy(point), deepcopy(footprint)
        if not self.capabilities.get('scene_navigation'):
            raise ValueError('Native scene navigation requires the owned scene_navigation frame capability')
        bound = _BoundScene(self, scene, 5000)
        doc = bound.handle.info['definition'].get('navigation')
        if doc is None:
            raise ValueError('Scene has no navigation definition')
        navigation_check(doc, point, footprint=footprint)
        with _scope(self, bound.owner, bound.seed, bound.deadline, (scene, point),
                    dict(footprint=footprint), operation='scene_navigation') as bound.deadline:
            observed, _ = bound.observe()
            result = navigation_check(doc, point, footprint=footprint,
                                      conditions=observed['navigation_conditions'])
            if observed['status'] != 'matched':
                result['classification'] = 'unknown'
            bound.stable()
            return dict(result, scene_revision=bound.handle.revision,
                        manifest_sha256=bound.pin[1], observation=observed)

    def scene_click(self, scene, object, *, handle_popups=False, timeout_ms=None,
                    slice_ms=100, compact=False, delivery=None, session_id=None,
                    mode_id=None, frame_id=None, position_cursor=False):
        if type(position_cursor) is not bool:
            raise ValueError('position_cursor must be boolean')
        validate_parameters(scene, object=object, compact=compact)
        if object is None or type(handle_popups) is not bool:
            raise ValueError('Native scene click requires a named object and Boolean handle_popups')
        if handle_popups and (not position_cursor or compact):
            raise ValueError('Popup handling requires position_cursor=True and full evidence')
        for value, high in ((timeout_ms if timeout_ms is not None else 60000, 60000), (slice_ms, 1000)):
            if type(value) is not int or not 1 <= value <= high:
                raise ValueError('Invalid scene click timeout_ms or slice_ms')
        selection = dict(session_id=session_id, mode_id=mode_id, frame_id=frame_id)
        validate_coordinate_click(0, 0, delivery=delivery, **selection)
        if not self.capabilities.get('scene_click'):
            raise ValueError('Native scene click requires the positioned scene_click capability')
        bound = _BoundScene(self, scene, timeout_ms or 60000)
        selected = bound.handle._object(object)
        if selected['action']['kind'] != 'click':
            raise ValueError('Named click requires a mouse action')
        validate_coordinate_click(*selected['point'], delivery=delivery, **selection,
                                  button=selected['action'].get('button', 'left'))
        return _dispatch_click(bound, selected, selection, slice_ms, compact, position_cursor,
                               handle_popups=handle_popups, object_name=object)


def _dispatch_click(bound, selected, selection, slice_ms, compact, position_cursor, *,
                    handle_popups=False, object_name=None, workflow_check=None):
    """Share the operation guard, deadline and active click owner with workflow input."""
    bound.deadline = min(bound.deadline, bound.started + selected['timeout_ms']/1000)
    args = (bound.scene, object_name or selected['id'])
    options = dict(delivery='observed-int33', position_cursor=position_cursor,
                   handle_popups=handle_popups, **selection)
    with _scope(bound.session, bound.owner, bound.seed, bound.deadline, args, options,
                operation='scene_click') as bound.deadline:
        if getattr(bound.owner, '_scene_click_active', False):
            raise ValueError('A native scene click is already active')
        bound.owner._scene_click_active = True
        try:
            if handle_popups:
                return _popup_click(bound, selected, selection, slice_ms)
            return _click(bound, selected, selection, slice_ms, compact, position_cursor,
                          workflow_check=workflow_check)
        finally:
            del bound.owner._scene_click_active
