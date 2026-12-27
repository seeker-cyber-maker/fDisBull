"""Exercise public spatial dispatch over the authored stopped QMP/GDB peer."""
from copy import deepcopy
from types import SimpleNamespace
import uuid

import pytest

from test_qemu_dos_source_admission import owned
from test_qemu_runtime_memory import ADDRESS, bind, ram
from test_qemu_movement import moving
from test_qemu_scene_act import acting, request, action_definition
from test_spatial_map import sample


def field(binding, offset, kind='u8'):
    return dict(runtime_memory=dict(binding=binding, offset=offset, type=kind))


def predicate(name, value, op='eq'):
    return dict(field=name, op=op, value=value)


def spatial(project, scene, specs, room, press, *, guest=100):
    doc = sample(project.version()['sha256'])
    doc['source'].update(context=scene['id'], room=str(room))
    doc['layers'] = []
    revision = project.debug_save_spatial_map('room', doc)['id']
    action = dict(format='fdisbull-spatial-action-1', id='actor', map_revision=revision,
                  version=project.version()['id'], observations=specs, context=predicate('room', room),
                  nonspatial_before=predicate('room', room), nonspatial_after=predicate('room', room),
                  outcome=predicate('x', 0, 'gt'), position=dict(x='x', y='y'), proximity=predicate('x', 0),
                  inputs=[{k: v for k, v in press.items() if k != 'kind'}], guest_ms=guest, slice_ms=10,
                  stationary=False, spatial_guards=[])
    return dict(map_revision=revision, definition=action)


def travel(scene, specs, room, edit):
    return dict(format='fdisbull-assisted-travel-1', kind='within-room', scene_revision=scene['id'],
                observations=deepcopy(specs), context=predicate('room', room), writes=[edit], inputs=[],
                until=predicate('x', edit['value']), destination=dict(label='witness',room_field='room',room_value=room),
                provenance=dict(source='authored test fixture'), guest_ms=200, slice_ms=25)


def host_plan(o):
    specs = dict(room=field('move-state', 0), x=field('move-state', 3))
    return travel(o.info, specs, 65, dict(binding='move-state', offset=3, type='u8', value=2))


def physical(o):
    o.session.spatial_policy('physical', fair_play=True)
    specs = dict(room=field('move-state', 0), x=field('move-state', 2), y=field('move-state', 3))
    return spatial(o.project, o.info, specs, 65, action_definition()['objects'][0]['action'])


@pytest.mark.parametrize('change', ['input', 'room', 'proximity', 'version', 'map', 'guard', 'budget', 'assistance'])
def test_refuses_before_dispatch(acting, change):
    o = acting
    args = physical(o)
    d = args['definition']
    if change == 'input': d['inputs'][0]['key'] = 'b'
    if change == 'room': d['context']['value'] = 66
    if change == 'proximity': d['proximity']['value'] = 2
    if change == 'version': d['version'] = 'different'
    if change == 'map': d['map_revision'] = 'room'
    if change == 'guard': d['spatial_guards'] = [{}]
    if change == 'budget': d['guest_ms'] = True
    if change == 'assistance': args['zone'] = 'escape'
    reply = request(o, 'debug-spatial-action', **args)
    assert not reply['ok'] or reply['result']['ok'] is False
    assert not o.runs and not o.writes and o.wire.input['state'] != 'armed'


def test_first_competing_stop_retained(acting):
    o = acting
    o.stop_on = 1
    reply = request(o, 'debug-spatial-action', **physical(o))
    assert reply['ok'], reply
    result = reply['result']
    assert result['status'] == 'stopped', result.get('error')
    assert len(o.runs) == 1 and result['stop']['outcome'] == 'breakpoint'
    assert not result['ok'] and not o.writes


@pytest.mark.parametrize('change', ['room', 'alias', 'mask', 'witness', 'jump', 'multiple', 'policy', 'stale', 'cleanup'])
def test_unsafe_travel_never_writes_or_runs(acting, change):
    o = acting
    o.session.spatial_policy('assisted')
    plan = host_plan(o)
    if change == 'room': plan['destination']['room_value'] += 1
    if change == 'alias': plan['observations']['second'] = plan['observations']['x']
    if change == 'mask': plan['writes'][0].update(set_bits=1)
    if change == 'witness':
        plan['writes'][0]['offset'] = 1
        plan['observations']['x']['runtime_memory']['offset'] = 1
    if change == 'jump': plan.update(kind='room-jump', inputs=[dict(key='a')])
    if change == 'multiple': plan['writes'] *= 2
    if change == 'policy': o.session.spatial_policy('physical', fair_play=True)
    if change == 'stale': plan['scene_revision'] = 'room'
    if change == 'cleanup': plan['cleanup'] = dict(when=predicate('x', 2), inputs=[dict(key='a')])
    reply = request(o, 'debug-assisted-travel', plan=plan)
    assert not reply['ok'] or reply['result']['ok'] is False
    if change == 'policy': assert reply['result']['status'] == 'refused'
    assert not o.runs and not o.writes


def test_readback_does_not_establish_travel(acting):
    o = acting
    o.session.spatial_policy('assisted')
    o.stop_on = 1
    reply = request(o, 'debug-assisted-travel', plan=host_plan(o))
    assert reply['ok'], reply
    result = reply['result']
    assert result['status'] == 'stopped', result.get('error')
    assert result['writes'][0]['verified'] and not result['ok']
    assert len(o.runs) == 1 and result['stop']['outcome'] == 'breakpoint' and not result['polls']


def test_pending_native_stop_precedes_placement(acting):
    o = acting
    o.session.spatial_policy('assisted')
    o.session._automatic_internal_pending = {'reason': 'paused'}
    result = o.session.assisted_travel(host_plan(o))
    assert not result['ok'] and 'pending native stop' in result['error']
    assert not result['writes'] and not o.runs and not o.writes


def test_expired_spatial_deadline_never_waits_for_the_timeline(acting):
    o = acting
    o.session._rpc_deadline = 0.0
    with pytest.raises(TimeoutError):
        o.session.assisted_travel(host_plan(o))
    assert not o.runs and not o.writes


@pytest.mark.parametrize('operation', ['spatial-action', 'assisted-travel'])
@pytest.mark.parametrize('prior', [True, False])
def test_public_event_failure_retains_spatial_effect_and_stop(acting, monkeypatch, operation, prior):
    o = acting
    o.stop_on = 1
    if operation == 'assisted-travel':
        o.session.spatial_policy('assisted')
        args = dict(plan=host_plan(o))
    else:
        args = physical(o)
    event = o.session._event
    failure = RuntimeError('interrupted storage') if prior else OSError('unable to store event')
    if prior:
        failure.result = {'native_stop': 'primary'}

    def interrupt(kind, payload):
        if kind == operation:
            raise failure
        return event(kind, payload)

    monkeypatch.setattr(o.session, '_event', interrupt)
    reply = request(o, 'debug-' + operation, **args)
    assert not reply['ok'] and reply['error']['type'] == type(failure).__name__
    if prior:
        assert reply['error']['result'] == failure.result
        result = reply['error']['spatial_result']
    else:
        assert 'spatial_result' not in reply['error']
        result = reply['error']['result']
    assert result['backend'] == 'qemu-dos' and result['stop']['outcome'] == 'breakpoint'
    assert result['status'] == 'stopped' and len(o.runs) == 1 and o.closed
    if operation == 'assisted-travel':
        assert result['writes'][0]['verified'] and len(o.writes) == 1
    else:
        assert result['inputs'][0]['attempted'] and not o.writes


def test_expired_binding_id_cannot_redirect_placement_after_rebind(acting, monkeypatch):
    o, s = acting, acting.session
    s.spatial_policy('assisted')
    # Force a UUID whose leading letter is otherwise a legal name prefix.
    with monkeypatch.context() as patch:
        uid = uuid.UUID('ac1244ab-0000-4000-8000-111122223333')
        patch.setattr('fdisbull.qemu_runtime_memory.uuid', SimpleNamespace(uuid4=lambda: uid))
        expired = bind(o, name='first', space='physical')['id']
    plan = host_plan(o)
    for spec in plan['observations'].values():
        spec['runtime_memory']['binding'] = expired
    plan['writes'][0]['binding'] = expired
    s._advance_epoch()
    bind(o, name='move-state', space='physical')
    o.ram[8:12] = o.ram[:4]
    with pytest.raises(ValueError, match='reserved'):
        bind(o, name=expired, address=ADDRESS + 8, space='physical')
    fresh = bind(o, name='first', address=ADDRESS + 8, space='physical')
    assert fresh['id'] != expired
    reply = request(o, 'debug-assisted-travel', plan=plan)
    assert reply['ok'] and not reply['result']['ok']
    assert 'invalidated' in reply['result']['error']
    assert not o.writes and not o.runs
