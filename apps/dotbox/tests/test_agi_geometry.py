"""Authored spatial guards: interaction poses stay distinct from safe routes."""

from copy import deepcopy

import pytest

from dotbox import agi_scenes, spatial_map
from dotbox.agi_geometry import activation_zone, lift_condition, visual_bounds


def points(zone):
    """Interpret the public half-open row-run format independently."""
    return {(x, y) for y, x0, x1 in zone["row_runs"] for x in range(x0, x1)}


def atom(operation, operands, offset=3):
    opcodes = {"posn": 11, "obj.in.box": 16, "center.posn": 17, "right.posn": 18,
               "isset": 7, "said": 14}
    return {"offset": offset, "opcode": opcodes[operation],
            "operation": operation, "operands": operands}


def logic_row(tokens):
    return {
        "logic": 7, "source": {"sha256": "a" * 64}, "status": "decoded",
        "conditions": [{"offset": 2, "ordered_tokens": tokens,
                        "successors": [{"kind": "true", "offset": 22},
                                       {"kind": "false", "offset": 40}],
                        "qualification": "low_level_ir"}],
    }


def test_inclusive_posn_tests_baseline_left_point_not_sprite_containment():
    rect = [3, 2, 5, 4]
    zone = activation_zone("posn", rect, actor_width=3, width=9, height=7)
    assert points(zone) == {(x, y) for x in (3, 4, 5) for y in (2, 3, 4)}
    assert (5, 4) in points(zone)  # Both inclusive rectangle edges count.
    assert (6, 4) not in points(zone)
    assert visual_bounds({"x": 5, "y": 4, "width": 3, "height": 4}) == [5, 1, 7, 4]
    # The rendered top and right extend outside the predicate rectangle; that
    # does not change a predicate testing the left baseline point.


def test_obj_in_box_requires_the_entire_horizontal_baseline():
    zone = activation_zone("obj.in.box", [3, 2, 5, 4], actor_width=3, width=9, height=7)
    assert points(zone) == {(3, y) for y in (2, 3, 4)}
    assert (4, 3) not in points(zone)  # Partial overlap is not containment.
    assert (2, 3) not in points(zone)


@pytest.mark.parametrize("operation,actor_width,expected_x", [
    ("center.posn", 3, {2, 3, 4}),
    ("center.posn", 4, {1, 2, 3}),
    ("right.posn", 3, {1, 2, 3}),
    ("right.posn", 4, {0, 1, 2}),
])
def test_center_and_right_predicates_shift_the_ego_anchor(operation, actor_width, expected_x):
    zone = activation_zone(operation, [3, 2, 5, 4], actor_width=actor_width, width=10, height=7)
    assert points(zone) == {(x, y) for x in expected_x for y in (2, 3, 4)}


def test_negated_containment_includes_partial_overlap_but_not_offscreen_poses():
    positive = points(activation_zone("obj.in.box", [3, 2, 5, 4], actor_width=3, width=8, height=7))
    negative = points(activation_zone("obj.in.box", [3, 2, 5, 4], actor_width=3,
                                     negated=True, width=8, height=7))
    valid = {(x, y) for x in range(6) for y in range(7)}
    assert negative == valid - positive
    assert (4, 3) in negative  # Overlaps the box but is not wholly inside.
    assert (6, 3) not in negative  # Its baseline would extend beyond the grid.
    assert not positive & negative


def test_width_changes_recompute_the_anchor_zone_instead_of_reusing_visual_box():
    small = points(activation_zone("obj.in.box", [2, 1, 5, 3], actor_width=2, width=10, height=6))
    large = points(activation_zone("obj.in.box", [2, 1, 5, 3], actor_width=4, width=10, height=6))
    assert {x for x, y in small if y == 2} == {2, 3, 4}
    assert {x for x, y in large if y == 2} == {2}


def test_reversed_source_rectangle_is_false_and_not_is_its_valid_pose_complement():
    # These byte operands are possible source data even though no point can
    # satisfy their inequalities. Do not reorder them into a different guard.
    positive = activation_zone("posn", [5, 1, 2, 3], actor_width=3, width=8, height=6)
    negative = activation_zone("posn", [5, 1, 2, 3], actor_width=3,
                               negated=True, width=8, height=6)
    assert points(positive) == set()
    assert points(negative) == {(x, y) for x in range(6) for y in range(6)}


def test_visual_bounds_preserve_an_offscreen_rendered_top():
    assert visual_bounds({"x": 4, "y": 1, "width": 2, "height": 4}) == [4, -2, 5, 1]


def test_lift_keeps_order_polarity_other_guards_and_branch_successors():
    tokens = [
        {"offset": 3, "marker": "or"},
        atom("posn", [0, 2, 1, 5, 3], 4),
        {"offset": 10, "marker": "not"},
        atom("center.posn", [0, 2, 1, 5, 3], 11),
        {"offset": 17, "marker": "or"},
        atom("isset", [20], 18),
        atom("said", [2, 7, 0, 8, 0], 20),
    ]
    row = logic_row(tokens)
    before = deepcopy(row)
    result = lift_condition(row, 2, actor_widths={0: 3}, width=10, height=6)
    assert row == before
    assert result["ordered_tokens"] == tokens
    assert result["successors"] == row["conditions"][0]["successors"]
    assert result["action_availability"] == "unknown"
    guards = result["spatial_guards"]
    assert len(guards) == 2
    assert [(g["predicate"], g["negated"], g["screen_object"]) for g in guards] == [
        ("posn", False, 0), ("center.posn", True, 0)]
    for guard in guards:
        assert guard["rect_inclusive"] == [2, 1, 5, 3]
        assert guard["actor_width"] == 3
        assert guard["source"]
    # Retaining an OR group must not imply that all spatial guards are ANDed,
    # and retaining a stateful said clause must not evaluate/consume it.


def test_unknown_width_retains_source_predicate_without_inventing_pose_geometry():
    row = logic_row([atom("obj.in.box", [4, 2, 1, 5, 3])])
    result = lift_condition(row, 2, width=10, height=6)
    guard = result["spatial_guards"][0]
    assert guard["screen_object"] == 4
    assert guard["predicate"] == "obj.in.box"
    assert guard["anchor_zone"] is None and guard["actor_width"] is None
    assert result["action_availability"] == "unknown"


def test_actual_authored_census_conditions_lift_with_not_or_and_source_offsets(tmp_path):
    # if (NOT obj.in.box(0,...) OR posn(0,...)) AND isset(f20): new.room(8)
    # Both source rectangles and the target room are unit fixtures.
    tests = bytes([252, 253, 16, 0, 2, 1, 5, 3,
                   11, 0, 6, 1, 8, 3, 252, 7, 20])
    body = bytes([18, 8])
    code = b"\xff" + tests + b"\xff" + len(body).to_bytes(2, "little") + body + b"\0"
    payload = len(code).to_bytes(2, "little") + code + bytes([0, 2, 0])
    (tmp_path / "LOGDIR").write_bytes(b"\xff" * 21 + bytes(3))
    for name in ("PICDIR", "VIEWDIR", "SNDDIR"):
        (tmp_path / name).write_bytes(b"")
    (tmp_path / "VOL.0").write_bytes(b"\x12\x34\0" + len(payload).to_bytes(2, "little") + payload)
    doc = agi_scenes.inspect_scenes(tmp_path, profile="2.917", include_ir=True)
    row = doc["logics"][0]
    assert row["logic"] == 7 and row["status"] == "decoded"
    lifted = lift_condition(row, 2, actor_widths={0: 2}, width=10, height=6)
    assert lifted["ordered_tokens"] == row["conditions"][0]["ordered_tokens"]
    assert [g["predicate"] for g in lifted["spatial_guards"]] == ["obj.in.box", "posn"]
    first, second = lifted["spatial_guards"]
    assert first["negated"] is True and second["negated"] is False
    assert first["source"]["predicate_offset"] == 5
    assert second["source"]["predicate_offset"] == 11
    assert first["source"]["offset_origin"] == "logic_payload_byte"
    assert lifted["source"]["resource_sha256"] == row["source"]["sha256"]
    assert lifted["action_availability"] == "unknown"
    assert [r["target"]["values"] for r in row["references"] if r["operation"] == "new.room"] == [[8]]


def test_invalid_source_identity_is_rejected_without_mutating_the_census_row():
    row = logic_row([atom("posn", [0, 2, 1, 5, 3])])
    row["source"]["sha256"] = "not a resource identity"
    before = deepcopy(row)
    with pytest.raises(ValueError):
        lift_condition(row, 2, actor_widths={0: 2}, width=10, height=6)
    assert row == before


@pytest.mark.parametrize("options", [
    {"operation": "distance"}, {"operation": []},
    {"actor_width": 0}, {"actor_width": True},
    {"rect": [2, True, 5, 3]},
    {"negated": 1}, {"width": True}, {"height": 0},
])
def test_malformed_or_unsupported_geometry_is_rejected(options):
    arguments = {"operation": "posn", "rect": [2, 1, 5, 3],
                 "actor_width": 3, "width": 10, "height": 6}
    arguments.update(options)
    with pytest.raises(ValueError):
        activation_zone(**arguments)


def spatial_doc(zone, *, conditional=False, kind="object"):
    return {
        "format": "fdisbull-spatial-map-1",
        "source": {"sha256": "a" * 64, "context": "authored", "room": "fixture",
                   "resource": "authored-priority-plane"},
        "space": {"name": "agi", "width": 10, "height": 6, "unit": "logical-pixel"},
        "actor": {"width": 2, "height": 1, "anchor": [0, 0]},
        "known": {"rect": [0, 0, 10, 6]}, "safe": {"rect": [0, 0, 10, 6]},
        "layers": [
            {"id": "authored-gap", "kind": "hazard", "area": {"rect": [4, 0, 5, 6]},
             **({"when": "gap_active"} if conditional else {})},
            {"id": "activation", "kind": kind, "area": zone},
        ],
        "evidence": {"fixture": {"description": "Authored footprint and activation geometry"}},
    }


def test_activation_zone_composes_with_existing_route_checks_across_hazard():
    zone = activation_zone("obj.in.box", [6, 1, 8, 4], actor_width=2, width=10, height=6)
    doc = spatial_doc(zone)
    assert spatial_map.spatial_check(doc, [1, 2])["classification"] == "clear"
    assert spatial_map.spatial_check(doc, [7, 2])["classification"] == "clear"
    candidates = {p for p in points(zone) if spatial_map.spatial_check(doc, p)["classification"] == "clear"}
    assert candidates == {(x, y) for x in (6, 7) for y in range(1, 5)}
    assert spatial_map.plan_route(doc, [1, 2], [7, 2])["status"] == "no_route"
    # Endpoint validity alone cannot authorize crossing the intervening hazard.


def test_portal_activation_mask_is_not_a_routable_endpoint():
    zone = activation_zone("posn", [6, 1, 8, 4], actor_width=2, width=10, height=6)
    doc = spatial_doc(zone, conditional=True, kind="portal")
    conditions = {"gap_active": False}
    assert (7, 2) in points(zone)
    assert spatial_map.spatial_check(doc, [7, 2], conditions=conditions)["classification"] == "clear"
    result = spatial_map.plan_route(doc, [1, 2], [7, 2], conditions=conditions)
    assert result["status"] == "endpoint_not_clear"
    assert result["path"] == []


def test_unknown_hazard_condition_is_not_promoted_to_a_safe_route():
    zone = activation_zone("posn", [6, 1, 8, 4], actor_width=2, width=10, height=6)
    doc = spatial_doc(zone, conditional=True)
    assert spatial_map.spatial_check(doc, [3, 2])["classification"] == "unknown"
    assert spatial_map.plan_route(doc, [1, 2], [7, 2])["status"] == "no_route"
    assert spatial_map.plan_route(doc, [1, 2], [7, 2], conditions={"gap_active": False})["status"] == "found"


def test_pickup_requires_an_exterior_but_nearby_pose_and_clear_baseline():
    nearby = activation_zone("posn", [1, 1, 5, 4], actor_width=2, width=10, height=6)
    outside = activation_zone("posn", [3, 2, 4, 2], actor_width=2,
                              negated=True, width=10, height=6)
    # An explicitly AND-composed authored example: proximity and exterior
    # anchor are distinct from the item's separate collision footprint.
    zone = {"intersection": [nearby, outside]}
    doc = spatial_doc(nearby)
    doc["layers"] = [
        {"id": "item-baseline", "kind": "obstacle", "area": {"rect": [3, 2, 5, 3]}},
        {"id": "pickup-activation", "kind": "object", "area": zone},
    ]
    # The spatial-map validator independently checks the compiled intersection.
    for point in ([1, 2], [2, 2], [5, 2]):
        doc["layers"][1]["interaction_points"] = [point]
        spatial_map.validate_spatial_map(doc)
    for point in ([0, 2], [3, 2]):
        doc["layers"][1]["interaction_points"] = [point]
        with pytest.raises(ValueError, match="Interaction point must lie inside its zone"):
            spatial_map.validate_spatial_map(doc)
    del doc["layers"][1]["interaction_points"]
    candidates = {
        p for p in points(nearby) & points(outside)
        if spatial_map.spatial_check(doc, p)["classification"] == "clear"
    }
    assert (1, 2) in candidates and (5, 2) in candidates
    assert (0, 2) not in candidates  # Outside, but too far for this source guard.
    assert (3, 2) not in candidates  # Anchor is inside the excluded region.
    assert (2, 2) not in candidates  # Anchor outside; baseline still hits item.
