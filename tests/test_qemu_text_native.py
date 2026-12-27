"""One fresh IRQ1 guest per route. Never replay an uncertain delivery."""
import pytest

from test_qemu_clock_budget_native import clock_runtime, clock_disk
from test_qemu_scene_act_native import definition, launch, state, stable_clock, delivered_press
from test_qemu_text import author, command


@pytest.mark.parametrize('route', ['text', 'workflow'])
def test_native_pinned_projection_press(tmp_path, clock_runtime, clock_disk, route):
    with launch(tmp_path, clock_runtime, clock_disk) as fixture:
        project, debug = fixture['project'], fixture['debug']
        scene = project.debug_save_scene('actor', definition())
        root = tmp_path / 'resources'
        workflow, projection = author(project, root, scene)
        debug.spatial_policy('physical', fair_play=True)
        before = stable_clock(debug.clock_observe())
        observation = debug.workflow_observe(workflow['id'], resource_root=root, action='private-step')
        assert observation['observation']['status'] == 'matched'
        view = debug.text_observe(projection['id'], resource_root=root)
        assert view['complete'] and view['policy']['fair_play']
        assert view == debug.text_observe(projection['id'], resource_root=root)
        assert stable_clock(debug.clock_observe()) == before
        assert state(debug, fixture['bound'])['count'] == 0
        if route == 'text':
            reply = debug.text_act(projection['id'], command(view), resource_root=root)
            assert reply['status'] == 'success', reply
        else:
            reply = debug.workflow_act(workflow['id'], 'private-step', resource_root=root, timeout_ms=6000)
            assert reply['result']['complete']
        started, done = project.debug_workflow_receipts(workflow['id'])
        assert started['attempt'] == done['attempt'] and done['status'] == 'returned'
        result = done['result']
        assert result['effect']['matched'] and result['input']['completed']
        delivered_press(result['input']['arm'], result['input']['delivery'], complete=True)
        assert project.debug_scene_observation(result['observation'])['result'] == result
        final = state(debug, fixture['bound'])
        assert final['position'] > 0 and final['held'] == 0
        assert final['makes'] == final['breaks'] == 1 and final['count'] == 2
        assert final['edges'].startswith('1e9e')
