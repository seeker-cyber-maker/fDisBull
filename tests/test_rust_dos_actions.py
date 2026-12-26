"""Shared DOS runtime and action contracts against authored guest programs."""

import os

import pytest

from fdisbull.project import Project
from test_assisted_travel import _guest_binary, _scene, plan
from test_keyboard import keyboard_game as keyboard_game
from test_proofs import X, spec


native = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")


def debug_profile(profile):
    key = {"dosbox": "FDISBULL_DOSBOX", "stock": "RUST_DOS_BIN", "fork": "FDISBULL_NATIVE_RUST_DOS_BIN"}[profile]
    if not os.environ.get(key):
        pytest.skip("requires " + key)
    options = (dict(backend="dosbox") if profile == "dosbox" else
               dict(backend="rust-dos", deterministic=True, native_extensions=profile == "fork"))
    return os.environ[key], options


@pytest.mark.parametrize("profile", ["dosbox", "stock", "fork"])
def test_guarded_edit_contract_at_a_dos_pause(tmp_path, profile):
    executable, options = debug_profile(profile)
    game = tmp_path / "game"
    game.mkdir()
    path = game / "EDIT.COM"
    original = bytes.fromhex("ebfe 1234")
    path.write_bytes(original)
    with Project.create(tmp_path / "edit.fdb", path, image="com") as project:
        with project.debugger(executable, game, **options) as session:
            ax = int(session.registers()["general"]["eax"], 16) & 0xffff
            edit = {"ax": {"expected": ax, "value": 0x5151}}
            if profile == "dosbox":
                with pytest.raises(ValueError, match="DOS RAM layer"):
                    session.write_memory("1000:0102", "3456", expected_hex="1234")
                with pytest.raises(ValueError, match="DOS state fork"):
                    session.write_registers(edit)
                assert session.memory("1000:0102", length=2)["hex"] == "1234"
                assert int(session.registers()["general"]["eax"], 16) & 0xffff == ax
            else:
                session.write_memory("1000:0102", "3456", expected_hex="1234")
                session.write_registers(edit)
                assert session.memory("1000:0102", length=2)["hex"] == "3456"
                assert int(session.registers()["general"]["eax"], 16) & 0xffff == 0x5151
    assert path.read_bytes() == original


@pytest.fixture
def room(tmp_path, request):
    profile = getattr(request, "param", "stock")
    executable, options = debug_profile(profile)
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "GAME.EXE"
    image, _ = _guest_binary()
    binary.write_bytes(image)
    with Project.create(tmp_path / "room.fdb", binary) as project:
        with project.debugger(executable, game, **options) as session:
            if profile == "dosbox":
                session.run(guest_ms=250, timeout_ms=10000)
            else:
                assert session.run(guest_ms=50)["outcome"] == "guest_time"
            session.bind_runtime_memory("actor", session.runtime_base + 0x100, length=4,
                                        expected_hex="4142", provenance="Authored MZ actor block")
            yield session
    assert binary.read_bytes() == image


@native
def test_binding_lifetime_proof_and_policy(room):
    session = room
    assert session.runtime_memory("actor", length=4)["hex"] == "41420101"
    route = {"format": "fdisbull-script-1", "backend": "rust-dos", "steps": [
        {"op": "runtime-memory", "binding": "actor", "length": 4, "as": "block"},
        {"op": "assert", "value": "$block.hex", "equals": "41420101"},
        {"op": "proof-check", "spec": spec(X, X)},
    ]}
    result = session.script(route)
    assert result["ok"], result.get("error")
    proof = result["steps"][-1]["result"]
    assert proof["id"] and proof["result"]["status"] in ("equivalent_under_assumptions", "unknown")
    for start, space in ((0x4ff, "linear"), (0x9ffff, "linear"), (0x4ff, "physical")):
        with pytest.raises(ValueError, match="conventional"):
            session.bind_runtime_memory("invalid", start, length=4, expected_hex="01",
                                        provenance="range test", space=space)
    session.bind_runtime_memory("physical", session.runtime_base + 0x100, length=4,
                                expected_hex="4142", provenance="Authored actor RAM", space="physical")
    assert session.runtime_memory("physical", length=4)["hex"] == "41420101"
    checkpoint = session.save_state()
    with pytest.raises(ValueError, match="expected bytes"):
        session.write_runtime_memory("actor", "05", expected_hex="00", offset=2)
    edit = session.write_runtime_memory("actor", "05", expected_hex="01", offset=2)
    assert edit["verified"] and not edit["binding_invalidated"]
    assert session.runtime_memory("actor", length=4)["hex"] == "41420501"
    assert session.spatial_policy("physical", fair_play=True)["fair_play"]
    session.load_state(checkpoint["artifact"])
    with pytest.raises(ValueError, match="invalidated"):
        session.runtime_memory("actor", length=1)
    assert session.spatial_policy()["fair_play"]
    with pytest.raises(ValueError, match="Fair play"):
        session.spatial_policy("assisted", fair_play=False)
    assert session.assisted_travel({})["status"] == "refused"
    session.bind_runtime_memory("actor", session.runtime_base + 0x100, length=4,
                                expected_hex="4142", provenance="New checkpoint epoch")
    assert session.runtime_memory("actor", length=4)["hex"] == "41420101"
    assert session.write_runtime_memory("actor", "43", expected_hex="41")["binding_invalidated"]


@native
def test_assisted_placement_and_original_guest_transition(room):
    image = room.screenshot()
    doc = _scene(image)
    doc.update(width=image["metadata"]["width"], height=image["metadata"]["height"])
    scene = room.project.debug_save_scene("room", doc)
    travel = plan()
    travel.update(scene_revision=scene["id"], guest_ms=500, slice_ms=10)
    with pytest.raises(ValueError, match="hold_ms"):
        room.assisted_travel(dict(travel, inputs=[dict(text="x", hold_ms=0)]))
    assert room.runtime_memory("actor", offset=2, length=1)["hex"] == "01"
    placed = room.assisted_travel(travel)
    assert placed["ok"], placed.get("error")
    assert placed["after"]["values"] == {"x": 5, "room": 1}
    travel.update(kind="room-jump", inputs=[{"text": "x", "hold_ms": 50}])
    travel["destination"]["room_value"] = 2
    travel["until"] = dict(field="room", op="eq", value=2)
    transitioned = room.assisted_travel(travel)
    assert transitioned["ok"], transitioned.get("error")
    assert transitioned["after"]["values"]["room"] == 2
    assert [item["field"]["offset"] for item in transitioned["writes"]] == [2]
    assert room.runtime_memory("actor", length=4)["hex"] == "41420502"


@native
def test_move_delivers_bios_key_and_releases_lease(keyboard_game):
    db, binary = keyboard_game
    with Project(db) as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], binary.parent, backend="rust-dos",
                              fair_play=True, deterministic=True) as session:
            assert session.spatial_policy()["spatial_mode"] == "physical"
            session.run(guest_ms=50)
            macros = project.debug_define_macros(dict(format="fdisbull-macro-set-1", name="fixture", macros={
                "start": {"steps": [{"op": "keyboard.key-down", "key": "a", "as": "down"}],
                          "outputs": {"lease": "$down.lease"}},
                "stop": {"parameters": {"lease": {"type": "input-lease"}},
                         "steps": [{"op": "keyboard.key-up", "lease": "$args.lease"}]}}))
            result = session.move(macros["id"], start=dict(name="start"),
                stop=dict(name="stop", args=dict(lease="$start.outputs.lease")),
                observations=dict(x=dict(memory=dict(address="1000:0100", type="u8"))),
                until=dict(field="x", op="eq", value=97), progress=dict(fields=["x"], samples=10),
                settle=dict(field="x", op="in_range", value=[0, 255]), slice_ms=20, guest_ms=500)
            assert result["ok"] and result["outcome"] == "arrived", (result.get("error"), result["cleanup"])
            assert result["cleanup"]["settled"] and session.keyboard_state()["keyboard"]["owned_keys"] == 0
            assert session.memory("1000:0100", length=1)["hex"] == "61"


def scene_revision(session):
    image = session.screenshot()
    doc = _scene(image)
    doc.update(width=image["metadata"]["width"], height=image["metadata"]["height"])
    doc["match"] = dict(runtime_memory=dict(binding="actor", offset=3, length=1, hex="01"))
    doc["objects"][0].update(guest_ms=500, timeout_ms=5000, outcome=dict(
        runtime_memory=dict(binding="actor", offset=3, length=1, hex="02")))
    return session.project.debug_save_scene("first-room", doc)


def text_route(session):
    from fdisbull.progressive_scenes import resource_inventory
    from fdisbull.scene_bundles import identity

    scene = scene_revision(session)
    obj = scene["definition"]["objects"][0]["id"]
    action = dict(name="exit", kind="scene", scene_revision=scene["id"], object_id=obj,
                  dependencies=[dict(name="actor", status="resolved", evidence=["actor witness"])],
                  evidence=["BIOS key reader"])
    workflow = session.project.debug_save_workflow("fixture", dict(
        format="fdisbull-progressive-workflow-1", source=identity(session.project, session.version["id"]),
        inventory=resource_inventory(session.game_dir, engine="DOS", profile="authored",
                                     adapter=getattr(session, "backend_name", "dosbox")),
        research=[], actions=[action]), resource_root=session.game_dir)
    door = dict(id="door", label="Door", aliases=[], description="A door.", scene_object=obj,
                inventory=False, bindings=[dict(verb="open", item=None, action="exit", dispatch=dict(kind="scene"))])
    projection = session.project.debug_save_text_projection("door", dict(
        format="fdisbull-text-projection-1", workflow_revision=workflow["id"],
        contexts=[dict(id="room1", title="Room", description="First room.",
                       scene_revision=scene["id"], partial=True, objects=[door])]))
    return workflow["id"], projection["id"]


@pytest.mark.parametrize("room", ["dosbox", "stock", "fork"], indirect=True)
def test_native_workflow_text_and_checkpoint(room):
    assert room.contexts()["selected"] == "dos-cpu"
    room.timeline_start(max_frames=2)
    assert room.timeline_stop()["stopped"]
    assert room.proof_check(spec(X, X))["result"]["status"] in ("equivalent_under_assumptions", "unknown")
    room.write_runtime_memory("actor", "05", expected_hex="01", offset=2)
    workflow, projection = text_route(room)
    view = room.workflow_observe(workflow, resource_root=room.game_dir, action="exit")
    assert view["observation"]["status"] == "matched"
    observed = room.text_observe(projection, resource_root=room.game_dir)
    assert observed["complete"] and observed["objects"][0]["label"] == "Door"
    channel = room._text_channel(projection, room.game_dir)
    saved = channel.save()
    assert saved["complete"], list(room.project.db.execute("SELECT detail FROM player_checkpoint_events"))[-1][0]
    request = dict(context_token=observed["context"]["token"], target=observed["objects"][0]["id"], verb="open")
    # Saving can change a frame revision even without guest execution.
    current = room.text_observe(projection, resource_root=room.game_dir)
    assert current["complete"] and current["objects"][0]["label"] == "Door"
    if current["context"]["token"] != request["context_token"]:
        assert room.text_act(projection, request, resource_root=room.game_dir)["status"] == "rejected"
        assert room.runtime_memory("actor", offset=3, length=1)["hex"] == "01"
    request.update(context_token=current["context"]["token"], target=current["objects"][0]["id"])
    result = room.text_act(projection, request, resource_root=room.game_dir)
    assert result["status"] == "success", room.project.debug_workflow_receipts(workflow)[-1].get("error")
    assert room.runtime_memory("actor", offset=3, length=1)["hex"] == "02"
    restored = channel.load(saved["checkpoint"])
    assert restored["complete"], list(room.project.db.execute("SELECT detail FROM player_checkpoint_events"))[-1][0]
    assert room.runtime_memory("actor", offset=3, length=1)["hex"] == "01"
    assert room.text_act(projection, request, resource_root=room.game_dir)["status"] == "rejected"
    assert room.workflow_act(workflow, "exit", resource_root=room.game_dir)["result"]["status"] == "matched"


@native
def test_opt_in_native_text_host(room):
    import json
    import socket
    import stat
    import threading
    from pathlib import Path
    from fdisbull.text_host import host

    _, projection = text_route(room)
    config = dict(format="fdisbull-text-host-1", backend_name="rust-dos", backend=os.environ["RUST_DOS_BIN"],
                  project=str(room.project.path), game_dir=str(room.game_dir), projection=projection,
                  deterministic=True, fair_play=True, prepare_guest_ms=50, timeout_ms=5000,
                  bindings=[dict(name="actor", address=room.runtime_base + 0x100, length=4,
                                 expected_hex="4142", provenance="MZ actor")])
    room.close()
    endpoints = []
    threads = []
    errors = []
    responses = []

    def run_client(host_name, port, password):
        try:
            with socket.create_connection((host_name, port), timeout=5) as client:
                client.sendall(b'{"op":"observe"}\n')
                assert client.recv(1) == b''
            with socket.create_connection((host_name, port), timeout=5) as client:
                with client.makefile("r", encoding="utf-8") as reader, client.makefile("w", encoding="utf-8") as writer:
                    writer.write(json.dumps({"op": "auth", "token": password}) + "\n")
                    writer.flush()
                    assert json.loads(reader.readline()) == {"status": "authenticated"}
                    writer.write('{"op":"observe"}\n')
                    writer.flush()
                    response = json.loads(reader.readline())
                    assert response["context"]["title"] == "Room"
                    assert response["policy"]["fair_play"]
                    responses.append(response)
        except BaseException as exc:
            errors.append(exc)

    def connect(endpoint):
        assert endpoint["policy"]["fair_play"]
        endpoints.append(endpoint)
        assert stat.S_IMODE(Path(endpoint["password_file"]).stat().st_mode) == 0o600
        assert stat.S_IMODE(Path(endpoint["password_file"]).parent.stat().st_mode) == 0o700
        password = Path(endpoint["password_file"]).read_text().strip()
        thread = threading.Thread(target=run_client, args=(endpoint["host"], endpoint["port"], password))
        threads.append(thread)
        thread.start()

    try:
        assert host(config, on_listen=connect)["status"] == "disconnected"
        assert len(threads) == 1
        for thread in threads:
            thread.join(timeout=5)
            assert not thread.is_alive()
        if errors:
            raise errors[0]
        assert len(responses) == 1
        assert not Path(endpoints[0]["password_file"]).exists()
    finally:
        for thread in threads:
            thread.join(timeout=5)


def test_text_host_backend_must_be_explicit():
    from fdisbull.text_host import _config

    config = dict(format="fdisbull-text-host-1", backend="binary", project="db",
                  game_dir="game", projection="text")
    with pytest.raises(ValueError, match="backend"):
        _config(dict(config, backend_name="unknown"))
    with pytest.raises(ValueError, match="deterministic"):
        _config(dict(config, deterministic=True))
    with pytest.raises(ValueError, match="deterministic"):
        _config(dict(config, backend_name="rust-dos", deterministic=1))
    with pytest.raises(ValueError, match="real_mode"):
        _config(dict(config, real_mode=True))
    with pytest.raises(ValueError, match="real_mode"):
        _config(dict(config, backend_name="rust-dos", real_mode=1))
    assert _config(dict(config, backend_name="rust-dos", real_mode=True)) == (0, 60000)
