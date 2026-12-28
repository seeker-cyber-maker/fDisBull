"""Paired large MZ process acceptance against caller-selected native owners."""
import hashlib
import os
import struct

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import digest, large_mz_exit
from test_qemu_dos_process_native import assert_completion, number, process_record
from test_qemu_dosbox_parity_native import (
    _ip, _launch_qemu, _memory_bytes, _owned_process, _word, parity_inputs,
)


@pytest.fixture(scope="module")
def require_mz_pair(request):
    if os.environ.get("FDISBULL_REQUIRE_QEMU_MZ_PAIRED") != "1":
        pytest.skip("Set FDISBULL_REQUIRE_QEMU_MZ_PAIRED=1 for the large MZ pair")
    assert os.environ.get("FDISBULL_REQUIRE_QEMU_DOS_OS") == "1"
    assert not getattr(request.config.option, "numprocesses", None)


def _source():
    raw, _ = large_mz_exit()
    source = bytearray(raw)
    # Relocate the store's DS into the second 64 KiB. Ask DOS for the
    # current PSP (AH=62h, BX result) after clearing BX to exclude a stale value.
    struct.pack_into("<H", source, 64 + 0x22, 0x1007)
    source[64 + 0x2c:64 + 0x37] = bytes.fromhex("31db b462 cd21 b82a4c cd21")
    # Third fixup spans module offsets FFFFh and 10000h. Its segment
    # addend also forces a 16-bit wrap at conventional DOS load addresses.
    struct.pack_into("<H", source, 6, 3)
    struct.pack_into("<HH", source, 0x24, 15, 0xfff)
    struct.pack_into("<H", source, 64 + 0xffff, 0xffff)
    return bytes(source)


_OVERLAY = b"FD-MZ-APPENDED-DATA"


def _extent_source(layout):
    # DOS interprets last-page count zero as a complete 512-byte page.
    # The other layout ends within both the final paragraph and sector.
    size = {"full-page": 0x13fc0, "odd-tail": 0x13ff3}[layout]
    source = bytearray(_source()[:64 + size])
    struct.pack_into("<HHH", source, 2, len(source) % 512, (len(source) + 511) // 512, 4)
    # Both records designate the same word across the 64 KiB boundary.
    # Neither a set of destinations nor a single relocated read suffices.
    source[0x28:0x2c] = source[0x24:0x28]
    return bytes(source) + _OVERLAY


def _extent(source):
    magic, last, pages, count, paragraphs = struct.unpack_from("<5H", source)
    assert magic == 0x5a4d and last < 512 and paragraphs == 4
    declared = (pages - 1) * 512 + (last or 512)
    size = declared - paragraphs * 16
    if count == 3:
        assert size == 0x14000 and len(source) == declared
    else:
        assert count == 4 and size in (0x13fc0, 0x13ff3) and source[declared:] == _OVERLAY
    return size, count


def _check_static_extent(project, source):
    length, count = _extent(source)
    metadata = project.meta["loader_metadata"]
    dos = metadata["dos"]
    assert dos["declared_file_size"] == dos["overlay_offset"] == length + 64
    assert dos["overlay_size"] == len(source) - length - 64 and dos["module_size"] == length
    assert len(dos["relocations"]) == count
    start = project.regions(1)[0].start
    assert metadata["file_mappings"] == [dict(virtual_address=start, file_offset=64, file_size=length)]
    assert metadata["source_sha256"] == hashlib.sha256(source).hexdigest()
    return start


def _check_module(source, load, actual, *, stored=False):
    # Decode the disk header directly, independently of project metadata and
    # the fixture builder. Undo every fixup, including repeated destinations.
    size, count = _extent(source)
    table, = struct.unpack_from("<H", source, 0x18)
    positions = [seg * 16 + off for off, seg in struct.iter_unpack(
        "<HH", source[table:table + count * 4])]
    assert positions == [0x22, 4] + [0xffff] * (count - 2)
    expected = bytearray(source[64:64 + size])
    assert len(actual) == len(expected) == size
    assert expected[0x10070:0x10072] != b"\xef\xbe"
    if stored:
        expected[0x10070:0x10072] = b"\xef\xbe"
    normalized = bytearray(actual)
    for offset in reversed(positions):
        word, = struct.unpack_from("<H", normalized, offset)
        struct.pack_into("<H", normalized, offset, (word - load) & 0xffff)
    assert normalized == expected
    return hashlib.sha256(normalized).hexdigest()


def _observe(directory, runtime, source, *, qemu, record_property):
    directory.mkdir()
    path = directory / "LARGE.EXE"
    path.write_bytes(source)
    with Project.create(directory / "large.fdb", path) as project:
        static_base = _check_static_extent(project, source)
        project.analyze(max_instructions=64)
        session = (_launch_qemu(project, runtime, directory) if qemu else
                   project.debugger(str(runtime["dosbox"]), directory, backend="dosbox"))
        with session as debug:
            owner = _owned_process(debug, qemu=qemu)
            regs = debug.registers()
            psp = _word(regs, "ds")
            assert psp == _word(regs, "es") and psp > 1
            ss, sp, _, ip, cs = struct.unpack_from("<5H", source, 14)
            load = _word(regs, "cs") - cs
            base = load * 16
            assert _ip(regs) == ip == 0 and load == psp + 16
            assert _word(regs, "ss") == load + ss
            assert _word(regs, "sp", "esp", "rsp") == sp
            assert _memory_bytes(debug, psp * 16, 2, qemu=qemu) == b"\xcd\x20"
            mcb = _memory_bytes(debug, (psp - 1) * 16, 5, qemu=qemu)
            kind, child, size = struct.unpack("<cHH", mcb)
            assert kind in (b"M", b"Z") and child == psp
            length, _ = _extent(source)
            stack = (load + ss) * 16 + sp
            assert base + length <= stack - 2 < stack <= (psp + size) * 16

            def module():
                return b"".join(_memory_bytes(debug, base + offset, min(0x4000, length - offset), qemu=qemu)
                                for offset in range(0, length, 0x4000))

            loaded = module()
            before = _check_module(source, load, loaded)
            if qemu:
                info = process_record(debug)
                assert number(info["psp_segment"]) == psp
                mapping = info["source_mapping"]
                assert number(mapping["runtime_base"]) == base
                assert number(mapping["module_size"]) == length and number(mapping["stack_linear"]) == stack
                assert mapping["entry_linear"] == (load + cs) * 16 + ip
                assert mapping["live"] and mapping["file_offset"] == 64
                assert mapping["live_ranges"] == [dict(runtime_address=base, project_address=static_base,
                                                       length=length)]
                assert info["allocation"] == dict(mcb_segment=psp - 1, segment=psp, owner_psp=psp,
                                                  paragraphs=size, start=psp * 16, end=(psp + size) * 16,
                                                  terminal=kind == b"Z")
                record_property("qemu_entry", hex(mapping["entry_linear"]))
                record_property("qemu_live_bytes", mapping["live_ranges"][0]["length"])
                assert mapping["loader_writes"] == []
                assert mapping["relocated_module_sha256"] == hashlib.sha256(loaded).hexdigest()
            prefix = "qemu" if qemu else "dosbox"
            record_property(prefix + "_psp", hex(psp))
            record_property(prefix + "_load", hex(load))
            record_property(prefix + "_loaded_sha256", hashlib.sha256(loaded).hexdigest())
            point = debug.breakpoint((base if qemu else debug.static_base) + 0x32)
            options = {} if qemu else {"fast_forward": True}
            stop = debug.run(timeout_ms=5000, **options)
            assert stop["outcome"] == "breakpoint", stop
            regs = debug.registers()
            assert _word(regs, "cs") == load + cs and _ip(regs) == 0x12
            assert _word(regs, "bx", "ebx", "rbx") == psp
            assert _word(regs, "ds") == load + 0x1007
            debug.delete_breakpoint(point["breakpoint_id"])
            after = _check_module(source, load, module(), stored=True)
            result = debug.run(timeout_ms=5000, **options)
            assert result["outcome"] == "guest_exit", result
            if qemu:
                finished = assert_completion(debug, result, exit_code=42)
                assert number(finished["psp_segment"]) == psp
                code = finished["termination"]["code"]
            else:
                guest = result["session"]["stop_reason"]["guest_exit"]
                assert int(guest["psp"], 16) == psp and not guest["resident"]
                code = guest["requested_exit_code"]
            assert code == 42
            record_property(prefix + "_exit", code)
            record_property(prefix + "_before_sha256", before)
            record_property(prefix + "_after_sha256", after)
            record_property(prefix + "_allocation_end", hex((psp + size) * 16))
            record_property(prefix + "_stack", hex(stack))
        assert owner.poll() == 0
    assert path.read_bytes() == source
    return before, after, code


def test_paired_large_mz_process(require_mz_pair, tmp_path, parity_inputs, record_property):
    _compare(tmp_path, parity_inputs, _source(), record_property)


@pytest.mark.parametrize("layout", ["full-page", "odd-tail"])
def test_paired_mz_file_extent_and_duplicate_fixup(require_mz_pair, tmp_path, parity_inputs, record_property, layout):
    _compare(tmp_path, parity_inputs, _extent_source(layout), record_property)


def _compare(tmp_path, parity_inputs, source, record_property):
    length, fixups = _extent(source)
    record_property("source_sha256", hashlib.sha256(source).hexdigest())
    record_property("module_length", length)
    record_property("overlay_length", len(source) - (64 + length))
    record_property("fixups", fixups)
    reference = _observe(tmp_path / "dosbox", parity_inputs, source, qemu=False,
                         record_property=record_property)
    candidate = _observe(tmp_path / "qemu", parity_inputs, source, qemu=True,
                         record_property=record_property)
    assert candidate == reference
    assert digest(parity_inputs["boot_image"]) == parity_inputs["boot_sha256"]


@pytest.mark.parametrize("layout", ["full-page", "odd-tail"])
def test_extent_oracle_requires_both_fixups_and_excludes_the_overlay(tmp_path, layout):
    source = _extent_source(layout)
    path = tmp_path / "EXTENT.EXE"
    path.write_bytes(source)
    size = 0x13fc0 if layout == "full-page" else 0x13ff3
    assert struct.unpack_from("<H", source, 2)[0] == (0 if layout == "full-page" else 51)
    assert source[64 + size:] == _OVERLAY
    with Project.create(tmp_path / "extent.fdb", path) as project:
        _check_static_extent(project, source)
        image = project.regions(1)[0]
        load = image.start // 16
        loaded = image.data[:size]
    assert loaded[0xffff:0x10001] == ((load * 2 - 1) & 0xffff).to_bytes(2, "little")
    assert _check_module(source, load, loaded) == hashlib.sha256(source[64:64 + size]).hexdigest()
    once = bytearray(loaded)
    struct.pack_into("<H", once, 0xffff, (load - 1) & 0xffff)
    for wrong in (once, loaded[:-1], loaded + _OVERLAY):
        with pytest.raises(AssertionError):
            _check_module(source, load, wrong)
    assert path.read_bytes() == source


def test_large_mz_oracle_rejects_partial_fixups_and_spurious_writes(tmp_path):
    source = _source()
    path = tmp_path / "LARGE.EXE"
    path.write_bytes(source)
    with Project.create(tmp_path / "static.fdb", path) as project:
        _check_static_extent(project, source)
        project.analyze(max_instructions=64)
        image = project.regions(1)[0]
        row, = project.disassembly(address=image.start + 0x32, version=1, lines=1)["instructions"]
        assert int(row["address"], 16) == image.start + 0x32 and row["bytes"] == "b82a4c"
        load = image.start // 16
        loaded = image.data[:0x14000]
    assert path.read_bytes() == source
    assert loaded[0xffff:0x10001] == (load - 1).to_bytes(2, "little")
    assert _check_module(source, load, loaded) == hashlib.sha256(source[64:]).hexdigest()
    for offset in (4, 0x22, 0xffff, 0x10000, 0x10070, 0x13fff):
        damaged = bytearray(loaded)
        damaged[offset] ^= 1
        with pytest.raises(AssertionError):
            _check_module(source, load, damaged)
    with pytest.raises(AssertionError):
        _check_module(source, load, loaded, stored=True)
    changed = bytearray(loaded)
    changed[0x10070:0x10072] = b"\xef\xbe"
    _check_module(source, load, changed, stored=True)
