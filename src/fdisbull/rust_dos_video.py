"""Frame observations and checked pointer input for a paused Rust-DOS guest."""
import hashlib
import io
import json
import uuid

from PIL import Image

from .rust_dos_probe import RustDOSEditConflict, RustDOSProbeError
from .scenes import SceneSessionMixin
from .screenshot_codecs import ENCODINGS, RGBAFrame
from .screenshot_grid import describe_probe_cells, probe_centers, validate_probe_cells
from .screenshot_hooks import ScreenshotHookSessionMixin


def _identity(*fields):
    # Opaque, JSON-safe tokens. Full hashes are retained alongside the IDs.
    return int(hashlib.sha256(json.dumps(fields).encode()).hexdigest()[:13], 16)


def _capture_image(meta, rgb, encoding):
    """Produce the requested lossless image from a single raw RGB24 frame."""
    meta.update(requested_encoding=encoding, native_transport_encoding="rgb24")
    image = Image.frombytes("RGB", (meta["width"], meta["height"]), rgb)
    if encoding == "png-indexed":
        colors = image.getcolors(maxcolors=256)
        if colors is None:
            raise ValueError("Lossless png-indexed requires at most 256 distinct RGB colors")
        # Construct the exact palette, including low-bit differences. Never
        # quantize, dither or silently substitute a true-color PNG.
        palette = sorted(bytes(color) for _, color in colors)
        lookup = {color: i for i, color in enumerate(palette)}
        indices = bytes(lookup[rgb[i:i + 3]] for i in range(0, len(rgb), 3))
        image = Image.frombytes("P", image.size, indices)
        image.putpalette(b"".join(palette))
        meta["palette_colors"] = len(palette)
    elif encoding == "rgba-zstd":
        # DOSBox-X decompresses its RGBA wire data before archiving PNG.
        # Stock Rust-DOS already supplied uncompressed RGB. Supply the same
        # opaque RGBA image directly, without claiming Zstd transport.
        image = image.convert("RGBA")
    return image


class RustDOSVideoMixin(SceneSessionMixin, ScreenshotHookSessionMixin):
    _screenshot_barrier_field = "frames_drawn"

    @staticmethod
    def _pointer_observation(status):
        """Keep missing native fields distinct from zero and from input requests."""
        mouse = status.get("mouse")
        if not isinstance(mouse, dict):
            mouse = {}
        x, y, buttons = (mouse.get(k) for k in ("x", "y", "buttons"))
        position = all(type(v) is int and 0 <= v <= 0xffff for v in (x, y))
        mask = type(buttons) is int and 0 <= buttons <= 0xff
        return dict(source="native_status.mouse", position_reported=position, buttons_reported=mask,
                    guest_xy=[x, y] if position else None, buttons=buttons if mask else None,
                    state_revision=status.get("state_seq"), guest_consumption_proven=False)

    def _display(self, *, require_program=False):
        status = self._raw_status()
        if require_program:
            self._check_program(status)
        if status.get("paused") is not True:
            raise ValueError("Pause the guest before capturing a frame or sending pointer input")
        video = status.get("video") or {}
        geometry = video.get("frame") or {}
        width, height = geometry.get("width"), geometry.get("height")
        mode, seq = video.get("mode"), status.get("state_seq")
        if (type(seq) is not int or seq < 0 or type(mode) is not int
                or any(type(n) is not int or not 1 <= n <= 4096 for n in (width, height))
                or width * height > 4 * 1024 * 1024):
            raise RustDOSProbeError("Invalid Rust-DOS frame geometry or state sequence")
        return dict(width=width, height=height, source_bpp=24, double_width=False,
                    double_height=False, coordinate_space="screenshot_pixels",
                    state_revision=seq, video_mode=mode, backend="rust-dos",
                    frames_drawn=(status.get("activity") or {}).get("frames_drawn"),
                    mode_id=_identity(video.get("adapter"), mode, width, height),
                    source_sha256=self.metadata["source_sha256"],
                    emulator_sha256=self.metadata["emulator_sha256"],
                    runtime_profile=self.metadata["runtime_profile"])

    def _frame(self, *, require_program=False, render_op=None):
        meta = self._display(require_program=require_program)
        size = (meta["width"], meta["height"])
        if render_op is None:
            rgb = self.probe.frame_rgb(state_seq=meta["state_revision"], size=size)
        else:
            rgb = self.probe.completed_render_rgb(op=render_op, state_seq=meta["state_revision"], size=size)
        if len(rgb) != meta["width"] * meta["height"] * 3:
            raise RustDOSProbeError("Rust-DOS frame length differs from the reported dimensions")
        digest = hashlib.sha256(rgb).hexdigest()
        meta.update(frame_sha256=digest, transport="RGB24",
                    frame_id=_identity(self.run_id, self._runtime_epoch, meta["state_revision"],
                                       meta["mode_id"], digest))
        return meta, rgb

    def _pointer(self, action, x, y, button, hold_ms, mode_id, frame_id):
        if button not in ("left", "right", "middle"):
            raise ValueError("button must be left, right or middle")
        if type(hold_ms) is not int or not 1 <= hold_ms <= 1000:
            raise ValueError("hold_ms must be between 1 and 1000")
        if action in ("click", "down") and button in self._mouse_leases.values():
            raise ValueError("Mouse button already has a live lease")
        meta = (self._display(require_program=action != "up") if frame_id is None
                else self._frame(require_program=True)[0])
        for key, expected in (("mode_id", mode_id), ("frame_id", frame_id)):
            if expected is not None and (type(expected) is not int or expected != meta[key]):
                raise ValueError("Stale mouse target " + key)
        if action != "up" and (type(x) is not int or type(y) is not int
                               or not 0 <= x < meta["width"] or not 0 <= y < meta["height"]):
            raise ValueError("Pointer target outside the captured native frame")
        try:
            reply = self.probe.mouse(x, y, action=action, button=button, hold_ms=hold_ms,
                                     state_seq=meta["state_revision"])
        except RustDOSEditConflict as error:
            raise ValueError("Guest changed before pointer dispatch") from error
        except RustDOSProbeError as error:
            # An interrupted press could leave the button held without an owner.
            self._close_after_error(error)
            raise
        if not self._input_acknowledged(reply):
            error = RustDOSProbeError("Rust-DOS did not acknowledge pointer input")
            self._close_after_error(error)
            raise error
        return self._input_result("click" if action == "click" else "mouse-" + action, reply,
                                  x=x, y=y, button=button, mode_id=meta["mode_id"],
                                  frame_id=frame_id, state_revision=meta["state_revision"])

    def click(self, x, y, *, button="left", hold_ms=80, mode_id=None, frame_id=None):
        return self._pointer("click", x, y, button, hold_ms, mode_id, frame_id)

    def mouse_move(self, x, y, *, mode_id=None, frame_id=None):
        return self._pointer("move", x, y, "left", 1, mode_id, frame_id)

    def mouse_down(self, x, y, *, button="left", mode_id=None, frame_id=None):
        result = self._pointer("down", x, y, button, 1, mode_id, frame_id)
        lease = uuid.uuid4().hex
        self._mouse_leases[lease] = button
        return dict(result, lease=lease)

    def mouse_up(self, lease):
        if not isinstance(lease, str) or lease not in self._mouse_leases:
            raise ValueError("Unknown, consumed or unrelated mouse lease")
        # Release at the current position, including after a drag or a mode change.
        result = self._pointer("up", None, None, self._mouse_leases[lease], 1, None, None)
        del self._mouse_leases[lease]
        return dict(result, lease=lease, consumed=True)

    def frame_probe(self, points, *, cell_grid=None, mode13h=False):
        from .dos_mode13 import add_mode13h, validate_mode13h
        validate_mode13h(mode13h, cell_grid)
        if cell_grid is not None:
            validate_probe_cells(cell_grid, points)
        else:
            if not isinstance(points, list) or len(points) > 4096:
                raise ValueError("Probe requires a list of at most 4096 points")
            for point in points:
                if (not isinstance(point, (list, tuple)) or len(point) != 2
                        or any(type(v) is not int or not 0 <= v < 4096 for v in point)):
                    raise ValueError("Invalid frame probe point")
        meta, rgb = self._frame()
        samples = []
        native = points if cell_grid is None else probe_centers(cell_grid, points, meta)
        for x, y in native:
            if x >= meta["width"] or y >= meta["height"]:
                raise ValueError("Probe point outside the captured native frame")
            start = (y * meta["width"] + x) * 3
            samples.append(dict(x=x, y=y, rgb=list(rgb[start:start + 3])))
        result = dict(meta, format="rgb-samples", samples=samples)
        if cell_grid is not None:
            result = describe_probe_cells(result, cell_grid, points)
        if mode13h:
            add_mode13h(self, result, rust=True)
        self._event("frame-probe", result)
        return result

    def frame_rgba(self, *, encoding="rgb24"):
        if encoding not in ("rgb24", *ENCODINGS):
            raise ValueError("Frame encoding must be rgb24, png, png-indexed or rgba-zstd")
        meta, rgb = self._frame()
        width, height = meta["width"], meta["height"]
        image = _capture_image(meta, rgb, encoding)
        pixels = (image if image.mode == "RGBA" else image.convert("RGBA")).tobytes()
        digest = hashlib.sha256(pixels).hexdigest()
        meta.update(format="rgba", encoding="rgba", pixel_format="RGBA8", stride=width * 4,
                    uncompressed_bytes=len(pixels), sha256=digest, raw_sha256=digest)
        return RGBAFrame(width, height, pixels, digest, meta)

    def screenshot(self, name="screenshot.png", *, grid=False, grid_step=32, hooks=True, encoding="png"):
        from .external_files import _file_name
        from .screenshot_grid import validate_step

        _file_name(name)
        validate_step(grid_step)
        if type(grid) is not bool or type(hooks) is not bool:
            raise ValueError("Rust-DOS requires Boolean grid and hook flags")
        if encoding not in ENCODINGS:
            raise ValueError("Screenshot encoding must be png, png-indexed or rgba-zstd")
        if grid and not hasattr(self.project, "debug_grid"):
            raise ValueError("Screenshot grids require a project database")
        if not self._history:
            return self._capture_png(name, grid, grid_step, None, encoding)
        return self._capture_with_hooks(
            lambda evidence: self._capture_png(name, grid, grid_step, evidence, encoding), hooks=hooks)

    def _capture_png(self, name, grid, grid_step, evidence, encoding):
        meta, rgb = self._frame()
        if evidence:
            if evidence.get("require_fresh_frame"):
                before, after = evidence["before_frame_id"], meta["frames_drawn"]
                if type(before) is not int or type(after) is not int or after <= before:
                    raise ValueError("Screenshot preparation needs a newly observed native draw")
            meta["screenshot_hooks"] = evidence
        image = _capture_image(meta, rgb, encoding)
        stream = io.BytesIO()
        image.save(stream, format="PNG", compress_level=1 if encoding == "rgba-zstd" else -1)
        png = stream.getvalue()
        meta.update(format="png", encoding="png-indexed" if image.mode == "P" else "png",
                    sha256=hashlib.sha256(png).hexdigest())
        raw = self._artifact(name[:248] + ".raw.png" if grid else name, "screenshot", png, meta)
        if grid:
            return self.project.debug_grid(raw["artifact"], name=name, step=grid_step)
        if "data_base64" in raw:
            raw["png_base64"] = raw.pop("data_base64")
        return {**raw, "run": self.run_id, "backend": self.backend_name,
                "width": meta["width"], "height": meta["height"], "bytes": len(png)}

    def click_frame(self, x, y, *, name="click-frame.png", grid_step=8, button="left",
                    hold_ms=80, mode_id=None, cell_grid=None, placement="center"):
        from .screenshot_grid import click_target, validate_frame_click

        validate_frame_click(x, y, backend="rust-dos", name=name, grid_step=grid_step, button=button,
                             hold_ms=hold_ms, mode_id=mode_id, cell_grid=cell_grid, placement=placement)
        if not hasattr(self.project, "debug_grid"):
            raise ValueError("Click frames require a project database")
        clean = self.screenshot(name[:248] + ".raw.png")
        meta = clean["metadata"]
        if cell_grid is not None:
            x, y, cell = click_target(cell_grid, x, y, meta, placement=placement, backend="rust-dos")
        if mode_id is not None and (type(mode_id) is not int or mode_id != meta["mode_id"]):
            raise ValueError("Stale mouse target mode_id")
        frame = self.project.debug_grid(clean["artifact"], name=name, step=grid_step, target=[x, y])
        click = self.click(x, y, button=button, hold_ms=hold_ms,
                           mode_id=meta["mode_id"], frame_id=meta["frame_id"])
        result = dict(run=self.run_id, x=x, y=y, mode_id=meta["mode_id"], frame_id=meta["frame_id"],
                      frame=frame, click=click, frame_phase="before_queued_click")
        if cell_grid is not None:
            result["cell"] = cell
            result["placement"] = placement
        self._event("click-frame", result)
        return result
