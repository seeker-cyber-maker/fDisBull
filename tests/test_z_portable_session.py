"""Portable Z recipes share operations across controllers, never live save slots."""
import json

import pytest

from test_z_controller import SOURCE, make_controller


def request(controller, verb, **params):
    return controller.handle({'verb': verb, 'params': params})


def success(controller, verb, **params):
    reply = request(controller, verb, **params)
    assert reply['ok'], reply
    return reply['result']


def owner(tmp_path, backend):
    controller, _, _, session = make_controller(tmp_path, SOURCE)
    rust = backend == 'rust-dos'
    if rust:
        session.backend_name = backend
    session.run_id = ('a' if rust else 'b') * 32
    session.observation = (dict(state='paused', stop_seq=3, state_seq=4) if rust else
                           dict(state='stopped', session_id='local', state_revision=7))
    session.checkpoint = dict(artifact=('c' if rust else 'd') * 32, sha256='e' * 64)

    def status():
        session.calls.append('status')
        return dict(session.observation, run=session.run_id, version=1, live=True, mapping={'large': True})

    def keyboard():
        session.calls.append('keyboard')
        return {'keyboard': {'pending_events': 2, 'owned_keys': 0, 'owned_leases': ['private']}}

    def press(key, *, modifiers=()):
        session.calls.append(('press', key, list(modifiers)))
        return {'queued': 2, 'delivered': False} if rust else {'accepted': True, 'delivery': 'queued'}

    def save():
        session.calls.append('save')
        return dict(session.checkpoint, run=session.run_id, metadata={'private': True})

    def load(artifact, **options):
        assert options == ({'expected_sha256': session.checkpoint['sha256']} if rust else {})
        session.calls.append(('load', artifact))
        return {'artifact': artifact, 'metadata': {'private': True}}

    session.status, session.keyboard_state, session.keyboard_press = status, keyboard, press
    session.save_state, session.load_state = save, load
    return controller


@pytest.fixture(params=['dosbox', 'rust-dos'])
def controller(tmp_path, request):
    with owner(tmp_path, request.param) as active:
        yield active


def test_discovery_and_validation_precede_guest_operations(controller):
    listing = success(controller, 'list')
    contracts = json.loads(json.dumps(listing['builtin_parameters']))
    for name, required, optional in [
        ('session-status', [], {}), ('session-keyboard', [], {}),
        ('session-press', ['key'], {'modifiers': []}),
        ('session-save', ['slot'], {'replace': False}), ('session-restore', ['slot'], {}),
    ]:
        assert name in listing['builtins']
        assert contracts[name] == {'required': required, 'optional': optional}
        params = {key: 'a' for key in required}
        assert not request(controller, name, session_id='other', **params)['ok']

    for params in [dict(key='bogus'), dict(key='a', modifiers=['ctrl', 'ctrl']),
                   dict(key='a', modifiers='shift'), dict(key='a', hold_ms=1)]:
        assert not request(controller, 'session-press', **params)['ok']
    for slot in ('', '../A', 'path/to/file'):
        assert not request(controller, 'session-save', slot=slot)['ok']
    assert not request(controller, 'session-restore', artifact='f' * 32)['ok']
    if getattr(controller.ctx.d, 'backend_name', None) == 'rust-dos':
        assert 'call' not in listing['builtins']
        assert not request(controller, 'call', method='session.status')['ok']
    assert controller.ctx.d.calls == []


def test_same_recipe_uses_current_owner_without_advancing_guest(tmp_path):
    steps = [{'verb': 'session-save', 'params': {'slot': 'A'}},
             {'verb': 'session-status'},
             {'verb': 'session-restore', 'params': {'slot': 'A'}},
             {'verb': 'session-press', 'params': {'key': 'a', 'modifiers': ['shift']}},
             {'verb': 'session-keyboard'}]
    for backend in ('dosbox', 'rust-dos'):
        with owner(tmp_path, backend) as active:
            session = active.ctx.d
            if backend == 'dosbox':
                success(active, 'capture-action', name='trial', steps=steps)
            else:
                assert not request(active, 'session-restore', slot='A')['ok']
            result = success(active, 'trial')
            assert result['transition_verified'] is False
            for item in result['steps']:
                assert (item['run'], item['backend']) == (session.run_id, backend)
            saved, status, restored, press, keyboard = result['steps']
            for item in (saved, restored):
                assert dict(session.checkpoint, slot='A').items() <= item.items()
                assert 'metadata' not in item
            assert dict(session.observation, version=1, live=True, slots=['A']).items() <= status.items()
            assert 'mapping' not in status
            assert press['key'] == 'a' and press['modifiers'] == ['shift']
            if backend == 'rust-dos':
                assert press['queued'] == 2 and press['delivered'] is False
            else:
                assert press['accepted'] is True and press['delivery'] == 'queued'
            assert keyboard['keyboard'] == {'pending_events': 2, 'owned_keys': 0}
            assert session.calls == ['save', 'status', ('load', session.checkpoint['artifact']),
                                     ('press', 'a', ['shift']), 'keyboard']


def test_failed_replacement_preserves_saved_artifact(controller):
    session = controller.ctx.d
    saved = success(controller, 'session-save', slot='B')
    assert not request(controller, 'session-save', slot='B')['ok']
    assert not request(controller, 'session-restore', slot='B', artifact='f' * 32)['ok']
    assert session.calls == ['save']

    def failed_save():
        session.calls.append('failed save')
        raise RuntimeError('checkpoint unavailable')

    save = session.save_state
    session.save_state = failed_save
    assert not request(controller, 'session-save', slot='B', replace=True)['ok']
    success(controller, 'session-restore', slot='B')
    assert session.calls == ['save', 'failed save', ('load', saved['artifact'])]
    session.save_state = save
    session.checkpoint = dict(artifact='f' * 32, sha256='1' * 64)
    success(controller, 'session-save', slot='B', replace=True)
    success(controller, 'session-restore', slot='B')
    assert session.calls[-2:] == ['save', ('load', 'f' * 32)]
    success(controller, 'session-save', slot='A')
    assert success(controller, 'session-status')['slots'] == ['A', 'B']


def test_slot_belongs_to_controller_even_with_same_backend_and_run_label(tmp_path):
    with owner(tmp_path, 'rust-dos') as first:
        success(first, 'session-save', slot='A')
    with owner(tmp_path, 'rust-dos') as second:
        assert success(second, 'session-status')['slots'] == []
        assert not request(second, 'session-restore', slot='A')['ok']
        assert second.ctx.d.calls == ['status']


def test_failed_queued_recipe_does_not_repeat_input(controller):
    def failed_keyboard():
        controller.ctx.d.calls.append('keyboard')
        raise RuntimeError('input observation unavailable')

    controller.ctx.d.keyboard_state = failed_keyboard
    success(controller, 'capture-action', name='trial', steps=[
        {'verb': 'session-press', 'params': {'key': 'enter'}},
        {'verb': 'session-keyboard'},
        {'verb': 'session-status'}])
    controller.ctx.work_queue('add', id='job', operation={'verb': 'trial'})
    reply = request(controller, 'run-work')
    assert not reply['ok']
    progress, = reply['recipe_progress']
    assert progress['active_step'] == 1
    assert progress['completed_steps'][0]['key'] == 'enter'
    assert success(controller, 'run-work')['status'] == 'no_ready_work'
    assert controller.ctx.d.calls == [('press', 'enter', []), 'keyboard']


def test_bad_late_key_does_not_capture_or_start_a_route(controller):
    for verb, params in [('session-save', dict(slot='../bad')),
                         ('session-save', dict(slot='A', replace=1)),
                         ('session-press', dict(key='escape', modifiers=['shift', 'shift'])),
                         ('session-press', dict(key='a', session_id='unknown'))]:
        steps = [{'verb': 'session-press', 'params': dict(key='a')},
                 {'verb': verb, 'params': params}]
        response = request(controller, 'capture-action', name='bad', steps=steps, execute=True)
        assert not response['ok']
        assert not controller.recipes_path.exists() and not controller.ctx.d.calls


def test_ambiguous_restore_is_not_reported_as_confirmed(controller):
    session = controller.ctx.d
    saved = success(controller, 'session-save', slot='A')
    session.load_state = lambda artifact, **kw: dict(artifact=artifact, sha256='0' * 64)
    response = request(controller, 'session-restore', slot='A')
    assert not response['ok'] and 'effects' in response
    session.load_state = lambda artifact, **kw: dict(artifact=artifact, sha256=saved['sha256'],
                                                     framebuffer='invalidated_until_next_completed_frame')
    restored = success(controller, 'session-restore', slot='A')
    assert restored['framebuffer'] == 'invalidated_until_next_completed_frame'
    session.run_id = 'replacement'
    session.load_state = lambda *args, **kw: pytest.fail('different owner must not dispatch')
    assert not request(controller, 'session-restore', slot='A')['ok']


def test_session_status_checks_owner_before_returning_native_fields(controller):
    d = controller.ctx.d
    d.session_id = 'first'
    d.status = lambda: dict(run=d.run_id, session_id='some-other-process', state='stopped')
    assert not request(controller, 'session-status')['ok']
    d.status = lambda: dict(run='unrelated', session_id='first', state='stopped')
    assert not request(controller, 'session-status')['ok']


def test_edit_to_a_captured_route_is_checked_before_the_first_key(controller):
    press = {'verb': 'session-press', 'params': {'key': 'a'}}
    success(controller, 'capture-action', name='pair', steps=[press, press])
    content = json.loads(controller.recipes_path.read_bytes())
    content['actions']['pair']['steps'][1]['params']['key'] = 'unknown-key'
    controller.recipes_path.write_text(json.dumps(content))
    assert not request(controller, 'pair')['ok'] and controller.ctx.d.calls == []
    # A broken recipe must not prevent inspection of the retained process.
    assert success(controller, 'session-status')['live']


@pytest.mark.parametrize('key,modifiers', [('f12', ['ctrl']), ('s', ['shift', 'ctrl'])])
def test_rust_reserved_chords_disable_only_dependent_recipes(tmp_path, key, modifiers):
    press = {'verb': 'session-press', 'params': dict(key=key, modifiers=modifiers)}
    with owner(tmp_path, 'dosbox') as first:
        success(first, 'capture-action', name='reserved', steps=[press])
        success(first, 'capture-action', name='chord', steps=[{'verb': 'step'}, {'verb': 'reserved'}])
        success(first, 'capture-action', name='other', steps=[{'verb': 'session-status'}])
    with owner(tmp_path, 'rust-dos') as second:
        listing = success(second, 'list')
        assert set(listing['unavailable_actions']) == {'reserved', 'chord'}
        assert 'reserves' in listing['unavailable_reasons']['chord']
        assert not second.handle(press)['ok']
        assert not request(second, 'chord')['ok']
        assert 'count' not in second.ctx.state and second.ctx.d.calls == []
        assert success(second, 'other')['steps'][0]['state'] == 'paused'


def test_preflight_simulates_nested_slot_changes_without_repeating_input(controller):
    save = {'verb': 'session-save', 'params': dict(slot='A')}
    restore = {'verb': 'session-restore', 'params': dict(slot='A')}
    press = {'verb': 'session-press', 'params': dict(key='b')}
    success(controller, 'capture-action', name='back', steps=[restore])
    success(controller, 'capture-action', name='trial', steps=[press, save, {'verb': 'back'}])
    success(controller, 'capture-action', name='missing', steps=[press, {'verb': 'back'}])
    assert not request(controller, 'missing')['ok'] and not controller.ctx.d.calls
    success(controller, 'trial')
    calls = controller.ctx.d.calls.copy()
    assert len(calls) == 3
    assert not request(controller, 'trial')['ok']
    assert not request(controller, 'capture-action', name='again', steps=[press, save], execute=True)['ok']
    controller.ctx.work_queue('add', id='job', operation={'verb': 'trial'})
    assert not request(controller, 'run-work')['ok']
    assert [t['id'] for t in controller.ctx.work_queue('ready')['ready']] == ['job']
    assert controller.ctx.d.calls == calls
