"""Observe the original guest CALL and RET without invoking a debugger call."""

import pytest

from test_z_rust_near_live import check, elapsed, opened, read, step


def advance(z, profile, expected):
    d = z.ctx.d
    if profile == "dosbox":
        assert step(d) == expected
    else:
        result = d.step(1, timeout_ms=30000)
        assert result["outcome"] == "step" and result["steps"] == 1
        assert int(d.registers()["instruction_pointer"], 16) == expected


def observe_call(z, profile, site, target, body):
    before = z.ctx.d.registers()
    sp = int(before["general"]["esp"], 16)
    assert int(before["instruction_pointer"], 16) == site
    assert read(z, site, 5) == b"\xe8" + (target - site - 5).to_bytes(4, "little")
    nearby = read(z, sp - 8, 12)
    pushed = nearby[:4] + (site + 5).to_bytes(4, "little") + nearby[8:]
    with elapsed(z, profile, len(body) + 2):
        advance(z, profile, target)
        entry = z.ctx.d.registers()
        assert entry["segments"] == before["segments"]
        assert int(entry["general"]["esp"], 16) == sp - 4
        assert read(z, sp - 8, 12) == pushed
        for offset in body:
            advance(z, profile, target + offset)
        assert read(z, target + body[-1], 1) == b"\xc3"
        assert int(z.ctx.d.registers()["general"]["esp"], 16) == sp - 4
        assert read(z, sp - 8, 12) == pushed
        advance(z, profile, site + 5)
    # RET pops the pointer but leaves the dword in RAM.
    assert int(z.ctx.d.registers()["general"]["esp"], 16) == sp
    assert read(z, sp - 8, 12) == pushed


@pytest.mark.parametrize("profile", ["fixed", "ordinary", "dosbox"])
@pytest.mark.parametrize("name", ["tally", "orbit"])
def test_original_call_pushes_flat_fallthrough_and_ret_balances_stack(tmp_path, profile, name):
    with opened(tmp_path, name, profile) as (z, base):
        orbit = name == "orbit"
        check(z, name, base, 0 if orbit else 96, 3, 0, 0)
        if orbit:
            advance(z, profile, base + 1)
        site, target = (48, 80) if orbit else (176, 208)
        advance(z, profile, base + site)
        check(z, name, base, site, 3, 0, 0)
        observe_call(z, profile, base + site, base + target, (3, 5, 7))
        check(z, name, base, site + 5, 3, 3, 3)
        if orbit:
            advance(z, profile, base + 54)
            # Five characters, then a NUL check and a terminator store.
            body = (2,) + (5, 7, 9, 13, 14, 17, 2) * 5 + (5, 7, 19, 24)
            observe_call(z, profile, base + 54, base + 96, body)
            check(z, name, base, 59, 5, 3, 3, b"ORBIT\0\0\0")
