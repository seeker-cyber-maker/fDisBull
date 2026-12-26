"""Frozen overlay acceptance checks against authored pixels, not game assets."""

from copy import deepcopy
import hashlib
import io

import pytest
from PIL import Image

from dotbox.debug_overlay import render_debug_overlay


BACKGROUND = (12, 24, 36, 255)


def frame(size=(12, 9)):
    image = Image.new("RGBA", size, BACKGROUND)
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def region(area, *, identity="door", status="pass", role="activation"):
    return {"id": identity, "label": identity, "area": area, "status": status, "role": role}


def spec(png, regions, *, source_size=None, viewport=None):
    return {
        "format": "dotbox-debug-overlay-1", "source_sha256": hashlib.sha256(png).hexdigest(),
        "source_size": source_size or [4, 3], "viewport": viewport or [2, 1, 10, 7],
        "regions": regions, "evidence": {
            "frame_id": 73, "mode_id": 5, "room": 1,
            "source": {"logic_sha256": "a" * 64, "condition_offset": 42},
            "qualification": "authored fixture; not a live action verdict",
        },
    }


def decoded(result):
    with Image.open(io.BytesIO(result["png"])) as image:
        return image.convert("RGBA")


def changed_native_pixels(result, size):
    image = decoded(result)
    return {(x, y) for y in range(size[1]) for x in range(size[0])
            if image.getpixel((x, y)) != BACKGROUND}


def test_native_offset_and_half_open_bounds_change_only_the_expected_pixels():
    png = frame()
    result = render_debug_overlay(png, spec(png, [region({"rect": [1, 1, 3, 2]})]))
    # Two logical columns and one row become a 4x2 rectangle, with the
    # viewport's (2,1) native offset. Right/bottom edges remain exclusive.
    expected = {(x, y) for x in (4, 5, 6, 7) for y in (3, 4)}
    assert changed_native_pixels(result, (12, 9)) == expected
    assert result["metadata"]["regions"][0]["source_bbox"] == [1, 1, 3, 2]
    assert result["metadata"]["regions"][0]["projected_bbox"] == [4, 3, 8, 5]
    assert result["metadata"]["viewport"] == [2, 1, 10, 7]
    assert result["metadata"]["native_frame_size"] == [12, 9]
    assert result["metadata"]["legend_bbox"][1] == 9
    assert decoded(result).height > 9


def test_nonintegral_nearest_projection_uses_cells_instead_of_a_scaled_outline():
    png = frame((11, 9))
    document = spec(png, [region({"rect": [1, 0, 2, 1]})],
                    source_size=[3, 2], viewport=[2, 3, 9, 8])
    result = render_debug_overlay(png, document)
    # At 3->7 columns, the middle cell owns three native columns; at 2->5
    # rows, the first cell owns two rows. These are explicit expected pixels.
    assert changed_native_pixels(result, (11, 9)) == {
        (4, 3), (5, 3), (6, 3), (4, 4), (5, 4), (6, 4),
    }
    assert result["metadata"]["regions"][0]["projected_bbox"] == [4, 3, 7, 5]


def test_disjoint_row_runs_do_not_fill_their_enclosing_box():
    png = frame((18, 14))
    area = {"row_runs": [[2, 0, 2], [2, 4, 7]]}
    result = render_debug_overlay(png, spec(png, [region(area)],
                                          source_size=[8, 5], viewport=[1, 2, 17, 12]))
    expected = {(x, y) for x in (1, 2, 3, 4, 9, 10, 11, 12, 13, 14) for y in (6, 7)}
    assert changed_native_pixels(result, (18, 14)) == expected
    image = decoded(result)
    assert all(image.getpixel((x, 6)) == BACKGROUND for x in (5, 6, 7, 8))


def test_clipped_mask_with_a_hole_preserves_the_hole_and_right_margin():
    png = frame((8, 5))
    negative = {"subtract": [{"rect": [0, 0, 7, 5]}, {"rect": [2, 1, 5, 4]}]}
    result = render_debug_overlay(png, spec(png, [region(negative, identity="not-posn")],
                                          source_size=[8, 5], viewport=[0, 0, 8, 5]))
    expected = ({(x, y) for x in range(7) for y in (0, 4)}
                | {(x, y) for x in (0, 1, 5, 6) for y in (1, 2, 3)})
    assert changed_native_pixels(result, (8, 5)) == expected
    assert all(decoded(result).getpixel((7, y)) == BACKGROUND for y in range(5))


def test_green_red_amber_statuses_and_roles_never_assert_action_availability():
    png = frame((7, 3))
    regions = [
        region({"rect": [1, 1, 2, 2]}, identity="ego-bounds", status="pass", role="visual"),
        region({"rect": [3, 1, 4, 2]}, identity="door-guard", status="fail"),
        region({"rect": [5, 1, 6, 2]}, identity="terrain", status="unknown", role="hazard"),
    ]
    result = render_debug_overlay(png, spec(png, regions, source_size=[7, 3], viewport=[0, 0, 7, 3]))
    image = decoded(result)
    green, red, amber = (image.getpixel(point) for point in ((1, 1), (3, 1), (5, 1)))
    assert green[1] > green[0] and green[1] > green[2]
    assert red[0] > red[1] and red[0] > red[2]
    assert amber[0] > amber[1] > amber[2]
    metadata = result["metadata"]
    assert [(row["number"], row["status"], row["role"]) for row in metadata["regions"]] == [
        (1, "pass", "visual"), (2, "fail", "activation"), (3, "unknown", "hazard"),
    ]
    assert metadata["action_availability"] == "unknown"
    assert all(row["action_availability"] == "unknown" for row in metadata["regions"])
    assert metadata["disclosure"] == "Spatial diagnostics only; action availability unknown"


def test_original_capture_and_spec_are_unchanged_and_evidence_is_retained_independently():
    png = frame()
    original = png[:]
    document = spec(png, [region({"rect": [1, 1, 2, 2]})])
    before = deepcopy(document)
    result = render_debug_overlay(png, document)
    assert png == original and document == before
    assert result["metadata"]["source_sha256"] == hashlib.sha256(original).hexdigest()
    assert result["metadata"]["sha256"] == hashlib.sha256(result["png"]).hexdigest()
    assert result["metadata"]["evidence"] == before["evidence"]
    assert result["metadata"]["evidence"]["frame_id"] == 73
    assert result["metadata"]["evidence"]["mode_id"] == 5
    assert render_debug_overlay(png, document) == result
    document["evidence"]["source"]["condition_offset"] = 99
    assert result["metadata"]["evidence"]["source"]["condition_offset"] == 42


def test_source_hash_mismatch_is_rejected():
    png = frame()
    document = spec(png, [])
    document["source_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="hash mismatch"):
        render_debug_overlay(png, document)


@pytest.mark.parametrize("viewport", [[-1, 1, 10, 7], [2, -1, 10, 7],
                                     [2, 1, 13, 7], [2, 1, 10, 10], [2, 1, 2, 7]])
def test_viewport_outside_capture_or_empty_is_rejected(viewport):
    png = frame()
    with pytest.raises(ValueError, match="Viewport"):
        render_debug_overlay(png, spec(png, [], viewport=viewport))


def test_duplicate_region_ids_are_rejected():
    png = frame()
    document = spec(png, [region({"rect": [0, 0, 1, 1]}), region({"rect": [2, 0, 3, 1]})])
    with pytest.raises(ValueError, match="unique"):
        render_debug_overlay(png, document)


@pytest.mark.parametrize("number", [float("nan"), float("inf"), float("-inf")])
def test_nonfinite_evidence_is_rejected(number):
    png = frame()
    document = spec(png, [])
    document["evidence"]["measurement"] = {"latency": number}
    with pytest.raises(ValueError, match="finite"):
        render_debug_overlay(png, document)


@pytest.mark.parametrize("label", ["bad\nlabel", "bad\x00label", "x" * 97])
def test_bad_or_excessive_legend_text_is_rejected(label):
    png = frame()
    item = region({"rect": [0, 0, 1, 1]})
    item["label"] = label
    with pytest.raises(ValueError, match="Region label"):
        render_debug_overlay(png, spec(png, [item]))


def test_oversized_logical_space_and_excessive_regions_are_rejected():
    png = frame()
    with pytest.raises(ValueError, match="million pixels"):
        render_debug_overlay(png, spec(png, [], source_size=[1025, 1024]))
    regions = [region({"rect": [0, 0, 1, 1]}, identity=f"region-{i}") for i in range(33)]
    with pytest.raises(ValueError, match="32"):
        render_debug_overlay(png, spec(png, regions))
