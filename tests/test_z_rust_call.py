import pytest

from fdisbull.rust_dos_backend import RustDOSSession
from fdisbull.z_rust_call import SUPPORTED_METHODS, call, can_call, check_call


class Adapter:
    backend_name = "rust-dos"

    def __init__(self):
        self.calls = []
        self.reply = {"opaque": {"native": True}}

    def status(self):
        self.calls.append("status")
        return self.reply

    def registers(self):
        self.calls.append("registers")
        return self.reply

    def memory(self, address, *, length):
        self.calls.append((address, length))
        return self.reply


def test_discovery_requires_explicit_support_without_io():
    session = Adapter()
    assert not can_call(session)
    with pytest.raises(ValueError, match="unavailable"):
        call(session, "session.status")
    session.z_rust_call_methods = SUPPORTED_METHODS
    assert can_call(session)
    session.backend_name = "dosbox-x"
    assert not can_call(session)
    session.backend_name = "rust-dos"
    session.memory = None
    assert not can_call(session)
    assert session.calls == []
    native = object.__new__(RustDOSSession)
    native.closed = False
    assert not can_call(native)
    native.metadata = {"capabilities": {"breakpoints": True}}
    native.run_id = "live"
    assert can_call(native)
    native.closed = True
    assert not can_call(native)


def test_complete_native_replies_and_exact_dispatch():
    session = Adapter()
    session.z_rust_call_methods = SUPPORTED_METHODS
    assert call(session, "session.status") is session.reply
    assert call(session, "state.get_registers", {}) is session.reply
    for space, offset, length in [("physical", "0xFFFFF000", 4096), ("linear", 0, 1)]:
        params = dict(address=dict(space=space, offset=offset), length=length, view="ram")
        assert check_call("memory.read", params) is None
        assert call(session, "memory.read", params) is session.reply
        assert params["address"]["offset"] == offset
    assert session.calls == ["status", "registers", (dict(space="physical", offset=0xFFFFF000), 4096),
                             (dict(space="linear", offset=0), 1)]


@pytest.mark.parametrize("method, params, message", [
    ("memory.write", {}, "Unsupported"),
    ("session.resume", {}, "Unsupported"),
    ("http://localhost", {}, "Unsupported"),
    ([], {}, "Unsupported"),
    ("session.status", [], "object"),
    ("state.get_registers", {"host": True}, "no parameters"),
    ("memory.read", None, "address"),
    ("memory.read", {"path": "/"}, "only address"),
    ("memory.read", {"view": "io"}, "view"),
    ("memory.read", {"address": {"space": "host", "offset": 1}}, "space must"),
    ("memory.read", {"address": {"space": "linear", "offset": 0, "cs": 0}}, "exactly"),
    ("memory.read", {"address": {"space": "linear", "offset": 0xffffffff}, "length": 2}, "wraps"),
    *(("memory.read", {"address": {"space": "linear", "offset": n}, "length": 1}, "offset must")
      for n in (True, -1, 2**32, "0x01&", "123", 0.0)),
    *(("memory.read", {"address": {"space": "physical", "offset": 1}, "length": n}, "length must")
      for n in (True, 0, 4097, 1.0, None)),
])
def test_reject_before_session_access(method, params, message):
    class Unreachable:
        def __getattr__(self, name):
            pytest.fail(name)

    with pytest.raises(ValueError, match=message):
        check_call(method, params)
    with pytest.raises(ValueError, match=message):
        call(Unreachable(), method, params)
