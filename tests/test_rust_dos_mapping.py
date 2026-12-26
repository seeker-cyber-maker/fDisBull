"""Static DOS mapping against analyzed COM and relocated MZ projects."""

import base64
import os
import struct
from unittest.mock import Mock

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_backend import RustDOSSession
from fdisbull.rust_dos_probe import RustDOSProbeError


def _project(directory, mz):
    path = directory / ("LOOP.EXE" if mz else "LOOP.COM")
    if mz:
        # CS=1, IP=0. MOV AX,0000 has a DOS relocation at 0001:0001.
        module = bytes(16) + b"\xb8\x00\x00\xeb\xfe" + bytes(43)
        header = struct.pack("<16H", 0x5A4D, 32 + len(module), 1, 1, 2, 0,
                             0xFFFF, 0, 64, 0, 0, 1, 28, 0, 1, 1)
        path.write_bytes(header + module)
        return Project.create(directory / "test.fdb", path, load_segment=0x1000)
    path.write_bytes(b"\x90\xeb\xfd")
    return Project.create(directory / "test.fdb", path, image="com", load_segment=0x1000)


@pytest.fixture(name="mapped")
def mapped_fixture(tmp_path):
    with _project(tmp_path, False) as project:
        project.analyze()
        session = RustDOSSession.__new__(RustDOSSession)
        session.closed = False
        session.project = project
        session.version = project.version()
        session.run_id = "mapping"
        session._event = Mock()
        session.probe = Mock()
        session._entry_registers = {"cs": "0500", "ip": "0100"}
        session.probe.registers.return_value = dict(session._entry_registers)
        session.probe.status.return_value = {"cpu_mode": "real", "paused": True}
        session.probe.memory.return_value = {"base64": base64.b64encode(b"\x90").decode()}
        session.probe.add_breakpoint.return_value = {"breakpoints": ["05001", "05100"]}
        yield session


def test_static_and_runtime_address_identity(mapped):
    assert mapped.registers()["project_address"] == "0x10100"
    for address in ("1000:0100", "0x10100", 0x10100):
        result = mapped.breakpoint(address)
        assert result["address"] == "0500:0100"
        assert result["breakpoint_id"] == "05100"
        assert result["bytes_verified"] and result["runtime_bytes"] == "90"
        assert result["project_cs"] == "0x1000"
    mapped.probe.add_breakpoint.return_value = {"breakpoints": ["10100"]}
    for runtime in ({"space": "linear", "offset": "10100"},
                    {"space": "segmented", "segment": "1000", "offset": "0100"}):
        result = mapped.breakpoint(runtime)
        assert result["project_address"] is None
        assert not result["bytes_verified"]


def test_refuse_invalid_instruction_and_range(mapped):
    with pytest.raises(ValueError):
        mapped.breakpoint("1000:0102")  # middle of JMP
    with pytest.raises(ValueError, match="outside"):
        mapped.breakpoint("1000:0103")
    with pytest.raises(ValueError, match="outside"):
        mapped.watchpoint("1000:0102", length=2)
    mapped.probe.memory.return_value = {"base64": "zA=="}
    with pytest.raises(RustDOSProbeError, match="bytes differ"):
        mapped.breakpoint("1000:0100")
    mapped.probe.add_breakpoint.assert_not_called()
    mapped.probe.add_watchpoint.assert_not_called()


def test_no_projection_for_unqualified_entry_or_mode(mapped):
    mapped._entry_registers["ip"] = "0101"
    assert mapped.registers()["project_address"] is None
    with pytest.raises(ValueError, match="Runtime entry"):
        mapped.breakpoint("0x10100")
    mapped._entry_registers["ip"] = "0100"
    mapped.probe.status.return_value["cpu_mode"] = "protected"
    assert mapped.registers()["project_address"] is None
    with pytest.raises(ValueError, match="real mode"):
        mapped.breakpoint("0x10100")
    mapped.probe.add_breakpoint.assert_not_called()


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="set RUST_DOS_BIN")
@pytest.mark.parametrize("mz", [False, True], ids=["com", "mz"])
def test_real_project_breakpoint_and_relocation(tmp_path, mz):
    with _project(tmp_path, mz) as project:
        project.analyze()
        session = RustDOSSession(project, os.environ["RUST_DOS_BIN"], tmp_path, boot_timeout_ms=45000)
        try:
            regs = session.registers()
            project_pc = "0x10010" if mz else "0x10100"
            assert regs["project_address"] == project_pc
            expected = b"\xb8" + struct.pack("<H", int(regs["cs"], 16) - 1) if mz else b"\x90"
            for address in (project_pc, "1001:0000" if mz else "1000:0100"):
                result = session.breakpoint(address)
                assert result["address"] == f"{regs['cs']}:{regs['ip']}"
                assert result["runtime_bytes"] == expected.hex()
                assert result["bytes_verified"]
                session.delete_breakpoint(result)
                assert not session.probe.breakpoints()["breakpoints"]
        finally:
            session.close()


def test_watchpoint_identity_and_write_only_access(mapped):
    mapped.probe.add_watchpoint.return_value = {
        "watchpoints": [{"addr": "05001", "len": 1}, {"addr": "05100", "len": 2}]
    }
    result = mapped.breakpoint("1000:0100", access="w", length=2)
    assert result["breakpoint_id"] == "wp:05100"
    assert result["breakpoints"] == [result["watchpoints"][1]]
    mapped.delete_breakpoint(result["breakpoints"][0])
    mapped.probe.remove_watchpoint.assert_called_once_with("05100")
    for access in ("r", "rw"):
        with pytest.raises(ValueError, match="write-only"):
            mapped.watchpoint("1000:0100", access=access)


def test_running_guest_and_unconfirmed_breakpoint(mapped):
    mapped.probe.status.return_value["paused"] = False
    with pytest.raises(ValueError, match="paused"):
        mapped.breakpoint("1000:0100")
    mapped.probe.add_breakpoint.assert_not_called()
    mapped.probe.status.return_value["paused"] = True
    mapped.probe.add_breakpoint.return_value = {"breakpoints": ["05001"]}
    with pytest.raises(RustDOSProbeError, match="did not confirm"):
        mapped.breakpoint("1000:0100")


def test_v86_projection_requires_confirmed_paragraph_base(mapped):
    system = {"mode": "v86", "code32": False, "segments": {"cs": {"base": "5001", "limit": "FFFF"}}}
    mapped.probe.registers.return_value["system"] = system
    assert mapped.registers()["project_address"] is None
    system["segments"]["cs"]["base"] = "5000"
    regs = mapped.registers()
    assert regs["project_address"] == "0x10100"
    assert regs["native_cpu_mode"] == "v86"
    assert regs["cpu_mode"] == "real"
    system["code32"] = True
    assert mapped.registers()["project_address"] is None


@pytest.mark.parametrize("mode", ["real", "v86"])
@pytest.mark.parametrize("fault", ["stale", "stale_status", "mode", "pc", "wide_ip", "nonparagraph",
                                    "cs_selector", "cache_width", "code_width", "paging", "vm", "ended"])
def test_full_stop_requires_compatible_cpu_evidence_before_mapping(mapped, mode, fault):
    status = mapped.probe.status.return_value
    status.update(cpu_mode=mode, state_seq=9, stop_seq=7, cs_ip="0500:0100", program="LOOP.COM", icount=11)
    code = dict(base="00005000", selector="0500", limit="0000FFFF", attr="0093")
    raw = mapped.probe.registers.return_value
    raw.update(state_seq=9, stop_seq=7, cr0="00000011" if mode == "v86" else "00000010",
               eip="00000100", eflags="00020202" if mode == "v86" else "00000202",
               system=dict(mode=mode, code32=False, segments=dict(cs=code)))
    assert mapped.registers()["project_address"] == "0x10100"
    if fault == "stale":
        raw["stop_seq"] += 1
    elif fault == "stale_status":
        status["state_seq"] += 1
    elif fault == "mode":
        status["cpu_mode"] = "protected"
    elif fault == "pc":
        status["cs_ip"] = "0500:0123"
    elif fault == "wide_ip":
        raw["eip"] = "00010100"
    elif fault == "nonparagraph":
        code["base"] = "00005001"
    elif fault == "cs_selector":
        code["selector"] = "0000"
    elif fault == "cache_width":
        code["attr"] = "4093"
    elif fault == "code_width":
        raw["system"]["code32"] = True
    elif fault == "paging":
        raw["cr0"] = "80000011"
    elif fault == "vm":
        raw["eflags"] = "00000202" if mode == "v86" else "00020202"
    else:
        status["program"] = ""
    assert mapped.registers()["project_address"] is None
    with pytest.raises(ValueError, match="real mode"):
        mapped.breakpoint("1000:0100")
    mapped.probe.add_breakpoint.assert_not_called()
