from copy import deepcopy

import pytest
from test_agi import _bundle, _inspect, _payload

from dotbox.agi_links import link_pickup_constraints


def _conditional(tokens, body):
    return b"\xff" + tokens + b"\xff" + len(body).to_bytes(2, "little") + body


def decoded_pickup(root, *, before_reset=b"", after_set=b""):
    """Author a LOGIC whose positive position test sets f8 and enables get(0)."""
    near = bytes([13, 8]) + _conditional(bytes([11, 0, 3, 7, 13, 14]), bytes([12, 8]))
    get = bytes([92, 0])
    # On !isset(f8), print a refusal and jump over get(0).
    refusal = _conditional(bytes([253, 7, 8]), bytes([101, 1, 254, len(get), 0]))
    said = _conditional(bytes([14, 1, 10, 0]), refusal + get)
    game = _bundle(
        root, {0: _payload(before_reset + near + after_set + said + b"\x00")}
    )
    logic = _inspect(game, include_ir=True)["logics"][0]
    assert logic["status"] == "decoded"
    return logic


@pytest.mark.parametrize(
    "before_reset,after_set,expected",
    [
        pytest.param(b"", b"", True, id="positive-control"),
        pytest.param(bytes([0]), b"", False, id="unreachable-after-return"),
        pytest.param(b"", bytes([126]), False, id="restore-game"),
        pytest.param(b"", bytes([99, 1, 8]), False, id="sound-writes-same-flag"),
        pytest.param(b"", bytes([99, 1, 9]), True, id="sound-writes-another-flag"),
        pytest.param(bytes([99, 1, 8]), b"", False, id="pending-sound-before-reset"),
        pytest.param(b"", bytes([3, 8, 0]), True, id="variable-is-separate-namespace"),
    ],
)
def test_decoded_pickup_requires_reachable_and_preserved_flag(
    tmp_path, before_reset, after_set, expected
):
    logic = decoded_pickup(
        tmp_path / "game", before_reset=before_reset, after_set=after_set
    )
    result = link_pickup_constraints(logic)
    assert result["action_availability"] == "unknown"
    if expected:
        (link,) = result["links"]
        assert link["flag"] == {"namespace": "flag", "number": 8}
        assert [effect["operands"] for effect in link["pickup_effects"]] == [[0]]
        assert link["source"]["resource_sha256"] == logic["source"]["sha256"]
    else:
        assert result["links"] == []


def fixture():
    def node(at, op, args, edges, conditions=None):
        result = {
            "offset": at,
            "operation": op,
            "operands": args,
            "successors": [{"kind": k, "offset": v} for k, v in edges],
        }
        if conditions is not None:
            result["conditions"] = conditions
        return result

    atom = {"offset": 3, "operation": "posn", "operands": [0, 20, 30, 40, 50]}
    rows = [
        node(0, "reset", [8], [("fallthrough", 2)]),
        node(2, "if", [], [("true", 10), ("false", 12)], [atom]),
        node(10, "set", [8], [("fallthrough", 12)]),
        node(
            12,
            "if",
            [],
            [("true", 20), ("false", 50)],
            [{"operation": "said", "word_groups": [1, 2]}],
        ),
        node(
            20,
            "if",
            [],
            [("true", 30), ("false", 40)],
            [{"marker": "not"}, {"operation": "isset", "operands": [8]}],
        ),
        node(30, "print", [1], [("fallthrough", 50)]),
        node(40, "get", [3], [("fallthrough", 50)]),
        node(50, "return", [], []),
    ]
    return {
        "status": "decoded",
        "logic": 1,
        "source": {"sha256": "a" * 64},
        "code_span": [0, 51],
        "entry_offsets": [0],
        "conditions": [
            {"offset": 2, "ordered_tokens": [atom], "successors": rows[1]["successors"]}
        ],
        "ir": {"resource_sha256": "a" * 64, "instructions": rows},
    }


def test_positive_near_link_preserves_namespace_source_and_unknown_availability():
    logic = fixture()
    original = deepcopy(logic)
    result = link_pickup_constraints(logic, actor_widths={0: 7})
    assert logic == original
    (link,) = result["links"]
    assert link["flag"] == {"namespace": "flag", "number": 8}
    assert link["meaning"] == "must-in" and link["accepted_flag_value"] is True
    assert link["source"]["condition_offset"] == 2
    assert link["pickup_effects"][0]["operands"] == [3]
    assert link["spatial_guards"][0]["rect_inclusive"] == [20, 30, 40, 50]
    assert link["action_availability"] == "unknown"


@pytest.mark.parametrize(
    "mutation",
    ["overwrite", "call", "indirect", "bypass", "refusal_get", "rejoin", "loop"],
)
def test_unsafe_or_ambiguous_chain_is_not_linked(mutation):
    logic = fixture()
    rows = logic["ir"]["instructions"]
    if mutation in ("overwrite", "call", "indirect"):
        rows[2]["successors"] = [{"kind": "fallthrough", "offset": 11}]
        op, args = {
            "overwrite": ("reset", [8]),
            "call": ("call", [4]),
            "indirect": ("reset.v", [8]),
        }[mutation]
        # Insert after the diamond join so it lies on every command path.
        rows[1]["successors"][1]["offset"] = 11
        rows.insert(
            3,
            {
                "offset": 11,
                "operation": op,
                "operands": args,
                "successors": [{"kind": "fallthrough", "offset": 12}],
            },
        )
    elif mutation == "bypass":
        logic["entry_offsets"].append(20)
    elif mutation == "refusal_get":
        rows[5]["operation"] = "get"
    elif mutation == "rejoin":
        rows[5]["successors"][0]["offset"] = 40
    elif mutation == "loop":
        rows[5]["successors"][0]["offset"] = 12
    assert link_pickup_constraints(logic)["links"] == []


def test_variable_same_number_does_not_overwrite_flag():
    logic = fixture()
    rows = logic["ir"]["instructions"]
    rows[3]["operation"] = "assignn"
    rows[3]["operands"] = [8, 0]
    rows[3]["successors"] = [{"kind": "fallthrough", "offset": 15}]
    rows.insert(
        4,
        {
            "offset": 15,
            "operation": "if",
            "operands": [],
            "conditions": [{"operation": "said", "word_groups": [1, 2]}],
            "successors": [
                {"kind": "true", "offset": 20},
                {"kind": "false", "offset": 50},
            ],
        },
    )
    assert len(link_pickup_constraints(logic)["links"]) == 1


def test_duplicate_or_foreign_ir_rejected():
    logic = fixture()
    logic["ir"]["resource_sha256"] = "b" * 64
    with pytest.raises(ValueError):
        link_pickup_constraints(logic)
    logic = fixture()
    logic["ir"]["instructions"].append(logic["ir"]["instructions"][0])
    with pytest.raises(ValueError):
        link_pickup_constraints(logic)


@pytest.mark.parametrize("entry", [12, 20, 40])
def test_alternate_entry_cannot_bypass_the_source_chain(entry):
    logic = fixture()
    logic["entry_offsets"].append(entry)
    assert link_pickup_constraints(logic)["links"] == []


@pytest.mark.parametrize("markers", [("not",), ("or", "or")])
def test_command_requires_a_positive_mandatory_said(markers):
    logic = fixture()
    command = logic["ir"]["instructions"][3]
    (said,) = command["conditions"]
    if markers == ("not",):
        command["conditions"] = [{"marker": "not"}, said]
    else:
        command["conditions"] = [
            {"marker": "or"},
            said,
            {"operation": "isset", "operands": [9]},
            {"marker": "or"},
        ]
    assert link_pickup_constraints(logic)["links"] == []
