"""Side-effect-free preflight for the Rust-DOS controller call verbs."""

from pathlib import Path

NEAR = frozenset(("invoke-native", "capture-native-call", "invoke-captured-call", "native-capture-watch"))


def _path(value, root, *, writing):
    if not isinstance(value, (str, Path)) or not str(value).strip() or "\0" in str(value):
        raise ValueError("Expected a nonempty evidence file path")
    path = root / value
    if path.name in ("", "..") or (path.exists() and not path.is_file()):
        raise ValueError("Evidence path must identify a file")
    if writing and (path.exists() or path.is_symlink()):
        raise ValueError("Select a new evidence file name before running a guest action")
    if writing:
        for parent in path.parents:
            if parent.exists() or parent.is_symlink():
                if not parent.is_dir():
                    raise ValueError("Evidence parent must be a directory")
                break
    if not writing and not path.is_file():
        raise ValueError("Unknown capture file")


def _capture(root, name, callsite, code_selector, *, summary=True, output=None, trigger=None, **options):
    from .z_rust_watch_options import check_capture

    check_capture(name, callsite, code_selector, **options)
    if type(summary) is not bool:
        raise ValueError("summary must be boolean")
    if output is not None:
        _path(output, root, writing=True)
    if trigger is not None:
        if (type(trigger) is not dict or trigger.keys() - {"verb", "params"}
                or type(trigger.get("verb")) is not str or not trigger["verb"].strip()
                or type(trigger.get("params", {})) is not dict or trigger["verb"] in NEAR
                or trigger["verb"] in ("close", "capture-action", "run-work", "session-restore")):
            raise ValueError("Expected a single nonrecursive trigger action")
    from .z_rust_near import _address
    _address(callsite, 20, "callsite")


def _replay(root, name=None, *, contract=None, output=None, **options):
    from .z_rust_invoke import check_replay

    check_replay(**options)
    if name is not None or contract is None:
        if type(name) is not str or not name.strip() or len(name) > 128:
            raise ValueError("name must contain 1..128 characters")
    if type(contract) is str:
        _path(contract, root, writing=False)
    elif contract is not None and type(contract) is not dict:
        raise ValueError("contract must be a captured observation or its path")
    if output is not None:
        _path(output, root, writing=True)


def validate_watch(root, op="status", name=None, callsites=None, code_selector=None, **options):
    """Validate the wrapper's evidence options separately from the watch operation."""
    from .z_rust_watch_options import check_watch

    if op in ("arm", "finish"):
        if type(options.pop("summary", True)) is not bool:
            raise ValueError("summary must be boolean")
        output = options.pop("output", None)
        if output is not None:
            _path(output, root, writing=True)
    check_watch(op, name, callsites, code_selector, **options)


def validate(verb, params, root, *, session=None):
    from .z_rust_call import check_call, check_session_call
    from .z_rust_invoke import check_invoke

    if verb == "call":
        if session is None:
            check_call(**params)
        else:
            check_session_call(session, **params)
    elif verb == "invoke-native":
        check_invoke(**params)
    elif verb == "capture-native-call":
        _capture(root, **params)
    elif verb == "invoke-captured-call":
        _replay(root, **params)
    elif verb == "native-capture-watch":
        validate_watch(root, **params)
        if params.get("op") == "arm":
            from .z_rust_near import _address
            for address in params["callsites"]:
                _address(address, 20, "callsite")


def bind_trigger(ctx, step, actions):
    """Resolve the trigger against this action generation before the first step."""
    import inspect

    verb = step["verb"]
    allowed = {"run", "session-press", "session-click", "session-keyboard", "call",
               "session-status", "frame", "expect-frame"}
    if verb in allowed:
        inspect.signature(getattr(ctx, verb.replace("-", "_"))).bind(**step.get("params", {}))
        return
    spec = (actions or {}).get(verb)
    if not spec or spec.get("unavailable"):
        raise ValueError(f"Unknown or unavailable capture trigger {verb!r}")
    # recipe_handler accepts **params at the Python boundary but rejects
    # every nonempty map before executing its fixed steps.
    if "capture" in spec and step.get("params"):
        raise ValueError("Captured recipes have fixed params")
    inspect.signature(spec["handler"]).bind(ctx, **step.get("params", {}))


def check_replay_strings(contract, strings):
    """Check normalized replacements against an observed frame before guest access."""
    from .z_rust_invoke import _ascii

    if not strings:
        return {}
    pointers = {row["register"].lower(): row.get("pointer_hypothesis")
                for row in contract["arguments"]}
    stack = contract["entry_conditions"]["stack"]
    intervals = [(stack["address"], stack["address"] + stack["bytes"])]
    for key, value in strings.items():
        pointer = pointers.get(key)
        if not pointer or "c_string_bytes" not in pointer:
            raise ValueError("String override needs an observed ASCII argument")
        _ascii(value, pointer["c_string_bytes"], key)
        # The emulator installs the entire recorded NUL-terminated window,
        # including the preserved suffix of any shorter replacement.
        start = pointer["address"]
        end = start + pointer["c_string_bytes"]
        if any(start < high and low < end for low, high in intervals):
            raise ValueError("Borrowed string or stack regions overlap")
        intervals.append((start, end))
    return pointers


class Plan:
    """Check references that can be determined without advancing a guest."""

    def __init__(self, ctx):
        from .z_rust_watch import _INACTIVE

        self.ctx = ctx
        self.captures = {}
        self.outputs = set()
        self.restored = False
        self.watch = None
        current = ctx.state.get("native_capture_watch", {})
        self.watch_phase = current.get("phase")
        if current and self.watch_phase not in _INACTIVE:
            self.watch = dict(current.get("capture_options", {}), name=current["name"])

    def _check_name(self, p):
        name = p["name"]
        if (not p.get("replace", False) and
                (name in self.captures or not self.restored and name in self.ctx.state.get("native_call_contracts", {}))):
            raise ValueError("Name already captured. Set replace=true to capture again")

    def _record(self, p):
        self._check_name(p)
        self.captures[p["name"]] = p

    def _require(self, p):
        import json
        from .z_rust_invoke import _args, _ascii, _observed

        name = p.get("name")
        raw = p.get("contract")
        count = p.get("continuation_steps", 0)
        strings = _args(p.get("string_args"), strings=True)
        if raw is None and name in self.captures:
            known = self.captures[name]
            if not known.get("execute", True) or count > known.get("continuation_steps", 0):
                raise ValueError("Planned capture cannot supply the requested return or continuation")
            # Actual bytes are unknown until capture, but a selected register
            # and space for the terminating NUL are necessary even then.
            selected = known.get("argument_registers")
            for key, value in strings.items():
                if selected is not None and key not in {reg.lower() for reg in selected}:
                    raise ValueError("String override register omitted from planned capture")
                _ascii(value, known.get("argument_bytes", 64), key)
            return
        if raw is None:
            raw = self.ctx.state.get("native_call_contracts", {}).get(name)
        if isinstance(raw, str):
            raw = json.loads((self.ctx.root / raw).read_text())
        contract = _observed(self.ctx, raw)
        if ((name is not None and name != contract["name"]) or contract["name"] in self.captures
                or count > len(contract["continuation"])):
            raise ValueError("Replay does not match the available observation")
        check_replay_strings(contract, strings)

    def _reserve(self, output):
        if output is None:
            return
        path = (self.ctx.root / output).resolve()
        if path in self.outputs:
            raise ValueError("Use different output files in a saved route")
        self.outputs.add(path)

    def admit(self, verb, params):
        if verb == "session-restore":
            if self.watch:
                raise ValueError("Cancel the watch before restoring the guest")
            self.captures.clear()
            self.restored = True
            return
        interrupted = not self.restored and (self.ctx.state.get("native_call_pending")
                                             or self.ctx.state.get("native_contract_pending"))
        if verb == "session-save" and interrupted:
            raise ValueError("Do not save an interrupted caller as a recovery point")
        if verb not in NEAR:
            return
        if interrupted:
            if verb != "native-capture-watch" or params.get("op", "status") not in ("status", "cancel"):
                raise ValueError("An interrupted invocation needs recovery")
        # A watch does not publish anything until it finishes. Cancel may
        # discard its name or finish may select a different destination.
        if verb != "native-capture-watch":
            self._reserve(params.get("output"))
        if verb == "native-capture-watch":
            operation = params.get("op", "status")
            if operation == "arm":
                if self.watch:
                    raise ValueError("Another capture watch is already armed")
                self._check_name(params)
                self.watch = params
                self.watch_phase = "armed"
            elif operation in ("finish", "cancel"):
                if not self.watch:
                    raise ValueError("No armed watch for the requested operation")
                if operation == "finish":
                    if self.watch_phase != "armed":
                        raise ValueError("Watch cannot finish in this phase, inspect status before cancellation")
                    options = {k: v for k, v in {**self.watch, **params}.items()
                               if k not in ("op", "name", "callsites", "code_selector", "qualification_guest_ms")}
                    validate_watch(self.ctx.root, "finish", **options)
                    self._reserve(options.get("output"))
                    self._record(dict(options, name=self.watch["name"]))
                self.watch = None
                self.watch_phase = None
        elif self.watch:
            raise ValueError("Finish or cancel the active capture watch first")
        elif verb == "capture-native-call":
            self._record(params)
        elif verb == "invoke-captured-call":
            if self.restored and params.get("name") not in self.captures:
                raise ValueError("Capture again on the restored guest")
            self._require(params)


def describe(listing, session):
    from .z_rust_call import available_methods
    from .z_rust_near import FEATURE

    builtins = listing["builtins"]
    schemas = listing["builtin_parameters"]
    if "call" in builtins:
        builtins["call"] = "Read one named Rust-DOS diagnostic on the owned session"
        schemas["call"].update(methods=list(available_methods(session)), read_only=True,
                                memory_read=dict(spaces=["linear", "physical"], max_bytes=4096))
    for verb in NEAR & builtins.keys():
        schemas[verb]["requires"] = dict(feature=FEATURE, mode="flat protected 32-bit DOS",
                                          paging=False, same_live_guest=True)
        if verb in ("invoke-native", "invoke-captured-call"):
            schemas[verb]["refusal_receipt"] = dict(
                feature="near_refusal_v1", available=session._native_feature("near_refusal_v1"),
                automatic_retry=False)
    if "native-capture-watch" in schemas:
        schemas["native-capture-watch"]["operations"] = ["arm", "status", "finish", "cancel"]
        schemas["native-capture-watch"]["evidence"] = dict(
            operations=["arm", "finish"], summary=True, output="unused report path")
    if "invoke-captured-call" in builtins:
        builtins["invoke-captured-call"] += ". Requires a retained observation in this instance."
