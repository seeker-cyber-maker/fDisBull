"""Bounded, instruction-qualified DOS data accesses, without a bus tracer.

For supported operands, compare the pre-step source, native fetch,
expected PC and destination readback. Equal values are allowed. A direct
branch requires a predicted and verified endpoint in the original module.
"""
from copy import deepcopy
import time
import uuid

import iced_x86 as ix

from .memory_search_runtime import _locked
from .operation_budget import request_deadline
from .rust_dos_boundary import UnqualifiedBoundary, _registers, advance, condition_taken, observe
from .rust_dos_trace import _native_hex


_MAX_STEPS = 128
_ACCESS_VIEWS = {"instruction": None, "dosbox-rep": 4, "rep-element": 1}
_NAMES = {value: key.lower() for key, value in vars(ix.Register).items() if key.isupper()}
_HIGH_BYTES = {ix.Register.AH, ix.Register.BH, ix.Register.CH, ix.Register.DH}
_IMMEDIATES = {ix.OpKind.IMMEDIATE8, ix.OpKind.IMMEDIATE16, ix.OpKind.IMMEDIATE32,
               ix.OpKind.IMMEDIATE8TO16, ix.OpKind.IMMEDIATE8TO32}


def _field(reg):
    full = _NAMES.get(ix.RegisterExt.full_register32(reg))
    if full not in ("eax", "ebx", "ecx", "edx", "esi", "edi", "ebp", "esp"):
        raise UnqualifiedBoundary("Instruction access requires a general-purpose register")
    return full, 8 if reg in _HIGH_BYTES else 0, ix.RegisterExt.size(reg)


def _segment(raw, segment, value):
    cache = raw["system"]["segments"].get(segment, {})
    if (_native_hex(cache, "base", 8) != value * 16
            or _native_hex(cache, "limit", 8) != 0xffff):
        raise UnqualifiedBoundary("Data segment does not have a verified DOS paragraph mapping")


_ALU = {getattr(ix.Mnemonic, name): name
        for name in ("CMP", "TEST", "ADD", "ADC", "SUB", "SBB", "AND", "OR", "XOR")}
_SCALAR = {ix.Mnemonic.MOV, ix.Mnemonic.INC, ix.Mnemonic.DEC, *_ALU}


def _operand(instruction, regs, raw):
    memories = list(ix.InstructionInfoFactory().info(instruction).used_memory())
    if (instruction.has_lock_prefix or instruction.has_rep_prefix or instruction.has_repne_prefix
            or instruction.flow_control != ix.FlowControl.NEXT):
        raise UnqualifiedBoundary("Instruction access cannot cross repeated, locked or control instructions")
    if not memories and instruction.mnemonic == ix.Mnemonic.NOP and not instruction.op_count:
        return None
    if instruction.mnemonic not in _SCALAR:
        raise UnqualifiedBoundary("Unsupported scalar instruction for data access")
    for n in range(instruction.op_count):
        kind = instruction.op_kind(n)
        if kind == ix.OpKind.REGISTER:
            _field(instruction.op_register(n))
        elif kind != ix.OpKind.MEMORY and kind not in _IMMEDIATES:
            raise UnqualifiedBoundary("Unsupported instruction operand")
    if not memories:
        return None
    if instruction.mnemonic == ix.Mnemonic.MOV and instruction.op_count == 2:
        modes = {ix.OpAccess.READ: "r", ix.OpAccess.WRITE: "w"}
    elif (instruction.mnemonic in (ix.Mnemonic.INC, ix.Mnemonic.DEC)
          and instruction.op_count == 1 and instruction.op0_kind == ix.OpKind.MEMORY):
        modes = {ix.OpAccess.READ_WRITE: "rw"}
    elif instruction.mnemonic in _ALU and instruction.op_count == 2:
        if instruction.op0_kind == ix.OpKind.MEMORY:
            read_only = instruction.mnemonic in (ix.Mnemonic.CMP, ix.Mnemonic.TEST)
            modes = {ix.OpAccess.READ: "r"} if read_only else {ix.OpAccess.READ_WRITE: "rw"}
        elif instruction.op0_kind == ix.OpKind.REGISTER and instruction.op1_kind == ix.OpKind.MEMORY:
            modes = {ix.OpAccess.READ: "r"}
        else:
            raise UnqualifiedBoundary("Expected one explicit memory operand")
    else:
        raise UnqualifiedBoundary("Unsupported memory instruction")
    if len(memories) != 1:
        raise UnqualifiedBoundary("Expected exactly one memory operand")
    return _memory_operand(memories[0], modes, regs, raw)


def _memory_operand(memory, modes, regs, raw):
    """Resolve one explicit operand using the stopped 16-bit segment cache."""
    size = ix.MemorySizeExt.size(memory.memory_size)
    segment = _NAMES[memory.segment]
    if (memory.access not in modes or size not in (1, 2, 4)
            or memory.address_size != ix.CodeSize.CODE16 or memory.vsib_size
            or segment not in ("ds", "ss", "es", "cs")):
        raise UnqualifiedBoundary("Unsupported data address, segment, width or access mode")
    _segment(raw, segment, regs[segment])
    offset = memory.displacement
    for reg in (memory.base, memory.index):
        if reg != ix.Register.NONE:
            if reg not in (ix.Register.BX, ix.Register.BP, ix.Register.SI, ix.Register.DI) or memory.scale != 1:
                raise UnqualifiedBoundary("Unsupported data address register")
            offset += regs[_field(reg)[0]] & 0xffff
    offset &= 0xffff
    linear = regs[segment] * 16 + offset
    if offset + size > 0x10000 or linear < 0x500 or linear + size > 0xa0000:
        raise UnqualifiedBoundary("Data operand leaves conventional RAM or crosses a segment boundary")
    return dict(access=modes[memory.access], segment=segment, offset=offset, linear=linear, length=size)


def _verify_move(ins, operand, before, after, old, new):
    size = operand["length"]
    if operand["access"] == "r":
        name, shift, width = _field(ins.op0_register)
        mask = ((1 << (size * 8)) - 1) << shift
        expected = (before[name] & ~mask) | (int.from_bytes(old, "little") << shift)
        if width != size or after[name] != expected or new != old:
            raise UnqualifiedBoundary("MOV read or destination register readback mismatch")
        target = {**before, name: expected}
    else:
        if ins.op1_kind == ix.OpKind.REGISTER:
            name, shift, width = _field(ins.op1_register)
            value = before[name] >> shift
        else:
            value, width = ins.immediate(1), size
        if width != size or new != value.to_bytes(4, "little")[:size]:
            raise UnqualifiedBoundary("MOV write readback mismatch")
        target = before
    if after != dict(target, eip=ins.next_ip16):
        raise UnqualifiedBoundary("MOV register or flags readback mismatch")


def _alu_result(op, a, b, sign, initial, observed):
    """Evaluate scalar arithmetic and the last comparison of a string operation."""
    mask = 2 * sign - 1
    flags = initial & ~0x8D5
    logical = op in ("AND", "OR", "XOR", "TEST")
    if logical:
        if op == "OR":
            result = a | b
        elif op == "XOR":
            result = a ^ b
        else:
            result = a & b
        # Only AF is undefined for logical operations. CF and OF must clear.
        flags |= observed & 0x10
    else:
        subtract = op in ("CMP", "SUB", "SBB")
        carry = initial & 1 if op in ("ADC", "SBB") else 0
        # Use the original operands for the half-carry and overflow tests.
        # Adding CF to b first could wrap b or change its sign.
        full = a - b - carry if subtract else a + b + carry
        result = full & mask
        if not 0 <= full <= mask:
            flags |= 1
        if (a ^ b ^ result) & 0x10:
            flags |= 0x10
        overflow = (a ^ b) if subtract else ~(a ^ b)
        if overflow & (a ^ result) & sign:
            flags |= 0x800
    if result & sign:
        flags |= 0x80
    if result == 0:
        flags |= 0x40
    if (result & 0xff).bit_count() % 2 == 0:
        flags |= 4
    return result, flags, 0x10 if logical else 0


def _verify_alu(ins, before, after, old, new):
    op = _ALU[ins.mnemonic]
    sign = 1 << (len(old) * 8 - 1)
    mask = 2 * sign - 1
    memory = int.from_bytes(old, "little")
    dest_memory = ins.op0_kind == ix.OpKind.MEMORY
    if ins.op1_kind in _IMMEDIATES:
        # iced exposes negative sign-extended immediates as unsigned u64.
        other = ins.immediate(1) & mask
    else:
        name, shift, width = _field(ins.op1_register if dest_memory else ins.op0_register)
        if width != len(old):
            raise UnqualifiedBoundary("Data and register widths disagree")
        other = (before[name] >> shift) & mask
    a, b = (memory, other) if dest_memory else (other, memory)
    result, flags, undefined = _alu_result(op, a, b, sign, before["eflags"], after["eflags"])
    expected = dict(before, eip=ins.next_ip16, eflags=flags)
    expected_memory = old
    if op not in ("CMP", "TEST"):
        if dest_memory:
            expected_memory = result.to_bytes(len(old), "little")
        else:
            expected[name] = (before[name] & ~(mask << shift)) | (result << shift)
    if new != expected_memory or after != expected:
        raise UnqualifiedBoundary(f"{op} memory, register or flags readback mismatch")
    return undefined


def _verify_inc_dec(ins, before, after, old, new):
    increment = ins.mnemonic == ix.Mnemonic.INC
    sign = 1 << (len(old) * 8 - 1)
    source = int.from_bytes(old, "little")
    result = (source + (1 if increment else -1)) & (2 * sign - 1)
    if new != result.to_bytes(len(old), "little"):
        raise UnqualifiedBoundary("INC/DEC memory readback mismatch")
    # Only OF SF ZF AF PF are written. In particular, CF is preserved.
    flags = before["eflags"] & ~0x8D4
    if source == (sign - 1 if increment else sign):
        flags |= 0x800
    if result & sign:
        flags |= 0x80
    if result == 0:
        flags |= 0x40
    if (source ^ result) & 0x10:
        flags |= 0x10
    if (result & 0xff).bit_count() % 2 == 0:
        flags |= 4
    if after != dict(before, eip=ins.next_ip16, eflags=flags):
        raise UnqualifiedBoundary("INC/DEC register or flags readback mismatch")


def _near_transfer(ins, data, regs):
    """Predict an unprefixed, 16-bit, intra-segment control transfer."""
    if ins.flow_control == ix.FlowControl.NEXT:
        return None
    if ins.op_count != 1 or ins.op0_kind != ix.OpKind.NEAR_BRANCH16:
        raise UnqualifiedBoundary("Unsupported control transfer for instruction access")
    op = data[0]
    expected = regs.copy()
    if op in (0xeb, 0xe9):
        taken = True
    elif 0x70 <= op <= 0x7f or op == 0x0f and len(data) == 4 and 0x80 <= data[1] <= 0x8f:
        taken = condition_taken(data[1] if op == 0x0f else op, regs["eflags"])
    elif op == 0xe3:
        taken = regs["ecx"] & 0xffff == 0
    elif 0xe0 <= op <= 0xe2:
        cx = (regs["ecx"] - 1) & 0xffff
        expected["ecx"] = (regs["ecx"] & 0xffff0000) | cx
        taken = cx != 0 and (op == 0xe2 or bool(regs["eflags"] & 64) == (op == 0xe1))
    else:
        raise UnqualifiedBoundary("Instruction access requires an unprefixed near JMP, Jcc, JCXZ or LOOP")
    expected["eip"] = ins.near_branch16 if taken else ins.next_ip16
    return expected


def _carry_flags(data, flags):
    if data == b"\xf8":
        return flags & ~1
    if data == b"\xf9":
        return flags | 1
    if data == b"\xf5":
        return flags ^ 1
    return None


def _implicit_plan(session, ins, data, regs, raw):
    if ins.mnemonic in (ix.Mnemonic.LEA, ix.Mnemonic.LEAVE):
        from .rust_dos_frame import frame_plan
        return frame_plan(session, ins, data, regs, raw)
    if ins.code in (ix.Code.CALL_RM16, ix.Code.JMP_RM16, ix.Code.PUSH_RM16, ix.Code.POP_RM16):
        from .rust_dos_stack import word_transfer_plan
        return word_transfer_plan(session, ins, data, regs, raw)
    flags = _carry_flags(data, regs["eflags"])
    if flags is not None:
        return [], dict(regs, eip=ins.next_ip16, eflags=flags)
    if ins.mnemonic in (ix.Mnemonic.CALL, ix.Mnemonic.RET, ix.Mnemonic.PUSH, ix.Mnemonic.POP,
                        ix.Mnemonic.PUSHF, ix.Mnemonic.PUSHA, ix.Mnemonic.POPA):
        from .rust_dos_stack import stack_plan
        plan = stack_plan(session, ins, data, regs, raw)
        if plan is not None:
            operand, expected = plan
            return (operand if isinstance(operand, list) else [operand]), expected
    if ins.mnemonic in (ix.Mnemonic.MOVSB, ix.Mnemonic.MOVSW, ix.Mnemonic.LODSB,
                        ix.Mnemonic.LODSW, ix.Mnemonic.STOSB, ix.Mnemonic.STOSW,
                        ix.Mnemonic.CMPSB, ix.Mnemonic.CMPSW, ix.Mnemonic.SCASB,
                        ix.Mnemonic.SCASW, ix.Mnemonic.CLD, ix.Mnemonic.STD):
        from .rust_dos_strings import string_plan
        return string_plan(session, ins, data, regs, raw)
    return None


def _match_access(points, operands):
    """Preserve point registration order, including one point covering two operands."""
    matches = {}
    for key, point in points.items():
        ranges = [i for i, operand in enumerate(operands)
                  if any(mode in point["access"] for mode in operand["access"])
                  and point["linear"] < operand["linear"] + operand["length"]
                  and operand["linear"] < point["linear"] + point["length"]]
        if ranges:
            matches[key] = ranges
    if not matches:
        return None
    first = next(iter(matches))
    return dict(kind="breakpoint", breakpoint_id=first, breakpoint_ids=list(matches),
                data_access=operands[matches[first][0]], data_accesses=operands,
                matched_operand_indices=matches)


class RustDOSAccessMixin:
    def _require_native_execution(self):
        if getattr(self, "_access_points", None):
            raise ValueError("Instruction access breakpoints require an isolated bounded run")

    def _access_admit(self):
        if (getattr(self, "_layers", None) or getattr(self, "_hooks", None)
                or self._native_control_ids()):
            raise ValueError("Instruction access requires isolated control without layers, hooks or native points")
        status = self._raw_status()
        self._check_program(status)
        if (status.get("quiescent") is not True or status.get("paused") is not True
                or getattr(self, "_keyboard_leases", {}) or self._mouse_leases):
            raise ValueError("Instruction access requires a quiescent paused guest with released input")
        return status

    def _access_mapping(self, address, cs, access, length):
        query, project = self._address_string(address, cs, length=length)
        verification = {"bytes_verified": False}
        if access == "x":
            if length != 1 or project is None:
                raise ValueError("Checked execution requires one analyzed project instruction")
            query, verification = self._verify_instruction(address, cs, project)
        linear = self._runtime_linear(query)
        if linear < 0x500 or linear + length > 0xa0000:
            raise ValueError("Instruction access requires conventional RAM above the BIOS data area")
        return query, project, linear, verification

    @_locked
    def _access_breakpoint(self, address, *, cs, access, length, view):
        if access not in ("r", "w", "rw", "x") or type(length) is not int or not 1 <= length <= 256:
            raise ValueError("Instruction access requires r, w, rw or x and a length of 1..256")
        if any(point["view"] != view for point in self._access_points.values()):
            raise ValueError("Use one instruction access view at a time")
        if len(self._access_points) >= 32:
            raise ValueError("At most 32 instruction access points are supported")
        self._access_admit()
        self._search_paused()
        query, project, linear, verification = self._access_mapping(address, cs, access, length)
        identifier = "access:" + uuid.uuid4().hex
        item = dict(breakpoint_id=identifier, address=query, linear=linear, length=length,
                    access=access, view=view, project_address=hex(project) if project is not None else None,
                    hardware_bus_observed=False, **verification)
        result = dict(item, run=self.run_id, backend=self.backend_name, breakpoints=[item.copy()],
                      max_steps=_MAX_STEPS, stop_semantics="checked operands and native instruction transition")
        if _ACCESS_VIEWS[view]:
            result.update(stop_semantics="checked REP groups with paused CX/IP edits",
                          native_restart=False, rep_group_size=_ACCESS_VIEWS[view])
        self._event("breakpoint" if access == "x" else "data-breakpoint", result)
        item["params"] = deepcopy(dict(address=address, cs=cs, length=length, access=access, view=view))
        self._access_points[identifier] = item
        return result

    @_locked
    def _delete_access_breakpoint(self, identifier):
        if identifier not in self._access_points:
            raise ValueError("Unknown instruction access breakpoint")
        del self._access_points[identifier]
        result = dict(run=self.run_id, backend=self.backend_name, deleted=identifier)
        self._event("delete-breakpoint", result)
        return result

    def _match_endpoint(self, status, operands):
        """Coalesce the just-completed access and the next PC into one stop."""
        stop = _match_access(self._access_points, operands)
        hits = {key: item for key, item in self._access_points.items()
                if item["access"] == "x" and item["address"] == status["cs_ip"]}
        if not hits:
            return stop
        endpoint = observe(self)
        if (any(status[k] != endpoint[k] for k in ("state_seq", "stop_seq", "icount", "program"))
                or any(endpoint["execution_bytes"] != item["runtime_bytes"]
                       or endpoint["project_address"] != item["project_address"] for item in hits.values())):
            raise UnqualifiedBoundary("Checked execution target changed before readback")
        if stop is None:
            stop = dict(kind="breakpoint", breakpoint_ids=[])
        ids = [key for key in self._access_points if key in hits or key in stop["breakpoint_ids"]]
        stop.update(breakpoint_ids=ids, breakpoint_id=ids[0], execution_breakpoint_ids=list(hits),
                    execution_boundary=endpoint)
        return stop

    def _rep_group(self, before, operands, deadline, limit):
        """Expose a checked group of REP iterations.

        Run the actual guest instruction with a bounded CX. Return to its
        original IP with the unconsumed count only after a checked native
        step. Neither register write is a native interrupt or a guest fetch.
        """
        regs = before["registers"]
        pc = regs["cs"] * 16 + regs["eip"]
        for op in operands:
            if ("w" in op["access"] and op["linear"] < pc + 2
                    and pc < op["linear"] + op["length"]):
                raise UnqualifiedBoundary("REP restart would overwrite its own instruction")
        if time.monotonic() >= deadline:
            raise TimeoutError("REP deadline expired before count adjustment")
        limited = dict(regs, ecx=(regs["ecx"] & 0xffff0000) | limit)
        try:
            self._checked_cpu_write(before["state_seq"], {"ecx": limited["ecx"]})
            start = observe(self)
            if (start["registers"] != limited
                    or any(start[k] != before[k] for k in (
                        "icount", "program", "cpu_mode", "project_address", "execution_bytes"))):
                raise UnqualifiedBoundary("REP count adjustment changed the program or CPU")
            step, visited = self._access_transition(start, deadline, rep_limit=None)
            # The full preflight predicted more visits than this group, including
            # the correct termination condition for REPE and REPNE.
            if (len(visited) != len(operands) or any(op["repeat_count"] != limit for op in visited)):
                raise UnqualifiedBoundary("REP group ended before its predicted boundary")
            for full, part in zip(operands, visited, strict=True):
                size = limit * full["element_width"]
                skip = full["length"] - size if full["direction"] == "descending" else 0
                if (part["linear"] != full["linear"] + skip or part["length"] != size
                        or any(part[k] != full[k][2 * skip:2 * (skip + size)]
                               for k in ("before_hex", "after_hex"))):
                    raise UnqualifiedBoundary("REP group differs from the initial operand prediction")
            raw = self.probe.registers()
            after = _registers(raw)
            repeat = operands[0].get("repeat")
            if repeat and bool(after["eflags"] & 0x40) != (repeat == "repe"):
                raise UnqualifiedBoundary("REP comparison terminated before the restart")
            if (after["ecx"] != regs["ecx"] & 0xffff0000 or after["eip"] != regs["eip"] + 2
                    or any(raw.get(k) != step[k] for k in ("state_seq", "stop_seq"))):
                raise UnqualifiedBoundary("REP group did not consume its bounded count")
            resume = dict(ecx=regs["ecx"] - limit, eip=regs["eip"])
            self._checked_cpu_write(step["state_seq"], resume)
            final = observe(self)
            status = self._raw_status()
            if (final["registers"] != {**after, **resume}
                    or final["icount"] != before["icount"] + 1
                    or any(final[k] != before[k] for k in ("program", "cpu_mode", "execution_bytes"))
                    or any(status[k] != final[k] for k in ("state_seq", "stop_seq", "icount", "program"))):
                raise UnqualifiedBoundary("REP restart CPU or instruction readback mismatch")
        except BaseException as error:
            # A temporary count may be live. Never hand back an uncertain stop.
            if not self.closed:
                self._close_after_error(error)
            raise
        receipt = dict(project_instruction=before["project_address"], original_cx=regs["ecx"] & 0xffff,
                       executed=limit, remaining_cx=resume["ecx"] & 0xffff, restart_ip=resume["eip"],
                       register_edits=["cx", "cx/ip"], native_restart=False,
                       fetched_state_seq=start["state_seq"], step_stop_seq=step["stop_seq"],
                       restart_state_seq=final["state_seq"])
        for op in visited:
            op.update(stop_unit="rep_group", requested_count=receipt["original_cx"],
                      rep_restart=receipt)
        return status, visited

    def _access_transition(self, before, deadline, *, rep_limit=None):
        regs = before["registers"]
        data = bytes.fromhex(before["execution_bytes"])
        ins = ix.Decoder(16, data, ip=regs["eip"]).decode()
        raw = self.probe.registers()
        if (raw.get("state_seq") != before["state_seq"] or _registers(raw) != regs
                or regs["eip"] + ins.len > 0xffff):
            raise UnqualifiedBoundary("Instruction access lost its paused boundary or would wrap IP")
        plan = _implicit_plan(self, ins, data, regs, raw)
        if plan is not None:
            operands, expected = plan
        else:
            expected = _near_transfer(ins, data, regs)
            scalar = None if expected else _operand(ins, regs, raw)
            operands = [scalar] if scalar else []
        if expected and ins.flow_control != ix.FlowControl.NEXT:
            linear = expected["cs"] * 16 + expected["eip"]
            if not self.runtime_base <= linear < self.runtime_base + self.module_size:
                raise UnqualifiedBoundary("Instruction access branch would leave the mapped DOS image")
        snapshots = []
        for operand in operands:
            location = {"space": "linear", "offset": operand["linear"]}
            old = bytes.fromhex(self.memory(location, length=operand["length"])["hex"])
            if plan is not None and old.hex() != operand["before_hex"]:
                raise UnqualifiedBoundary("Instruction operand changed before dispatch")
            snapshots.append((operand, location, old))
        if rep_limit and operands and operands[0].get("repeat_count", 0) > rep_limit:
            # DOSBox-X finishes the fifth byte of STOSB in the same group.
            if not (rep_limit == 4 and ins.mnemonic == ix.Mnemonic.STOSB and operands[0]["repeat_count"] == 5):
                return self._rep_group(before, operands, deadline, rep_limit)
        remaining = int((deadline - time.monotonic()) * 1000)
        if remaining <= 0:
            raise TimeoutError("Instruction access deadline expired before step")
        step = advance(self, before, timeout_ms=remaining)
        if step.get("reason") != "step":
            raise UnqualifiedBoundary("Instruction access interrupted by another native stop")
        after = _registers(step["registers"])
        actual = self.probe.registers()
        if expected is not None and after != expected:
            raise UnqualifiedBoundary("Instruction access endpoint, flags or register mismatch")
        if ((expected is None and after["eip"] != ins.next_ip16)
                or after["cs"] != regs["cs"] or _registers(actual) != after
                or actual["system"].get("mode") != before["cpu_mode"]
                or _native_hex(actual, "cr0", 8) & 0x80000000):
            raise UnqualifiedBoundary("Instruction access did not reach the expected unpaged endpoint")
        for operand, location, old in snapshots:
            segment = operand["segment"]
            if plan is not None and segment == "ss":
                from .rust_dos_stack import check_stack_segment
                check_stack_segment(actual, regs["ss"])
            else:
                _segment(actual, segment, regs[segment])
            new = bytes.fromhex(self.memory(location, length=operand["length"])["hex"])
            if plan is not None:
                mnemonic = operand["mnemonic"]
                if new.hex() != operand["after_hex"]:
                    raise UnqualifiedBoundary(f"{mnemonic} data readback mismatch")
            elif ins.mnemonic in _ALU:
                mnemonic = _ALU[ins.mnemonic]
                undefined = _verify_alu(ins, regs, after, old, new)
                operand.update(eflags_before=regs["eflags"], eflags_after=after["eflags"],
                               undefined_eflags_mask=undefined)
            elif operand["access"] == "rw":
                _verify_inc_dec(ins, regs, after, old, new)
                mnemonic = "INC" if ins.mnemonic == ix.Mnemonic.INC else "DEC"
                operand.update(eflags_before=regs["eflags"], eflags_after=after["eflags"],
                               carry_preserved=True)
            else:
                _verify_move(ins, operand, regs, after, old, new)
                mnemonic = "MOV"
            operand.update(before_hex=old.hex(), after_hex=new.hex(), changed=old != new,
                           instruction=before["address"], project_instruction=before["project_address"],
                           execution_bytes=before["execution_bytes"], hardware_bus_observed=False,
                           mnemonic=mnemonic, evidence=f"checked {mnemonic} fetch, operand and endpoint readback")
        status = self._raw_status()
        if (status.get("paused") is not True or status.get("program") != before["program"]
                or status.get("icount") != before["icount"] + 1
                or any(status.get(k) != step.get(k) or actual.get(k) != step.get(k)
                       for k in ("state_seq", "stop_seq"))):
            raise UnqualifiedBoundary("Instruction access endpoint changed during readback")
        return status, operands

    @_locked
    def _run_access(self, *, guest_ms, timeout_ms, fast_forward, requested=None):
        started = time.monotonic()
        deadline = request_deadline(self, timeout_ms)
        if self.probe._request_deadline is not None:
            deadline = min(deadline, self.probe._request_deadline)
        with self.probe.request_budget(deadline):
            status = self._access_admit()
            start = self._guest_ns(status)
            view = next(iter(self._access_points.values()))["view"]
            restarts = []
            stop = None
            outcome = "instruction_budget"
            limit = _MAX_STEPS if requested is None else min(requested, _MAX_STEPS)
            for count in range(1, limit + 1):
                before = observe(self)
                if (before["state_seq"] != status["state_seq"] or before["stop_seq"] != status["stop_seq"]
                        or status.get("breakpoints") != 0 or status.get("watchpoints") != 0):
                    raise UnqualifiedBoundary("Instruction access lost isolated execution")
                status, operands = self._access_transition(before, deadline, rep_limit=_ACCESS_VIEWS[view])
                if operands and "rep_restart" in operands[0]:
                    restarts.append(operands[0]["rep_restart"])
                elapsed = self._guest_ns(status) - start
                stop = self._match_endpoint(status, operands)
                if stop:
                    outcome = "breakpoint"
                    break
                if guest_ms is not None and elapsed >= guest_ms * 1_000_000:
                    outcome = "guest_time"
                    break
            else:
                if requested == limit:
                    outcome = "step"
        result = dict(run=self.run_id, backend=self.backend_name, outcome=outcome, state="paused", paused=True,
                      timed_out=False, guest_ms=guest_ms, requested_guest_ms=guest_ms,
                      guest_elapsed_ms=elapsed / 1_000_000, steps=count, max_steps=_MAX_STEPS,
                      host_elapsed_ms=round((time.monotonic() - started) * 1000, 3),
                      fast_forward_requested=fast_forward, fast_forward_effective=False,
                      status=status, hook_hits=[], stop_reason=stop,
                      access_view=view, rep_restarts=restarts)
        if stop:
            result["breakpoint_id"] = stop["breakpoint_id"]
        if requested is not None:
            result.update(completed=count == requested, reason=outcome, requested_steps=requested)
        self._event("step" if requested is not None else "run", result)
        return result
