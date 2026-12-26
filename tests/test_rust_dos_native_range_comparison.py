"""Compare default native data ranges to DOSBox-X on a tiny authored COM."""
import os

import pytest

from test_rust_dos_layers import machine


DOSBOX = os.environ.get("FDISBULL_DOSBOX")
NATIVE = os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN")
STOCK = os.environ.get("RUST_DOS_BIN")

CODE = bytes.fromhex(
    "b83412 ba0000 bb3e01 be0200 "  # AX=1234h, DX=0, BX+SI=0140h
    "a34001 "                      # 010C  unchanged word store
    "b90300 40 e2fd "               # 010F  three INC AX iterations
    "8b10 "                         # 0115  MOV DX,[BX+SI]
    "8900 "                         # 0117  MOV [BX+SI],AX
    "8b10 ebfe"                     # 0119  read new word, then loop
)
IMAGE = CODE.ljust(0x40, b"\0") + bytes.fromhex("3412")
# The expected PCs are the first instructions after the accesses.
EXPECTED = (
    ("w", 0x10f, 0x1234, 0, "3412", "3412"),
    ("r", 0x117, 0x1237, 0x1234, "3412", "3412"),
    ("w", 0x119, 0x1237, 0x1234, "3412", "3712"),
    ("r", 0x11b, 0x1237, 0x1237, "3712", "3712"),
)


def _snapshot(d):
    regs = d.registers()
    return (int(regs["instruction_pointer"], 16), int(regs["general"]["eax"], 16) & 0xffff,
            int(regs["general"]["edx"], 16) & 0xffff, d.memory("1000:0140", length=2)["hex"])


def _exercise(d, address, length, mode, backend):
    # The stock reference needs an explicit instruction view for unchanged writes.
    options = dict(view="instruction") if backend == "stock" else {}
    d.breakpoint(address, access=mode, length=length, **options)
    rows = []
    for direction, ip, ax, dx, old, new in EXPECTED:
        if direction not in mode:
            continue
        hit = d.run(timeout_ms=5000)
        assert hit["outcome"] == "breakpoint", (backend, address, mode, hit["outcome"], _snapshot(d))
        row = _snapshot(d)
        assert row == (ip, ax, dx, new)
        rows.append(row)
        if backend == "native":
            access = hit["stop_reason"]["data_access"]
            linear = int(d.registers()["segments"]["ds"], 16) * 16 + 0x140
            assert access["access"] == direction and access["linear"] == linear and access["length"] == 2
            assert (access["before_hex"], access["after_hex"]) == (old, new)
            assert access["changed"] is (old != new)
            assert access["hardware_bus_observed"] is False and access["native_fetch"] is True
            actual = access["native_data_access"]
            assert actual["access"] == direction and actual["linear"] == linear and actual["width"] == 2
            assert actual["value"] == int.from_bytes(bytes.fromhex(new), "little")
            assert type(actual["order"]) is int and actual["order"] == 0
    assert d.memory("1000:0100", length=len(CODE))["hex"] == CODE.hex()
    return rows


@pytest.mark.skipif(not DOSBOX, reason="requires FDISBULL_DOSBOX")
@pytest.mark.parametrize("address,length,mode", [
    ("1000:0140", 2, "w"),
    ("1000:0140", 2, "r"),
    ("1000:0140", 2, "rw"),
    ("1000:0141", 1, "rw"),  # Only the high byte of each word is watched.
    ("1000:013f", 2, "rw"),  # Each word starts on the last byte of the range.
])
@pytest.mark.parametrize("backend,real_mode", [("stock", False), ("native", False), ("native", True)])
def test_default_native_range_matches_dosbox(tmp_path, address, length, mode, backend, real_mode):
    binary = NATIVE if backend == "native" else STOCK
    if not binary:
        pytest.skip("requires FDISBULL_NATIVE_RUST_DOS_BIN" if backend == "native" else "requires RUST_DOS_BIN")
    with machine(tmp_path, IMAGE.hex()) as p:
        with p.debugger(DOSBOX, tmp_path / "game", backend="dosbox") as d:
            reference = _exercise(d, address, length, mode, "dosbox")
        with p.debugger(binary, tmp_path / "game", backend="rust-dos", deterministic=True,
                        native_extensions=backend == "native", real_mode=real_mode) as d:
            assert d.status()["cpu_mode"] == ("real" if real_mode else "v86")
            assert _exercise(d, address, length, mode, backend) == reference
    assert (tmp_path / "game" / "LOOP.COM").read_bytes() == IMAGE
