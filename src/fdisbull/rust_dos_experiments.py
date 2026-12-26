"""Rust-DOS native checkpoint experiments with operator-owned controls."""

from copy import deepcopy

from .debug_experiments import ExperimentSessionMixin
from .rust_dos_access import _ACCESS_VIEWS, access_limits
from .rust_dos_boundary import _registers


def _access_limits(params):
    return access_limits(params["view"], params.get("max_steps"), params.get("max_string_bytes"))


def _layer_events(session, stored):
    """Give the comparator source identities without modifying the saved observations."""
    from .rust_dos_layer_trace import SEMANTICS

    if (stored.get("format") != "fdisbull-rust-dos-layer-trace-1"
            or stored.get("backend") != "rust-dos" or stored.get("trace_semantics") != SEMANTICS
            or stored.get("run") != session.run_id or type(stored.get("version")) is not int
            or stored["version"] != session.version["id"]):
        raise ValueError("Layered trace does not match the experiment session")
    mapping = stored.get("mapping")
    if not isinstance(mapping, dict) or mapping.get("backend") != "rust-dos":
        raise ValueError("Missing layered trace mapping")
    source = session.metadata["source_sha256"]
    version = session.metadata["version_sha256"]
    if (source != session.project.meta["source_sha256"] or version != session.version["sha256"]
            or source != mapping.get("source_sha256") or version != mapping.get("version_sha256")
            or not all(isinstance(value, str) and len(value) == 64 and
                       all(c in "0123456789abcdef" for c in value) for value in (source, version))):
        raise ValueError("Layered trace differs from the captured source or version")
    rows = stored.get("events")
    if not isinstance(rows, list):
        raise ValueError("Missing layered trace events")
    key = f"{stored['version']}:{source}:{version}"
    events = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Malformed layered trace event")
        # A paused substitution or unavailable site must not acquire an
        # alignment just because a runtime address matches another event.
        site = row.get("project_address") if row.get("static_bytes_verified") is True else None
        if site is not None and (not isinstance(site, str) or not site.startswith("0x")
                                 or not 1 <= len(site[2:]) <= 8
                                 or any(c not in "0123456789abcdefABCDEF" for c in site[2:])):
            raise ValueError("Malformed layered trace project address")
        identity = dict(source_version=key, context=None, project_address=site)
        if "identity" in row and row["identity"] != identity:
            raise ValueError("Conflicting layered trace identity")
        events.append(dict(row, identity=identity))
    return events


class RustDOSExperimentsMixin(ExperimentSessionMixin):
    def _remember_rust_control(self, key, params):
        if not hasattr(self, "_experiment_breakpoints"):
            self._experiment_breakpoints = {}
        self._experiment_breakpoints[key] = deepcopy(params)

    def _forget_rust_control(self, key):
        self._forget_breakpoint(key)

    _experiment_trace_semantics = "rust-dos-native-pre-execution-fetch"

    def _experiment_supported(self):
        if self.closed or not getattr(self, "_history", False):
            raise ValueError("Rust-DOS experiments require a live project database session")

    def _validate_experiment_script(self, script):
        from .debug_script import validate_script

        steps = validate_script(script, session=self)
        unsupported = {s["op"] for s in steps} - self.script_operations
        if unsupported:
            raise ValueError("Unsupported Rust-DOS experiment operations: " + ", ".join(sorted(unsupported)))
        if any(step.get("as") == "controls" for step in steps):
            raise ValueError("controls is reserved for restored experiment bindings")

    def _native_control_ids(self):
        # Strict load clears *all* server-side controls. Never silently discard
        # a control this adapter cannot reconstruct from an owned definition.
        status = self._raw_status()
        if status.get("paused") is not True:
            raise ValueError("Pause before inspecting Rust-DOS experiment controls")
        bp = self.probe.breakpoints()
        wp = self.probe.watchpoints()
        overrides = self.probe._json_request("GET", "/api/overrides", timeout=5)
        seq = status.get("state_seq")
        trace = status.get("trace") or {}
        if (type(seq) is not int or any(r.get("state_seq") != seq for r in (bp, wp, overrides))
                or bp.get("program_exit") is not True or bp.get("program_start") is not False
                or bp.get("mode_switch") is not False or bp.get("exceptions") != [] or bp.get("once") != []
                or any(overrides.get(k) != [] for k in ("overrides", "calls", "waiting"))
                or trace.get("enabled") is not False or trace.get("active") is not False):
            raise ValueError("Untracked Rust-DOS controls or changed stop, experiment refused")
        actual = {key: ("x", 1) for key in bp["breakpoints"]}
        for watch in wp["watchpoints"]:
            actual["wp:" + watch["addr"]] = ("w", watch["len"])
        registry = getattr(self, "_experiment_breakpoints", {})
        expected = {key: (spec["access"], spec["length"])
                    for key, spec in registry.items() if not key.startswith("wp:")}
        expected.update({"wp:" + addr: ("w", width) for addr, width in self._watch_inventory().items()})
        if len(actual) != len(bp["breakpoints"]) + len(wp["watchpoints"]) or actual != expected:
            raise ValueError("Untracked or externally changed Rust-DOS breakpoints or watchpoints")
        return set(registry)

    def controls(self):
        if not getattr(self, "_access_points", None):
            controls = super().controls()
            for point in controls["breakpoints"]:
                if point["key"].startswith("wp:") and point["key"] not in self._data_breakpoints:
                    point["watchpoint"] = True
            if controls["hooks"] and controls["breakpoints"]:
                order = {item["key"]: ["breakpoints", i] for i, item in enumerate(controls["breakpoints"])}
                hooks = {item["key"]: ["hooks", i] for i, item in enumerate(controls["hooks"])}
                for key, hook in self._hooks.items():
                    order[key] = hooks[hook["hook"]]
                controls["order"] = [order[key] for key in self._experiment_breakpoints]
            return controls
        self._experiment_supported()
        # Adapter access points must never enter the native registry.
        # Admission checks the paused guest and all native control sources.
        self._access_admit()
        points = []
        for key, item in self._access_points.items():
            params = item.get("params")
            if (not isinstance(params, dict) or item["breakpoint_id"] != key
                    or any(item.get(k) != v for k, v in _access_limits(params).items())
                    or any(params.get(k) != item[k] for k in ("access", "length", "view"))):
                raise ValueError("Untracked Rust-DOS instruction access definition")
            if item["view"] == "rep-boundary" and (
                    params.get("rep_boundaries") != item.get("rep_boundaries")
                    or self._rep_boundaries(params["rep_boundaries"]) != item["rep_boundaries"]):
                raise ValueError("Rust-DOS REP boundary definition changed")
            query, project, linear, verification = self._access_mapping(
                params["address"], params["cs"], params["access"], params["length"], params["view"])
            if (query != item["address"] or linear != item["linear"]
                    or any(item.get(k) != v for k, v in verification.items())
                    or item["project_address"] != (hex(project) if project is not None else None)):
                raise ValueError("Rust-DOS instruction access mapping changed")
            points.append(dict(key=key, params=deepcopy(params)))
        return dict(breakpoints=points, hooks=[])

    def _access_experiment(self, document):
        controls = document["controls"]
        points = controls["breakpoints"]
        access = [p for p in points if p["params"].get("view") in _ACCESS_VIEWS]
        if not access:
            return False
        # Validate the offer and the entire ordered group before loading a
        # checkpoint. A partial rebuild would discard the live controls.
        if access[0]["params"]["view"] == "native":
            if (not self._native_feature("run_data_range_v1")
                    or len(access) > 1 and not self._native_feature("run_data_multi_v1")
                    or any(p["params"].get("access") not in ("r", "w", "rw") for p in access)
                    or "order" in controls):
                raise ValueError("Expected negotiated native data ranges in registration order")
        limits = _access_limits(access[0]["params"])
        if any(_access_limits(p["params"]) != limits for p in access):
            raise ValueError("Inconsistent instruction access experiment budgets")
        if (len(access) != len(points) or len(access) > 32 or controls["hooks"]
                or (document["active_layers"] and access[0]["params"]["view"] != "layered")
                or len({p["params"]["view"] for p in access}) != 1
                or len({p["key"] for p in access}) != len(access)
                or any(not p["key"].startswith("access:") for p in access)):
            raise ValueError("Instruction access experiments require isolated controls")
        return True

    def save_experiment(self, name, *, script=None, script_id=None, observations=None):
        self._experiment_supported()
        if self._raw_status().get("quiescent") is not True:
            raise ValueError("Rust-DOS experiment capture requires a quiescent guest")
        return super().save_experiment(name, script=script, script_id=script_id,
                                       observations=observations)

    def restore_experiment(self, experiment):
        self._experiment_supported()
        document = self.project._experiment_document(experiment, self.version["id"])
        if document.get("trace_semantics") != self._experiment_trace_semantics:
            raise ValueError("Expected a Rust-DOS experiment")
        access = self._access_experiment(document)
        self._validate_experiment_script(document["script"])
        self.controls()
        saved = document["controls"]
        entries = [(name, i) for name in ("breakpoints", "hooks") for i in range(len(saved[name]))]
        order = saved.get("order", entries)
        if (not isinstance(order, list) or len(order) != len(entries)
                or any(not isinstance(pair, (list, tuple)) or len(pair) != 2
                       or not isinstance(pair[0], str) or type(pair[1]) is not int for pair in order)
                or sorted(map(tuple, order)) != entries):
            raise ValueError("Invalid Rust-DOS control order")
        checkpoint = document["checkpoint"]
        # Until the server confirms strict load, leave the live controls alone.
        epoch = self._runtime_epoch
        try:
            state = self.load_state(checkpoint["artifact"], expected_sha256=checkpoint["sha256"],
                                    expected_layers=document["active_layers"])
            if self.layers()["active"] != document["active_layers"]:
                raise ValueError("Rust-DOS experiment layer stack differs after restore")
            bindings = {"breakpoints": {}, "hooks": {}}
            for kind, index in order:
                item = saved[kind][index]
                if kind == "breakpoints":
                    bindings[kind][item["key"]] = self.breakpoint(**item["params"])
                    if item.get("watchpoint") is True:
                        self._data_breakpoints.discard(item["key"])
                    continue
                hook = self.hook(**item["params"])
                for control in self._hooks.values():
                    if control["hook"] == hook["hook"]:
                        control["hits"] = item["hits"]
                hook["hits"] = item["hits"]
                bindings["hooks"][item["key"]] = hook
            current = self.controls()
            expected = saved["breakpoints"]
            if access:
                # Preserve point order and definitions. Only the adapter's
                # synthetic keys change. Native addresses must match exactly.
                expected = [dict(item, key=bindings["breakpoints"][item["key"]]["breakpoint_id"])
                            for item in expected]
                if any(item["key"] in bindings["breakpoints"] for item in expected):
                    raise ValueError("Rust-DOS experiment control readback mismatch: stale access binding")
            if (current["breakpoints"] != expected
                    or ("order" in saved and current.get("order") != saved["order"])
                    or [(h["params"], h["hits"]) for h in current["hooks"]]
                    != [(h["params"], h["hits"]) for h in saved["hooks"]]):
                raise ValueError("Rust-DOS experiment control readback mismatch")
            result = dict(experiment=experiment, checkpoint=state, controls=bindings,
                          active_layers=document["active_layers"], hit_counts_restored=True)
            self._event("restore-experiment", result)
            return result
        except BaseException as error:
            if not self.closed and self._runtime_epoch != epoch:
                self._close_after_error(error)
            raise

    def compare_experiment(self, experiment, *, layers, timeout_ms=60000):
        document = self.project._experiment_document(experiment, self.version["id"])
        if self._access_experiment(document):
            points = document["controls"]["breakpoints"]
            if layers and points[0]["params"]["view"] != "layered":
                raise ValueError("Instruction access experiments require an empty comparison layer stack")
            if layers != document["active_layers"] and any(p["params"]["access"] == "x" for p in points):
                raise ValueError("Layered execution points require a fixed comparison stack")
        epoch = self._runtime_epoch
        result = super().compare_experiment(experiment, layers=layers, timeout_ms=timeout_ms)
        # A failed strict final load can leave a trial's modified RAM paused.
        # Keep a refused initial load recoverable, but never expose a partial trial.
        if not result["baseline_restored"] and self._runtime_epoch != epoch and not self.closed:
            self.close()
        return result

    def _experiment_trace(self, result, stored, semantics):
        from .debug_semantics import before_last_window
        from .rust_dos_layer_trace import SEMANTICS

        if result.get("kind") == "layer-trace":
            return _layer_events(self, stored), SEMANTICS
        rows = stored["events"]
        # Normalize only the private comparison copy. The stored native
        # events and their observable branch edges remain unchanged.
        for row in rows:
            row["registers"] = _registers(row)
        if "trace_window" not in stored:
            return rows, semantics
        pending = stored["pending"]
        window = before_last_window(stored["requested_count"] + 1, len(rows), pending,
                                    source="paused DOS instruction boundary")
        if window != stored["trace_window"] or result["metadata"].get("trace_window") != window:
            raise ValueError("Inconsistent pending trace window")
        if pending is not None:
            if (pending.get("native_fetch") is not False or pending.get("static_bytes_verified") is not True
                    or pending["observation"].get("instruction_completed") is not False):
                raise ValueError("Missing paused instruction evidence")
            rows = [*rows, pending]
        return rows, "rust-dos-native-prefix-and-paused-boundary"

    def _experiment_trial(self, document, restored, deadline, active):
        outer = self.probe._request_deadline
        if outer is not None:
            deadline = min(deadline, outer)
        with self.probe.request_budget(deadline):
            trial = super()._experiment_trial(document, restored, deadline, active)
        # Request counters and stop IDs are transport receipts, not guest values.
        for registers in [trial["registers"]] + [s["value"] for s in trial["observations"]
                                                  if s["op"] == "registers"]:
            for field in ("req", "state_seq", "stop_seq"):
                registers.pop(field, None)
        return trial
