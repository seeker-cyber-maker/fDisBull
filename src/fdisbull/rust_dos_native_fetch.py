"""One isolated interpreter fetch. A journal receipt is not a trace page."""

from .rust_dos_boundary import UnqualifiedBoundary, _registers
from .rust_dos_image import paragraph_stop
from .rust_dos_probe import RustDOSEditConflict, RustDOSProbeError
from .rust_dos_trace import _native_hex


def _same(left, right):
    """Compare JSON values without treating booleans and numbers as interchangeable."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_same(left[k], right[k]) for k in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(_same(a, b) for a, b in zip(left, right))
    return left == right


def _register_receipt(recorded, raw, status):
    """Check the paused CPU, including the aliases omitted by the arithmetic plan."""
    if not isinstance(recorded, dict) or not isinstance(raw, dict):
        return False
    try:
        if not paragraph_stop(raw, status, status["cpu_mode"]):
            return False
        actual = _registers(raw)
        if _registers(recorded) != actual:
            return False
        for field in ("system", "cr0", "flags_set"):
            if (field in raw) != (field in recorded) or not _same(recorded.get(field), raw.get(field)):
                return False
        for word in ("ax", "bx", "cx", "dx", "si", "di", "sp", "bp", "ip", "flags"):
            if word in raw or word in recorded:
                expected = actual["e" + word] & 0xffff
                if any(_native_hex(row, word, 4) != expected for row in (raw, recorded)):
                    return False
    except (KeyError, ValueError, TypeError):
        return False
    return True


def _idle(status):
    trace = status.get("trace") or {}
    return (status.get("paused") is True and status.get("quiescent") is True
            and status.get("op") is None and status.get("cpu_state") == "Running"
            and all(type(status.get(k)) is int and status[k] == 0
                    for k in ("breakpoints", "watchpoints", "input_queue"))
            and trace.get("enabled") is False and trace.get("active") is False
            and trace.get("remaining") is None)


def isolated(session, before, status, *, data_range=False):
    """Check exposed isolation conditions. The emulator rechecks hidden state."""
    entry = getattr(session, "initial_stop", None) or {}
    program = (entry.get("stop") or {}).get("program")
    regs = before["registers"]
    pc = regs["cs"] * 16 + regs["eip"]
    code = bytes.fromhex(before["execution_bytes"])
    original = bytes.fromhex(before["ram_bytes"])
    if (not _idle(status) or not isinstance(program, dict) or not status.get("instance")
            or status["instance"] != entry.get("instance")
            or not program.get("entry") or program.get("entry") != entry.get("cs_ip")
            or program.get("name") != status.get("program")
            or not program.get("psp") or program["psp"] != status.get("current_psp")
            or program["psp"] == "0000" or before["cpu_mode"] not in ("real", "v86")
            or any(status.get(k) != before[k] for k in ("program", "cpu_mode", "state_seq", "stop_seq", "icount"))
            or any(type(status.get(k)) is not int for k in ("state_seq", "stop_seq", "icount"))
            or not status["state_seq"] >= status["stop_seq"] > 0
            or not _same((status.get("stop") or {}).get("seq"), before["stop_seq"])
            or status.get("cs_ip") != f"{regs['cs']:04X}:{regs['eip']:04X}"
            or regs["eflags"] & 0x100 or regs["eip"] + len(code) > 0xffff
            or pc < (0x500 if data_range else 0x1000) or pc + len(code) > 0xa0000 or len(original) != len(code)
            or not original or (not data_range and original[0] == 0xfe)  # Possible service trap.
            or (getattr(session, "_cpu_delta_history", None) or {}).get("frozen")):
        return False
    if data_range:
        # The range handler checks the decoded original instruction.
        # FE /0 and /1 are ordinary byte increments and decrements.
        return code == original
    if code[0] in range(0xa0, 0xa4):
        offset = int.from_bytes(code[1:], "little")
        width = 1 + (code[0] & 1)
        address = regs["ds"] * 16 + offset
        return (len(code) == 3 and offset + width <= 0x10000 and 0x1000 <= address <= 0xa0000 - width
                and (code[0] < 0xa2 or address >= pc + len(code) or address + width <= pc))
    return True


def _short_branch(code):
    return len(code) == 2 and (0x70 <= code[0] <= 0x7f or 0xe0 <= code[0] <= 0xe3 or code[0] == 0xeb)


def _integer_form(code, regs):
    """Mirror the negotiated subset. The layer planner checks the mapped image."""
    if len(code) == 1 and 0x40 <= code[0] <= 0x4f or _short_branch(code):
        return True
    if code[0] not in (0x8a, 0x8b):
        return False
    if len(code) == 2 and code[1] & 0xc7 == 0:
        offset = (regs["ebx"] + regs["esi"]) & 0xffff
    elif len(code) == 4 and code[1] & 0xc7 == 6:
        offset = int.from_bytes(code[2:], "little")
    else:
        return False
    width = 1 + (code[0] & 1)
    return offset + width <= 0x10000 and 0x1000 <= regs["ds"] * 16 + offset <= 0xa0000 - width


def can_replace(session, before, status):
    feature = getattr(session, "_native_feature", None)
    if not callable(feature) or feature("step_fetch_accumulator_v1") is not True:
        return False
    code = bytes.fromhex(before["execution_bytes"])
    if not code or before["ram_bytes"] == before["execution_bytes"]:
        return False
    # These extensions each cover both opcode families independently of
    # the earlier register and accumulator ADD/SUB/CMP extensions.
    direct = len(code) == 2 and code[1] >= 0xc0
    immediate = len(code) == 2 + (code[0] & 1)
    if (direct and (code[0] & 0xfc) in (0x10, 0x18)
            or immediate and (code[0] & 0xfe) in (0x14, 0x1c)):
        return feature("step_fetch_carry_v1") is True and isolated(session, before, status)
    if (direct and ((code[0] & 0xfc) in (0x08, 0x20, 0x30) or code[0] in (0x84, 0x85))
            or immediate and (code[0] & 0xfe) in (0x0c, 0x24, 0x34, 0xa8)):
        return feature("step_fetch_logic_v1") is True and isolated(session, before, status)
    basic = len(code) == {0x90: 1, 0xb0: 2, 0xb8: 3, 0xa0: 3, 0xa1: 3}.get(code[0])
    if direct and (code[0] & 0xfc) in (0x00, 0x28, 0x38, 0x88):
        return feature("step_fetch_reg_v1") is True and isolated(session, before, status)
    if (len(code) == 2 and code[0] in (0x04, 0x2c, 0x3c)
            or len(code) == 3 and code[0] in (0x05, 0x2d, 0x3d)):
        return feature("step_fetch_alu_imm_v1") is True and isolated(session, before, status)
    if len(code) == 3 and code[0] in (0xa2, 0xa3):
        return feature("step_fetch_store_v1") is True and isolated(session, before, status)
    if not basic:
        immediate = (len(code) == 2 and 0xb0 <= code[0] <= 0xb7
                     or len(code) == 3 and 0xb8 <= code[0] <= 0xbf
                     or len(code) == 6 and code[0] == 0x66 and 0xb8 <= code[1] <= 0xbf)
        if immediate:
            if feature("step_fetch_mov_imm_v1") is not True:
                return False
        elif feature("step_fetch_integer_v1") is not True or not _integer_form(code, before["registers"]):
            return False
    return isolated(session, before, status)


def _verify(before, initial, reply, raw, status, observe_data, next_ip):
    regs = before["registers"]
    code = bytes.fromhex(before["execution_bytes"])
    stop = status.get("stop") or {}
    op = reply.get("op")
    seq = status.get("stop_seq")
    if (not _idle(status) or reply.get("paused") is not True or "superseded_by" in reply
            or type(op) is not int or op <= 0 or type(seq) is not int or seq <= before["state_seq"]
            or any(type(row.get(k)) is not int or row[k] != seq
                   for row in (reply, raw, status) for k in ("state_seq", "stop_seq"))
            or any(status.get(k) != initial[k] for k in ("instance", "current_psp", "program", "cpu_mode"))
            or not _same(stop, reply.get("stop")) or not _same(stop.get("seq"), seq)
            or not _same(stop.get("op"), op)
            or stop.get("type") != "paused" or stop.get("reason") != "step" or reply.get("reason") != "step"
            or any(type(row.get("icount")) is not int or row["icount"] != before["icount"] + 1
                   or row.get("cs_ip") != f"{regs['cs']:04X}:{next_ip:04X}"
                   for row in (reply, stop, status))
            or not _same(reply.get("registers"), stop.get("registers"))
            or not _register_receipt(stop.get("registers"), raw, status)):
        raise RustDOSProbeError("Unconfirmed guarded interpreter stop")
    receipt = reply.get("fetch")
    transfer = observe_data or code[0] in (0xa2, 0xa3)
    expected = dict(op=op, stop_seq_before=before["stop_seq"], icount_before=before["icount"],
                    physical=regs["cs"] * 16 + regs["eip"])
    if (not isinstance(receipt, dict) or not _same(receipt, stop.get("fetch"))
            or any(type(receipt.get(k)) is not int or receipt[k] != v for k, v in expected.items())
            or receipt.get("dispatched") is not True or receipt.get("verified") is not True
            or receipt.get("substitution") is not (not observe_data)
            or (not isinstance(receipt.get("data"), dict) if transfer else receipt.get("data") is not None)
            or receipt.get("cs_ip_before") != initial["cs_ip"]
            or bytes.fromhex(receipt.get("expected", "")).hex() != before["ram_bytes"]
            or bytes.fromhex(receipt.get("effective", "")) != code):
        raise RustDOSProbeError("Unverified guarded interpreter fetch")
    return receipt


def _store_guard(before, code, operands):
    """Bind the write checked by _substitution_ranges to the stopped DS and AX."""
    if len(operands) != 1:
        raise UnqualifiedBoundary("Missing replacement MOV destination")
    operand, = operands
    regs = before["registers"]
    width = 1 + (code[0] & 1)
    offset = int.from_bytes(code[1:], "little")
    linear = regs["ds"] * 16 + offset
    old = bytes.fromhex(operand["before_hex"])
    new = bytes.fromhex(operand["after_hex"])
    if (operand["access"] != "w" or operand["segment"] != "ds" or operand["linear"] != linear
            or operand["length"] != width or len(old) != width or new != regs["eax"].to_bytes(4, "little")[:width]):
        raise UnqualifiedBoundary("Replacement MOV destination or value changed")
    return dict(linear=linear, before=list(old), after=list(new))


def guarded_step(session, before, status, *, timeout, observe_data=False, branch_ip=None, operands=()):
    """Execute once. Callers also check their predicted register and operand effects."""
    if timeout <= 0:
        raise TimeoutError("Deadline expired before guarded interpreter step")
    if observe_data and not isolated(session, before, status):
        raise UnqualifiedBoundary("Guarded interpreter step requires an isolated DOS stop")
    original = bytes.fromhex(before["ram_bytes"])
    code = bytes.fromhex(before["execution_bytes"])
    next_ip = before["registers"]["eip"] + len(code)
    if _short_branch(code):
        # Use the independent plan, never an endpoint taken from the reply.
        if type(branch_ip) is not int or not 0 <= branch_ip <= 0xffff:
            raise UnqualifiedBoundary("A guarded branch requires a predicted 16-bit IP")
        next_ip = branch_ip
    payload = dict(stop_seq=before["stop_seq"], cs_ip=status["cs_ip"],
                   program=session.initial_stop["stop"]["program"], expected=list(original))
    if observe_data:
        feature = getattr(session, "_native_feature", None)
        if (not callable(feature) or feature("step_data_moffs_v1") is not True
                or before["ram_bytes"] != before["execution_bytes"]
                or len(original) != 3 or not 0xa0 <= original[0] <= 0xa3):
            raise UnqualifiedBoundary("Data step requires an original accumulator MOV")
    else:
        if not can_replace(session, before, status):
            raise UnqualifiedBoundary("Unqualified interpreter replacement")
        payload["code"] = list(code)
        if code[0] in (0xa2, 0xa3):
            payload["store"] = _store_guard(before, code, operands)
    accepted = False
    try:
        reply = session.probe.native_control("step_data" if observe_data else "step_fetch", payload,
                                             if_state_seq=before["state_seq"], timeout=timeout)
        accepted = True
        raw = session.probe.registers()
        if session.memory(before["address"], length=len(original))["hex"] != original.hex():
            raise RustDOSProbeError("Guarded interpreter step changed original RAM")
        after = session._raw_status()
        return after, raw, _verify(before, status, reply, raw, after, observe_data, next_ip)
    except BaseException as error:
        # A guarded refusal can leave the exact same stop intact. A reset
        # may also return HTTP 409, so prove its identity before retaining it.
        if not accepted and isinstance(error, RustDOSEditConflict) and not session.closed:
            try:
                current = session._raw_status()
                unchanged = isolated(session, before, current) and _same(current["stop"], status["stop"])
            except BaseException as check:
                error.add_note(f"Could not verify refused interpreter stop: {check}")
            else:
                if unchanged:
                    raise
        if not session.closed:
            session._close_after_error(error)
        raise
