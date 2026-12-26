"""Unchanged VGA images at successive timed retraces and renderer frames."""

from contextlib import contextmanager
import os
from unittest.mock import Mock

import pytest

from fdisbull.project import Project
from test_rust_dos_draw_identity import session as session
from test_rust_dos_draw_images import _check_png


NATIVE = os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN")
DOSBOX = os.environ.get("FDISBULL_DOSBOX")
LIVE = pytest.mark.skipif(not NATIVE, reason="requires FDISBULL_NATIVE_RUST_DOS_BIN")
# Mode 13h, fill 64000 bytes once with palette index 2, then JMP $.
STILL = bytes.fromhex("b81300 cd10 b800a0 8ec0 fc b80202 31ff b9007d f3ab ebfe")


@contextmanager
def _still(tmp_path, *, reference=False):
    game = tmp_path / "game"
    game.mkdir()
    exe = game / "STILL.COM"
    exe.write_bytes(STILL)
    options = dict(backend="dosbox") if reference else dict(backend="rust-dos", deterministic=True,
                                                            native_extensions=True)
    with Project.create(tmp_path / "still.fdb", exe, image="com") as project:
        with project.debugger(DOSBOX if reference else NATIVE, game, **options) as d:
            if reference:
                assert d.advance_frames(5)["completed_frames"] == 5
            else:
                caps = d.status()["capabilities"]
                assert caps["native_next_retrace"] and "next_retrace_v1" in caps["native_features"]
                assert d.run(guest_ms=100, timeout_ms=30000)["outcome"] == "guest_time"
            yield d


def test_draw_only_server_cannot_silently_sample_retraces(session):
    session._native_feature = lambda name: name == "next_draw"
    session._timeline_admit = Mock()
    session.probe.native_control = Mock(side_effect=AssertionError("unexpected control"))
    session._run_deterministic = Mock(side_effect=AssertionError("unexpected timed sampler"))
    with pytest.raises(ValueError):
        session.advance_frames(sampling="retrace")
    session.probe.native_control.assert_not_called()
    session._run_deterministic.assert_not_called()


def test_retrace_refuses_a_step_budget_before_dispatch(session):
    session._native_feature = lambda name: name == "next_retrace_v1"
    session.probe.native_control = Mock(side_effect=AssertionError("unexpected control"))
    with pytest.raises(ValueError):
        session.advance_frames(sampling="retrace", max_steps=1)
    session.probe.native_control.assert_not_called()


def _check_latch(frame, drawn, pixels):
    assert frame["completed"] and frame["sampling"] == "retrace"
    assert frame["exact_renderer_boundary"] is False
    receipt = frame["retrace"]
    previous, latch = receipt["from"], receipt["to"]
    assert receipt["single"] is True and latch["seq"] == previous["seq"] + 1
    assert latch["retraces_crossed"] == 1
    assert previous["edge_ns"] < latch["edge_ns"] <= latch["observed_ns"] <= frame["guest_stop_ns"]
    first = frame["first_observed"]
    assert first["guest_ns"] == frame["guest_stop_ns"] and first["op"] == frame["op"]
    assert latch["frames_drawn"] == first["frames_drawn"] == drawn
    assert first["frame_sha256"] == frame["frame_sha256"] == pixels
    return latch


@LIVE
def test_advance_frames_distinguishes_repeated_pixels_from_a_new_draw(tmp_path):
    with _still(tmp_path) as d:
        initial = d.status()
        image = d.frame_probe([[160, 100]])
        r, g, b = image["samples"][0]["rgb"]
        assert g > max(r, b)  # Verify the one-time paint actually reached the screen.
        pixels = image["frame_sha256"]
        result = d.advance_frames(3, sampling="retrace", timeout_ms=30000)
        assert result["completed_frames"] == 3
        frames = result["frames"]
        for frame in frames:
            _check_latch(frame, initial["activity"]["frames_drawn"], pixels)
        assert len({frame["frame_id"] for frame in frames}) == 3
        for a, b in zip(frames, frames[1:]):
            assert a["retrace"]["to"] == b["retrace"]["from"]
            assert a["stop_seq"] < b["stop_seq"]
        stop = d.status()["stop"]
        assert stop["reason"] == "retrace" and stop["op"] == frames[-1]["op"]
        assert stop["retrace"] == frames[-1]["retrace"]


@LIVE
@pytest.mark.parametrize("storage", ["full", "delta"])
def test_rewind_keeps_both_image_references_and_replays_the_next_edge(tmp_path, storage):
    with _still(tmp_path) as d:
        d.timeline_start(max_frames=3, storage_mode=storage)
        drawn = d.status()["activity"]["frames_drawn"]
        pixels = d.frame_probe([])["frame_sha256"]

        def advance():
            result = d.timeline_advance(sampling="retrace", timeout_ms=30000)
            row, = result["frames"]
            frame = row["native_frame"]
            _check_latch(frame, drawn, pixels)
            assert frame["first_observed"]["image_retained"]
            retained = result["timeline"]["points"][-1]
            assert retained["first_image_retained"] and retained["additional_image_size"] == 0
            return row

        first = advance()
        future = advance()
        assert first["point"] != future["point"]
        assert first["checkpoint_sha256"] != future["checkpoint_sha256"]
        back = d.timeline_rewind(1, timeout_ms=30000)
        assert back["restored"]["display_verified"]
        assert back["timeline"]["point"] == first["point"]
        assert back["timeline"]["checkpoint_sha256"] == first["checkpoint_sha256"]
        assert d.frame_probe([])["frame_sha256"] == pixels
        early = d.timeline_image(observation="first_observed")
        final = d.timeline_image()
        assert early["sha256"] == final["sha256"]
        assert early["metadata"]["checkpoint_stop"] and early["metadata"]["current_machine"]
        assert early["metadata"]["op"] == first["native_frame"]["first_observed"]["op"]
        for name, image in (("first", early), ("checkpoint", final)):
            assert image["metadata"]["point"] == first["point"]
            _check_png(d, image, tmp_path / (name + ".png"), pixels)

        replay = advance()
        a, b = future["native_frame"], replay["native_frame"]
        # The observer starts a new sequence on load. Compare the guest
        # edge and stopped CPU, excluding journal and runtime identities.
        assert b["retrace"]["from"]["seq"] == 0
        assert a["retrace"]["to"]["edge_ns"] == b["retrace"]["to"]["edge_ns"]
        assert a["retrace"]["to"]["observed_ns"] == b["retrace"]["to"]["observed_ns"]
        for key in ("cs_ip", "icount", "guest_ns", "frame_sha256"):
            assert a["first_observed"][key] == b["first_observed"][key]


@pytest.mark.skipif(not DOSBOX, reason="requires FDISBULL_DOSBOX")
def test_reference_renderer_completes_repeated_static_images(tmp_path):
    # DOSBox-X exposes a complete renderer source frame and its own
    # sequence. No equivalence of the two clocks or frame counts follows.
    with _still(tmp_path, reference=True) as d:
        d.timeline_start(max_frames=3)
        ids, images = [], []
        for _ in range(3):
            item, = d.timeline_advance(timeout_ms=30000)["frames"]
            frame = item["native_frame"]
            assert frame["completed"] and frame["stop_reason"]["kind"] == "frame"
            ids.append(frame["frame_id"])
            images.append(d.timeline_image()["sha256"])
        assert ids[0] < ids[1] < ids[2]
        assert len(set(images)) == 1
        d.timeline_rewind(2)
        assert d.timeline_image()["sha256"] == images[0]
