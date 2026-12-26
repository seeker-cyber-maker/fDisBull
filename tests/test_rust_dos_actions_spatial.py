"""Native map checks, assisted placement and reversible story guards."""

import hashlib

import pytest

from fdisbull.project import Project
from test_assisted_travel import plan
from test_rust_dos_actions import debug_profile, scene_revision
from test_spatial_integration import spatial_doc
from test_spatial_modes import action, predicate


LOGIC = bytes.fromhex("0b00 ff 0b000a0b1415 ff 0000 00")


def actor_program(mode):
    # Poll BIOS for x. Require X=5 or, in the story fixture, the lower X
    # bound of the embedded AGI rectangle to be zero before setting done.
    program = bytearray.fromhex("b81300 cd10 0e1f")
    loop = len(program)
    for code, branch in [("b401 cd16", 0x74), ("b400 cd16 3c78", 0x75),
                         ("803e250200" if mode == "story" else "803e020205", 0x75),
                         ("c606050201", 0xeb)]:
        program.extend(bytes.fromhex(code))
        program.extend([branch, (loop - len(program) - 2) & 255])
    actor = b"AB" + bytes([1 if mode == "assisted" else 5, 1, 3, 0])
    return (program.ljust(0x100, b"\0") + actor).ljust(0x120, b"\0") + LOGIC


@pytest.mark.parametrize("mode,profile", [
    ("physical", "dosbox"), ("physical", "stock"), ("physical", "fork"),
    ("assisted", "stock"), ("story", "stock"),
])
def test_authored_spatial_action(tmp_path, mode, profile):
    executable, options = debug_profile(profile)
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "ACTOR.COM"
    binary.write_bytes(actor_program(mode))
    resource = game / "LOGIC"
    resource.write_bytes(LOGIC)
    with Project.create(tmp_path / "room.fdb", binary, image="com") as project:
        project.attach_file(resource, name="logic")
        with project.debugger(executable, game, spatial_mode=mode, **options) as session:
            if profile == "dosbox":
                session.run(guest_ms=250, timeout_ms=10000)
            else:
                assert session.run(guest_ms=50)["outcome"] == "guest_time"
            session.bind_runtime_memory("actor", session.runtime_base + 0x100, length=6,
                                        expected_hex="4142", provenance="Authored actor")
            scene = scene_revision(session)
            doc = spatial_doc(session.version["sha256"])
            doc["source"]["context"] = scene["id"]
            doc["layers"][-1].update(area=dict(rect=[5, 3, 6, 4]), interaction_points=[[5, 3]])
            revision = project.debug_save_spatial_map("actor", doc)["id"]
            observations = {key: dict(runtime_memory=dict(binding="actor", type="u8", offset=offset))
                            for key, offset in (("room", 3), ("x", 2), ("y", 4), ("done", 5))}
            navigation = session.spatial_navigation(revision, observations=observations)
            assert navigation.navigation_check([5, 3])["classification"] == "clear"
            assert navigation.navigation_check([4, 3])["classification"] == "unknown"
            definition = action()
            definition.update(observations=observations, map_revision=revision, version=session.version["id"],
                              nonspatial_before=predicate("done", 0), nonspatial_after=predicate("done", 1),
                              proximity=predicate("x", 5), inputs=[dict(key="x")], guest_ms=500, slice_ms=20)
            options = {}
            if mode == "story":
                session.bind_runtime_memory("logic", session.runtime_base + 0x120, length=len(LOGIC),
                                            expected_hex=LOGIC[:2].hex(), provenance="Authored AGI condition")
                guard = definition["spatial_guards"][0]
                guard["provenance"].update(source_sha256=project.meta["source_sha256"],
                    version_sha256=session.version["sha256"], resource_sha256=hashlib.sha256(LOGIC).hexdigest())
            else:
                definition["spatial_guards"] = []
            if mode == "assisted":
                travel = plan()
                travel.update(scene_revision=scene["id"], guest_ms=500, slice_ms=15)
                recipe = dict(x=observations["x"]["runtime_memory"], y=observations["y"]["runtime_memory"],
                              refresh=[])
                options.update(actor_recipe=recipe, travel_plan=travel, zone="item")
            result = session.spatial_action(revision, definition, timeout_ms=45000, **options)
            assert result["ok"], (result.get("error"), result.get("travel", {}).get("error"))
            assert result["after"]["values"] == dict(x=5, room=1, y=3, done=1)
            assert session.runtime_memory("actor", offset=5, length=1)["hex"] == "01"
            if mode == "story":
                assert result["guards"][0]["restored"] and result["rollback"]["ok"]
                assert session.runtime_memory("logic", length=len(LOGIC))["hex"] == LOGIC.hex()
            if mode == "assisted":
                assert result["travel"]["after"]["values"]["x"] == 5
    assert resource.read_bytes() == LOGIC and binary.read_bytes() == actor_program(mode)
