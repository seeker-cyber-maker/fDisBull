"""Validation for emulator debugger watch and capture requests."""


def _err(field, message):
    raise ValueError(f"{field}: {message}")


def _check_name(name):
    if type(name) is not str:
        _err("name", "must be a string")
    if not (1 <= len(name) <= 128):
        _err("name", "length must be 1..128")
    if not name.strip():
        _err("name", "must be nonblank")


def _check_selector(code_selector):
    if type(code_selector) is not int or not (1 <= code_selector <= 65535):
        _err("code_selector", "must be a true integer 1..65535")


def _check_callsites(callsites):
    if type(callsites) not in (list, tuple):
        _err("callsites", "must be a list or tuple")
    if not (1 <= len(callsites) <= 16):
        _err("callsites", "length must be 1..16")
    seen = set()
    for callsite in callsites:
        if type(callsite) is not int or not (0 <= callsite <= 4294967290):
            _err("callsites", "elements must be true integers 0..4294967290")
        if callsite in seen:
            _err("callsites", "elements must be distinct")
        seen.add(callsite)


def _check_int_option(options, key, low, high):
    if key in options:
        value = options[key]
        if type(value) is not int or not (low <= value <= high):
            _err(key, f"must be a true integer {low}..{high}")


def _check_registers(value):
    if value is None:
        return
    if type(value) not in (list, tuple):
        _err("argument_registers", "must be None, a list, or a tuple")
    if not (1 <= len(value) <= 7):
        _err("argument_registers", "length must be 1..7")
    allowed = {"eax", "ebx", "ecx", "edx", "esi", "edi", "ebp"}
    seen = set()
    for register in value:
        if type(register) is not str:
            _err("argument_registers", "entries must be strings")
        key = register.lower()
        if key not in allowed:
            _err("argument_registers", f"invalid register {register!r}")
        if key in seen:
            _err("argument_registers", "duplicate register")
        seen.add(key)


def _check_arm_options(options, allow_qualification):
    allowed = {
        "replace", "execute", "argument_registers", "argument_bytes",
        "stack_bytes", "continuation_steps", "guest_ms", "timeout_ms",
    }
    if allow_qualification:
        allowed.add("qualification_guest_ms")

    for key in options:
        if key not in allowed:
            _err(key, "unexpected option")

    for key in ("replace", "execute"):
        if key in options and type(options[key]) is not bool:
            _err(key, "must be an exact bool")

    if "argument_registers" in options:
        _check_registers(options["argument_registers"])

    _check_int_option(options, "argument_bytes", 1, 256)
    _check_int_option(options, "stack_bytes", 32, 16384)
    _check_int_option(options, "continuation_steps", 0, 32)
    _check_int_option(options, "guest_ms", 1, 3600000)
    _check_int_option(options, "timeout_ms", 1, 600000)

    if allow_qualification:
        _check_int_option(options, "qualification_guest_ms", 0, 60000)

    if options.get("execute") is False and options.get("continuation_steps", 0) > 0:
        _err("continuation_steps", "must be 0 when execute is False")


def check_watch(op="status", name=None, callsites=None, code_selector=None, **options):
    if type(op) is not str or op not in ("status", "cancel", "arm", "finish"):
        _err("op", "must be status, cancel, arm, or finish")

    if op in ("status", "cancel"):
        if name is not None:
            _err("name", "must be None")
        if callsites is not None:
            _err("callsites", "must be None")
        if code_selector is not None:
            _err("code_selector", "must be None")
        if options:
            _err(next(iter(options)), "unexpected option")
        return None

    if op == "arm":
        _check_name(name)
        _check_callsites(callsites)
        _check_selector(code_selector)
        _check_arm_options(options, True)
        return None

    if name is not None:
        _err("name", "must be None for finish")
    if callsites is not None:
        _err("callsites", "must be None for finish")
    if code_selector is not None:
        _err("code_selector", "must be None for finish")
    _check_arm_options(options, False)
    return None


def check_capture(name, callsite, code_selector, **options):
    _check_name(name)
    if type(callsite) is not int or not (0 <= callsite <= 4294967290):
        _err("callsite", "must be a true integer 0..4294967290")
    _check_selector(code_selector)
    _check_arm_options(options, False)
    return None
