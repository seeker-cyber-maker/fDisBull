"""Rust-DOS machine state and mounted file checks."""

import hashlib
import json
import tempfile
import uuid
from pathlib import Path

from .anchor_stones import AnchorStoneSessionMixin
from .code_layers import groups
from .rust_dos_edits import _edit_address, register_plan
from .rust_dos_probe import RustDOSProbeError, RustDOSStateConflict
from .rust_dos_boundary import _registers
from .rust_dos_trace import _native_hex
from .rust_dos_transfer import _cache, _extended_system, _identity, _u64


_KBC_V1 = "fdisbull-rust-dos-keyboard-1"
_KBC_V2 = "fdisbull-rust-dos-keyboard-2"


def _keyboard_path(status, kbc):
    # Rust-DOS formats PIC registers as [master, slave] hex bytes. Only the
    # master's IRQ1 bits and vector base concern the keyboard.
    def byte(value):
        return isinstance(value, str) and len(value) == 2 and all(c in "0123456789ABCDEF" for c in value)

    def master(field):
        pair = pic.get(field)
        if not isinstance(pair, list) or len(pair) != 2 or not all(map(byte, pair)):
            raise RustDOSProbeError("Invalid keyboard PIC readback")
        return int(pair[0], 16)

    pic = status.get("pic")
    queued = status.get("keyboard_buffer")  # translated keys outside the BIOS data area
    if (not isinstance(pic, dict) or not _u64(queued)
            or not all(map(byte, kbc["queue"]))
            or any(v is not None and not byte(v) for v in (kbc["output"], kbc["last_keyboard_read"]))):
        raise RustDOSProbeError("Invalid keyboard delivery readback")
    return dict(keyboard_buffer=queued, master_base=master("vectors"),
                irq1={field: bool(master(field) & 2) for field in ("irr", "imr", "isr")})


def _keyboard_binding(probe, receipt, digest, *, version=_KBC_V2):
    """Bind the visible controller state to the save without storing key bytes in metadata."""
    status = probe.status()
    kbc = status.get("kbc") if isinstance(status, dict) else None
    revision = receipt.get("state_seq")
    if (not isinstance(kbc, dict) or not _u64(revision) or not _u64(status.get("state_seq"))
            or status["state_seq"] != revision
            or status.get("paused") is not True or not probe.native_instance
            or status.get("instance") != probe.native_instance
            or type(kbc.get("held")) is not bool or type(kbc.get("irq")) is not bool
            or not isinstance(kbc.get("queue"), list) or "output" not in kbc
            or "last_keyboard_read" not in kbc or "release_at_ticks" not in kbc
            or kbc["release_at_ticks"] is not None and not _u64(kbc["release_at_ticks"])):
        raise RustDOSProbeError("Unconfirmed keyboard controller checkpoint")
    if version == _KBC_V1:
        fields = [digest, kbc]
    elif version == _KBC_V2:
        fields = [digest, kbc, _keyboard_path(status, kbc)]
    else:
        raise RustDOSProbeError("Unknown keyboard binding format")
    payload = json.dumps(fields, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return dict(format=version, sha256=hashlib.sha256(payload.encode()).hexdigest())


def _protected_cpu(probe, receipt):
    """Bind one protected CPU observation to this local native save/load stop.

    Exclude operation and stop IDs from the portable comparison. CS is a
    selector here. The raw guest PC does not identify a DOS project address.
    """
    try:
        status = probe.status()
        mode = status["cpu_mode"]
        if mode in ("real", "v86"):
            if "state_seq" in receipt and status["state_seq"] != receipt["state_seq"]:
                raise RustDOSProbeError("Checkpoint state changed before mode readback")
            return None
        if mode != "protected" or status["paused"] is not True:
            raise RustDOSProbeError("Unconfirmed protected checkpoint mode or pause")
        stop = _identity(receipt)
        raw = probe.registers()
        regs = _registers(raw)
        system = raw["system"]
        segments = {name: _cache(system["segments"][name]) for name in ("cs", "ss", "ds", "es", "fs", "gs")}
        cr0 = _native_hex(raw, "cr0", 8)
        eip = regs["eip"]
        digits = 8 if eip > 0xffff else 4
        ns = status["activity"]["emulated_ns"]
        if (_identity(status) != stop or _identity(raw) != stop or system["mode"] != mode
                or not (cr0 & 1) or regs["eflags"] & 0x20000
                or system["code32"] is not bool(segments["cs"]["attr"] & 0x4000)
                or any(cache["selector"] != regs[name] for name, cache in segments.items())
                or _native_hex(raw, "ip", 4) != eip & 0xffff
                or status["cs_ip"] != f'{regs["cs"]:04X}:{eip:0{digits}X}'
                or not _u64(status["icount"]) or not isinstance(status["program"], str)
                or not _u64(ns) or not _u64(receipt["header"]["emulated_ns"])
                or receipt["header"]["emulated_ns"] != ns):
            raise RustDOSProbeError("Inconsistent protected checkpoint CPU or clock")
        current = probe.status()
        if (_identity(current) != stop or current["paused"] is not True
                or current["activity"]["emulated_ns"] != ns
                or any(current[key] != status[key] for key in ("cpu_mode", "program", "cs_ip", "icount"))):
            raise RustDOSProbeError("Protected checkpoint changed during readback")
        return dict(cpu_mode=mode, program=status["program"], cs_ip=status["cs_ip"],
                    icount=status["icount"], guest_ns=ns, registers=regs, segments=segments,
                    cr0=cr0, paging_enabled=bool(cr0 & 0x80000000), system=_extended_system(system))
    except RustDOSProbeError:
        raise
    except (KeyError, AttributeError, TypeError, ValueError) as error:
        raise RustDOSProbeError("Invalid protected checkpoint observation") from error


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
        checkpoint = self._capture_native_checkpoint(max_bytes=max_bytes)
        return self._artifact(name, "state", checkpoint["data"], checkpoint["metadata"])

    def _check_checkpoint_guards(self):
        if getattr(self, "_spatial_guard_active", False) or getattr(self, "_spatial_guard_failed", False):
            raise ValueError("Cannot change checkpoints during a temporary or unrestored spatial guard")

    def _checkpoint_layer_bytes(self, state):
        """Rebuild the physical view from ordered definitions, never from saved byte maps."""
        if not isinstance(state, dict) or set(state) != {"active", "ram_base", "ram_applied"}:
            raise ValueError("Invalid checkpoint layer metadata")
        active = state["active"]
        if (not isinstance(active, list) or len(active) > 64 or not all(isinstance(i, str) for i in active)
                or len(set(active)) != len(active)):
            raise ValueError("Invalid checkpoint layer stack")
        expected, applied = {}, {}
        count = 0
        for identifier in active:
            layer = self.project.debug_layer_info(identifier)
            if layer["version"] != self.version["id"] or layer["kind"] not in ("ram", "execute"):
                raise ValueError("Incompatible checkpoint layer")
            count += len(layer["patches"])
            if count > 256:
                raise ValueError("Checkpoint layers exceed 256 patches")
            for patch in layer["patches"]:
                before = bytes.fromhex(patch["expected_hex"])
                after = bytes.fromhex(patch["data_hex"])
                if not before or len(before) != len(after):
                    raise ValueError("Invalid checkpoint layer patch")
                start, runtime, _ = self._layer_address(patch["address"], length=len(before))
                if runtime < 0x500:
                    raise ValueError("Checkpoint layer below conventional DOS RAM")
                for address, byte in enumerate(before, start):
                    if expected.setdefault(address, byte) != byte:
                        raise ValueError("Checkpoint layers disagree on base bytes")
                if len(expected) > 65536:
                    raise ValueError("Checkpoint layers exceed 64 KiB")
                if layer["kind"] == "ram":
                    applied.update(enumerate(after, start))
        for key, source in (("ram_base", expected), ("ram_applied", applied)):
            saved = state[key]
            if (not isinstance(saved, dict) or len(saved) != len(applied)
                    or any(type(saved.get(hex(a))) is not int or saved[hex(a)] != source[a] for a in applied)):
                raise ValueError(f"Checkpoint layer {key} disagrees with project definitions")
        # Execute-only patches leave their expected bytes visible in physical RAM.
        return expected | applied

    def _layer_binding(self, native_sha256, active, protected_cpu=None):
        # Native saves contain physical RAM only. Include both project-local
        # identities and definition hashes in stack order, even for an empty
        # stack. Version 2 also binds the protected CPU evidence. The digest
        # checks consistency only. It does not authenticate the metadata.
        layers = [(key, self.project.debug_layer_info(key)["sha256"]) for key in active]
        fields = [native_sha256, layers]
        if protected_cpu is not None:
            fields.append(protected_cpu)
        payload = json.dumps(fields, separators=(",", ":"), sort_keys=True, allow_nan=False).encode("utf-8")
        version = 2 if protected_cpu is not None else 1
        return dict(format=f"fdisbull-rust-dos-layer-binding-{version}", sha256=hashlib.sha256(payload).hexdigest())

    def _checked_layer_snapshot(self):
        state = self._layer_state()
        physical = self._checkpoint_layer_bytes(state)
        initial = self._search_paused()
        for part in groups(physical):
            live = self._view(hex(part[0]), length=len(part), view="ram")
            if bytes.fromhex(live["hex"]) != bytes(physical[a] for a in part):
                raise ValueError("Checkpoint layer RAM changed. Clear layers with conflict='keep_changed' before saving")
        if self._search_paused() != initial:
            raise ValueError("Guest changed during checkpoint layer validation")
        return state

    def _capture_native_checkpoint(self, *, max_bytes=None):
        self._check_checkpoint_guards()
        if getattr(self, "_keyboard_leases", {}):
            raise ValueError("Release held keys before saving a checkpoint")
        if getattr(self, "_mouse_leases", {}):
            raise ValueError("Release held mouse buttons before saving a checkpoint")
        if max_bytes is not None and (type(max_bytes) is not int or not 1 <= max_bytes <= 256 * 1024 * 1024):
            raise ValueError("max_bytes must be between 1 and 256 MiB")
        layers = self._checked_layer_snapshot() if getattr(self, "_layers", None) else None
        with tempfile.TemporaryDirectory(prefix="fdisbull-rust-dos-state-") as directory:
            path = Path(directory) / "state.sav"
            reply = self.probe.save_state(path)
            if reply.get("saved") != str(path) or reply.get("error"):
                raise RustDOSProbeError("Rust-DOS did not confirm the checkpoint save")
            media = self._checked_drive(reply)
            protected_cpu = _protected_cpu(self.probe, reply)
            if protected_cpu is not None and layers is not None:
                raise RustDOSProbeError("Protected checkpoints cannot retain DOS layers")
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
        if layers is not None:
            metadata["layer_state"] = layers
        digest = hashlib.sha256(data).hexdigest()
        if "kbc_delivery_v1" in getattr(self, "_native_features", ()):
            metadata["keyboard_binding"] = _keyboard_binding(self.probe, reply, digest)
        if protected_cpu is not None:
            metadata["protected_cpu"] = protected_cpu
        metadata["layer_binding"] = self._layer_binding(digest, layers["active"] if layers else [], protected_cpu)
        return dict(data=data, sha256=digest, metadata=metadata,
                    version=self.version["id"], size=len(data))

    def load_state(self, artifact, *, expected_sha256=None, expected_layers=None):
        project = self.project
        if not hasattr(project, "db"):
            raise ValueError("state loading needs a project database")
        row = project.db.execute(
            """SELECT a.*,r.version FROM debug_artifacts a
               JOIN debug_runs r ON r.id=a.run WHERE a.id=?""", (artifact,)
        ).fetchone()
        if row is None or row["kind"] != "state" or row["version"] != self.version["id"]:
            raise ValueError("State must belong to the selected project version")
        if expected_sha256 is not None and row["sha256"] != expected_sha256:
            raise ValueError("Rust-DOS checkpoint changed before fork")
        checkpoint = dict(data=bytes(row["data"]), sha256=row["sha256"],
                          version=row["version"], metadata=json.loads(row["metadata"]))
        result = self._restore_native_checkpoint(checkpoint, expected_layers=expected_layers)
        result.update(artifact=artifact)
        self._event("load-state", result)
        return result

    def _restore_native_checkpoint(self, checkpoint, *, expected_layers=None):
        self._check_checkpoint_guards()
        if checkpoint.get("version") != self.version["id"]:
            raise ValueError("State must belong to the selected project version")
        metadata = checkpoint["metadata"]
        if not isinstance(metadata, dict) or metadata.get("format") != "rust-dos-native":
            raise ValueError("Expected a Rust-DOS native checkpoint")
        for key in ("backend", "source_sha256", "version_sha256", "emulator_sha256",
                    "runtime_profile", "target", "game_dir"):
            if metadata.get(key) != self.metadata[key]:
                raise ValueError(f"Rust-DOS checkpoint identity mismatch: {key}")
        for key, default in (("arguments", []), ("guest_dir", None)):
            if metadata.get(key, default) != self.metadata.get(key, default):
                raise ValueError(f"Rust-DOS checkpoint identity mismatch: {key}")
        if metadata.get("real_mode", False) is not self.metadata.get("real_mode", False):
            raise ValueError("Rust-DOS checkpoint identity mismatch: real_mode")
        if metadata.get("native_extensions", False) is not self.metadata.get("native_extensions", False):
            raise ValueError("Rust-DOS checkpoint identity mismatch: native_extensions")
        data = checkpoint["data"]
        if not data or hashlib.sha256(data).hexdigest() != checkpoint["sha256"]:
            raise ValueError("Stored state hash mismatch")
        keyboard = metadata.get("keyboard_binding")
        if "kbc_delivery_v1" in getattr(self, "_native_features", ()):
            if (not isinstance(keyboard, dict) or keyboard.get("format") not in (_KBC_V1, _KBC_V2)
                    or not isinstance(keyboard.get("sha256"), str) or len(keyboard["sha256"]) != 64):
                raise ValueError("Missing keyboard controller binding for the selected Rust-DOS profile")
        elif keyboard is not None:
            raise ValueError("Keyboard controller checkpoint requires the matching Rust-DOS profile")
        # Strict loads of old saves can succeed with "unchecked" AFTER
        # changing the machine. Require save-time evidence before dispatch.
        media = metadata.get("mounted_files")
        if (metadata.get("check_files") is not True or not isinstance(media, dict)
                or media.get("drive") != "C" or type(media.get("files_recorded")) is not int
                or media["files_recorded"] <= 0):
            raise ValueError("Rust-DOS checkpoint has no mounted file evidence. Save a new checkpoint")
        if "layer_state" in metadata:
            self._checkpoint_layer_bytes(metadata["layer_state"])
        active = metadata.get("layer_state", {}).get("active", [])
        if expected_layers is not None and active != expected_layers:
            raise ValueError("Rust-DOS checkpoint layer order differs from expected_layers")
        protected_cpu = metadata.get("protected_cpu")
        if "protected_cpu" in metadata and (
                not isinstance(protected_cpu, dict) or protected_cpu.get("cpu_mode") != "protected"
                or "layer_binding" not in metadata or "layer_state" in metadata):
            raise ValueError("Invalid protected CPU binding or DOS layers on protected checkpoint")
        binding = "legacy-unbound"
        if "layer_binding" in metadata:
            if metadata["layer_binding"] != self._layer_binding(checkpoint["sha256"], active, protected_cpu):
                raise ValueError("Rust-DOS checkpoint layer binding mismatch")
            binding = "matched"
        elif active and expected_layers is None:
            # Native RAM cannot identify the order of execute-only layers.
            # A legacy experiment records its order outside the checkpoint.
            raise ValueError("Legacy Rust-DOS checkpoint with active layers requires independent expected_layers")
        with self._cpu_delta_full_load(), tempfile.TemporaryDirectory(prefix="fdisbull-rust-dos-state-") as directory:
            path = Path(directory) / "state.sav"
            path.write_bytes(data)
            try:
                result = self.probe.load_state(path, strict_match=True)
                if self._checked_drive(result) != media or result.get("differences"):
                    raise RustDOSProbeError("Rust-DOS checkpoint file evidence mismatch")
                observed = _protected_cpu(self.probe, result)
                if keyboard is not None:
                    version = keyboard["format"]
                    if _keyboard_binding(self.probe, result, checkpoint["sha256"], version=version) != keyboard:
                        raise RustDOSProbeError("Keyboard controller readback mismatch")
                    result["keyboard_delivery_readback"] = "matched"
                    result["keyboard_delivery_format"] = version
                if protected_cpu is not None and observed != protected_cpu:
                    raise RustDOSProbeError("Protected checkpoint CPU readback mismatch")
                if observed is not None:
                    if active:
                        raise RustDOSProbeError("Protected checkpoint cannot restore DOS layers")
                    result.update(protected_cpu=observed,
                                  protected_cpu_readback="matched" if protected_cpu else "legacy-unverified")
                # Native restore clears breakpoints, watchpoints and remote input.
                # Do not send releases from the previous timeline into the new one.
                self._runtime_epoch = uuid.uuid4().hex
                if hasattr(self, "_le_mapping"):
                    self._le_mapping = None
                # Server-side caller marks and point identities do not
                # survive a successful load, even at the identical PC.
                self._z_observed = {}
                self._z_point_owners = {}
                self._z_near_landing = self._z_near_watch_stop = None
                self._keyboard_leases = {}
                self._input_ops = {}
                self._frame_input_ops = []
                self._frame_pending_ops = []
                self._tap_owners = {}
                self._mouse_leases = {}
                self._experiment_breakpoints = {}
                self._hooks = {}
                self._access_points = {}
                self._data_breakpoints = set()
                self._watch_ranges = {}
                self.probe.arm_exit_stop()
                if getattr(self, "_layers", None) or metadata.get("layer_state"):
                    self._restore_layer_state(metadata.get("layer_state", {}))
            except RustDOSStateConflict:
                raise
            except BaseException as error:
                self._close_after_error(error)
                raise
        self._cpu_delta_loaded(metadata.get("delta_experiment"))
        result.update(run=self.run_id, backend="rust-dos", disk_restore=False,
                      check_files=True, mounted_files=media, program_exit_armed=True,
                      breakpoints_cleared=True, input_leases_cleared=True, layer_binding=binding)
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
    real_mode = metadata.get("real_mode", False)
    native_extensions = metadata.get("native_extensions", False)
    if real_mode is True:
        profile += "-real"
    if (type(real_mode) is not bool or type(native_extensions) is not bool
            or metadata.get("runtime_profile") != profile
            or metadata.get("deterministic", False) is not deterministic):
        raise ValueError("Rust-DOS checkpoint runtime profile mismatch")
    return {
        "artifact": row["id"], "version": row["version"], "sha256": row["sha256"],
        "size": len(data), "metadata": metadata, "disk_restore": False,
        "deterministic": deterministic, "real_mode": real_mode, "slot_format": 1,
        "native_extensions": native_extensions,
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
    if registers:
        register_plan(registers)


def apply_edits(debug, memory, registers):
    """Check the complete plan before changing an isolated paused guest."""
    start = debug._raw_status()
    if memory:
        # Linear alias checks only prove disjoint RAM in an unpaged guest.
        debug._search_paused()
    _, snapshot = debug._edit_context()
    expected = register_plan(registers)[0] if registers else {}
    for name, value in expected.items():
        if int(snapshot[name], 16) != value:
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
                "register": name, "before": hex(int(result["before"][name], 16)),
                "after": hex(int(result["after"][name], 16)), "verified": True,
            })
    end = debug._raw_status()
    if (end.get("paused") is not True or type(start.get("icount")) is not int
            or start["icount"] != end.get("icount") or debug._guest_ns(start) != debug._guest_ns(end)):
        raise RustDOSProbeError("Rust-DOS guest execution changed during state edits")
    debug._event("state-edits", evidence)
    return evidence
