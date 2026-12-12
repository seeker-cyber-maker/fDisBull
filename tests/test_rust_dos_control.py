"""Exercise the stock debugger against short, authored DOS programs."""
import os

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_probe import RustDOSProbeError
from test_rust_dos_backend import local_session_fixture as local_session_fixture


native = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")


def test_wait_uses_guest_clock_without_acceleration(local_session):
    result = local_session.wait(
        {"ip": {"kind": "register", "path": "ip"}},
        {"observation": "ip", "equals": 256}, guest_ms=20,
    )
    assert result["matched"] and not result["runs"]
    result = local_session.wait(
        {"pc": {"kind": "memory", "address": "0100", "length": 2}},
        {"observation": "pc", "equals": "0000"},
        guest_ms=50, slice_ms=1, max_polls=2, fast_forward=True, timeout_screenshot=None,
    )
    assert result["outcome"] == "poll_budget"
    assert result["guest_elapsed_ms"] > 0
    assert result["runs"][0]["fast_forward_requested"]
    assert not result["runs"][0]["fast_forward_effective"]


def test_guest_clock_and_pause_failures(local_session, monkeypatch):
    original = local_session.probe.status

    def missing_clock(**kwargs):
        status = original(**kwargs)
        status.pop("activity")
        return status

    monkeypatch.setattr(local_session.probe, "status", missing_clock)
    with pytest.raises(RustDOSProbeError, match="clock"):
        local_session.run(guest_ms=100)
    assert original()["paused"]
    monkeypatch.setattr(local_session.probe, "status", original)
    monkeypatch.setattr(local_session.probe, "pause", lambda **kwargs: {})
    with pytest.raises(RustDOSProbeError, match="paused machine"):
        local_session.run(timeout_ms=25)
    assert local_session.closed and local_session.probe.returncode == 0


@native
def test_native_change_watch_and_guest_exit(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    path = game / "WRITE.COM"
    # Set a byte at 010A to 42, then return DOS exit code 7.
    path.write_bytes(bytes.fromhex("c6 06 0a 01 2a b8 07 4c cd 21 00"))
    with Project.create(tmp_path / "write.fdb", path, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos") as session:
            assert session.memory("1000:010A", length=1)["hex"] == "00"
            state = session.save_state()
            lease = session.keyboard_key_down("a")["lease"]
            restored = session.load_state(state["artifact"])
            assert restored["program_exit_armed"] and restored["input_leases_cleared"]
            with pytest.raises(ValueError, match="lease"):
                session.keyboard_key_up(lease)
            watch = session.watchpoint("1000:010A")
            hit = session.run(timeout_ms=2500, guest_ms=1000)
            assert hit["outcome"] == "watchpoint"
            stop = hit["status"]["stop"]
            assert stop["watch"]["old"] == "00" and stop["watch"]["new"] == "2A"
            assert session.memory("0x1010a", length=1)["hex"] == "2a"
            session.delete_watchpoint(watch["watchpoint_id"])
            end = session.run(timeout_ms=2500)
            assert end["outcome"] == "guest_exit" and not end["timed_out"]
            assert end["status"]["stop"]["exit"]["code"] == 7
            with pytest.raises(ValueError, match="ended"):
                session.run(timeout_ms=100)
            assert session.status()["live"]


@native
def test_native_wait_observes_guest_memory_and_input(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    path = game / "READ.COM"
    # Read a key via INT 16h, save AL at 0109, then loop.
    path.write_bytes(bytes.fromhex("30 e4 cd 16 a2 09 01 eb fe 00"))
    with Project.create(tmp_path / "read.fdb", path, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos") as session:
            assert session.memory("1000:0109", length=1)["hex"] == "00"
            session.keyboard_press("a")
            observed = session.wait(
                {"key": {"kind": "memory", "address": "1000:0109", "length": 1}},
                {"observation": "key", "equals": "61"},
                guest_ms=1500, slice_ms=50, timeout_ms=5000,
            )
            assert observed["matched"], observed["outcome"]
            assert observed["guest_elapsed_ms"] > 0
            assert observed["last_observation"] == {"key": "61"}
            assert session.status()["paused"]


def test_key_lease_survives_refused_release(local_session, monkeypatch):
    lease = local_session.keyboard_key_down("a")["lease"]
    with pytest.raises(ValueError, match="lease"):
        local_session.keyboard_key_down("a")
    with monkeypatch.context() as patch:
        patch.setattr(local_session.probe, "key", lambda *a, **kw: {"done": False})
        with pytest.raises(RustDOSProbeError):
            local_session.keyboard_key_up(lease)
    assert local_session.keyboard_key_up(lease)["consumed"]
    with pytest.raises(ValueError):
        local_session.keyboard_key_up(lease)


def test_cancelled_or_held_input_is_not_delivered(local_session, monkeypatch):
    monkeypatch.setattr(local_session.probe, "type_text", lambda text: {"ok": False, "cancelled": True})
    with pytest.raises(RustDOSProbeError):
        local_session.keyboard_type("a")
    monkeypatch.setattr(local_session.probe, "type_text", lambda text: {"ok": True, "held": True})
    assert not local_session.keyboard_type("a")["delivered"]


@native
def test_native_counted_trace_does_not_run_past_budget(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    path = game / "TRACE.COM"
    path.write_bytes(bytes.fromhex("90 90 90 b8 00 4c cd 21"))
    with Project.create(tmp_path / "trace.fdb", path, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos") as session:
            trace = session.trace(count=2)
            assert trace["metadata"]["complete"] and trace["metadata"]["event_count"] == 2
            assert session.registers()["ip"] == "0102"
            assert session.run(timeout_ms=2500)["outcome"] == "guest_exit"


@native
def test_native_vga_frame_round_trip(tmp_path):
    from PIL import Image

    game = tmp_path / "game"
    game.mkdir()
    path = game / "COLOR.COM"
    # Select VGA mode 13h, fill all 64,000 pixels with color 4, then loop.
    path.write_bytes(bytes.fromhex("b8 13 00 cd 10 b8 00 a0 8e c0 31 ff b8 04 04 b9 00 7d fc f3 ab eb fe"))
    with Project.create(tmp_path / "color.fdb", path, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos") as session:
            assert session.run(guest_ms=250, timeout_ms=3000)["outcome"] == "guest_time"
            frame = session.screenshot("vga.png")
        output = tmp_path / "vga.png"
        project.debug_export(frame["artifact"], output)
        with Image.open(output) as png:
            assert png.size == (frame["width"], frame["height"])
            pixels = png.convert("RGB")
            for x in (pixels.width // 4, 3 * pixels.width // 4):
                for y in (pixels.height // 4, 3 * pixels.height // 4):
                    red, green, blue = pixels.getpixel((x, y))
                    assert red > 100 and green < 30 and blue < 30, (red, green, blue)


def test_fractional_guest_progress_preserves_integer_run_requests(local_session, monkeypatch):
    requests = []

    def run(**params):
        requests.append(params["guest_ms"])
        assert type(requests[-1]) is int
        return {"outcome": "guest_time", "guest_elapsed_ms": requests[-1] + 0.25}

    monkeypatch.setattr(local_session, "run", run)
    wait = local_session.wait(
        {"ip": {"kind": "register", "path": "ip"}},
        {"observation": "ip", "equals": 0}, guest_ms=15, slice_ms=10,
        timeout_screenshot=None,
    )
    assert wait["outcome"] == "guest_budget", wait["error"]
    assert requests == [10, 4]
    assert wait["guest_elapsed_ms"] == 14.5


@pytest.mark.parametrize("key,press,modifiers", [("shift", "a", ["shift"]), ("esc", "escape", [])])
def test_leased_keys_cannot_be_released_by_other_actions(local_session, key, press, modifiers):
    keyboard = local_session.keyboard
    lease = keyboard.key_down(key)["lease"]
    with pytest.raises(ValueError, match="lease"):
        keyboard.press(press, modifiers=modifiers)
    with pytest.raises(ValueError, match="lease"):
        keyboard.type("A")
    assert keyboard.key_up(lease)["consumed"]
    assert keyboard.press(press, modifiers=modifiers)["delivered"]


def test_uncertain_key_down_closes_session(local_session, monkeypatch):
    def lost_reply(*args, **kwargs):
        raise RustDOSProbeError("lost key response")

    monkeypatch.setattr(local_session.probe, "key", lost_reply)
    with pytest.raises(RustDOSProbeError, match="lost key response"):
        local_session.keyboard.key_down("shift")
    assert local_session.closed


def test_integer_runtime_addresses_are_not_hex_strings(local_session):
    session = local_session
    segmented = {"space": "segmented", "segment": 4096, "offset": 256}
    linear = {"space": "linear", "offset": 0x10100}
    for address in (segmented, linear):
        assert session.project_address(address) == "0x100"
        assert session.memory(address, length=2)["hex"] == "ebfe"
    session.write_memory(segmented, "90", expected_hex="eb")
    assert session.memory(linear, length=2)["hex"] == "90fe"
    assert session.memory("lin:10100", length=2)["hex"] == "90fe"
    with pytest.raises(ValueError):
        session.memory(dict(linear, offset=True), length=1)


@native
def test_exit_snapshot_cannot_resume_the_shell(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    path = game / "END.COM"
    path.write_bytes(bytes.fromhex("b8 07 4c cd 21"))
    with Project.create(tmp_path / "end.fdb", path, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos") as session:
            entry = session.save_state()
            assert session.run()["outcome"] == "guest_exit"
            end = session.save_state()
            session.load_state(end["artifact"])
            assert session.status()["program"] == ""
            assert session.frame_probe([])["frame_sha256"]
            for action in (session.run, session.step, session.resume, lambda: session.keyboard.press("a"),
                           lambda: session.click(0, 0), lambda: session.write_registers({"ax": {"expected": 0, "value": 5}})):
                with pytest.raises(ValueError, match="program has ended"):
                    action()
            session.load_state(entry["artifact"])
            assert session.run()["outcome"] == "guest_exit"
