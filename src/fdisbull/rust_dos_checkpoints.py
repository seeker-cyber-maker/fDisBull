"""Rust-DOS machine state and mounted file checks."""

import hashlib
import json
import tempfile
import uuid
from pathlib import Path

from .rust_dos_probe import RustDOSProbeError, RustDOSStateConflict


class RustDOSCheckpointsMixin:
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
        return self._artifact(name, "state", data, metadata)

    def load_state(self, artifact):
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
