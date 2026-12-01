from copy import deepcopy

import pytest
from test_agi_links import decoded_pickup, fixture

from dotbox.agi_slice import build_slice, encode_slice, observe_slice


@pytest.mark.parametrize("intervening", [bytes([126]), bytes([99, 1, 8])])
def test_uncertain_pickup_produces_no_slice_action(tmp_path, intervening):
    logic = decoded_pickup(tmp_path / "game", after_set=intervening)
    doc = build_slice(logic, program_sha256="b" * 64, room=9)
    assert doc["actions"] == []
    assert doc["binding"]["logic_sha256"] == logic["source"]["sha256"]


def test_slice_rejects_non_json_provenance_and_oversize_document():
    doc, _, _ = setup()
    doc["actions"][0]["provenance"] = {1: "would change key type"}
    with pytest.raises(ValueError, match="round-trip"):
        encode_slice(doc)
    doc["actions"][0]["provenance"] = {"note": "a" * 65536}
    with pytest.raises(ValueError, match="byte budget"):
        encode_slice(doc)


def setup():
    doc = build_slice(fixture(), program_sha256="b" * 64, room=9)
    ctx = {"run_id": "run-one", "generation": 3, "frame_id": 11}
    snap = {
        "binding": doc["binding"],
        "room": 9,
        "context": ctx,
        "poses": {"0": {"x": 25, "y": 40, "width": 7}},
    }
    return doc, snap, deepcopy(ctx)


def test_generated_observation_is_partial_and_does_not_conflate_spatial_with_action():
    doc, snap, ctx = setup()
    before = deepcopy(doc)
    obs = observe_slice(doc, snap, expected_context=ctx)
    assert obs["actions"][0]["spatial"][0]["status"] == "pass"
    assert obs["actions"][0]["action_availability"] == "unknown"
    assert obs["actions"][0]["remaining_guards"]
    obs["actions"][0]["inventory"].append(99)
    assert doc == before
    snap["poses"]["0"]["x"] = 60
    assert (
        observe_slice(doc, snap, expected_context=ctx)["actions"][0]["spatial"][0][
            "status"
        ]
        == "fail"
    )
    assert doc == before


@pytest.mark.parametrize(
    "mismatch", ["run", "generation", "frame", "binding", "room", "pose"]
)
def test_stale_foreign_or_missing_observation_cannot_become_satisfied(mismatch):
    doc, snap, ctx = setup()
    if mismatch == "run":
        snap["context"]["run_id"] = "other"
    elif mismatch == "generation":
        snap["context"]["generation"] = 4
    elif mismatch == "frame":
        snap["context"]["frame_id"] = 12
    elif mismatch == "binding":
        snap["binding"] = {**snap["binding"], "logic_sha256": "c" * 64}
    elif mismatch == "room":
        snap["room"] = 10
    else:
        snap["poses"] = {}
    obs = observe_slice(doc, snap, expected_context=ctx)
    assert obs["actions"][0]["spatial"][0]["status"] == "unknown"
    assert obs["action_availability"] == "unknown"


def test_current_actor_width_recomputes_containment():
    doc, snap, ctx = setup()
    doc["actions"][0]["spatial"][0]["predicate"] = "obj.in.box"
    snap["poses"]["0"].update(x=36, width=5)
    assert (
        observe_slice(doc, snap, expected_context=ctx)["actions"][0]["spatial"][0][
            "status"
        ]
        == "pass"
    )
    snap["poses"]["0"]["width"] = 6
    assert (
        observe_slice(doc, snap, expected_context=ctx)["actions"][0]["spatial"][0][
            "status"
        ]
        == "fail"
    )


def test_rejects_invalid_or_unbounded_slice():
    doc, _, _ = setup()
    doc["binding"]["program_sha256"] = "bad"
    with pytest.raises(ValueError):
        encode_slice(doc)
