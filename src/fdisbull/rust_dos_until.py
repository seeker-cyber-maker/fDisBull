"""Exact pre-execution predicate stops on verified Rust-DOS instructions."""

import time

from .debug_semantics import contract
from .execution_events import evaluate_predicate, normalize_trace
from .execution_trace import (ExecutionTraceError, MAX_BOUNDARY_BYTES, MAX_TRACE_BYTES,
                              _encoded, _needs_region, validate_trace_until)
from .memory_search_runtime import _locked
from .operation_budget import request_deadline
from .rust_dos_boundary import UnqualifiedBoundary, _registers, advance, observe
from .rust_dos_trace import trace_mapping
from .rust_dos_keyboard import validate_pacing


def _compile(document, event, index):
    event["sequence"] = index + 1
    compiled = normalize_trace(dict(document, events=[event]), regions=document["regions"])
    current = compiled["events"][0]
    current.update(index=index, contiguous=index > 0)
    if current["site"] is None:
        raise UnqualifiedBoundary("Stopped instruction has no qualified project site")
    return current


class RustDOSUntilMixin:
    @_locked
    def trace_until(self, until, *, regions=None, max_steps=1000, timeout_ms=10000,
                    name="trace-until.json", action=None, label="trial"):
        """Compare each paused boundary before granting one guarded native step."""
        self._require_native_execution()
        self._require_direct_fetch()
        until, regions, action = validate_trace_until(
            until, regions=regions, max_steps=max_steps, timeout_ms=timeout_ms,
            name=name, action=action, label=label)
        if action and action["op"] == "keyboard.press":
            validate_pacing(action, deterministic=self.deterministic)
        if self.closed or not self._history:
            raise ValueError("Rust-DOS trace-until requires an owned live project")
        started = time.monotonic()
        deadline = request_deadline(self, timeout_ms)
        if self.probe._request_deadline is not None:
            deadline = min(deadline, self.probe._request_deadline)
        from .event_search import _regions
        if regions is None:
            regions = _regions([(r.start, r.start + len(r.data), r.name)
                                for r in self.project.regions(self.version["id"]) if r.data], None)
        dos, shift = self._dos_mapping()
        mapping = dict(trace_mapping(self.metadata), static_load_segment=dos["load_segment"],
                       runtime_load_segment=dos["load_segment"] + shift)
        document = dict(run=self.run_id, version=self.version["id"], mapping=mapping,
                        observation_contract=contract("rust-dos", deterministic=self.deterministic),
                        capture_kind="stopped-boundary-predicate", capture_epoch=self._runtime_epoch,
                        regions=regions, label=label, until=until, events=[])
        result = dict(format="fdisbull-trace-until-1", run=self.run_id, version=self.version["id"],
                      label=label, until=until, matched=False, exact_stop=False, complete=False,
                      outcome="incomplete", max_steps=max_steps, steps=0, attempted_steps=0,
                      budget_unit="verified single fetches; retirement unqualified", timeout_ms=timeout_ms,
                      matched_event=None, current_stop=None, error=None,
                      action=dict(requested=action, dispatch="not_requested" if action is None else "not_dispatched",
                                  game_consumption_proven=False))
        interrupted = None
        with self.probe.request_budget(deadline):
            try:
                initial = self._raw_status()
                active = initial.get("trace") or {}
                if (active.get("enabled") is not False or active.get("active") is not False
                        or self.probe.breakpoints().get("breakpoints") != []
                        or self.probe.watchpoints().get("watchpoints") != []):
                    result["outcome"] = "foreign_stop"
                else:
                    self._until_collect(document, result, deadline, initial)
            except BaseException as error:
                if not isinstance(error, Exception):
                    interrupted = error
                if result["action"]["dispatch"] == "dispatching":
                    result["action"]["dispatch"] = "uncertain"
                result.update(outcome=("cancelled" if interrupted is not None
                                       else "timeout" if time.monotonic() >= deadline or isinstance(error, TimeoutError)
                                       else "unqualified_interval" if isinstance(error, UnqualifiedBoundary)
                                       else "error"), matched=False, exact_stop=False, complete=False,
                              error=dict(type=type(error).__name__, message=str(error)[:1024]),
                              closed=self.closed)
        result["host_elapsed_ms"] = round((time.monotonic() - started) * 1000, 3)
        result["observation_count"] = len(document["events"])
        document.update(collector=result, action=result["action"], window=dict(
            closed=result["outcome"] in ("predicate", "step_budget"), reason=result["outcome"]))
        try:
            data = _encoded(document)
            if len(data) > MAX_TRACE_BYTES:
                raise ValueError("Stopped-boundary observations exceed artifact budget")
            artifact = self._artifact(name, "trace-until", data,
                                      dict(event_count=result["observation_count"], window=document["window"]))
            result.update(trace_artifact=artifact["artifact"], trace=artifact)
            self._event("trace-until", result)
        except Exception as error:
            if interrupted is not None:
                interrupted.result = result
                raise interrupted from error
            raise ExecutionTraceError(result, error) from error
        if interrupted is not None:
            interrupted.result = result
            raise interrupted
        return result

    def _until_input(self, result, before):
        action = result["action"]
        requested = action["requested"]
        params = {k: v for k, v in requested.items() if k != "op"}
        send = self.click if requested["op"] == "click" else self.keyboard_press
        status = self._raw_status()
        if status.get("paused") is not True or status.get("state_seq") != before["state_seq"]:
            raise UnqualifiedBoundary("Rust-DOS stop changed before input dispatch")
        action["before_state_seq"] = before["state_seq"]
        self._event("trace-until-input-attempt", dict(label=result["label"], requested=requested))
        action["dispatch"] = "dispatching"
        receipt = send(**params)
        action["receipt"] = receipt
        if receipt.get("delivered") is not True and not (
                self.deterministic and receipt.get("held") is True and type(receipt.get("op")) is int
                and type(receipt.get("queued")) is int and receipt["queued"] > 0):
            raise UnqualifiedBoundary("Rust-DOS input acknowledgment is incomplete")
        action["dispatch"] = "queued"
        # Queuing may advance state_seq. Only use the new token if the guest
        # is still stopped at the very same observed instruction.
        fresh = observe(self)
        action["after_state_seq"] = fresh["state_seq"]
        if any(fresh[key] != before[key] for key in (
                "address", "registers", "icount", "program", "cpu_mode", "execution_bytes", "stop_reason")):
            raise UnqualifiedBoundary("Rust-DOS boundary changed while queuing input")
        return fresh

    def _until_collect(self, document, result, deadline, admitted):
        initial = previous = step = None
        used = len(_encoded(document)) + 256 * 1024
        events = document["events"]
        while True:
            if time.monotonic() >= deadline:
                raise TimeoutError("Rust-DOS trace-until deadline reached")
            raw = observe(self)
            # Removing a breakpoint leaves the last stop reason in the
            # server. Only accept that exact initial pause, after verifying
            # both control lists are empty. A later hit still interrupts.
            released = (step is None and raw["stop_reason"] in ("breakpoint", "watchpoint")
                        and admitted.get("paused") is True
                        and (admitted.get("stop") or {}).get("reason") == raw["stop_reason"]
                        and all(admitted.get(k) == raw[k] for k in ("icount", "state_seq", "stop_seq", "program")))
            if not released and raw["stop_reason"] not in ("program_start", "pause", "request", "time", "step", "load"):
                result.update(outcome="foreign_stop", foreign_stop=raw["stop_reason"])
                return
            if step is not None:
                if (raw["stop_reason"] != "step" or raw["stop_seq"] != step.get("stop_seq")
                        or raw["state_seq"] != step.get("state_seq")
                        or raw["registers"] != _registers(step["registers"])
                        or raw["icount"] != step.get("icount") or raw["program"] != events[0]["program"]
                        or raw["cpu_mode"] != events[0]["cpu_mode"]):
                    raise UnqualifiedBoundary("Single step and paused endpoint differ")
                result["steps"] += 1
            current = _compile(document, raw, len(events))
            if initial is None:
                if _needs_region(result["until"]) and current["region"] is None:
                    raise ValueError("region-change requires an initial declared region")
                initial = current
            events.append(raw)
            used += len(_encoded(raw)) + 1
            result["current_stop"] = raw
            evaluation = evaluate_predicate(result["until"], current, initial=initial, previous=previous)
            result["evaluation"] = evaluation
            if time.monotonic() >= deadline:
                raise TimeoutError("Rust-DOS trace-until deadline reached")
            if evaluation["matched"] is True:
                if result["action"]["dispatch"] == "not_dispatched":
                    result["action"]["dispatch"] = "skipped_initial_match"
                result.update(outcome="predicate", matched=True, exact_stop=True,
                              complete=True, matched_event=current)
                return
            if result["attempted_steps"] >= result["max_steps"]:
                result["outcome"] = "step_budget"
                return
            if used + MAX_BOUNDARY_BYTES > MAX_TRACE_BYTES:
                result["outcome"] = "artifact_budget"
                return
            if result["action"]["dispatch"] == "not_dispatched":
                result["current_stop"] = None
                raw = self._until_input(result, raw)
                events[0] = result["current_stop"] = raw
                current = _compile(document, raw, 0)
            remaining = int((deadline - time.monotonic()) * 1000)
            if remaining < 1:
                raise TimeoutError("No time left for another native step")
            result["attempted_steps"] += 1
            result["current_stop"] = None
            raw["observation"]["instruction_completed"] = None
            step = advance(self, raw, timeout_ms=remaining)
            if step.get("reason") != "step":
                result.update(outcome="exited" if step.get("reason") == "program_exit" else "foreign_stop",
                              foreign_stop=step.get("reason"))
                return
            previous = current
