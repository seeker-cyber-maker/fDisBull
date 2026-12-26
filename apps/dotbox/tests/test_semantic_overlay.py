"""Semantic overlays retain meaning while separately displaying current facts."""

from copy import deepcopy
import hashlib
from io import BytesIO

import pytest
from PIL import Image

from dotbox.debug_overlay import render_debug_overlay


BACKGROUND = (12, 24, 36, 255)
FRAME_SIZE = (200, 160)


def frame():
    image = Image.new("RGBA", FRAME_SIZE, BACKGROUND)
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def region(*, meaning="must-in", status="pass", support="source", area=None):
    return {
        "id": "castle-door", "label": "Door position clause; other guards unknown",
        "area": area or {"rect": [20, 20, 80, 60]},
        "status": status, "meaning": meaning, "support": support,
    }


def spec(png, item):
    return {
        "format": "dotbox-debug-overlay-2", "source_sha256": hashlib.sha256(png).hexdigest(),
        "source_size": [100, 80], "viewport": [0, 0, 200, 160], "regions": [item],
        "evidence": {"frame_id": 41, "mode_id": 5, "qualification": "authored frozen fixture"},
    }


def decode(result):
    with Image.open(BytesIO(result["png"])) as image:
        return image.convert("RGBA")


def in_box(point, box):
    return box is not None and box[0] <= point[0] < box[2] and box[1] <= point[1] < box[3]


@pytest.mark.parametrize("meaning,symbol", [("must-in", "IN"), ("must-out", "OUT")])
def test_requirement_result_changes_badge_without_recoloring_its_region(meaning, symbol):
    png = frame()
    results = [render_debug_overlay(png, spec(png, region(meaning=meaning, status=status)))
               for status in ("pass", "fail", "unknown")]
    rows = [result["metadata"]["regions"][0] for result in results]
    assert [row["symbol"] for row in rows] == [symbol] * 3
    assert [row["badge_text"].endswith(token) for row, token in zip(rows, ("[OK]", "[NO]", "[?]"))] == [True] * 3
    assert rows[0]["color_rgb"] == rows[1]["color_rgb"] == rows[2]["color_rgb"]
    assert all(row["style"]["semantic_color_rgb"] == row["color_rgb"] for row in rows)
    assert rows[0]["source_mask_sha256"] == rows[1]["source_mask_sha256"] == rows[2]["source_mask_sha256"]
    assert all(row["action_availability"] == "unknown" for row in rows)
    images = [decode(result) for result in results]
    native_differences = {(x, y) for y in range(160) for x in range(200)
                          if len({image.getpixel((x, y)) for image in images}) != 1}
    assert native_differences, "Requirement status must have a visible native-frame badge"
    assert all(any(in_box(point, row["badge_bbox"]) for row in rows) for point in native_differences)
    # The large lower portion of the reference region remains semantically colored.
    assert all(image.getpixel((100, 110)) == images[0].getpixel((100, 110)) for image in images)


@pytest.mark.parametrize("meaning,symbol,pattern", [
    ("visual", "V", "none"),
    ("blocked", "X", "crosshatch"),
    ("danger", "!", "dense-hatch"),
    ("hazard", "!", "sparse-hatch"),
    ("must-in", "IN", "none"),
    ("must-out", "OUT", "diagonal-hatch"),
    ("transition", "->", "none"),
])
def test_meaning_has_a_textual_symbol_and_redundant_pattern(meaning, symbol, pattern):
    png = frame()
    result = render_debug_overlay(png, spec(png, region(meaning=meaning)))
    metadata = result["metadata"]
    row = metadata["regions"][0]
    assert row["meaning"] == meaning and row["symbol"] == symbol
    assert row["style"]["pattern"] == pattern
    assert row["style"]["stroke"] == "solid"
    assert row["support"] == "source"
    assert metadata["action_availability"] == row["action_availability"] == "unknown"


def test_risk_fact_never_turns_the_danger_region_green_or_uses_ok_language():
    png = frame()
    results = [render_debug_overlay(png, spec(png, region(meaning="danger", status=status)))
               for status in ("pass", "fail", "unknown")]
    rows = [result["metadata"]["regions"][0] for result in results]
    assert [row["badge_text"].endswith(token) for row, token in zip(rows, ("[ON]", "[OFF]", "[?]"))] == [True] * 3
    assert all("[OK]" not in row["badge_text"] for row in rows)
    assert rows[0]["color_rgb"] == rows[1]["color_rgb"] == rows[2]["color_rgb"]
    red, green, blue = rows[0]["color_rgb"]
    assert red > green and red > blue
    assert rows[0]["style"]["pattern"] == "dense-hatch"


def test_reference_colors_remain_distinguishable_from_risk_and_status_colors():
    png = frame()
    colors = {}
    for meaning in ("visual", "blocked", "danger", "hazard", "must-in", "must-out", "transition"):
        result = render_debug_overlay(png, spec(png, region(meaning=meaning)))
        colors[meaning] = result["metadata"]["regions"][0]["color_rgb"]
        # This supported left edge is away from the badge and any inward /
        # outward cue. It must display the semantic color recorded in metadata.
        assert decode(result).getpixel((40, 100))[:3] == tuple(colors[meaning])
    r, g, b = colors["must-in"]
    assert r < 80 and g > 180 and b > 180  # cyan requirement
    r, g, b = colors["must-out"]
    assert r > 180 and b > 180 and g < r and g < b  # violet exclusion
    r, g, b = colors["hazard"]
    assert r > g > b  # amber conditional risk
    r, g, b = colors["transition"]
    assert b > r and b > g  # blue transition
    assert min(colors["visual"]) >= 235
    assert max(colors["blocked"]) - min(colors["blocked"]) < 40


def test_unknown_meaning_is_explicitly_unknown_even_with_a_supplied_pass_fact():
    png = frame()
    result = render_debug_overlay(png, spec(png, region(meaning="unknown", status="pass", support="candidate")))
    row = result["metadata"]["regions"][0]
    assert row["meaning"] == "unknown" and row["symbol"] == "?"
    assert row["support"] == "candidate"
    assert row["action_availability"] == "unknown"


def test_candidate_danger_must_not_receive_the_supported_danger_color():
    png = frame()
    with pytest.raises(ValueError, match="Candidate danger"):
        render_debug_overlay(png, spec(png, region(meaning="danger", support="candidate")))


def test_evidence_support_changes_outline_without_changing_spatial_status():
    png = frame()
    candidate = render_debug_overlay(png, spec(png, region(meaning="must-in", support="candidate")))
    source = render_debug_overlay(png, spec(png, region(meaning="must-in", support="source")))
    observed = render_debug_overlay(png, spec(png, region(meaning="must-in", support="observed")))
    rows = [result["metadata"]["regions"][0] for result in (candidate, source, observed)]
    assert [row["style"]["stroke"] for row in rows] == ["dashed", "solid", "solid"]
    assert [row["status"] for row in rows] == ["pass"] * 3
    assert rows[0]["color_rgb"] == rows[1]["color_rgb"] == rows[2]["color_rgb"]
    images = [decode(result) for result in (candidate, source, observed)]
    # A long native top edge contains both solid portions and actual dash gaps.
    edge = [(x, 40) for x in range(40, 160)
            if not any(in_box((x, 40), row["badge_bbox"]) for row in rows)]
    assert sum(images[0].getpixel(point) != images[1].getpixel(point) for point in edge) >= 8
    assert sum(images[0].getpixel(point) == images[1].getpixel(point) for point in edge) >= 8
    assert all(images[1].getpixel((x, y)) == images[2].getpixel((x, y))
               for y in range(160) for x in range(200))


def test_disjoint_semantic_mask_retains_its_unpainted_gap():
    png = frame()
    area = {"row_runs": [[y, start, end] for y in range(20, 60) for start, end in ((20, 40), (70, 90))]}
    result = render_debug_overlay(png, spec(png, region(meaning="blocked", area=area)))
    image = decode(result)
    row = result["metadata"]["regions"][0]
    assert row["source_bbox"] == [20, 20, 90, 60]
    assert row["projected_bbox"] == [40, 40, 180, 120]
    assert all(image.getpixel((x, y)) == BACKGROUND for y in range(80, 120) for x in range(100, 120))
    assert image.getpixel((50, 100)) != BACKGROUND
    assert image.getpixel((160, 100)) != BACKGROUND


def test_must_out_paints_the_positive_reference_area_without_complementing_it():
    png = frame()
    result = render_debug_overlay(png, spec(png, region(meaning="must-out", area={"rect": [30, 30, 60, 60]})))
    image = decode(result)
    row = result["metadata"]["regions"][0]
    assert row["source_bbox"] == [30, 30, 60, 60]
    assert row["projected_bbox"] == [60, 60, 120, 120]
    assert image.getpixel((90, 100)) != BACKGROUND
    # Outward ticks and the small status badge may extend beyond the reference
    # boundary. The large distant exterior must remain the original game image.
    assert all(image.getpixel((x, y)) == BACKGROUND for x in range(0, 30) for y in range(0, 160))
    assert all(image.getpixel((x, y)) == BACKGROUND for x in range(170, 200) for y in range(0, 160))


def test_v2_preserves_original_frame_spec_and_evidence():
    png = frame()
    document = spec(png, region())
    original = deepcopy(document)
    result = render_debug_overlay(png, document)
    assert document == original
    assert result["metadata"]["format"] == "dotbox-debug-overlay-2"
    assert result["metadata"]["source_sha256"] == hashlib.sha256(png).hexdigest()
    assert result["metadata"]["evidence"] == original["evidence"]
    assert result["metadata"]["native_frame_size"] == [200, 160]
    assert result["metadata"]["legend_bbox"][1] == 160
    document["evidence"]["frame_id"] = 999
    assert result["metadata"]["evidence"]["frame_id"] == 41


def test_v1_status_colored_format_still_renders_with_its_original_contract():
    png = frame()
    document = spec(png, region())
    document["format"] = "dotbox-debug-overlay-1"
    document["regions"] = [{"id": "legacy", "label": "Legacy diagnostic", "area": {"rect": [20, 20, 80, 60]},
                            "status": "pass", "role": "activation"}]
    result = render_debug_overlay(png, document)
    row = result["metadata"]["regions"][0]
    assert result["metadata"]["format"] == "dotbox-debug-overlay-1"
    red, green, blue = row["color_rgb"]
    assert green > red and green > blue
    assert row["role"] == "activation" and row["status"] == "pass"


@pytest.mark.parametrize("field,value", [
    ("meaning", "walkable"), ("meaning", ""), ("meaning", None),
    ("support", "certain"), ("support", ""), ("support", None),
])
def test_v2_rejects_unrecognized_semantics_or_evidence_support(field, value):
    png = frame()
    item = region()
    item[field] = value
    with pytest.raises(ValueError):
        render_debug_overlay(png, spec(png, item))


@pytest.mark.parametrize("mutation", ["legacy-role", "missing-meaning", "missing-support", "custom-color"])
def test_v2_rejects_mixed_or_incomplete_region_contracts(mutation):
    png = frame()
    item = region()
    if mutation == "legacy-role":
        item["role"] = "activation"
    elif mutation == "custom-color":
        item["color_rgb"] = [0, 255, 0]
    else:
        del item[mutation.removeprefix("missing-")]
    with pytest.raises(ValueError):
        render_debug_overlay(png, spec(png, item))
