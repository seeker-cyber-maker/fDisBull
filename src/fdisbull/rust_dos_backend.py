"""Core fDisBull session adapter for the rust-dos debug server.

The adapter owns its primary process and any bounded fast-forward worker.
DOSBox-X remains the default.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import time
import uuid
from pathlib import Path

from .dos_launch import LaunchAlias
from .rust_dos_access import RustDOSAccessMixin, _ACCESS_VIEWS
from .rust_dos_launch import guest_name, guest_directory, launch_arguments
from .desqview_runtime import DesqviewSessionMixin
from .rust_dos_deltas import RustDOSDeltaMixin
from .rust_dos_layers import RustDOSLayerMixin
from .rust_dos_actions import RustDOSActionsMixin
from .rust_dos_experiments import RustDOSExperimentsMixin
from .rust_dos_timeline import RustDOSTimelineMixin
from .rust_dos_probe import RustDOSProbe, RustDOSProbeError
from .rust_dos_edits import RustDOSEditsMixin
from .rust_dos_search import RustDOSSearchMixin
from .rust_dos_video import RustDOSVideoMixin
from .rust_dos_rewind import RustDOSRewindMixin
from .rust_dos_until import RustDOSUntilMixin
from .rust_dos_trace import RustDOSTraceMixin
from .rust_dos_image import RustDOSImageMixin, paragraph_stop
from .rust_dos_deterministic import RustDOSDeterministicMixin
from .rust_dos_checkpoints import RustDOSCheckpointsMixin
from .rust_dos_ranges import NATIVE_WIDTHS, RustDOSRangeMixin


def _require_flat_le(source_data):
    """Check the full loader facts before the compact project representation."""
    from .le import load_runtime_le_carrier

    le = load_runtime_le_carrier(source_data).metadata["le"]
    # Each placement and readback in the live adapter assumes a four-byte
    # offset. Symbolic static records establish no live selector binding.
    if (not le["objects"] or le["symbolic_fixup_count"]
            or any(obj["bits"] != 32 or obj["alias_required"] or obj["runtime_selector"] is not None
                   for obj in le["objects"])
            or any(f["width"] != 4 or f["source_type"] != "offset32" or not f["applied"]
                   or f["runtime_selector"] is not None or f["unresolved_reason"] is not None
                   for f in le["fixups"])):
        raise ValueError("Rust-DOS requires flat 32-bit LE objects and applied offset32 fixups")


class RustDOSSession(RustDOSAccessMixin, RustDOSRangeMixin, RustDOSImageMixin, RustDOSEditsMixin, RustDOSCheckpointsMixin,
                     RustDOSSearchMixin, RustDOSVideoMixin, RustDOSTraceMixin,
                     RustDOSDeterministicMixin, RustDOSRewindMixin, RustDOSUntilMixin,
                     RustDOSExperimentsMixin, RustDOSTimelineMixin, RustDOSActionsMixin, RustDOSLayerMixin,
                     RustDOSDeltaMixin, DesqviewSessionMixin):
    """One owned rust-dos process started at the target's DOS entry point."""

    backend_name = "rust-dos"
    launch_formats = ("MZ", "COM")
    native_hooks_available = True
    scene_stopped_state = "paused"
    register_radix = 16

    def contexts(self):
        return dict(run=self.run_id, selected="dos-cpu", contexts=[
            dict(id="dos-cpu", kind="dos-cpu", trace_phase="before-instruction, completion unknown")])

    def context(self, name):
        if name != "dos-cpu":
            raise ValueError("Rust-DOS exposes a single dos-cpu context")
        return self

    @property
    def script_operations(self):
        from .debug_script import OPERATIONS
        return {"assert"} | {op for op, func in OPERATIONS.items() if callable(getattr(self, func, None))}

    def _before_mutation(self, method):
        self._rust_before_mutation(method)
        if method != "POST /api/state/save" and not method.startswith("GET "):
            self._timeline_before_call(method)

    def __init__(
        self,
        project,
        executable,
        game_dir,
        *,
        version=None,
        boot_timeout_ms=240000,
        window=False,
        deterministic=False,
        real_mode=False,
        native_extensions=False,
        arguments=None,
        guest_dir=None,
        spatial_mode=None,
        fair_play=False,
        _on_spawn=None,
    ):
        if type(deterministic) is not bool:
            raise ValueError("deterministic must be boolean")
        self.deterministic = deterministic
        if type(real_mode) is not bool:
            raise ValueError("real_mode must be boolean")
        self.real_mode = real_mode
        if type(native_extensions) is not bool:
            raise ValueError("native_extensions must be boolean")
        self.native_extensions = native_extensions
        self._native_features = frozenset()
        if type(window) is not bool:
            raise ValueError("window must be boolean")
        self._viewer = None
        self._viewer_error = None
        if type(boot_timeout_ms) is not int or not 1 <= boot_timeout_ms <= 300000:
            raise ValueError("boot_timeout_ms must be between 1 and 300000")
        if project.meta["format"] not in self.launch_formats:
            raise ValueError("rust-dos sessions require a DOS MZ, COM or MZ-hosted LE target")
        self.arguments = launch_arguments(arguments)
        self.guest_directory = guest_directory(guest_dir)
        self.project = project
        self.version = project.version(version)
        if self.version["parent"] is not None:
            raise ValueError("rust-dos launch requires the original project version")
        self.game_dir = Path(game_dir).expanduser().resolve(strict=True)
        if not self.game_dir.is_dir():
            raise ValueError("Expected an existing game directory")
        filename = project.meta["filename"]
        directory = self.game_dir.joinpath(*self.guest_directory).resolve(strict=True)
        if not directory.is_relative_to(self.game_dir) or not directory.is_dir():
            raise ValueError("guest_dir must stay inside game_dir")
        source = (directory / filename).resolve(strict=True)
        if source.parent != directory or not source.is_file():
            raise ValueError("Target must be a regular file directly inside "
                             + ("guest_dir" if self.guest_directory else "game_dir"))
        source_data = source.read_bytes()
        source_sha256 = hashlib.sha256(source_data).hexdigest()
        if source_sha256 != project.meta["source_sha256"]:
            raise ValueError("Game executable does not match the project source hash")
        if project.meta["format"] == "LE":
            _require_flat_le(source_data)
        executable = Path(executable).expanduser().resolve(strict=True)
        if not executable.is_file():
            raise ValueError("Expected an executable rust-dos binary")
        target = guest_name(filename, source_sha256, project.meta["format"])
        self._launch_alias = None
        self.target = target
        self.run_id = uuid.uuid4().hex
        self._runtime_epoch = uuid.uuid4().hex
        self._init_actions(spatial_mode, fair_play)
        self._mouse_leases = {}
        self._input_ops = {}
        self._access_points = {}
        self._data_breakpoints = set()
        self._watch_ranges = {}
        self.closed = False
        profile = "rust-dos-deterministic-v1" if deterministic else "rust-dos-debug-v1"
        self.metadata = {
            "backend": "rust-dos",
            "fdisbull_version": __import__("fdisbull").__version__,
            "source_sha256": source_sha256,
            "version_sha256": self.version["sha256"],
            "executable": str(executable),
            "emulator_sha256": hashlib.sha256(executable.read_bytes()).hexdigest(),
            "game_dir": str(self.game_dir),
            "target": target,
            "arguments": list(self.arguments),
            "guest_dir": "/".join(self.guest_directory) or None,
            "runtime_profile": profile + ("-real" if real_mode else ""),
            "real_mode": real_mode,
            "native_extensions": native_extensions,
            "deterministic": deterministic,
            "window_requested": window,
            "fast_forward": deterministic,
            "native_hooks_available": self.native_hooks_available,
        }
        self.probe = None
        self.rpc = None
        self._history = False
        try:
            if target != filename:
                self._launch_alias = LaunchAlias(directory, target, source_data)
            self.probe = RustDOSProbe(
                executable,
                self.game_dir,
                deterministic=deterministic,
                real_mode=real_mode,
                boot_timeout=min(300.0, boot_timeout_ms / 1000.0),
                startup_directory=self.guest_directory,
            )
            self.rpc = self.probe
            deadline = time.monotonic() + boot_timeout_ms / 1000

            def remaining():
                budget = deadline - time.monotonic()
                if budget <= 0:
                    raise RustDOSProbeError("Rust-DOS launch exceeded the startup budget")
                return budget

            if window:
                from .rust_dos_viewer import RustDOSViewer
                self._viewer = RustDOSViewer(timeout=min(5.0, remaining()))
            self.probe.start()
            if _on_spawn is not None:
                _on_spawn(self.probe.process)
            self.probe.wait_ready(timeout=remaining())
            if 'requested_sdl_video_driver' in self.probe.capabilities:
                self.metadata['requested_sdl_video_driver'] = self.probe.capabilities['requested_sdl_video_driver']
            if native_extensions:
                self._native_features = self.probe.negotiate_native(timeout=remaining())
                self.metadata["native_features"] = sorted(self._native_features)
            self.initial_stop = self.probe.start_program(
                target, arguments=self.arguments, timeout=remaining()
            )
            if native_extensions and self.initial_stop.get("instance") != self.probe.native_instance:
                raise RustDOSProbeError("Rust-DOS instance changed during native launch")
            self._entry_registers = (
                self.initial_stop.get("registers") or self.probe.registers()
            )
            with self.probe.request_budget(deadline):
                self.metadata["verified_entry_bytes"] = self._verify_loaded_entry()
            self.dos, shift = self._dos_mapping()
            self.runtime_load = self.dos["load_segment"] + shift
            self.static_base = self.dos["image_base"]
            self.delta = shift * 16
            self.runtime_base = self.static_base + self.delta
            self.module_size = self.dos["module_size"]
            self.metadata.update(runtime_load_segment=self.runtime_load,
                                 static_load_segment=self.dos["load_segment"])
            self.probe.before_mutation = self._before_mutation
            self.probe.capabilities["frame_timeline"] = self.deterministic
            self.probe.capabilities["input"] = {"keyboard_held_leases": True}
            self.probe.capabilities["code_layers"] = {"ram": True, "execute": False}
            if self._viewer is not None:
                with self.probe.request_budget(deadline):
                    self.metadata["viewer"] = self._viewer.present(*self._frame(), timeout=min(2.0, remaining()))
            self.metadata["pid"] = self.probe.process.pid
            self.metadata["capabilities"] = self._capabilities()
            self.metadata["initial_stop"] = {
                key: self.initial_stop.get(key)
                for key in ("cs_ip", "stop", "cpu_state")
                if key in self.initial_stop
            }
            if hasattr(project, "transaction") and hasattr(project, "db"):
                from .project import now

                with project.transaction(True):
                    project.db.execute(
                        "INSERT INTO debug_runs VALUES (?,?,?,?,?,?)",
                        (
                            self.run_id,
                            self.version["id"],
                            now(),
                            None,
                            "paused",
                            json.dumps(self.metadata),
                        ),
                    )
                    self._history = True
                    self._event("launch", {"state": "paused", **self.metadata["initial_stop"]})
            live = getattr(project, "_live_debuggers", None)
            if live is not None:
                live.append(self)
        except BaseException as error:
            self._close_after_error(error)
            raise

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        if exc is None:
            self.close()
        else:
            self._close_after_error(exc)

    def _close_after_error(self, error):
        try:
            self.close()
        except BaseException as cleanup_error:
            error.add_note(f"Rust-DOS cleanup failed: {cleanup_error}")

    def _present_paused(self, capture=None):
        # Closing the spectator cannot turn a successful guest operation
        # into a failed command. Reuse a verified capture when available.
        if not getattr(self, "_viewer", None) or self.closed or self._viewer_error:
            return {}
        try:
            meta, rgb = self._frame() if capture is None else capture
            return {"viewer": self._viewer.present(meta, rgb, timeout=2.0)}
        except Exception as error:
            self._viewer_error = str(error) or type(error).__name__
            return {"viewer_error": self._viewer_error}

    def _event(self, operation, evidence):
        if operation in ("pause", "run", "step", "load-state", "rewind", "timeline-rewind",
                         "timeline-advance", "trace-until", "delta-recover"):
            if view := self._present_paused():
                evidence = {**evidence, **view}
        if not getattr(self, "_history", False):
            return
        from .project import now

        project = self.project
        state = evidence.get("state")
        with project.transaction(True):
            project.db.execute(
                "INSERT INTO debug_events(run,created,operation,evidence) VALUES (?,?,?,?)",
                (self.run_id, now(), operation, project._external_text(json.dumps(evidence))),
            )
            # An input receipt has its own pending/done state. Only control
            # events can update the live session in project history.
            if operation in ("launch", "resume", "pause", "run", "step") and state in ("paused", "running"):
                project.db.execute(
                    "UPDATE debug_runs SET state=? WHERE id=? AND ended IS NULL",
                    (state, self.run_id),
                )

    def _native_feature(self, name):
        return (getattr(self, "native_extensions", False) is True
                and name in getattr(self, "_native_features", ()))

    def _capabilities(self):
        from .rust_dos_acceleration import MAX_GUEST_MS, MIN_GUEST_MS
        from .rust_dos_keyboard import _TICK
        from .screenshot_codecs import ENCODINGS
        from .screenshot_grid import click_placement_options

        fetch = self._native_feature("step_fetch_accumulator_v1")
        direct = ["mov", "add", "sub", "cmp"] if self._native_feature("step_fetch_reg_v1") else []
        immediate = ["add", "sub", "cmp"] if self._native_feature("step_fetch_alu_imm_v1") else []
        if fetch and self._native_feature("step_fetch_carry_v1"):
            direct.extend(("adc", "sbb"))
            immediate.extend(("adc", "sbb"))
        if fetch and self._native_feature("step_fetch_logic_v1"):
            direct.extend(("and", "or", "xor", "test"))
            immediate.extend(("and", "or", "xor", "test"))
        draw = self.deterministic and self._native_feature("next_draw")
        retrace = self.deterministic and self._native_feature("next_retrace_v1")
        render = retrace and self._native_feature("next_render_v1")
        fast = self.deterministic and self._native_feature("deterministic_fast_resume")
        native_range = self._native_feature("run_data_range_v1")
        native_rep = self._native_feature("run_data_rep_group_v1")
        indexed = self._native_feature("run_data_index32_v1")
        return {
            "backend": "rust-dos",
            "protocol": "http-loopback",
            "native_extensions": getattr(self, "native_extensions", False),
            "native_features": sorted(getattr(self, "_native_features", ())),
            "status": True,
            "registers": True,
            "memory": True,
            "write_memory": True,
            "frame_timeline": self.deterministic,
            "frame_unit": "observed_draw" if self.deterministic else None,
            "draw_sampling": ((["guest-ms", "step"] if self.deterministic else [])
                              + (["retrace"] if retrace else []) + (["render"] if render else [])),
            "native_next_render": render,
            "native_next_draw": draw,
            "native_next_retrace": retrace,
            "native_frame_tap": retrace and self._native_feature("frame_tap_v1"),
            "keyboard_delivery_checkpoint": self._native_feature("kbc_delivery_v1"),
            "timeline_images": ["checkpoint", "first_observed"] if self.deterministic else [],
            "exact_renderer_boundary": False,
            "code_layers": {"ram": True,
                            "execute": "guarded_fetch_or_paused_substitution" if fetch else "paused_substitution",
                            "data_operands": "checked mapped RAM", "native_fetch_overlay": fetch,
                            "checkpoint_binding": "ordered_definition_hashes",
                            "legacy_active_layers": "requires_expected_layers",
                            "max_steps": 128},
            "hooks": "paused_rpc",
            "screenshot_hooks": True,
            "cpu_deltas": True,
            "contexts": ["dos-cpu"],
            "desqview_observe": True,
            "input": {**self.probe.capabilities["input"],
                      "custom_guest_pacing": self.deterministic,
                      "default_text_pacing": "guest_ticks" if self.deterministic else "native",
                      "reserved_without_alt": ["ctrl+f12", "ctrl+shift+s"],
                      "guest_tick_ms": _TICK if self.deterministic else None},
            "runtime_memory": True,
            "runtime_ram": {
                "bindings": ["physical", "unpaged-linear"],
                "snapshot_pages": "386 non-PAE 4 KiB with matching physical bytes",
                "conventional": [0x500, 0x9ffff], "extended_max_exclusive": 0x1000000,
                "extended_requires": ["installed RAM", "A20 enabled", "physical or protected linear"],
                "protected_source_mapping": False,
            },
            "movement": True,
            "macros": True,
            "spatial_policy": True,
            "text_projection": True,
            "experiments": True,
            "memory_snapshot": True,
            "memory_apply": True,
            "memory_rule_tick": True,
            "memory_rule_run": self.deterministic,
            "anchor_stones": True,
            "rewind": True,
            "write_registers": True,
            "deterministic": self.deterministic,
            "real_mode_requested": self.real_mode,
            "guest_clock": self.probe.capabilities["timing"]["guest_clock"],
            "program_exit": True,
            "wait": self.probe.capabilities["timing"]["guest_clock"],
            "run": True,
            "pause": True,
            "step": True,
            "step_modes": ["into", "over"],
            "step_over": {"maximum_count": 1, "modes": ["real", "v86"], "code_bits": 16,
                          "requires": "quiescent, unpaged, original project instruction",
                          "units": "requested steps", "native_counter": "icount_delta",
                          "return_check": "fallthrough with unchanged SS:ESP for CALL and INT",
                          "timeout": "close on uncertain dispatch, no retry"},
            "screen_text": True,
            "script": True,
            "keyboard_type": True,
            "screenshot": True,
            "screenshot_encodings": list(ENCODINGS),
            "screenshot_transport": "rgb24",
            "max_indexed_colors": 256,
            "fast_forward": self.deterministic,
            "fast_forward_scope": {
                "method": "native_fast_resume" if fast else "profile_worker", "requires_deterministic": True,
                "min_guest_ms": MIN_GUEST_MS, "max_guest_ms": MAX_GUEST_MS,
                "native_toggle": fast, "fallback": "ordinary", "speed_guaranteed": False,
            },
            "controlled_window": False,
            "spectator": "paused_rgb" if self._viewer is not None else None,
            "breakpoints": True,
            "watchpoints": "write",
            "native_watch_trigger": "value_change",
            "write_ranges": {"max_length": 256, "native_widths": list(NATIVE_WIDTHS),
                             "wide_trigger": "coalesced_value_change", "hardware_bus_observed": False},
            "instruction_breakpoints": {
                "access": ["r", "w", "rw", "x"],
                "views": ["instruction", "layered", "dosbox-rep", "rep-element", "rep-boundary"]
                         + (["native"] if native_range else []),
                "native_range": {
                    "enabled": native_range, "default_data_breakpoint": native_range,
                    "access": ["r", "w", "rw"], "max_ranges": 32 if self._native_feature("run_data_multi_v1") else 1,
                    "max_length": 256,
                    "scalar_address_bits": [16, 32] if self._native_feature("run_data_addr32_v1") else [16],
                    "string_index_bits": [16, 32] if indexed else [16],
                    "indexed_rep_restart": indexed and native_rep,
                    "far16": (["call", "jmp", "retf", "lds", "les", "lfs", "lgs"]
                              if self._native_feature("run_data_far16_v1") else []),
                    "max_steps": 10000, "max_rep_elements": 4096, "same_value_store": True,
                    "scope": "qualified DOS integer handlers in unpaged conventional RAM",
                    "stop_unit": "handler", "external_bus_observed": False,
                } if native_range else None,
                "rep_boundary": {"view": "rep-boundary", "max_boundaries": 128,
                                 "native_restart": native_rep, "source": "requested remaining CX"},
                "layered": {"native_fetch_overlay": fetch, "paused_substitutions": True,
                            "register_direct": direct, "accumulator_immediate": immediate},
                "native_data_moffs": self._native_feature("step_data_moffs_v1"),
                "execution_targets": "analyzed project instruction at next paused PC",
                "memory": ["mov", "inc", "dec", "cmp", "test", "add", "adc", "sub", "sbb", "and", "or", "xor",
                           "not", "neg", "xchg", "movzx", "movsx", "mul", "imul", "div", "idiv", "setcc",
                           "shl", "shr", "sar", "rol", "ror", "rcl", "rcr", "xlatb",
                           "bt", "bts", "btr", "btc", "bsf", "bsr"],
                "bit_operands": {"address_bits": [16, 32], "widths": [16, 32], "nonzero_scan": True,
                                 "signed_register_offsets": True, "locked": False},
                "shift_address_bits": [16, 32],
                "segments16": ["push", "pop ds/es/fs/gs", "mov", "lds", "les", "lfs", "lgs"],
                "string_sources": ["cs", "ds", "es", "ss", "fs", "gs"],
                "decimal_adjust": ["daa", "das", "aaa", "aas", "aam 10", "aad 10"],
                "scalar_address_bits": [16, 32],
                "max_segment_offset": 65535,
                "far16": ["call", "jmp", "retf"],
                "stack16": ["push", "pop", "call", "ret", "pushf", "pusha", "popa", "enter", "leave"],
                "stack_dword_operands": ["push r32", "pop r32", "push imm32", "push sign-extended imm8",
                                         "pushad", "popad"],
                "enter_levels": list(range(32)),
                "enter_ancestors": "caller stack at or above initial SP",
                "strings16": ["movs", "lods", "stos", "cmps", "scas"],
                "string_element_bytes": [1, 2, 4],
                "string_index32": {"view": "instruction", "address_bits": 32, "max_offset": 65535,
                                   "segment_override": False, "assisted_restart": False},
                "repeated": ["rep movs", "rep stos", "rep lods", "repe/repne cmps", "repe/repne scas"],
                "max_string_bytes": 256, "stop_unit": "instruction",
                "rep_element": {"view": "rep-element", "elements": 1, "native_restart": native_rep},
                "dosbox_rep": {"view": "dosbox-rep", "elements": 4, "stosb_final_max": 5, "native_restart": native_rep,
                               "method": ("native interpreter iteration boundary" if native_rep else
                                          "checked CX limit, native fetch and paused CX/IP restart")},
                "max_steps": 128, "step": True, "experiments": True, "hardware_bus_observed": False,
                "instruction_window": {"default": 128, "maximum": 10000, "max_register_batch": 128,
                                       "default_string_bytes": 256, "maximum_string_bytes": 65535},
                "max_points": 32, "max_length": 256,
            },
            "keyboard_press": True,
            "mouse": True,
            "mouse_leases": True,
            "input_result": True,
            "click_frame": True,
            "click_frame_cell_grid": True,
            "click_frame_placement": click_placement_options(),
            "frame_probe": True,
            "frame_probe_cell_grid": True,
            "frame_probe_mode13h": {"cell_grid": [320, 200], "source": "paused-guest-memory",
                                     "dac_requires": "vga_dac"},
            "scene_actions": True,
            "trace": True,
            "trace_views": {
                "native": {"max_count": 10000},
                "before-last": {"max_count": 10000, "pending_native_fetch": False,
                                "searchable_prefix_only": True},
                "layered": {"max_count": 128, "native_fetch_overlay": fetch,
                            "searchable_native_intervals": True},
            },
            "trace_until": True,
            "protected_trace": {"evidence": "paired stopped CPU and native fetch", "code_bits": [16, 32],
                                "project_address": False, "source_site": False},
            "protected_checkpoint": "CPU and system register readback for bound saves",
            "save_states": True,
            "full_debug_session": False,
        }

    def _serializer_reader(self):
        from .rust_dos_ram import paused_linear_reader
        return paused_linear_reader(self)

    def _raw_status(self):
        if self.closed:
            raise RustDOSProbeError("Rust-DOS session is closed")
        return self.probe.status()

    def tracking_status(self):
        # Use the shared read-only status. A Rust-DOS session has no
        # automatic source tracker and must not claim a live binding.
        from .debugger import DebugSession

        return DebugSession.tracking_status(self)

    def status(self):
        from .debug_semantics import contract

        status = self._raw_status()
        return {
            **status,
            "pointer_observation": self._pointer_observation(status),
            "run": self.run_id,
            "version": self.version["id"],
            "live": not self.closed,
            "viewer": self._viewer.status() if getattr(self, "_viewer", None) else None,
            "viewer_error": getattr(self, "_viewer_error", None),
            "backend": "rust-dos",
            "state": "paused" if status.get("paused") else "running",
            "capabilities": self.metadata["capabilities"],
            "semantics": contract(self.backend_name, deterministic=self.deterministic,
                                  native_features=getattr(self, "_native_features", ())),
            "verified_entry_bytes": self.metadata["verified_entry_bytes"],
            "native_hooks_available": self.native_hooks_available,
        }

    def registers(self):
        raw = self.probe.registers()
        status = self.probe.status()
        system = raw.get("system") or {}
        native_mode = system.get("mode") or raw.get("cpu_mode") or status.get("cpu_mode", "unknown")
        qualified = paragraph_stop(raw, status, native_mode)
        cpu_mode = "real" if qualified else native_mode
        segments = {
            name: raw.get(name, "0000") for name in ("cs", "ds", "es", "ss", "fs", "gs")
        }
        result = dict(raw)
        result.update(
            cpu_mode=cpu_mode,
            native_cpu_mode=native_mode,
            dos_paragraph_qualified=qualified,
            general={name: "0x" + raw[name] for name in
                     ("eax", "ebx", "ecx", "edx", "esi", "edi", "ebp", "esp") if name in raw},
            segments=segments,
            instruction_pointer=raw.get("ip", "0000"),
            cs=raw.get("cs", segments["cs"]),
            ip=raw.get("ip", "0000"),
            registers={
                name: raw[name]
                for name in (
                    "ax",
                    "bx",
                    "cx",
                    "dx",
                    "si",
                    "di",
                    "bp",
                    "sp",
                    "cs",
                    "ds",
                    "es",
                    "ss",
                    "ip",
                    "flags",
                )
                if name in raw
            },
        )
        result["paused"] = status.get("paused")
        result["project_address"] = None
        if qualified:
            result["project_address"] = self._project_dos_address({
                "space": "segmented", "segment": raw["cs"], "offset": raw["ip"]
            })
        else:
            result["source_mapping"] = "No qualified real-mode DOS instruction pointer"
            if native_mode == "protected" and status.get("paused") is True and status.get("program"):
                from .rust_dos_ram import ram_stop
                stop = ram_stop(self, status, raw)
                context = stop["address_context"]
                result.update(address_context=context, code_bits=context["code_bits"],
                              stack_bits=context["stack_bits"], instruction_pointer=raw["eip"])
        return result

    def memory(self, address, *, cs=None, length=16):
        if type(length) is not int or not 1 <= length <= 65536:
            raise ValueError("length must be between 1 and 65536")
        explicit = address if isinstance(address, dict) else None
        if isinstance(address, str) and address.strip().lower().startswith(("lin:", "phys:")):
            prefix, offset = address.strip().lower().split(":", 1)
            explicit = dict(space="physical" if prefix == "phys" else "linear", offset=offset)
        if explicit and explicit.get("space") in ("linear", "physical"):
            offset = self._runtime_number(explicit["offset"])
            status = self._raw_status()
            if (status.get("cpu_mode") == "protected" or offset + length > 0x100000
                    or (isinstance(address, dict) and explicit["space"] == "physical")):
                if cs is not None or "segment" in explicit:
                    raise ValueError("Explicit RAM addresses cannot use a DOS selector")
                from .rust_dos_ram import ram_stop, read_ram
                stop = ram_stop(self, status)
                data = read_ram(self, offset, length, explicit["space"], stop=stop)
                return dict(address=dict(space=explicit["space"], offset=hex(offset)), project_address=None,
                            state_seq=stop["state_seq"], stop_seq=stop["stop_seq"],
                            length=length, data_base64=base64.b64encode(data).decode("ascii"),
                            hex=data.hex(), backend="rust-dos")
        # Project CS:IP and runtime segment registers are distinct address spaces.
        named_stop = None
        if isinstance(address, str) and re.fullmatch(r"(?i)[cdefgs]s:[0-9a-f]{1,4}", address):
            if cs is not None:
                raise ValueError("Do not combine a segment register with a static CS")
            segment, offset = address.lower().split(":")
            raw = self.probe.registers()
            status = self._raw_status()
            if status.get("cpu_mode") == "protected":
                raise ValueError("Protected selectors are not DOS paragraphs. Use explicit guest RAM")
            # During a return to real mode, DS/ES/SS can still carry a
            # protected descriptor after CS itself has been reloaded.
            if "icount" in status or "eip" in raw:
                from .rust_dos_segments import _check_cache
                from .rust_dos_trace import _native_hex
                if not paragraph_stop(raw, status, status.get("cpu_mode")):
                    raise ValueError("Named segment reads require a paused DOS paragraph mapping")
                _check_cache(raw, segment, _native_hex(raw, segment, 4))
                named_stop = status
            address = {"space": "segmented", "segment": raw[segment], "offset": offset}
        query, project_address = self._address_string(address, cs, length=length)
        raw = self.probe.memory(query, length=length)
        if named_stop is not None and any(type(raw.get(key)) is not int or raw[key] != named_stop[key]
                                         for key in ("state_seq", "stop_seq")):
            raise RustDOSProbeError("Named segment memory and registers came from different stops")
        encoded = raw.get("base64", "")
        try:
            data = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError) as error:
            raise RustDOSProbeError("Rust-DOS returned invalid memory data") from error
        if len(data) != length:
            raise RustDOSProbeError("Rust-DOS returned an unexpected memory length")
        return {
            "address": raw.get("addr", query),
            "project_address": hex(project_address) if project_address is not None else None,
            "length": length,
            "data_base64": encoded,
            "hex": data.hex(),
            "backend": "rust-dos",
        }

    def _address_string(self, address, cs=None, *, length=1):
        """Numeric strings, including CS:IP, name project addresses."""
        if isinstance(address, dict):
            space = address.get("space")
            if space == "segmented":
                if self._raw_status().get("cpu_mode") == "protected":
                    raise ValueError("Protected selectors are not DOS paragraphs. Use explicit guest RAM")
                segment = self._runtime_number(address["segment"])
                offset = self._runtime_number(address["offset"])
                if not 0 <= segment <= 0xFFFF or not 0 <= offset <= 0x10000 - length:
                    raise ValueError("segmented address is outside 16-bit DOS range")
                if segment * 16 + offset + length > 0x100000:
                    raise ValueError("Runtime address would require A20 wrapping")
                return f"{segment:04X}:{offset:04X}", None
            if space == "linear":
                linear = self._runtime_number(address["offset"])
                if not 0 <= linear <= 0x100000 - length:
                    raise ValueError("linear address is outside 20-bit DOS range")
                return f"lin:0x{linear:05X}", None
            raise ValueError("Unsupported address space")
        if isinstance(address, str) and address.strip().lower().startswith(("lin:", "phys:")):
            prefix, offset = address.strip().split(":", 1)
            linear = int(offset, 16)
            if not 0 <= linear <= 0x100000 - length:
                raise ValueError("Runtime address is outside 20-bit DOS range")
            return f"{prefix.lower()}:0x{linear:05X}", None
        registers = self.registers()
        if registers["paused"] is not True:
            raise ValueError("Static DOS addresses require a paused guest")
        if not registers["dos_paragraph_qualified"]:
            raise ValueError("Static DOS addresses require real mode or a verified V86 paragraph mapping")
        linear, selector = self.project._dos_parse_address(address, cs)
        return self._translate_static(linear, selector, length)

    def _translate_static(self, linear, selector, length):
        dos, shift = self._dos_mapping()
        if not 0 <= linear - dos["image_base"] <= dos["module_size"] - length:
            raise ValueError("Address range is outside the original mapped DOS module")
        if selector is None:
            selector = dos["load_segment"]
            if linear - selector * 16 + length > 0x10000:
                return f"lin:0x{linear + shift * 16:05X}", linear
        runtime_cs = selector + shift
        ip = linear - selector * 16
        if not 0 <= runtime_cs <= 0xFFFF or not 0 <= ip <= 0x10000 - length:
            raise ValueError("Static address translation would wrap the segment")
        return f"{runtime_cs:04X}:{ip:04X}", linear

    def _verify_instruction(self, address, cs, linear):
        rows = self.project.disassembly(
            address=address, cs=cs, version=self.version["id"], lines=1
        )["instructions"]
        _, selector = self.project._dos_parse_address(address, cs)
        if (not rows or int(rows[0]["address"], 16) != linear
                or selector is not None and rows[0]["cs"] != selector):
            raise ValueError("Analyze this address before setting a disassembly breakpoint")
        row = rows[0]
        size = row["size"]
        if type(size) is not int or not 1 <= size <= 15:
            raise ValueError("Invalid DOS instruction size")
        runtime, _ = self._translate_static(linear, row["cs"], size)
        segment, offset = runtime.split(":")
        observed = self.memory(
            {"space": "segmented", "segment": segment, "offset": offset}, length=size
        )["hex"]
        dos, _ = self._dos_mapping()
        index = linear - dos["image_base"]
        if observed != self._expected_image()[index:index + size].hex():
            raise RustDOSProbeError("Runtime code bytes differ from the selected static instruction")
        return runtime, dict(project_cs=f"0x{row['cs']:04X}", instruction_context=row["context"],
                             runtime_bytes=observed, bytes_verified=True,
                             static_bytes_verified=True, verification_view="static")

    def _check_control_owner(self, runtime, prefix=""):
        # There is only one native point per address. Never give a hook the
        # ability to delete an independent operator control, or vice versa.
        for identifier in getattr(self, "_experiment_breakpoints", {}):
            if identifier.startswith("wp:") != bool(prefix):
                continue
            if identifier not in getattr(self, "_hooks", {}) and not getattr(self, "_arming_hook", False):
                continue
            if self._runtime_linear(identifier.removeprefix(prefix)) == self._runtime_linear(runtime):
                raise ValueError("Hook conflicts with an existing debugger point at " + runtime)

    @staticmethod
    def _runtime_linear(runtime_address):
        if ":" not in runtime_address:
            return int(runtime_address, 16)
        first, last = runtime_address.split(":")
        return int(last, 16) + (0 if first in ("lin", "phys") else int(first, 16) * 16)

    @staticmethod
    def _native_item(items, runtime_address):
        # Stock rust-dos lists addresses in bare linear hex even for CS:IP requests.
        linear = RustDOSSession._runtime_linear(runtime_address)
        for item in items:
            addr = item["addr"]
            if addr == runtime_address:
                return item
            try:
                if int(addr, 16) == linear:
                    return item
            except ValueError:
                continue
        raise RustDOSProbeError("Rust-DOS did not confirm the requested address")

    @staticmethod
    def _breakpoint_items(raw, key):
        items = raw.get(key) if isinstance(raw, dict) else None
        if not isinstance(items, list) or not items:
            raise RustDOSProbeError(f"Rust-DOS returned no {key}")
        normalized = []
        for item in items:
            if not isinstance(item, dict):
                item = {"addr": str(item)}
            else:
                item = dict(item)
            if not isinstance(item.get("addr"), str) or not item["addr"]:
                raise RustDOSProbeError(f"Invalid Rust-DOS address in {key}")
            item["breakpoint_id"] = item["addr"]
            normalized.append(item)
        return normalized

    def breakpoint(self, address, *, cs=None, access="x", length=1, view="static", rep_boundaries=None,
                   max_steps=None, max_string_bytes=None):
        if view not in ("static", "execute", *_ACCESS_VIEWS):
            raise ValueError("Use static, execute, instruction, native, layered, dosbox-rep, rep-element or rep-boundary")
        if rep_boundaries is not None and view != "rep-boundary":
            raise ValueError("rep_boundaries requires the rep-boundary view")
        if (view == "static" and access in ("r", "w", "rw")
                and self._native_feature("run_data_range_v1")):
            view = "native"
        if view in _ACCESS_VIEWS or (access in ("r", "rw") and view == "static"):
            return self._access_breakpoint(address, cs=cs, access=access, length=length,
                                           rep_boundaries=rep_boundaries, max_steps=max_steps,
                                           max_string_bytes=max_string_bytes,
                                           view="instruction" if view == "static" else view)
        if max_steps is not None or max_string_bytes is not None:
            raise ValueError("max_steps and max_string_bytes require an instruction access breakpoint")
        self._require_native_execution()
        if access not in ("x", "r", "w", "rw"):
            raise ValueError("access must be x, r, w, or rw")
        if type(length) is not int or length < 1:
            raise ValueError("length must be a positive integer")
        if access != "x":
            result = self.watchpoint(address, cs=cs, access=access, length=length)
            result["breakpoint_id"] = result.get("watchpoint_id")
            if not hasattr(self, "_data_breakpoints"):
                self._data_breakpoints = set()
            self._data_breakpoints.add(result["breakpoint_id"])
            result["breakpoints"] = [item for item in result["watchpoints"]
                                     if item["breakpoint_id"] == result["breakpoint_id"]]
            return result
        if length != 1:
            raise ValueError("Execution breakpoints use one instruction address")
        point_guard = {}
        # Only an explicit linear point on a qualified protected stop
        # can use extended RAM. Never treat a selector as a paragraph.
        if (type(address) is dict and set(address) == {"space", "offset"}
                and address["space"] == "linear" and cs is None
                and self._runtime_number(address["offset"]) >= 0x100000
                and getattr(self, "native_extensions", False) is True):
            from .rust_dos_ram import protected_execution_address
            expected = self.run_id, self.probe, self._raw_status()
            runtime_address = protected_execution_address(
                self, self._runtime_number(address["offset"]), expected=expected)
            point_guard["if_state_seq"] = expected[2]["state_seq"]
            project_address = None
        else:
            runtime_address, project_address = self._address_string(address, cs)
        verification = dict(bytes_verified=False, static_bytes_verified=False, verification_view=None)
        if project_address is not None:
            if view == "execute":
                runtime_address, verification = self._execution_site(address, cs, project_address)
            else:
                runtime_address, verification = self._verify_instruction(address, cs, project_address)
        self._check_control_owner(runtime_address)
        raw = self.probe.add_breakpoint(runtime_address, **point_guard)
        items = self._breakpoint_items(raw, "breakpoints")
        primary = self._native_item(items, runtime_address)
        result = {
            "run": self.run_id,
            "backend": "rust-dos",
            "address": runtime_address,
            "project_address": hex(project_address) if project_address is not None else None,
            "breakpoint_id": primary["breakpoint_id"],
            "version": self.version["id"],
            **verification,
            "breakpoints": items,
            "native": raw,
        }
        self._remember_rust_control(primary["breakpoint_id"],
                                    dict(address=address, cs=cs, access=access, length=length, view=view))
        self._event("breakpoint", result)
        return result

    def delete_breakpoint(self, breakpoint_id):
        if isinstance(breakpoint_id, dict):
            breakpoint_id = breakpoint_id.get("breakpoint_id") or breakpoint_id.get("addr")
        if not isinstance(breakpoint_id, str) or not breakpoint_id:
            raise ValueError("breakpoint_id must identify a breakpoint")
        if breakpoint_id.startswith("access:"):
            return self._delete_access_breakpoint(breakpoint_id)
        if breakpoint_id.startswith("wp:"):
            return self.delete_watchpoint(breakpoint_id)
        raw = self.probe.remove_breakpoint(breakpoint_id)
        result = {"run": self.run_id, "backend": "rust-dos",
                  "deleted": breakpoint_id, "native": raw}
        self._forget_rust_control(breakpoint_id)
        getattr(self, "_hooks", {}).pop(breakpoint_id, None)
        self._event("delete-breakpoint", result)
        return result

    def watchpoint(self, address, *, cs=None, access="w", length=1):
        self._require_native_execution()
        if access != "w":
            raise ValueError("Rust-DOS supports write-only watchpoints")
        if type(length) is not int or not 1 <= length <= 256:
            raise ValueError("watchpoint length must be between 1 and 256")
        runtime_address, project_address = self._address_string(address, cs, length=length)
        if self._range_overlap(self._runtime_linear(runtime_address), length):
            raise ValueError("Watchpoint overlaps a wide watch")
        if length not in NATIVE_WIDTHS or getattr(self, "_watch_ranges", {}):
            return self._watch_range(address, cs, length, runtime_address, project_address)
        self._check_control_owner(runtime_address, "wp:")
        raw = self.probe.add_watchpoint(runtime_address, length=length)
        items = self._breakpoint_items(raw, "watchpoints")
        for item in items:
            item["watchpoint_id"] = item["breakpoint_id"] = "wp:" + item["addr"]
        primary = self._native_item(items, runtime_address)
        if primary.get("len") != length:
            raise RustDOSProbeError("Rust-DOS did not confirm the requested watchpoint length")
        result = {
            "run": self.run_id,
            "backend": "rust-dos",
            "address": runtime_address,
            "project_address": hex(project_address) if project_address is not None else None,
            "access": access,
            "length": length,
            "watchpoint_id": primary["watchpoint_id"],
            "watchpoints": items,
            "native": raw,
        }
        self._remember_rust_control(primary["watchpoint_id"],
                                    dict(address=address, cs=cs, access=access, length=length, view="static"))
        self._event("data-breakpoint", result)
        return result

    def delete_watchpoint(self, watchpoint_id):
        if isinstance(watchpoint_id, dict):
            watchpoint_id = watchpoint_id.get("watchpoint_id") or watchpoint_id.get("addr")
        if not isinstance(watchpoint_id, str) or not watchpoint_id:
            raise ValueError("watchpoint_id must identify a watchpoint")
        address = watchpoint_id[3:] if watchpoint_id.startswith("wp:") else watchpoint_id
        if getattr(self, "_watch_ranges", {}):
            key = self._range_overlap(self._runtime_linear(address), 1)
            if key:
                if "wp:" + address != key:
                    raise ValueError("Delete the complete wide watch by its logical ID")
                return self._delete_range(key)
        raw = self.probe.remove_watchpoint(address)
        result = {"run": self.run_id, "backend": "rust-dos",
                  "deleted": watchpoint_id, "native": raw}
        self._forget_rust_control("wp:" + address)
        getattr(self, "_data_breakpoints", set()).discard("wp:" + address)
        getattr(self, "_hooks", {}).pop("wp:" + address, None)
        self._event("delete-watchpoint", result)
        return result

    @staticmethod
    def _key_name(key):
        names = {"-": "minus", "=": "equals", "[": "leftbracket", "]": "rightbracket",
                 ";": "semicolon", "'": "quote", ",": "comma", ".": "period",
                 "/": "slash", "\\": "backslash", "`": "backquote", "esc": "escape"}
        return names.get(key, key)

    def _input_acknowledged(self, reply):
        if reply.get("ok") is not True or reply.get("cancelled"):
            return False
        if reply.get("held") is True:
            return (self.deterministic and type(reply.get("op")) is int
                    and type(reply.get("queued")) is int and reply["queued"] > 0)
        return reply.get("done") is True

    def input_result(self, operation):
        """Query a previously submitted input without running or resending it."""
        if type(operation) is not int or operation not in self._input_ops:
            raise ValueError("Unknown or expired Rust-DOS input operation")
        record = self.probe._json_request("GET", f"/api/ops/{operation}", timeout=2.0)
        if record.get("op") != operation or record.get("kind") != "input":
            raise RustDOSProbeError("Rust-DOS input operation identity mismatch")
        end = record.get("end") or {}
        delivered = (record.get("state") == "done" and end.get("type") == "input_delivered"
                     and end.get("cause") == operation and record.get("error") is None)
        result = dict(run=self.run_id, backend=self.backend_name, operation=operation,
                      state=record.get("state"), delivered=delivered, native=record)
        self._event("input-result", result)
        return result

    def _input_result(self, operation, reply, **fields):
        if reply.get("ok") is not True or reply.get("cancelled"):
            raise RustDOSProbeError("Rust-DOS declined input")
        if type(reply.get("op")) is int:
            self._input_ops[reply["op"]] = operation
            if len(self._input_ops) > 4096:
                self._input_ops.pop(next(iter(self._input_ops)))
        result = {"run": self.run_id, "backend": "rust-dos", "op": reply.get("op"),
                  "delivered": reply.get("done") is True and reply.get("held") is not True,
                  "held": reply.get("held") is True, "queued": reply.get("queued"), **fields}
        self._event(operation, result)
        return result

    @property
    def keyboard(self):
        from .keyboard_input import GuestKeyboard
        return GuestKeyboard(self)

    def keyboard_press(self, key, *, modifiers=(), hold_ms=40, gap_ms=40):
        from .keyboard_input import validate_keyboard
        from .rust_dos_keyboard import (
            default_press_timing, paced_input, validate_guest_chord, validate_pacing,
        )

        validate_keyboard(key=key, modifiers=modifiers, hold_ms=hold_ms, gap_ms=gap_ms)
        if (hold_ms, gap_ms) != (40, 40):
            params = dict(key=key, modifiers=modifiers, hold_ms=hold_ms, gap_ms=gap_ms)
            validate_pacing(params, deterministic=self.deterministic)
            if self.deterministic:
                return paced_input(self, **params)
        mapped = self._key_name(key)
        held = getattr(self, "_keyboard_leases", {}).values()
        if {mapped, *modifiers}.intersection(held):
            raise ValueError("Press would release a key with a live lease")
        validate_guest_chord(mapped, {*modifiers, *held})
        status = self._raw_status()
        self._check_program(status)
        fields = dict(key=mapped)
        if self.deterministic:
            # Keep the single press route for queue append and unrelated leases.
            hold_ms, fields["pacing"] = default_press_timing(status, hold_ms, gap_ms)
        reply = self.probe.key(mapped, action="press", modifiers=modifiers, hold_ms=hold_ms)
        return self._input_result("keyboard-press", reply, **fields)

    def keyboard_key_down(self, key):
        from .keyboard_input import KEYS
        from .rust_dos_keyboard import validate_guest_chord

        if not isinstance(key, str) or key not in KEYS:
            raise ValueError("Unknown physical keyboard key")
        mapped = self._key_name(key)
        leases = getattr(self, "_keyboard_leases", {})
        if mapped in leases.values():
            raise ValueError("Key already has a live lease")
        validate_guest_chord(mapped, leases.values())
        self._check_program(self._raw_status())
        try:
            reply = self.probe.key(mapped, action="down")
            if not self._input_acknowledged(reply):
                raise RustDOSProbeError("Key-down delivery was not acknowledged")
        except RustDOSProbeError as error:
            # A lost acknowledgement could otherwise strand an unowned key.
            self._close_after_error(error)
            raise
        token = uuid.uuid4().hex
        leases[token] = mapped
        self._keyboard_leases = leases
        return self._input_result("keyboard-down", reply, key=mapped, lease=token)

    def keyboard_key_up(self, lease):
        leases = getattr(self, "_keyboard_leases", {})
        if not isinstance(lease, str) or lease not in leases:
            raise ValueError("Unknown, consumed or unrelated input lease")
        key = leases[lease]
        reply = self.probe.key(key, action="up")
        if not self._input_acknowledged(reply):
            raise RustDOSProbeError("Key-up delivery was not acknowledged")
        del leases[lease]
        return self._input_result("keyboard-up", reply, key=key, lease=lease, consumed=True)

    def keyboard_state(self):
        status = self._raw_status()
        return {"run": self.run_id, "backend": "rust-dos",
                "keyboard": {"pending_events": status.get("input_queue"),
                             "owned_keys": len(getattr(self, "_keyboard_leases", {})),
                             "owned_leases": list(getattr(self, "_keyboard_leases", {}))},
                "pending_input_events": status.get("input_queue"),
                "input": status.get("input") or status.get("inputs")}

    def _artifact(self, name, kind, data, metadata):
        project = self.project
        metadata = {**metadata, "backend": self.backend_name}
        if hasattr(project, "_debug_artifact"):
            return project._debug_artifact(self.run_id, name, kind, data, metadata)
        return {"name": name, "kind": kind,
                "sha256": hashlib.sha256(data).hexdigest(),
                "bytes": len(data), "metadata": metadata,
                "data_base64": base64.b64encode(data).decode("ascii")}

    @staticmethod
    def _guest_ns(status):
        value = (status.get("activity") or {}).get("emulated_ns")
        if type(value) is not int or value < 0:
            raise RustDOSProbeError("Rust-DOS did not report a monotonic guest clock")
        return value

    def _paused_status(self):
        # Even an expired script must suspend the guest or reap the process.
        with self.probe.request_budget(None):
            return self._confirm_pause()

    def _confirm_pause(self):
        # A real breakpoint, watch or DOS exit may win the race with pause.
        try:
            self.probe.pause(timeout=2.0)
        except RustDOSProbeError:
            status = self.probe.status(timeout=2.0)
            if status.get("paused") is not True:
                raise
            return status
        status = self.probe.status(timeout=2.0)
        if status.get("paused") is not True:
            raise RustDOSProbeError("Rust-DOS did not confirm a paused machine")
        return status

    @staticmethod
    def _check_program(status):
        # A restored exit snapshot has a new stop reason but no program.
        if status.get("program") == "" or (
                (status.get("stop") or {}).get("reason") == "program_exit" and not status.get("program")):
            raise ValueError("DOS program has ended; load a checkpoint or stop the session")

    @staticmethod
    def _stop_outcome(status, fallback):
        stop = status.get("stop") or {}
        reason = stop.get("reason")
        if reason == "program_exit" and status.get("program") == "":
            return "guest_tsr" if (stop.get("exit") or {}).get("resident") else "guest_exit"
        return fallback if reason in ("pause", "request", None) else reason

    def _describe_run_stop(self, result, *, observed=None):
        if result.get("stop_reason"):
            return
        paused = observed if observed is not None else result["status"]
        stop = paused.get("stop") or {}
        outcome = result["outcome"]
        if outcome == "breakpoint" and stop.get("breakpoint"):
            identifier = stop["breakpoint"]
            result["stop_reason"] = dict(kind=outcome, breakpoint_id=identifier,
                                         registers_stage="before-instruction")
            result["breakpoint_id"] = identifier
        elif outcome == "watchpoint" and (stop.get("watch") or {}).get("addr"):
            identifier = "wp:" + stop["watch"]["addr"]
            group = self._range_overlap(self._runtime_linear(stop["watch"]["addr"]), 1)
            if group:
                changes = self._range_changes(group, paused, stop["watch"])
                identifier = next(iter(changes))
            requested = identifier in getattr(self, "_data_breakpoints", set())
            result["stop_reason"] = dict(kind="breakpoint" if requested else outcome,
                                         native_kind=outcome, breakpoint_id=identifier,
                                         observation="value_change", watch=stop["watch"])
            if group:
                result["stop_reason"].update(range_change=changes[identifier], range_changes=changes,
                                             breakpoint_ids=list(changes), native_trigger=group)
            self._coincident_execution(paused, result["stop_reason"])
            result["breakpoint_id"] = identifier
            result["watchpoint_id"] = identifier

    def _execution_event(self, operation, result):
        """Emit the shared DOS stop contract alongside the unaltered native observation."""
        from .debug_semantics import after_dos_hooks, normalize_stop

        if operation in ("step", "hook-step"):
            result.setdefault("mode", "into")
        status = result.get("status") or result
        worker = (result.get("acceleration") or {}).get("worker_stop")
        paused_edit = result.get("last_transition") == "paused_substitution"
        raw = worker or ({} if paused_edit else status.get("stop") or {})
        # A single-step reply already has a raw stop. Keep its fields and
        # preserve the original record separately for direct comparisons.
        outcome = result.get("outcome") or result.get("reason")
        mode = status.get("cpu_mode") or ((result.get("registers") or {}).get("system") or {}).get("mode")
        pc = None
        location = status.get("cs_ip")
        if isinstance(location, str) and re.fullmatch(r"[\da-fA-F]{4}:(?:[\da-fA-F]{4}|[\da-fA-F]{8})", location):
            cs, ip = location.split(":")
            pc = dict(space="segmented", segment="0x" + cs, offset="0x" + ip)
        if (result.get("stop") or {}).get("format") != "fdisbull-debug-stop-1":
            reason = dict(result.get("stop_reason") or {})
            reason.update(cpu_mode=mode, native_kind=raw.get("reason"))
            if outcome in ("guest_exit", "guest_tsr", "program_exit"):
                reason["exit"] = raw.get("exit")
            stop = normalize_stop(self.backend_name, reason, outcome=outcome, stopped_pc=pc)
            stop["source"] = ("paused_substitution" if paused_edit else
                              "profile_worker" if worker else "owner")
            if raw:
                result["native_stop"] = raw
            result["stop"] = {**(result.get("stop") or {}), **stop}
        if result.get("hook_hits"):
            # Actions may have edited the PC. The trigger belongs to the
            # pre-action stop that the hook saw, even after a redirect.
            result["stop"] = after_dos_hooks(result["stop"], pc)
        self._event(operation, result)

    def run(
        self, *, timeout_ms=10000, guest_ms=None, fast_forward=False, stop_on_hook=False
    ):
        from .debugger import bounded

        bounded(timeout_ms, "timeout_ms", 1, 600000)
        if guest_ms is not None:
            bounded(guest_ms, "guest_ms", 1, 3600000)
        if type(fast_forward) is not bool:
            raise ValueError("fast_forward must be boolean")
        if type(stop_on_hook) is not bool:
            raise ValueError("stop_on_hook must be boolean")
        if getattr(self, "_access_points", None):
            return self._run_access(guest_ms=guest_ms, timeout_ms=timeout_ms, fast_forward=fast_forward)
        if getattr(self, "_hooks", None):
            result = self._run_with_hooks(guest_ms, timeout_ms, fast_forward, stop_on_hook)
            self._execution_event("run", result)
            return result
        return self._run_once(guest_ms=guest_ms, timeout_ms=timeout_ms, fast_forward=fast_forward)

    def _run_once(self, *, guest_ms, timeout_ms, fast_forward):
        if getattr(self, "_watch_ranges", None):
            self._native_control_ids()
            try:
                return self._run_interval(guest_ms, timeout_ms, fast_forward)
            except BaseException as error:
                if not self.closed:
                    self._close_after_error(error)
                raise
        return self._run_interval(guest_ms, timeout_ms, fast_forward)

    def _run_interval(self, guest_ms, timeout_ms, fast_forward):
        if getattr(self, "_overlay", None):
            return self._run_overlay(guest_ms=guest_ms, timeout_ms=timeout_ms, fast_forward=fast_forward)
        if self.deterministic and guest_ms is not None:
            return self._run_deterministic(guest_ms=guest_ms, timeout_ms=timeout_ms,
                                           fast_forward=fast_forward)
        initial = self._raw_status()
        if initial.get("paused") is not True:
            initial = self._paused_status()
        self._check_program(initial)
        before_ns = self._guest_ns(initial)
        started = time.monotonic()
        deadline = started + timeout_ms / 1000
        outcome = "timeout"
        try:
            self.probe.resume(timeout=min(2.0, max(0.1, timeout_ms / 1000)))
            while (remaining := deadline - time.monotonic()) > 0:
                try:
                    status = self.probe.status(timeout=min(2.0, remaining))
                except RustDOSProbeError:
                    if time.monotonic() >= deadline:
                        break
                    raise
                if status.get("paused") is True:
                    outcome = "pause"
                    break
                if guest_ms is not None and self._guest_ns(status) - before_ns >= guest_ms * 1_000_000:
                    outcome = "guest_time"
                    break
                time.sleep(min(0.01, max(0.0, deadline - time.monotonic())))
            if outcome != "pause":
                status = self._paused_status()
        except BaseException as error:
            try:
                self._paused_status()
            except BaseException as cleanup_error:
                error.add_note(f"Could not confirm pause: {cleanup_error}")
                self._close_after_error(error)
            raise

        elapsed_ns = self._guest_ns(status) - before_ns
        if elapsed_ns < 0:
            raise RustDOSProbeError("Rust-DOS guest clock moved backwards")
        outcome = self._stop_outcome(status, outcome)
        result = {
            "run": self.run_id, "backend": "rust-dos",
            "outcome": outcome, "state": "paused", "timed_out": outcome == "timeout",
            "guest_ms": guest_ms, "requested_guest_ms": guest_ms,
            "guest_elapsed_ms": elapsed_ns / 1_000_000,
            "host_elapsed_ms": round((time.monotonic() - started) * 1000, 3),
            "fast_forward_requested": fast_forward, "fast_forward_effective": False,
            "status": status, "hook_hits": [],
        }
        self._describe_run_stop(result)
        self._execution_event("run", result)
        return result

    def wait(self, observations, until, *, guest_ms, slice_ms=50, timeout_ms=10000,
             fast_forward=False, max_polls=1000, timeout_screenshot="wait-timeout.png"):
        from .debug_wait import wait_until

        if self._raw_status().get("paused") is not True:
            raise ValueError("Pause before starting an observation wait")
        return wait_until(self, observations, until, guest_ms=guest_ms, slice_ms=slice_ms,
                          timeout_ms=timeout_ms, fast_forward=fast_forward, max_polls=max_polls,
                          timeout_screenshot=timeout_screenshot)

    def resume(self, *, timeout_ms=None, guest_ms=None):
        if timeout_ms is not None or guest_ms is not None:
            return self.run(timeout_ms=10000 if timeout_ms is None else timeout_ms, guest_ms=guest_ms)
        self._check_program(self._raw_status())
        self._require_native_execution()
        self._require_direct_fetch()
        self._require_no_ranges()
        if getattr(self, "_hooks", None):
            raise ValueError("Use a bounded run to dispatch Rust-DOS hooks")
        self.probe.resume()
        status = self.status()
        self._event("resume", status)
        return status

    def pause(self, *, timeout_ms=10000):
        from .debugger import bounded

        bounded(timeout_ms, "timeout_ms", 1, 600000)
        if self._raw_status().get("paused") is not True:
            self.probe.pause(timeout=timeout_ms / 1000)
        status = self.status()
        if not status["paused"]:
            raise RustDOSProbeError("Rust-DOS did not confirm pause")
        self._event("pause", status)
        return status

    def step(self, count=1, *, timeout_ms=30000, mode="into"):
        from .debugger import bounded

        bounded(count, "count", 1, 1000000)
        bounded(timeout_ms, "timeout_ms", 1, 600000)
        if type(mode) is not str or mode not in ("into", "over"):
            raise ValueError("step mode must be into or over")
        if mode == "over":
            if count != 1:
                raise ValueError("Step over requires count=1")
            from .operation_budget import request_deadline
            from .rust_dos_step import step_over
            return step_over(self, request_deadline(self, timeout_ms))
        if getattr(self, "_access_points", None):
            return self._run_access(guest_ms=None, timeout_ms=timeout_ms, fast_forward=False, requested=count)
        initial = self._raw_status()
        self._check_program(initial)
        if getattr(self, "_watch_ranges", None):
            self._native_control_ids()
        try:
            if getattr(self, "_overlay", None):
                result = self._run_overlay(guest_ms=None, timeout_ms=timeout_ms, fast_forward=False, count=count)
            else:
                result = self._step_native(count, timeout_ms=timeout_ms,
                                           if_state_seq=initial.get("state_seq"), start_count=initial.get("icount"))
            if getattr(self, "_hooks", None):
                hits, operator = self._dispatch_rust_hooks(result)
                if hits:
                    result.update(hook_hits=hits, status=self._raw_status(), outcome="hook",
                                  coincident_operator_stop=operator)
                    self._execution_event("hook-step", result)
            return result
        except BaseException as error:
            if getattr(self, "_watch_ranges", None) and not self.closed:
                self._close_after_error(error)
            raise

    def _step_native(self, count, *, timeout_ms, if_state_seq=None, start_count=None):
        deadline = time.monotonic() + timeout_ms / 1000
        try:
            reply = self.probe.step(count, timeout=timeout_ms / 1000, if_state_seq=if_state_seq)
            if reply.get("paused") is not True:
                raise RustDOSProbeError("Rust-DOS did not confirm a paused step")
        except BaseException as error:
            try:
                self._paused_status()
            except BaseException as cleanup:
                error.add_note(f"Could not confirm pause after step: {cleanup}")
                self._close_after_error(error)
            raise
        reason = reply.get("reason")
        result = {**reply, "run": self.run_id, "backend": "rust-dos", "state": "paused",
                  "outcome": reason, "requested_steps": count, "mode": "into",
                  "completed": reason == "step", "steps": count if reason == "step" else 0}
        if reason == "step" and start_count is not None:
            # Trace collection does its own counter, page and cursor checks.
            # A public counted step also needs a matching current pause.
            from .rust_dos_step import verify_into
            try:
                status = self.probe.status(timeout=deadline - time.monotonic())
                verify_into(start_count, count, reply, status)
            except BaseException as error:
                self._close_after_error(error)
                raise
            result.update(status=status, icount_delta=status["icount"] - start_count)
        if reply.get("reason") in ("watchpoint", "breakpoint"):
            status = self._raw_status()
            if (status.get("paused") is not True
                    or any(status.get(k) != reply.get(k) for k in ("state_seq", "stop_seq", "icount", "cs_ip"))
                    or (status.get("stop") or {}).get("reason") != reply["reason"]):
                raise RustDOSProbeError("Breakpoint changed during step readback")
            if type(start_count) is int and type(status.get("icount")) is int:
                # Native watchpoints fire before the step-limit check. Both can
                # land at the very same boundary. Keep both facts in the result.
                observed = status["icount"] - start_count
                if not 0 <= observed <= count:
                    raise RustDOSProbeError("Inconsistent guest count at an interrupted native step")
                result.update(steps=observed, completed=observed == count)
            result.update(outcome=reply["reason"], status=status)
            self._describe_run_stop(result)
        if reply.get("reason") == "program_exit":
            status = self._raw_status()
            if (status.get("paused") is not True or (status.get("stop") or {}).get("exit") != reply.get("exit")
                    or status.get("stop_seq") != reply.get("stop_seq")):
                raise RustDOSProbeError("Program exit changed during step readback")
            result.update(outcome=self._stop_outcome(status, "program_exit"), status=status)
        self._execution_event("step", result)
        return result

    def keyboard_type(self, text, *, hold_ms=40, gap_ms=40):
        from .keyboard_input import validate_keyboard
        validate_keyboard(text=text, hold_ms=hold_ms, gap_ms=gap_ms)
        # Native /type sends consecutive edges without the requested 40 ms
        # intervals. Use the same tick scheduling for default and custom text.
        if self.deterministic or (hold_ms, gap_ms) != (40, 40):
            from .rust_dos_keyboard import paced_input, validate_pacing
            params = dict(text=text, hold_ms=hold_ms, gap_ms=gap_ms)
            validate_pacing(params, deterministic=self.deterministic)
            return paced_input(self, **params)
        if getattr(self, "_keyboard_leases", {}):
            raise ValueError("Release held keyboard leases before typing text")
        self._check_program(self._raw_status())
        return self._input_result("keyboard-type", self.probe.type_text(text), length=len(text))

    def script(self, script=None, *, script_id=None, timeout_ms=60000):
        from .debugger import DebugSession
        from .operation_budget import request_deadline

        # Reuse the stored-script version and content checks, result bindings,
        # failure cleanup and artifact format of the foreground DOS workspace.
        if not self._history:
            raise ValueError("Scripts require a project database")
        deadline = request_deadline(self, timeout_ms)
        with self.probe.request_budget(deadline):
            return DebugSession.script(self, script, script_id=script_id, timeout_ms=timeout_ms)

    def screen_text(self):
        return {
            "run": self.run_id,
            "backend": "rust-dos",
            "text": self.probe.screen_text(),
        }

    def close(self):
        if self.closed:
            return {"closed": True, "already_closed": True}
        self.closed = True
        # Neither the live frame cache nor native input IDs survive teardown,
        # even if the process or history cleanup reports an error.
        self._frame_timeline = None
        self._frame_input_ops = []
        self._frame_pending_ops = []
        self._tap_owners = {}
        failures = []

        def cleanup(action):
            try:
                return action()
            except BaseException as error:
                failures.append(error)

        if self.probe is not None:
            self.probe.before_mutation = None
            cleanup(self.probe.close)
        code = self.probe.returncode if self.probe is not None else None
        result = {"closed": True, "process_reaped": code is not None, "returncode": code}
        if getattr(self, "_viewer", None) is not None:
            result["viewer"] = cleanup(self._viewer.close)
        if self._launch_alias is not None:
            result["alias"] = cleanup(self._launch_alias.close)
        live = getattr(self.project, "_live_debuggers", None)
        if live is not None and self in live:
            live.remove(self)
        if self._history:
            from .project import now

            def end_run():
                with self.project.transaction(True):
                    self.project.db.execute(
                        "UPDATE debug_runs SET ended=?,state=? WHERE id=?",
                        (now(), result["state"], self.run_id),
                    )

            result["state"] = "failed" if failures else "closed"
            cleanup(lambda: self._event("close", result))
            cleanup(end_run)
        if failures:
            for other in failures[1:]:
                failures[0].add_note(f"Additional Rust-DOS cleanup failure: {other}")
            raise failures[0]
        return result
