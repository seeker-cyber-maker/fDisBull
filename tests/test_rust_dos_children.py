"""Authored DOS EXEC pair for nested Rust-DOS debugger stops."""

import os

import pytest

from fdisbull.project import Project


def parent_com():
    # Keep the stack inside the resized memory block. Build the EXEC
    # parameter block at 0150h using the parent's PSP for tail and FCBs.
    code = bytes.fromhex(
        "bc 00 04"                          # mov sp,0400h
        "bb 40 00 b4 4a cd 21"             # resize to 40h paragraphs
        "8c 0e 54 01 8c 0e 58 01 8c 0e 5c 01"  # store CS in far pointers
        "ba 40 01 bb 50 01 b8 00 4b cd 21"  # EXEC CHILD.COM
        "72 0d"                             # failure
        "b4 4d cd 21"                       # get return status
        "3c 17 75 05"                       # require child code 23
        "b8 2a 4c cd 21"                    # exit 42
        "b8 ff 4c cd 21"                    # exit 255 on error
    )
    return (code.ljust(0x40, b"\0") + b"CHILD.COM".ljust(16, b"\0")
            + bytes.fromhex("0000 8000 0000 5c00 0000 6c00 0000"))


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires RUST_DOS_BIN")
@pytest.mark.parametrize("action", ["run", "step"])
def test_native_exec_returns_to_parent(tmp_path, action):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "PARENT.COM"
    binary.write_bytes(parent_com())
    (game / "CHILD.COM").write_bytes(bytes.fromhex("b8 17 4c cd 21"))
    with Project.create(tmp_path / "test.fdb", binary, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], game, backend="rust-dos") as session:
            parent_cs = session.registers()["cs"]
            for name, code, current, outcome in (
                ("CHILD.COM", 23, "PARENT.COM", "program_exit"),
                ("PARENT.COM", 42, "", "guest_exit"),
            ):
                if action == "run":
                    result = session.run()
                    assert result["outcome"] == outcome
                    status = result["status"]
                else:
                    result = session.step(10000)
                    assert result["completed"] is False
                    assert result["reason"] == "program_exit"
                    assert result["outcome"] == outcome
                    status = result["status"]
                    assert result["exit"] == status["stop"]["exit"]
                assert status["paused"] is True
                assert status["program"] == current
                assert status["stop"]["reason"] == "program_exit"
                assert result["stop"]["trigger"] == outcome
                assert result["stop"]["exit_code"] == code and result["stop"]["exit_code_source"] == "code"
                assert result["stop"]["resume_pc"] is None and result["stop"]["instruction_completed"] is None
                assert result["stop"]["context"] == "dos-process"
                assert result["stop"][outcome] == status["stop"]["exit"]
                assert result["native_stop"] == status["stop"]
                assert status["stop"]["exit"] == {
                    "name": name, "code": code, "aborted": False, "resident": False,
                }
                if current:
                    # The parent is about to execute the first instruction
                    # after INT 21h EXEC. Its 4Dh call must still see 23.
                    assert status["cs_ip"] == f"{parent_cs}:0121"

            for command in (session.run, session.step, session.resume):
                with pytest.raises(ValueError, match="program has ended"):
                    command()
