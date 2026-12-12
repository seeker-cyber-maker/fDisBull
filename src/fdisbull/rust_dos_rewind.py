"""Live Rust-DOS rewind by verified native steps and immutable checkpoints."""

from copy import deepcopy
import hashlib
import json
import time
import uuid

from .debug_rewind import FORMAT, RewindSessionMixin, _bounded
from .operation_budget import request_deadline
from .rust_dos_boundary import _registers, advance, observe


def _snapshot(boundary):
    # Sequence numbers and the reported stop reason change on a strict load.
    return {k: boundary[k] for k in ("registers", "address", "cpu_mode", "icount", "program",
                                    "execution_bytes", "emulated_ns")}


class RustDOSRewindMixin(RewindSessionMixin):
    """One native trace fetch and its independently observed stop PC per step."""

    def _rewind_native(self):
        if self.closed or not getattr(self, "_history", False):
            raise ValueError("Rust-DOS rewind requires a live project database session")

    def _rewind_stopped(self):
        self._require_native_execution()
        self._require_no_ranges()
        self._require_direct_fetch()
        status = self._raw_status()
        if (status.get("paused") is not True or status.get("quiescent") is not True
                or type(status.get("icount")) is not int or self._mouse_leases
                or getattr(self, "_keyboard_leases", {})):
            raise ValueError("Rust-DOS rewind requires a quiescent paused guest with inputs released")
        boundary = observe(self)
        if boundary["state_seq"] != status.get("state_seq"):
            raise ValueError("Rust-DOS rewind stop changed during readback")
        boundary["emulated_ns"] = self._guest_ns(status)
        return boundary

    def rewind_start(self, max_steps=16, max_bytes=67108864):
        _bounded(max_steps, "max_steps", 1, 128)
        _bounded(max_bytes, "max_bytes", 1, 256 * 1024 * 1024)
        self._rewind_native()
        with self._rewind_owned():
            self._rewind_history = dict(
                id=uuid.uuid4().hex, identity=self._rewind_identity(), valid=True,
                invalid_reason=None, cursor=0, entries=[], captures_used=0,
                state_bytes_used=0, max_steps=max_steps, max_bytes=max_bytes,
                disk_manifest=None, current=_snapshot(self._rewind_stopped()))
        result = self.rewind_status()
        self._event("rewind-start", result)
        return result

    def rewind_status(self):
        return dict(super().rewind_status(), unit="native step between observed PCs",
                    implementation="Rust-DOS checked native checkpoints and one-fetch traces")

    def _rewind_data(self, artifact):
        row = self.project.db.execute(
            """SELECT a.data,a.sha256 FROM debug_artifacts a JOIN debug_runs r ON r.id=a.run
               WHERE a.id=? AND a.kind=? AND a.run=? AND r.version=?""",
            (artifact["artifact"], "state", self.run_id, self.version["id"])).fetchone()
        if (row is None or row["sha256"] != artifact["sha256"]
                or hashlib.sha256(row["data"]).hexdigest() != artifact["sha256"]):
            raise ValueError("Rewind checkpoint identity or hash mismatch")
        return bytes(row["data"])

    def _rewind_capture(self, history, deadline):
        before = self._rewind_stopped()
        if _snapshot(before) != history["current"]:
            raise ValueError("Rust-DOS guest changed outside rewind")
        remaining = history["max_bytes"] - history["state_bytes_used"]
        checkpoint = self.save_state("rewind-before.sav", max_bytes=remaining)
        history["captures_used"] += 1
        history["state_bytes_used"] += checkpoint["size"]
        data = self._rewind_data(checkpoint)
        if len(data) != checkpoint["size"] or len(data) > remaining or not data.startswith(b"RDOSSTAT\x01\x00"):
            raise ValueError("Invalid Rust-DOS rewind checkpoint")
        # Compare only the slot's native media record, never wall-clock save dates.
        header = json.loads(data[14:14 + int.from_bytes(data[10:14], "little")])
        if header.get("emulated_ns") != before["emulated_ns"] or not header.get("media"):
            raise ValueError("Rewind checkpoint has inconsistent clock or missing media")
        manifest = hashlib.sha256(json.dumps(header["media"], sort_keys=True).encode()).hexdigest()
        if history["disk_manifest"] not in (None, manifest):
            raise ValueError("Mounted game files changed during rewind history")
        history["disk_manifest"] = manifest
        budget = int((deadline - time.monotonic()) * 1000)
        if budget < 1:
            raise TimeoutError("Rewind recording budget expired before step")
        step = advance(self, before, timeout_ms=budget, retain=True)
        if step.get("reason") != "step" or not step.get("trace_artifact"):
            raise ValueError("Rewind requires one verified native step")
        after = self._rewind_stopped()
        if (step.get("state_seq") != after["state_seq"]
                or step.get("stop_seq") != after["stop_seq"] or step.get("icount") != after["icount"]
                or _registers(step["registers"]) != after["registers"]):
            raise ValueError("Rewind step and independent CPU readback disagree")
        entry = dict(index=history["cursor"] + 1, before_pc=before["address"],
                     after_pc=after["address"], trace_artifact=step["trace_artifact"],
                     checkpoint={k: checkpoint[k] for k in ("artifact", "sha256", "size")})
        history["entries"][history["cursor"]:] = [dict(entry, snapshot=_snapshot(before))]
        history.update(current=_snapshot(after), cursor=entry["index"])
        return deepcopy(entry)

    def rewind_record(self, count=1, timeout_ms=10000):
        _bounded(count, "count", 1, 128)
        history = self._rewind_require()
        if history["captures_used"] + count > history["max_steps"]:
            raise ValueError("Rewind capture budget exhausted")
        if history["state_bytes_used"] + count > history["max_bytes"]:
            raise ValueError("Rewind state byte budget exhausted")
        started = time.monotonic()
        deadline = request_deadline(self, timeout_ms)
        if self.probe._request_deadline is not None:
            deadline = min(deadline, self.probe._request_deadline)
        with self._rewind_owned(), self.probe.request_budget(deadline):
            try:
                records = [self._rewind_capture(history, deadline) for _ in range(count)]
            except BaseException as error:
                self._rewind_invalidate("record failed: " + type(error).__name__)
                raise
        result = dict(format=FORMAT, run=self.run_id, requested_count=count, recorded_count=len(records),
                      cursor=history["cursor"], records=records, history=self.rewind_status(),
                      host_elapsed_ms=round((time.monotonic() - started) * 1000, 3))
        self._event("rewind-record", result)
        return result

    def rewind(self, count=1):
        _bounded(count, "count", 1, 128)
        history = self._rewind_require()
        target = history["cursor"] - count
        if target < 0:
            raise ValueError("Rewind count exceeds the available past")
        entry = history["entries"][target]
        checkpoint = entry["checkpoint"]
        restored = None
        with self._rewind_owned():
            try:
                if _snapshot(self._rewind_stopped()) != history["current"]:
                    raise ValueError("Rust-DOS guest changed outside rewind")
                restored = self.load_state(checkpoint["artifact"], expected_sha256=checkpoint["sha256"])
                if _snapshot(self._rewind_stopped()) != entry["snapshot"]:
                    raise ValueError("Rewind CPU readback differs from the selected checkpoint")
                history.update(current=entry["snapshot"], cursor=target)
            except BaseException as error:
                try:
                    self._rewind_invalidate("restore failed: " + type(error).__name__)
                finally:
                    if restored is not None:
                        self._close_after_error(error)
                raise
        result = dict(format=FORMAT, run=self.run_id, rewound_count=count, cursor=target,
                      target_checkpoint=deepcopy(checkpoint), restore=restored, history=self.rewind_status())
        self._event("rewind", result)
        return result
