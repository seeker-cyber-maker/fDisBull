"""Observed protected RAM, physical identity and paging on authored guests."""
import base64
from copy import deepcopy
import os
from types import SimpleNamespace

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_probe import RustDOSProbeError
from fdisbull.rust_dos_ram import page_mapping, qualify, ram_stop, read_ram, selected_pages, write_ram
from fdisbull.runtime_observations import RuntimeMemoryWriteError
from test_rust_dos_fast_run import _debug, _project
from test_rust_dos_protected_binding import ADDRESS, PROGRAM, READY
from test_rust_dos_transfer import _paged_probe


_native = pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires stock Rust-DOS")


@_native
@pytest.mark.skipif(not all(os.environ.get(key) for key in ("FDISBULL_DOSBOX", "FDISBULL_AS", "FDISBULL_LD")),
                    reason="paired reference and selected GNU assembler required")
def test_paged_guest_reports_its_return_through_physical_ram(tmp_path):
    from test_protected_mode_native import assemble_fixture

    game = tmp_path / "game"
    game.mkdir()
    binary = assemble_fixture(game)
    complete = []
    with Project.create(tmp_path / "protected.fdb", binary, image="com") as project:
        project.analyze(start="1000:0500", max_instructions=1)
        for backend, executable in [("dosbox", "FDISBULL_DOSBOX"), ("rust-dos", "RUST_DOS_BIN")]:
            rust = backend == "rust-dos"
            with project.debugger(os.environ[executable], game, backend=backend,
                                  deterministic=rust, real_mode=rust) as d:
                stage = d.runtime_load * 16 + 0x600
                d.breakpoint("1000:0500")
                assert d.run(guest_ms=150, timeout_ms=10000)["outcome"] == "guest_time"
                registers = d.registers()
                assert registers["cpu_mode"] == "protected" and registers["project_address"] is None
                assert registers["address_context"]["paging_enabled"] is True
                assert registers["address_context"]["code_bits"] == 32
                # This guest maps both of the first two linear pages to the
                # second physical frame. Even equal bytes need page evidence.
                snapshot = d.memory_snapshot(0xff8, length=16, task_id="authored PMMOUSE")
                pages = snapshot["capture"]["pages"]
                assert [(p["linear"], p["physical"]) for p in pages] == [
                    ("0x0", "0x1000"), ("0x1000", "0x1000")]
                assert all([e["kind"] for e in p["entries"]] == ["directory", "table"] for p in pages)
                if rust:
                    linear = d.memory({"space": "linear", "offset": 0xff8}, length=16)
                    assert d.memory("lin:0xff8", length=16) == linear
                    assert linear["hex"] == (d.memory("phys:1ff8", length=8)["hex"]
                                              + d.memory("phys:1000", length=8)["hex"])
                    assert linear["project_address"] is None
                    assert linear["state_seq"] == d.status()["state_seq"]
                    for bad in ("ds:0010", dict(space="segmented", segment=0x10, offset=0x10)):
                        with pytest.raises(ValueError, match="Protected selectors"):
                            d.memory(bad, length=1)
                    # The witnessed input covers an alias. Refuse without
                    # touching either copy or losing the live program.
                    same = project.memory_search_start(snapshot["artifact"], mode="unknown")
                    value = same["results"]["rows"][0]["value"] ^ 1
                    plan = project.memory_edit_plan(same["artifact"], offset=0, value=value)
                    original = d.status()["state_seq"]
                    with pytest.raises(ValueError, match="distinct writable RAM"):
                        d.memory_apply(plan["artifact"])
                    assert d.status()["state_seq"] == original
                with pytest.raises(ValueError, match="Paged linear"):
                    d.bind_runtime_memory("linear", stage, length=16, expected_hex="01",
                                          provenance="Authored stage byte")
                with pytest.raises(ValueError, match="real mode"):
                    d.memory("1000:0600", length=1)
                binding = d.bind_runtime_memory("stage", stage, length=16, expected_hex="01",
                                                provenance="Stage, request, scratch", space="physical")
                checkpoint = d.save_state("paged.sav")
                scratch = d.memory_snapshot(stage + 8, length=4, task_id="authored PMMOUSE")
                search = project.memory_search_start(scratch["artifact"], mode="equal", value=0)
                edit = project.memory_edit_plan(search["artifact"], offset=0, value=0x5a)
                assert d.memory_apply(edit["artifact"])["verified"]
                assert d.runtime_memory("stage", offset=8, length=1)["hex"] == "5a"
                assert d.write_runtime_memory("stage", "01", offset=1, expected_hex="00")["verified"]
                assert d.run(timeout_ms=10000)["outcome"] == "breakpoint"
                returned = d.registers()
                assert returned["cpu_mode"] == "real" and int(returned["ip"], 16) == 0x500
                with pytest.raises(ValueError, match="witness mismatch"):
                    d.runtime_memory("stage", length=1)
                d.bind_runtime_memory("done", stage, length=16, expected_hex="02",
                                      provenance="Guest returned and polled its mouse", space="physical")
                result = (d.runtime_memory("done", length=2)["hex"],
                          d.runtime_memory("done", length=1, offset=8)["hex"])
                restored = d.load_state(checkpoint["artifact"])
                if rust:
                    assert restored["protected_cpu_readback"] == "matched"
                assert d.registers()["address_context"] == registers["address_context"]
                with pytest.raises(ValueError, match="invalidated"):
                    d.runtime_memory(binding["id"], length=1)
                d.bind_runtime_memory("clean", stage, length=16, expected_hex="01",
                                      provenance="Reobserved after load", space="physical")
                assert d.run(guest_ms=20, timeout_ms=10000)["outcome"] == "guest_time"
                complete.append((*result, d.runtime_memory("clean", length=2)["hex"],
                                 d.runtime_memory("clean", length=1, offset=8)["hex"]))
    assert complete == [("0201", "5a", "0100", "00")] * 2


@_native
@pytest.mark.parametrize("space", ["linear", "physical"])
def test_explicit_ram_search_rule_and_response_after_reopening(tmp_path, space):
    with _project(tmp_path, PROGRAM) as p, _debug(p, tmp_path, True) as d:
        assert d.run(guest_ms=50)["outcome"] == "guest_time"
        data = d.memory(dict(space=space, offset=ADDRESS), length=16)
        assert data["hex"] == READY.hex() and data["project_address"] is None
        params = dict(space=space, length=16, task_id="authored PM32")
        initial = d.memory_snapshot(ADDRESS, **params)["artifact"]
        equal = p.memory_search_start(initial, mode="equal", value=0)["artifact"]
        rule = p.memory_rule_create(equal, offset=4, value=0x55, condition="equal", compare_value=0,
                                    max_applications=1)["artifact"]
        tick = d.memory_rule_tick(rule)
        assert tick["applied"] and p.memory_rule_info(rule)["progress"]["last"]["write_receipt"]["verified"]
        assert d.run(guest_ms=50)["outcome"] == "guest_time"
        assert d.memory(dict(space=space, offset=ADDRESS + 8), length=4)["hex"] == "11332211"
        second = d.memory_snapshot(ADDRESS, **params)["artifact"]
        changed = p.memory_search_refine(equal, second, mode="changed")["artifact"]
    with Project(tmp_path / "debug.fdb") as reopened:
        rows = reopened.memory_search_results(changed)["rows"]
        assert [(int(r["address"], 16) - ADDRESS, r["value"]) for r in rows] == [
            (4, 0x55), (8, 0x11), (9, 0x33), (10, 0x22), (11, 0x11)]


def _machine():
    probe = _paged_probe("protected")
    status = dict(probe.initial, memory={"mb": 8})
    gate = dict(state_seq=7, stop_seq=5, a20=True)

    def get(method, path, *, timeout, if_state_seq):
        assert (method, path, if_state_seq) == ("GET", "/api/xms", 7)
        return gate

    probe._json_request = get
    machine = SimpleNamespace(probe=probe, _raw_status=lambda: deepcopy(status),
                              _check_program=lambda _: None)
    return machine, status, gate


@pytest.mark.parametrize("fault", [
    "foreign_stop", "stale_gate", "no_gate", "pc_alias", "cr0", "vm", "code_width",
    "ss_selector", "ram_size", "state_moved", "not_paused", "no_program",
])
def test_address_context_needs_matching_cpu_and_a20_observations(fault):
    d, status, gate = _machine()
    raw = d.probe.raw
    if fault == "foreign_stop":
        raw["stop_seq"] += 1
    elif fault == "stale_gate":
        gate["state_seq"] -= 1
    elif fault == "no_gate":
        gate["a20"] = 1
    elif fault == "pc_alias":
        status["cs_ip"] = "0008:0100"
    elif fault == "cr0":
        raw["cr0"] = "80000010"
    elif fault == "vm":
        raw["eflags"] = "00020202"
    elif fault == "code_width":
        raw["system"]["code32"] = False
    elif fault == "ss_selector":
        raw["system"]["segments"]["ss"]["selector"] = "0000"
    elif fault == "ram_size":
        status["memory"]["mb"] = True
    elif fault == "state_moved":
        d._raw_status = lambda: dict(status, icount=status["icount"] + 1)
    elif fault == "not_paused":
        status["paused"] = False
    else:
        status["program"] = ""
    with pytest.raises(RustDOSProbeError):
        ram_stop(d, status)


def test_bounds_keep_device_memory_and_paging_out_of_linear_bindings():
    d, status, _ = _machine()
    stop = ram_stop(d, status)
    context = dict(stop["address_context"], program=stop["program"])
    assert context["cr3"] == "0x00004000" and context["paging_enabled"]
    with pytest.raises(ValueError, match="Paged linear"):
        qualify(context, "linear", 0x500, 1)
    for start, size in [(0x500, 1), (0x9FFFE, 2), (0x100000, 1), (0x7ffffc, 4)]:
        assert qualify(context, "physical", start, size)["space"] == "physical"
    for start, size in [(0x4ff, 2), (0x9ffff, 2), (0xb8000, 1), (0xfffff, 2), (0x7ffffc, 5)]:
        with pytest.raises(ValueError, match="conventional"):
            qualify(context, "physical", start, size)
    unpaged = dict(context, paging_enabled=False, cr0="0x00000011")
    for space in ("linear", "physical"):
        with pytest.raises(ValueError, match="A20"):
            qualify(dict(unpaged, a20_enabled=False), space, ADDRESS, 1)
        with pytest.raises(ValueError, match="16 MiB"):
            qualify(dict(unpaged, ram_bytes=32 << 20), space, 0x1000000, 1)


@pytest.mark.parametrize("bad", [dict(len=True), dict(base64="!"), dict(base64="Wlo="),
                                  dict(state_seq=8), dict(stop_seq=6), dict(addr="240011")])
def test_physical_read_never_accepts_another_stop_or_address(bad):
    d, status, _ = _machine()
    stop = ram_stop(d, status)
    reply = dict(len=1, addr="240010", base64="Wg==", state_seq=7, stop_seq=5)

    def get(method, path, *, timeout, if_state_seq):
        assert method == "GET" and if_state_seq == 7 and "addr=phys:0x00240010&" in path
        return reply

    d.probe._json_request = get
    assert read_ram(d, ADDRESS, 1, "physical", stop=stop) == b"Z"
    reply.update(bad)
    with pytest.raises(RustDOSProbeError):
        read_ram(d, ADDRESS, 1, "physical", stop=stop)


def test_stale_capture_and_paged_linear_edit_never_issue_a_guest_write():
    d, _, _ = _machine()
    d.probe.write_memory = lambda *args, **kw: pytest.fail("Unexpected dispatch")
    with pytest.raises(ValueError, match="changed since memory capture"):
        write_ram(d, ADDRESS, b"X", b"Y", "physical", 6)
    with pytest.raises(ValueError, match="Paged linear"):
        write_ram(d, ADDRESS, b"X", b"Y", "linear", 7)


def _pages():
    d, status, _ = _machine()
    stop = ram_stop(d, status)
    # Linear 0xffe spans two noncontiguous frames. Page directory and
    # table are themselves addressed physically at 4000h and 5000h.
    memory = bytearray(0xa000)
    memory[0x4000:0x4004] = (0x5003).to_bytes(4, "little")
    memory[0x5000:0x5008] = bytes.fromhex("03600000 03800000")
    memory[0x6ffe:0x7000] = b"AB"
    memory[0x8000:0x8002] = b"CD"
    calls = []

    def read(method, url, *, timeout, if_state_seq):
        assert method == "GET" and if_state_seq == 7
        if url == "/api/xms":
            return dict(state_seq=7, stop_seq=5, a20=True)
        addr, rest = url.split("addr=")[1].split("&len=")
        address = int(addr.split(":")[1], 16)
        n = int(rest.split("&")[0])
        calls.append((addr[:3], address, n))
        data = memory[address:address+n] if addr.startswith("phys:") else b"ABCD"
        return dict(state_seq=7, stop_seq=5, len=n, addr=f"{address:05X}",
                    base64=base64.b64encode(data).decode("ascii"))

    d.probe._json_request = read
    d.probe.write_memory = lambda *a, **kw: pytest.fail("unexpected native write")
    return d, stop, memory, calls


def test_linear_snapshot_checks_both_ends_against_their_physical_frames():
    d, stop, memory, calls = _pages()
    assert read_ram(d, 0xffe, 4, "linear", stop=stop) == b"ABCD"
    assert calls == [("phy", 0x4000, 4096), ("phy", 0x5000, 4096), ("phy", 0x6ffe, 2),
                     ("phy", 0x8000, 2), ("lin", 0xffe, 4)]
    memory[0x8001] ^= 1
    with pytest.raises(RustDOSProbeError, match="differ"):
        read_ram(d, 0xffe, 4, "linear", stop=stop)


@pytest.mark.parametrize("fault", ["readonly", "table", "directory", "alias", "absent", "device", "large"])
def test_paged_edit_must_cover_only_distinct_writable_ordinary_ram(fault):
    d, status, memory, calls = _pages()
    if fault in ("absent", "device", "large"):
        if fault == "large":
            memory[0x4000] |= 0x80
        else:
            memory[0x5004:0x5008] = (0 if fault == "absent" else 0xa0003).to_bytes(4, "little")
        with pytest.raises(ValueError, match="unqualified mapping|conventional"):
            read_ram(d, 0xffe, 4, "linear", stop=status)
        assert all(at in (0x4000, 0x5000) for _, at, _ in calls)
        return
    pte = {"readonly": 0x8001, "table": 0x5003, "directory": 0x4003, "alias": 0x6003}[fault]
    memory[0x5004:0x5008] = pte.to_bytes(4, "little")
    _, pages = page_mapping(d, status, 0xffe, 4)
    with pytest.raises(ValueError, match="distinct writable RAM"):
        selected_pages(pages, 0xffe, 4)


def test_page_activity_preserves_identity_but_mapping_change_refuses_before_write():
    d, stop, memory, _ = _pages()
    identity, pages = page_mapping(d, stop, 0xffe, 4)
    memory[0x4000] |= 0x20
    memory[0x5004] |= 0x60
    assert page_mapping(d, stop, 0xffe, 4) == (identity, pages)
    memory[0x5005] = 0x90
    with pytest.raises(ValueError, match="mapping changed"):
        write_ram(d, 0xffe, b"abcd", b"ABCD", "linear", stop["state_seq"], pages=pages)


@_native
def test_contradictory_physical_ack_does_not_replay_the_edit(tmp_path, monkeypatch):
    with _project(tmp_path, PROGRAM) as p, _debug(p, tmp_path, True) as d:
        d.run(guest_ms=10)
        _ = d.bind_runtime_memory("request", ADDRESS, length=16, space="physical",
                                  expected_hex="504d3332", provenance="Authored exchange")
        write = d.probe.write_memory
        calls = []

        def wrong_space(query, *args, **kw):
            calls.append(query)
            return dict(write(query, *args, **kw), linear="00240014")

        monkeypatch.setattr(d.probe, "write_memory", wrong_space)
        with pytest.raises(RuntimeMemoryWriteError) as failed:
            d.write_runtime_memory("request", "aa", offset=4, expected_hex="00")
        assert calls == ["phys:0x00240014"] and d.closed
        assert failed.value.result["dispatch_outcome"] == "unknown"


@_native
@pytest.mark.parametrize("drift", ["after-ack", "after-witness"])
def test_runtime_write_cannot_combine_multiple_stops(tmp_path, monkeypatch, drift):
    with _project(tmp_path, PROGRAM) as p, _debug(p, tmp_path, True) as d:
        d.run(guest_ms=10)
        d.bind_runtime_memory("exchange", ADDRESS, length=16, expected_hex="504d3332",
                              provenance="Authored exchange", space="physical")
        read, write = d._search_read, d._search_write
        writes = []

        def advance_after_ack(*args):
            result = write(*args)
            writes.append(result)
            if drift == "after-ack":
                d.probe.step(1)
            return result

        def advance_after_witness(address, *args):
            result = read(address, *args)
            if drift == "after-witness" and writes and address == ADDRESS:
                d.probe.step(1)
            return result

        monkeypatch.setattr(d, "_search_write", advance_after_ack)
        monkeypatch.setattr(d, "_search_read", advance_after_witness)
        with pytest.raises(RuntimeMemoryWriteError) as error:
            d.write_runtime_memory("exchange", "12", offset=4, expected_hex="00")
        assert error.value.result["dispatch_outcome"] == "unknown" and d.closed and len(writes) == 1


@_native
def test_runtime_identity_is_private_and_ordinary_reads_check_the_reply(tmp_path, monkeypatch):
    with _project(tmp_path, PROGRAM) as p, _debug(p, tmp_path, True) as d:
        addr = d.runtime_load * 16 + 0x100
        d.bind_runtime_memory("entry", addr, length=4, expected_hex=PROGRAM[:4].hex(),
                              provenance="Authored program entry")
        reading = d.runtime_memory("entry", length=4)
        reading["identity"]["memory_context"]["program"] = "OTHER.COM"
        assert d.runtime_memory("entry", length=4)["hex"] == PROGRAM[:4].hex()
        get = d.probe._json_request

        def unrelated(method, path, *args, **kw):
            result = get(method, path, *args, **kw)
            return dict(result, addr="00005") if path.startswith("/api/memory?") else result

        monkeypatch.setattr(d.probe, "_json_request", unrelated)
        with pytest.raises(RustDOSProbeError, match="RAM readback"):
            d.runtime_memory("entry", length=4)
        assert not d.closed
