"""LE placement, static mapping and DOS command tails; no game bytes included."""
import hashlib
import os
import struct
from unittest.mock import Mock

import pytest

from fdisbull import rust_dos_le
from fdisbull.le import load_le
from fdisbull.project import Project
from fdisbull.rust_dos_launch import guest_directory, launch_arguments
from fdisbull.rust_dos_le import RustDOSLESession
from fdisbull.rust_dos_probe import RustDOSProbeError
from test_le_loader import le_file

RAM = 0x100000
CODE_BASE, DATA_BASE = 0x156000, 0x1A3000  # Deliberately not one shared delta.


def _source(layout=None):
    first = b"\x53\x51\x52\x56\x57\x55\x83\xec\x18\xb8" + bytes(4)
    first += b"\x89\xc5\x89\xe7\x89\xc6\x57\x8a\x06\x88\x07\x46\x47\x84\xc0\x75\xf6" + b"\x90" * 30 + b"\xc3"
    second = b"\x53\x51\x52\x56\x57\x55\x83\xec\x20\xba" + bytes(4)
    second += b"\x89\xd3\x89\xe6\x89\xd7\x56\x8a\x07\x88\x06\x47\x46\x84\xc0\x75\xf6" + b"\x40" * 30 + b"\xc3"
    third = b"\xb9" + bytes(4) + b"\xc3"
    code = first.ljust(256, b"\xcc") + second.ljust(256, b"\xcc") + third
    fixups = (struct.pack("<BBhBH", 7, 0, 10, 2, 2) + struct.pack("<BBhBH", 7, 0, 266, 2, 4)
              + struct.pack("<BBhBI", 7, 0x10, 513, 2, 0xFFFFF000))
    if layout == "sparse":
        return le_file(code=code.ljust(8192, b"\0") + b"\x90" * 4096,
                       fixups=[fixups, b"", b"", b""], page_flags=[0, 3, 0, 0])
    if layout == "two-code":
        other = code.replace(b"\x89\xc5", b"\x89\xc3").replace(b"\x89\xd3", b"\x89\xd1")
        return le_file(code=code, data=other, fixups=[fixups, fixups], object_flags=(0x2045, 0x2047))
    if layout == "separate":
        fixups = (struct.pack("<BBhBH", 7, 0, 100, 2, 2) + struct.pack("<BBhBH", 7, 0, 366, 2, 4)
                  + struct.pack("<BBhBI", 7, 0x10, 513, 2, 0xFFFFF000))
    return le_file(code=code, fixups=[fixups, b""], object_sizes=(len(code) + 16, 64))


def _loaded(source, code=CODE_BASE, data=DATA_BASE, ram=None):
    ram = bytearray(0x100000) if ram is None else ram
    image = load_le(source)
    for index, base in enumerate((code, data), 1):
        body = bytearray(image.regions[index - 1].data)
        for fixup in image.metadata["le"]["fixups"]:
            if fixup["source_object"] == index:
                value = (data + fixup["target_offset"]) & 0xFFFFFFFF
                body[fixup["source_offset"]:fixup["source_offset"] + 4] = value.to_bytes(4, "little")
        if base - RAM + len(body) <= len(ram):
            ram[base - RAM:base - RAM + len(body)] = body
    return ram


@pytest.fixture(name="guest")
def guest_fixture(tmp_path, monkeypatch, request):
    path = tmp_path / "GAME.EXE"
    path.write_bytes(_source(getattr(request, "param", None)))
    with Project.create(tmp_path / "le.fdb", path, image="le") as project:
        project.analyze()
        session = RustDOSLESession.__new__(RustDOSLESession)
        session.closed, session.run_id = False, "le"
        session.project, session.version = project, project.version()
        session.game_dir, session.guest_directory = tmp_path, ()
        session._le_mapping = session._le_stub = None
        session._event, session.probe = Mock(), Mock()
        session.ram = _loaded(path.read_bytes())
        session.context = dict(cpu_mode="protected", paging_enabled=False, a20_enabled=True, ram_bytes=2 << 20)
        session._raw_status = Mock(return_value=dict(paused=True, cpu_mode="protected"))
        session._require_native_execution = Mock()
        session._remember_rust_control = Mock()
        monkeypatch.setattr(rust_dos_le, "ram_stop", lambda s, status: dict(
            state_seq=7, stop_seq=3, program="GAME.EXE", address_context=s.context))
        monkeypatch.setattr(rust_dos_le, "read_ram", lambda s, at, size, space, **_: bytes(
            s.ram[at - RAM:at - RAM + size]))
        yield session


def test_biased_wide_offset_wraps_but_other_escapes_are_rejected():
    image = load_le(_source())
    fixup = image.metadata["le"]["fixups"][2]
    assert fixup["relocated_value"] == 0x1F000 and fixup["target_outside_object"] is True
    assert len(image.metadata["le"]["warnings"]) == 1
    for flags, form, offset in ((0x10, "I", 0x1000), (0, "H", 0xFFFF)):
        with pytest.raises(ValueError, match="target offset exceeds"):
            load_le(le_file(fixups=[struct.pack("<BBhB" + form, 7, flags, 1, 2, offset), b""]))


def test_each_object_is_placed_from_its_own_fixups(guest):
    result = guest.le_map()
    assert [o["runtime_address"] for o in result["objects"]] == [hex(CODE_BASE), hex(DATA_BASE)]
    assert result["evidence"]["fixups_checked"] == 3 and result["evidence"]["fixups_different"] == 0
    assert result["evidence"]["code_bytes_different"] == 0
    assert guest._address_string(0x20002) == (f"lin:0x{DATA_BASE + 2:08X}", 0x20002)
    assert guest._address_string("0x10100") == (f"lin:0x{CODE_BASE + 0x100:08X}", 0x10100)
    assert guest.project_address(dict(space="linear", offset=hex(DATA_BASE + 3))) == "0x20003"
    assert guest.project_address(dict(space="linear", offset="0x10100")) is None


@pytest.mark.parametrize("guest", ["separate"], indirect=True)
def test_moved_data_with_identical_code_windows_refuses_stale_edits_and_labels(guest, monkeypatch):
    write = Mock()
    monkeypatch.setattr(rust_dos_le, "write_ram", write)
    guest.le_map()
    guest.ram[DATA_BASE - RAM:DATA_BASE - RAM + 4] = b"next"
    assert guest.project_address(dict(space="linear", offset=DATA_BASE)) == "0x20000"
    read = Mock(wraps=rust_dos_le.read_ram)
    monkeypatch.setattr(rust_dos_le, "read_ram", read)
    before = guest.memory(0x20000, length=4)
    assert before["hex"] == b"next".hex() and before["project_address"] == "0x20000"
    assert read.call_args.kwargs["stop"] is read.call_args_list[0].kwargs["stop"]
    _loaded(guest._stub()[0], data=0x1C0000, ram=guest.ram)
    with pytest.raises(ValueError, match="map it again"):
        guest.memory(0x20000, length=4)
    with pytest.raises(ValueError, match="map it again"):
        guest.write_memory(0x20000, "00", expected_hex="6e")
    write.assert_not_called()
    result = dict(stop_reason=dict(breakpoint_id=f"wp:{DATA_BASE:X}"))
    guest._describe_run_stop(result)
    assert result["stop_reason"]["project_address"] is None
    assert guest.project_address(dict(space="linear", offset=DATA_BASE)) is None
    assert guest.le_map()["objects"][1]["runtime_address"] == "0x1c0000"


def test_dangling_target_past_installed_ram_is_not_placed(guest):
    guest.ram = _loaded(guest._stub()[0], data=0x200000 - 32)
    assert guest.le_map(required=False) is None


@pytest.mark.parametrize("guest", ["sparse"], indirect=True)
def test_sparse_image_compares_last_file_page_and_skips_zero_fill(guest):
    start = CODE_BASE - RAM
    guest.ram[start + 4096:start + 8192] = b"X" * 4096
    evidence = guest.le_map()["evidence"]
    assert evidence["code_bytes_checked"] == 8192 and evidence["code_bytes_different"] == 0
    guest.ram[start + 8192:start + 12288] = b"Y" * 4096
    assert guest.le_map(required=False) is None


@pytest.mark.parametrize("guest", ["two-code"], indirect=True)
def test_compatible_executable_evidence_needs_the_entry_object(guest):
    result = guest.le_map()
    assert result["evidence"]["fixups_checked"] == 6
    guest.ram[CODE_BASE - RAM:CODE_BASE - RAM + 512] = bytes(512)
    assert guest.le_map(required=False) is None
    assert guest._le_mapping is None


def test_checkpoint_restore_requires_fresh_mapping_even_with_same_windows(guest):
    guest.le_map()
    guest.metadata = dict(backend="rust-dos", source_sha256="source", version_sha256="version",
                          emulator_sha256="emulator", runtime_profile="test", target="GAME.EXE",
                          game_dir=str(guest.game_dir))
    media = dict(drive="C", files_recorded=1)
    guest.probe.load_state.return_value = dict(header=dict(media=[dict(media, folder=str(guest.game_dir))]))
    guest.probe.status.return_value = dict(cpu_mode="v86")
    guest._restore_native_checkpoint(dict(
        version=guest.version["id"], data=b"state", sha256=hashlib.sha256(b"state").hexdigest(),
        metadata=dict(guest.metadata, format="rust-dos-native", check_files=True, mounted_files=media)))
    with pytest.raises(ValueError, match="no observed placement"):
        guest._placed()


@pytest.fixture
def entry_guest(guest):
    guest.initial_stop = dict(stop_seq=3)
    guest._raw_status.return_value.update(stop_seq=3, state_seq=7, quiescent=True, input_queue=0,
                                          trace=dict(enabled=False, active=False))
    guest.probe.breakpoints.return_value = dict(
        state_seq=7, breakpoints=[], program_exit=True, program_start=False, mode_switch=False,
        exceptions=[], once=[])
    guest.probe.watchpoints.return_value = dict(state_seq=7, watchpoints=[])
    guest.probe._json_request.return_value = dict(state_seq=7, overrides=[], calls=[], waiting=[])
    guest.save_state = Mock(return_value=dict(artifact=1))
    guest.load_state = Mock()
    guest.run = Mock(side_effect=[dict(outcome="guest_time"), dict(outcome="breakpoint")])
    guest.close = Mock()
    return guest


@pytest.mark.parametrize("busy", ["owned", "external", "lease", "pending", "history"])
def test_entry_refuses_to_discard_prior_controls_before_discovery(entry_guest, busy):
    guest = entry_guest
    if busy == "owned":
        guest._experiment_breakpoints = {"12345": dict(access="x", length=1)}
        guest.probe.breakpoints.return_value["breakpoints"] = ["12345"]
    elif busy == "external":
        guest.probe.watchpoints.return_value["watchpoints"] = [dict(addr="12345", len=1)]
    elif busy == "lease":
        guest._keyboard_leases = {"held": "A"}
    elif busy == "pending":
        guest._raw_status.return_value["input_queue"] = 1
    else:
        guest._frame_timeline = dict(valid=True)
    with pytest.raises(ValueError, match="le_entry|Untracked"):
        guest.le_entry()
    for operation in (guest.save_state, guest.load_state, guest.run, guest.probe.add_breakpoint, guest.close):
        operation.assert_not_called()


@pytest.mark.parametrize("failure", ["missing acknowledgement", "delete failed", "still present"])
def test_entry_closes_when_scratch_point_ownership_is_uncertain(entry_guest, failure):
    guest = entry_guest
    key = f"{CODE_BASE:X}"

    def arm(query):
        guest.probe.breakpoints.return_value["breakpoints"] = [key]
        return {} if failure == "missing acknowledgement" else dict(breakpoints=[key])

    guest.probe.add_breakpoint.side_effect = arm
    guest.probe.remove_breakpoint.return_value = {"ok": True}
    if failure == "delete failed":
        guest.probe.remove_breakpoint.side_effect = RustDOSProbeError("delete failed")
    with pytest.raises(ValueError, match="no breakpoints|delete failed|Untracked"):
        guest.le_entry()
    guest.close.assert_called_once_with()
    if failure == "missing acknowledgement":
        guest.probe.remove_breakpoint.assert_not_called()
    else:
        guest.probe.remove_breakpoint.assert_called_once_with(key)


def test_instruction_refuses_unplaced_relocation_target(guest):
    guest.le_map()
    del guest._le_mapping["bases"][2]
    with pytest.raises(ValueError, match="target object 2 has no observed placement"):
        guest.breakpoint(0x10009)
    guest.probe.add_breakpoint.assert_not_called()


def test_breakpoint_compares_relocated_code(guest):
    guest.le_map()
    at = CODE_BASE + 9
    guest.probe.add_breakpoint.return_value = {"breakpoints": [f"{at:05X}"]}
    result = guest.breakpoint(0x10009)  # mov eax, relocated pointer
    assert result["bytes_verified"] and result["project_address"] == "0x10009"
    assert result["runtime_bytes"] == (b"\xb8" + (DATA_BASE + 2).to_bytes(4, "little")).hex()
    # A changed operand outside the placement witnesses is still caught here.
    guest.project.analyze(start=0x10200)
    guest.ram[CODE_BASE - RAM + 0x201] ^= 1
    with pytest.raises(RustDOSProbeError, match="bytes differ"):
        guest.breakpoint(0x10200)


def test_refuse_unknown_ambiguous_partial_or_moved_modules(guest):
    with pytest.raises(ValueError, match="no observed placement"):
        guest._address_string(0x10000)
    clean = bytes(guest.ram)
    _loaded(guest._stub()[0], 0x180000, 0x1C0000, guest.ram)
    with pytest.raises(ValueError, match="more than one"):
        guest.le_map()
    guest.ram = bytearray(clean)
    guest.ram[CODE_BASE - RAM + 10] ^= 1  # One pointer not yet relocated.
    assert guest.le_map(required=False) is None
    guest.ram = bytearray(clean)
    guest.le_map()
    guest.ram = bytearray(len(clean))  # As after restoring an earlier state.
    with pytest.raises(ValueError, match="map it again"):
        guest._address_string(0x10000)
    assert guest.project_address(dict(space="linear", offset=hex(CODE_BASE))) is None
    guest.context["paging_enabled"] = True
    with pytest.raises(ValueError, match="paging off"):
        guest.le_map()


def test_stub_addresses_and_dos_only_operations_are_not_applied(guest):
    guest.le_map()
    # The stub is loaded for project segment 1000, numerically LE object 1.
    assert guest._launch_document()["image_base"] == 0x10000
    assert guest._project_dos_address(dict(space="linear", offset="0x10000")) is None
    for call in (guest.layers, lambda: guest.write_registers({}), guest.rewind_start,
                 lambda: guest._translate_static(0x10000, None, 1)):
        with pytest.raises(ValueError, match="paragraph mapping"):
            call()
    with pytest.raises(ValueError, match="flat addresses"):
        guest.memory("1000:0000", length=1)
    with pytest.raises(ValueError, match="outside the LE objects"):
        guest.memory(0x20000 + 60, length=8)


def test_command_tail_and_directory_validation():
    assert launch_arguments(["-cC:/game/", "-l0"]) == ("-cC:/game/", "-l0")
    assert launch_arguments(None) == () == guest_directory(None)
    assert guest_directory("GAME") == ("GAME",) and guest_directory("A/B.C") == ("A", "B.C")
    for bad in ("-x", ["a b"], [""], ["a>b"], ["%PATH%"], ["x\n"], ["x" * 126], [3]):
        with pytest.raises(ValueError):
            launch_arguments(bad)
    for bad in ("", "..", "A/../B", "TOOLONGNAME", 3):
        with pytest.raises(ValueError):
            guest_directory(bad)


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
@pytest.mark.parametrize("deterministic", [False, True])
def test_native_program_receives_its_tail_and_directory(tmp_path, deterministic):
    # AH=47h current directory to 0200h, AX=4C2Ah.
    program = bytes.fromhex("b447 b200 be0002 cd21 b82a4c cd21")
    (tmp_path / "game" / "SUB").mkdir(parents=True)
    path = tmp_path / "game" / "SUB" / "TAIL.COM"
    path.write_bytes(program)
    options = dict(backend="rust-dos", deterministic=deterministic, guest_dir="SUB", arguments=["-dC:/x/", "-l0"])
    with Project.create(tmp_path / "tail.fdb", path, image="com") as project:
        project.analyze()
        with project.debugger(os.environ["RUST_DOS_BIN"], tmp_path / "game", **options) as debug:
            load = debug.runtime_load * 16
            tail = bytes.fromhex(debug.memory(dict(space="linear", offset=load + 0x80), length=16)["hex"])
            assert tail[0] == 12 and tail[1:14] == b" -dC:/x/ -l0\r"
            saved = debug.save_state("entry.sav")
            debug.breakpoint("1000:0109")
            assert debug.run(guest_ms=500, timeout_ms=10000)["outcome"] == "breakpoint"
            name = debug.memory(dict(space="linear", offset=load + 0x200), length=4)["hex"]
            assert bytes.fromhex(name) == b"SUB\0"
            debug.metadata["arguments"] = ["-other"]
            with pytest.raises(ValueError, match="identity mismatch: arguments"):
                debug.load_state(saved["artifact"])


@pytest.mark.skipif(not all(os.environ.get(k) for k in ("RUST_DOS_BIN", "FDISBULL_LE_GAME_DIR", "FDISBULL_LE_PROGRAM")),
                    reason="requires Rust-DOS and a user-supplied DOS/4GW program directory")
def test_native_user_supplied_le_program_stops_at_its_entry(tmp_path):
    from pathlib import Path
    game, program = Path(os.environ["FDISBULL_LE_GAME_DIR"]), Path(os.environ["FDISBULL_LE_PROGRAM"])
    with Project.create(tmp_path / "le.fdb", game / program, image="le") as project:
        entry = project._document(1)["le"]["declared_entrypoint"]
        project.analyze(start=entry, max_instructions=20)
        directory = None if program.parent == Path(".") else program.parent.as_posix()
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos",
                              deterministic=True, guest_dir=directory) as debug:
            result = debug.le_entry()
            assert result["placement"]["evidence"]["fixups_different"] == 0
            assert debug.registers()["project_address"] == hex(entry)
            assert debug.breakpoint(entry)["bytes_verified"] is True
