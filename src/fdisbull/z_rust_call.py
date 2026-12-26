"""Read-only Z diagnostics with DOSBox-X names and native Rust-DOS replies.

Return complete native replies. The capability query copies the session's
negotiated capability map. Keyboard state includes the shared input queue.
There is no cross-call snapshot guarantee. Address mapping, pause and
feature requirements remain those of RustDOSSession.memory().
"""

from copy import deepcopy
import re

# Keep the explicit three-method opt-in contract stable for legacy adapters.
SUPPORTED_METHODS = ("session.status", "state.get_registers", "memory.read")
NATIVE_METHODS = SUPPORTED_METHODS + ("agent.capabilities", "input.keyboard.state")
MAX_READ = 4096


def _validate(method, params):
    if type(method) is not str or method not in NATIVE_METHODS:
        raise ValueError("Unsupported Rust-DOS call method. Expected " + ", ".join(NATIVE_METHODS))
    if params is None:
        params = {}
    if type(params) is not dict:
        raise ValueError("Rust-DOS call params must be an object")
    if method != "memory.read":
        if params:
            raise ValueError(f"{method} accepts no parameters")
        return None
    if params.keys() - {"address", "length", "view"}:
        raise ValueError("memory.read accepts only address, length and optional view")
    if params.get("view", "ram") != "ram":
        raise ValueError("memory.read supports only view='ram'")
    address = params.get("address")
    if type(address) is not dict or address.keys() != {"space", "offset"}:
        raise ValueError("memory.read address requires exactly space and offset")
    space = address["space"]
    if space not in ("linear", "physical"):
        raise ValueError("memory.read address space must be linear or physical")
    offset = address["offset"]
    if type(offset) is str and re.fullmatch(r"0[xX][0-9a-fA-F]{1,8}", offset):
        offset = int(offset, 16)
    if type(offset) is not int or not 0 <= offset <= 0xFFFFFFFF:
        raise ValueError("memory.read offset must be an unsigned 32-bit integer or 0x hex string")
    length = params.get("length")
    if type(length) is not int or not 1 <= length <= MAX_READ:
        raise ValueError(f"memory.read length must be an integer in 1..{MAX_READ}")
    if offset + length > 0x100000000:
        raise ValueError("memory.read wraps the 32-bit guest address space")
    return {"space": space, "offset": offset}, length


def check_call(method, params=None):
    """Validate direct and saved calls without inspecting a session."""
    _validate(method, params)


def can_call(session):
    """Require a live Rust-DOS session or an adapter explicitly opting in."""
    from .rust_dos_backend import RustDOSSession

    if getattr(session, "backend_name", None) != "rust-dos" or getattr(session, "closed", False):
        return False
    if issubclass(type(session), RustDOSSession):
        if not getattr(session, "run_id", None) or not getattr(session, "metadata", {}).get("capabilities"):
            return False
    elif getattr(session, "z_rust_call_methods", None) != SUPPORTED_METHODS:
        return False
    return all(callable(getattr(session, name, None)) for name in ("status", "registers", "memory"))


def available_methods(session):
    """Describe only the local session contract, without probing the guest."""
    from .rust_dos_backend import RustDOSSession

    if not can_call(session):
        return ()
    if not issubclass(type(session), RustDOSSession):
        return SUPPORTED_METHODS
    capabilities = session.metadata["capabilities"]
    if not isinstance(capabilities, dict) or capabilities.get("backend") != "rust-dos":
        return SUPPORTED_METHODS
    if not callable(getattr(session, "keyboard_state", None)):
        return SUPPORTED_METHODS + ("agent.capabilities",)
    return NATIVE_METHODS


def check_session_call(session, method, params=None):
    """Check both request shape and availability before direct or planned reads."""
    read = _validate(method, params)
    if method not in available_methods(session):
        raise ValueError(f"Rust-DOS diagnostic call {method} unavailable for this session")
    return read


def call(session, method, params=None):
    """Dispatch only the validated read, preserving native results and errors."""
    read = check_session_call(session, method, params)
    if method == "agent.capabilities":
        return deepcopy(session.metadata["capabilities"])
    if method == "input.keyboard.state":
        return session.keyboard_state()
    if method == "session.status":
        return session.status()
    if method == "state.get_registers":
        return session.registers()
    address, length = read
    return session.memory(address, length=length)
