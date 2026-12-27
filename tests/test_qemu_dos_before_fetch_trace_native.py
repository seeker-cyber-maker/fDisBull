"""Persistent before-fetch traces over authored DOS COM loops.

Set FDISBULL_QEMU_TRACE to the exact QEMU candidate with the trace QMP
extension and provide the private FreeDOS boot image and mcopy selectors.
Only paired cases use FDISBULL_DOSBOX. FDISBULL_REQUIRE_QEMU_TRACE=1
requires selected inputs, including explicit firmware. The fixture is
authored here; no private guest output is retained in the repository.
"""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import time

import pytest
from iced_x86 import Decoder

from fdisbull.dosbox_rpc import DOSBoxRPC
from support.dos_process_fixture import prepare_dos_baseline
from test_qemu_dos_process_native import (
    com_address, create_project, launch_options, process_record,
)


# Original LOOP fixture stays unchanged for breakpoint and exact-count cases.
PROGRAM = bytes.fromhex("b9030040e2fdebfe")
EXPECTED_OFFSETS = [0x100, 0x103, 0x104, 0x103, 0x104, 0x103, 0x104, 0x106]
# Separate self-modifying COM: MOV CX,2; INC AX; rewrite INC AX as INC BX;
# LOOP twice; JMP $. The second visit to 0103h must bind translated byte 43h.
SMC_PROGRAM = bytes.fromhex("b9020040c606030143e2f8ebfe")
SMC_PATCHED_PROGRAM = bytes.fromhex("b9020043c606030143e2f8ebfe")
SMC_EXPECTED_OFFSETS = [0x100, 0x103, 0x104, 0x109, 0x103, 0x104, 0x109, 0x10b]
SMC_TRANSLATED_BYTES = ["b90200", "40", "c606030143", "e2f8",
                        "43", "c606030143", "e2f8", None]
TRACE_BUDGET = 10
TRACE_COUNT = len(EXPECTED_OFFSETS)
PAGE_SIZE = 2


def _trace_runtime(tmp_path_factory, *, paired, checkpoint=False):
    names = ["FDISBULL_QEMU_TRACE", "FDISBULL_QEMU_DOS_BOOT_IMAGE",
             "FDISBULL_QEMU_DOS_MCOPY"]
    if paired:
        names.append("FDISBULL_DOSBOX")
    strict = os.environ.get("FDISBULL_REQUIRE_QEMU_TRACE") == "1"
    if checkpoint:
        names.append("FDISBULL_QEMU_IMG")
    if strict or checkpoint:
        names.append("FDISBULL_QEMU_DOS_FIRMWARE")
    missing = [name for name in names if not os.environ.get(name)]
    if missing:
        message = "Native trace needs selected inputs: " + ", ".join(missing)
        if strict:
            pytest.fail(message)
        pytest.skip(message)
    qemu = Path(os.environ["FDISBULL_QEMU_TRACE"]).expanduser().resolve(strict=True)
    firmware = os.environ.get("FDISBULL_QEMU_DOS_FIRMWARE")
    if firmware:
        assert Path(firmware).is_dir()
    image = Path(os.environ["FDISBULL_QEMU_DOS_BOOT_IMAGE"]).expanduser().resolve(strict=True)
    # A multicall mtools executable selects its command from the invocation name.
    mcopy = Path(os.environ["FDISBULL_QEMU_DOS_MCOPY"]).expanduser().absolute()
    assert image.is_file()
    runtime = dict(qemu=qemu, mcopy=mcopy, firmware=firmware)
    if paired:
        runtime["dosbox"] = Path(os.environ["FDISBULL_DOSBOX"]).expanduser().resolve(strict=True)
    if checkpoint:
        runtime["qemu_img"] = Path(os.environ["FDISBULL_QEMU_IMG"]).expanduser().resolve(strict=True)
    for name in ("qemu", "mcopy", "dosbox", "qemu_img"):
        if name in runtime:
            path = runtime[name]
            assert path.is_file() and os.access(path, os.X_OK), (name, path)
    directory = tmp_path_factory.mktemp("before-fetch-trace")
    runtime["disk"] = prepare_dos_baseline(image, directory / "dos-baseline.img", mcopy)
    return runtime


@pytest.fixture(scope="module")
def paired_runtime(tmp_path_factory):
    return _trace_runtime(tmp_path_factory, paired=True)


@pytest.fixture(scope="module")
def qemu_trace_runtime(tmp_path_factory):
    return _trace_runtime(tmp_path_factory, paired=False)


@pytest.fixture(scope="module")
def qemu_checkpoint_runtime(tmp_path_factory):
    return _trace_runtime(tmp_path_factory, paired=False, checkpoint=True)


def _num(value):
    return int(value, 0) if isinstance(value, str) else int(value)


def _event_offset(event, *, runtime_base=None):
    address = event.get("address") or event.get("pc")
    if isinstance(address, dict):
        for key in ("offset", "ip", "instruction_pointer"):
            if key in address:
                value = _num(address[key])
                if address.get("space") in ("linear", "virtual"):
                    assert runtime_base is not None
                    return value - runtime_base + 0x100
                return value
    for key in ("offset", "ip", "instruction_pointer"):
        if key in event:
            return _num(event[key])
    raise AssertionError(f"Trace event has no normalized PC: {event!r}")


def _page_all(call, *, limit=PAGE_SIZE):
    cursor = None
    events = []
    seen_cursors = set()
    pages = []
    while True:
        page = call("trace.read", {"cursor": cursor, "limit": limit})
        rows = page.get("events")
        assert isinstance(rows, list) and len(rows) <= limit, page
        pages.append(page)
        events.extend(rows)
        next_cursor = page.get("next_cursor")
        if next_cursor is None:
            return events, pages
        assert isinstance(next_cursor, str) and next_cursor not in seen_cursors, page
        seen_cursors.add(next_cursor)
        cursor = next_cursor


def _assert_qemu_fetch_context(result, expected_bytes):
    assert len(result["events"]) == len(expected_bytes)
    cs_base = result["runtime_base"] - 0x100
    cs_selector = cs_base // 16
    for event, expected in zip(result["events"], expected_bytes):
        native = event["native"]
        context = event["fetch_context"]
        translated = context["translated_bytes"]
        x86 = context["x86"]
        assert native["x86-context-valid"] is True, event
        assert native["code-bits"] == 16, event
        assert native["cs-selector"] == cs_selector, event
        assert native["cs-base"] == cs_base, event
        assert x86 == dict(valid=True, code_bits=16, cs_selector=cs_selector,
                           cs_base=cs_base), event
        if expected is None:
            reason = "breakpoint-pre-dispatch-no-translation"
            assert native["code-bytes-valid"] is False, event
            assert native["code-byte-count"] == 0, event
            assert native["code-bytes"] == "", event
            assert native["code-bytes-source"] == "none", event
            assert native["code-bytes-unavailable-reason"] == reason, event
            assert translated == dict(valid=False, hex=None, count=0,
                                      source="none", unavailable_reason=reason), event
        else:
            count = len(bytes.fromhex(expected))
            assert native["code-bytes-valid"] is True, event
            assert native["code-byte-count"] == count, event
            assert native["code-bytes"] == expected, event
            assert native["code-bytes-source"] == "translated-tb", event
            assert native["code-bytes-unavailable-reason"] == "", event
            assert translated == dict(valid=True, hex=expected, count=count,
                                      source="translated-tb", unavailable_reason=None), event


def _dispatch_digest(events, runtime_base):
    # Hash ordered, guest-relative observations only. Null means no translation.
    rows = [(event["sequence"], _event_offset(event, runtime_base=runtime_base),
             event["native"]["origin"], event["fetch_context"]["translated_bytes"]["hex"],
             event["native"]["code-bytes"]) for event in events]
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def _reason(receipt):
    reason = receipt.get("producer_stop_reason")
    if reason in ("recording", "instruction-count", "user-stop"):
        return reason
    return "absent" if reason is None else "other"


def _record_trace(record_property, backend, result):
    def emit(name, value):
        record_property(backend + "_" + name, value)

    events, pages, stopped = result["events"], result["pages"], result["stopped"]
    base = result["runtime_base"] if backend == "qemu" else None
    emit("executable_sha256", result["producer_sha256"])
    emit("source_sha256", result["source_sha256"])
    emit("guest_code_sha256", hashlib.sha256(result["code"]).hexdigest())
    emit("offsets_hex", ",".join(f"{_event_offset(e, runtime_base=base):x}" for e in events))
    emit("sequences", ",".join(str(e["sequence"]) if type(e.get("sequence")) is int
                               else "absent" for e in events))
    emit("page_sizes", ",".join(str(len(page["events"])) for page in pages))
    emit("pagination_complete", pages[-1].get("next_cursor") is None)
    emit("budget", result["budget"])
    emit("stop_ip_hex", f"{result['stop_ip']:x}")
    emit("breakpoint_matched", result["breakpoint_matched"])
    emit("event_count", stopped["event_count"])
    emit("inactive", stopped.get("active") is False)
    emit("dropped_count", stopped.get("dropped_count", "absent"))
    if backend == "qemu":
        emit("cpu_breakpoint", result["cpu_breakpoint"])
        emit("trace_version", result["trace_version"])
        emit("page_reasons", ",".join(_reason(page) for page in pages))
        emit("producer_stop_reason", _reason(stopped))
        if result["trace_version"] == 2:
            emit("dispatch_sha256", _dispatch_digest(events, base))
            emit("translated_count", sum(e["fetch_context"]["translated_bytes"]["valid"] for e in events))
        if result["original_sha256"] is not None:
            emit("before_mutation_sha256", result["original_sha256"])
            emit("replay_matches_original", result["original_sha256"] == _dispatch_digest(events, base))


def _qemu_trace(runtime, tmp_path, *, budget=TRACE_BUDGET, stop_ip=0x106,
                program=PROGRAM, breakpoint_ip=0x106, expected_guest_code=None,
                stop_early=False):
    directory = tmp_path / f"qemu-{budget}-{breakpoint_ip}"
    directory.mkdir()
    binary, project = create_project(directory, program)
    with project:
        with project.debugger(str(runtime["qemu"]), directory,
                              **launch_options({"executable": str(runtime["qemu"]),
                                                "mcopy": str(runtime["mcopy"]),
                                                "firmware": runtime["firmware"]},
                                               runtime["disk"])) as debug:
            info = process_record(debug)
            entry = _num(info["entry"]["ip"])
            assert entry == 0x100, info["entry"]
            breakpoint = debug.breakpoint(com_address(info, breakpoint_ip))
            started = debug.call("trace.start", {"detail": "normal",
                                                  "instruction_count": budget})
            assert started.get("active") is True, started
            assert started["producer_stop_reason"] == "recording"
            run = debug.run(timeout_ms=5000)
            assert run["outcome"] != "timeout", run
            registers = debug.registers()
            assert _num(registers["instruction_pointer"]) == stop_ip, (run, registers)
            if stop_ip == breakpoint_ip:
                assert run["outcome"] == "breakpoint", run
                assert breakpoint["breakpoint_id"] in run["session"]["stop_reason"]["breakpoint_ids"]

            original_sha256 = None
            if stop_early:
                first = debug.call("trace.read", {"cursor": started["cursor"], "limit": PAGE_SIZE})
                assert first["producer_stop_reason"] == "recording"
                assert [e["sequence"] for e in first["events"]] == [1, 2]
                stopped = debug.call("trace.stop")
                assert [e["sequence"] for e in stopped["events"]] == list(range(3, 9))
                original_sha256 = _dispatch_digest(first["events"] + stopped["events"],
                                                    com_address(info, 0x100))
                # Caller modifications must stay private to the returned pages.
                first["events"][1]["fetch_context"]["translated_bytes"]["hex"] = "ff"
                stopped["events"][2]["native"]["code-bytes"] = "00"
                events, pages = _page_all(debug.call)
            else:
                events, pages = _page_all(debug.call)
                stopped = debug.call("trace.stop")
            code = bytes.fromhex(debug.memory(com_address(info, 0x100), length=len(program),
                                              space="physical")["hex"])
            expected_code = program if expected_guest_code is None else expected_guest_code
            assert code == expected_code
            return dict(events=events, pages=pages, stopped=stopped,
                        producer_sha256=hashlib.sha256(runtime["qemu"].read_bytes()).hexdigest(),
                        runtime_base=com_address(info, 0x100), code=code,
                        cpu_breakpoint=run["outcome"] == "breakpoint",
                        breakpoint_matched=breakpoint["breakpoint_id"] in (
                            (run.get("session", {}).get("stop_reason") or {}).get("breakpoint_ids") or []),
                        original_sha256=original_sha256,
                        trace_version=started.get("trace_version"),
                        stop_ip=_num(registers["instruction_pointer"]), budget=budget,
                        source_sha256=hashlib.sha256(binary.read_bytes()).hexdigest())


def _dosbox_trace(runtime, tmp_path, *, budget=TRACE_BUDGET, stop_ip=0x106,
                  program=PROGRAM, breakpoint_ip=0x106, expected_guest_code=None):
    game = tmp_path / f"dosbox-{budget}-{breakpoint_ip}"
    game.mkdir()
    binary = game / "TRACE.COM"
    binary.write_bytes(program)
    with closing(DOSBoxRPC(runtime["dosbox"], game)) as rpc:
        start = rpc.call("session.start", {
            "target": {"command": binary.name, "arguments": []},
            "mounts": [{"drive": "C", "host_path": str(game)}],
            "break_at": "entry",
        })
        session_id = start["session_id"]

        def call(method, params=None):
            return rpc.call(method, {"session_id": session_id, **(params or {})},
                            timeout_ms=5000)

        registers = call("state.get_registers")
        segments = registers.get("segments", registers.get("registers", {}))
        cs_value = segments.get("cs")
        cs = int(cs_value, 16) if isinstance(cs_value, str) else int(cs_value)
        breakpoint = call("breakpoints.create", {
            "kind": "execution", "once": False,
            "address": {"space": "segmented", "segment": f"0x{cs:04x}",
                        "offset": f"0x{breakpoint_ip:08x}"},
        })
        started = call("trace.start", {"detail": "normal",
                                       "instruction_count": budget})
        assert started.get("active") is True, started
        operation = call("execution.continue")
        deadline = time.monotonic() + 5
        while True:
            remaining = int((deadline - time.monotonic()) * 1000)
            assert remaining > 0, "DOSBox-X failed to reach the COM loop breakpoint"
            stop = call("execution.wait", {"operation_id": operation["operation_id"],
                                            "timeout_ms": min(250, remaining)})
            if not stop.get("running"):
                break
        if stop_ip == breakpoint_ip:
            assert stop["stop_reason"]["breakpoint_id"] == breakpoint["breakpoint_id"], stop
        stopped_registers = call("state.get_registers")
        stopped_ip_value = stopped_registers.get("instruction_pointer")
        if stopped_ip_value is None:
            values = stopped_registers.get("registers", {})
            stopped_ip_value = values.get("ip", values.get("eip"))
        stopped_ip = _num(stopped_ip_value)
        assert stopped_ip == stop_ip, (stop, stopped_registers)
        events, pages = _page_all(call)
        stopped = call("trace.stop")
        memory = call("memory.read", {
            "address": {"space": "physical", "offset": f"0x{cs * 16 + 0x100:08x}"},
            "length": len(program),
        })
        import base64
        code = base64.b64decode(memory["data_base64"], validate=True)
        expected_code = program if expected_guest_code is None else expected_guest_code
        assert code == expected_code
        return dict(events=events, pages=pages, stopped=stopped,
                    breakpoint_matched=(isinstance(stop.get("stop_reason"), dict)
                                        and stop["stop_reason"].get("breakpoint_id")
                                        == breakpoint["breakpoint_id"]),
                    capabilities=rpc.capabilities,
                    producer_sha256=hashlib.sha256(runtime["dosbox"].read_bytes()).hexdigest(),
                    runtime_base=cs * 16 + 0x100, code=code,
                    stop_ip=stopped_ip, budget=budget,
                    source_sha256=hashlib.sha256(binary.read_bytes()).hexdigest())


def test_native_dosbox_qemu_breakpoint_trace_pagination_parity(paired_runtime, tmp_path, record_property):
    qemu = _qemu_trace(paired_runtime, tmp_path)
    dosbox = _dosbox_trace(paired_runtime, tmp_path)

    _record_pair(record_property, qemu, dosbox, EXPECTED_OFFSETS,
                                ["b90300", "40", "e2fd", "40", "e2fd", "40", "e2fd", None])
    qemu_offsets = [_event_offset(event, runtime_base=qemu["runtime_base"])
                    for event in qemu["events"]]
    dosbox_offsets = [_event_offset(event) for event in dosbox["events"]]
    assert qemu_offsets == dosbox_offsets == EXPECTED_OFFSETS
    for rows in (qemu["events"], dosbox["events"]):
        sequences = [event.get("sequence") for event in rows]
        assert all(type(value) is int for value in sequences), rows
        assert sequences == list(range(sequences[0], sequences[0] + len(rows)))
    assert all(event.get("native", {}).get("reason") == "before-execution"
               for event in qemu["events"])
    assert [event.get("native", {}).get("origin") for event in qemu["events"]] == [
        "tcg-dispatch",
    ] * 7 + ["breakpoint-pre-dispatch"]
    assert all(event.get("observation", {}).get("instruction_completed") is None
               and event.get("observation", {}).get("registers_stage") == "before-instruction"
               for event in qemu["events"])
    assert qemu["code"] == dosbox["code"] == PROGRAM
    assert qemu["source_sha256"] == dosbox["source_sha256"] == hashlib.sha256(PROGRAM).hexdigest()

    assert len(qemu["pages"]) == len(dosbox["pages"]) == 4
    assert [len(page["events"]) for page in qemu["pages"]] == [2, 2, 2, 2]
    assert [len(page["events"]) for page in dosbox["pages"]] == [2, 2, 2, 2]
    for result in (qemu, dosbox):
        assert result["stopped"].get("active") is False, result["stopped"]
        assert result["stopped"].get("event_count") == TRACE_COUNT, result["stopped"]
        assert result["stopped"].get("dropped_count", 0) == 0, result["stopped"]
        assert len(result["events"]) == TRACE_COUNT
        assert len(result["events"]) <= result["budget"]
        assert result["budget"] == TRACE_BUDGET and result["stop_ip"] == 0x106
    # The CPU reached its operator breakpoint while the ring was recording.
    assert all(page["producer_stop_reason"] == "recording" for page in qemu["pages"])
    assert qemu["stopped"]["producer_stop_reason"] == "user-stop"
    assert qemu["pages"][-1].get("captured_count", TRACE_COUNT) == TRACE_COUNT
    assert qemu["pages"][-1].get("requested_count", TRACE_BUDGET) == TRACE_BUDGET


def test_native_dosbox_qemu_exact_count_stops_before_third_instruction(paired_runtime, tmp_path, record_property):
    # Isolated from the breakpoint case so a before-fetch ordering difference
    # at a software breakpoint cannot mask exact-count behavior.
    qemu = _qemu_trace(paired_runtime, tmp_path, budget=3, stop_ip=0x104)
    dosbox = _dosbox_trace(paired_runtime, tmp_path, budget=3, stop_ip=0x104)
    qemu_offsets = [_event_offset(event, runtime_base=qemu["runtime_base"])
                    for event in qemu["events"]]
    dosbox_offsets = [_event_offset(event) for event in dosbox["events"]]
    assert qemu_offsets == dosbox_offsets == [0x100, 0x103, 0x104]
    assert all(page["producer_stop_reason"] == "instruction-count" for page in qemu["pages"])
    assert qemu["stopped"]["producer_stop_reason"] == "instruction-count"
    _record_pair(record_property, qemu, dosbox, qemu_offsets, ["b90300", "40", "e2fd"])
    assert [event.get("native", {}).get("origin") for event in qemu["events"]] == [
        "tcg-dispatch",
    ] * 3
    for result in (qemu, dosbox):
        assert len(result["events"]) == result["stopped"].get("event_count") == 3
        assert result["stopped"].get("active") is False
        assert result["stopped"].get("dropped_count", 0) == 0
        assert result["stop_ip"] == 0x104 and result["budget"] == 3
        assert result["source_sha256"] == hashlib.sha256(PROGRAM).hexdigest()


def _assert_smc_dispatches(qemu):
    assert [_event_offset(event, runtime_base=qemu["runtime_base"])
            for event in qemu["events"]] == SMC_EXPECTED_OFFSETS
    assert [event["native"]["origin"] for event in qemu["events"]] == [
        "tcg-dispatch",
    ] * 7 + ["breakpoint-pre-dispatch"]
    assert qemu["trace_version"] == 2
    _assert_qemu_fetch_context(qemu, SMC_TRANSLATED_BYTES)
    assert qemu["code"] == SMC_PATCHED_PROGRAM
    assert qemu["source_sha256"] == hashlib.sha256(SMC_PROGRAM).hexdigest()
    assert qemu["stopped"]["event_count"] == len(SMC_EXPECTED_OFFSETS)
    assert qemu["stopped"]["trace_version"] == 2
    assert all(page["trace_version"] == 2 for page in qemu["pages"])
    assert [event["sequence"] for event in qemu["events"]] == list(range(1, 9))
    assert all(event["observation"]["instruction_completed"] is None for event in qemu["events"])


def test_native_qemu_smc_replay_keeps_both_encodings(qemu_trace_runtime, tmp_path, record_property):
    qemu = _qemu_trace(qemu_trace_runtime, tmp_path, program=SMC_PROGRAM,
                       breakpoint_ip=0x10b, stop_ip=0x10b,
                       expected_guest_code=SMC_PATCHED_PROGRAM, stop_early=True)
    _assert_smc_dispatches(qemu)
    assert [len(page["events"]) for page in qemu["pages"]] == [2, 2, 2, 2]
    assert qemu["stopped"]["producer_stop_reason"] == "user-stop"
    assert all(page["producer_stop_reason"] == "user-stop" for page in qemu["pages"])
    _record_trace(record_property, "qemu", qemu)


def _record_pair(record_property, qemu, dosbox, offsets, expected):
    matched = _assert_paired_instructions(qemu, dosbox, offsets, expected)
    _record_trace(record_property, "qemu", qemu)
    _record_trace(record_property, "dosbox", dosbox)
    record_property("matched_instruction_count", len(matched) if matched else 0)
    if matched:
        # Only the compared instruction prefixes, never adjacent DOSBox window bytes.
        record_property("matched_offsets_hex", ",".join(f"{offset:x}" for offset, _ in matched))
        record_property("matched_lengths", ",".join(str(len(data)) for _, data in matched))
        record_property("matched_bytes_sha256", hashlib.sha256(b"".join(data for _, data in matched)).hexdigest())


def _assert_paired_instructions(qemu, dosbox, offsets, expected):
    """Compare exactly one decoded instruction per dispatch on byte-capable agents."""
    trace = dosbox["capabilities"].get("trace", {})
    layers = dosbox["capabilities"].get("code_layers")
    strict = os.environ.get("FDISBULL_REQUIRE_DOSBOX_STABLE_TRACE") == "1"
    if strict:
        assert not layers
        assert trace.get("execution_bytes") is True
        assert trace["execution_bytes_scope"] == "real16_unpaged_direct_fetch_v1"
    if not (trace.get("execution_bytes") is True or layers):
        return
    # Preserve the original PC-only checks for opt-in v1 QEMU producers.
    if not strict and qemu["trace_version"] == 1:
        return
    assert qemu["trace_version"] == 2
    _assert_qemu_fetch_context(qemu, expected)
    matched = []
    for offset, left, right in zip(offsets, qemu["events"], dosbox["events"], strict=True):
        assert _event_offset(left, runtime_base=qemu["runtime_base"]) == _event_offset(right) == offset
        translated = left["fetch_context"]["translated_bytes"]
        if not translated["valid"]:
            assert left["native"]["origin"] == "breakpoint-pre-dispatch"
            continue
        # The DOSBox window can extend beyond this instruction. Do not
        # derive an older encoding from RAM after a guest write.
        window = bytes.fromhex(right["execution_bytes"])
        assert len(window) == min(15, 0x10000 - offset)
        instruction = Decoder(16, window, ip=offset).decode()
        assert not instruction.is_invalid and instruction.len == translated["count"]
        assert window[:instruction.len].hex() == translated["hex"], (offset, left, right)
        matched.append((offset, window[:instruction.len]))
    return matched


def test_native_dosbox_qemu_smc_translation_bound_bytes_and_context(paired_runtime, tmp_path, record_property):
    qemu = _qemu_trace(paired_runtime, tmp_path, program=SMC_PROGRAM,
                       breakpoint_ip=0x10b, stop_ip=0x10b,
                       expected_guest_code=SMC_PATCHED_PROGRAM)
    dosbox = _dosbox_trace(paired_runtime, tmp_path, program=SMC_PROGRAM,
                           breakpoint_ip=0x10b, stop_ip=0x10b,
                           expected_guest_code=SMC_PATCHED_PROGRAM)
    _assert_smc_dispatches(qemu)
    assert [_event_offset(event) for event in dosbox["events"]] == SMC_EXPECTED_OFFSETS
    assert qemu["code"] == dosbox["code"]
    assert qemu["source_sha256"] == dosbox["source_sha256"]
    assert dosbox["stopped"].get("event_count") == len(SMC_EXPECTED_OFFSETS)
    _record_pair(record_property, qemu, dosbox, SMC_EXPECTED_OFFSETS, SMC_TRANSLATED_BYTES)
