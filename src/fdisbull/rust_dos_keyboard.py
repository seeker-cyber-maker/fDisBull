"""One guarded native input operation for deterministic keyboard pacing."""
from .memory_search_runtime import _locked
from .rust_dos_probe import RustDOSProbeError


_TICK = 10
_SHIFTED = dict(zip('!@#$%^&*()_+{}|:"<>?~', "1234567890-=[]\\;',./`", strict=True))
_SPECIAL = {" ": "space", "\n": "enter", "\r": "enter", "\t": "tab"}


def validate_guest_chord(key, modifiers):
    # Both stock versions divert these presses before the guest controller.
    if "ctrl" in modifiers and "alt" not in modifiers and (
            key == "f12" or key == "s" and "shift" in modifiers):
        raise ValueError("Rust-DOS reserves this chord for the emulator")


def validate_pacing(step, *, deterministic):
    """Check backend constraints after shared keyboard validation, even in plans."""
    validate_guest_chord(step.get("key"), step.get("modifiers", ()))
    gap = step.get("gap_ms", 40)
    hold = step.get("hold_ms", 40)
    if deterministic is False:
        if gap != 40:
            raise ValueError("Rust-DOS custom key gaps require deterministic mode")
        if "text" in step and hold != 40:
            raise ValueError("Rust-DOS custom text pacing requires deterministic mode")


def _stroke(char):
    if char in _SHIFTED:
        return _SHIFTED[char], ["shift"]
    if "A" <= char <= "Z":
        return char.lower(), ["shift"]
    return _SPECIAL.get(char, char), []


def _nominal(ms):
    return (ms + _TICK - 1) // _TICK * _TICK


def _pacing(hold_ms, gap_ms, strokes):
    return dict(basis="guest_ticks", tick_ms=_TICK, hold_ms=hold_ms, gap_ms=gap_ms,
                nominal_hold_ms=_nominal(hold_ms), nominal_gap_ms=_nominal(gap_ms) if strokes > 1 else 0,
                strokes=strokes)


def _after_edge(duration):
    # Each scan code consumes a tick. A wait starts on the following tick.
    return max(0, duration - _TICK)


def _known_tick(status):
    timing = status.get("deterministic")
    tick = timing.get("input_tick_ms") if isinstance(timing, dict) else None
    return type(tick) is int and tick == _TICK


def default_press_timing(status, hold_ms, gap_ms):
    """The single-key endpoint inserts its own wait after the make."""
    if not _known_tick(status):
        raise RustDOSProbeError("Deterministic key press needs a confirmed 10 ms input tick")
    pacing = _pacing(hold_ms, gap_ms, 1)
    return _after_edge(pacing["nominal_hold_ms"]), pacing


def _batch(strokes, hold, gap):
    # Even a zero-length wait event would add an unwanted extra tick.
    hold_wait, gap_wait = _after_edge(hold), _after_edge(gap)
    events = []
    count = 0
    for i, (key, mods) in enumerate(strokes):
        if i and gap_wait:
            events.append(dict(type="wait", ms=gap_wait))
        events.append(dict(type="key", action="down", key=key, mods=mods))
        if hold_wait:
            events.append(dict(type="wait", ms=hold_wait))
        events.append(dict(type="key", action="up", key=key, mods=mods))
        # The native queue counts expanded modifier edges as well.
        count += 2 * len(mods)
    return events, count + len(events)


@_locked
def paced_input(session, *, hold_ms, gap_ms, text=None, key=None, modifiers=()):
    """Submit one complete, validated batch. Never advance or replay the guest."""
    if getattr(session, "_keyboard_leases", {}):
        raise ValueError("Release held keyboard leases before paced input")
    if text is None:
        strokes = [(session._key_name(key), list(modifiers))]
        operation, fields = "keyboard-press", dict(key=strokes[0][0])
    else:
        strokes = [(session._key_name(name), mods) for name, mods in map(_stroke, text)]
        operation, fields = "keyboard-type", dict(length=len(text))
    pacing = _pacing(hold_ms, gap_ms, len(strokes))
    events, count = _batch(strokes, pacing["nominal_hold_ms"], pacing["nominal_gap_ms"])
    status = session._raw_status()
    session._check_program(status)
    if (not session.deterministic or not _known_tick(status) or status.get("paused") is not True
            or not status.get("program")
            or any(type(status.get(k)) is not int or status[k] < 0
                   for k in ("state_seq", "stop_seq", "req", "input_queue"))):
        raise RustDOSProbeError("Paced input needs a confirmed paused deterministic program")
    # Default text has always supported appending to a paused native queue.
    # The receipt counts the entire queue, including previously submitted edges.
    pending = status["input_queue"]
    if pending and not (text is not None and (hold_ms, gap_ms) == (40, 40)):
        raise ValueError("Paced input requires an empty native input queue")
    try:
        reply = session.probe._json_request("POST", "/api/input/batch", events, timeout=10.0,
                                            if_state_seq=status["state_seq"])
        op = reply.get("op")
        if (not session._input_acknowledged(reply) or reply.get("held") is not True
                or reply.get("done") or reply.get("queued") != pending + count
                or type(reply.get("req")) is not int or reply["req"] != op
                or op <= status["req"] or op in session._input_ops
                or any(type(reply.get(k)) is not int or reply[k] != status[k]
                       for k in ("state_seq", "stop_seq"))):
            raise RustDOSProbeError("Unconfirmed Rust-DOS paced keyboard operation")
        return session._input_result(operation, reply, accepted=True, delivery="queued",
                                     pacing=pacing, **fields)
    except BaseException as error:
        # A lost reply can leave an accepted batch with no trackable owner.
        session._close_after_error(error)
        raise
