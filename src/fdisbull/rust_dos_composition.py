"""Validate one requested debugger composition against its paused CPU and exact RGB."""

from copy import deepcopy
from hashlib import sha256

from .rust_dos_probe import RustDOSProbeError


def composition(status, op):
    receipt = status.get("completed_render")
    geometry = (status.get("video") or {}).get("frame") or {}
    expected = dict(stage="requested_debug_composition", host_present_observed=False,
                    op=op, state_seq=status["state_seq"], stop_seq=status["stop_seq"],
                    cs_ip=status["cs_ip"], icount=status["icount"], emu_ns=status["activity"]["emulated_ns"],
                    latch_seq=status["display_latch"]["seq"], width=geometry.get("width"),
                    height=geometry.get("height"), pixel_format="RGB24")
    if (not isinstance(receipt, dict) or type(receipt.get("vga_dirty")) is not bool
            or any(type(receipt.get(k)) is not type(v) or receipt[k] != v for k, v in expected.items())
            or not isinstance(receipt.get("sha256"), str) or len(receipt["sha256"]) != 64):
        raise RustDOSProbeError("Missing or inconsistent requested debugger composition")
    return deepcopy(receipt)


def check_pixels(receipt, meta, rgb):
    if (receipt["state_seq"] != meta["state_revision"] or receipt["width"] != meta["width"]
            or receipt["height"] != meta["height"] or len(rgb) != 3 * meta["width"] * meta["height"]
            or receipt["sha256"] != meta["frame_sha256"] or receipt["sha256"] != sha256(rgb).hexdigest()):
        raise RustDOSProbeError("Completed composition RGB does not match the paused receipt")
