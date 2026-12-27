"""Bounded map actions and witnessed, within-room placement on QEMU DOS."""
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import time

from .assisted_travel import validate_travel, WIDTHS
from .movement import matches, validate_predicate
from .qemu_clock import clock_timer_stop_is_ordinary
from .qemu_scene_act import _action_scope, _clear_input, _native_input, _same_clock
from .qemu_scene_wait import MAX_EVIDENCE_BYTES
from .qemu_scenes import _identity
from .qemu_spatial_policy import _context, _policy_scope, _state
from .qemu_wait import validate_qemu_wait_session
from .runtime_observations import RuntimeMemoryWriteError, validate_observations
from .runtime_scene_actions import select
from .scene_values import ObservationReads
from .scenes import encoded
from .spatial_map import load_spatial_map, spatial_check
from .spatial_modes import _predicate_fields


@contextmanager
def _controlled(session, operation, timeout_ms, args, options):
    if type(timeout_ms) is not int or not 1 <= timeout_ms <= 60000:
        raise ValueError('Spatial timeout_ms must be an integer in 1..60000')
    deadline = time.monotonic() + timeout_ms / 1000
    owner, seed = session.vm, _identity(session)
    with _action_scope(session, owner, seed, deadline, args, options, operation=operation) as bound:
        with _policy_scope(session):
            policy = _state(session)

            def stable():
                remaining = int((bound - time.monotonic()) * 1000)
                if remaining <= 0:
                    raise TimeoutError('Spatial host deadline expired')
                if _identity(session) != seed or policy != _state(session):
                    raise ValueError('Spatial owner, version, epoch or policy changed')
                _context(session)
                session._runtime_admit()
                validate_qemu_wait_session(session)
                return remaining

            stable()
            yield stable


def _neutral_clock(session):
    _clear_input(session, session.vm)
    clock, _ = _native_input(session)
    if (getattr(session, '_automatic_internal_pending', None) is not None
            or clock.get('virtual_clock', {}).get('native', {}).get('pending-stop')):
        raise ValueError('Spatial operation refuses a pending native stop')
    return clock


def _observe(session, revision, specs, stable):
    stable()
    clock = _neutral_clock(session)
    scene = session.scene_check(revision)
    if (scene.get('scene_revision') != revision or scene.get('status') != 'matched'
            or scene.get('complete') is not True or scene.get('capture_context_verified') is not True):
        raise ValueError('Spatial operation requires a freshly matched pinned runtime scene')
    reads = ObservationReads(session)
    values = {name: reads.runtime_scalar(spec['runtime_memory']) for name, spec in specs.items()}
    after = _neutral_clock(session)
    stable()
    if not _same_clock(clock, after):
        raise ValueError('Spatial observation changed virtual clock')
    return dict(scene_revision=revision, scene_sha256=scene['manifest_sha256'],
                scene_observation=scene['observation'], values=values, complete=True,
                captures=list(reads.captures.values()), clock=after)


def _fields(specs):
    validate_observations(specs)
    if any(set(spec) != {'runtime_memory'} for spec in specs.values()):
        raise ValueError('QEMU spatial operations require witnessed runtime_memory fields')


def _placement(plan):
    validate_travel(plan)
    if (plan['kind'] != 'within-room' or plan['inputs'] or 'cleanup' in plan
            or plan.get('destination_scene', plan['scene_revision']) != plan['scene_revision']
            or len(plan['writes']) != 1 or 'value' not in plan['writes'][0]):
        raise ValueError('QEMU placement requires one within-room value edit without input or cleanup')
    specs, edit = plan['observations'], plan['writes'][0]
    _fields(specs)
    # All ranges use one binding, so aliases cannot hide a room or witness edit.
    changed = []
    for name, spec in specs.items():
        ref = spec['runtime_memory']
        if (ref['binding'] != edit['binding'] or ref['type'] not in WIDTHS
                or ref.get('endian', 'little') != 'little'):
            raise ValueError('Placement needs one binding of unsigned little-endian fields')
        start, offset = ref.get('offset', 0), edit['offset']
        if start < offset + WIDTHS[edit['type']] and offset < start + WIDTHS[ref['type']]:
            if (start != offset or ref['type'] != edit['type'] or name == plan['destination']['room_field']
                    or name in _predicate_fields(plan['context'])):
                raise ValueError('Placement must preserve the room, context and adjacent fields')
            changed.append(name)
    if len(changed) != 1 or changed[0] not in _predicate_fields(plan['until']):
        raise ValueError('Placement must target one unaliased, observed destination field')
    return changed[0]


def _action(d, conditions, room_field):
    keys = {'format', 'id', 'version', 'map_revision', 'observations', 'context',
            'nonspatial_before', 'nonspatial_after', 'outcome', 'position', 'proximity',
            'inputs', 'guest_ms', 'slice_ms', 'stationary', 'spatial_guards'}
    if (not isinstance(d, dict) or set(d) != keys or d['format'] != 'fdisbull-spatial-action-1'
            or not isinstance(d['id'], str) or not d['id'] or d['spatial_guards'] != []
            or type(d['stationary']) is not bool or not isinstance(conditions, dict)
            or not isinstance(d['inputs'], list) or len(d['inputs']) != 1
            or not isinstance(d['inputs'][0], dict)):
        raise ValueError('Expected one physical spatial action without story guards')
    specs, pos = d['observations'], d['position']
    _fields(specs)
    if (not isinstance(pos, dict) or set(pos) != {'x', 'y'} or room_field not in specs
            or len({room_field, *pos.values()}) != 3 or not set(pos.values()) <= specs.keys()):
        raise ValueError('Separate room and position fields are required')
    for key in ('context', 'nonspatial_before', 'nonspatial_after', 'outcome', 'proximity'):
        validate_predicate(d[key], specs)
        if key in ('context', 'nonspatial_before', 'nonspatial_after') and _predicate_fields(d[key]) & set(pos.values()):
            raise ValueError('Room and nonspatial predicates cannot depend on position')
    for predicate in conditions.values():
        validate_predicate(predicate, specs)
    if type(d['guest_ms']) is not int or not 1 <= d['guest_ms'] <= 120000:
        raise ValueError('Invalid spatial guest budget')
    if type(d['slice_ms']) is not int or not 1 <= d['slice_ms'] <= 1000:
        raise ValueError('Invalid spatial slice')


def _failed(result, error):
    result.update(ok=False, complete=False, status='incomplete', error=str(error),
                  error_type=type(error).__name__)
    detail = getattr(error, 'result', None)
    action = getattr(error, 'scene_act_result', None)
    if action is None and isinstance(detail, dict) and detail.get('format') == 'fdisbull-scene-action-1':
        action = detail
    if isinstance(detail, dict) and detail is not action:
        result['failure'] = detail
    if action:
        result['scene_action'] = action
        if (action.get('input') or {}).get('attempted'):
            result['inputs'] = [action['input']]
        result['runs'] = action.get('action_wait', {}).get('runs', [])
        if action.get('status') == 'stopped':
            result.update(status='stopped', stop=action.get('action_wait', {}).get('stop'))


@contextmanager
def _record(session, operation, result):
    """Keep the native prefix even when the terminal event cannot be stored."""
    owner = session.vm
    try:
        try:
            yield
        except BaseException as error:
            _failed(result, error)
            # The RAM adapter wraps even an interrupted uncertain write. Keep
            # its receipt but propagate the original controller cancellation.
            if (isinstance(error, RuntimeMemoryWriteError) and error.__cause__ is not None
                    and not isinstance(error.__cause__, Exception)):
                raise error.__cause__ from None
            if not isinstance(error, Exception):
                raise
        session._event(operation, result)
    except BaseException as error:
        # A lower-level observer may already own error.result. Never replace it
        # or rewrite a successful action that was seen before publication failed.
        error.spatial_result = result
        if getattr(error, 'result', None) is None:
            error.result = result
        if result.get('writes') or result.get('inputs'):
            from .qemu_scene_act import _quarantine
            if not getattr(owner, '_fdisbull_control_quarantine', None):
                owner._fdisbull_control_quarantine = 'interrupted spatial action or missing event; do not replay'
                if session.vm is not owner or not session.closed:
                    _quarantine(session, owner, error)
        raise


class QemuSpatialActionsMixin:
    def spatial_action(self, map_revision, definition, *, room_field='room', conditions=None,
                       zone=None, actor_recipe=None, travel_plan=None, timeout_ms=10000):
        """Bind a single existing scene-3 press to a physical map and predicates."""
        if any(value is not None for value in (zone, actor_recipe, travel_plan)):
            raise ValueError('QEMU physical action refuses placement options')
        d = deepcopy(definition)
        predicates = {} if conditions is None else deepcopy(conditions)
        _action(d, predicates, room_field)
        if len(encoded([d, predicates])) > 65536:
            raise ValueError('Spatial declaration exceeds 64 KiB')
        options = dict(room_field=room_field, conditions=predicates, timeout_ms=timeout_ms)
        with _controlled(self, 'spatial_action', timeout_ms, (map_revision, d), options) as stable:
            if _state(self)[0] != 'physical':
                raise ValueError('QEMU spatial actions require physical policy')
            info = load_spatial_map(self.project, map_revision, version=self.version['id'])
            if info['id'] != map_revision or d['map_revision'] != map_revision or d['version'] != self.version['id']:
                raise ValueError('Spatial action revision or version mismatch')
            doc = info['document']
            revision = doc['source']['context']
            scene, selected = select(self.project, revision, self.version['id'], d['id'])
            expected = {k: v for k, v in selected['action'].items() if k != 'kind'}
            if scene['id'] != revision or encoded(d['inputs'][0]) != encoded(expected):
                raise ValueError('Spatial input must exactly match the pinned scene-3 press')
            result = dict(format='fdisbull-spatial-action-result-1', backend='qemu-dos',
                          run=self.run_id, mode='physical', action=d['id'], map_revision=map_revision,
                          map_sha256=info['sha256'], inputs=[], runs=[], guards=[], rollback=None,
                          ok=False, complete=False, status='incomplete')

            def qualify(phase):
                item = _observe(self, revision, d['observations'], stable)
                result[phase] = item
                values = item['values']
                current = load_spatial_map(self.project, map_revision, version=self.version['id'])
                if (current['sha256'] != info['sha256'] or item['scene_sha256'] != scene['sha256']
                        or str(values[room_field]) != doc['source']['room']
                        or not matches(d['context'], values) or not matches(d['nonspatial_' + phase], values)):
                    raise ValueError('Spatial map, scene, room or nonspatial predicate changed')
                point = [values[d['position'][key]] for key in ('x', 'y')]
                states = {key: matches(predicate, values) for key, predicate in predicates.items()}
                item['point'] = point
                item['check'] = spatial_check(doc, point, conditions=states)
                if item['check']['classification'] != 'clear':
                    raise ValueError('Spatial position is not known clear')
                if not matches(d['proximity' if phase == 'before' else 'outcome'], values):
                    raise ValueError('Spatial proximity or outcome did not match')
                return point

            with _record(self, 'spatial-action', result):
                start = qualify('before')
                action = self.scene_act(revision, d['id'], timeout_ms=stable(),
                                        guest_ms=d['guest_ms'], slice_ms=d['slice_ms'])
                result['scene_action'] = action
                result['inputs'].append(action['input'])
                journal = action['action_wait']
                result.update(runs=journal['runs'], guest_elapsed_ms=journal['guest_elapsed_ms'])
                if (action['status'] != 'matched' or action['complete'] is not True
                        or action['input']['completed'] is not True or action['manifest_sha256'] != scene['sha256']):
                    raise ValueError('Spatial action did not complete its declared press')
                end = qualify('after')
                if d['stationary'] and end != start:
                    raise ValueError('Spatial action position changed')
                stable()
                result.update(ok=True, complete=True, status='success')
            return result

    def assisted_travel(self, plan, *, timeout_ms=10000):
        """One guarded edit followed by a bounded guest slice and fresh evidence."""
        plan = deepcopy(plan)
        with _controlled(self, 'assisted_travel', timeout_ms, (plan,), dict(timeout_ms=timeout_ms)) as stable:
            result = dict(format='fdisbull-assisted-travel-result-1', backend='qemu-dos',
                          run=self.run_id, version=self.version['id'], writes=[], inputs=[],
                          ok=False, complete=False, status='incomplete')
            if _state(self) != ('assisted', False) or not getattr(self, '_allow_assisted_travel', False):
                result.update(status='refused', complete=True, policy=dict(assisted_travel=False))
                self._event('assisted-travel', result)
                return result
            changed = _placement(plan)
            revision, specs, dest = plan['scene_revision'], plan['observations'], plan['destination']
            edit = plan['writes'][0]
            result.update(plan=plan, assistance='within-room', plan_sha256=hashlib.sha256(encoded(plan)).hexdigest(),
                          runs=[], polls=[], guest_elapsed_ms=0, guest_elapsed_ns=0,
                          claim='Observed within-room RAM after guest execution. No renderer or engine adoption claim.')
            with _record(self, 'assisted-travel', result):
                before = result['before'] = _observe(self, revision, specs, stable)
                if (not matches(plan['context'], before['values'])
                        or before['values'][dest['room_field']] != dest['room_value']):
                    raise ValueError('Travel room or context changed')
                size = WIDTHS[edit['type']]
                expected = before['values'][changed].to_bytes(size, 'little').hex()
                data = edit['value'].to_bytes(size, 'little').hex()
                view = self.runtime_memory(edit['binding'], offset=edit['offset'], length=size)
                if edit['offset'] < len(bytes.fromhex(view['expected_hex'])):
                    raise ValueError('Placement cannot overwrite the identity witness')
                if expected != view['hex'] or expected == data:
                    raise ValueError('Placement target is stale or unchanged')
                if not _same_clock(before['clock'], _neutral_clock(self)):
                    raise ValueError('Placement clock changed before dispatch')
                stable()
                record = dict(field=edit, before_hex=expected, expected_after_hex=data,
                              verified=False, write_outcome='unknown')
                result['writes'].append(record)
                receipt = self.write_runtime_memory(edit['binding'], data, expected_hex=expected, offset=edit['offset'])
                record['receipt'] = receipt
                if (receipt.get('verified') is not True or receipt.get('after_hex') != data
                        or receipt.get('binding_invalidated') is not False):
                    raise ValueError('Placement write was not verified')
                record.update(verified=True, write_outcome='acknowledged', after_hex=data)
                # Readback alone cannot complete the request. Never run past the
                # first non-timer stop, including a stop during the first slice.
                limit = plan['guest_ms'] * 1_000_000
                evidence_size = len(encoded(result))
                clock = before['clock']
                for _ in range(128):
                    left = limit - result['guest_elapsed_ns']
                    if left <= 0:
                        break
                    start = _neutral_clock(self)
                    if not _same_clock(start, clock):
                        raise ValueError('Placement clock changed between observations')
                    run = self._clock_advance_with_hooks(min(plan['slice_ms'] * 1_000_000, left), timeout_ms=stable())
                    result['runs'].append(run)
                    budget = run.get('clock_budget', {})
                    measured = (budget.get('epoch') == start['epoch'] and budget.get('start_ns') == start['virtual_ns']
                                and type(budget.get('stopped_ns')) is int and budget['stopped_ns'] > start['virtual_ns'])
                    if measured:
                        result['guest_elapsed_ns'] += budget['stopped_ns'] - start['virtual_ns']
                        result['guest_elapsed_ms'] = result['guest_elapsed_ns'] / 1_000_000
                    if (run.get('hook_hits') or run.get('layer_conflict') or run.get('save_boundary_conflict')
                            or not clock_timer_stop_is_ordinary(run)):
                        result.update(status='stopped', stop=run, clock_progress_complete=measured)
                        break
                    if run.get('input_delivery') is not None:
                        raise ValueError('Unexpected input during placement')
                    if not measured or result['guest_elapsed_ns'] > limit:
                        raise ValueError('Placement clock progress incomplete or outside budget')
                    after = _observe(self, revision, specs, stable)
                    result['polls'].append(after)
                    evidence_size += len(encoded([run, after]))
                    if evidence_size > MAX_EVIDENCE_BYTES:
                        raise ValueError('Placement evidence budget exhausted')
                    clock = after['clock']
                    if (clock['epoch'] != start['epoch'] or clock['virtual_ns'] != budget['stopped_ns']
                            or after['scene_sha256'] != before['scene_sha256']
                            or after['values'][dest['room_field']] != dest['room_value']):
                        raise ValueError('Placement outcome changed clock, scene or room')
                    if after['values'][changed] == edit['value'] and matches(plan['until'], after['values']):
                        stable()
                        result.update(after=after, ok=True, complete=True, status='success')
                        break
                if result['status'] == 'incomplete':
                    result['status'] = 'timeout'
            return result
