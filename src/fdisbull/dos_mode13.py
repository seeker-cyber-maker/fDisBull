"""Read a caller-selected mode 13h layout alongside, independently of, RGB."""

import base64
from hashlib import sha256
import re


_SIZE = 320 * 200


def validate_mode13h(enabled, cell_grid):
    if type(enabled) is not bool:
        raise ValueError("mode13h must be a boolean")
    if enabled and cell_grid not in ([320, 200], (320, 200)):
        raise ValueError("mode13h requires cell_grid=[320,200]")


def _checked_data(encoded, length):
    if not isinstance(encoded, str) or len(encoded) != 4 * ((length + 2) // 3):
        raise ValueError("Incomplete mode 13h memory reply")
    data = base64.b64decode(encoded, validate=True)
    if len(data) != length:
        raise ValueError("Invalid mode 13h memory length")
    return data


def _dosbox(session, frame):
    from .dosbox_rpc import DOSBoxRPC
    from .scenes import _probe_identity

    if not isinstance(session.rpc, DOSBoxRPC) or session.metadata.get("backend", "dosbox") != "dosbox":
        raise ValueError("mode13h requires a native DOS debugger")
    identity = _probe_identity(frame)

    def check(reply):
        if (reply.get("session_id") != session.session_id or identity[0] != session.session_id
                or type(reply.get("state_revision")) is not int or reply["state_revision"] != identity[1]):
            raise ValueError("Mode 13h session or paused revision changed")
        return reply

    def memory(offset, size):
        address = dict(space="linear", offset=f"0x{offset:08X}")
        reply = check(session.call("memory.read", dict(address=address, length=size)))
        data = _checked_data(reply.get("data_base64"), size)
        if (reply.get("address") != address or reply.get("view") != "ram"
                or type(reply.get("byte_count")) is not int or reply["byte_count"] != size
                or reply.get("sha256") != sha256(data).hexdigest()):
            raise ValueError("Unverified mode 13h DOSBox-X memory")
        return data

    state = check(session.call("session.status"))
    cpu = check(session.call("state.get_registers"))
    context = cpu.get("address_context")
    if (state.get("state") != "stopped" or cpu.get("cpu_mode") != "real"
            or not isinstance(context, dict) or context.get("cpu_mode") != "real"
            or context.get("paging_enabled") is not False
            or memory(0x449, 1) != b"\x13"):
        raise ValueError("Mode 13h needs a stopped unpaged real-mode guest and BIOS mode 13h")
    data = memory(0xa0000, _SIZE)
    if (check(session.call("session.status")).get("state") != "stopped"
            or _probe_identity(session._native_frame_probe([])) != identity):
        raise ValueError("Mode 13h frame changed during memory read")
    return data, None


def _stop(reply):
    from .rust_dos_transfer import _identity

    try:
        return _identity(reply)
    except (KeyError, TypeError) as exc:
        raise ValueError("Missing mode 13h stop identity") from exc


def _dac(reply, identity):
    if _stop(reply) != identity:
        raise ValueError("Mode 13h DAC and registers came from different stops")
    entries, bits, mask = (reply.get(k) for k in ("entries", "bits", "mask"))
    if (reply.get("present") is not True
            or type(bits) is not int or bits not in (6, 8)
            or not isinstance(mask, str) or not re.fullmatch("[0-9A-F]{2}", mask)
            or not isinstance(entries, list) or len(entries) != 256
            or any(not isinstance(s, str) or not re.fullmatch("[0-9A-F]{6}", s) for s in entries)):
        raise ValueError("Invalid mode 13h DAC snapshot")
    colors = bytes.fromhex("".join(entries))
    if max(colors) >= 1 << bits:
        raise ValueError("Invalid mode 13h DAC component")
    return bits, int(mask, 16), colors


def _rust(session, frame):
    from .rust_dos_deterministic import require_same_draw_stop
    from .rust_dos_image import paragraph_stop
    from .rust_dos_transfer import _u64

    before = session._raw_status()
    identity = _stop(before)
    video = before.get("video")
    geometry = video.get("frame") if isinstance(video, dict) else None
    # Require the complete stock stop. With no icount, paragraph_stop can
    # accept legacy CS:IP-only displays lacking CR0 and a revision binding.
    if (not _u64(before.get("icount")) or not before.get("program")
            or not _u64(frame.get("state_revision")) or frame["state_revision"] != identity[0]
            or not _u64(frame.get("frames_drawn"))
            or (before.get("activity") or {}).get("frames_drawn") != frame["frames_drawn"]
            or not isinstance(geometry, dict) or geometry.get("width") != frame["width"]
            or geometry.get("height") != frame["height"]
            or video.get("mode") != 0x13 or frame.get("video_mode") != 0x13
            or not paragraph_stop(session.probe.registers(), before, before.get("cpu_mode"))):
        raise ValueError("Mode 13h needs a paused unpaged DOS guest and BIOS mode 13h")

    def memory(query, address, size):
        reply = session.probe.memory(query, length=size)
        if (_stop(reply) != identity or reply.get("addr") != address
                or type(reply.get("len")) is not int or reply["len"] != size):
            raise ValueError("Unverified mode 13h Rust-DOS memory")
        return _checked_data(reply.get("base64"), size)

    if memory("0040:0049", "00449", 1) != b"\x13":
        raise ValueError("Inconsistent BIOS mode 13h")
    data = memory("A000:0000", "A0000", _SIZE)
    features = session.probe._json_request("GET", "/api/version", timeout=5).get("features")
    if not isinstance(features, list) or not all(isinstance(f, str) for f in features):
        raise ValueError("Missing Rust-DOS feature list")
    dac = None
    if "vga_dac" in features:
        dac = _dac(session.probe._json_request("GET", "/api/vga/dac", timeout=5), identity)
    after = session._raw_status()
    require_same_draw_stop(before, after, "mode 13h memory read")
    if before["video"] != after["video"]:
        raise ValueError("Mode 13h Rust-DOS display changed during memory read")
    return data, dac


def add_mode13h(session, frame, *, rust):
    """Keep current A000 bytes separate from any last completed frame."""
    if (frame["width"], frame["height"]) not in ((320, 200), (640, 400)):
        raise ValueError("Unexpected mode 13h capture geometry")
    data, dac = (_rust if rust else _dosbox)(session, frame)
    info = dict(layout="320x200-linear", base="A000:0000", length=len(data),
                sha256=sha256(data).hexdigest(), source="paused-guest-memory",
                frame_relation="independent", dac=None)
    if dac is not None:
        bits, mask, colors = dac
        info["dac"] = dict(bits=bits, mask=mask, sha256=sha256(colors).hexdigest())
    for sample in frame["samples"]:
        x, y = sample["cell"]
        offset = 320 * y + x
        value = data[offset]
        sample.update(vram_offset=offset, vram_byte=value)
        if dac is not None:
            index = value & mask
            rgb = list(colors[3 * index:3 * index + 3])
            sample.update(dac_index=index, dac_rgb=rgb,
                          dac_matches_rgb=rgb == (sample["rgb6"] if bits == 6 else sample["rgb"]))
    frame["mode13h"] = info
