"""Core fDisBull session adapter for the rust-dos debug server.

DOSBox-X remains the default backend.  This adapter exposes the operations
needed for a bounded DOS debug session without pretending that rust-dos has
DOSBox-X's fast-forward, windowed or full debugger surface.
"""

from __future__ import annotations

import base64
import hashlib
import json
import struct
import tempfile
import time
import uuid
from pathlib import Path

from .dos_launch import LaunchAlias, guest_name
from .rust_dos_probe import RustDOSProbe, RustDOSProbeError


class RustDOSSession:
    """One owned rust-dos process started at the target's DOS entry point."""

    backend_name = "rust-dos"
    native_hooks_available = False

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
        if target != filename:
            self._launch_alias = LaunchAlias(self.game_dir, target, source_data)
        self.target = target
        self.run_id = uuid.uuid4().hex
        self.closed = False
        self._on_spawn = _on_spawn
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
        try:
            self.probe = RustDOSProbe(
                executable,
                self.game_dir,
                boot_timeout=min(300.0, boot_timeout_ms / 1000.0),
            )
            self.rpc = self.probe
            self.probe.start()
            ready = self.probe.wait_ready(timeout=min(300.0, boot_timeout_ms / 1000.0))
            self.initial_stop = self.probe.start_program(
                target, timeout=min(300.0, boot_timeout_ms / 1000.0)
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
                            "stopped",
                            json.dumps(self.metadata),
                        ),
                    )
            live = getattr(project, "_live_debuggers", None)
            if live is not None:
                live.append(self)
            self._ready = ready
        except BaseException:
            if self.probe is not None:
                self.probe.close()
            if self._launch_alias is not None:
                self._launch_alias.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def _capabilities(self):
        return {
            "backend": "rust-dos",
            "protocol": "http-loopback",
            "status": True,
            "registers": True,
            "memory": True,
            "run": True,
            "pause": True,
            "step": True,
            "screen_text": True,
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
        status = self._raw_status()
        return {
            "run": self.run_id,
            "version": self.version["id"],
            "live": not self.closed,
            "backend": "rust-dos",
            "state": "paused" if status.get("paused") else "running",
            "capabilities": self.metadata["capabilities"],
            "native_hooks_available": False,
            **status,
        }

    def registers(self):
        raw = self.probe.registers()
        status = self.probe.status()
        cpu_mode = status.get("cpu_mode") or ("real" if raw.get("cs") else "unknown")
        # rust-dos reports the DOS machine's V86 execution mode.  For DOS
        # source mapping this is the ordinary real-mode guest unless the
        # register snapshot says otherwise.
        if cpu_mode == "v86" and not raw.get("system", {}).get("code32"):
            cpu_mode = "real"
        segments = {
            name: raw.get(name, "0000") for name in ("cs", "ds", "es", "ss", "fs", "gs")
        }
        result = dict(raw)
        result.update(
            cpu_mode=cpu_mode,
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
        return result

    def memory(self, address, *, cs=None, length=16):
        if type(length) is not int or not 1 <= length <= 65536:
            raise ValueError("length must be between 1 and 65536")
        if isinstance(address, dict):
            space = address.get("space")
            if space == "segmented":
                query = f"{address['segment']}:{address['offset']}"
            elif space == "linear":
                query = f"0x{int(address['offset'], 16):X}"
            else:
                raise ValueError("Unsupported memory address space")
        elif isinstance(address, str) and address:
            query = address
        else:
            raise ValueError("memory requires a string or address object")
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
            "length": length,
            "data_base64": encoded,
            "hex": data.hex(),
            "backend": "rust-dos",
        }

    def _address_string(self, address, cs=None):
        """Translate a static DOS address, or pass a runtime address through."""
        if isinstance(address, dict):
            space = address.get("space")
            if space == "segmented":
                segment = int(str(address["segment"]), 16)
                offset = int(str(address["offset"]), 16)
                if not 0 <= segment <= 0xFFFF or not 0 <= offset <= 0xFFFF:
                    raise ValueError("segmented address is outside 16-bit DOS range")
                return f"{segment:04X}:{offset:04X}", None
            if space == "linear":
                linear = int(str(address["offset"]), 16)
                if not 0 <= linear <= 0xFFFFF:
                    raise ValueError("linear address is outside 20-bit DOS range")
                return f"lin:0x{linear:05X}", linear
            raise ValueError("Unsupported address space")
        if not isinstance(address, str) or not address.strip():
            raise ValueError("address requires a string or address object")
        value = address.strip()
        if value.lower().startswith(("lin:", "phys:")) or ":" in value:
            return value, None
        try:
            document = self.project._document(self.version["id"])
            dos = document["dos"]
        except (AttributeError, KeyError, TypeError) as error:
            raise ValueError("static DOS mapping is unavailable for this project") from error
        fmt = self.project.meta.get("format")
        header = dos.get("header_fields") or {}
        registers = self._entry_registers or {}
        try:
            segments = registers.get("segments") or registers
            entry_cs = int(segments.get("cs", "0"), 16)
        except (TypeError, ValueError) as error:
            raise ValueError("static mapping needs the entry CS register") from error
        runtime_load = entry_cs if fmt == "COM" else entry_cs - int(header.get("e_cs", 0))
        if not 0 <= runtime_load <= 0xFFFF:
            raise ValueError("runtime load segment is outside DOS range")
        static_load = int(dos.get("load_segment", 0))
        static_base = int(dos.get("image_base", 0))
        module_size = int(dos.get("module_size", 0))
        try:
            linear, selector = self.project._dos_parse_address(value, cs)
        except (AttributeError, TypeError, ValueError) as error:
            raise ValueError("static DOS address could not be parsed") from error
        if selector is None:
            selector = static_load
        selector = int(selector)
        offset = linear - static_base
        if not 0 <= offset < module_size:
            raise ValueError("address is outside the original mapped DOS module")
        runtime_cs = selector + runtime_load - static_load
        ip = linear - selector * 16
        if not 0 <= runtime_cs <= 0xFFFF or not 0 <= ip <= 0xFFFF:
            raise ValueError("static breakpoint translation would wrap the segment")
        return f"{runtime_cs:04X}:{ip:04X}", linear

    @staticmethod
    def _breakpoint_items(raw, fallback, key):
        items = raw.get(key) if isinstance(raw, dict) else None
        if not isinstance(items, list) or not items:
            items = [{"addr": fallback}]
        normalized = []
        for item in items:
            if not isinstance(item, dict):
                item = {"addr": str(item)}
            else:
                item = dict(item)
            item.setdefault("breakpoint_id", item.get("addr", fallback))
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
        raw = self.probe.add_breakpoint(runtime_address)
        items = self._breakpoint_items(raw, runtime_address, "breakpoints")
        for item in items:
            item["breakpoint_id"] = item.get("addr", runtime_address)
        primary = next(
            (item for item in items if item.get("addr") == runtime_address),
            items[0],
        )
        result = {
            "run": self.run_id,
            "backend": "rust-dos",
            "address": runtime_address,
            "project_address": hex(project_address) if project_address is not None else None,
            "breakpoint_id": primary["breakpoint_id"],
            "breakpoints": items,
            "native": raw,
        }
        return result

    def delete_breakpoint(self, breakpoint_id):
        if isinstance(breakpoint_id, dict):
            breakpoint_id = breakpoint_id.get("breakpoint_id") or breakpoint_id.get("addr")
        if not isinstance(breakpoint_id, str) or not breakpoint_id:
            raise ValueError("breakpoint_id must identify a breakpoint")
        if breakpoint_id.startswith("wp:"):
            raw = self.probe.remove_watchpoint(breakpoint_id[3:])
        else:
            raw = self.probe.remove_breakpoint(breakpoint_id)
        return {"run": self.run_id, "backend": "rust-dos",
                "deleted": breakpoint_id, "native": raw}

    def watchpoint(self, address, *, cs=None, access="w", length=1):
        if access == "r":
            raise ValueError("rust-dos watchpoints detect writes, not reads")
        if access not in ("w", "rw"):
            raise ValueError("rust-dos watchpoint access must be w or rw")
        if type(length) is not int or length not in (1, 2, 4):
            raise ValueError("watchpoint length must be 1, 2 or 4")
        runtime_address, project_address = self._address_string(address, cs)
        raw = self.probe.add_watchpoint(runtime_address, length=length)
        items = self._breakpoint_items(raw, runtime_address, "watchpoints")
        for item in items:
            item["watchpoint_id"] = "wp:" + item.get("addr", runtime_address)
        primary = next(
            (item for item in items if item.get("addr") == runtime_address),
            items[0],
        )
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
        return result

    def delete_watchpoint(self, watchpoint_id):
        if isinstance(watchpoint_id, dict):
            watchpoint_id = watchpoint_id.get("watchpoint_id") or watchpoint_id.get("addr")
        if not isinstance(watchpoint_id, str) or not watchpoint_id:
            raise ValueError("watchpoint_id must identify a watchpoint")
        address = watchpoint_id[3:] if watchpoint_id.startswith("wp:") else watchpoint_id
        raw = self.probe.remove_watchpoint(address)
        return {"run": self.run_id, "backend": "rust-dos",
                "deleted": watchpoint_id, "native": raw}

    @staticmethod
    def _key_name(key):
        names = {"-": "minus", "=": "equals", "[": "leftbracket", "]": "rightbracket",
                 ";": "semicolon", "'": "quote", ",": "comma", ".": "period",
                 "/": "slash", "\\": "backslash", "`": "backquote", "esc": "escape"}
        return names.get(key, key)

    def keyboard_press(self, key, *, modifiers=(), hold_ms=40, gap_ms=40):
        from .keyboard_input import validate_keyboard
        validate_keyboard(key=key, modifiers=modifiers, hold_ms=hold_ms, gap_ms=gap_ms)
        mapped = self._key_name(key)
        self.probe.key(mapped, action="press", modifiers=modifiers, hold_ms=hold_ms)
        return {"run": self.run_id, "backend": "rust-dos", "key": mapped,
                "delivered": True}

    def keyboard_key_down(self, key):
        from .keyboard_input import KEYS
        if key not in KEYS:
            raise ValueError("Unknown physical keyboard key")
        mapped = self._key_name(key)
        self.probe.key(mapped, action="down")
        leases = getattr(self, "_key_leases", {})
        token = uuid.uuid4().hex
        leases[token] = mapped
        self._key_leases = leases
        return {"run": self.run_id, "backend": "rust-dos", "key": mapped,
                "lease": token, "claim": "Physical make queued; game consumption not established."}

    def keyboard_key_up(self, lease):
        leases = getattr(self, "_key_leases", {})
        if not isinstance(lease, str) or lease not in leases:
            raise ValueError("Unknown, consumed or unrelated input lease")
        key = leases.pop(lease)
        self.probe.key(key, action="up")
        return {"run": self.run_id, "backend": "rust-dos", "key": key,
                "lease": lease, "consumed": True,
                "claim": "Physical break queued; release must be observed."}

    def keyboard_state(self):
        status = self._raw_status()
        return {"run": self.run_id, "backend": "rust-dos",
                "keyboard": {"pending_events": None, "owned_keys": list(getattr(self, "_key_leases", {}))},
                "input": status.get("input") or status.get("inputs")}

    def click(self, x, y, *, button="left", hold_ms=80, **_):
        if type(x) is not int or type(y) is not int or not 0 <= x <= 4095 or not 0 <= y <= 4095:
            raise ValueError("click coordinates must be between 0 and 4095")
        if button not in ("left", "right", "middle"):
            raise ValueError("button must be left, right or middle")
        if type(hold_ms) is not int or not 1 <= hold_ms <= 1000:
            raise ValueError("hold_ms must be between 1 and 1000")
        self.probe.mouse(x, y, action="click", button=button, hold_ms=hold_ms)
        return {"run": self.run_id, "backend": "rust-dos", "x": x, "y": y,
                "button": button, "delivered": True}

    def mouse_move(self, x, y):
        if type(x) is not int or type(y) is not int or not 0 <= x <= 4095 or not 0 <= y <= 4095:
            raise ValueError("mouse coordinates must be between 0 and 4095")
        self.probe.mouse(x, y, action="move", button="left", hold_ms=0)
        return {"run": self.run_id, "backend": "rust-dos", "x": x, "y": y}

    def _artifact(self, name, kind, data, metadata):
        project = self.project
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
        self.probe.trace_start(count=count)
        try:
            run = self.run(timeout_ms=timeout_ms, fast_forward=fast_forward)
            raw = self.probe.trace_query(last_n=count)
        finally:
            try:
                self.probe.trace_stop()
            except RustDOSProbeError:
                pass
        events = raw.get("entries") if isinstance(raw, dict) else []
        if not isinstance(events, list):
            events = []
        result = {"run": self.run_id, "backend": "rust-dos",
                  "requested_count": count, "complete": len(events) >= count,
                  "events": events, "execution": run}
        data = json.dumps(result).encode("utf-8")
        return self._artifact(name, "trace", data,
                              {"event_count": len(events),
                               "complete": result["complete"], "run": self.run_id})

    def save_state(self, name="checkpoint.sav", *, max_bytes=None):
        if not isinstance(name, str) or not name or Path(name).name != name:
            raise ValueError("state name must be a file name")
        if max_bytes is not None and (type(max_bytes) is not int or not 1 <= max_bytes <= 256 * 1024 * 1024):
            raise ValueError("max_bytes must be between 1 and 256 MiB")
        with tempfile.TemporaryDirectory(prefix="fdisbull-rust-dos-state-") as directory:
            path = Path(directory) / "state.sav"
            self.probe.save_state(path)
            data = path.read_bytes()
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
        data = bytes(row["data"])
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise ValueError("Stored state hash mismatch")
        with tempfile.TemporaryDirectory(prefix="fdisbull-rust-dos-state-") as directory:
            path = Path(directory) / "state.sav"
            path.write_bytes(data)
            result = self.probe.load_state(path, strict_match=True)
        result.update(run=self.run_id, backend="rust-dos", artifact=artifact)
        return result

    def run(
        self, *, timeout_ms=10000, guest_ms=None, fast_forward=False, stop_on_hook=False
    ):
        if type(timeout_ms) is not int or not 1 <= timeout_ms <= 600000:
            raise ValueError("timeout_ms must be between 1 and 600000")
        if guest_ms is not None and (
            type(guest_ms) is not int or not 1 <= guest_ms <= 3600000
        ):
            raise ValueError("guest_ms must be between 1 and 3600000")
        if type(fast_forward) is not bool:
            raise ValueError("fast_forward must be boolean")
        if stop_on_hook:
            raise ValueError(
                "rust-dos has no native hooks; stop_on_hook is unavailable"
            )
        initial = self.probe.status()
        if initial.get("paused") is not True:
            self.probe.pause()
            initial = self.probe.status()
        before_ns = int(initial.get("activity", {}).get("emulated_ns", 0))
        self.probe.resume()
        started = time.monotonic()
        deadline = started + timeout_ms / 1000.0
        last = initial
        outcome = "timeout"
        try:
            while (remaining := deadline - time.monotonic()) > 0:
                last = self.probe.status()
                if last.get("paused") is True or last.get("stop"):
                    stop = last.get("stop") or {}
                    reason = stop.get("reason") if isinstance(stop, dict) else None
                    outcome = "breakpoint" if reason else "pause"
                    break
                if guest_ms is not None:
                    elapsed_ns = (
                        int(last.get("activity", {}).get("emulated_ns", 0)) - before_ns
                    )
                    if elapsed_ns >= guest_ms * 1_000_000:
                        outcome = "guest_time"
                        self.probe.pause()
                        last = self.probe.status()
                        break
                time.sleep(min(0.05, max(0, remaining)))
            else:
                outcome = "timeout"
                self.probe.pause()
                last = self.probe.status()
        except BaseException:
            try:
                self.probe.pause()
            except RustDOSProbeError:
                pass
            raise
        return {
            "run": self.run_id,
            "backend": "rust-dos",
            "outcome": outcome,
            "state": "paused" if last.get("paused") else "running",
            "guest_ms": guest_ms,
            "fast_forward_requested": fast_forward,
            "fast_forward_effective": False,
            "status": last,
        }

    def resume(self):
        self.probe.resume()
        return self.status()

    def pause(self):
        self.probe.pause()
        return self.status()

    def step(self, count=1):
        if type(count) is not int or count < 1:
            raise ValueError("count must be a positive integer")
        result = self.probe.step(count)
        return {**result, "run": self.run_id, "backend": "rust-dos"}

    def keyboard_type(self, text, **_):
        self.probe.type_text(text)
        return {"run": self.run_id, "backend": "rust-dos", "delivered": True}

    def screen_text(self):
        return {
            "run": self.run_id,
            "backend": "rust-dos",
            "text": self.probe.screen_text(),
        }

    def screenshot(self, name="screenshot.png", **_):
        png = self.probe.screenshot()
        if len(png) < 24 or not png.startswith(b"\x89PNG\r\n\x1a\n"):
            raise RustDOSProbeError("Rust-DOS returned an invalid screenshot")
        width, height = struct.unpack(">II", png[16:24])
        return {
            "run": self.run_id,
            "backend": "rust-dos",
            "name": name,
            "width": width,
            "height": height,
            "bytes": len(png),
            "png_base64": base64.b64encode(png).decode("ascii"),
        }

    def close(self):
        if self.closed:
            return {"closed": True, "already_closed": True}
        self.closed = True
        failure = None
        try:
            if self.probe is not None:
                process = self.probe.process
                self.probe.close()
                code = process.returncode if process is not None else None
            else:
                code = None
        except BaseException as error:
            failure = error
            code = self.probe.returncode if self.probe is not None else None
        finally:
            if self._launch_alias is not None:
                try:
                    self._launch_alias.close()
                except BaseException as error:
                    if failure is None:
                        failure = error
            live = getattr(self.project, "_live_debuggers", None)
            if live is not None and self in live:
                live.remove(self)
        if failure is not None:
            raise failure
        return {"closed": True, "process_reaped": code is not None}
