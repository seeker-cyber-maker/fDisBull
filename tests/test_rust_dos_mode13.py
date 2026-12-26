"""Native VGA bytes are a separate observation from the rendered pixel."""
from hashlib import sha256
import base64
import os
from unittest.mock import Mock

import pytest

from fdisbull.debug_script import validate_script
from fdisbull.dos_mode13 import _dac, add_mode13h
from fdisbull.dosbox_rpc import DOSBoxRPC
from fdisbull.project import Project
from test_rust_dos_grid_probe import Reference, Rust


POINTS = [[0, 0], [1, 0], [319, 199], [0, 0]]
GRID = [320, 200]


@pytest.mark.parametrize("request_mode,grid", [
    (1, GRID), ("true", GRID), (None, GRID), (True, None), (True, [80, 25]), (True, [640, 400]),
])
def test_invalid_layout_before_dispatch(request_mode, grid):
    args = dict(points=[[0, 0]], mode13h=request_mode, cell_grid=grid)
    for session in (Reference(), Rust()):
        with pytest.raises(ValueError):
            session.frame_probe(**args)
        assert not session.calls and not session.events
    with pytest.raises(ValueError):
        validate_script({"format": "fdisbull-script-1", "steps": [
            {"op": "run", "guest_ms": 30}, {"op": "frame-probe", **args},
        ]})


def _palette(**change):
    return {**dict(state_seq=8, stop_seq=6, present=True, bits=6, mask="FF",
                   entries=["102030"] * 256), **change}


@pytest.mark.parametrize("invalid", [
    {"state_seq": 7}, {"stop_seq": 5}, {"bits": 7}, {"bits": 6.0}, {"present": False},
    {"mask": "F"}, {"entries": ["000000"] * 255}, {"entries": ["0000FF"] * 256},
    {"entries": ["-12345"] * 256},
])
def test_bad_dac_not_published(invalid):
    with pytest.raises(ValueError):
        _dac(_palette(**invalid), (8, 6))


def test_missing_dac_identity_is_an_invalid_response():
    data = _palette()
    del data["stop_seq"]
    with pytest.raises(ValueError, match="identity"):
        _dac(data, (8, 6))


def test_mask_and_eight_bit_components_do_not_replace_rgb():
    colors = ["000000"] * 256
    colors[1] = "82E210"
    bits, mask, table = _dac(_palette(entries=colors, bits=8, mask="0F"), (8, 6))
    assert (bits, mask, table[3:6]) == (8, 15, b"\x82\xe2\x10")


@pytest.fixture
def reference(monkeypatch):
    d = Reference()
    d.session_id, d.metadata, d.rpc = "ses-1", {}, Mock(spec=DOSBoxRPC)
    d.rpc.capabilities = {"video": {"pixel_probe": True}}
    invoke = d.call
    identity = dict(session_id=d.session_id, state_revision=10)
    plane = bytes([10]) * 64000

    def rpc(name, params=None):
        if name == "video.probe":
            return invoke(name, params)
        if name == "session.status":
            return dict(identity, state="stopped")
        if name == "state.get_registers":
            return dict(identity, cpu_mode="real", address_context={"cpu_mode": "real", "paging_enabled": False})
        assert name == "memory.read"
        data = b"\x13" if params["length"] == 1 else plane
        return dict(identity, address=params["address"], view="ram", byte_count=len(data),
                    sha256=sha256(data).hexdigest(), data_base64=base64.b64encode(data).decode())

    monkeypatch.setattr(d, "call", rpc)
    return d


@pytest.mark.parametrize("change", [
    {"state_revision": 11}, {"session_id": "ses-2"}, {"view": "execute"}, {"byte_count": 63999},
    {"sha256": "0" * 64}, {"data_base64": "AA=="}, {"address": {"space": "linear", "offset": "0x449"}},
])
def test_changed_or_truncated_vram_refused(reference, change, monkeypatch):
    call = reference.call

    def inject(name, params=None):
        reply = call(name, params)
        if name == "memory.read" and params["length"] == 64000:
            reply.update(change)
        return reply

    monkeypatch.setattr(reference, "call", inject)
    with pytest.raises(ValueError):
        reference.frame_probe(POINTS, cell_grid=GRID, mode13h=True)
    assert not reference.events


def test_raw_bytes_never_filled_in_from_display(reference):
    result = reference.frame_probe(POINTS, cell_grid=GRID, mode13h=True)
    assert [s["vram_offset"] for s in result["samples"]] == [0, 1, 63999, 0]
    assert result["mode13h"]["dac"] is None
    assert result["mode13h"]["sha256"] == sha256(b"\x0a" * 64000).hexdigest()
    assert all(s["vram_byte"] == 10 and "dac_rgb" not in s for s in result["samples"])
    with pytest.raises(ValueError, match="geometry"):
        add_mode13h(reference, dict(width=720, height=400), rust=False)


# Select mode 13h. Give palette slots 64 and 65 the same color through
# the BIOS. Write 64,65 at the start of the plane and 65 at the far edge.
TWO_INDICES = bytes.fromhex(
    "b81300 cd10 "
    "b81010 bb4000 b611 b522 b133 cd10 "
    "b81010 bb4100 b611 b522 b133 cd10 "
    "b800a0 8ec0 26c70600004041 26c606fff941 ebfe"
)


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires both DOS debuggers")
def test_same_visible_color_has_two_guest_indices(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "COLORS.COM"
    binary.write_bytes(TWO_INDICES)
    db = tmp_path / "colors.fdb"
    script = {"format": "fdisbull-script-1", "steps": [
        {"op": "run", "guest_ms": 200, "timeout_ms": 5000},
        {"op": "frame-probe", "points": POINTS, "cell_grid": GRID, "mode13h": True, "as": "sample"},
        {"op": "assert", "value": "$sample.samples.1.vram_byte", "equals": 65},
    ]}
    with Project.create(db, binary, image="com") as p:
        p.analyze()
        saved = p.debug_save_script("two-colors.json", script)
    expected = bytes([64, 65]) + bytes(63997) + bytes([65])
    for backend, real in [("dosbox", False), ("rust-dos", False), ("rust-dos", True)]:
        rust = backend == "rust-dos"
        exe = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
        with Project(db) as p, p.debugger(exe, game, backend=backend, deterministic=rust, real_mode=real) as d:
            with pytest.raises(ValueError):
                d.frame_probe(POINTS, cell_grid=GRID, mode13h=True)
            report = d.script(script_id=saved["script_id"], timeout_ms=15000)
            assert report["ok"], report["error"]
            frame = report["steps"][1]["result"]
            assert frame["mode13h"]["sha256"] == sha256(expected).hexdigest()
            pixels = frame["samples"]
            assert [s["vram_byte"] for s in pixels] == [64, 65, 65, 64]
            assert [s["vram_offset"] for s in pixels] == [0, 1, 63999, 0]
            assert all(s["rgb6"] == [17, 34, 51] for s in pixels)
            assert d.frame_probe([], cell_grid=GRID, mode13h=True)["mode13h"] == frame["mode13h"]
            if rust and "vga_dac" in d.probe._json_request("GET", "/api/version", timeout=5)["features"]:
                assert frame["mode13h"]["dac"]["bits"] == 6
                assert all(s["dac_index"] == s["vram_byte"] and s["dac_matches_rgb"] for s in pixels)
            else:
                assert frame["mode13h"]["dac"] is None
                assert all("dac_matches_rgb" not in s for s in pixels)


@pytest.fixture
def rust_video(monkeypatch):
    d = Rust()
    paused = dict(state_seq=8, stop_seq=6, paused=True, program="COLOR.COM", cpu_mode="real",
                  activity=dict(frames_drawn=7, emulated_ns=2000000), icount=1500, input_queue=0,
                  video=dict(mode=19, frame=dict(width=640, height=400)), cs_ip="1000:0100")
    d._raw_status = Mock(return_value=paused)
    d.probe = Mock()
    code = dict(selector="1000", attr="0093", base="00010000", limit="0000FFFF")
    d.probe.registers.return_value = dict(state_seq=8, stop_seq=6, cs="1000", ip="0100",
                                          eip="00000100", cr0="00000010", eflags="00000202",
                                          system=dict(mode="real", code32=False, segments={"cs": code}))
    plane = bytes([20]) * 64000

    def memory(address, length):
        data = plane if length == 64000 else b"\x13"
        return dict(state_seq=8, stop_seq=6, addr="A0000" if length == 64000 else "00449",
                    len=length, base64=base64.b64encode(data).decode())

    def version(method, path, *, timeout):
        assert path == "/api/version" and method == "GET"
        return dict(features=[])

    frame = d._frame

    def capture():
        meta, rgb = frame()
        return dict(meta, state_revision=8, video_mode=0x13, frames_drawn=7), rgb

    d.probe.memory.side_effect = memory
    d.probe._json_request.side_effect = version
    monkeypatch.setattr(d, "_frame", capture)
    return d


def test_no_inference_or_dac_calls_without_advertisement(rust_video):
    frame = rust_video.frame_probe(POINTS, cell_grid=GRID, mode13h=True)
    assert frame["mode13h"]["dac"] is None
    assert frame["samples"][0]["vram_byte"] == 20 and frame["samples"][0]["rgb6"] == [21, 63, 21]
    rust_video.probe._json_request.assert_called_once_with("GET", "/api/version", timeout=5)


@pytest.mark.parametrize("field,value", [
    ("stop_seq", 9), ("state_seq", 9), ("addr", "A0001"), ("len", 64001), ("base64", "AA=="),
])
def test_bad_rust_vram_refused(rust_video, field, value):
    memory = rust_video.probe.memory.side_effect

    def changed(address, length):
        reply = memory(address, length)
        if length == 64000:
            reply[field] = value
        return reply

    rust_video.probe.memory.side_effect = changed
    with pytest.raises(ValueError):
        rust_video.frame_probe(POINTS, cell_grid=GRID, mode13h=True)
    assert not rust_video.events


def test_draw_or_pause_drift_refused(rust_video):
    before = rust_video._raw_status.return_value
    for after in [dict(before, activity=dict(frames_drawn=8)), dict(before, stop_seq=8),
                  dict(before, state_seq=10), dict(before, cs_ip="1000:0110")]:
        rust_video._raw_status.side_effect = [before, after]
        with pytest.raises(ValueError):
            rust_video.frame_probe(POINTS, cell_grid=GRID, mode13h=True)
        assert not rust_video.events


def test_palette_read_is_independent_of_frame(rust_video):
    rust_video.probe._json_request.side_effect = [
        dict(features=["vga_dac"]), _palette(entries=["81FF80"] * 256, bits=8, mask="0F")]
    frame = rust_video.frame_probe(POINTS, cell_grid=GRID, mode13h=True)
    sample = frame["samples"][0]
    assert (sample["vram_byte"], sample["dac_index"]) == (20, 4)
    assert sample["dac_matches_rgb"] is False
    assert sample["rgb"] == [84, 252, 84] and sample["dac_rgb"] == [129, 255, 128]


def test_minimal_registers_cannot_override_evidence_of_paging(rust_video):
    # paragraph_stop accepts legacy CS:IP-only records for display. That
    # fallback cannot qualify the extra memory reads or a conflicting CR0.
    rust_video._raw_status.return_value.pop("icount", None)
    rust_video.probe.registers.return_value = dict(cs="1000", ip="0100", cr0="80000001",
                                                 state_seq=9, stop_seq=8, system=dict(mode="protected"))
    with pytest.raises(ValueError):
        rust_video.frame_probe(POINTS, cell_grid=GRID, mode13h=True)
    rust_video.probe.memory.assert_not_called()
    assert not rust_video.events


def test_rgb_geometry_must_match_paused_video_before_vram_read(rust_video):
    rust_video._raw_status.return_value["video"]["frame"] = dict(width=320, height=200)
    with pytest.raises(ValueError):
        rust_video.frame_probe(POINTS, cell_grid=GRID, mode13h=True)
    rust_video.probe.memory.assert_not_called()
    assert not rust_video.events


def test_guest_clock_cannot_change_mid_probe(rust_video):
    before = rust_video._raw_status.return_value
    after = dict(before, activity=dict(before["activity"], emulated_ns=3000000))
    rust_video._raw_status.side_effect = [before, after]
    with pytest.raises(ValueError):
        rust_video.frame_probe(POINTS, cell_grid=GRID, mode13h=True)
    assert not rust_video.events


def test_dosbox_rejects_contradictory_address_context(reference, monkeypatch):
    call = reference.call

    def changed(name, params=None):
        reply = call(name, params)
        if name == "state.get_registers":
            reply["address_context"]["cpu_mode"] = "protected"
        if name == "memory.read":
            pytest.fail("contradictory CPU modes reached memory.read")
        return reply

    monkeypatch.setattr(reference, "call", changed)
    with pytest.raises(ValueError):
        reference.frame_probe(POINTS, cell_grid=GRID, mode13h=True)
    assert not reference.events
