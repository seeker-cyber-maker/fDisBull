"""Authored BIOS-input, scene, movement and checkpoint cases through .script()."""

import pytest

from fdisbull.project import Project
from test_assisted_travel import _guest_binary, plan
from test_keyboard import keyboard_game as keyboard_game
from test_proofs import X, spec
from test_rust_dos_actions import scene_revision, text_route
from test_rust_dos_actions_spatial import actor_program, LOGIC, spatial_doc, action, predicate
from rust_dos_script_cases import PROFILES, launch, script


pytestmark = pytest.mark.parametrize("lane", PROFILES)


@pytest.fixture
def actor(tmp_path, lane):
    game = tmp_path / "game"
    game.mkdir()
    exe = game / "ROOM.EXE"
    image, _ = _guest_binary()
    exe.write_bytes(image)
    with Project.create(tmp_path / "guest.fdb", exe) as p, launch(p, game, lane) as d:
        d.run(guest_ms=250, timeout_ms=10000)
        d.bind_runtime_memory("actor", d.runtime_base + 0x100, length=4, expected_hex="4142",
                              provenance="Authored MZ actor")
        assert d.runtime_memory("actor", length=4)["hex"] == "41420101"
        yield d
    assert exe.read_bytes() == image


def test_script_placement_and_room_action(lane, actor):
    scene = scene_revision(actor)
    travel = plan()
    travel.update(scene_revision=scene["id"], guest_ms=500, slice_ms=10)
    status, proof, placed = script(actor, dict(op="status"), dict(op="proof-check", spec=spec(X, X)),
                                  dict(op="assisted-travel", plan=travel))
    assert status["live"] and status["run"] == actor.run_id and status["version"] == actor.version["id"]
    assert proof["id"] and proof["result"]["status"] in ("equivalent_under_assumptions", "unknown")
    assert placed["ok"], placed.get("error")
    assert placed["after"]["values"] == {"x": 5, "room": 1}
    assert actor.runtime_memory("actor", length=4)["hex"] == "41420501"
    travel.update(kind="room-jump", inputs=[dict(text="x", hold_ms=50)])
    travel["destination"]["room_value"] = 2
    travel["until"] = dict(field="room", op="eq", value=2)
    jump, = script(actor, dict(op="assisted-travel", plan=travel))
    assert jump["ok"] and jump["after"]["values"]["room"] == 2, jump.get("error")
    assert [item["field"]["offset"] for item in jump["writes"]] == [2]
    assert actor.runtime_memory("actor", length=4)["hex"] == "41420502"


def test_script_text_and_workflow_across_restore(lane, actor):
    d = actor
    d.write_runtime_memory("actor", "05", expected_hex="01", offset=2)
    workflow, projection = text_route(d)
    work = dict(workflow=workflow, action="exit", resource_root=str(d.game_dir))
    text = dict(projection=projection, resource_root=str(d.game_dir))
    checked, before = script(d, dict(op="workflow-observe", **work), dict(op="text-observe", **text))
    assert checked["observation"]["status"] == "matched"
    assert before["complete"] and before["objects"][0]["label"] == "Door"
    ui = d._text_channel(projection, d.game_dir)
    saved = ui.save()
    assert saved["complete"]
    fresh, = script(d, dict(op="text-observe", **text))
    assert fresh["complete"] and fresh["objects"][0]["label"] == "Door"
    request = dict(context_token=fresh["context"]["token"], target=fresh["objects"][0]["id"], verb="open")
    act = dict(op="text-act", request=request, **text)
    success, = script(d, act)
    assert success["status"] == "success"
    assert d.runtime_memory("actor", length=4)["hex"] == "41420502"
    assert ui.load(saved["checkpoint"])["complete"]
    assert d.runtime_memory("actor", length=4)["hex"] == "41420501"
    stale, = script(d, act)
    assert stale["status"] == "rejected"
    assert d.runtime_memory("actor", length=4)["hex"] == "41420501"
    result, = script(d, dict(op="workflow-act", **work))
    assert result["result"]["status"] == "matched"
    assert d.runtime_memory("actor", length=4)["hex"] == "41420502"


def test_script_spatial_action(lane, tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    exe = game / "ACTOR.COM"
    exe.write_bytes(actor_program("physical"))
    res = game / "LOGIC"
    res.write_bytes(LOGIC)
    with Project.create(tmp_path / "actor.fdb", exe, image="com") as p:
        p.attach_file(res, name="logic")
        with launch(p, game, lane, spatial_mode="physical") as d:
            d.run(guest_ms=250, timeout_ms=10000)
            d.bind_runtime_memory("actor", d.runtime_base + 0x100, length=6,
                                  expected_hex="4142", provenance="authored")
            scene = scene_revision(d)
            doc = spatial_doc(d.version["sha256"])
            doc["source"]["context"] = scene["id"]
            doc["layers"][-1].update(area=dict(rect=[5,3,6,4]), interaction_points=[[5,3]])
            revision = p.debug_save_spatial_map("actor", doc)["id"]
            observations = {k:dict(runtime_memory=dict(binding="actor", type="u8", offset=i))
                            for k,i in [("room",3), ("x",2), ("y",4), ("done",5)]}
            definition = action()
            definition.update(observations=observations, map_revision=revision, version=d.version["id"],
                              nonspatial_before=predicate("done",0), nonspatial_after=predicate("done",1),
                              proximity=predicate("x",5), inputs=[dict(key="x")], guest_ms=500, slice_ms=20,
                              spatial_guards=[])
            policy, outcome = script(d, dict(op="spatial-policy"),
                                     dict(op="spatial-action", map_revision=revision, definition=definition))
            assert policy["spatial_mode"] == "physical"
            assert outcome["ok"], outcome.get("error")
            assert outcome["after"]["values"] == dict(x=5, room=1, y=3, done=1)
            assert d.runtime_memory("actor", offset=5, length=1)["hex"] == "01"
    assert res.read_bytes() == LOGIC and exe.read_bytes() == actor_program("physical")


def test_script_macro_move_and_bios_read(lane, keyboard_game):
    db, exe = keyboard_game
    image = exe.read_bytes()
    with Project(db) as p, launch(p, exe.parent, lane, fair_play=True) as d:
        d.run(guest_ms=250, timeout_ms=10000)
        macros = p.debug_define_macros(dict(format="fdisbull-macro-set-1", name="fixture", macros={
            name: dict(steps=[dict(op="keyboard.press", key=key, hold_ms=20, gap_ms=20)])
            for name, key in [("start","a"), ("stop","b"), ("more","c")]}))
        move = dict(op="move", macro_set=macros["id"], start=dict(name="start"), stop=dict(name="stop"),
                    observations=dict(x=dict(memory=dict(address="1000:0100", type="u8"))),
                    until=dict(field="x", op="eq", value=97), progress=dict(fields=["x"], samples=10),
                    settle=dict(field="x", op="in_range", value=[0, 255]), slice_ms=100, guest_ms=1000)
        moved, keys = script(d, move, dict(op="keyboard.state"))
        assert moved["ok"] and moved["outcome"] == "arrived"
        assert moved["cleanup"]["settled"] and keys["keyboard"]["owned_keys"] == 0
        assert d.memory("1000:0100", length=1)["hex"] == "61"
        assert moved["cleanup"]["already_settled"]
        more, wait, released = script(d, dict(op="macro", macro_set=macros["id"], name="more"),
            dict(op="wait", observations=dict(x=dict(kind="memory", address="1000:0102", length=1)),
                 until=dict(observation="x", equals="63"), guest_ms=800, slice_ms=100),
            dict(op="keyboard.state"))
        assert more["ok"] and wait["matched"] and wait["complete"]
        assert released["keyboard"]["owned_keys"] == 0
        assert d.memory("1000:0100", length=6)["hex"] == "611e632e0000"
    assert exe.read_bytes() == image


def test_script_move_gets_stop_lease_from_its_own_start(lane, keyboard_game):
    db, exe = keyboard_game
    image = exe.read_bytes()
    with Project(db) as p, launch(p, exe.parent, lane, fair_play=True) as d:
        d.run(guest_ms=250, timeout_ms=10000)
        macros = p.debug_define_macros(dict(format="fdisbull-macro-set-1", name="fixture", macros={
            "start": {"steps": [{"op": "keyboard.key-down", "key": "a", "as": "down"}],
                      "outputs": {"lease": "$down.lease"}},
            "stop": {"parameters": {"lease": {"type": "input-lease"}},
                     "steps": [{"op": "keyboard.key-up", "lease": "$args.lease"}]}}))
        move = dict(op="move", macro_set=macros["id"], start=dict(name="start"),
                    stop=dict(name="stop", args=dict(lease="$start.outputs.lease")),
                    observations=dict(x=dict(memory=dict(address="1000:0100", type="u8"))),
                    until=dict(field="x", op="eq", value=97), progress=dict(fields=["x"], samples=10),
                    settle=dict(field="x", op="in_range", value=[0,255]), slice_ms=20, guest_ms=500)
        report = d.script(dict(format="fdisbull-script-1", steps=[move, dict(op="keyboard.state")]))
        assert report["ok"], report.get("error")
        moved, keys = [r["result"] for r in report["steps"]]
        assert moved["ok"] and moved["outcome"] == "arrived"
        assert moved["cleanup"]["settled"] and not moved["cleanup"]["already_settled"]
        assert moved["cleanup"]["pre_stop_keyboard"]["owned_keys"] == 1
        assert keys["keyboard"]["owned_keys"] == 0
        assert d.memory("1000:0100", length=2)["hex"] == "611e"
    assert exe.read_bytes() == image
