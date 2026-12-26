"""Portable clicks target one stationary screenshot owned by the current session."""
import json

import pytest

from test_z_portable_session import owner, request, success


TARGET = dict(x=79, y=24, cell_grid=[80, 25])
PRESS = {'verb': 'session-press', 'params': {'key': 'a'}}


def pointer(session, *, error=None):
    shot = dict(artifact='c' * 32, sha256='d' * 64,
                metadata=dict(width=720, height=400, mode_id=17, frame_id=91, private=True))
    receipt = (dict(held=True, delivered=False, op=17, queued=2) if getattr(session, 'backend_name', '') == 'rust-dos'
               else dict(accepted=True, delivery='queued'))

    def screenshot(name, *, hooks=True):
        session.calls.append(('screenshot', hooks))
        return dict(shot, name=name)

    def click(x, y, *, button, hold_ms, mode_id, frame_id=None):
        session.calls.append(('click', x, y, button, hold_ms, mode_id, frame_id))
        if error:
            raise error
        return dict(receipt, private=True, transition_verified=True)

    session.screenshot, session.click = screenshot, click
    return shot, receipt


@pytest.mark.parametrize('backend,frame_id,options', [
    ('dosbox', None, {}),
    ('rust-dos', 91, dict(placement='center')),
    ('dosbox', 91, dict(button='middle', hold_ms=1)),
    ('rust-dos', 91, dict(button='right', hold_ms=1000))])
def test_click_uses_measured_cell_and_capture_identity(tmp_path, backend, frame_id, options):
    with owner(tmp_path, backend) as controller:
        session = controller.ctx.d
        shot, receipt = pointer(session)
        if frame_id is None:
            del shot['metadata']['frame_id']
        listing = success(controller, 'list')
        assert listing['builtin_parameters']['session-click'] == {
            'required': ['x', 'y', 'cell_grid'],
            'optional': {'button': 'left', 'hold_ms': 80, 'placement': 'center'}}
        result = success(controller, 'session-click', **TARGET, **options)
        assert result['placement'] == 'center'
        button, hold = options.get('button', 'left'), options.get('hold_ms', 80)
        assert session.calls == [('screenshot', False), ('click', 715, 392, button, hold, 17, frame_id)]
        assert (result['backend'], result['run']) == (backend, session.run_id)
        assert (result['x'], result['y'], result['button'], result['hold_ms']) == (715, 392, button, hold)
        assert result['cell'] == dict(column=79, row=24, columns=80, rows=25, width=9, height=16)
        assert result['frame_phase'] == 'before_queued_click'
        frame = result['frame']
        assert (frame['artifact'], frame['sha256']) == (shot['artifact'], shot['sha256'])
        assert (frame['width'], frame['height'], frame['mode_id'], frame.get('frame_id')) == (720, 400, 17, frame_id)
        assert 'private' not in frame and result['click'] == receipt
        assert not result.get('transition_verified')


@pytest.mark.parametrize('backend,grid,size,mode,point', [
    ('dosbox', [320, 200], (320, 200), None, (319, 199)),
    ('dosbox', [80, 25], (720, 400), None, (715, 392)),
    ('dosbox', [640, 480], (640, 480), None, (639, 479)),
    ('rust-dos', [320, 200], (640, 400), 0x13, (638, 398)),
    ('rust-dos', [80, 25], (640, 400), 3, (632, 384)),
    ('rust-dos', [640, 480], (640, 480), 0x12, (639, 479))])
def test_dosbox_placement_at_last_cell(tmp_path, backend, grid, size, mode, point):
    with owner(tmp_path, backend) as controller:
        shot, receipt = pointer(controller.ctx.d)
        shot['metadata'].update(width=size[0], height=size[1])
        if mode is not None:
            shot['metadata']['video_mode'] = mode
        result = success(controller, 'session-click', x=grid[0] - 1, y=grid[1] - 1,
                         cell_grid=grid, placement='dosbox')
        assert result['placement'] == 'dosbox' and result['click'] == receipt
        assert (result['x'], result['y']) == point
        assert result['frame'].get('video_mode') == mode
        assert controller.ctx.d.calls == [('screenshot', False), ('click', *point, 'left', 80, 17, 91)]


@pytest.mark.parametrize('backend,grid,size,mode', [
    ('dosbox', [320, 200], (640, 400), None),
    ('dosbox', [80, 25], (640, 400), None),
    ('dosbox', [640, 480], (1280, 960), None),
    ('rust-dos', [320, 200], (320, 200), 0x13),
    ('rust-dos', [80, 25], (720, 400), 3),
    ('rust-dos', [640, 480], (1280, 960), 0x12),
    ('rust-dos', [320, 200], (640, 400), 3),
    ('rust-dos', [80, 25], (640, 400), 0x13),
    ('rust-dos', [640, 480], (640, 480), 0x13),
    ('rust-dos', [80, 25], (640, 400), None),
    ('rust-dos', [80, 25], (640, 400), 3.0)])
def test_dosbox_placement_refuses_incompatible_frame(tmp_path, backend, grid, size, mode):
    with owner(tmp_path, backend) as controller:
        shot, _ = pointer(controller.ctx.d)
        shot['metadata'].update(width=size[0], height=size[1])
        if mode is not None:
            shot['metadata']['video_mode'] = mode
        reply = request(controller, 'session-click', x=0, y=0, cell_grid=grid, placement='dosbox')
        assert not reply['ok'] and controller.ctx.d.calls == [('screenshot', False)]


@pytest.mark.parametrize('invalid', [
    dict(placement='corner'), dict(placement=None), dict(placement='dosbox', cell_grid=[80, 50]),
    dict(x=True), dict(y=25), dict(cell_grid=[80, 0]), dict(button='double'),
    dict(hold_ms=True), dict(hold_ms=1.0), dict(hold_ms=0), dict(hold_ms=1001),
    dict(mode_id=17), dict(frame_id=91)])
def test_bad_click_prevents_capture_and_earlier_key(tmp_path, invalid):
    with owner(tmp_path, 'rust-dos') as controller:
        pointer(controller.ctx.d)
        params = dict(TARGET, **invalid)
        assert not request(controller, 'session-click', **params)['ok']
        steps = [PRESS, {'verb': 'session-click', 'params': params}]
        assert not request(controller, 'capture-action', name='trial', steps=steps, execute=True)['ok']
        assert not controller.recipes_path.exists() and controller.ctx.d.calls == []


def test_edited_route_revalidated_before_first_key(tmp_path):
    with owner(tmp_path, 'dosbox') as controller:
        pointer(controller.ctx.d)
        steps = [PRESS, {'verb': 'session-click', 'params': TARGET}]
        success(controller, 'capture-action', name='trial', steps=steps)
        content = json.loads(controller.recipes_path.read_bytes())
        content['actions']['trial']['steps'][1]['params']['x'] = 80
        controller.recipes_path.write_text(json.dumps(content))
        assert not request(controller, 'trial')['ok']
        assert controller.ctx.d.calls == []


@pytest.mark.parametrize('backend,field', [
    ('dosbox', 'mode_id'), ('rust-dos', 'frame_id'), ('rust-dos', 'mode_id'),
    ('rust-dos', 'width'), ('dosbox', 'height'), ('dosbox', 'artifact'), ('rust-dos', 'sha256')])
def test_incomplete_screenshot_never_dispatches(tmp_path, backend, field):
    with owner(tmp_path, backend) as controller:
        shot, _ = pointer(controller.ctx.d)
        source = shot if field in shot else shot['metadata']
        del source[field]
        assert not request(controller, 'session-click', **TARGET)['ok']
        assert controller.ctx.d.calls == [('screenshot', False)]


def test_fractional_cell_refused_after_measurement(tmp_path):
    with owner(tmp_path, 'rust-dos') as controller:
        pointer(controller.ctx.d)
        assert not request(controller, 'session-click', x=0, y=0, cell_grid=[81, 25])['ok']
        assert controller.ctx.d.calls == [('screenshot', False)]


def test_uncertain_click_is_not_retried_or_followed_by_key(tmp_path):
    with owner(tmp_path, 'rust-dos') as controller:
        pointer(controller.ctx.d, error=RuntimeError('click receipt unavailable'))
        steps = [{'verb': 'session-click', 'params': TARGET}, PRESS]
        success(controller, 'capture-action', name='trial', steps=steps)
        reply = request(controller, 'trial')
        assert not reply['ok'] and 'click receipt unavailable' in json.dumps(reply['error'])
        target = reply['unconfirmed_click']
        assert target['placement'] == 'center'
        assert target['frame']['artifact'] == 'c' * 32 and target['run'] == controller.ctx.d.run_id
        assert (target['x'], target['y']) == (715, 392) and 'click' not in target
        assert controller.ctx.d.calls == [('screenshot', False), ('click', 715, 392, 'left', 80, 17, 91)]


@pytest.mark.parametrize('change', [
    {'run': 'stale'}, {'sha256': 'invalid'}, {'artifact': ''},
    {'metadata': {'mode_id': True}}, {'metadata': {'frame_id': -1}},
    {'metadata': {'frame_id': 1 << 53}}, {'metadata': {'width': 0}}])
def test_invalid_frame_cannot_trigger_a_click(tmp_path, change):
    with owner(tmp_path, 'rust-dos') as controller:
        shot, _ = pointer(controller.ctx.d)
        if 'metadata' in change:
            shot['metadata'].update(change['metadata'])
        else:
            shot.update(change)
        reply = request(controller, 'session-click', **TARGET)
        assert not reply['ok'] and 'unconfirmed_click' not in reply
        assert controller.ctx.d.calls == [('screenshot', False)]


@pytest.mark.parametrize('backend,change', [
    ('dosbox', {'accepted': False}), ('dosbox', {'accepted': 1}),
    ('rust-dos', {'held': False}), ('rust-dos', {'delivered': True}),
    ('rust-dos', {'op': True}), ('rust-dos', {'queued': 0}), ('rust-dos', {'queued': True}),
    ('rust-dos', {'delivered': 0}), ('rust-dos', {'run': 'other'}),
    ('rust-dos', {'frame_id': 90}), ('rust-dos', {'mode_id': 18}),
    ('rust-dos', {'button': 'right'}), ('rust-dos', {'x': 714})])
def test_disagreement_after_submission_retains_target_once(tmp_path, backend, change):
    with owner(tmp_path, backend) as controller:
        shot, receipt = pointer(controller.ctx.d)
        receipt.update(change)
        reply = request(controller, 'session-click', **TARGET)
        assert not reply['ok']
        assert reply['unconfirmed_click']['frame']['sha256'] == shot['sha256']
        assert len(controller.ctx.d.calls) == 2


def test_completed_click_does_not_require_a_pending_operation(tmp_path):
    with owner(tmp_path, 'rust-dos') as controller:
        _, receipt = pointer(controller.ctx.d)
        receipt.clear()
        receipt.update(held=False, delivered=True)
        assert success(controller, 'session-click', **TARGET)['click'] == receipt


@pytest.mark.parametrize('verb,params', [
    ('run', {}), ('run', {'guest_ms': False}), ('run', {'guest_ms': 100, 'timeout_ms': -1}),
    ('expect-frame', {'box': [0, 0, 1, 1]}),
    ('expect-frame', {'reference': 'before.png', 'box': [0, 0, 1, 1], 'comparison': 'auto'}),
    ('expect-frame', {'reference': 'before.png', 'box': [0, 0, 1, 401], 'comparison': 'text80-rgb6'}),
    ('expect-frame', {'reference': 'before.png', 'box': [0, 0, 321, 1], 'comparison': 'mode13h-rgb6'})])
def test_invalid_followup_refused_before_queuing_click(tmp_path, verb, params):
    with owner(tmp_path, 'dosbox') as controller:
        pointer(controller.ctx.d)
        steps = [{'verb': 'session-click', 'params': TARGET}, {'verb': verb, 'params': params}]
        reply = request(controller, 'capture-action', name='select', steps=steps, execute=True)
        assert not reply['ok']
        assert controller.ctx.d.calls == []
        assert not controller.recipes_path.exists()


def test_preflight_allows_a_reference_created_by_an_earlier_frame(tmp_path):
    with owner(tmp_path, 'dosbox') as controller:
        steps = [{'verb': 'frame', 'params': {'output': 'before.png'}},
                 {'verb': 'session-click', 'params': TARGET},
                 {'verb': 'expect-frame', 'params': {'reference': 'before.png', 'box': [0, 0, 640, 400],
                                                     'comparison': 'text80-rgb8'}}]
        success(controller, 'capture-action', name='select', steps=steps)
        assert not (tmp_path / 'before.png').exists() and not controller.ctx.d.calls
