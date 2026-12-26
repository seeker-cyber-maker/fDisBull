"""A self-loading two-object LE image for live, local Rust-DOS tests."""
import os
from pathlib import Path
import shutil
import struct
import subprocess

import pytest

from fdisbull.project import Project
from test_le_loader import le_file

CODE, DATA = 0x210000, 0x240000
# Keep live coverage available without an assembler.
STUB = bytes.fromhex(
    "fae4920c0224fee6920e1f6631db8ccb66c1e3046689d86605ec11000066"
    "a3e8116689d866050412000066a3e0110f0116e6110f20c00c010f22c066"
    "ff2ee0110000000008001700000000000000000000000000ffff0000009b"
    "cf00ffff00000093cf0066b810008ed88ec08ed0bc40002400fc8db36001"
    "0000bf00002100b920000000f3a58db360110000bf00002400b910000000"
    "f3a5c7050400210000002400c7054400210001002400b800002100ffe0"
)
DPMI_STUB = bytes.fromhex(
    "0e1fbb0004b44acd210f82ee00b88716cd2f85c00f85e300f6c3010f84dc"
    "00893ea0128c06a21289f3b448cd210f82ca008ec0b80100ff1ea0120f82"
    "bd00b8040566bb0000210066b90030030066ba01000000cd310f82a20066"
    "81fb000021000f85970031c0b90200cd310f828c00a3a81289c3b9fbc0e8"
    "6d008b1ea81283c308b9f3c0e86000fafc8ec366be6001000066bf000021"
    "0066b9200000006766f3a566be6011000066bf0000240066b91000000067"
    "66f3a5266766c7050400210000002400266766c70544002100010024008e"
    "db8ed366bc4000240066b8000021002e66ff2ea412b80900cd31720db808"
    "00b9ffff89cacd317201c3b8014ccd2100000000000021000000"
)


def test_loader_rebuild(tmp_path):
    _rebuild(tmp_path, STUB)


def test_dpmi_loader_rebuild(tmp_path):
    _rebuild(tmp_path, DPMI_STUB, "-DDPMI")


def _rebuild(tmp_path, expected, *defines):
    nasm = shutil.which("nasm")
    if not nasm:
        pytest.skip("optional stub rebuild requires NASM")
    source = Path(__file__).parent / "fixtures" / "le_synthetic.asm"
    target = tmp_path / "stub.bin"
    subprocess.run([nasm, "-f", "bin", *defines, source, "-o", target], check=True, timeout=30)
    assert target.read_bytes() == expected


def _program(*, dpmi=False):
    # Two distinct procedure starts for live code discovery. Read the input
    # byte through ESI, add three, jump to +64 and store through EDI, then spin.
    first = bytes.fromhex("55 89e5 be 00000000 8a06 0403 5d eb31")
    second = bytes.fromhex("55 89e5 bf 00000000 8807 5d ebfe")
    return _image(first, second, dpmi=dpmi)


def _image(first, second, *, dpmi=False):
    """The stub relocates the two pointer operands at +4 and +68."""
    assert len(first) <= 64 and len(second) <= 64
    code = first.ljust(64, b"\x90") + second.ljust(64, b"\x90")
    fixups = b"".join(struct.pack("<BBhBH", 7, 0, offset, 2, i) for i, offset in enumerate((4, 68)))
    image = bytearray(le_file(code=code, data=b"\x10" + bytes(63), fixups=[fixups, b""],
                              object_sizes=(128, 64)))
    # The loader expects the two pages at these offsets in the MZ file.
    assert struct.unpack_from("<I", image, 0x80 + 0x80)[0] == 416
    assert len(image) == 416 + 4096 + 64
    struct.pack_into("<H", image, 20, len(image) - 64)  # IP after the pages
    image.extend(DPMI_STUB if dpmi else STUB)
    struct.pack_into("<HH", image, 2, len(image) % 512, (len(image) + 511) // 512)
    # Reserve a separate DOS stack until the switch to the LE stack.
    struct.pack_into("<4H", image, 10, 0x200, 0xffff, 0, 0x2000)
    return bytes(image)


@pytest.mark.parametrize("native", [False, True], ids=["stock", "fork"])
@pytest.mark.parametrize("deterministic", [False, True])
def test_synthetic_le_entry(tmp_path, deterministic, native):
    _entry(tmp_path, deterministic, native, dpmi=False)


@pytest.mark.parametrize("native", [False, True], ids=["stock", "fork"])
@pytest.mark.parametrize("deterministic", [False, True])
def test_synthetic_le_entry_dpmi(tmp_path, deterministic, native):
    _entry(tmp_path, deterministic, native, dpmi=True)


def _entry_selector(result, dpmi):
    registers = result["registers"]
    assert registers["cpu_mode"] == "protected"
    assert int(registers["general"]["esp"], 16) == DATA + 64
    selector = int(registers["segments"]["cs"], 16)
    if dpmi:
        # The host allocates the code descriptor in the client's LDT.
        assert registers["system"]["cpl"] == 3 and selector & 7 == 7
    else:
        assert registers["system"]["cpl"] == 0 and selector == 8
    return selector


def _entry(tmp_path, deterministic, native, *, dpmi):
    variable = "FDISBULL_NATIVE_RUST_DOS_BIN" if native else "RUST_DOS_BIN"
    executable = os.environ.get(variable)
    if not executable:
        pytest.skip(f"requires {variable}")
    options = {"native_extensions": True} if native else {}
    game = tmp_path / "game"
    game.mkdir()
    path = game / "ADD.EXE"
    original = _program(dpmi=dpmi)
    path.write_bytes(original)
    with Project.create(tmp_path / "add.fdb", path, image="le") as project:
        project.analyze()
        with project.debugger(executable, game, backend="rust-dos",
                              real_mode=not dpmi, deterministic=deterministic, **options) as debug:
            stub = debug.registers()
            # Paragraph addressing can normalize V86 to real in cpu_mode.
            assert stub["native_cpu_mode"] == ("v86" if dpmi else "real")
            if not dpmi:
                assert stub["cpu_mode"] == "real"
            assert stub["project_address"] is None
            result = debug.le_entry(guest_ms=250, slice_ms=50)
            assert result["outcome"] == "le_entry"
            assert not debug.probe.breakpoints()["breakpoints"]
            assert not debug.probe.watchpoints()["watchpoints"]
            placement = result["placement"]
            assert [o["project_address"] for o in placement["objects"]] == ["0x10000", "0x20000"]
            assert placement["entry"] == dict(project_address="0x10000", runtime_address=hex(CODE))
            assert int(result["registers"]["eip"], 16) == CODE
            _entry_selector(result, dpmi)
            assert result["registers"]["project_address"] == "0x10000"
            assert [o["runtime_address"] for o in placement["objects"]] == [hex(CODE), hex(DATA)]
            assert placement["evidence"]["fixups_checked"] == 2
            assert placement["evidence"]["fixups_different"] == placement["evidence"]["code_bytes_different"] == 0
            assert debug.memory(0x10004, length=4)["hex"] == DATA.to_bytes(4, "little").hex()
            assert debug.memory(0x20000, length=2)["hex"] == "1000"
            saved = debug.save_state("placed.sav")
            with pytest.raises(ValueError, match="edit refused"):
                debug.write_memory(0x20000, "20", expected_hex="11")
            debug.write_memory(0x20000, "20", expected_hex="10")
            point = debug.breakpoint(0x10043)
            assert point["project_address"] == "0x10043"
            assert point["bytes_verified"] and point["runtime_bytes"] == "bf01002400"
            stop = debug.run(guest_ms=100, timeout_ms=10000)
            assert stop["outcome"] == "breakpoint"
            assert stop["stop_reason"]["project_address"] == "0x10043"
            debug.delete_breakpoint(point["breakpoint_id"])
            watch = debug.watchpoint(0x20001)
            assert watch["project_address"] == "0x20001"
            hit = debug.run(guest_ms=100, timeout_ms=10000)
            assert hit["outcome"] == "watchpoint"
            assert hit["stop_reason"]["project_address"] == "0x20001"
            assert debug.memory(0x20000, length=2)["hex"] == "2023"
            debug.delete_watchpoint(watch["watchpoint_id"])
            # A DOS-entry restore must invalidate observations of the loaded image.
            debug.load_state(result["checkpoint"])
            assert debug.registers()["project_address"] is None
            assert debug.project_address(dict(space="linear", offset=DATA)) is None
            with pytest.raises(ValueError, match="placement"):
                debug.memory(0x20000, length=1)
            debug.load_state(saved["artifact"])
            assert debug.le_map()["entry"] == placement["entry"]
            assert debug.memory(0x20000, length=2)["hex"] == "1000"
            assert debug.registers()["project_address"] == "0x10000"
        assert path.read_bytes() == original
        events = project.debug_events(debug.run_id)["events"]
        close, = (event["evidence"] for event in events if event["operation"] == "close")
        assert close["process_reaped"] is True
