"""Replay a short ASCII argument at the end of conventional DOS RAM."""

import pytest

from test_z_rust_near_live import PROGRAMS, capture, cpu, elapsed, ok, opened, read


@pytest.mark.parametrize("profile", ["fixed", "ordinary", "dosbox"])
def test_replay_short_string_at_conventional_memory_boundary(tmp_path, monkeypatch, profile):
    # Orbit runs in a private bare guest with no interrupts. At its flat entry
    # put the title in the last eight bytes below the video aperture. Two
    # nonzero bytes after the terminator must survive both calls unchanged.
    start = 0xA0000 - 8
    title = b"ORBIT\0!?"
    image = bytearray(PROGRAMS["orbit"])
    setup = (
        b"\xba" + start.to_bytes(4, "little")  # mov edx, start
        + b"\xc7\x02" + title[:4]             # mov dword [edx], 'ORBI'
        + b"\xc7\x42\x04" + title[4:]         # mov dword [edx+4], rest
    )
    badge_call = 54
    setup += bytes((0xEB, badge_call - len(setup) - 2))
    assert len(setup) < 48 and image[256 + badge_call] == 0xE8
    image[256:256 + len(setup)] = setup
    monkeypatch.setitem(PROGRAMS, "orbit", bytes(image))
    with opened(tmp_path, "orbit", profile) as (z, base):
        observed = ok(z, "capture-native-call", name="title", callsite=base + badge_call,
                      code_selector=8, argument_registers=["edx"], argument_bytes=len(title),
                      guest_ms=200, timeout_ms=45000)
        capture(observed, profile, base + badge_call, base + 96, 5, 42)
        argument, = observed["arguments"]
        assert argument["value"] == start and argument["c_string"] == "ORBIT"
        assert read(z, start, 8) == title and read(z, base + 144, 8) == b"ORBIT\0\0\0"
        before = cpu(z)
        # Eight readable bytes do not give permission to replace six letters.
        # The captured value occupies five characters and the terminator.
        with elapsed(z, profile, 0):
            rejected = z.handle(dict(verb="invoke-captured-call", params=dict(
                name="title", string_args={"EDX": "EXCESS"})))
        assert not rejected["ok"] and "observed string capacity" in rejected["error"]["message"]
        assert cpu(z) == before and read(z, start, 8) == title
        assert read(z, base + 144, 8) == b"ORBIT\0\0\0"
        with elapsed(z, profile, 35):
            result = ok(z, "invoke-captured-call", name="title", string_args={"EDX": "GLOW"},
                        guest_ms=200, timeout_ms=45000)
        assert int(result["returned_eax"], 16) == 4
        assert result["cpu_restored"] and result["stack_window_restored"] and result["string_arguments_restored"]
        assert cpu(z) == before and read(z, start, 8) == title
        assert read(z, base, 128) == image[256:384]
        assert read(z, base + 144, 8) == b"GLOW\0\0\0\0"
