"""Compare canonical PNG artifacts, opaque RGBA and the actual native transport."""

import base64
from hashlib import sha256
import io
import os

from PIL import Image
import pytest

from fdisbull.project import Project
from fdisbull.screenshot_codecs import ENCODINGS
from fdisbull.screenshot_hooks import ScreenshotHookError
from test_rust_dos_backend import local_session_fixture as local_session_fixture
from test_rust_dos_history import session_server_fixture as session_server_fixture, target


# Static mode 13h image. Fill the top half white and leave the lower half black.
BANDS = bytes.fromhex("b81300 cd10 b800a0 8ec0 fc 31ff b80f0f b9803e f3ab ebfe")


def _colors(d, monkeypatch, count):
    # Distinct colors differing only in their low bits must survive.
    rgb = b"".join(bytes((n & 255, n >> 8, 19)) for n in range(count))
    meta = dict(width=count, height=1, transport="RGB24", frame_sha256=sha256(rgb).hexdigest(),
                frame_id=91, state_revision=23, mode_id=1, frames_drawn=4)
    monkeypatch.setattr(d, "_frame", lambda: (meta.copy(), rgb))
    return rgb


@pytest.mark.parametrize("count", [1, 2, 15, 255, 256])
def test_exact_palette_without_dithering(local_session, monkeypatch, count):
    d = local_session
    rgb = _colors(d, monkeypatch, count)
    result = d.screenshot(encoding="png-indexed")
    meta = result["metadata"]
    png = base64.b64decode(result["png_base64"], validate=True)
    assert meta["palette_colors"] == count and meta["encoding"] == "png-indexed"
    assert result["sha256"] == sha256(png).hexdigest() == meta["sha256"]
    with Image.open(io.BytesIO(png)) as image:
        assert image.mode == "P" and image.convert("RGB").tobytes() == rgb
        assert image.convert("RGBA").tobytes() == d.frame_rgba(encoding="png-indexed").pixels


def test_palette_overflow_never_quantizes_or_writes_a_substitute(local_session, monkeypatch):
    d = local_session
    rgb = _colors(d, monkeypatch, 257)
    with pytest.raises(ValueError, match="256 distinct"):
        d.screenshot(encoding="png-indexed")
    with pytest.raises(ValueError, match="256 distinct"):
        d.frame_rgba(encoding="png-indexed")
    rgba = d.screenshot(encoding="rgba-zstd")
    assert rgba["metadata"]["encoding"] == "png"
    with Image.open(io.BytesIO(base64.b64decode(rgba["png_base64"]))) as image:
        assert image.mode == "RGBA" and image.convert("RGB").tobytes() == rgb
        assert image.tobytes() == d.frame_rgba().pixels


def test_preflight_hook_cleanup_and_grid_source(tmp_path, fixture_server, monkeypatch):
    binary = target(tmp_path)
    with Project.create(tmp_path / "hooks.fdb", binary, image="com") as p:
        with p.debugger(fixture_server, binary.parent, backend="rust-dos") as d:
            policy = d.screenshot_hooks(dict(pre=[dict(op="status")], post=[dict(op="status")]))
            with pytest.raises(ValueError, match="encoding"):
                d.screenshot(encoding="jpeg")
            assert not p.debug_artifacts(run=d.run_id)["artifacts"]
            with monkeypatch.context() as patch:
                _colors(d, patch, 257)
                with pytest.raises(ScreenshotHookError) as failed:
                    d.screenshot(encoding="png-indexed")
                report = failed.value.result
                assert report["capture"] is None and report["post"]["ok"] and report["restore"]["ok"]
                assert "256 distinct" in report["errors"][0]["message"]
            grid = d.screenshot(encoding="png-indexed", grid=True)
            assert grid["screenshot_hooks"]["restore"]["ok"]
            raw = grid["metadata"]["coordinate_grid"]
            records = p.debug_artifacts(run=d.run_id)["artifacts"]
            source, = [r for r in records if r["kind"] == "screenshot"]
            assert raw["source_artifact"] == source["id"] and raw["source_sha256"] == source["sha256"]
            assert source["metadata"]["screenshot_hooks"]["policy"] == policy["id"]
            assert source["metadata"]["encoding"] == "png-indexed"
            assert raw["source_encoding"] == "png-indexed"
            assert raw["source_palette_colors"] == source["metadata"]["palette_colors"]
            assert grid["metadata"]["encoding"] == "png" and "palette_colors" not in grid["metadata"]


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires both DOS debuggers")
def test_saved_capture_route_and_reopened_pixels(tmp_path):
    pytest.importorskip("zstandard", reason="DOSBox-X raw screenshots require the optional decoder")
    game = tmp_path / "game"
    game.mkdir()
    path = game / "VIDEO.COM"
    path.write_bytes(BANDS)
    database = tmp_path / "video.fdb"
    with Project.create(database, path, image="com") as project:
        saved = project.debug_save_script("encodings.json", dict(format="fdisbull-script-1", steps=[
            dict(op="screenshot", name=encoding + ".png", encoding=encoding, hooks=False)
            for encoding in ENCODINGS]))
    for backend, real in (("dosbox", False), ("rust-dos", False), ("rust-dos", True)):
        rust = backend == "rust-dos"
        binary = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
        with Project(database) as p:
            with p.debugger(binary, game, backend=backend, deterministic=rust, real_mode=real) as d:
                d.run(guest_ms=250)
                reference = d.frame_rgba()
                report = d.script(script_id=saved["script_id"])
                assert report["ok"] and report["script_sha256"] == saved["sha256"]
                for encoding in ENCODINGS:
                    observed = d.frame_rgba(encoding=encoding)
                    assert observed.pixels == reference.pixels
                    assert observed.sha256 == sha256(reference.pixels).hexdigest()
                    if rust:
                        assert observed.metadata["requested_encoding"] == encoding
                        assert observed.metadata["transport"] == "RGB24"
                    elif encoding == "rgba-zstd":
                        assert observed.metadata["transport"]["encoding"] == encoding
        with Project(database) as reopened:
            for encoding, row in zip(ENCODINGS, report["steps"], strict=True):
                result = row["result"]
                meta = result["metadata"]
                if encoding == "png-indexed":
                    grid = reopened.debug_grid(result["artifact"])["metadata"]
                    assert grid["coordinate_grid"]["source_encoding"] == "png-indexed"
                    assert grid["coordinate_grid"]["source_palette_colors"] == 2
                    assert grid["encoding"] == "png" and "palette_colors" not in grid
                for key in ("frame_id", "mode_id", "state_revision", "width", "height"):
                    assert meta[key] == reference.metadata[key]
                assert meta["screenshot_hooks"]["bypassed"] == "explicit"
                if rust:
                    assert meta["native_transport_encoding"] == "rgb24" and meta["transport"] == "RGB24"
                    assert meta["requested_encoding"] == encoding
                    assert meta["frame_sha256"] == reference.metadata["frame_sha256"]
                elif encoding == "rgba-zstd":
                    assert meta["transport"]["raw_sha256"] == reference.sha256
                output = tmp_path / (result["artifact"] + ".png")
                reopened.debug_export(result["artifact"], output)
                assert sha256(output.read_bytes()).hexdigest() == result["sha256"] == meta["sha256"]
                with Image.open(output) as image:
                    assert image.format == "PNG" and meta["format"] == "png"
                    assert image.convert("RGBA").tobytes() == reference.pixels
                    if encoding == "png-indexed":
                        assert image.mode == "P" and meta["palette_colors"] == 2
                        assert meta["encoding"] == "png-indexed"
                    if encoding == "rgba-zstd":
                        assert image.mode == "RGBA" and meta["encoding"] == "png"
                    # Account for native scaling and 6-bit VGA channel expansion.
                    assert image.size in ((320, 200), (640, 400))
                    rgb = image.convert("RGB")
                    white = 252 if rust else 255
                    assert rgb.crop((0, 0, rgb.width, rgb.height // 2)).getextrema() == ((white, white),) * 3
                    assert rgb.crop((0, rgb.height // 2, rgb.width, rgb.height)).getextrema() == ((0, 0),) * 3
