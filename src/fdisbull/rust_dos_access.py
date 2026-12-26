"""Bounded, instruction-qualified DOS data accesses.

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
_MAX_WINDOW = 10000
_STRING_BYTES = 256
_MAX_STRING_BYTES = 65535
_ACCESS_VIEWS = {"instruction": None, "native": None, "layered": None, "dosbox-rep": 4,
                 "rep-element": 1, "rep-boundary": None}
_NAMES = {value: key.lower() for key, value in vars(ix.Register).items() if key.isupper()}
_HIGH_BYTES = {ix.Register.AH, ix.Register.BH, ix.Register.CH, ix.Register.DH}
_IMMEDIATES = {ix.OpKind.IMMEDIATE8, ix.OpKind.IMMEDIATE16, ix.OpKind.IMMEDIATE32,
               ix.OpKind.IMMEDIATE8TO16, ix.OpKind.IMMEDIATE8TO32}


def _native_index_groups(session):
    feature = getattr(session, "_native_feature", None)
    return callable(feature) and all(feature(name) is True for name in (
        "run_data_rep_group_v1", "run_data_index32_v1"))


def access_limits(view, max_steps=None, max_string_bytes=None, *, existing=None):
    """All active checked points share one execution and operand-read budget."""
    if view == "native":
        if max_string_bytes is not None:
            raise ValueError("max_string_bytes requires the instruction view")
        if max_steps is None:
            max_steps = existing["max_steps"] if existing else _MAX_WINDOW
        if type(max_steps) is not int or not 1 <= max_steps <= _MAX_WINDOW:
            raise ValueError("Native data max_steps must be an integer from 1 to 10000")
        if existing and max_steps != existing["max_steps"]:
            raise ValueError("Use one max_steps value for all native data ranges")
        return dict(max_steps=max_steps)
    limits = {}
    for name, value, default, high in (
            ("max_steps", max_steps, _MAX_STEPS, _MAX_WINDOW),
            ("max_string_bytes", max_string_bytes, _STRING_BYTES, _MAX_STRING_BYTES)):
        if value is None:
            value = existing[name] if existing else default
        elif view != "instruction" or type(value) is not int or not 1 <= value <= high:
            raise ValueError(f"{name} requires the instruction view and an integer from 1 to {high}")
        elif existing and value != existing[name]:
            raise ValueError(f"Use one {name} value for all instruction access points")
        limits[name] = value
    return limits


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


def _operand_segment(raw, segment, selector, access):
    """A paragraph base alone cannot prove a retained descriptor permits access."""
    _segment(raw, segment, selector)
    cache = raw["system"]["segments"][segment]
    if "attr" not in cache and "selector" not in cache:
        # Older observers only supplied the base and limit.
        return
    try:
        attr = _native_hex(cache, "attr", 4)
        observed = _native_hex(cache, "selector", 4)
    except ValueError as exc:
        raise UnqualifiedBoundary("Incomplete DOS operand segment cache") from exc
    code = bool(attr & 8)
    # With limit FFFF, every 16-bit offset falls outside expand-down data.
    readable = bool(attr & 2) if code else not (attr & 4)
    writable = not code and bool(attr & 2)
    if (observed != selector or not attr & 0x10 or not readable
            or "w" in access and not writable):
        raise UnqualifiedBoundary("DOS operand segment cache denies this access")


_ALU = {getattr(ix.Mnemonic, name): name
        for name in ("CMP", "TEST", "ADD", "ADC", "SUB", "SBB", "AND", "OR", "XOR")}
_FAR_WORD = {ix.Code.CALL_M1616, ix.Code.CALL_PTR1616, ix.Code.JMP_M1616, ix.Code.JMP_PTR1616,
             ix.Code.RETFW, ix.Code.RETFW_IMM16}
_SHIFTS = {ix.Mnemonic.SHL, ix.Mnemonic.SHR, ix.Mnemonic.SAR, ix.Mnemonic.ROL,
           ix.Mnemonic.ROR, ix.Mnemonic.RCL, ix.Mnemonic.RCR}
_BITS = {getattr(ix.Mnemonic, name): name for name in ("BT", "BTS", "BTR", "BTC", "BSF", "BSR")}


def _offset16(memory, regs, size, table, *, displacement_size=None):
    offset = memory.displacement
    if displacement_size == 1 and offset >= 0x8000:
        offset -= 0x10000
    if table and (memory.base != ix.Register.BX or memory.index != ix.Register.AL or size != 1 or offset):
        raise UnqualifiedBoundary("Unexpected XLAT table address")
    for reg in (memory.base, memory.index):
        if table and reg == ix.Register.AL:
            offset += regs["eax"] & 0xff
            if offset > 0xffff:
                raise UnqualifiedBoundary("XLAT index would wrap the DOS offset")
            continue
        if reg != ix.Register.NONE:
            if reg not in (ix.Register.BX, ix.Register.BP, ix.Register.SI, ix.Register.DI) or memory.scale != 1:
                raise UnqualifiedBoundary("Unsupported data address register")
            offset += regs[_field(reg)[0]] & 0xffff
    if displacement_size is not None and not 0 <= offset <= 0xffff:
        raise UnqualifiedBoundary("Extended segment address would wrap")
    return offset & 0xffff


def _offset32(memory, regs, *, displacement_size=None):
    # Iced supplies the segment from the base (not the index), including
    # overrides, and the displacement already extended to the address size.
    offset = memory.displacement
    if displacement_size == 1 and offset >= 0x80000000:
        offset -= 0x100000000
    if memory.scale not in (1, 2, 4, 8) or memory.index == ix.Register.ESP:
        raise UnqualifiedBoundary("Unsupported 32-bit data index")
    for reg, scale in ((memory.base, 1), (memory.index, memory.scale)):
        if reg != ix.Register.NONE:
            name, _, width = _field(reg)
            if width != 4:
                raise UnqualifiedBoundary("Expected a 32-bit data address register")
            offset += regs[name] * scale
    # Wrap at the address size, then check the full result against the
    # segment limit. A nonzero high word must never alias a low DOS offset.
    if displacement_size is not None and not 0 <= offset <= 0xffffffff:
        raise UnqualifiedBoundary("Extended segment address would wrap")
    return offset & 0xffffffff


def _memory_operand(memory, modes, regs, raw, *, table=False, scalar32=False, byte_delta=0,
                    displacement_size=None):
    """Resolve one explicit operand using the stopped 16-bit segment cache."""
    size = ix.MemorySizeExt.size(memory.memory_size)
    segment = _NAMES[memory.segment]
    if (memory.access not in modes or size not in (1, 2, 4)
            or memory.vsib_size
            or segment not in ("ds", "ss", "es", "cs", "fs", "gs") or segment not in regs):
        raise UnqualifiedBoundary("Unsupported data address, segment, width or access mode")
    extended = segment in ("fs", "gs")
    if extended and (displacement_size is None or table):
        raise UnqualifiedBoundary("Extended segments require explicit scalar operands")
    if extended or memory.address_size == ix.CodeSize.CODE32:
        from .rust_dos_segments import _check_cache
        _check_cache(raw, segment, regs[segment])
    else:
        _operand_segment(raw, segment, regs[segment], modes[memory.access])
    # FS and GS support only unambiguous, non-wrapping addresses. For
    # disp8 the decoder has already sign-extended to the address width.
    if not extended:
        displacement_size = None
    if memory.address_size == ix.CodeSize.CODE16:
        offset = _offset16(memory, regs, size, table, displacement_size=displacement_size)
    elif scalar32 and not table and memory.address_size == ix.CodeSize.CODE32:
        offset = _offset32(memory, regs, displacement_size=displacement_size)
    else:
        raise UnqualifiedBoundary("Unsupported data address size")
    # A bit string can select another word relative to the effective address.
    offset += byte_delta
    linear = regs[segment] * 16 + offset
    if offset < 0 or offset + size > 0x10000 or linear < 0x500 or linear + size > 0xa0000:
        raise UnqualifiedBoundary("Data operand leaves conventional RAM or crosses a segment boundary")
    return dict(access=modes[memory.access], segment=segment, offset=offset, linear=linear, length=size)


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


def _implicit_plan(session, ins, data, regs, raw, *, max_string_bytes=_STRING_BYTES):
    from .rust_dos_segments import segment_plan
    plan = segment_plan(session, ins, data, regs, raw)
    if plan is not None:
        return plan
    if ins.code in _FAR_WORD:
        from .rust_dos_far import far_plan
        return far_plan(session, ins, data, regs, raw)
    if ins.mnemonic in (ix.Mnemonic.LEA, ix.Mnemonic.ENTER, ix.Mnemonic.LEAVE):
        from .rust_dos_frame import frame_plan
        return frame_plan(session, ins, data, regs, raw)
    if ins.code in (ix.Code.CALL_RM16, ix.Code.JMP_RM16, ix.Code.PUSH_RM16, ix.Code.POP_RM16):
        from .rust_dos_stack import word_transfer_plan
        return word_transfer_plan(session, ins, data, regs, raw)
    flags = _carry_flags(data, regs["eflags"])
    if flags is not None:
        return [], dict(regs, eip=ins.next_ip16, eflags=flags)
    if ins.mnemonic in (ix.Mnemonic.CALL, ix.Mnemonic.RET, ix.Mnemonic.PUSH, ix.Mnemonic.POP,
                        ix.Mnemonic.PUSHF, ix.Mnemonic.PUSHA, ix.Mnemonic.POPA,
                        ix.Mnemonic.PUSHAD, ix.Mnemonic.POPAD):
        from .rust_dos_stack import stack_plan
        plan = stack_plan(session, ins, data, regs, raw, dword=data.startswith(b"\x66"))
        if plan is not None:
            operand, expected = plan
            return (operand if isinstance(operand, list) else [operand]), expected
    if ins.is_string_instruction or ins.mnemonic in (ix.Mnemonic.CLD, ix.Mnemonic.STD):
        from .rust_dos_strings import string_plan
        return string_plan(session, ins, data, regs, raw, max_string_bytes=max_string_bytes)
    return None


def _instruction_plan(session, ins, data, regs, raw, *, max_string_bytes=_STRING_BYTES):
    """Predict every register, memory operand and the architecturally undefined flags."""
    if ins.mnemonic in _BITS:
        from .rust_dos_bits import bit_plan
        return bit_plan(session, ins, data, regs, raw)
    if ins.mnemonic in _SHIFTS:
        from .rust_dos_shifts import shift_plan
        return shift_plan(session, ins, data, regs, raw)
    implicit = _implicit_plan(session, ins, data, regs, raw, max_string_bytes=max_string_bytes)
    if implicit is not None:
        operands, expected = implicit
        return operands, expected, 0
    target = _near_transfer(ins, data, regs)
    if target is not None:
        return [], target, 0
    from .rust_dos_scalar import scalar_plan
    return scalar_plan(session, ins, regs, raw, data)


def _check_result(expected, after, undefined, memory):
    """Only undefined arithmetic flags may deviate from a predicted endpoint."""
    if undefined:
        flags = (expected["eflags"] & ~undefined) | (after["eflags"] & undefined)
        expected = dict(expected, eflags=flags)
    if after != expected:
        raise UnqualifiedBoundary("Instruction endpoint register or flags readback mismatch")
    for operand, value in memory:
        if value.hex() != operand["after_hex"]:
            raise UnqualifiedBoundary(f"{operand['mnemonic']} memory readback mismatch")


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


def _verify_mov_access(fetch, operands):
    """Cross-check the actual interpreter transfer against the independent plan."""
    if len(operands) != 1:
        raise UnqualifiedBoundary("Expected a single accumulator memory operand")
    operand = operands[0]
    observed = fetch["data"]
    old = bytes.fromhex(operand["before_hex"])
    new = bytes.fromhex(operand["after_hex"])
    numbers = dict(linear=operand["linear"], physical=operand["linear"],
                   width=operand["length"], value=int.from_bytes(new, "little"))
    try:
        prior, current = (bytes.fromhex(observed.get(k)) for k in ("before", "after"))
    except (TypeError, ValueError):
        raise UnqualifiedBoundary("Invalid interpreter memory access bytes") from None
    if (any(type(observed.get(k)) is not int or observed[k] != n for k, n in numbers.items())
            or observed.get("access") != operand["access"]
            or observed.get("changed") is not (new != old)
            or prior != old or current != new):
        raise UnqualifiedBoundary("Interpreter memory access disagrees with the decoded operand")
    operand.update(native_data_access=observed.copy(), native_data_op=fetch["op"])


class RustDOSAccessMixin:
    def _require_native_execution(self):
        if getattr(self, "_access_points", None):
            raise ValueError("Instruction access breakpoints require an isolated bounded run")

    def _access_admit(self, view=None):
        if view is None:
            view = next(iter(self._access_points.values()))["view"]
        if getattr(self, "_hooks", None) or self._native_control_ids():
            raise ValueError("Instruction access requires isolated control without hooks or native points")
        if getattr(self, "_layers", None):
            if view != "layered":
                raise ValueError("Use the layered view for checked access with active layers")
            self._checked_layer_snapshot()
        status = self._raw_status()
        self._check_program(status)
        if (status.get("quiescent") is not True or status.get("paused") is not True
                or getattr(self, "_keyboard_leases", {}) or self._mouse_leases):
            raise ValueError("Instruction access requires a quiescent paused guest with released input")
        return status

    def _access_mapping(self, address, cs, access, length, view):
        query, project = self._address_string(address, cs, length=length)
        verification = {"bytes_verified": False}
        if access == "x":
            if length != 1 or project is None:
                raise ValueError("Checked execution requires one analyzed project instruction")
            if view == "layered":
                query, verification = self._execution_site(address, cs, project)
                verification.pop("generation", None)
            else:
                query, verification = self._verify_instruction(address, cs, project)
        linear = self._runtime_linear(query)
        if linear < 0x500 or linear + length > 0xa0000:
            raise ValueError("Instruction access requires conventional RAM above the BIOS data area")
        return query, project, linear, verification

    def _rep_boundaries(self, requested):
        """Bind count cuts to analyzed, relocated REP instruction bytes."""
        if not isinstance(requested, list) or not 1 <= len(requested) <= _MAX_STEPS:
            raise ValueError("rep_boundaries requires 1..128 address and remaining_cx pairs")
        seen = set()
        sites = {}
        for pair in requested:
            if (not isinstance(pair, dict) or set(pair) != {"address", "remaining_cx"}
                    or not isinstance(pair["address"], str) or type(pair["remaining_cx"]) is not int
                    or not 1 <= pair["remaining_cx"] < 4096):
                raise ValueError("Invalid REP boundary definition")
            address = pair["address"]
            remaining = pair["remaining_cx"]
            if address not in sites:
                _, project, _, verified = self._access_mapping(address, None, "x", 1, "rep-boundary")
                data = bytes.fromhex(verified["runtime_bytes"])
                from .rust_dos_strings import string_form
                indexed = 0x67 in data[:-1] and _native_index_groups(self)
                form = string_form(data, index32=indexed)
                if not form or form[2] is None:
                    raise ValueError("REP boundary requires an analyzed repeated byte, word or dword string instruction")
                sites[address] = project, form[1], indexed
            pc, width, indexed = sites[address]
            if (pc, remaining) in seen or (not indexed and width * (remaining + 1) > 256):
                raise ValueError("Duplicate or out-of-range REP boundary")
            seen.add((pc, remaining))
        return [dict(address=hex(pc), remaining_cx=cx)
                for pc, cx in sorted(seen, key=lambda item: (item[0], -item[1]))]

    @_locked
    def _access_breakpoint(self, address, *, cs, access, length, view, rep_boundaries=None,
                           max_steps=None, max_string_bytes=None):
        if access not in ("r", "w", "rw", "x") or type(length) is not int or not 1 <= length <= 256:
            raise ValueError("Instruction access requires r, w, rw or x and a length of 1..256")
        if view == "native":
            if not self._native_feature("run_data_range_v1"):
                raise ValueError("Native data ranges require negotiated Rust-DOS native extensions")
            if access == "x":
                raise ValueError("Native data ranges accept r, w or rw only")
            if self._access_points and not self._native_feature("run_data_multi_v1"):
                raise ValueError("Use one native r, w or rw range or select the instruction view")
        if any(point["view"] != view for point in self._access_points.values()):
            raise ValueError("Use one instruction access view at a time")
        if len(self._access_points) >= 32:
            raise ValueError("At most 32 instruction access points are supported")
        existing = next(iter(self._access_points.values()), None)
        limits = access_limits(view, max_steps, max_string_bytes, existing=existing)
        self._access_admit(view)
        self._search_paused()
        query, project, linear, verification = self._access_mapping(address, cs, access, length, view)
        identifier = "access:" + uuid.uuid4().hex
        item = dict(breakpoint_id=identifier, address=query, linear=linear, length=length,
                    access=access, view=view, project_address=hex(project) if project is not None else None,
                    hardware_bus_observed=False, **limits, **verification)
        params = dict(address=address, cs=cs, length=length, access=access, view=view)
        if view == "native" or limits["max_steps"] != _MAX_STEPS:
            params["max_steps"] = limits["max_steps"]
        if limits.get("max_string_bytes", _STRING_BYTES) != _STRING_BYTES:
            params["max_string_bytes"] = limits["max_string_bytes"]
        if view == "rep-boundary":
            first = next(iter(self._access_points.values()), {})
            saved = first.get("rep_boundaries")
            plan = self._rep_boundaries(saved if rep_boundaries is None else rep_boundaries)
            if saved is not None and plan != saved:
                raise ValueError("Use one REP boundary plan for all points")
            params["rep_boundaries"] = plan
            item["rep_boundaries"] = plan
        result = dict(item, run=self.run_id, backend=self.backend_name, breakpoints=[item.copy()],
                      stop_semantics="checked operands and native instruction transition")
        if view == "native":
            result.update(stop_semantics="interpreter data access after the instruction handler",
                          same_value_store=True, max_rep_elements=4096, native_restart=False)
        if view == "layered":
            result.update(stop_semantics="checked native steps or paused execute substitutions",
                          native_fetch_overlay=False, layer_generation=getattr(self, "_layer_generation", 0))
        if _ACCESS_VIEWS[view] or view == "rep-boundary":
            native = self._native_feature("run_data_rep_group_v1")
            method = "native interpreter iteration boundary" if native else "checked REP groups with paused CX/IP edits"
            result.update(stop_semantics=method, native_restart=native, timing_reproduced=False)
            if _native_index_groups(self):
                result.update(max_indexed_rep_elements=4096, max_indexed_string_bytes=4096 * 4)
            if _ACCESS_VIEWS[view]:
                result["rep_group_size"] = _ACCESS_VIEWS[view]
        if view == "rep-boundary":
            result.update(stop_semantics="requested remaining CX with " + result["stop_semantics"])
            result = deepcopy(result)
        self._event("breakpoint" if access == "x" else "data-breakpoint", result)
        item["params"] = deepcopy(params)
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

    def _access_boundary(self, view):
        if view != "layered":
            return observe(self)
        boundary = observe(self, layered=True)
        # Every RAM byte beneath the effective instruction must come from
        # the relocated image or the currently selected RAM layers.
        address = int(boundary["project_address"], 16)
        index = address - self.static_base
        ram = bytes.fromhex(boundary["ram_bytes"])
        image = self._expected_image()
        applied = getattr(self, "_ram_applied", {})
        expected = bytes(applied.get(address + n, image[index + n]) for n in range(len(ram)))
        if expected != ram:
            raise UnqualifiedBoundary("Instruction differs from the active RAM layer stack")
        return boundary

    def _match_endpoint(self, status, operands):
        """Coalesce the just-completed access and the next PC into one stop."""
        stop = _match_access(self._access_points, operands)
        # A real-mode far transfer may choose another segment:offset pair
        # for the same mapped instruction. Keep its actual CS:IP in evidence.
        pc = self._runtime_linear(status["cs_ip"])
        hits = {key: item for key, item in self._access_points.items()
                if item["access"] == "x" and item["linear"] == pc}
        if not hits:
            return stop
        endpoint = self._access_boundary(next(iter(hits.values()))["view"])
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

        When available use the native restart point. Otherwise run the
        actual guest instruction with a bounded CX. Return to its
        original IP with the unconsumed count only after a checked native
        step. Neither register write is a native interrupt or a guest fetch.
        """
        regs = before["registers"]
        pc = regs["cs"] * 16 + regs["eip"]
        code = bytes.fromhex(before["execution_bytes"])
        length = len(code)
        for op in operands:
            if ("w" in op["access"] and op["linear"] < pc + length
                    and pc < op["linear"] + op["length"]):
                raise UnqualifiedBoundary("REP restart would overwrite its own instruction")
        indexed = 0x67 in code[:-1]
        # Never reinterpret an indexed instruction as a CX/IP edit.
        if indexed and (not _native_index_groups(self) or not 0 < limit < regs["ecx"] <= 4096):
            raise UnqualifiedBoundary("Indexed restart needs negotiated native REP and bounded ECX")
        if indexed or (self._native_feature("run_data_rep_group_v1") and (regs["ecx"] & 0xffff) <= 4096):
            from .rust_dos_native_rep import native_group
            return native_group(self, before, operands, deadline, limit)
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
            if (after["ecx"] != regs["ecx"] & 0xffff0000 or after["eip"] != regs["eip"] + length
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
                       register_edits=["cx", "cx/ip"], native_restart=False, timing_reproduced=False,
                       fetched_state_seq=start["state_seq"], step_stop_seq=step["stop_seq"],
                       restart_state_seq=final["state_seq"])
        for op in visited:
            op.update(stop_unit="rep_group", requested_count=receipt["original_cx"],
                      rep_restart=receipt)
        return status, visited

    def _access_transition(self, before, deadline, *, rep_limit=None, max_string_bytes=_STRING_BYTES,
                           view=None):
        from .rust_dos_segments import _check_cache

        regs = before["registers"]
        data = bytes.fromhex(before["execution_bytes"])
        ins = ix.Decoder(16, data, ip=regs["eip"]).decode()
        raw = self.probe.registers()
        if (raw.get("state_seq") != before["state_seq"] or _registers(raw) != regs
                or regs["eip"] + ins.len > 0xffff):
            raise UnqualifiedBoundary("Instruction access lost its paused boundary or would wrap IP")
        indexed = ins.is_string_instruction and 0x67 in data[:-1]
        if indexed:
            from .rust_dos_strings import string_plan
            group = (view in ("rep-element", "dosbox-rep", "rep-boundary")
                     and rep_limit is not None and _native_index_groups(self))
            if not group and (view != "instruction" or rep_limit is not None):
                raise UnqualifiedBoundary("Indexed strings require the ordinary instruction view")
            if raw.get("stop_seq") != before["stop_seq"]:
                raise UnqualifiedBoundary("Indexed string lost its paused boundary")
            _check_cache(raw, "cs", regs["cs"])
            operands, expected = string_plan(self, ins, data, regs, raw, index32=True, native_group=group,
                                             max_string_bytes=4096 * 4 if group else max_string_bytes)
            undefined = 0
        else:
            operands, expected, undefined = _instruction_plan(self, ins, data, regs, raw,
                                                              max_string_bytes=max_string_bytes)
        if ins.flow_control != ix.FlowControl.NEXT:
            linear = expected["cs"] * 16 + expected["eip"]
            if not self.runtime_base <= linear < self.runtime_base + self.module_size:
                raise UnqualifiedBoundary("Instruction access branch would leave the mapped DOS image")
        snapshots = []
        for operand in operands:
            location = {"space": "linear", "offset": operand["linear"]}
            old = bytes.fromhex(self.memory(location, length=operand["length"])["hex"])
            if old.hex() != operand["before_hex"]:
                raise UnqualifiedBoundary("Instruction operand changed before dispatch")
            snapshots.append((operand, location, old))
        if isinstance(rep_limit, list) and operands and operands[0].get("repeat_count"):
            # Only cut between two visits the original instruction would make.
            # REPE/REPNE may finish with CX still positive.
            count = regs["ecx"] if indexed else regs["ecx"] & 0xffff
            final = count - operands[0]["repeat_count"]
            for boundary in rep_limit:
                remaining_cx = boundary["remaining_cx"]
                if boundary["address"] == before["project_address"] and final < remaining_cx < count:
                    status, visited = self._rep_group(before, operands, deadline, count - remaining_cx)
                    visited[0]["rep_restart"]["requested_boundary"] = boundary.copy()
                    return status, visited
        elif type(rep_limit) is int and operands and operands[0].get("repeat_count", 0) > rep_limit:
            # DOSBox-X finishes the fifth byte of STOSB in the same group.
            if not (rep_limit == 4 and ins.mnemonic == ix.Mnemonic.STOSB and operands[0]["repeat_count"] == 5):
                return self._rep_group(before, operands, deadline, rep_limit)
        remaining = int((deadline - time.monotonic()) * 1000)
        if remaining <= 0:
            raise TimeoutError("Instruction access deadline expired before step")
        fetch = None
        feature = getattr(self, "_native_feature", None)
        if (len(data) == 3 and 0xa0 <= data[0] <= 0xa3 and before["execution_bytes"] == before["ram_bytes"]
                and callable(feature) and feature("step_data_moffs_v1")):
            from .rust_dos_native_fetch import guarded_step, isolated
            initial = self._raw_status()
            if isolated(self, before, initial):
                step, actual, fetch = guarded_step(self, before, initial, timeout=remaining / 1000, observe_data=True)
        if fetch is None:
            step = advance(self, before, timeout_ms=remaining)
            if step.get("reason") != "step":
                raise UnqualifiedBoundary("Instruction access interrupted by another native stop")
            actual = self.probe.registers()
        try:
            if fetch is not None:
                _verify_mov_access(fetch, operands)
                step = dict(step, registers=step["stop"]["registers"])
            return self._check_access_endpoint(before, step, actual, ins, operands, snapshots,
                                               indexed, expected, undefined, fetch)
        except BaseException as error:
            if fetch is not None:
                self._close_after_error(error)
            raise

    def _check_access_endpoint(self, before, step, actual, ins, operands, snapshots,
                               indexed, expected, undefined, fetch):
        from .rust_dos_segments import check_loaded_segments, _check_cache

        regs = before["registers"]
        after = _registers(step["registers"])
        if (_registers(actual) != after or actual["system"].get("mode") != before["cpu_mode"]
                or actual["system"].get("code32") is not False
                or _native_hex(actual, "cr0", 8) & 0x80000000):
            raise UnqualifiedBoundary("Instruction access did not reach the expected unpaged endpoint")
        if ins.code in _FAR_WORD:
            _check_cache(actual, "cs", after["cs"])
        else:
            _segment(actual, "cs", after["cs"])
        check_loaded_segments(ins, regs, after, actual)
        memory = []
        for operand, location, old in snapshots:
            segment = operand["segment"]
            if segment == "ss":
                from .rust_dos_stack import check_stack_segment
                check_stack_segment(actual, regs["ss"])
            elif indexed or segment in ("fs", "gs"):
                _check_cache(actual, segment, after[segment])
            else:
                # LDS may change its own source segment. Verify the new
                # cache, and read the original linear address below.
                _segment(actual, segment, after[segment])
            new = bytes.fromhex(self.memory(location, length=operand["length"])["hex"])
            memory.append((operand, new))
            mnemonic = operand["mnemonic"]
            operand.update(changed=old != new, instruction=before["address"], native_fetch=True,
                           eflags_before=regs["eflags"], eflags_after=after["eflags"],
                           undefined_eflags_mask=undefined, project_instruction=before["project_address"],
                           execution_bytes=before["execution_bytes"], hardware_bus_observed=False,
                           evidence=f"checked {mnemonic} fetch, operand and endpoint readback")
            if fetch is not None:
                operand["evidence"] = "interpreter MOV transfer with checked fetch, operand and endpoint readback"
        _check_result(expected, after, undefined, memory)
        status = self._raw_status()
        if fetch is not None:
            from .rust_dos_native_fetch import _idle, _same

            # The operand read follows the verified step_data reply. It
            # must still belong to that same operation and typed stop.
            if not _idle(status) or any(not _same(status.get(k), step.get(k)) for k in (
                    "instance", "program", "current_psp", "cpu_mode", "state_seq", "stop_seq",
                    "icount", "cs_ip", "stop")):
                raise UnqualifiedBoundary("Native data stop changed during operand readback")
        if indexed:
            from .rust_dos_image import paragraph_stop
            if not paragraph_stop(actual, status, before["cpu_mode"]):
                raise UnqualifiedBoundary("Indexed string lost its DOS paragraph mapping")
        if (status.get("paused") is not True or status.get("program") != before["program"]
                or status.get("icount") != before["icount"] + 1
                or any(status.get(k) != step.get(k) or actual.get(k) != step.get(k)
                       for k in ("state_seq", "stop_seq"))):
            raise UnqualifiedBoundary("Instruction access endpoint changed during readback")
        return status, [op for op in operands if op["access"] != "none"]

    @_locked
    def _run_access(self, *, guest_ms, timeout_ms, fast_forward, requested=None):
        started = time.monotonic()
        deadline = request_deadline(self, timeout_ms)
        if self.probe._request_deadline is not None:
            deadline = min(deadline, self.probe._request_deadline)
        with self.probe.request_budget(deadline):
            status = self._access_admit()
            start = self._guest_ns(status)
            first = next(iter(self._access_points.values()))
            view = first["view"]
            if view == "native":
                from .rust_dos_native_range import run_range
                return run_range(self, status, first, deadline=deadline, started=started, requested=requested,
                                 guest_ms=guest_ms, fast_forward=fast_forward)
            grouping = first["rep_boundaries"] if view == "rep-boundary" else _ACCESS_VIEWS[view]
            restarts = []
            substitutions = []
            stop = None
            outcome = "instruction_budget"
            maximum = first["max_steps"]
            limit = maximum if requested is None else min(requested, maximum)
            count = batches = batched_steps = 0
            while count < limit:
                before = self._access_boundary(view)
                if (before["state_seq"] != status["state_seq"] or before["stop_seq"] != status["stop_seq"]
                        or status.get("breakpoints") != 0 or status.get("watchpoints") != 0):
                    raise UnqualifiedBoundary("Instruction access lost isolated execution")
                substitute = view == "layered" and before["execution_bytes"] != before["ram_bytes"]
                block = None
                if (view == "instruction" and maximum > _MAX_STEPS and guest_ms is None
                        and limit - count > 1):
                    from .rust_dos_blocks import try_register_block
                    block = try_register_block(self, before, limit - count, deadline)
                if block:
                    status, size = block
                    count += size
                    batches += 1
                    batched_steps += size
                    operands = []
                elif substitute:
                    status, receipt = self._apply_substitution(before, deadline=deadline)
                    substitutions.append(receipt)
                    operands = receipt["data_accesses"]
                    count += 1
                else:
                    status, operands = self._access_transition(before, deadline, view=view, rep_limit=grouping,
                                                               max_string_bytes=first["max_string_bytes"])
                    count += 1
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
                      guest_elapsed_ms=elapsed / 1_000_000, steps=count, max_steps=maximum,
                      native_batches=batches, batched_steps=batched_steps, max_string_bytes=first["max_string_bytes"],
                      host_elapsed_ms=round((time.monotonic() - started) * 1000, 3),
                      fast_forward_requested=fast_forward, fast_forward_effective=False,
                      status=status, hook_hits=[], stop_reason=stop,
                      access_view=view, rep_restarts=restarts)
        if grouping is not None:
            result["timing_reproduced"] = False
            if _native_index_groups(self):
                result.update(max_indexed_rep_elements=4096, max_indexed_string_bytes=4096 * 4)
        if view == "rep-boundary":
            result.update(rep_boundaries=deepcopy(grouping),
                          native_restart=bool(restarts) and all(r["native_restart"] for r in restarts))
        if view == "layered":
            fetched = sum(bool(s.get("native_fetch")) for s in substitutions)
            result.update(substitutions=substitutions, native_steps=count - len(substitutions) + fetched,
                          native_fetch_steps=fetched,
                          last_transition=("native_fetch" if substitute and substitutions[-1].get("native_fetch")
                                           else "paused_substitution" if substitute else "native_step"),
                          native_fetch_overlay=bool(fetched), layer_generation=getattr(self, "_layer_generation", 0))
        if stop:
            result["breakpoint_id"] = stop["breakpoint_id"]
        if requested is not None:
            result.update(completed=count == requested, reason=outcome, requested_steps=requested)
        self._execution_event("step" if requested is not None else "run", result)
        return result
