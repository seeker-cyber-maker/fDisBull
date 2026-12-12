"""Rust-DOS native checkpoint experiments with operator-owned controls."""

from copy import deepcopy

from .debug_experiments import ExperimentSessionMixin
from .rust_dos_access import _ACCESS_VIEWS
from .rust_dos_boundary import _registers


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
        expected = {key: (spec["access"], spec["length"])
                    for key, spec in getattr(self, "_experiment_breakpoints", {}).items()}
        if len(actual) != len(bp["breakpoints"]) + len(wp["watchpoints"]) or actual != expected:
            raise ValueError("Untracked or externally changed Rust-DOS breakpoints or watchpoints")
        return set(actual)

    def controls(self):
        if not getattr(self, "_access_points", None):
            return super().controls()
        self._experiment_supported()
        # Adapter access points must never enter the native registry.
        # Admission checks the paused guest and all native control sources.
        self._access_admit()
        points = []
        for key, item in self._access_points.items():
            params = item.get("params")
            if (not isinstance(params, dict) or item["breakpoint_id"] != key
                    or any(params.get(k) != item[k] for k in ("access", "length", "view"))):
                raise ValueError("Untracked Rust-DOS instruction access definition")
            query, project, linear, verification = self._access_mapping(
                params["address"], params["cs"], params["access"], params["length"])
            if (query != item["address"] or linear != item["linear"]
                    or any(item.get(k) != v for k, v in verification.items())
                    or item["project_address"] != (hex(project) if project is not None else None)):
                raise ValueError("Rust-DOS instruction access mapping changed")
            points.append(dict(key=key, params=deepcopy(params)))
        return dict(breakpoints=points, hooks=[])

    @staticmethod
    def _access_experiment(document):
        controls = document["controls"]
        points = controls["breakpoints"]
        access = [p for p in points if p["params"].get("view") in _ACCESS_VIEWS]
        if not access:
            return False
        if (len(access) != len(points) or len(access) > 32 or controls["hooks"] or document["active_layers"]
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
        checkpoint = document["checkpoint"]
        # Until the server confirms strict load, leave the live controls alone.
        epoch = self._runtime_epoch
        try:
            state = self.load_state(checkpoint["artifact"], expected_sha256=checkpoint["sha256"])
            if self.layers()["active"] != document["active_layers"]:
                raise ValueError("Rust-DOS experiment layer stack differs after restore")
            saved = document["controls"]
            bindings = {"breakpoints": {}, "hooks": {}}
            for item in saved["breakpoints"]:
                # Native responses contain all breakpoints, not just the newly
                # added one. Bind the receipt for the requested address.
                bindings["breakpoints"][item["key"]] = self.breakpoint(**item["params"])
            for item in saved["hooks"]:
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
        if layers:
            document = self.project._experiment_document(experiment, self.version["id"])
            if self._access_experiment(document):
                raise ValueError("Instruction access experiments require an empty comparison layer stack")
        epoch = self._runtime_epoch
        result = super().compare_experiment(experiment, layers=layers, timeout_ms=timeout_ms)
        # A failed strict final load can leave a trial's modified RAM paused.
        # Keep a refused initial load recoverable, but never expose a partial trial.
        if not result["baseline_restored"] and self._runtime_epoch != epoch and not self.closed:
            self.close()
        return result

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
        for trace in trial["traces"]:
            for event in trace["events"]:
                # The shared comparator consumes a nested register snapshot.
                event["registers"] = _registers(event)
        return trial
