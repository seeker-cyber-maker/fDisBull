"""Rust-DOS bindings for shared action, spatial and workflow contracts."""

from functools import wraps
from inspect import signature

from .assisted_travel import AssistedTravelSessionMixin
from .input_macros import MacroSessionMixin
from .movement import MovementSessionMixin
from .operation_budget import request_deadline
from .progressive_scenes import ProgressiveSceneSessionMixin
from .runtime_observations import RuntimeObservationMixin
from .rust_dos_keyboard import validate_pacing
from .spatial import SpatialSessionMixin, validate_mode
from .text_projection import TextProjectionSessionMixin


def _bounded_action(method):
    """Propagate composed timeouts to the native HTTP transport as well."""
    parameters = signature(method)

    @wraps(method)
    def invoke(self, *args, **kwargs):
        bound = parameters.bind(self, *args, **kwargs)
        bound.apply_defaults()
        deadline = request_deadline(self, bound.arguments["timeout_ms"])
        # Disallow unsupported timing before assisted placement or story edits.
        for field in ("plan", "definition"):
            document = bound.arguments.get(field)
            if isinstance(document, dict):
                for group in (document, document.get("cleanup")):
                    if isinstance(group, dict) and isinstance(group.get("inputs"), list):
                        for step in group["inputs"]:
                            if isinstance(step, dict):
                                validate_pacing(step, deterministic=self.deterministic)
        outer = self.probe._request_deadline
        with self.probe.request_budget(deadline if outer is None else min(outer, deadline)):
            return method(self, *args, **kwargs)

    return invoke


class RustDOSActionsMixin(SpatialSessionMixin, TextProjectionSessionMixin,
                          AssistedTravelSessionMixin, ProgressiveSceneSessionMixin,
                          MovementSessionMixin, MacroSessionMixin, RuntimeObservationMixin):
    def _init_actions(self, spatial_mode, fair_play):
        if spatial_mode is None:
            spatial_mode = "physical" if fair_play else "assisted"
        validate_mode(spatial_mode, fair_play)
        self._spatial_mode, self._fair_play = spatial_mode, fair_play
        self._allow_assisted_travel = spatial_mode == "assisted" and not fair_play
        self._runtime_state()

    def _runtime_state(self):
        # Native strict restore rotates the same epoch as the search adapter.
        if getattr(self, "_binding_epoch", None) != self._runtime_epoch:
            self._runtime_bindings = {}
            self._runtime_names = {}
            self._binding_epoch = self._runtime_epoch
        return self._runtime_bindings

    def _runtime_observation(self, stop=None):
        if stop is None:
            stop = self._memory_stop()
        if "address_context" in stop:
            return dict(state="paused", state_revision=stop["state_seq"],
                        observation_cpu_mode=stop["cpu_mode"], backend="rust-dos",
                        observed_stop={k: stop[k] for k in ("stop_seq", "icount", "cs", "eip")},
                        observation_address_context=dict(stop["address_context"], program=stop["program"]))
        return dict(state="paused", state_revision=stop["state_seq"],
                    observation_cpu_mode=stop["cpu_mode"], backend="rust-dos",
                    observation_address_context=dict(cpu_mode=stop["cpu_mode"],
                        cr0=stop["cr0"], program=stop["program"], paging_enabled=False,
                        address_domain="conventional DOS linear RAM"))

    def _macro_plan(self, *args, **kwargs):
        info, plan = super()._macro_plan(*args, **kwargs)
        for step in plan["script"]["steps"]:
            if step["op"] in ("keyboard.type", "keyboard.press"):
                validate_pacing(step, deterministic=self.deterministic)
        return info, plan

    def proof_check(self, spec, *, timeout_ms=1000, author="agent", evidence=None):
        from .debugger import DebugSession
        return DebugSession.proof_check(self, spec, timeout_ms=timeout_ms, author=author,
                                        evidence=evidence)

    macro = _bounded_action(MacroSessionMixin.macro)
    move = _bounded_action(MovementSessionMixin.move)
    assisted_travel = _bounded_action(AssistedTravelSessionMixin.assisted_travel)
    spatial_action = _bounded_action(SpatialSessionMixin.spatial_action)
