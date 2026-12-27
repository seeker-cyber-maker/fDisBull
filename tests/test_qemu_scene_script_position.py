"""Saved-script coverage of the opt-in calibrated scene-click path."""
import pytest

from test_qemu_dos_source_admission import owned
from test_qemu_runtime_memory import ram
from test_qemu_movement import moving
from test_qemu_scene_interaction import frame
from test_qemu_scene_position import motion
from test_qemu_scene_script import canary, saved
from test_qemu_scene_act import script


@pytest.mark.parametrize('stop', [None, 1, 4])
def test_saved_click_with_calibrated_motion(motion, stop):
    o = motion
    o.stop_on = stop
    click = dict(o.args, op='scene-click', scene=o.saved['id'])
    report = saved(o.project, o.session, click, dict(op='assert', value=1, equals=1))
    result = report['steps'][0]['result']
    if stop is None:
        assert report['ok'] and result['status'] == 'matched'
        assert len(result['positioning']['steps']) == 3 and o.edges == [1, 0]
    else:
        assert not report['ok'] and len(report['steps']) == 1
        assert result['status'] == 'stopped' and len(o.runs) == stop
        assert o.edges == ([] if stop == 1 else [1])
        assert report['input_cleanup'] is None and not o.closed


@pytest.mark.parametrize('failure', ['default', 'invalid', 'calibration', 'budget', 'packet-limit'])
def test_motion_preflight_before_prior_effect(motion, failure):
    o = motion
    click = dict(o.args, op='scene-click', scene=o.saved['id'])
    if failure == 'default': del click['position_cursor']
    if failure == 'invalid': click['position_cursor'] = 1
    if failure == 'calibration': o.ratio = [16, 16]
    if failure == 'budget': o.position = o.raw = [302, 88]
    if failure == 'packet-limit': o.position = o.raw = [0, 88]
    with pytest.raises(ValueError):
        o.session.script(script(canary(), click))
    assert not o.runs and not o.deliveries and not o.writes
