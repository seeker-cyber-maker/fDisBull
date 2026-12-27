"""One authored guest per spatial route with independent IRQ and tick evidence."""
from test_qemu_clock_budget_native import clock_runtime, clock_disk
from test_qemu_scene_act_native import definition, launch, state, PRESS
from test_qemu_spatial_actions import field, spatial, predicate, travel


def fields():
    # Fixed fixture marker and unused tail byte stand in for room and Y.
    return dict(room=field('action-state', 0), x=field('action-state', 4, 'u16'),
                y=field('action-state', 28), ticks=field('action-state', 6, 'u16'))


def test_native_spatial_physical_action(tmp_path, clock_runtime, clock_disk):
    with launch(tmp_path, clock_runtime, clock_disk) as fixture:
        project, debug = fixture['project'], fixture['debug']
        scene = project.debug_save_scene('actor', definition())
        args = spatial(project, scene, fields(), ord('M'), PRESS, guest=500)
        debug.spatial_policy('physical', fair_play=True)
        assert debug.capabilities['spatial_action']
        result = debug.spatial_action(**args)
        assert result['ok'] and result['complete'], result.get('error')
        assert result['before']['point'] == [0, 0] and result['after']['point'][0] > 0
        live = state(debug, fixture['bound'])
        assert live['makes'] == live['breaks'] == 1 and live['count'] == 2 and live['held'] == 0


def test_native_assisted_travel_observes_original_guest_ticks(tmp_path, clock_runtime, clock_disk):
    with launch(tmp_path, clock_runtime, clock_disk) as fixture:
        project, debug = fixture['project'], fixture['debug']
        scene = project.debug_save_scene('actor', definition())
        debug.spatial_policy('assisted')
        assert debug.capabilities['assisted_travel']
        edit = dict(binding='action-state', offset=4, type='u16', value=3)
        plan = travel(scene, fields(), ord('M'), edit)
        plan['until'] = {'all': [plan['until'], predicate('ticks', 0, 'gt')]}
        result = debug.assisted_travel(plan)
        assert result['ok'] and result['complete'], result.get('error')
        assert result['before']['values']['x'] == result['before']['values']['ticks'] == 0
        assert result['after']['values']['ticks'] > 0 and 0 < result['guest_elapsed_ms'] <= 200
        assert len(result['writes']) == 1 and result['writes'][0]['verified']
        live = state(debug, fixture['bound'])
        assert live['position'] == 3 and live['count'] == live['held'] == 0
