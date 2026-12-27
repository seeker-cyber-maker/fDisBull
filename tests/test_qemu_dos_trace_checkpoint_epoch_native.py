"""Trace epoch invalidation across hot and cold DOS process restores.

Opt in with FDISBULL_QEMU_TRACE and the standard DOS process checkpoint
inputs. The COM program is authored here; boot media and runtime artifacts
stay in pytest's private temporary directory.
"""
from __future__ import annotations

import hashlib

import pytest

from fdisbull.dosbox_rpc import DebuggerError
from fdisbull.project import Project
from test_qemu_dos_before_fetch_trace_native import (
    _dispatch_digest, _event_offset, _reason, qemu_checkpoint_runtime,
)
from test_qemu_dos_process_native import com_address, launch_options, process_record


PROGRAM = bytes.fromhex("b9010040ebfe")  # MOV CX,1; INC AX; JMP $


def _launch(project, runtime, directory):
    return project.debugger(str(runtime["qemu"]), directory, **launch_options(
        runtime, runtime["disk"], qemu_checkpoint_tool=str(runtime["qemu_img"]),
        boot_timeout_ms=30000))


def _assert_fresh_inc(debug, info, old_epoch=None):
    started = debug.call("trace.start", {"detail": "normal", "instruction_count": 2})
    assert started.get("active") is True, started
    if old_epoch is not None:
        assert started.get("epoch") != old_epoch, started
    assert debug.step(timeout_ms=5000)["outcome"] == "step"
    page = debug.call("trace.read", {"cursor": None, "limit": 4})
    events = page["events"]
    assert len(events) == 1, page
    event = events[0]
    assert _event_offset(event, runtime_base=com_address(info, 0x100)) == 0x103, event
    native = event["native"]
    assert native["origin"] == "tcg-dispatch", event
    assert native["code-bytes-valid"] is True, event
    assert native["code-bytes"] == "40", event
    assert native["code-byte-count"] == 1, event
    assert native["code-bytes-source"] == "translated-tb", event
    assert native["code-bits"] == 16 and native["x86-context-valid"] is True, event
    runtime_base = com_address(info, 0x100)
    assert native["cs-base"] == runtime_base - 0x100, event
    assert native["cs-selector"] == (runtime_base - 0x100) // 16, event
    assert event["fetch_context"]["translated_bytes"] == dict(
        valid=True, hex="40", count=1, source="translated-tb", unavailable_reason=None)
    assert event["fetch_context"]["x86"]["valid"] is True
    assert page.get("epoch") == started.get("epoch"), page
    stopped = debug.call("trace.stop")
    assert stopped.get("active") is False, stopped
    return started, page, stopped


def _record_pages(record_property, phase, info, pages, stopped=None):
    def emit(name, value):
        record_property(phase + "_" + name, value)

    base = com_address(info, 0x100)
    events = [event for page in pages for event in page["events"]]
    emit("offsets_hex", ",".join(f"{_event_offset(e, runtime_base=base):x}" for e in events))
    emit("sequences", ",".join(str(e["sequence"]) for e in events))
    emit("page_sizes", ",".join(str(len(page["events"])) for page in pages))
    emit("page_reasons", ",".join(_reason(page) for page in pages))
    emit("dispatch_sha256", _dispatch_digest(events, base))
    observed = [bytes.fromhex(e["native"]["code-bytes"]) for e in events
                if e["native"]["code-bytes-valid"]]
    emit("translated_count", len(observed))
    if observed:
        emit("translated_bytes_sha256", hashlib.sha256(b"".join(observed)).hexdigest())
    emit("captured_count", pages[-1]["captured_count"])
    emit("trace_version", pages[-1]["trace_version"])
    if stopped is not None:
        emit("inactive", stopped["active"] is False)
        emit("event_count", stopped["event_count"])
        emit("dropped_count", stopped["dropped_count"])
        emit("producer_stop_reason", _reason(stopped))


def test_checkpoint_restore_invalidates_trace_cursor_and_rearms_fresh_epoch(
        qemu_checkpoint_runtime, tmp_path, record_property):
    runtime = qemu_checkpoint_runtime
    source = tmp_path / "TRACE-CHECKPOINT.COM"
    source.write_bytes(PROGRAM)
    source_sha = hashlib.sha256(PROGRAM).hexdigest()
    database = tmp_path / "trace-checkpoint.fdb"
    artifact = None
    old_epoch = None

    with Project.create(database, source, image="com") as project:
        hot_dir = tmp_path / "hot"
        hot_dir.mkdir()
        (hot_dir / source.name).write_bytes(PROGRAM)
        with _launch(project, runtime, hot_dir) as debug:
            info = process_record(debug)
            initial = debug.breakpoint(com_address(info, 0x103))
            first = debug.call("trace.start", {"detail": "normal", "instruction_count": 8})
            old_epoch = first["epoch"]
            run = debug.run(timeout_ms=10000)
            assert run["outcome"] == "breakpoint", run
            assert initial["breakpoint_id"] in run["session"]["stop_reason"]["breakpoint_ids"]
            revision = debug.call("session.status")["state_revision"]
            first_page = debug.call("trace.read", {"cursor": None, "limit": 1})
            assert debug.call("session.status")["state_revision"] == revision
            assert len(first_page["events"]) == 1 and first_page["next_cursor"], first_page
            old_cursor = first_page["next_cursor"]
            debug.delete_breakpoint(initial["breakpoint_id"])
            before_save = debug.call("trace.read", {"cursor": old_cursor, "limit": 4})
            assert len(before_save["events"]) == 1, before_save
            assert before_save["events"][0]["native"]["origin"] == "breakpoint-pre-dispatch"
            saved = debug.save_state()
            artifact = saved["artifact"]
            after_save = debug.call("trace.read", {"cursor": old_cursor, "limit": 4})
            assert after_save["epoch"] == old_epoch, after_save
            assert after_save["events"] == before_save["events"], after_save
            assert after_save["captured_count"] == before_save["captured_count"], after_save
            restore = debug.load_state(artifact)
            assert restore["source_binding_restored"] is True, restore
            restored_info = process_record(debug)
            assert restored_info["capture_epoch"] != info["capture_epoch"]
            assert bytes.fromhex(debug.memory(
                com_address(restored_info, 0x100), length=len(PROGRAM), space="physical")["hex"]) == PROGRAM
            with pytest.raises(DebuggerError, match="invalidated by machine replacement") as hot_replacement:
                debug.call("trace.read", {"cursor": old_cursor, "limit": 4})
            fresh, hot_page, hot_stop = _assert_fresh_inc(debug, restored_info, old_epoch)
            assert fresh["epoch"] != first["epoch"]
            with pytest.raises(DebuggerError, match="another capture epoch") as hot_rearmed:
                debug.call("trace.read", {"cursor": old_cursor, "limit": 4})

        # An independent owner loading the same artifact starts with no trace
        # primed in host memory; it must still arm and capture the restored COM.
        cold_dir = tmp_path / "cold"
        cold_dir.mkdir()
        (cold_dir / source.name).write_bytes(PROGRAM)
        with _launch(project, runtime, cold_dir) as cold:
            cold.load_state(artifact)
            cold_info = process_record(cold)
            assert bytes.fromhex(cold.memory(
                com_address(cold_info, 0x100), length=len(PROGRAM), space="physical")["hex"]) == PROGRAM
            current, cold_page, cold_stop = _assert_fresh_inc(cold, cold_info)
            root = cold.rewind_start(max_steps=2, timeout_ms=60000)
            assert root["valid"] and root["cursor"]
            revision = cold.call("session.status")["state_revision"]
            replay = cold.call("trace.read", {"cursor": current["cursor"], "limit": 2})
            assert replay["events"][0]["native"]["code-bytes"] == "40"
            with pytest.raises(DebuggerError, match="another capture epoch") as cold_prior:
                cold.call("trace.read", {"cursor": old_cursor, "limit": 4})
            live = cold.rewind_status()
            assert live["valid"] and live["cursor"] == root["cursor"], live.get("invalid_reason")
            assert cold.call("session.status")["state_revision"] == revision

    assert source.read_bytes() == PROGRAM
    assert hashlib.sha256(source.read_bytes()).hexdigest() == source_sha

    for tool in ("qemu", "qemu_img"):
        record_property(tool + "_executable_sha256", hashlib.sha256(runtime[tool].read_bytes()).hexdigest())
    record_property("source_sha256", source_sha)
    record_property("initial_cpu_stop", run["outcome"])
    _record_pages(record_property, "initial", info, [first_page, before_save])
    _record_pages(record_property, "after_save", info, [after_save])
    _record_pages(record_property, "hot", restored_info, [hot_page], hot_stop)
    _record_pages(record_property, "cold", cold_info, [cold_page], cold_stop)
    _record_pages(record_property, "cold_replay", cold_info, [replay])
    record_property("save_retained_epoch", after_save["epoch"] == old_epoch)
    record_property("save_retained_events", after_save["events"] == before_save["events"])
    record_property("hot_process_epoch_changed", restored_info["capture_epoch"] != info["capture_epoch"])
    record_property("hot_trace_epoch_changed", fresh["epoch"] != old_epoch)
    record_property("cold_replay_matches", replay["events"] == cold_page["events"])
    record_property("cold_rewind_cursor_unchanged", live["cursor"] == root["cursor"])
    record_property("hot_replacement_cursor_refused", isinstance(hot_replacement.value, DebuggerError))
    record_property("hot_rearmed_cursor_refused", isinstance(hot_rearmed.value, DebuggerError))
    record_property("cold_prior_cursor_refused", isinstance(cold_prior.value, DebuggerError))
