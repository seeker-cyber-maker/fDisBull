"""Recover necessary source conditions for specific AGI pickup instructions."""

import re
from copy import deepcopy

from .agi_geometry import SPATIAL_OPERATIONS, lift_condition

# AGI 2.917 completion instructions name a flag directly, including move.obj.v.
# A later completion can write that flag even after an intervening reset.
_COMPLETION_OPERAND = {
    "sound": 1,
    "end.of.loop": 1,
    "reverse.loop": 1,
    "move.obj": 4,
    "move.obj.v": 4,
    "follow.ego": 2,
}
_PRESERVE_FLAG = {
    "goto",
    "increment",
    "decrement",
    "assignn",
    "assignv",
    "addn",
    "addv",
    "subn",
    "subv",
    "mul.n",
    "mul.v",
    "div.n",
    "div.v",
    "lindirectv",
    "rindirect",
    "lindirectn",
    "get",
    "get.v",
    "drop",
    "put",
    "put.v",
}
_READ_ONLY_TESTS = {
    "false",
    "equaln",
    "equalv",
    "lessn",
    "lessv",
    "greatern",
    "greaterv",
    "isset",
    "isset.v",
    "has",
    "obj.in.room",
    "controller",
    "have.key",
    "compare.strings",
    *SPATIAL_OPERATIONS,
}


def _walk(edges, starts, *, stop=None, omit=None, limit=None):
    """Reach instruction boundaries, stopping before either excluded node."""
    seen, pending = set(), list(starts)
    while pending:
        at = pending.pop()
        if at == stop or at == omit or at in seen or at not in edges:
            continue
        seen.add(at)
        if limit is not None and len(seen) > limit:
            break
        pending.extend(edges[at].values())
    return seen


def _graph(logic):
    if not isinstance(logic, dict) or logic.get("status") != "decoded":
        raise ValueError("Expected decoded LOGIC")
    ir, source = logic.get("ir"), logic.get("source")
    if not isinstance(ir, dict) or not isinstance(source, dict):
        raise ValueError("Expected source-bound IR")
    digest = source.get("sha256")
    if (
        not isinstance(digest, str)
        or not re.fullmatch("[0-9a-f]{64}", digest)
        or ir.get("resource_sha256") != digest
    ):
        raise ValueError("IR/source identity mismatch")
    rows = ir.get("instructions")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 4096:
        raise ValueError("Expected 1..4096 IR instructions")
    span = logic.get("code_span")
    if (
        not isinstance(span, list)
        or len(span) != 2
        or not all(type(x) is int for x in span)
        or not 0 <= span[0] < span[1] <= 65536
    ):
        raise ValueError("Invalid LOGIC code span")
    nodes, edges = {}, {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Expected an IR instruction")
        at = row.get("offset")
        if type(at) is not int or not span[0] <= at < span[1] or at in nodes:
            raise ValueError("Invalid or duplicate IR offset")
        operands, tokens = row.get("operands"), row.get("conditions", [])
        if not isinstance(row.get("operation"), str) or not isinstance(operands, list):
            raise ValueError("Invalid IR instruction")
        if not isinstance(tokens, list) or any(
            not isinstance(token, dict) for token in tokens
        ):
            raise ValueError("Invalid IR conditions")
        successors = row.get("successors")
        if not isinstance(successors, list) or len(successors) > 2:
            raise ValueError("Invalid CFG successors")
        targets = {}
        for edge in successors:
            if not isinstance(edge, dict):
                raise ValueError("Invalid CFG edge")
            kind, dst = edge.get("kind"), edge.get("offset")
            if (
                kind not in ("true", "false", "branch", "fallthrough")
                or kind in targets
                or type(dst) is not int
            ):
                raise ValueError("Invalid CFG edge")
            targets[kind] = dst
        if row["operation"] == "if" and targets.keys() != {"true", "false"}:
            raise ValueError("Expected two IF successors")
        nodes[at], edges[at] = row, targets

    if any(
        dst not in nodes and dst != span[1]
        for targets in edges.values()
        for dst in targets.values()
    ):
        raise ValueError("CFG target is not an instruction boundary")
    entries = logic.get("entry_offsets")
    if (
        not isinstance(entries, list)
        or not entries
        or len(entries) > len(rows) + 1
        or any(
            type(at) is not int or (at not in nodes and at != span[1]) for at in entries
        )
        or span[0] not in nodes
    ):
        raise ValueError("Invalid entry offsets")
    roots = {span[0], *entries}
    for at, row in nodes.items():
        if row["operation"] == "set.scan.start":
            roots.update(edges[at].values())
    live = sorted(_walk(edges, roots))
    parents = {at: set() for at in live}
    for at in live:
        for dst in edges[at].values():
            if dst in parents:
                parents[dst].add(at)
    return nodes, edges, roots, live, parents


def _direct_flag(operands):
    if len(operands) == 1 and type(operands[0]) is int and 0 <= operands[0] <= 255:
        return operands[0]
    return None


def _preserves(row, flag):
    operation = row["operation"]
    if operation == "if":
        # A successful said consumes input by setting AGI flag 4.
        return all(
            token.get("marker") in ("not", "or")
            or token.get("operation") in _READ_ONLY_TESTS
            or (token.get("operation") == "said" and flag != 4)
            for token in row.get("conditions", [])
        )
    if operation in ("set", "reset", "toggle"):
        dest = _direct_flag(row["operands"])
        return dest is not None and dest != flag
    # Completion targets for the whole reachable LOGIC are checked separately.
    return operation in _PRESERVE_FLAG or operation in _COMPLETION_OPERAND


def _producers(nodes, edges, roots, live, parents):
    """A join is a source only when every entry went through the same diamond."""
    diamonds, pending = {}, set()
    for at in live:
        row = nodes[at]
        op = row["operation"]
        if op in _COMPLETION_OPERAND:
            arg = _COMPLETION_OPERAND[op]
            if (
                len(row["operands"]) != arg + 1
                or _direct_flag(row["operands"][arg:]) is None
            ):
                raise ValueError("Invalid completion flag operand")
            pending.add(row["operands"][arg])
        if op != "reset":
            continue
        flag = _direct_flag(row["operands"])
        test = edges[at].get("fallthrough")
        if flag is None or test not in parents or nodes[test]["operation"] != "if":
            continue
        tokens = nodes[test].get("conditions", [])
        if len(tokens) != 1 or tokens[0].get("operation") not in SPATIAL_OPERATIONS:
            continue
        setter, join = edges[test]["true"], edges[test]["false"]
        if (
            setter not in parents
            or join not in parents
            or not at < test < setter < join
        ):
            continue
        if (
            nodes[setter]["operation"] != "set"
            or nodes[setter]["operands"] != [flag]
            or edges[at] != {"fallthrough": test}
            or edges[setter] != {"fallthrough": join}
        ):
            continue
        if (
            {test, setter, join} & roots
            or parents[test] != {at}
            or parents[setter] != {test}
            or parents[join] != {test, setter}
        ):
            continue
        diamonds.setdefault(flag, {})[join] = (at, test, setter)
    return {flag: joins for flag, joins in diamonds.items() if flag not in pending}


def _guard_flag(row):
    tokens = row.get("conditions", [])
    if (
        row["operation"] == "if"
        and len(tokens) == 2
        and tokens[0].get("marker") == "not"
        and tokens[1].get("operation") == "isset"
        and isinstance(tokens[1].get("operands"), list)
    ):
        return _direct_flag(tokens[1]["operands"])
    return None


def _guard_origins(nodes, live, parents, roots, diamonds):
    """Meet agreeing forward predecessors. Entries and back edges carry no fact."""
    origins = {}
    for flag, joins in diamonds.items():
        after = {}
        for at in live:
            origin = joins.get(at)
            if origin is None and at not in roots:
                incoming = {after.get(parent) for parent in parents[at]}
                if len(incoming) == 1:
                    origin = incoming.pop()
            if origin is not None:
                if _guard_flag(nodes[at]) == flag:
                    origins[at] = (flag, origin)
                if _preserves(nodes[at], flag):
                    after[at] = origin
    return origins


def _requires_command(row):
    """A positive said outside OR is necessary to enter the true branch."""
    if row["operation"] != "if":
        return False
    in_or = negated = required = False
    for token in row.get("conditions", []):
        if token.get("marker") == "or":
            in_or = not in_or
        elif token.get("marker") == "not":
            negated = True
        else:
            if token.get("operation") == "said" and not in_or and not negated:
                required = True
            negated = False
    return required and not in_or and not negated


def _command_block(at, edges, roots, parents):
    start, end = edges[at]["true"], edges[at]["false"]
    if not at < start < end:
        return set()
    block = _walk(edges, [start], stop=end, limit=128)
    if not block or len(block) > 128 or block & roots:
        return set()
    for site in block:
        if (
            not start <= site < end
            or parents[site] - block - {at}
            or any(dst <= site or dst > end for dst in edges[site].values())
        ):
            return set()
    return block


def link_pickup_constraints(logic, *, actor_widths=None):
    """Find forward, source-bound reset/position/set and refusal/get pairs.

    The evidence concerns explicit instructions in this LOGIC. Other LOGICs,
    pre-existing engine state, position freshness and live action admission
    remain unresolved.
    """
    nodes, edges, roots, live, parents = _graph(logic)
    diamonds = _producers(nodes, edges, roots, live, parents)
    guards = _guard_origins(nodes, live, parents, roots, diamonds)
    links, lifted = [], {}
    for command in live:
        if not guards or not _requires_command(nodes[command]):
            continue
        block = _command_block(command, edges, roots, parents)
        end, start = edges[command]["false"], edges[command]["true"]
        for guard in sorted(block & guards.keys()):
            # True is the refusal (!isset); only its false arm can enable get.
            rejected = _walk(edges, [edges[guard]["true"]], stop=end)
            if any(nodes[at]["operation"] in ("get", "get.v") for at in rejected):
                continue
            accepted = _walk(edges, [edges[guard]["false"]], stop=end)
            bypass = _walk(edges, [start], omit=guard, stop=end)
            effects = [
                nodes[at]
                for at in sorted(accepted - bypass)
                if nodes[at]["operation"] == "get"
            ]
            if not effects:
                continue
            if len(links) >= 128:
                raise ValueError("Pickup link budget exceeded")
            flag, (reset, test, setter) = guards[guard]
            if test not in lifted:
                clause = lift_condition(logic, test, actor_widths=actor_widths)
                if (
                    clause["ordered_tokens"] != nodes[test]["conditions"]
                    or clause["successors"] != nodes[test]["successors"]
                ):
                    raise ValueError("IR and condition census disagree")
                lifted[test] = clause
            clause = lifted[test]
            links.append(
                {
                    "source": deepcopy(clause["source"]),
                    "flag": {"namespace": "flag", "number": flag},
                    "reset_offset": reset,
                    "set_offset": setter,
                    "command_offset": command,
                    "refusal_offset": guard,
                    "accepted_flag_value": True,
                    "meaning": "must-in",
                    "spatial_guards": deepcopy(clause["spatial_guards"]),
                    "command_conditions": deepcopy(nodes[command]["conditions"]),
                    "ordered_guards": [
                        deepcopy(nodes[at])
                        for at in sorted(block)
                        if nodes[at]["operation"] == "if"
                    ],
                    "pickup_effects": deepcopy(effects),
                    "action_availability": "unknown",
                    "qualification": "Necessary for these local get instructions; external effects and runtime state unresolved",
                }
            )
    return {
        "format": "dotbox-agi-pickup-links-1",
        "links": links,
        "action_availability": "unknown",
    }
