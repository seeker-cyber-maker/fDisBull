"""Lift AGI spatial clauses into ego-anchor masks without executing a script.

Each mask describes left-baseline anchors for a single source predicate.
DotBox checks terrain, hazards and route policy separately.
"""

from copy import deepcopy
import re


SPATIAL_OPERATIONS = {
    "posn": "left_baseline_point",
    "obj.in.box": "whole_baseline",
    "center.posn": "center_baseline_point",
    "right.posn": "right_baseline_point",
}


def _integer(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} must be an integer in {low}..{high}")
    return value


def _dimensions(width, height):
    _integer(width, 1, 160, "logical width")
    _integer(height, 1, 168, "logical height")


def visual_bounds(pose):
    """Return the current cel's inclusive render rectangle from its baseline.

    Drawing/occlusion and observation freshness are separate. Offscreen portions
    remain explicit instead of being silently clipped into a different box.
    """
    if not isinstance(pose, dict) or not {"x", "y", "width", "height"} <= set(pose):
        raise ValueError("Pose requires x, y and current cel width/height")
    x = _integer(pose["x"], -32768, 32767, "x")
    y = _integer(pose["y"], -32768, 32767, "y")
    w = _integer(pose["width"], 1, 255, "cel width")
    h = _integer(pose["height"], 1, 255, "cel height")
    return [x, y - h + 1, x + w - 1, y]


def activation_zone(operation, rect, *, actor_width, negated=False, width=160, height=168):
    """Return spatial-map row runs for valid left-baseline anchor positions.

    AGI rectangles include both endpoints; row runs use exclusive right ends.
    A negated whole-baseline containment admits partial overlaps. This mask
    evaluates only the selected spatial atom, including its NOT modifier.
    """
    _dimensions(width, height)
    if not isinstance(operation, str) or operation not in SPATIAL_OPERATIONS:
        raise ValueError("Unsupported AGI spatial predicate")
    _integer(actor_width, 1, width, "actor width")
    if type(negated) is not bool:
        raise ValueError("negated must be boolean")
    if not isinstance(rect, (list, tuple)) or len(rect) != 4:
        raise ValueError("Expected four inclusive rectangle coordinates")
    x0, y0, x1, y1 = [_integer(v, 0, 255, "rectangle coordinate") for v in rect]
    shift = {"posn": 0, "obj.in.box": 0,
             "center.posn": actor_width // 2, "right.posn": actor_width - 1}[operation]
    runs = []
    for y in range(height):
        start = None
        # Terrain validity uses the complete baseline footprint separately.
        # First exclude positions whose footprint would cross room bounds.
        for x in range(width - actor_width + 1):
            horizontal = (x >= x0 and x + actor_width - 1 <= x1) if operation == "obj.in.box" else x0 <= x + shift <= x1
            matched = horizontal and y0 <= y <= y1
            if matched != negated:
                if start is None:
                    start = x
            elif start is not None:
                runs.append([y, start, x])
                start = None
        if start is not None:
            runs.append([y, start, width - actor_width + 1])
    return {"row_runs": runs}


def lift_condition(logic, condition_offset, *, actor_widths=None, width=160, height=168):
    """Lift one census IF without flattening NOT/OR or executing other guards.

    Widths come from the caller.
    A missing width leaves that atom's anchor mask unknown. No object type
    heuristic turns a door/item label into an inside/outside interaction rule.
    """
    _dimensions(width, height)
    if not isinstance(logic, dict) or logic.get("status") != "decoded":
        raise ValueError("Expected a decoded AGI census LOGIC")
    number = _integer(logic.get("logic"), 0, 255, "logic number")
    identity = logic.get("source")
    if not isinstance(identity, dict):
        raise ValueError("Expected source resource identity")
    digest = identity.get("sha256")
    if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise ValueError("Expected source resource hash")
    _integer(condition_offset, 0, 65535, "condition offset")
    widths = {}
    if actor_widths is not None:
        if not isinstance(actor_widths, dict) or len(actor_widths) > 256:
            raise ValueError("actor_widths must map screen-object IDs to cel widths")
        for key, value in actor_widths.items():
            if isinstance(key, str) and re.fullmatch(r"0|[1-9][0-9]{0,2}", key):
                key = int(key)
            _integer(key, 0, 255, "screen-object ID")
            if key in widths:
                raise ValueError("Duplicate screen-object ID")
            widths[key] = _integer(value, 1, width, "actor width")
    conditions = logic.get("conditions")
    if not isinstance(conditions, list) or len(conditions) > 4096:
        raise ValueError("Expected bounded census conditions")
    selected = [row for row in conditions if isinstance(row, dict) and row.get("offset") == condition_offset]
    if len(selected) != 1:
        raise ValueError("Select exactly one source condition offset")
    row = selected[0]
    tokens = row.get("ordered_tokens")
    if not isinstance(tokens, list) or not 1 <= len(tokens) <= 64:
        raise ValueError("Expected 1..64 ordered condition tokens")
    source = {"logic": number, "resource_sha256": digest,
              "condition_offset": condition_offset, "offset_origin": "logic_payload_byte"}
    guards, negate, in_or, or_atoms = [], False, False, 0
    for token in tokens:
        if not isinstance(token, dict):
            raise ValueError("Condition tokens must be objects")
        marker = token.get("marker")
        if marker is not None:
            if marker == "not" and not negate:
                negate = True
            elif marker == "or" and not negate:
                if in_or and not or_atoms:
                    raise ValueError("Empty OR group")
                in_or, or_atoms = not in_or, 0
            else:
                raise ValueError("Invalid condition marker sequence")
            continue
        operation = token.get("operation")
        if not isinstance(operation, str):
            raise ValueError("Condition token requires its operation")
        if in_or:
            or_atoms += 1
        if operation in SPATIAL_OPERATIONS:
            if len(guards) == 8:
                raise ValueError("Spatial condition exceeds eight atom budget")
            operands = token.get("operands")
            if not isinstance(operands, list) or len(operands) != 5:
                raise ValueError("Spatial predicate requires object and rectangle")
            values = [_integer(v, 0, 255, "spatial operand") for v in operands]
            at = _integer(token.get("offset"), 0, 65535, "predicate offset")
            obj, rect = values[0], values[1:]
            aw = widths.get(obj)
            guards.append({
                "predicate": operation, "screen_object": obj,
                "rect_inclusive": rect, "negated": negate,
                "anchor_rule": SPATIAL_OPERATIONS[operation], "actor_width": aw,
                "anchor_zone": None if aw is None else activation_zone(
                    operation, rect, actor_width=aw, negated=negate, width=width, height=height),
                "geometry_basis": "supplied cel width; not runtime-qualified" if aw is not None else "current cel width unknown",
                "source": {**source, "predicate_offset": at},
            })
        negate = False
    if negate or in_or:
        raise ValueError("Unclosed condition marker")
    return {
        "source": source, "ordered_tokens": deepcopy(tokens),
        "successors": deepcopy(row.get("successors", [])), "spatial_guards": guards,
        "action_availability": "unknown",
        "claim": "Individual source spatial atoms only; other guards, reachability and hazards remain separate",
    }
