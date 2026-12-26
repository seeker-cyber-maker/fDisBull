"""A timer-delayed key release must stay queued across state loads."""
import hashlib
import json
import os
from types import SimpleNamespace

import pytest

from fdisbull.rust_dos_checkpoints import _keyboard_binding
from fdisbull.rust_dos_probe import RustDOSProbeError
from test_rust_dos_layers import machine


def _probe(**changes):
    kbc = dict(held=True, release_at_ticks=101, output=None, last_keyboard_read="1E", queue=["9E"], irq=False)
    pic = dict(vectors=["08", "70"], irr=["00", "00"], imr=["F8", "FF"], isr=["00", "00"])
    status = dict(pic=pic, keyboard_buffer=2,
                  instance="1020304050607080", state_seq=42, paused=True, kbc={**kbc, **changes})
    return SimpleNamespace(native_instance=status["instance"], status=lambda: status)


def test_binding_includes_delivery_time_queue_and_state_digest():
    def binding(probe, sha="a" * 64):
        return _keyboard_binding(probe, {"state_seq": 42}, sha)
    first = binding(_probe())
    assert set(first) == {"format", "sha256"}
    assert first != binding(_probe(release_at_ticks=102))
    assert first != binding(_probe(held=False, release_at_ticks=None, queue=[], output="9E", irq=True))
    assert first != binding(_probe(), "b" * 64)


@pytest.mark.parametrize("fault", ["instance", "state_seq", "paused", "queue", "time", "held", "output"])
def test_refuses_an_unconfirmed_keyboard_stop(fault):
    probe = _probe()
    status = probe.status()
    if fault in ("instance", "state_seq", "paused"):
        status[fault] = False
    elif fault == "time":
        status["kbc"]["release_at_ticks"] = True
    elif fault == "queue":
        status["kbc"]["queue"] = None
    elif fault == "held":
        status["kbc"]["held"] = 1
    else:
        del status["kbc"]["output"]
    with pytest.raises(RustDOSProbeError, match="keyboard"):
        _keyboard_binding(probe, dict(state_seq=42), "a" * 64)


def test_legacy_binding_is_byte_compatible_without_pic_or_buffer():
    probe = _probe()
    state = probe.status()
    del state["pic"], state["keyboard_buffer"]
    payload = json.dumps(["a" * 64, state["kbc"]], sort_keys=True, separators=(",", ":"))
    version = "fdisbull-rust-dos-keyboard-1"
    assert _keyboard_binding(probe, {"state_seq": 42}, "a" * 64, version=version) == {
        "format": version, "sha256": hashlib.sha256(payload.encode()).hexdigest()}
    with pytest.raises(RustDOSProbeError, match="keyboard"):
        _keyboard_binding(probe, {"state_seq": 42}, "a" * 64)


@pytest.mark.parametrize("field", ["vectors", "irr", "imr", "isr", "keyboard_buffer"])
def test_irq1_and_translated_queue_binding(field):
    probe = _probe()
    status = probe.status()

    def binding():
        return _keyboard_binding(probe, {"state_seq": 42}, "a" * 64)

    original = binding()
    assert original["format"] == "fdisbull-rust-dos-keyboard-2"
    status["pic"]["irr"] = ["01", "02"]  # unrelated master and slave requests
    assert binding() == original
    if field == "keyboard_buffer":
        status[field] += 1
    elif field == "vectors":
        status["pic"][field][0] = "20"
    else:
        status["pic"][field][0] = "02"
    assert binding() != original


@pytest.mark.parametrize("field,value", [
    ("keyboard_buffer", True), ("keyboard_buffer", -1), ("keyboard_buffer", 2**64),
    ("pic", None), ("vectors", ["08"]), ("irr", ["+2", "00"]), ("imr", [2, "00"]),
    ("isr", ["02", "GG"]), ("queue", [30]), ("output", "1"), ("last_keyboard_read", False),
])
def test_malformed_delivery_evidence(field, value):
    probe = _probe()
    status = probe.status()
    target = status if field in status else status["pic"] if field in status["pic"] else status["kbc"]
    target[field] = value
    with pytest.raises(RustDOSProbeError, match="keyboard"):
        _keyboard_binding(probe, {"state_seq": 42}, "a" * 64)


# A drawing loop polls INT 16h, consumes a letter, stores it at 0102h
# and increments a separate application-level counter at 0103h.
PAINT = "eb020000 b81300 cd10 b800a0 8ec0 fc b80202 31ff b9007d f3ab 350606 " \
        "50 b401 cd16 740b 30e4 cd16 a20201 fe060301 58 ebe1"


def _observation(d):
    status = d.status()
    # Independently compare this COM's default BIOS head/tail + ring in guest RAM.
    return dict(bios=d.memory("phys:0x41a", length=36)["hex"], queued=status["keyboard_buffer"],
                kbc=status["kbc"], pic=status["pic"], ns=status["activity"]["emulated_ns"],
                instruction=status["icount"], pc=status["cs_ip"], cpu=d.registers()["general"],
                key_and_count=d.memory("1000:0102", length=2)["hex"],
                rgb=d.frame_probe([])["frame_sha256"])


def _continue(d):
    for _ in range(7):
        assert d.run(guest_ms=1)["outcome"] == "guest_time"
    end = _observation(d)
    assert end["key_and_count"] == "6101"
    return end


@pytest.mark.skipif(not os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN"), reason="requires native fork")
@pytest.mark.parametrize("real_mode", [False, True])
@pytest.mark.parametrize("native", [False, True])
def test_delayed_break_replays_same_guest_and_display_in_a_fresh_process(tmp_path, real_mode, native):
    exe = os.environ["FDISBULL_NATIVE_RUST_DOS_BIN"]
    options = dict(backend="rust-dos", deterministic=True, real_mode=real_mode, native_extensions=native)
    with machine(tmp_path, PAINT) as project:
        def replay(session):
            for _ in range(2):
                receipt = session.load_state(saved)
                if native:
                    assert receipt["keyboard_delivery_readback"] == "matched"
                    assert receipt["keyboard_delivery_format"] == "fdisbull-rust-dos-keyboard-2"
                else:
                    assert "keyboard_delivery_readback" not in receipt
                assert _observation(session) == before
                assert _continue(session) == expected

        with project.debugger(exe, tmp_path / "game", **options) as d:
            assert d.run(guest_ms=100)["outcome"] == "guest_time"
            d.timeline_start(max_frames=3)
            edges = [dict(key="a", pressed=k) for k in (True, False)]
            # Use the ordinary tick queue even with native extensions.
            # Retrace sampling can insert the down edge at frame start.
            d.timeline_advance(inputs=[dict(frame=0, edges=edges)], sampling="guest-ms", timeout_ms=30000)
            before = _observation(d)
            assert before["key_and_count"] == "0000"
            controller = before["kbc"]
            assert controller["queue"] == ["9E"] and controller["output"] is None
            assert controller["held"] and type(controller["release_at_ticks"]) is int
            saved = d.timeline_pin()["artifact"]
            expected = _continue(d)
            replay(d)
        with project.debugger(exe, tmp_path / "game", **options) as fresh:
            replay(fresh)


@pytest.mark.skipif(not os.environ.get("FDISBULL_NATIVE_RUST_DOS_BIN"), reason="requires native fork")
def test_native_opt_in_requires_matching_controller_readback(tmp_path):
    exe = os.environ["FDISBULL_NATIVE_RUST_DOS_BIN"]
    with machine(tmp_path, "90ebfe") as project:
        with project.debugger(exe, tmp_path / "game", backend="rust-dos", deterministic=True,
                              native_extensions=True) as d:
            assert d.status()["capabilities"]["keyboard_delivery_checkpoint"]
            initial = d._capture_native_checkpoint()
            assert initial["metadata"]["keyboard_binding"]["format"] == "fdisbull-rust-dos-keyboard-2"
            prior = _keyboard_binding(d.probe, d.status(), initial["sha256"],
                                      version="fdisbull-rust-dos-keyboard-1")
            legacy = dict(initial, metadata=dict(initial["metadata"], keyboard_binding=prior))
            d.step()
            result = d._restore_native_checkpoint(legacy)
            assert result["keyboard_delivery_format"] == prior["format"]
            assert result["keyboard_delivery_readback"] == "matched"
            assert d._restore_native_checkpoint(initial)["keyboard_delivery_readback"] == "matched"
            initial["metadata"]["keyboard_binding"]["sha256"] = "0" * 64
            with pytest.raises(RustDOSProbeError, match="controller readback mismatch"):
                d._restore_native_checkpoint(initial)
            assert d.closed
