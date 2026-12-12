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
        until, regions, action = validate_trace_until(
            until, regions=regions, max_steps=max_steps, timeout_ms=timeout_ms,
            name=name, action=action, label=label)
        if action is not None:
            raise ValueError("Rust-DOS trace-until does not queue actions")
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
                      action=dict(requested=None, dispatch="not_requested", game_consumption_proven=False))
        with self.probe.request_budget(deadline):
            try:
                active = self._raw_status().get("trace") or {}
                if (active.get("enabled") is not False or active.get("active") is not False
                        or self.probe.breakpoints().get("breakpoints") != []
                        or self.probe.watchpoints().get("watchpoints") != []):
                    result["outcome"] = "foreign_stop"
                else:
                    self._until_collect(document, result, deadline)
            except Exception as error:
                result.update(outcome=("timeout" if time.monotonic() >= deadline or isinstance(error, TimeoutError)
                                       else "unqualified_interval" if isinstance(error, UnqualifiedBoundary)
                                       else "error"), matched=False, exact_stop=False, complete=False,
                              error=dict(type=type(error).__name__, message=str(error)[:1024]),
                              closed=self.closed)
        result["host_elapsed_ms"] = round((time.monotonic() - started) * 1000, 3)
        result["observation_count"] = len(document["events"])
        document.update(collector=result, window=dict(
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
            raise ExecutionTraceError(result, error) from error
        return result

    def _until_collect(self, document, result, deadline):
        initial = previous = step = None
        used = len(_encoded(document)) + 256 * 1024
        events = document["events"]
        while True:
            if time.monotonic() >= deadline:
                raise TimeoutError("Rust-DOS trace-until deadline reached")
            raw = observe(self)
            if raw["stop_reason"] not in ("program_start", "pause", "request", "time", "step", "load"):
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
                result.update(outcome="predicate", matched=True, exact_stop=True,
                              complete=True, matched_event=current)
                return
            if result["attempted_steps"] >= result["max_steps"]:
                result["outcome"] = "step_budget"
                return
            if used + MAX_BOUNDARY_BYTES > MAX_TRACE_BYTES:
                result["outcome"] = "artifact_budget"
                return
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
