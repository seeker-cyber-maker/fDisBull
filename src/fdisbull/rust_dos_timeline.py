"""Deterministic Rust-DOS draw observations and private live history.

Rust-DOS 1.10 counts detected draws at retrace in activity.frames_drawn.
Its host /api/frames stream and its picture-hash wait are not frame stops.
Only a measured increase of one counts. The paused picture can include
later writes, and an unchanged refresh need not count at all.
"""

import base64
from contextlib import contextmanager
from copy import deepcopy
import io
import time

from PIL import Image

from .debug_timeline import (FrameTimelineSessionMixin, _encoded, _sha, timeline_locked,
                             validate_edges, validate_schedule)
from .rust_dos_composition import check_pixels, composition
from .rust_dos_deterministic import require_same_draw_stop
from .rust_dos_native_fetch import _same
from .rust_dos_probe import RustDOSProbeError
from .rust_dos_retrace import latch, check_retrace, tap_eligible, tap_receipt


# Stock until_ms stops at whole guest milliseconds. Do not speculate and
# restore to refine a coarse sample: native loads clear remote input and
# breakpoints, and frames_drawn itself is not part of the saved machine.
_SAMPLE_MS = 1
_MAX_SAMPLES = 640  # Preserve the old 128 x 5 ms nominal guest-time budget.
_STEP_LIMIT = 4096
_RETRACE_UNIT = "one timed VGA latch at a paused CPU boundary"
_RENDER_UNIT = "one requested debugger composition at a timed VGA latch pause"


def validate_draw_image(observation):
    if observation not in ("checkpoint", "first_observed"):
        raise ValueError("Draw image observation must be checkpoint or first_observed")


def _png(meta, rgb):
    png = io.BytesIO()
    Image.frombytes("RGB", (meta["width"], meta["height"]), rgb).save(png, "PNG")
    return png.getvalue()


def draw_step_limit(sampling, max_steps):
    if sampling in ("guest-ms", "retrace", "render"):
        if max_steps is not None:
            raise ValueError("max_steps requires step sampling")
        return None
    if sampling != "step":
        raise ValueError("Draw sampling must be guest-ms, retrace, render or step")
    if max_steps is None:
        return 256
    if type(max_steps) is not int or not 1 <= max_steps <= _STEP_LIMIT:
        raise ValueError("max_steps must be in 1..4096 per draw")
    return max_steps


class RustDOSTimelineMixin(FrameTimelineSessionMixin):
    _timeline_taps = True
    _timeline_kind = "observed-draw"
    _timeline_unit = "one observed activity.frames_drawn increment at a later deterministic CPU stop"

    def _timeline_frame_keys(self):
        return sorted(k[6:] for k in getattr(self, "_keyboard_leases", {}) if k.startswith("frame:"))

    def _timeline_before_call(self, method, params=None):
        if not getattr(self, "_timeline_depth", 0):
            self._frame_input_ops = []
            self._frame_pending_ops = []
            self._tap_owners = {}
        super()._timeline_before_call(method, params)

    def _timeline_native(self):
        if self.closed or not self.deterministic or not getattr(self, "_history", False):
            raise ValueError("Rust-DOS draw history requires a live deterministic project session")

    @contextmanager
    def _timeline_owned(self):
        deadline = getattr(self, "_rpc_deadline", None)
        outer = self.probe._request_deadline
        if outer is not None:
            deadline = min(outer, deadline) if deadline else outer
        with super()._timeline_owned(), self.probe.request_budget(deadline):
            self._safe_draw_stop = False
            try:
                yield
            finally:
                self._safe_draw_stop = False

    def _timeline_fail(self, reason, *, close=False):
        # Keep an unambiguous early stop inspectable. Uncertain dispatches
        # and failed checkpoint restores retain the terminal cleanup path.
        super()._timeline_fail(reason, close=close and not getattr(self, "_safe_draw_stop", False))

    def _interrupt_draw(self, status, message):
        safe = (status.get("paused") is True and type(status.get("input_queue")) is int
                and status["input_queue"] == 0 and status.get("frame_input") is None)
        inputs = None
        if safe and getattr(self, "_tap_owners", None):
            # A breakpoint may follow the release but precede the latch.
            # Verify that delivery at this pause, never on the next resume.
            # Missing or partial evidence leaves the terminal cleanup armed.
            inputs = self._draw_input_receipts(status)
            current = self._raw_status()
            require_same_draw_stop(status, current, "interrupted frame tap")
            if self._tap_owners or current.get("op") is not None:
                raise RustDOSProbeError("Unconfirmed interrupted frame tap")
        self._safe_draw_stop = safe
        error = RustDOSProbeError(message)
        unit = _RETRACE_UNIT if getattr(self, "_retrace_sampling", False) else self._timeline_unit
        if getattr(self, "_render_sampling", False):
            unit = _RENDER_UNIT
        error.result = dict(completed=False, unit=unit, status=status)
        if inputs is not None:
            error.result["inputs"] = inputs
        raise error

    def _disk_manifest(self):
        from .debugger import DebugSession

        return _sha(_encoded(DebugSession._disk_manifest(self)))

    def _timeline_admit(self):
        self._require_native_execution()
        self._require_no_ranges()
        self._check_checkpoint_guards()
        if (getattr(self, "_cpu_delta_history", None) or {}).get("frozen"):
            raise ValueError("CPU delta partial state is frozen, frame operation refused")
        status = self._raw_status()
        self._check_program(status)
        if (status.get("paused") is not True or not status.get("deterministic")
                or getattr(self, "_hooks", {}) or getattr(self, "_layers", {})
                or self._mouse_leases or any(not k.startswith("frame:")
                                            for k in getattr(self, "_keyboard_leases", {}))):
            raise ValueError("Rust-DOS draw observation needs a paused guest without hooks, layers or other leases")
        if status.get("input_queue") and not getattr(self, "_frame_input_ops", ()):
            raise ValueError("Drain queued input before draw observation")
        return status

    def _timeline_start_admit(self):
        # A queued tap can advance or be discarded by a dirty rewind. Refuse
        # to replace that history before the initial checkpoint is eligible.
        status = self._timeline_admit()
        if getattr(self, "_keyboard_leases", {}):
            raise ValueError("Release held keys before saving a checkpoint")
        queued = status.get("input_queue")
        if type(queued) is not int or queued != 0 or getattr(self, "_frame_input_ops", ()):
            raise ValueError("Drain queued frame input before starting a new timeline")
        if status.get("quiescent") is not True:
            raise ValueError("Timeline capture requires a quiescent stop")

    def _timeline_input_state(self):
        return set(self._timeline_frame_keys()), 32

    def _timeline_edge_ownership(self, edges, held):
        from .rust_dos_keyboard import validate_guest_chord

        current = set(held)
        for edge in edges:
            if edge["pressed"]:
                validate_guest_chord(edge["key"], current)
            current = super()._timeline_edge_ownership([edge], current)
        return current

    def _timeline_edges(self, edges, history=None, *, reserved=False, input_state=None):
        validate_edges(edges, allow_taps=True)
        normalized = [dict(key="escape" if e["key"] == "esc" else e["key"], pressed=e["pressed"])
                      for e in edges]
        held = self._timeline_edge_ownership(normalized, set(self._timeline_frame_keys()))
        if history is not None and (held or len(edges) > 2):
            raise ValueError("Rust-DOS timeline checkpoints require paired down/up edges for at most one key per draw")
        if history is not None and edges and history["current_dirty"]:
            raise ValueError("Advance before queuing another timeline tap")
        if len(getattr(self, "_frame_input_ops", ())) + len(getattr(self, "_frame_pending_ops", ())) >= 32:
            raise ValueError("Advance before queuing more frame batches")
        if not normalized:
            return dict(frame_keys=sorted(held), queued=0)
        if history is not None:
            if history["input_events_used"] + len(edges) > 4096:
                raise ValueError("Frame timeline cumulative input budget exhausted")
            if not reserved:
                self._timeline_prepare_forward(history, self._timeline_input_reservation(normalized))
        batch = [dict(type="key", key=self._key_name(e["key"]), action="down" if e["pressed"] else "up")
                 for e in normalized]
        initial = self._raw_status()
        seq = initial["state_seq"]
        tap = tap_eligible(self, batch)
        try:
            if tap:
                reply = self.probe.native_control("frame_tap", {"events": batch, "frame_start": True},
                                                   timeout=5.0, if_state_seq=seq)
            else:
                reply = self.probe._json_request("POST", "/api/input/batch", batch, timeout=5.0,
                                                 accept=(200, 202), if_state_seq=seq)
            if not self._input_acknowledged(reply) or not reply.get("held"):
                raise RustDOSProbeError("Missing paused frame input receipt")
            if tap:
                if (reply.get("frame_start_requested") is not True or reply.get("held") is not True
                        or reply["op"] <= 0 or reply["queued"] != 2):
                    raise RustDOSProbeError("Missing native frame tap acknowledgement")
                self._tap_owners = {reply["op"]: dict(emu_ns=self._guest_ns(initial),
                                                     frames_drawn=self._draw_count(initial),
                                                     icount=initial["icount"], cs_ip=initial["cs_ip"],
                                                     cpu_mode=initial["cpu_mode"], controls={})}
            self._keyboard_leases = {"frame:" + key: self._key_name(key) for key in held}
            self._frame_input_ops = [*getattr(self, "_frame_input_ops", ()), reply["op"]]
            result = self._input_result("frame-input-batch", reply, frame_keys=sorted(held), edges=normalized)
        except BaseException as error:
            self._close_after_error(error)
            raise
        if history is not None:
            history["current_dirty"] = True
            history["input_events_used"] += len(edges)
            point = history["points"][history["cursor"]]
            history["inputs"].append(dict(point=point["id"], frame=point["frame"], edges=normalized))
        return result

    @staticmethod
    def _draw_count(status):
        count = (status.get("activity") or {}).get("frames_drawn")
        if type(count) is not int or count < 0:
            raise RustDOSProbeError("Missing native frames_drawn counter")
        return count

    def _draw_input_receipts(self, status, *, consume=True):
        # The native queue excludes End sentinels. The next input tick can
        # fall several draws later. Poll only by op ID, never resend edges
        # or advance beyond a draw to obtain a completion acknowledgement.
        pending = getattr(self, "_frame_pending_ops", ())
        queued = getattr(self, "_frame_input_ops", ())
        receipts = []
        for op in (*pending, *queued):
            result = self.input_result(op)
            native = result["native"]
            delivered_ns = None
            if result["delivered"]:
                delivered_ns = native["end"].get("emu_ns")
                if type(delivered_ns) is not int or not 0 <= delivered_ns <= self._guest_ns(status):
                    raise RustDOSProbeError("Invalid frame input delivery clock")
            elif (result["state"] != "pending" or native.get("error") is not None
                  or native.get("end") is not None or native.get("superseded_by") is not None):
                raise RustDOSProbeError("Frame input failed")
            receipts.append(dict(op=op, state=result["state"], delivered=result["delivered"],
                                 delivered_ns=delivered_ns, follow_up=op in pending))
            owner = getattr(self, "_tap_owners", {}).get(op)
            if owner is not None:
                receipts[-1].update(tap_receipt(status, native, op, result["delivered"], owner))
                if consume and result["delivered"]:
                    del self._tap_owners[op]
        if consume:
            self._frame_input_ops = []
            self._frame_pending_ops = [r["op"] for r in receipts if not r["delivered"]]
        return receipts

    def _image_matches_draw_stop(self, meta, status):
        video = status.get("video") or {}
        geometry = video.get("frame") or {}
        return (meta["state_revision"] == status["state_seq"]
                and meta["frames_drawn"] == self._draw_count(status)
                and meta["video_mode"] == video.get("mode")
                and meta["width"] == geometry.get("width") and meta["height"] == geometry.get("height"))

    def _draw_sample(self, step, *, reason="time"):
        """Bind an RGB24 digest and input receipts to one observed CPU stop."""
        status = step["status"]
        stop = status.get("stop") or {}
        if (status.get("paused") is not True or stop.get("reason") != reason
                or stop.get("op") != step["op"] or not status.get("cs_ip")
                or any(type(status.get(k)) is not int or status[k] < 0
                       for k in ("state_seq", "stop_seq", "icount"))):
            raise RustDOSProbeError("Missing paused draw identity")
        # A pending queue can drain several samples later. Observe it here
        # without changing ownership or marking later receipts as follow-ups.
        receipts = self._draw_input_receipts(status, consume=not status["input_queue"])
        render = reason == "retrace" and getattr(self, "_render_sampling", False)
        if render:
            receipt = composition(status, step["op"])
            meta, rgb = self._frame(render_op=step["op"])
            check_pixels(receipt, meta, rgb)
        else:
            meta, rgb = self._frame()
        current = self._raw_status()
        if render and composition(current, step["op"]) != receipt:
            raise RustDOSProbeError("Completed composition changed during readback")
        drawn = self._draw_count(status)
        if (not self._image_matches_draw_stop(meta, status)
                or (current.get("stop") or {}).get("op") != step["op"]
                or (current.get("stop") or {}).get("reason") != reason):
            raise RustDOSProbeError("Draw changed during screenshot")
        require_same_draw_stop(status, current, "screenshot")
        sample = dict(frame_id=meta["frame_id"], frame_sha256=meta["frame_sha256"], pixel_format="RGB24",
                      width=meta["width"], height=meta["height"], video_mode=meta["video_mode"],
                      frames_drawn=drawn, guest_ns=self._guest_ns(status), cs_ip=status["cs_ip"],
                      cpu_mode=status["cpu_mode"], program=status["program"],
                      icount=status["icount"], state_revision=status["state_seq"], stop_seq=status["stop_seq"],
                      op=step["op"], input_queue=status["input_queue"], inputs=receipts,
                      exact_renderer_boundary=False)
        if render:
            sample["completed_render"] = receipt
        return sample, (meta, rgb)

    def _draw_cpu(self, status, raw):
        from .rust_dos_boundary import _registers

        if (status.get("paused") is not True or not status.get("cs_ip") or not status.get("cpu_mode")
                or any(type(status.get(k)) is not int or status[k] < 0 for k in ("state_seq", "stop_seq", "icount"))
                or any(type(raw.get(k)) is not int or raw[k] != status[k] for k in ("state_seq", "stop_seq"))
                or (raw.get("system") or {}).get("mode") != status.get("cpu_mode")):
            raise RustDOSProbeError("Draw step lacks a coherent CPU stop")
        regs = _registers(raw)
        if status["cs_ip"] not in (f'{regs["cs"]:04X}:{regs["eip"]:04X}', f'{regs["cs"]:04X}:{regs["eip"]:08X}'):
            raise RustDOSProbeError("Draw step register PC mismatch")
        return dict(icount=status["icount"], cpu_mode=status["cpu_mode"], cs_ip=status["cs_ip"],
                    program=status.get("program"),
                    registers=regs, guest_ns=self._guest_ns(status), draws=self._draw_count(status),
                    state_seq=status["state_seq"], stop_seq=status["stop_seq"])

    def _draw_step(self, previous, remaining):
        from .rust_dos_boundary import _registers

        # A native step may visit only part of a REP instruction. Capture
        # both stopped register files without interpreting IP as retirement.
        step = self.probe.step(1, timeout=remaining / 1000, if_state_seq=previous["state_seq"])
        status = self._raw_status()
        stop = status.get("stop") or {}
        if (step.get("paused") is not True or status.get("paused") is not True
                or type(step.get("op")) is not int or step["op"] <= 0
                or type(stop.get("op")) is not int or step["op"] != stop["op"]
                or step.get("reason") != stop.get("reason")
                or any(type(step.get(k)) is not int for k in ("state_seq", "stop_seq", "icount"))
                or any(step.get(k) != status.get(k) for k in ("state_seq", "stop_seq", "icount", "cs_ip"))):
            raise RustDOSProbeError("Unconfirmed draw step")
        if step.get("reason") != "step":
            self._interrupt_draw(status, "Draw step interrupted by " + str(step.get("reason")))
        current = self._draw_cpu(status, self.probe.registers())
        if not isinstance(step.get("registers"), dict) or _registers(step["registers"]) != current["registers"]:
            raise RustDOSProbeError("Draw step registers disagree with stopped CPU")
        if current["program"] != previous["program"]:
            self._interrupt_draw(status, "DOS program changed during draw step")
        if (current["icount"] != previous["icount"] + 1 or current["guest_ns"] < previous["guest_ns"]
                or any(current[k] <= previous[k] for k in ("state_seq", "stop_seq"))):
            raise RustDOSProbeError("Draw step observations are not adjacent")
        return dict(op=step["op"], status=status), current

    def _native_draw_enabled(self):
        feature = getattr(self, "_native_feature", None)
        return callable(feature) and feature("next_draw") is True

    def _native_retrace_enabled(self):
        feature = getattr(self, "_native_feature", None)
        return callable(feature) and feature("next_retrace_v1") is True

    def _native_render_enabled(self):
        return self._native_retrace_enabled() and self._native_feature("next_render_v1") is True

    def _tap_control_window(self, previous, status, op):
        for owner in getattr(self, "_tap_owners", {}).values():
            if (type(op) is not int or op <= 0 or op in owner["controls"]
                    or not _same((status.get("stop") or {}).get("op"), op)):
                raise RustDOSProbeError("Unconfirmed frame tap resume")
            owner["controls"][op] = (self._guest_ns(previous), self._guest_ns(status),
                                     previous["icount"], status["icount"])

    def _next_draw(self, initial, before, target, remaining, *, retrace=False):
        # A queued frame batch is allowed. Do not retry a rejected or
        # ambiguous operation with the stock sampler. The owning timeline
        # closes the session on every unconfirmed dispatch or stop.
        require_same_draw_stop(initial, self._raw_status(), "native draw admission")
        self._check_program(initial)
        if (not isinstance(initial.get("deterministic"), dict) or not initial["deterministic"]
                or initial.get("op") is not None or not initial["state_seq"] >= initial["stop_seq"] > 0
                or (initial.get("quiescent") is not True and not initial["input_queue"])):
            raise RustDOSProbeError("Native draw requires a deterministic pause")
        start_key = "retrace_from" if retrace else "draw_from"
        start_value = latch(initial)["seq"] if retrace else before
        render = retrace and getattr(self, "_render_sampling", False)
        action = "next_render" if render else "next_retrace" if retrace else "next_draw"
        ack = self.probe.native_control(action, {"until_ms": target},
                                        if_state_seq=initial["state_seq"], timeout=min(2.0, remaining / 1000))
        op = ack.get("op")
        if (ack.get("ok") is not True or ack.get("paused") is not False
                or type(op) is not int or op <= 0
                or (render and ack.get("composition_requested") is not True)
                or type(ack.get(start_key)) is not int or ack[start_key] != start_value):
            raise RustDOSProbeError(f"Unconfirmed {action} operation")
        for owner in getattr(self, "_tap_owners", {}).values():
            owner.setdefault("resume", op)
        status = self._wait_deterministic(op, self.probe._request_deadline)
        stop = status.get("stop") or {}
        reason = stop.get("reason")
        timing = status.get("deterministic")
        clock = self._guest_ns(status)
        seq = status.get("stop_seq")
        if (status.get("paused") is not True or status.get("op") is not None
                or status.get("instance") != initial.get("instance")
                or not isinstance(timing, dict) or timing.get("until_ms", False) is not None
                or timing.get("draw_from", False) is not None or timing.get("retrace_from") is not None
                or stop.get("fast_resume") is not None
                or stop.get("draw" if retrace else "retrace") is not None
                or type(stop.get("op")) is not int or stop["op"] != op or not isinstance(reason, str) or not reason
                or type(seq) is not int or seq <= initial["state_seq"]
                or type(status.get("state_seq")) is not int or status["state_seq"] != seq
                or type(stop.get("seq")) is not int or stop["seq"] != seq
                or type(status.get("icount")) is not int or status["icount"] < initial["icount"]
                or type(stop.get("icount")) is not int or stop["icount"] != status["icount"]
                or type(status.get("input_queue")) is not int or status["input_queue"] < 0
                or type(stop.get("emu_ns")) is not int or stop["emu_ns"] != clock
                or clock < self._guest_ns(initial) or (reason == "time" and clock < target * 1_000_000)):
            raise RustDOSProbeError("Unconfirmed next_draw stop")
        self._tap_control_window(initial, status, op)
        counts = stop.get("draw")
        after = self._draw_count(status)
        if retrace:
            check_retrace(self, initial, status)
        elif (not isinstance(counts, dict) or type(counts.get("from")) is not int or counts["from"] != before
              or type(counts.get("to")) is not int or counts["to"] != after):
            raise RustDOSProbeError("Inconsistent next_draw counters")
        outcome = self._stop_outcome(status, "timeout" if status.get("client_wait_timed_out") else reason)
        result = dict(run=self.run_id, backend="rust-dos", state="paused", outcome=outcome,
                      deterministic=True, until_ms=target, op=op, status=status, sampling=action)
        self._describe_run_stop(result)
        self._execution_event("run", result)
        if reason != ("retrace" if retrace else "draw"):
            self._interrupt_draw(status, "Draw observation interrupted by " + outcome)
        if not retrace and after != before + 1:
            self._interrupt_draw(status, "Native draw counter skipped or regressed")
        return result

    def _timeline_step(self, history=None):
        initial = self._raw_status()
        before = self._draw_count(initial)
        previous = initial
        transition = None
        budget = getattr(self, "_draw_step_limit", None)
        if budget:
            cpu = self._draw_cpu(initial, self.probe.registers())
        retrace = getattr(self, "_retrace_sampling", False)
        native = retrace or (not budget and self._native_draw_enabled())
        if native:
            target = self._guest_ns(initial) // 1_000_000 + _MAX_SAMPLES * _SAMPLE_MS
        limit = budget or _MAX_SAMPLES
        for sample in range(1, limit + 1):
            remaining = int((self.probe._request_deadline - time.monotonic()) * 1000)
            if remaining <= 0:
                raise TimeoutError("Draw observation deadline expired")
            reason = "step" if budget else "time"
            if native and sample == 1:
                reason = "retrace" if retrace else "draw"
                step = self._next_draw(initial, before, target, remaining, retrace=retrace)
            elif budget:
                prior_cpu = cpu
                step, cpu = self._draw_step(prior_cpu, remaining)
            else:
                if native and self._guest_ns(previous) >= target * 1_000_000:
                    self._interrupt_draw(previous, "Input did not drain before the draw deadline")
                step = self._run_deterministic(guest_ms=_SAMPLE_MS, timeout_ms=remaining, fast_forward=False,
                                               expected_stop=previous)
            status = step["status"]
            if not (native and sample == 1):
                self._tap_control_window(previous, status, step.get("op"))
            if reason == "time" and step["outcome"] != "guest_time":
                self._interrupt_draw(status, "Draw observation interrupted by " + step["outcome"])
            if initial.get("program") and status.get("program") != initial["program"]:
                self._interrupt_draw(status, "DOS program changed during draw observation")
            after = self._draw_count(status)
            if retrace:
                if after < before or transition and latch(status) != transition["retrace"]["to"]:
                    self._interrupt_draw(status, "Input spanned more than one display latch")
            elif after - before not in (0, 1) or (transition is not None and after == before):
                self._interrupt_draw(status, "Native draw counter skipped or regressed")
            if type(status.get("input_queue")) is not int or status["input_queue"] < 0:
                raise RustDOSProbeError("Missing native input queue count")
            if not retrace and after == before:
                previous = status
                continue
            if transition is None:
                # Bracket the counter change with actual paused clocks. An
                # instruction may run past the requested millisecond tick.
                transition = dict(last_unchanged_ns=self._guest_ns(previous),
                                  first_changed_ns=self._guest_ns(status),
                                  sample=sample)
                if retrace:
                    transition.update(retrace=deepcopy(status["stop"]["retrace"]), until_ms=target)
                elif native:
                    transition.update(native_draw=deepcopy(status["stop"]["draw"]), until_ms=target)
                if budget:
                    transition.update(previous_stop=prior_cpu, first_stop=cpu, adjacent_native_steps=True,
                                      instruction_completed=None)
                first, capture = self._draw_sample(step, reason=reason)
            if status["input_queue"]:
                previous = status
                continue
            if sample == transition["sample"]:
                meta, final_capture = first, capture
            else:
                meta, final_capture = self._draw_sample(step, reason=reason)
            if history is not None:
                history["last_native_frame_id"] = meta["frame_id"]
            result = dict(unit=self._timeline_unit, completed=True, exact_renderer_boundary=False,
                          sampling="step" if budget else "next_draw" if native else "guest-ms",
                          state="paused", frame_id=meta["frame_id"], frame_sha256=meta["frame_sha256"],
                          frames_drawn_before=before, frames_drawn=after, samples=sample, inputs=meta["inputs"],
                          draw_observation=transition, first_observed=first,
                          input_drain_ns=self._guest_ns(status) - transition["first_changed_ns"],
                          guest_start_ns=self._guest_ns(initial), guest_stop_ns=self._guest_ns(status),
                          state_revision=status["state_seq"], stop_seq=status["stop_seq"], op=step["op"])
            if retrace:
                result.update(sampling="retrace", unit=_RETRACE_UNIT,
                              retrace=transition["retrace"], draw_count_advanced=after > before)
                if getattr(self, "_render_sampling", False):
                    result.update(sampling="render", unit=_RENDER_UNIT,
                                  completed_render=deepcopy(first["completed_render"]))
            if history is not None:
                # Private handoff to _timeline_capture. Never serialize pixels
                # into the event log or keep an extra image on the session.
                result["_first_capture"] = capture
            elif budget and getattr(self, "_viewer_draws_left", 0):
                # Raw steps skip the regular run and timeline events.
                # Present once, at the last stop after any input drain.
                self._viewer_draws_left -= 1
                if not self._viewer_draws_left:
                    self._present_paused(final_capture)
            return result
        self._interrupt_draw(status, f"No single draw observed within {limit} deterministic samples")

    def _timeline_checkpoint(self, history):
        status = self._raw_status()
        if status.get("quiescent") is not True:
            raise ValueError("Timeline capture requires a quiescent stop")
        checkpoint = self._capture_native_checkpoint(max_bytes=history["max_state_bytes"])
        checkpoint["metadata"].update(disk_manifest=self._disk_manifest(),
                                      draw_snapshot=self._draw_snapshot(status))
        return checkpoint

    @staticmethod
    def _draw_snapshot(status):
        return dict(icount=status["icount"], emulated_ns=status["activity"]["emulated_ns"],
                    program=status["program"], cs_ip=status["cs_ip"])

    def _timeline_screenshot(self):
        receipt = getattr(self, "_checkpoint_render", None)
        if receipt is None:
            meta, rgb = self._frame()
        else:
            meta, rgb = self._frame(render_op=receipt["op"])
            check_pixels(receipt, meta, rgb)
            meta["completed_render"] = deepcopy(receipt)
        data = _png(meta, rgb)
        return dict(meta, format="png", encoding="png", sha256=_sha(data),
                    png_base64=base64.b64encode(data).decode(), exact_renderer_boundary=False)

    def _timeline_capture(self, history, *, boundary=None):
        if boundary is None:
            # No advance receipt exists at the initial point. Bracket the
            # native save and PNG with this process's paused stop identity.
            before = self._raw_status()
            point = super()._timeline_capture(history)
            require_same_draw_stop(before, self._raw_status(), "initial checkpoint")
            if (point["checkpoint"]["metadata"]["draw_snapshot"] != self._draw_snapshot(before)
                    or point["image"] is not None and not self._image_matches_draw_stop(point["image_metadata"], before)):
                raise RustDOSProbeError("Initial checkpoint and display differ")
            return point
        meta, rgb = boundary.pop("_first_capture")
        # Re-read the immutable composition for this checkpoint only
        # when no input drain followed it. Later pauses have their own
        # screenshot, even if the two images happen to be identical.
        receipt = boundary.get("completed_render")
        self._checkpoint_render = receipt if receipt and receipt["op"] == boundary["op"] else None
        try:
            point = super()._timeline_capture(history, boundary=boundary)
        finally:
            self._checkpoint_render = None
        # Only the final pause has a checkpoint. Keep the first stop's
        # independent identity even when both pauses show identical pixels.
        first = boundary["first_observed"]
        final = point["image_metadata"]
        if (final["frame_sha256"] != boundary["frame_sha256"]
                or meta["frame_sha256"] != first["frame_sha256"] or _sha(rgb) != first["frame_sha256"]):
            raise RustDOSProbeError("Timeline draw pixel identity mismatch")
        same_pixels = all(meta[k] == final[k] for k in ("width", "height", "frame_sha256"))
        extra = None if same_pixels else _png(meta, rgb)
        info = dict(meta, **deepcopy(first), format="png", encoding="png",
                    sha256=final["sha256"] if same_pixels else _sha(extra),
                    checkpoint_stop=boundary["samples"] == boundary["draw_observation"]["sample"])
        if boundary.get("sampling") in ("retrace", "render"):
            point["kind"] = "requested-composition" if receipt else "observed-retrace"
            info["retrace"] = deepcopy(boundary["retrace"])
        # The optional PNG shares the existing per-point image allowance.
        # Preserve the ordinary checkpoint if only that image fits.
        required = len(point["image"]) + len(_encoded(final)) + len(extra or b"") + len(_encoded(info))
        first["image_retained"] = required <= history["max_image_bytes"]
        if first["image_retained"]:
            point["first_metadata"] = info
            if extra is not None:
                point["first_image"] = extra
        point["envelope_sha256"] = _sha(_encoded(self._timeline_envelope(point)))
        point["bytes"] = self._timeline_point_bytes(point)
        return point

    def _timeline_envelope(self, point):
        envelope = super()._timeline_envelope(point)
        if "first_metadata" in point:
            envelope["first_metadata"] = point["first_metadata"]
        if "first_image" in point:
            envelope["first_image_sha256"] = _sha(point["first_image"])
        return envelope

    @staticmethod
    def _first_image_bytes(point):
        if "first_metadata" not in point:
            return 0
        return len(point.get("first_image", b"")) + len(_encoded(point["first_metadata"]))

    def _timeline_point_bytes(self, point):
        return super()._timeline_point_bytes(point) + self._first_image_bytes(point)

    @timeline_locked
    def timeline_image(self, name="timeline-frame.png", *, observation="checkpoint"):
        validate_draw_image(observation)
        if observation == "checkpoint":
            return super().timeline_image(name)
        history = self._timeline_require()
        point = history["points"][history["cursor"]]
        self._timeline_check_point(point)
        if point["kind"] not in (self._timeline_kind, "observed-retrace", "requested-composition"):
            raise ValueError("No observed draw at the initial timeline point")
        info = point.get("first_metadata")
        if info is None:
            raise ValueError("First observed image was not retained within max_image_bytes")
        current = info["checkpoint_stop"] and not history["current_dirty"]
        metadata = dict(deepcopy(info), timeline=history["id"], point=point["id"],
                        observation=observation, checkpoint_sha256=point["checkpoint"]["sha256"],
                        stored_frame=True, historical_reference=not current, current_machine=current)
        return self._artifact(name, "screenshot", point.get("first_image", point["image"]), metadata)

    def _timeline_materialize(self, history, point):
        checkpoint = super()._timeline_materialize(history, point)
        # The validated envelope binds these pixels to the native payload.
        # frame_id includes the runtime epoch and must change after a load.
        if point["image"] is not None:
            checkpoint["display"] = point["image_metadata"]
        return checkpoint

    def _timeline_restore(self, checkpoint):
        metadata = checkpoint["metadata"]
        # Native input operations belong to the prior runtime epoch only.
        unconfirmed = [*getattr(self, "_frame_pending_ops", ()), *getattr(self, "_frame_input_ops", ())]
        restored = self._restore_native_checkpoint(dict(checkpoint, version=self.version["id"]))
        self._frame_input_ops = []
        self._frame_pending_ops = []
        status = self._raw_status()
        if status.get("paused") is not True or self._draw_snapshot(status) != metadata["draw_snapshot"]:
            raise RustDOSProbeError("Timeline CPU or clock readback mismatch")
        display = checkpoint.get("display")
        if display is not None:
            meta, _ = self._frame()
            fields = ("width", "height", "video_mode", "frame_sha256")
            if (meta["state_revision"] != status["state_seq"]
                    or any(meta[k] != display[k] for k in fields)):
                raise RustDOSProbeError("Timeline display readback mismatch")
        return dict(restored, display_verified=display is not None, unconfirmed_input_ops=unconfirmed)

    @contextmanager
    def _draw_sampling(self, sampling, max_steps, *, unrecorded_frames=0):
        previous = getattr(self, "_draw_step_limit", None)
        prior_draws = getattr(self, "_viewer_draws_left", 0)
        prior_retrace = getattr(self, "_retrace_sampling", False)
        prior_render = getattr(self, "_render_sampling", False)
        if sampling == "render" and not self._native_render_enabled():
            raise ValueError("Render sampling requires the negotiated next_render_v1 extension")
        if sampling == "retrace" and not self._native_retrace_enabled():
            raise ValueError("Retrace sampling requires the negotiated next_retrace_v1 extension")
        self._draw_step_limit = draw_step_limit(sampling, max_steps)
        self._viewer_draws_left = unrecorded_frames if getattr(self, "_viewer", None) else 0
        self._retrace_sampling = sampling in ("retrace", "render")
        self._render_sampling = sampling == "render"
        try:
            yield
        finally:
            self._draw_step_limit = previous
            self._viewer_draws_left = prior_draws
            self._retrace_sampling = prior_retrace
            self._render_sampling = prior_render

    @timeline_locked
    def advance_frames(self, frames=1, timeout_ms=10000, *, sampling="guest-ms", max_steps=None):
        with self._draw_sampling(sampling, max_steps, unrecorded_frames=frames):
            return super().advance_frames(frames=frames, timeout_ms=timeout_ms)

    @timeline_locked
    def timeline_advance(self, frames=1, inputs=None, timeout_ms=10000, *, sampling="guest-ms", max_steps=None):
        validate_schedule(inputs, frames, allow_taps=True)
        for item in inputs or ():
            if item["frame"] == 0 and item["edges"] and self._timeline_require()["current_dirty"]:
                raise ValueError("Advance before queuing another timeline tap")
            edges = [dict(key="escape" if e["key"] == "esc" else e["key"], pressed=e["pressed"])
                     for e in item["edges"]]
            if len(edges) > 2 or self._timeline_edge_ownership(edges, set()):
                raise ValueError("Rust-DOS timeline checkpoints require paired down/up edges for at most one key per draw")
        with self._draw_sampling(sampling, max_steps):
            return super().timeline_advance(frames=frames, inputs=inputs, timeout_ms=timeout_ms)

    @timeline_locked
    def timeline_rewind(self, frames=1, policy=None, timeout_ms=10000):
        if policy is not None:
            raise ValueError("Rust-DOS timeline supports only complete native restores")
        return super().timeline_rewind(frames=frames, timeout_ms=timeout_ms)

    @timeline_locked
    def timeline_status(self):
        status = super().timeline_status()
        history = getattr(self, "_frame_timeline", None)
        if history is not None:
            for row, point in zip(status["points"], history["points"]):
                extra = self._first_image_bytes(point)
                row["first_image_retained"] = "first_metadata" in point
                row["additional_image_size"] = len(point.get("first_image", b""))
                row["image_bytes"] += extra
                status["image_bytes_used"] += extra
                status["image_payload_bytes"] += row["additional_image_size"]
        render = status.get("point_kind") == "requested-composition"
        retrace = render or status.get("point_kind") == "observed-retrace"
        if retrace:
            status["unit"] = _RENDER_UNIT if render else _RETRACE_UNIT
        return dict(status, exact_renderer_boundary=False,
                    image_observations=["checkpoint", "first_observed"],
                    native_next_draw=self._native_draw_enabled(),
                    native_next_retrace=self._native_retrace_enabled(),
                    native_next_render=self._native_render_enabled(),
                    sampling_options=(["guest-ms", "step"] + (["retrace"] if self._native_retrace_enabled() else [])
                                      + (["render"] if self._native_render_enabled() else [])),
                    max_step_samples_per_draw=_STEP_LIMIT,
                    pending_input_receipts=list(getattr(self, "_frame_pending_ops", ())),
                    counter="display_latch.seq" if retrace else "activity.frames_drawn",
                    sample_ms=_SAMPLE_MS, max_samples_per_draw=_MAX_SAMPLES)
