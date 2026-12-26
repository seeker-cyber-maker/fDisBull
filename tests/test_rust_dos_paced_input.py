"""Checked single-dispatch keyboard batches and an authored BIOS consumer."""
import os

import pytest

from fdisbull.project import Project
from fdisbull.rust_dos_keyboard import _batch, _stroke, validate_pacing
from fdisbull.rust_dos_probe import RustDOSProbeError
from test_rust_dos_backend import local_session_fixture as local_session_fixture


@pytest.mark.skipif(not (os.environ.get("RUST_DOS_BIN") and os.environ.get("FDISBULL_DOSBOX")),
                    reason="requires both DOS debuggers")
def test_paired_bios_consumption_and_delivery(tmp_path):
    game = tmp_path / "game"
    game.mkdir()
    path = game / "KEY.COM"
    # Read three BIOS key words and then spin. The final Ctrl+O arrives
    # separately so the guest must wait with just the first two words.
    code = bytes.fromhex("bf2001") + bytes.fromhex("30e4 cd16 ab") * 3 + b"\xeb\xfe"
    path.write_bytes(code.ljust(38, b"\0"))
    with Project.create(tmp_path / "keyboard.fdb", path, image="com") as project:
        project.analyze()
        for backend in ("dosbox", "rust-dos"):
            rust = backend == "rust-dos"
            exe = os.environ["RUST_DOS_BIN" if rust else "FDISBULL_DOSBOX"]
            with project.debugger(exe, game, backend=backend, deterministic=rust) as d:
                first = d.keyboard_type("A!", hold_ms=30, gap_ms=20)
                if rust:
                    assert first["held"] and not first["delivered"] and first["queued"] == 11
                    assert d.input_result(first["op"])["state"] == "pending"
                    with pytest.raises(ValueError, match="empty native"):
                        d.keyboard_type("x", hold_ms=10)
                    d.run(guest_ms=30, timeout_ms=5000)
                    assert not d.input_result(first["op"])["delivered"]
                    assert d.memory("1000:0120", length=6)["hex"] == "411e00000000"
                d.run(guest_ms=300, timeout_ms=5000)
                assert d.memory("1000:0120", length=6)["hex"] == "411e21020000"
                if rust:
                    assert d.input_result(first["op"])["delivered"]
                chord = d.keyboard_press("o", modifiers=["ctrl"], hold_ms=5, gap_ms=80)
                if rust:
                    assert chord["queued"] == 4
                    assert chord["pacing"]["nominal_hold_ms"] == 10
                    assert chord["pacing"]["nominal_gap_ms"] == 0
                d.run(guest_ms=250, timeout_ms=5000)
                assert d.memory("1000:0120", length=6)["hex"] == "411e21020f18"
                if rust:
                    assert d.input_result(chord["op"])["delivered"]


@pytest.fixture
def paused(local_session, monkeypatch):
    session = local_session
    monkeypatch.setattr(session, "deterministic", True)
    status = dict(paused=True, req=19, state_seq=7, stop_seq=6, program="KEY.COM",
                  deterministic=dict(input_tick_ms=10), input_queue=0)
    monkeypatch.setattr(session, "_raw_status", lambda: status)
    calls = []
    reply = dict(ok=True, held=True, queued=2, op=20, req=20, state_seq=7, stop_seq=6)

    def request(method, path, events, *, timeout, if_state_seq):
        calls.append((method, path, events, if_state_seq))
        if reply.pop("lost", False):
            raise RustDOSProbeError("lost response")
        return reply.copy()

    with monkeypatch.context() as patch:
        patch.setattr(session.probe, "_json_request", request)
        yield session, status, calls, reply


def test_default_press_compensates_once_without_releasing_an_unrelated_lease(paused, monkeypatch):
    session, status, _, reply = paused
    status["input_queue"] = 3
    session._keyboard_leases = {"held": "ctrl"}
    sent = []

    def send(key, **kwargs):
        sent.append((key, kwargs))
        return dict(reply, queued=6)

    monkeypatch.setattr(session.probe, "key", send)
    result = session.keyboard_press("a")
    assert sent == [("a", dict(action="press", modifiers=(), hold_ms=30))]
    assert result["queued"] == 6 and result["held"] and not result["delivered"]
    assert result["pacing"]["nominal_hold_ms"] == 40
    assert result["pacing"]["nominal_gap_ms"] == 0
    with pytest.raises(ValueError, match="live lease"):
        session.keyboard_press("b", modifiers=["ctrl"])
    assert len(sent) == 1 and session._keyboard_leases == {"held": "ctrl"}


@pytest.mark.parametrize("clock", [None, {}, {"input_tick_ms": 20}, {"input_tick_ms": 10.0}])
def test_default_press_requires_a_known_tick_before_subtracting_it(paused, monkeypatch, clock):
    session, status, _, _ = paused
    status["deterministic"] = clock
    sent = []
    monkeypatch.setattr(session.probe, "key", lambda *a, **kw: sent.append(kw) or dict(ok=True))
    with pytest.raises(RustDOSProbeError, match="input tick"):
        session.keyboard_press("shift")
    assert not sent


def test_ordinary_press_retains_the_requested_delay(paused, monkeypatch):
    session, status, _, _ = paused
    session.deterministic = False
    status["deterministic"] = None
    sent = []
    monkeypatch.setattr(session.probe, "key",
                        lambda *a, **kw: sent.append(kw["hold_ms"]) or dict(ok=True, done=True))
    for hold in (40, 25):
        result = session.keyboard_press("shift", hold_ms=hold)
        assert result["delivered"] and "pacing" not in result
    assert sent == [40, 25]


@pytest.mark.parametrize("change", [
    dict(op=None), dict(op=True), dict(op=19, req=19), dict(req=21), dict(state_seq=8),
    dict(stop_seq=7), dict(held=False), dict(done=True), dict(queued=1), dict(cancelled=True),
    dict(ok=False), dict(lost=True),
])
def test_ambiguous_batch_closes_without_resend(paused, change, monkeypatch):
    session, _, calls, reply = paused
    reply.update(change)
    failures = []
    monkeypatch.setattr(session, "_close_after_error", failures.append)
    with pytest.raises(RustDOSProbeError) as exc:
        session.keyboard_type("a", hold_ms=10)
    assert failures == [exc.value]
    assert len(calls) == 1 and 20 not in session._input_ops


@pytest.mark.parametrize("change", [
    dict(paused=False), dict(input_queue=1), dict(input_queue=None), dict(program=""),
    dict(deterministic=dict(input_tick_ms=20)), dict(state_seq=None), dict(req=False),
])
def test_unconfirmed_stop_refuses_before_dispatch(paused, change):
    session, status, calls, _ = paused
    status.update(change)
    with pytest.raises(ValueError):
        session.keyboard_press("x", gap_ms=20)
    assert not calls


def test_refusals_preserve_original_queue(paused):
    session, _, calls, _ = paused
    for bad in (0, 1001, 1.0, True):
        with pytest.raises(ValueError):
            session.keyboard_type("a", gap_ms=bad)
        with pytest.raises(ValueError):
            session.keyboard_press("o", hold_ms=bad)
    for bad in ("", "a" * 65, "a\x00", "aé"):
        with pytest.raises(ValueError):
            session.keyboard_type(bad, hold_ms=5)
    for key, mods in [("f12", ["ctrl"]), ("s", ["ctrl", "shift"])]:
        with pytest.raises(ValueError, match="reserves"):
            session.keyboard_press(key, modifiers=mods, gap_ms=10)
    with pytest.raises(ValueError, match="Unknown"):
        session.input_result(999)
    session._keyboard_leases = {"lease": "shift"}
    with pytest.raises(ValueError, match="leases"):
        session.keyboard_type("a", hold_ms=10)
    assert not calls
    session._keyboard_leases.clear()


@pytest.mark.parametrize("key,modifiers", [("f12", ["ctrl"]), ("s", ["ctrl", "shift"])])
def test_emulator_chords_never_become_default_guest_input(paused, key, modifiers):
    from fdisbull.debug_script import validate_script

    session, _, calls, _ = paused
    for deterministic in (True, False):
        session.deterministic = deterministic
        with pytest.raises(ValueError, match="reserves"):
            session.keyboard_press(key, modifiers=modifiers)
        with pytest.raises(ValueError, match="reserves"):
            validate_script({"format": "fdisbull-script-1", "backend": "rust-dos", "steps": [
                {"op": "step"}, {"op": "keyboard.press", "key": key, "modifiers": modifiers}]}, session=session)
        session._keyboard_leases = {m: m for m in modifiers}
        with pytest.raises(ValueError, match="reserves"):
            session.keyboard_key_down(key)
        with pytest.raises(ValueError, match="reserves"):
            session.keyboard_press(key)
        session._keyboard_leases.clear()
    edges = [dict(key=k, pressed=True) for k in [*modifiers, key]]
    with pytest.raises(ValueError, match="reserves"):
        session._timeline_edge_ownership(edges, set())
    with pytest.raises(ValueError, match="reserves"):
        session._timeline_edge_ownership(edges[-1:], set(modifiers))
    # Adding Alt means this is no longer the emulator's shortcut.
    assert session._timeline_edge_ownership(edges, {"alt"}) == {key, *modifiers, "alt"}
    assert not calls


def test_single_guarded_batch_and_no_trailing_gap(paused):
    session, _, calls, reply = paused
    reply["queued"] = 9
    receipt = session.keyboard_type("a?", hold_ms=11, gap_ms=1000)
    assert receipt["accepted"] and receipt["delivery"] == "queued"
    assert not receipt["delivered"] and receipt["op"] == 20
    assert receipt["pacing"]["nominal_hold_ms"] == 20
    assert receipt["pacing"]["nominal_gap_ms"] == 1000
    assert calls == [("POST", "/api/input/batch", [
        dict(type="key", key="a", mods=[], action="down"),
        dict(type="wait", ms=10),
        dict(type="key", key="a", mods=[], action="up"),
        dict(type="wait", ms=990),
        dict(type="key", key="slash", mods=["shift"], action="down"),
        dict(type="wait", ms=10),
        dict(type="key", key="slash", mods=["shift"], action="up"),
    ], 7)]


def test_printable_ascii_and_controls():
    assert [_stroke(char) for char in " \r\n\t"] == [
        ("space", []), ("enter", []), ("enter", []), ("tab", [])]
    assert _stroke("|") == ("\\", ["shift"])
    assert _stroke("~") == ("`", ["shift"])
    assert _stroke('"') == ("'", ["shift"])
    assert len({(key, tuple(mods)) for key, mods in map(_stroke, map(chr, range(32, 127)))}) == 95
    events, queued = _batch([_stroke("A")] * 64, 1000, 1000)
    assert queued == 64 * 6 - 1 and len(events) == 64 * 4 - 1


def test_profile_gating():
    for step in (dict(text="x", hold_ms=10), dict(key="x", gap_ms=10)):
        validate_pacing(step, deterministic=None)
        validate_pacing(step, deterministic=True)
        with pytest.raises(ValueError, match="deterministic"):
            validate_pacing(step, deterministic=False)
    validate_pacing(dict(key="x", hold_ms=10), deterministic=False)


@pytest.mark.skipif(not os.environ.get("RUST_DOS_BIN"), reason="requires Rust-DOS")
def test_paced_trace_initial_match_and_single_dispatch(tmp_path, monkeypatch):
    path = tmp_path / "TRACE.COM"
    path.write_bytes(bytes.fromhex("90 b400 cd16 89c2 ebfe"))
    with Project.create(tmp_path / "trace.fdb", path, image="com") as project:
        with project.debugger(os.environ["RUST_DOS_BIN"], tmp_path, backend="rust-dos",
                              deterministic=True) as d:
            request = d.probe._json_request
            posted = []

            def observe(method, path, *args, **kwargs):
                if method == "POST" and path.startswith("/api/input/"):
                    posted.append(path)
                return request(method, path, *args, **kwargs)

            monkeypatch.setattr(d.probe, "_json_request", observe)
            action = dict(op="keyboard.press", key="a", modifiers=["shift"], hold_ms=31, gap_ms=7)
            skip = d.trace_until(dict(kind="mnemonic", equals="nop"), action=action)
            assert skip["action"]["dispatch"] == "skipped_initial_match" and not posted
            hit = d.trace_until(dict(kind="mnemonic", equals="mov"), action=action, max_steps=1)
            assert hit["exact_stop"] and hit["action"]["dispatch"] == "queued", hit["error"]
            receipt = hit["action"]["receipt"]
            assert receipt["pacing"]["nominal_hold_ms"] == 40
            d.run(guest_ms=200)
            assert d.input_result(receipt["op"])["delivered"]
            assert int(d.registers()["dx"], 16) == 0x1e41
            assert posted == ["/api/input/batch"]
