"""Validate the selected display grid before dispatching a saved Z recipe."""
import json

import pytest

from test_z_controller import SOURCE, make_controller


def test_planar_profiles_listed_without_changing_the_default(tmp_path):
    controller, _, _, _ = make_controller(tmp_path, SOURCE)
    found = controller.handle({"verb": "list"})["result"]
    description = found["builtins"]["expect-frame"]
    for mode in ("0d", "0e", "10", "12"):
        for bits in (6, 8):
            assert f"mode{mode}h-rgb{bits}" in description
    options = found["builtin_parameters"]["expect-frame"]["optional"]
    assert options["comparison"] == "native" and options["max_mean_error"] == 0


@pytest.mark.parametrize("comparison,width,height", [
    ("mode0dh-rgb8", 320, 200), ("mode0eh-rgb8", 640, 200),
    ("mode10h-rgb6", 640, 350), ("mode12h-rgb6", 640, 480),
])
def test_planar_recipe_rechecks_grid_before_earlier_step(tmp_path, comparison, width, height):
    controller, _, _, session = make_controller(tmp_path, SOURCE)
    name = "check-screen"
    params = {"box": [0, 0, width, height], "reference": "board.png", "comparison": comparison}
    steps = [{"verb": "step"}, {"verb": "expect-frame", "params": params}]
    saved = controller.handle({"verb": "capture-action", "params": {"name": name, "steps": steps}})
    assert saved["ok"], saved
    data = json.loads(controller.recipes_path.read_bytes())
    data["actions"][name]["steps"][1]["params"]["box"][3] += 1
    controller.recipes_path.write_text(json.dumps(data))
    result = controller.handle({"verb": name})
    assert not result["ok"] and "logical" in result["error"]["message"]
    assert session.calls == [] and "count" not in controller.ctx.state


@pytest.mark.parametrize("option", [
    {"max_mean_error": 0.1}, {"cursor_band": [0, 0, 0, 1]}, {"comparison": "mode0fh-rgb8"},
])
def test_planar_rejects_unsupported_options_before_recording(tmp_path, option):
    controller, _, _, session = make_controller(tmp_path, SOURCE)
    params = {"box": [0, 0, 8, 16], "reference": "before.png", "comparison": "mode12h-rgb8", **option}
    steps = [{"verb": "step"}, {"verb": "expect-frame", "params": params}]
    result = controller.handle({"verb": "capture-action",
                                "params": {"name": "check-screen", "steps": steps, "execute": True}})
    assert not result["ok"] and not controller.recipes_path.exists()
    assert session.calls == [] and "count" not in controller.ctx.state
