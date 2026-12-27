"""Check that a DOS process identity survives layers and restore in the right order.

The host tests use real project layers and a small recording double for the native
RPC. The separately selected native test requires an explicitly chosen executable.
"""
import base64
import hashlib
import json
import os
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from fdisbull.code_layers import LayerSessionMixin
from fdisbull.debugger import DebugSession
from fdisbull.dosbox_rpc import DebuggerError
from fdisbull.project import Project


# MOV AX,4C11h / INT 21h exits with 17. A RAM patch supplies 51 and the
# instruction fetch overlay supplies 42. Only the fetch view should execute.
PROGRAM = bytes.fromhex("b8114ccd21")
OFFSET = "1000:0101"
CAPABILITY = "normal_core_real_mode_guarded_fetch_v1"


def digest(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def project_files(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    binary = game / "LTEST.COM"
    binary.write_bytes(PROGRAM)
    database = tmp_path / "layers.fdb"
    with Project.create(database, binary, image="com") as project:
        project.analyze(max_instructions=12)

        def patch(name, kind, value):
            return project.debug_layer(name, kind=kind, patches=[
                {"address": OFFSET, "expected_hex": "11", "data_hex": value}
            ])["layer"]

        stack = [patch("visible", "ram", "33"), patch("fetch", "execute", "2a")]
        competing = patch("competing", "execute", "55")
    return database, game, stack, competing


class HostSession(LayerSessionMixin):
    """One process lifetime with conventional RAM and a separate fetch view."""

    static_base = 0x10100
    delta = 0x1000
    run_id = "host"

    def __init__(self, project, *, confirmation=True, reject_stack=False):
        self.project = project
        self.version = project.version()
        self.closed = False
        self.confirmation = confirmation
        self.reject_stack = reject_stack
        self.calls = []
        self.ram = bytearray(PROGRAM)
        self.overlay = {}
        self.generation = 0
        self.metadata = dict(source_sha256=digest(PROGRAM), version_sha256=digest(PROGRAM),
                             emulator_sha256="recording-double", runtime_load_segment=0x1100,
                             runtime_profile="dos", game_dir="fixture")
        self.rpc = SimpleNamespace(lock=threading.RLock(), capabilities={
            "save_states": True, "code_layers": CAPABILITY, "frame_timeline": True})

    def registers(self):
        return {"cpu_mode": "real", "general": {}, "segments": {"ds": "0x1100"},
                "instruction_pointer": 0x100, "flags": 0}

    def _disk_manifest(self):
        return []

    def _invalidate_runtime_bindings(self):
        pass

    def _event(self, *_args):
        pass

    def close(self):
        self.closed = True

    def call(self, method, params=None):
        assert not self.closed
        self.calls.append(method)
        if method == "state.get_registers":
            return self.registers()
        if method == "input.mouse.state":
            return {"mouse": {}}
        if method == "state.save":
            Path(params["path"]).write_bytes(self.ram)
            return {"dos_process_identity": {"psp": 0x1100, "sha256": digest(self.ram)},
                    "frame_keys": ["a"]}
        if method == "state.load":
            self.ram[:] = Path(params["path"]).read_bytes()
            self.overlay.clear()
            self.generation += 1
            self.load_params = dict(params)
            reply = {"frame_keys": list(params["frame_keys"])}
            if self.confirmation is not None:
                reply["dos_process_identity_bound"] = self.confirmation
            return reply
        if method == "memory.read":
            start = int(params["address"]["offset"], 16) - self.static_base - self.delta
            indexes = range(start, start + params["length"])
            assert 0 <= start < indexes.stop <= len(self.ram)
            view = self.overlay if params["view"] == "execute" else {}
            data = bytes(view.get(i, self.ram[i]) for i in indexes)
            return {"data_base64": base64.b64encode(data).decode(),
                    "sha256": digest(data), "layer_generation": self.generation}
        if method == "layers.configure":
            if self.reject_stack:
                raise DebuggerError("LAYER_PRECONDITION_FAILED")
            self.overlay.clear()
            for kind in ("ram", "execute"):
                for chunk in params[kind]:
                    assert chunk["address"] == self.static_base + self.delta + 1
                    assert base64.b64decode(chunk["before"], validate=True) == self.ram[1:2]
                    after = base64.b64decode(chunk["after"], validate=True)
                    assert len(after) == 1
                    if kind == "ram":
                        self.ram[1] = after[0]
                    else:
                        self.overlay[1] = after[0]
            self.generation += 1
            return {"generation": self.generation}
        raise AssertionError(method)


def host_checkpoint(project, stack):
    source = HostSession(project)
    source.layers(stack)
    saved = DebugSession._capture_native_checkpoint(source)
    assert saved["metadata"]["code_layers"] == {
        "active": stack, "ram_base": {"0x10101": 17}, "ram_applied": {"0x10101": 51}}
    assert saved["metadata"]["dos_process_identity"] == {
        "psp": 0x1100, "sha256": digest(saved["data"])}
    assert saved["metadata"]["frame_keys"] == ["a"]
    return saved


def test_host_restore_stacked_layers_after_confirming_process_and_frame_keys(project_files):
    database, _, stack, competing = project_files
    with Project(database) as project:
        saved = host_checkpoint(project, stack)
    with Project(database) as project:
        restored = HostSession(project)
        restored.layers([competing])
        restored.calls.clear()
        reply = DebugSession._restore_native_checkpoint(restored, saved)
        assert reply["dos_process_identity_bound"] is True
        assert restored.load_params["dos_process_identity"] == saved["metadata"]["dos_process_identity"]
        assert restored.load_params["frame_keys"] == ["a"]
        assert restored.calls[0] == "state.load"
        assert restored.calls.count("layers.configure") == 1
        assert restored.layers()["active"] == stack
        assert restored._view(OFFSET, length=1, view="ram")["hex"] == "33"
        assert restored._view(OFFSET, length=1, view="execute")["hex"] == "2a"
        restored.layers([])
        assert bytes(restored.ram) == PROGRAM and restored.overlay == {}


@pytest.mark.parametrize("confirmation", [False, None])
def test_host_refused_identity_prevents_layer_replay(project_files, confirmation):
    database, _, stack, _ = project_files
    with Project(database) as project:
        saved = host_checkpoint(project, stack)
        restored = HostSession(project, confirmation=confirmation)
        with pytest.raises(DebuggerError, match="did not confirm"):
            DebugSession._restore_native_checkpoint(restored, saved)
        assert restored.closed
        assert restored.calls == ["state.load"]


def test_host_layer_failure_after_confirmed_identity_retires_session(project_files):
    database, _, stack, _ = project_files
    with Project(database) as project:
        saved = host_checkpoint(project, stack)
        restored = HostSession(project, reject_stack=True)
        with pytest.raises(DebuggerError, match="LAYER_PRECONDITION_FAILED"):
            DebugSession._restore_native_checkpoint(restored, saved)
        assert restored.closed
        assert restored.calls[0] == "state.load"
        assert restored.calls[-1] == "layers.configure"


@pytest.mark.skipif(os.environ.get("FDISBULL_REQUIRE_COLD_DOS_GUEST_EXIT_IDENTITY") != "1",
                    reason="Requires an explicitly selected native identity check")
def test_native_cold_restore_clears_foreign_layers_and_exits_with_saved_fetch_byte(project_files):
    from native_fixture import prepare_native_fixture

    backend = Path(os.environ["FDISBULL_DOSBOX"]).resolve(strict=True)
    assert backend.is_file() and os.access(backend, os.X_OK)
    database, game, stack, competing = project_files
    with Project(database) as project, project.debugger(backend, game, backend="dosbox") as first:
        assert first.rpc.capabilities.get("code_layers") == CAPABILITY
        prepare_native_fixture(first)
        psp = int(first.registers()["segments"]["ds"], 16)
        plain = first.save_state("plain.sav")
        first.layers(stack)
        stacked = first.save_state("stack.sav")
        row = project.db.execute("SELECT metadata,sha256 FROM debug_artifacts WHERE id=?",
                                 (stacked["artifact"],)).fetchone()
        metadata = json.loads(row["metadata"])
        assert metadata["dos_process_identity"] == {"psp": psp, "sha256": row["sha256"]}
        assert metadata["code_layers"] == {
            "active": stack, "ram_base": {"0x10101": 17}, "ram_applied": {"0x10101": 51}}
        first_process = first.rpc.process
    assert first_process.poll() is not None
    with Project(database) as project, project.debugger(backend, game, backend="dosbox") as second:
        second_process = second.rpc.process
        second.layers([competing])
        assert second.code(OFFSET, length=1, view="execute")["hex"] == "55"
        restored = second.load_state(plain["artifact"])
        assert restored["dos_process_identity_bound"] is True
        assert second.layers()["active"] == []
        assert second.code(OFFSET, length=1, view="execute")["hex"] == "11"
        second.layers([competing])
        restored = second.load_state(stacked["artifact"])
        assert restored["dos_process_identity_bound"] is True
        assert second.layers()["active"] == stack
        assert second.memory(OFFSET, length=1)["hex"] == "33"
        assert second.code(OFFSET, length=1, view="execute")["hex"] == "2a"
        result = second.run(timeout_ms=5000, fast_forward=True)
        assert result["outcome"] == "guest_exit", result
        info = result["session"]["stop_reason"]["guest_exit"]
        assert int(info["psp"], 16) == psp and info["requested_exit_code"] == 42
        assert not info["resident"]
    assert second_process.poll() is not None
    assert (game / "LTEST.COM").read_bytes() == PROGRAM
