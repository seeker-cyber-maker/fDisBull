"""Rust-DOS machine state and mounted file checks."""

import hashlib
import json
import tempfile
import uuid
from pathlib import Path

from .anchor_stones import AnchorStoneSessionMixin
from .rust_dos_edits import _GENERAL, _edit_address, _word
from .rust_dos_probe import RustDOSProbeError, RustDOSStateConflict


class RustDOSCheckpointsMixin(AnchorStoneSessionMixin):
    def _checked_drive(self, reply):
        # Native headers expose a count. Paths and hashes remain in the state.
        header = reply.get("header")
        media = header.get("media") if isinstance(header, dict) else None
        if isinstance(media, list):
            for drive in media:
                if (isinstance(drive, dict) and drive.get("drive") == "C"
                        and drive.get("folder") == str(self.game_dir)
                        and type(drive.get("files_recorded")) is int
                        and drive["files_recorded"] > 0):
                    return {"drive": "C", "files_recorded": drive["files_recorded"]}
        raise RustDOSProbeError("Rust-DOS checkpoint lacks a file record for the mounted game directory")

    def save_state(self, name="checkpoint.sav", *, max_bytes=None):
        from .external_files import _file_name

        _file_name(name)
        if getattr(self, "_keyboard_leases", {}):
            raise ValueError("Release held keys before saving a checkpoint")
        if getattr(self, "_mouse_leases", {}):
            raise ValueError("Release held mouse buttons before saving a checkpoint")
        if max_bytes is not None and (type(max_bytes) is not int or not 1 <= max_bytes <= 256 * 1024 * 1024):
            raise ValueError("max_bytes must be between 1 and 256 MiB")
        with tempfile.TemporaryDirectory(prefix="fdisbull-rust-dos-state-") as directory:
            path = Path(directory) / "state.sav"
            reply = self.probe.save_state(path)
            if reply.get("saved") != str(path) or reply.get("error"):
                raise RustDOSProbeError("Rust-DOS did not confirm the checkpoint save")
            media = self._checked_drive(reply)
            with path.open("rb") as stream:
                data = stream.read() if max_bytes is None else stream.read(max_bytes + 1)
        if not data:
            raise RustDOSProbeError("Rust-DOS returned an empty checkpoint")
        if max_bytes is not None and len(data) > max_bytes:
            raise ValueError("rust-dos state exceeds the byte budget")
        metadata = {**self.metadata, "format": "rust-dos-native",
                    "disk_restore": False, "check_files": True, "mounted_files": media,
                    "checkpoint_scope": "Rust-DOS machine state with mounted file checks. Disk contents stay external."}
        if getattr(self, "_state_provenance", None):
            metadata["derivation"] = self._state_provenance
        return self._artifact(name, "state", data, metadata)

    def load_state(self, artifact, *, expected_sha256=None):
        project = self.project
        if not hasattr(project, "db"):
            raise ValueError("state loading needs a project database")
        row = project.db.execute(
            """SELECT a.*,r.version FROM debug_artifacts a
               JOIN debug_runs r ON r.id=a.run WHERE a.id=?""", (artifact,)
        ).fetchone()
        if row is None or row["kind"] != "state" or row["version"] != self.version["id"]:
            raise ValueError("State must belong to the selected project version")
        metadata = json.loads(row["metadata"])
        if not isinstance(metadata, dict) or metadata.get("format") != "rust-dos-native":
            raise ValueError("Expected a Rust-DOS native checkpoint")
        for key in ("backend", "source_sha256", "version_sha256", "emulator_sha256",
                    "runtime_profile", "target", "game_dir"):
            if metadata.get(key) != self.metadata[key]:
                raise ValueError(f"Rust-DOS checkpoint identity mismatch: {key}")
        data = bytes(row["data"])
        if not data or hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise ValueError("Stored state hash mismatch")
        if expected_sha256 is not None and row["sha256"] != expected_sha256:
            raise ValueError("Rust-DOS checkpoint changed before fork")
        # Strict loads of old saves can succeed with "unchecked" AFTER
        # changing the machine. Require save-time evidence before dispatch.
        media = metadata.get("mounted_files")
        if (metadata.get("check_files") is not True or not isinstance(media, dict)
                or media.get("drive") != "C" or type(media.get("files_recorded")) is not int
                or media["files_recorded"] <= 0):
            raise ValueError("Rust-DOS checkpoint has no mounted file evidence. Save a new checkpoint")
        with tempfile.TemporaryDirectory(prefix="fdisbull-rust-dos-state-") as directory:
            path = Path(directory) / "state.sav"
            path.write_bytes(data)
            try:
                result = self.probe.load_state(path, strict_match=True)
                if self._checked_drive(result) != media or result.get("differences"):
                    raise RustDOSProbeError("Rust-DOS checkpoint file evidence mismatch")
                # Native restore clears breakpoints, watchpoints and remote input.
                # Do not send releases from the previous timeline into the new one.
                self._runtime_epoch = uuid.uuid4().hex
                self._keyboard_leases = {}
                self._input_ops = {}
                self._mouse_leases = {}
                self.probe.arm_exit_stop()
            except RustDOSStateConflict:
                raise
            except BaseException as error:
                self._close_after_error(error)
                raise
        result.update(run=self.run_id, backend="rust-dos", artifact=artifact, disk_restore=False,
                      check_files=True, mounted_files=media, program_exit_armed=True,
                      breakpoints_cleared=True, input_leases_cleared=True)
        self._event("load-state", result)
        return result


def state_info(row, data, metadata):
    """Inspect the v1 slot envelope without inflating RAM or exposing its file list."""
    if metadata.get("backend") != "rust-dos" or not data.startswith(b"RDOSSTAT\x01\x00"):
        raise ValueError("Expected a Rust-DOS native checkpoint in slot format 1")
    header_end = 14 + int.from_bytes(data[10:14], "little")
    thumbnail = int.from_bytes(data[header_end:header_end + 4], "little")
    payload = header_end + 4 + thumbnail
    if payload >= len(data):
        raise ValueError("Truncated Rust-DOS checkpoint")
    header = json.loads(data[14:header_end])
    if not isinstance(header, dict):
        raise ValueError("Invalid Rust-DOS checkpoint header")
    deterministic = header.get("deterministic") is not None
    profile = "rust-dos-deterministic-v1" if deterministic else "rust-dos-debug-v1"
    if (metadata.get("runtime_profile") != profile
            or metadata.get("deterministic", False) is not deterministic):
        raise ValueError("Rust-DOS checkpoint runtime profile mismatch")
    return {
        "artifact": row["id"], "version": row["version"], "sha256": row["sha256"],
        "size": len(data), "metadata": metadata, "disk_restore": False,
        "deterministic": deterministic, "slot_format": 1,
        "header": {key: header.get(key) for key in (
            "version", "program", "saved", "memsize", "emulated_ns", "deterministic")},
        "thumbnail_bytes": thumbnail, "compressed_state_bytes": len(data) - payload,
    }


def validate_edits(memory, registers):
    from .debug_state import validate_edits as validate_dos_edits

    validate_dos_edits(memory, {})
    for edit in memory:
        address = edit["address"]
        if isinstance(address, dict):
            keys = {"space", "offset", "segment"} if address.get("space") == "segmented" else {"space", "offset"}
            if set(address) != keys or edit.get("cs") is not None:
                raise ValueError("Specify a single Rust-DOS runtime address without static cs")
    for name, change in registers.items():
        if name not in _GENERAL or not isinstance(change, dict) or set(change) != {"expected", "value"}:
            raise ValueError("Rust-DOS forks accept expected/value edits to ax, bx, cx, dx, si and di")
        _word(change["expected"])
        _word(change["value"])


def apply_edits(debug, memory, registers):
    """Check the complete plan before changing an isolated paused guest."""
    start = debug._raw_status()
    if memory:
        # Linear alias checks only prove disjoint RAM in an unpaged guest.
        debug._search_paused()
    _, snapshot = debug._edit_context()
    for name, change in registers.items():
        if _word(snapshot[name]) != _word(change["expected"]):
            raise ValueError(f"State register edit expected value mismatch: {name}")
    plans = []
    ranges = []
    for edit in memory:
        size = len(edit["expected_hex"]) // 2
        address = edit["address"]
        if edit.get("cs") is not None:
            linear, selector = debug.project._dos_parse_address(address, edit["cs"])
            address = f"{selector:04X}:{linear - selector * 16:04X}"
        _, runtime = _edit_address(debug, address, size)
        linear = int(runtime.get("segment", "0"), 16) * 16 + int(runtime["offset"], 16)
        if any(linear < hi and lo < linear + size for lo, hi in ranges):
            raise ValueError("State memory edit ranges overlap")
        ranges.append((linear, linear + size))
        before = debug.memory(runtime, length=size)["hex"]
        if before != edit["expected_hex"].lower():
            raise ValueError(f"State memory edit expected bytes mismatch at {linear:#x}")
        plans.append((runtime, before, edit["data_hex"]))

    evidence = {"memory": [], "registers": []}
    for runtime, before, data in plans:
        result = debug.write_memory(runtime, data, expected_hex=before)
        evidence["memory"].append({
            "address": result["address"], "project_address": debug.project_address(runtime),
            "before_hex": before, "after_hex": result["after_hex"], "verified": True,
        })
    if registers:
        result = debug.write_registers(registers)
        for name in sorted(registers):
            evidence["registers"].append({
                "register": name, "before": hex(_word(result["before"][name])),
                "after": hex(_word(result["after"][name])), "verified": True,
            })
    end = debug._raw_status()
    if (end.get("paused") is not True or type(start.get("icount")) is not int
            or start["icount"] != end.get("icount") or debug._guest_ns(start) != debug._guest_ns(end)):
        raise RustDOSProbeError("Rust-DOS guest execution changed during state edits")
    debug._event("state-edits", evidence)
    return evidence
