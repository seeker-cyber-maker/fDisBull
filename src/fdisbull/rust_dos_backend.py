"""Core fDisBull session adapter for the rust-dos debug server.

The opt-in adapter owns one headless process. DOSBox-X remains the default.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import struct
import tempfile
import time
import uuid
from pathlib import Path

from .dos_launch import LaunchAlias, guest_name
from .rust_dos_probe import RustDOSProbe, RustDOSProbeError
from .rust_dos_edits import RustDOSEditsMixin


class RustDOSSession(RustDOSEditsMixin):
    """One owned rust-dos process started at the target's DOS entry point."""

    backend_name = "rust-dos"
    native_hooks_available = False
    register_radix = 16

    def __init__(
        self,
        project,
        executable,
        game_dir,
        *,
        version=None,
        boot_timeout_ms=240000,
        window=False,
        _on_spawn=None,
    ):
        if type(window) is not bool:
            raise ValueError("window must be boolean")
        if window:
            raise ValueError("rust-dos currently supports headless sessions only")
        if type(boot_timeout_ms) is not int or not 1 <= boot_timeout_ms <= 300000:
            raise ValueError("boot_timeout_ms must be between 1 and 300000")
        if project.meta["format"] not in ("MZ", "COM"):
            raise ValueError("rust-dos sessions require a DOS MZ or COM target")
        self.project = project
        self.version = project.version(version)
        if self.version["parent"] is not None:
            raise ValueError("rust-dos launch requires the original project version")
        self.game_dir = Path(game_dir).expanduser().resolve(strict=True)
        if not self.game_dir.is_dir():
            raise ValueError("Expected an existing game directory")
        filename = project.meta["filename"]
        source = (self.game_dir / filename).resolve(strict=True)
        if source.parent != self.game_dir or not source.is_file():
            raise ValueError("Target must be a regular file directly inside game_dir")
        source_data = source.read_bytes()
        source_sha256 = hashlib.sha256(source_data).hexdigest()
        if source_sha256 != project.meta["source_sha256"]:
            raise ValueError("Game executable does not match the project source hash")
        executable = Path(executable).expanduser().resolve(strict=True)
        if not executable.is_file():
            raise ValueError("Expected an executable rust-dos binary")
        target = guest_name(filename, source_sha256, project.meta["format"])
        self._launch_alias = None
        self.target = target
        self.run_id = uuid.uuid4().hex
        self.closed = False
        self.metadata = {
            "backend": "rust-dos",
            "fdisbull_version": __import__("fdisbull").__version__,
            "source_sha256": source_sha256,
            "version_sha256": self.version["sha256"],
            "executable": str(executable),
            "emulator_sha256": hashlib.sha256(executable.read_bytes()).hexdigest(),
            "game_dir": str(self.game_dir),
            "target": target,
            "runtime_profile": "rust-dos-debug-v1",
            "window_requested": False,
            "fast_forward": False,
            "native_hooks_available": False,
        }
        self.probe = None
        self.rpc = None
        self._history = False
        try:
            if target != filename:
                self._launch_alias = LaunchAlias(self.game_dir, target, source_data)
            self.probe = RustDOSProbe(
                executable,
                self.game_dir,
                boot_timeout=min(300.0, boot_timeout_ms / 1000.0),
            )
            self.rpc = self.probe
            deadline = time.monotonic() + boot_timeout_ms / 1000

            def remaining():
                budget = deadline - time.monotonic()
                if budget <= 0:
                    raise RustDOSProbeError("Rust-DOS launch exceeded the startup budget")
                return budget

            self.probe.start()
            if _on_spawn is not None:
                _on_spawn(self.probe.process)
            self.probe.wait_ready(timeout=remaining())
            self.initial_stop = self.probe.start_program(
                target, timeout=remaining()
            )
            self._entry_registers = (
                self.initial_stop.get("registers") or self.probe.registers()
            )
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

    def _event(self, operation, evidence):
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
            if isinstance(state, str) and state:
                project.db.execute(
                    "UPDATE debug_runs SET state=? WHERE id=? AND ended IS NULL",
                    (state, self.run_id),
                )

    def _capabilities(self):
        return {
            "backend": "rust-dos",
            "protocol": "http-loopback",
            "status": True,
            "registers": True,
            "memory": True,
            "write_memory": True,
            "write_registers": True,
            "guest_clock": self.probe.capabilities["timing"]["guest_clock"],
            "program_exit": True,
            "wait": self.probe.capabilities["timing"]["guest_clock"],
            "run": True,
            "pause": True,
            "step": True,
            "screen_text": True,
            "script": True,
            "keyboard_type": True,
            "screenshot": True,
            "fast_forward": False,
            "controlled_window": False,
            "breakpoints": True,
            "watchpoints": "write",
            "keyboard_press": True,
            "mouse": True,
            "trace": True,
            "save_states": True,
            "full_debug_session": False,
        }

    def _raw_status(self):
        if self.closed:
            raise RustDOSProbeError("Rust-DOS session is closed")
        return self.probe.status()

    def status(self):
        from .debug_semantics import contract

        status = self._raw_status()
        return {
            **status,
            "run": self.run_id,
            "version": self.version["id"],
            "live": not self.closed,
            "backend": "rust-dos",
            "state": "paused" if status.get("paused") else "running",
            "capabilities": self.metadata["capabilities"],
            "semantics": contract(self.backend_name),
            "native_hooks_available": False,
        }

    def registers(self):
        raw = self.probe.registers()
        status = self.probe.status()
        system = raw.get("system") or {}
        native_mode = system.get("mode") or raw.get("cpu_mode") or status.get("cpu_mode", "unknown")
        cpu_mode = native_mode
        # Preserve the native mode alongside the DOS-compatible mode. Only a
        # confirmed 16-bit V86 paragraph mapping qualifies for source projection.
        if native_mode == "v86" and system.get("code32") is False:
            try:
                code = system["segments"]["cs"]
                if (int(code["base"], 16) == int(raw["cs"], 16) * 16
                        and int(code["limit"], 16) == 0xFFFF):
                    cpu_mode = "real"
            except (KeyError, TypeError, ValueError):
                pass
        segments = {
            name: raw.get(name, "0000") for name in ("cs", "ds", "es", "ss", "fs", "gs")
        }
        result = dict(raw)
        result.update(
            cpu_mode=cpu_mode,
            native_cpu_mode=native_mode,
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
        if cpu_mode == "real" and "cs" in raw and "ip" in raw:
            result["project_address"] = self.project_address({
                "space": "segmented", "segment": raw["cs"], "offset": raw["ip"]
            })
        else:
            result["source_mapping"] = "No qualified real-mode DOS instruction pointer"
        return result

    def memory(self, address, *, cs=None, length=16):
        if type(length) is not int or not 1 <= length <= 65536:
            raise ValueError("length must be between 1 and 65536")
        # Project CS:IP and runtime segment registers are distinct address spaces.
        if isinstance(address, str) and re.fullmatch(r"(?i)[cdefgs]s:[0-9a-f]{1,4}", address):
            if cs is not None:
                raise ValueError("Do not combine a segment register with a static CS")
            segment, offset = address.split(":")
            address = {"space": "segmented", "segment": self.probe.registers()[segment.lower()],
                       "offset": offset}
        query, project_address = self._address_string(address, cs, length=length)
        raw = self.probe.memory(query, length=length)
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

    def _dos_mapping(self):
        """Compute the original image displacement from the program-entry stop."""
        if hasattr(self, "_image_mapping"):
            return self._image_mapping
        try:
            dos = self.project._document(self.version["id"])["dos"]
            entry = self._entry_registers
            entry_cs = int((entry.get("segments") or entry)["cs"], 16)
            entry_ip = int(entry.get("ip") or entry.get("instruction_pointer"), 16)
            com = self.project.meta["format"] == "COM"
            header = dos["header_fields"]
            runtime_load = entry_cs - (0 if com else header["e_cs"])
            expected_ip = 0x100 if com else header["e_ip"]
            base = dos["image_base"]
            size = dos["module_size"]
            shift = runtime_load - dos["load_segment"]
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise ValueError("Static DOS mapping is unavailable for this project") from error
        if entry_ip != expected_ip or not (0 if com else 0x10) <= runtime_load <= 0xFFFF:
            raise ValueError("Runtime entry does not establish a DOS load segment")
        if base != dos["load_segment"] * 16 + (0x100 if com else 0):
            raise ValueError("Inconsistent DOS image base")
        if size <= 0 or base + shift * 16 + size > 0x100000:
            raise ValueError("Runtime image would require A20 wrapping")
        self._image_mapping = dos, shift
        return self._image_mapping

    def project_address(self, address):
        """Project an explicitly qualified runtime address inside the DOS image."""
        try:
            dos, shift = self._dos_mapping()
            runtime = int(str(address["offset"]), 16)
            if address["space"] == "segmented":
                segment = int(str(address["segment"]), 16)
                if not 0 <= segment <= 0xFFFF or not 0 <= runtime <= 0xFFFF:
                    return None
                runtime += segment * 16
            elif address["space"] != "linear":
                return None
            linear = runtime - shift * 16
            if 0 <= linear - dos["image_base"] < dos["module_size"]:
                return hex(linear)
        except (ValueError, TypeError, KeyError):
            pass
        return None

    def _address_string(self, address, cs=None, *, length=1):
        """Numeric strings, including CS:IP, name project addresses."""
        if isinstance(address, dict):
            space = address.get("space")
            if space == "segmented":
                segment = int(str(address["segment"]), 16)
                offset = int(str(address["offset"]), 16)
                if not 0 <= segment <= 0xFFFF or not 0 <= offset <= 0x10000 - length:
                    raise ValueError("segmented address is outside 16-bit DOS range")
                if segment * 16 + offset + length > 0x100000:
                    raise ValueError("Runtime address would require A20 wrapping")
                return f"{segment:04X}:{offset:04X}", None
            if space == "linear":
                linear = int(str(address["offset"]), 16)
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
        if registers["cpu_mode"] != "real":
            raise ValueError("Static DOS addresses require real mode")
        if registers["paused"] is not True:
            raise ValueError("Static DOS addresses require a paused guest")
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

    def _expected_image(self):
        if not hasattr(self, "_relocated_image"):
            dos, shift = self._dos_mapping()
            base, size = dos["image_base"], dos["module_size"]
            region = next((r for r in self.project.regions(self.version["id"]) if r.start == base), None)
            if region is None or len(region.data) < size:
                raise ValueError("Missing original DOS module bytes")
            image = bytearray(region.data[:size])
            for relocation in dos["relocations"]:
                index = relocation["linear_address"] - base
                if not 0 <= index <= size - 2:
                    raise ValueError("Relocation is outside the original mapped DOS module")
                word = struct.unpack_from("<H", image, index)[0]
                struct.pack_into("<H", image, index, (word + shift) & 0xFFFF)
            self._relocated_image = bytes(image)
        return self._relocated_image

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

    @staticmethod
    def _native_item(items, runtime_address):
        # Stock rust-dos lists addresses in bare linear hex even for CS:IP requests.
        first, last = runtime_address.split(":")
        linear = int(last, 16)
        if first not in ("lin", "phys"):
            linear += int(first, 16) * 16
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

    def breakpoint(self, address, *, cs=None, access="x", length=1, view="static"):
        if view not in ("static", "execute"):
            raise ValueError("Breakpoint view must be static or execute")
        if access not in ("x", "r", "w", "rw"):
            raise ValueError("access must be x, r, w, or rw")
        if type(length) is not int or length < 1:
            raise ValueError("length must be a positive integer")
        if access != "x":
            result = self.watchpoint(address, cs=cs, access=access, length=length)
            result["breakpoint_id"] = result.get("watchpoint_id")
            result["breakpoints"] = result.get("watchpoints", [])
            return result
        if length != 1:
            raise ValueError("Execution breakpoints use one instruction address")
        runtime_address, project_address = self._address_string(address, cs)
        verification = dict(bytes_verified=False, static_bytes_verified=False, verification_view=None)
        if project_address is not None:
            if view == "execute":
                raise ValueError("Rust-DOS does not support execution-view disassembly")
            runtime_address, verification = self._verify_instruction(address, cs, project_address)
        raw = self.probe.add_breakpoint(runtime_address)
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
        self._event("breakpoint", result)
        return result

    def delete_breakpoint(self, breakpoint_id):
        if isinstance(breakpoint_id, dict):
            breakpoint_id = breakpoint_id.get("breakpoint_id") or breakpoint_id.get("addr")
        if not isinstance(breakpoint_id, str) or not breakpoint_id:
            raise ValueError("breakpoint_id must identify a breakpoint")
        if breakpoint_id.startswith("wp:"):
            return self.delete_watchpoint(breakpoint_id)
        raw = self.probe.remove_breakpoint(breakpoint_id)
        result = {"run": self.run_id, "backend": "rust-dos",
                  "deleted": breakpoint_id, "native": raw}
        self._event("delete-breakpoint", result)
        return result

    def watchpoint(self, address, *, cs=None, access="w", length=1):
        if access != "w":
            raise ValueError("Rust-DOS supports write-only watchpoints")
        if type(length) is not int or length not in (1, 2, 4):
            raise ValueError("watchpoint length must be 1, 2 or 4")
        runtime_address, project_address = self._address_string(address, cs, length=length)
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
        self._event("data-breakpoint", result)
        return result

    def delete_watchpoint(self, watchpoint_id):
        if isinstance(watchpoint_id, dict):
            watchpoint_id = watchpoint_id.get("watchpoint_id") or watchpoint_id.get("addr")
        if not isinstance(watchpoint_id, str) or not watchpoint_id:
            raise ValueError("watchpoint_id must identify a watchpoint")
        address = watchpoint_id[3:] if watchpoint_id.startswith("wp:") else watchpoint_id
        raw = self.probe.remove_watchpoint(address)
        result = {"run": self.run_id, "backend": "rust-dos",
                  "deleted": watchpoint_id, "native": raw}
        self._event("delete-watchpoint", result)
        return result

    @staticmethod
    def _key_name(key):
        names = {"-": "minus", "=": "equals", "[": "leftbracket", "]": "rightbracket",
                 ";": "semicolon", "'": "quote", ",": "comma", ".": "period",
                 "/": "slash", "\\": "backslash", "`": "backquote", "esc": "escape"}
        return names.get(key, key)

    def _input_result(self, operation, reply, **fields):
        if reply.get("ok") is not True or reply.get("cancelled"):
            raise RustDOSProbeError("Rust-DOS declined input")
        result = {"run": self.run_id, "backend": "rust-dos", "op": reply.get("op"),
                  "delivered": reply.get("done") is True, **fields}
        self._event(operation, result)
        return result

    def keyboard_press(self, key, *, modifiers=(), hold_ms=40, gap_ms=40):
        from .keyboard_input import validate_keyboard
        validate_keyboard(key=key, modifiers=modifiers, hold_ms=hold_ms, gap_ms=gap_ms)
        mapped = self._key_name(key)
        if gap_ms != 40:
            raise ValueError("Rust-DOS does not support custom key gaps")
        reply = self.probe.key(mapped, action="press", modifiers=modifiers, hold_ms=hold_ms)
        return self._input_result("keyboard-press", reply, key=mapped)

    def keyboard_key_down(self, key):
        from .keyboard_input import KEYS
        if key not in KEYS:
            raise ValueError("Unknown physical keyboard key")
        mapped = self._key_name(key)
        leases = getattr(self, "_keyboard_leases", {})
        if mapped in leases.values():
            raise ValueError("Key already has a live lease")
        reply = self.probe.key(mapped, action="down")
        if reply.get("done") is not True:
            raise RustDOSProbeError("Key-down delivery was not acknowledged")
        token = uuid.uuid4().hex
        leases[token] = mapped
        self._keyboard_leases = leases
        return {"run": self.run_id, "backend": "rust-dos", "key": mapped,
                "lease": token, "claim": "Physical make queued; game consumption not established."}

    def keyboard_key_up(self, lease):
        leases = getattr(self, "_keyboard_leases", {})
        if not isinstance(lease, str) or lease not in leases:
            raise ValueError("Unknown, consumed or unrelated input lease")
        key = leases[lease]
        reply = self.probe.key(key, action="up")
        if reply.get("done") is not True:
            raise RustDOSProbeError("Key-up delivery was not acknowledged")
        del leases[lease]
        return {"run": self.run_id, "backend": "rust-dos", "key": key,
                "lease": lease, "consumed": True,
                "claim": "Physical break queued; release must be observed."}

    def keyboard_state(self):
        status = self._raw_status()
        return {"run": self.run_id, "backend": "rust-dos",
                "keyboard": {"pending_events": None, "owned_keys": list(getattr(self, "_keyboard_leases", {}))},
                "input": status.get("input") or status.get("inputs")}

    def click(self, x, y, *, button="left", hold_ms=80):
        if type(x) is not int or type(y) is not int or not 0 <= x <= 4095 or not 0 <= y <= 4095:
            raise ValueError("click coordinates must be between 0 and 4095")
        if button not in ("left", "right", "middle"):
            raise ValueError("button must be left, right or middle")
        if type(hold_ms) is not int or not 1 <= hold_ms <= 1000:
            raise ValueError("hold_ms must be between 1 and 1000")
        reply = self.probe.mouse(x, y, action="click", button=button, hold_ms=hold_ms)
        return self._input_result("click", reply, x=x, y=y, button=button)

    def mouse_move(self, x, y):
        if type(x) is not int or type(y) is not int or not 0 <= x <= 4095 or not 0 <= y <= 4095:
            raise ValueError("mouse coordinates must be between 0 and 4095")
        self.probe.mouse(x, y, action="move", button="left", hold_ms=0)
        return {"run": self.run_id, "backend": "rust-dos", "x": x, "y": y}

    def _artifact(self, name, kind, data, metadata):
        project = self.project
        metadata = {**metadata, "backend": self.backend_name}
        if hasattr(project, "_debug_artifact"):
            return project._debug_artifact(self.run_id, name, kind, data, metadata)
        return {"name": name, "kind": kind,
                "sha256": hashlib.sha256(data).hexdigest(),
                "bytes": len(data), "metadata": metadata,
                "data_base64": base64.b64encode(data).decode("ascii")}

    def trace(self, name="trace.json", *, count=512, timeout_ms=10000, fast_forward=False):
        if type(count) is not int or not 1 <= count <= 10000:
            raise ValueError("count must be between 1 and 10000")
        if type(timeout_ms) is not int or not 1 <= timeout_ms <= 600000:
            raise ValueError("timeout_ms must be between 1 and 600000")
        if type(fast_forward) is not bool:
            raise ValueError("fast_forward must be boolean")
        from .external_files import _file_name
        _file_name(name)
        if self._raw_status().get("paused") is not True:
            raise ValueError("Pause the guest before tracing")
        # The native trace budget only stops recording. A counted step also
        # stops execution, so a short trace cannot run past its last event.
        self.probe.trace_start(count=count)
        try:
            step = self.step(count, timeout_ms=timeout_ms)
            raw = self.probe.trace_query(last_n=count)
        finally:
            if not self.closed:
                with self.probe.request_budget(None):
                    self.probe.trace_stop(timeout=2.0)
        events = raw.get("entries")
        if not isinstance(events, list) or len(events) > count:
            raise RustDOSProbeError("Rust-DOS returned invalid trace entries")
        complete = len(events) == count and not raw.get("truncated") and not raw.get("dropped")
        result = {"run": self.run_id, "backend": "rust-dos",
                  "requested_count": count, "complete": complete,
                  "truncated": raw.get("truncated"), "dropped": raw.get("dropped"),
                  "fast_forward_requested": fast_forward, "fast_forward_effective": False,
                  "events": events, "execution": step}
        data = json.dumps(result).encode("utf-8")
        return self._artifact(name, "trace", data,
                              {"event_count": len(events),
                               "complete": result["complete"], "run": self.run_id})

    def save_state(self, name="checkpoint.sav", *, max_bytes=None):
        from .external_files import _file_name

        _file_name(name)
        if getattr(self, "_keyboard_leases", {}):
            raise ValueError("Release held keys before saving a checkpoint")
        if max_bytes is not None and (type(max_bytes) is not int or not 1 <= max_bytes <= 256 * 1024 * 1024):
            raise ValueError("max_bytes must be between 1 and 256 MiB")
        with tempfile.TemporaryDirectory(prefix="fdisbull-rust-dos-state-") as directory:
            path = Path(directory) / "state.sav"
            self.probe.save_state(path)
            data = path.read_bytes()
        if not data:
            raise RustDOSProbeError("Rust-DOS returned an empty checkpoint")
        if max_bytes is not None and len(data) > max_bytes:
            raise ValueError("rust-dos state exceeds the byte budget")
        metadata = {**self.metadata, "format": "rust-dos-native",
                    "disk_restore": False,
                    "checkpoint_scope": "rust-dos machine state; mounted files are not in this checkpoint"}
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
        with tempfile.TemporaryDirectory(prefix="fdisbull-rust-dos-state-") as directory:
            path = Path(directory) / "state.sav"
            path.write_bytes(data)
            try:
                result = self.probe.load_state(path, strict_match=True)
                # Native restore clears breakpoints, watchpoints and remote input.
                # Do not send releases from the previous timeline into the new one.
                self._keyboard_leases = {}
                self.probe.arm_exit_stop()
            except BaseException as error:
                self._close_after_error(error)
                raise
        result.update(run=self.run_id, backend="rust-dos", artifact=artifact, disk_restore=False,
                      program_exit_armed=True, breakpoints_cleared=True, input_leases_cleared=True)
        self._event("load-state", result)
        return result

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
        if (status.get("stop") or {}).get("reason") == "program_exit" and not status.get("program"):
            raise ValueError("DOS program has ended; load a checkpoint or stop the session")

    def run(
        self, *, timeout_ms=10000, guest_ms=None, fast_forward=False, stop_on_hook=False
    ):
        from .debugger import bounded

        bounded(timeout_ms, "timeout_ms", 1, 600000)
        if guest_ms is not None:
            bounded(guest_ms, "guest_ms", 1, 3600000)
        if type(fast_forward) is not bool:
            raise ValueError("fast_forward must be boolean")
        if stop_on_hook is not False:
            raise ValueError("rust-dos has no native hooks")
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
            except Exception as cleanup_error:
                error.add_note(f"Could not confirm pause: {cleanup_error}")
                self._close_after_error(error)
            raise

        elapsed_ns = self._guest_ns(status) - before_ns
        if elapsed_ns < 0:
            raise RustDOSProbeError("Rust-DOS guest clock moved backwards")
        stop = status.get("stop") or {}
        reason = stop.get("reason")
        if reason not in ("pause", "request", None):
            outcome = reason
        if reason == "program_exit" and status.get("program") == "":
            outcome = "guest_tsr" if (stop.get("exit") or {}).get("resident") else "guest_exit"
        result = {
            "run": self.run_id, "backend": "rust-dos",
            "outcome": outcome, "state": "paused", "timed_out": outcome == "timeout",
            "guest_ms": guest_ms, "requested_guest_ms": guest_ms,
            "guest_elapsed_ms": elapsed_ns / 1_000_000,
            "host_elapsed_ms": round((time.monotonic() - started) * 1000, 3),
            "fast_forward_requested": fast_forward, "fast_forward_effective": False,
            "status": status, "hook_hits": [],
        }
        self._event("run", result)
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

    def step(self, count=1, *, timeout_ms=30000):
        from .debugger import bounded

        bounded(count, "count", 1, 1000000)
        bounded(timeout_ms, "timeout_ms", 1, 600000)
        self._check_program(self._raw_status())
        try:
            reply = self.probe.step(count, timeout=timeout_ms / 1000)
        except RustDOSProbeError as error:
            try:
                self._paused_status()
            except Exception:
                self._close_after_error(error)
            raise
        result = {**reply, "run": self.run_id, "backend": "rust-dos", "state": "paused",
                  "completed": reply.get("reason") == "step"}
        if reply.get("paused") is not True:
            raise RustDOSProbeError("Rust-DOS did not confirm a paused step")
        self._event("step", result)
        return result

    def keyboard_type(self, text, *, hold_ms=40, gap_ms=40):
        from .keyboard_input import validate_keyboard
        validate_keyboard(text=text, hold_ms=hold_ms, gap_ms=gap_ms)
        if (hold_ms, gap_ms) != (40, 40):
            raise ValueError("Rust-DOS uses native text pacing")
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

    def screenshot(self, name="screenshot.png", *, grid=False, grid_step=32, encoding="png"):
        from .external_files import _file_name

        _file_name(name)
        if encoding != "png":
            raise ValueError("Rust-DOS screenshots require PNG encoding")
        if grid and not hasattr(self.project, "debug_grid"):
            raise ValueError("Screenshot grids require a project database")
        png = self.probe.screenshot()
        if len(png) < 24 or not png.startswith(b"\x89PNG\r\n\x1a\n"):
            raise RustDOSProbeError("Rust-DOS returned an invalid screenshot")
        width, height = struct.unpack(">II", png[16:24])
        metadata = {"width": width, "height": height, "encoding": "png"}
        raw = self._artifact(name[:248] + ".raw.png" if grid else name, "screenshot", png, metadata)
        if grid:
            return self.project.debug_grid(raw["artifact"], name=name, step=grid_step)
        if "data_base64" in raw:
            raw["png_base64"] = raw.pop("data_base64")
        return {**raw, "run": self.run_id, "backend": self.backend_name,
                "width": width, "height": height, "bytes": len(png)}

    def close(self):
        if self.closed:
            return {"closed": True, "already_closed": True}
        self.closed = True
        failures = []

        def cleanup(action):
            try:
                return action()
            except BaseException as error:
                failures.append(error)

        if self.probe is not None:
            cleanup(self.probe.close)
        code = self.probe.returncode if self.probe is not None else None
        result = {"closed": True, "process_reaped": code is not None, "returncode": code}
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
