"""A resident EXEC child remains callable on reopening its parent's checkpoint.

Each engine owns its save format. Save just before INT 60h or inside its
resident handler just before IRET. Resume each cut in the original guest
and in a fresh interpreter.
"""
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import digest, nested_exec, prepare_dos_baseline, resident_com
from support.qemu_child_python import child_pythonpath, package_files
from test_paired_com_checkpoint_input_native import _open
from test_paired_dos_completion_boundary_native import _barrier
from test_qemu_dosbox_parity_native import (
    _exit_code, _ip, _memory_bytes, _native_inputs, _owned_process, _word,
)


@pytest.fixture(scope="module")
def tsr_runtime(request):
    if os.environ.get("FDISBULL_REQUIRE_PAIRED_TSR_CHECKPOINT") != "1":
        pytest.skip("Opt in to paired native DOS TSR checkpoints")
    assert os.environ.get("FDISBULL_REQUIRE_QEMU_DOS_OS") == "1"
    assert request.config.option.maxfail == 1
    assert not getattr(request.config.option, "numprocesses", None)
    runtime = _native_inputs()
    for key, variable in (("firmware", "FDISBULL_QEMU_DOS_FIRMWARE"),
                          ("qemu_img", "FDISBULL_QEMU_IMG"), ("nasm", "NASM")):
        assert os.environ.get(variable), f"Set {variable} for the paired TSR checkpoint gate"
        path = Path(os.environ[variable]).expanduser().resolve(strict=True)
        if key == "firmware":
            assert path.is_dir()
        else:
            assert path.is_file() and os.access(path, os.X_OK)
        runtime[key] = path
    return runtime


def _stop_at_iret(debug, qemu, child, resident):
    # This address belongs to the resident child, outside PARENT.COM.
    assert resident["handler"] == bytes.fromhex("b85b6acf")
    ip = resident["handler_ip"] + 3
    if qemu:
        point = debug.breakpoint(16 * child + ip)
    else:
        address = dict(space="segmented", segment=f"0x{child:04X}", offset=f"0x{ip:08X}")
        point = debug.call("breakpoints.create", dict(kind="execution", once=False, address=address))
    result = debug.run(timeout_ms=5000, **({} if qemu else {"fast_forward": True}))
    assert result["outcome"] == "breakpoint" and not result["timed_out"], result
    assert result["stop"]["trigger"] == "breakpoint" and "guest_exit" not in result["stop"]
    stop = result["session"]["stop_reason"]
    assert "guest_exit" not in stop
    if qemu:
        assert result["breakpoints"] == [point["breakpoint_id"]]
    else:
        assert stop["breakpoint_id"] == point["breakpoint_id"]
    removed = debug.delete_breakpoint(point["breakpoint_id"])
    assert removed["deleted"] is True


def _observe(debug, qemu, psp, symbols, resident, *, called, in_handler=False):
    """Independently follow the IVT to the child's PSP, MCB and handler."""
    def read(address, length):
        return _memory_bytes(debug, address, length, qemu=qemu)

    regs = debug.registers()
    assert _word(regs, "ds") == psp
    ax = _word(regs, "ax", "eax", "rax")
    assert ax == (0x6a5b if called or in_handler else 0x1234)
    assert read(psp * 16 + symbols["before_handler_ip"], 2) == b"\xcd\x60"
    marker = read(psp * 16 + symbols["marker_ip"], 2)
    assert marker == (b"\xef\xbe" if called else bytes(2))
    if qemu:
        info = debug.dos_process_info()
        assert info["state"] == "active" and info["termination"] is None
        assert info["psp_segment"] == psp

    status = read(psp * 16 + symbols["child_status_ip"], 2)
    assert status[1] == 3  # DOS AH=4Dh reports a resident child.
    if resident["exit_code"] is not None:  # INT 27h leaves AL unspecified.
        assert status[0] == resident["exit_code"]
    vector = read(4 * resident["interrupt"], 4)
    offset, child = struct.unpack("<HH", vector)
    assert child > 1 and child != psp and offset == resident["handler_ip"]
    assert read(16 * child, 2) == b"\xcd\x20"
    assert int.from_bytes(read(16 * child + 0x16, 2), "little") == psp
    mcb = read(16 * (child - 1), 5)
    owner, paragraphs = struct.unpack_from("<HH", mcb, 1)
    assert mcb[:1] in (b"M", b"Z") and owner == child
    assert paragraphs >= resident["paragraphs"]
    assert offset + len(resident["handler"]) <= 16 * paragraphs
    handler = read(16 * child + offset, len(resident["handler"]))
    assert handler == resident["handler"]
    observed = dict(parent_psp=psp, child_psp=child, child_status=status.hex(), ax=ax,
                    marker=marker.hex(), vector=vector.hex(), mcb=mcb.hex(),
                    handler_sha256=hashlib.sha256(handler).hexdigest())
    if in_handler:
        assert not called and (_word(regs, "cs"), _ip(regs)) == (child, offset + 3)
        assert handler[3:] == b"\xcf" and _word(regs, "ss") == psp
        sp = _word(regs, "sp", "esp", "rsp")
        assert sp == 0x800 - 6  # The parent sets SP to 0800h before EXEC.
        ip, cs, flags = struct.unpack("<HHH", read(psp * 16 + sp, 6))
        assert (ip, cs) == (symbols["before_handler_ip"] + 2, psp)
        # INT clears TF and IF. MOV AX in the handler does not change FLAGS.
        assert _word(regs, "flags", "eflags", "rflags") == (flags & ~0x300)
        observed["frame"] = dict(ip=ip, cs=cs, flags=flags, ss=psp, sp=sp)
    else:
        ip = symbols["after_child_ip" if called else "before_handler_ip"]
        assert (_word(regs, "cs"), _ip(regs)) == (psp, ip)
    return observed


def _finish(debug, qemu, expected, symbols, resident):
    psp = expected["parent_psp"]
    if "frame" in expected:
        expected = expected.copy()
        frame = expected.pop("frame")
        # Stop at IRET's destination before the parent can write its marker.
        regs = _barrier(debug, qemu, psp, frame["ip"])
        assert (_word(regs, "ds"), _word(regs, "ss")) == (psp, frame["ss"])
        assert _word(regs, "sp", "esp", "rsp") == frame["sp"] + 6
        assert _word(regs, "flags", "eflags", "rflags") == frame["flags"]
        assert _word(regs, "ax", "eax", "rax") == 0x6a5b
        assert _memory_bytes(debug, psp * 16 + symbols["marker_ip"], 2, qemu=qemu) == bytes(2)
    _barrier(debug, qemu, psp, symbols["after_child_ip"])
    observed = _observe(debug, qemu, psp, symbols, resident, called=True)
    assert observed == dict(expected, ax=0x6a5b, marker="efbe")
    result = debug.run(timeout_ms=5000, **({} if qemu else {"fast_forward": True}))
    exit_code = _exit_code(result, qemu=qemu)
    assert exit_code == 17
    if qemu:
        process = result["process"]
        assert process["state"] == "exited" and process["psp_segment"] == psp
        info = process["termination"]
        assert info["type"] == "normal" and info["psp_segment"] == psp
    else:
        info = result["session"]["stop_reason"]["guest_exit"]
        assert int(info["psp"], 16) == psp
    assert info["resident"] is False
    return dict(handler_ax=observed["ax"], marker=observed["marker"],
                parent_exit=exit_code, parent_psp=psp)


def _capture(database, game, runtime, disk, backend, symbols, resident, *, in_handler):
    qemu = backend == "qemu"
    with Project.create(database, game / "PARENT.COM", image="com") as project:
        project.analyze(max_instructions=128)
        with _open(project, runtime, game, disk, backend) as debug:
            owner = _owned_process(debug, qemu=qemu)
            entry = debug.registers()
            psp = _word(entry, "ds")
            assert _word(entry, "cs") == psp and _ip(entry) == 0x100
            original = _memory_bytes(debug, resident["interrupt"] * 4, 4, qemu=qemu)
            before = _barrier(debug, qemu, psp, symbols["before_handler_ip"])
            observed = _observe(debug, qemu, psp, symbols, resident, called=False)
            assert observed["vector"] != original.hex()
            if in_handler:
                _stop_at_iret(debug, qemu, observed["child_psp"], resident)
                stopped = _observe(debug, qemu, psp, symbols, resident, called=False, in_handler=True)
                frame = dict(ip=_ip(before) + 2, cs=_word(before, "cs"),
                             flags=_word(before, "flags", "eflags", "rflags"), ss=_word(before, "ss"),
                             sp=_word(before, "sp", "esp", "rsp") - 6)
                assert stopped == dict(observed, ax=0x6a5b, frame=frame)
                observed = stopped
            saved = debug.save_state("pre-iret.sav" if in_handler else "pre-handler.sav")
            info = project.debug_state_info(saved["artifact"])
            assert info["sha256"] == saved["sha256"]
            if qemu:
                assert info["metadata"]["format"] == "fdisbull-qemu-dos-process-qcow2-v2"
                epoch = debug.dos_process_info()["capture_epoch"]
            else:
                assert info["metadata"]["format"] == "dosbox-x-native"
                assert info["metadata"]["dos_process_identity"] == dict(psp=psp, sha256=saved["sha256"])
                epoch = None
            assert _observe(debug, qemu, psp, symbols, resident, called=False, in_handler=in_handler) == observed
            outcome = _finish(debug, qemu, observed, symbols, resident)
            run = debug.run_id
    assert owner.poll() == 0
    return dict(run=run, pid=owner.pid, epoch=epoch, artifact=saved["artifact"],
                sha256=saved["sha256"], observed=observed, outcome=outcome)


def _restore(control):
    assert control["python_packages"] == package_files()
    backend = control["backend"]
    qemu = backend == "qemu"
    saved = control["saved"]
    symbols = control["symbols"]
    _, resident = resident_com(interrupt27=control["interrupt27"])
    with Project(control["database"]) as project:
        assert project.debug_state_info(saved["artifact"])["sha256"] == saved["sha256"]
        with _open(project, control["runtime"], Path(control["game"]), control["disk"], backend) as debug:
            fresh = _owned_process(debug, qemu=qemu)
            assert debug.run_id != saved["run"] and fresh.pid != saved["pid"]
            if qemu:
                initial_epoch = debug.dos_process_info()["capture_epoch"]
            loaded = debug.load_state(saved["artifact"])
            owner = _owned_process(debug, qemu=qemu)
            assert loaded["sha256"] == saved["sha256"] and owner.pid != saved["pid"]
            if qemu:
                assert fresh.poll() is not None and owner is not fresh
                assert loaded["source_binding_restored"] and loaded["origin_run"] == saved["run"]
                assert loaded["capture_epoch"] == debug.dos_process_info()["capture_epoch"]
                assert loaded["capture_epoch"] not in (saved["epoch"], initial_epoch)
            else:
                assert owner is fresh and loaded["dos_process_identity_bound"] is True
            psp = saved["observed"]["parent_psp"]
            observed = _observe(debug, qemu, psp, symbols, resident, called=False,
                                in_handler="frame" in saved["observed"])
            assert observed == saved["observed"]
            outcome = _finish(debug, qemu, observed, symbols, resident)
            assert outcome == saved["outcome"]
    assert owner.poll() == 0
    return dict(pid=os.getpid(), backend=backend, observed=observed, outcome=outcome,
                owner_returncode=owner.returncode)


@pytest.mark.parametrize("interrupt27", [False, True], ids=["ah31", "int27"])
def test_paired_nested_tsr_cold_restore(tmp_path, tsr_runtime, interrupt27, record_property):
    _exercise(tmp_path, tsr_runtime, interrupt27, record_property, in_handler=False)


@pytest.mark.parametrize("interrupt27", [False, True], ids=["ah31", "int27"])
def test_paired_nested_tsr_handler_cold_restore(tmp_path, tsr_runtime, interrupt27, record_property):
    _exercise(tmp_path, tsr_runtime, interrupt27, record_property, in_handler=True)


def _exercise(tmp_path, tsr_runtime, interrupt27, record_property, *, in_handler):
    runtime = tsr_runtime
    parent, symbols = nested_exec(tmp_path, runtime["nasm"], resident=True, checkpoint=True)
    child, resident = resident_com(interrupt27=interrupt27)
    disk = prepare_dos_baseline(runtime["boot_image"], tmp_path / "baseline.img", runtime["mcopy"],
                                extra_files={"RESIDENT.COM": child})
    for name in ("dosbox", "qemu", "qemu_img", "mcopy", "nasm"):
        record_property(name + "_sha256", digest(runtime[name]))
    record_property("boot_sha256", disk["source_sha256"])
    record_property("prepared_sha256", disk["prepared_sha256"])
    record_property("parent_sha256", hashlib.sha256(parent).hexdigest())
    record_property("resident_sha256", hashlib.sha256(child).hexdigest())
    record_property("before_handler_ip", hex(symbols["before_handler_ip"]))
    record_property("checkpoint_site", "resident-before-iret" if in_handler else "parent-before-int60")
    for backend in ("dosbox", "qemu"):
        game = tmp_path / backend
        game.mkdir()
        (game / "PARENT.COM").write_bytes(parent)
        (game / "RESIDENT.COM").write_bytes(child)
        database = tmp_path / (backend + ".fdb")
        saved = _capture(database, game, runtime, disk["image"], backend, symbols, resident,
                         in_handler=in_handler)
        record_property(backend + "_checkpoint_sha256", saved["sha256"])
        record_property(backend + "_original", json.dumps(dict(
            observed=saved["observed"], outcome=saved["outcome"]), sort_keys=True))

        # Reopen with a new Python process and the same installed packages.
        # Each continuation runs once. A failed restore or call is terminal.
        control = dict(database=str(database), game=str(game), disk=str(disk["image"]),
                       runtime={k: str(v) for k, v in runtime.items()}, backend=backend,
                       saved=saved, symbols=symbols, interrupt27=interrupt27,
                       python_packages=package_files())
        env = dict(os.environ, PYTHONPATH=child_pythonpath(inherit=True))
        env.pop("PYTHONOPTIMIZE", None)
        completed = subprocess.run(
            [sys.executable, "-B", str(Path(__file__).resolve()), "--restore-tsr"],
            env=env, input=json.dumps(control), capture_output=True, text=True, timeout=240)
        assert completed.returncode == 0, completed.stderr[-4000:]
        replay = json.loads(completed.stdout.splitlines()[-1])
        assert replay.pop("pid") != os.getpid() and replay["backend"] == backend
        assert replay["observed"] == saved["observed"] and replay["outcome"] == saved["outcome"]
        assert replay["owner_returncode"] == 0
        record_property(backend + "_restored", json.dumps(replay, sort_keys=True))
        assert (game / "PARENT.COM").read_bytes() == parent
        assert (game / "RESIDENT.COM").read_bytes() == child
        assert digest(disk["image"]) == disk["prepared_sha256"]
        assert digest(runtime["boot_image"]) == disk["source_sha256"]


if __name__ == "__main__" and sys.argv[1:] == ["--restore-tsr"]:
    print(json.dumps(_restore(json.load(sys.stdin)), sort_keys=True))
