"""Authored COM guests exchange a doubleword with a debugger across RAM domains."""
import os

import pytest

from fdisbull.project import Project


ADDRESS = 0x00240010
READY = b"PM32" + bytes(8) + b"RDY!"

# COM offsets below are relative to its own load segment. No assembler
# or fixed load address is needed. The program stays in the owned guest.
_BOOT = bytes.fromhex(
    "fa e492 0c02 24fe e692 "     # CLI. Enable A20 through the fast gate.
    "6631c0 8cc8 66c1e004 "       # EAX = entry CS * 16
    "660540010000 66a38001 "      # [0180] = flat address of the 32-bit entry
    "6683c050 66a38a01 "          # [018a] = address of GDT at 0190
    "660f01168801 "              # LGDT [0188]
    "0f20c0 0c01 0f22c0 "        # Set CR0.PE without enabling paging.
    "66ff2e8001"                 # Far jump through [0180].
)
_SETUP = bytes.fromhex(
    "66b81000 8ed8 8ec0 8ed0 "   # DS, ES, SS = flat data selector 0010
    "bc00002500 "                # ESP = 00250000
)
_FLAT = _SETUP + bytes.fromhex(
    "bf10002400 "                # EDI = address of the 16-byte exchange
    "c707 504d3332 "             # Identity witness PM32
    "c74704 00000000 "           # Request
    "c74708 00000000 "           # Response
    "c7470c 52445921 "           # Ready marker RDY!
    "8b4704 85c0 74f9 "          # Wait for a nonzero request.
    "3544332211 894708 ebfe"     # Store request XOR 11223344h and wait.
)
_TABLE = bytes.fromhex(
    "00000000 0800 0000 "        # 0180 relocated entry and code selector
    "1700 00000000 0000 "        # 0188 table limit and relocated base
    "0000000000000000 "          # 0190 null
    "ffff0000009acf00 "          # 0198 flat 32-bit code
    "ffff00000092cf00"           # 01a0 flat 32-bit data
)
PROGRAM = _BOOT.ljust(0x40, b"\0") + _FLAT.ljust(0x40, b"\0") + _TABLE


def _paged_exchange():
    # Jump from the flat entry over the pointer slots and GDT to 01a8.
    skip = _SETUP + bytes((0xeb, 0x40 + len(_TABLE) - len(_SETUP) - 2))
    return _BOOT.ljust(0x40, b"\0") + skip.ljust(0x40, b"\0") + _TABLE + bytes.fromhex(
        "fc bf00002000 31c0 b900040000 f3ab "  # Zero the page directory at 200000.
        "c70500002000 03102000 "               # PDE 0 points at 201000.
        "b803000000 b900040000 "               # Map the first 4 MiB identically.
        "ab 0500100000 e2f8 "
        "c705001c2000 03002400 "               # Linear 300000 -> physical 240000.
        "c705041c2000 03002700 "               # Linear 301000 -> physical 270000.
        "c70500102400 11223344 "               # Sentinel in the adjacent physical frame.
        "b800002000 0f22d8 "                   # CR3 = page directory.
        "0f20c0 0d00000080 0f22c0 "           # Enable paging.
        "bffe0f3000 c707 504d3332 "            # PM32 straddles the two frames.
        "c74704 00000000 "                    # Clear response.
        "8b07 3d504d3332 74f7 "               # Wait for the new doubleword.
        "f7d0 894704 ebfe"                    # Record its bitwise complement.
    )


def _bind(d, space):
    item = d.bind_runtime_memory(space, ADDRESS, length=16, expected_hex=READY[:4].hex(),
                                 provenance="Authored PM32 exchange", space=space)
    assert item["observed_cpu_mode"] == "protected"
    assert item["identity"]["memory_context"]["space"] == space
    if space == "linear":
        context = item["identity"]["memory_context"]
        assert context["paging_enabled"] is False and context["a20_enabled"] is True
    assert d.runtime_memory(item["id"], length=16)["hex"] == READY.hex()
    return item["id"]


@pytest.mark.parametrize("backend,variable", [("dosbox", "FDISBULL_DOSBOX"), ("rust-dos", "RUST_DOS_BIN")])
def test_guarded_search_write_spans_two_noncontiguous_frames(tmp_path, backend, variable):
    if not os.environ.get(variable):
        pytest.skip(f"requires {variable}")
    game = tmp_path / "game"
    game.mkdir()
    path = game / "PAGES.COM"
    path.write_bytes(_paged_exchange())
    rust = backend == "rust-dos"
    with Project.create(tmp_path / "pages.fdb", path, image="com") as p:
        with p.debugger(os.environ[variable], game, backend=backend, deterministic=rust, real_mode=rust) as d:
            assert d.run(guest_ms=50, timeout_ms=10000)["outcome"] == "guest_time"
            regs = d.registers()
            assert regs["cpu_mode"] == "protected" and regs["address_context"]["paging_enabled"]
            assert int(regs["address_context"]["cr3"], 16) == 0x200000
            record = d.memory_snapshot(0x300ffe, length=8, task_id="PAGES exchange")
            assert [(p["linear"], p["physical"]) for p in record["capture"]["pages"]] == [
                ("0x300000", "0x240000"), ("0x301000", "0x270000")]
            original = int.from_bytes(b"PM32", "little")
            search = p.memory_search_start(record["artifact"], width=4, stride=4, mode="equal", value=original)
            assert search["results"]["candidate_count"] == 1
            d.bind_runtime_memory("adjacent", 0x241000, length=4, expected_hex="11223344",
                                  provenance="Unused adjacent frame", space="physical")
            plan = p.memory_edit_plan(search["artifact"], offset=0, value=0x12345678)["artifact"]
            assert d.memory_apply(plan)["verified"]
            assert d.run(guest_ms=20, timeout_ms=10000)["outcome"] == "guest_time"
            assert int(d.registers()["general"]["eax"], 16) == 0xedcba987
            for name, location, data in [("first", 0x240ffe, "7856"), ("next", 0x270000, "341287a9cbed")]:
                d.bind_runtime_memory(name, location, length=len(data)//2, expected_hex=data,
                                      provenance="Authored two-frame exchange", space="physical")
                assert d.runtime_memory(name, length=len(data)//2)["hex"] == data
            assert d.runtime_memory("adjacent", length=4)["hex"] == "11223344"


@pytest.mark.parametrize("backend,variable", [("dosbox", "FDISBULL_DOSBOX"), ("rust-dos", "RUST_DOS_BIN")])
def test_protected_exchange(tmp_path, backend, variable):
    if not os.environ.get(variable):
        pytest.skip(f"requires {variable}")
    game = tmp_path / "game"
    game.mkdir()
    path = game / "PM32.COM"
    path.write_bytes(PROGRAM)
    rust = backend == "rust-dos"
    with Project.create(tmp_path / "pm.fdb", path, image="com") as p:
        with p.debugger(os.environ[variable], game, backend=backend, deterministic=rust, real_mode=rust) as d:
            assert d.run(guest_ms=50, timeout_ms=10000)["outcome"] == "guest_time"
            regs = d.registers()
            assert regs["cpu_mode"] == "protected" and regs.get("project_address") is None
            assert int(regs["segments"]["cs"], 16) == 8 and int(regs["segments"]["ds"], 16) == 16
            assert int(regs["general"]["edi"], 16) == ADDRESS
            physical = _bind(d, "physical")
            linear = _bind(d, "linear")
            saved = d.save_state()
            for reverse in (False, True):
                source, other = (linear, physical) if reverse else (physical, linear)
                edit = d.write_runtime_memory(source, "78563412", offset=4, expected_hex="00000000")
                assert edit["verified"] and edit["dispatch_outcome"] == "readback-verified"
                assert not edit["state_restore_used"] and not edit["binding_invalidated"]
                with pytest.raises(ValueError, match="expected bytes mismatch"):
                    d.write_runtime_memory(other, "ffffffff", offset=4, expected_hex="00000000")
                assert d.runtime_memory(other, offset=4, length=8)["hex"] == "7856341200000000"
                assert d.run(guest_ms=50, timeout_ms=10000)["outcome"] == "guest_time"
                expected = (0x12345678 ^ 0x11223344).to_bytes(4, "little").hex()
                assert d.runtime_memory(other, offset=8, length=4)["hex"] == expected
                assert int(d.registers()["general"]["eax"], 16) == 0x12345678 ^ 0x11223344
                d.load_state(saved["artifact"])
                with pytest.raises(ValueError, match="invalidated|context changed"):
                    d.runtime_memory(other, length=4)
                physical = _bind(d, "physical")
                linear = _bind(d, "linear")
