"""Project layers and hooks against an isolated, paused Rust-DOS guest."""
import base64
import hashlib
import time

from .code_layers import LayerSessionMixin, limit
from .debug_state import integer
from .rust_dos_probe import RustDOSProbeError
from .rust_dos_overlay import RustDOSOverlayMixin


class RustDOSLayerMixin(RustDOSOverlayMixin, LayerSessionMixin):
    def _view(self, address, *, cs=None, length=16, view="ram"):
        limit(length, "length", 1, 65536)
        if view not in ("ram", "execute"):
            raise ValueError("view must be ram or execute")
        self._layer_setup()
        before = self._search_paused()
        linear, runtime, _ = self._layer_address(address, cs=cs, length=length)
        if runtime < 0x500:
            raise ValueError("Layer address is below conventional DOS RAM")
        result = self.memory({"space": "linear", "offset": runtime}, length=length)
        if before != self._search_paused():
            raise ValueError("Guest changed during code inspection")
        data = bytes.fromhex(result["hex"])
        ram = data
        if view == "execute":
            data = self._overlay_view(runtime, ram)
        result.update(sha256=hashlib.sha256(data).hexdigest(), project_address=hex(linear),
                      runtime_address=hex(runtime), layer_generation=self._layer_generation,
                      view=view, execute_overlay=data != ram, ram_bytes=ram.hex(),
                      native_fetch_overlay=False, hex=data.hex(), data_base64=base64.b64encode(data).decode())
        return result

    def layers(self, active=None, *, conflict="stop"):
        points = getattr(self, "_access_points", {})
        if points and active is not None:
            if any(p["view"] != "layered" for p in points.values()):
                if active:
                    self._require_native_execution()
            elif any(p["access"] == "x" for p in points.values()) and active != self._layers:
                raise ValueError("Remove layered execution points before changing the layer stack")
        if (active is not None and not getattr(self, "_cpu_delta_load_depth", 0)
                and (getattr(self, "_cpu_delta_history", None) or {}).get("frozen")):
            raise ValueError("CPU delta partial state is frozen, layer transition refused")
        return super().layers(active, conflict=conflict)

    def code(self, address, *, cs=None, length=32, view="execute"):
        result = super().code(address, cs=cs, length=length, view=view)
        if result["execute_overlay"]:
            result["evidence"] = "projected execute bytes over live RAM, no native fetch observed"
        return result

    def _configure_layers(self, params):
        overlay = {}
        for chunk in params["execute"]:
            before = base64.b64decode(chunk["before"], validate=True)
            after = base64.b64decode(chunk["after"], validate=True)
            overlay.update({chunk["address"] + i: pair for i, pair in enumerate(zip(before, after, strict=True))})
        # Each write uses native compare-and-replace and a stop sequence. The
        # shared transition code closes on partial or unconfirmed changes.
        initial = self._search_paused()
        for chunk in params["ram"]:
            before = base64.b64decode(chunk["before"], validate=True)
            after = base64.b64decode(chunk["after"], validate=True)
            self.write_memory({"space": "linear", "offset": chunk["address"]},
                              after.hex(), expected_hex=before.hex())
        final = self._search_paused()
        if any(initial[k] != final[k] for k in ("program", "cs", "ip", "cr0", "cpu_mode")):
            raise RustDOSProbeError("CPU context changed during layer transition")
        self._overlay = overlay
        method = "paused_substitution" if overlay else None
        feature = getattr(self, "_native_feature", None)
        if overlay and callable(feature) and feature("step_fetch_accumulator_v1") is True:
            method = "guarded_fetch_or_paused_substitution"
        return dict(generation=self._layer_generation + 1, backend="rust-dos",
                    execute_method=method,
                    native_fetch_overlay=False,
                    atomic=False, paused=True, verified_ranges=len(params["ram"]))

    def _restore_layer_state(self, state):
        self._overlay = {}
        if state:
            super()._restore_layer_state(state)
        else:
            self._layer_setup()
            self._ram_base = {}
            self._ram_applied = {}
            self._layers = []
            self._layer_generation += 1
            self._layer_generations[self._layer_generation] = []

    def hook(self, address, *, actions, once=True, max_hits=1, cs=None, access="x", length=1):
        if access not in ("x", "w"):
            raise ValueError("Rust-DOS hooks require native execution or value-change points")
        self._arming_hook = True
        try:
            return super().hook(address, actions=actions, once=once, max_hits=max_hits, cs=cs,
                                access=access, length=length)
        finally:
            self._arming_hook = False

    def _remove_hook_breakpoint(self, bp):
        self.delete_breakpoint(bp)

    def _hook_registers(self, registers):
        seq, raw = self._edit_context()
        values = {}
        for name, change in registers.items():
            if int(raw[name], 16) != integer(change["expected"]):
                raise ValueError("Hook register precondition failed for " + name)
            values[name] = integer(change["value"])
        return self._checked_cpu_write(seq, values)

    def _checked_cpu_write(self, seq, values):
        self.probe.write_registers(values, state_seq=seq)
        _, actual = self._edit_context()
        if any(int(actual[key], 16) != value for key, value in values.items()):
            raise RustDOSProbeError("Rust-DOS register readback mismatch")
        return dict(verified=True, registers=values)

    def _hook_redirect(self, address):
        _, target, _ = self._layer_address(address)
        seq, _ = self._edit_context()
        self._checked_cpu_write(seq, {"cs": target >> 4, "eip": target & 15})
        return dict(runtime_linear=hex(target), cs=hex(target >> 4), ip=hex(target & 15))

    def _execution_site(self, address, cs, linear):
        length = min(15, self.static_base + self.module_size - linear)
        if cs is not None:
            length = min(length, 0x10000 - (linear - self.project._dos_parse_address(address, cs)[1] * 16))
        code = self.code(address, cs=cs, length=length, view="execute")
        if not code["instructions"]:
            raise ValueError("No complete runtime instruction at execution-view breakpoint")
        instruction = code["instructions"][0]
        runtime = f'{int(instruction["cs"], 16):04X}:{int(instruction["ip"], 16):04X}'
        return runtime, dict(bytes_verified=True, static_bytes_verified=False, verification_view="execute",
                             runtime_bytes=instruction["bytes"], project_cs=code["project_cs"],
                             generation=code["generation"])

    def _dispatch_rust_hooks(self, result):
        """Consume each hook hit at this pause, retaining independent operator stops."""
        why = result.get("stop_reason") or {}
        identifiers = why.get("breakpoint_ids") or [why.get("breakpoint_id")]
        control = [key for key in identifiers if key in self._hooks]
        native = (result.get("status") or {}).get("stop") or {}
        hits = []
        for key in control:
            hit = self._dispatch_hook(dict(stop_reason=dict(why, kind="breakpoint", breakpoint_id=key),
                                           native_stop=native))
            hits.append(hit)
        return hits, len(control) != len(identifiers)

    def _run_with_hooks(self, guest_ms, timeout_ms, fast_forward, stop_on_hook):
        started = time.monotonic()
        deadline = started + timeout_ms / 1000
        initial = self._guest_ns(self._raw_status())
        hits = []
        duration, timeout = guest_ms, timeout_ms
        while True:
            result = self._run_once(guest_ms=duration, timeout_ms=timeout, fast_forward=fast_forward)
            dispatched, operator = self._dispatch_rust_hooks(result)
            if not dispatched:
                break
            hits.extend(dispatched)
            result["status"] = self._raw_status()
            if stop_on_hook:
                result.update(outcome="hook", coincident_operator_stop=operator)
                break
            if operator:
                break
            timeout = int((deadline - time.monotonic()) * 1000)
            if timeout <= 0:
                result.update(outcome="timeout", timed_out=True)
                break
            if guest_ms is not None:
                now = self._guest_ns(result["status"])
                elapsed = (now // 1_000_000 - initial // 1_000_000 if self.deterministic
                           else (now - initial) // 1_000_000)
                duration = guest_ms - elapsed
                if duration <= 0:
                    result["outcome"] = "guest_time"
                    break
        result.update(hook_hits=hits, requested_guest_ms=guest_ms, guest_ms=guest_ms,
                      guest_elapsed_ms=(self._guest_ns(result["status"]) - initial) / 1_000_000,
                      host_elapsed_ms=round((time.monotonic() - started) * 1000, 3))
        if self.deterministic and guest_ms is not None:
            target = initial // 1_000_000 + guest_ms
            final = self._guest_ns(result["status"])
            result.update(guest_start_ns=initial, guest_stop_ns=final, until_ms=target,
                          guest_boundary_delta_ns=final - target * 1_000_000)
        return result
