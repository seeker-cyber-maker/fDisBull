"""Mapped 16-bit DOS LOOP fallthrough. No guest instruction count is inferred."""

MODEL = 'real16-dos-loop-over-v1'
OWNER = 'loop-step-over'
PREFIX = 'machine-loop-over-'


def plan(code, ip, flags, cx):
    if (len(code) != 2 or code[0] != 0xe2 or any(
            type(x) is not int or not 0 <= x <= 0xffff for x in (ip, flags, cx))
            or flags & 0x100 or ip + 2 > 0xffff):
        raise ValueError('LOOP requires a plain E2 rel8 with clear TF and unwrapped IP')
    target = ip + 2 + int.from_bytes(code[1:], 'little', signed=True)
    if not 0 <= target < ip:
        raise ValueError('LOOP requires a nonempty backward body without wrap')
    return dict(body_ip=target, cx=cx, flags=flags)


def body_sites(data, start, ip):
    """Decode the entire back edge, excluding the LOOP instruction itself."""
    from iced_x86 import Decoder, FlowControl, InstructionInfoFactory, Mnemonic, OpAccess, OpKind, Register
    if not 1 <= len(data) <= 126 or start + len(data) != ip:
        raise ValueError('LOOP body does not end at its branch')
    info = InstructionInfoFactory()
    writes = (OpAccess.WRITE, OpAccess.COND_WRITE, OpAccess.READ_WRITE, OpAccess.READ_COND_WRITE)
    stack_changed = False
    used, sites, callee = 0, [], None
    for ins in Decoder(16, data, ip=start):
        raw = data[used:used+ins.len]
        if (ins.is_invalid or ins.is_privileged or ins.has_rep_prefix or ins.has_repne_prefix
                or ins.has_lock_prefix or ins.mnemonic in (Mnemonic.HLT, Mnemonic.POPF, Mnemonic.POPFD,
                                                          Mnemonic.LSS)
                or ins.op0_register == Register.SS and ins.mnemonic in (Mnemonic.MOV, Mnemonic.POP)):
            raise ValueError('Unsupported instruction in the mapped LOOP body')
        if ins.flow_control == FlowControl.CALL:
            if (callee is not None or ins.len != 3 or raw[0] != 0xe8 or ins.op0_kind != OpKind.NEAR_BRANCH16):
                raise ValueError('LOOP admits at most one direct near CALL in the body')
            callee = start + used + 3 + int.from_bytes(raw[1:], 'little', signed=True)
            if not 0 <= callee <= 0xffff or start <= callee <= ip + 2:
                raise ValueError('LOOP callee wraps or overlaps the loop')
        elif ins.flow_control != FlowControl.NEXT:
            raise ValueError('LOOP body requires consecutive instructions or one direct near CALL')
        elif any(reg.register in (Register.SP, Register.ESP, Register.RSP, Register.SS)
                 and reg.access in writes for reg in info.info(ins).used_registers()):
            stack_changed = True
        sites.append((start + used, raw))
        used += ins.len
    if used != len(data):
        raise ValueError('Incomplete LOOP body')
    if callee is not None and stack_changed:
        raise ValueError('LOOP with a near CALL requires a stable stack throughout the body')
    return sites, callee


def validate_layout(entry):
    """Check offsets, code overlap and the CALL slot on both publication paths."""
    code = (entry['body'], entry['instruction'], entry['fallthrough'], entry['callee'])
    spans = [(site['address'], site['address'] + len(bytes.fromhex(site['bytes'])))
             for site in code if site is not None]
    if entry['callee'] is not None:
        cpu = entry['cpu']
        sp = cpu['ss']['base'] + cpu['sp']
        allocation = entry['source']['allocation']
        if not allocation['start'] <= sp - 2 < sp <= allocation['end']:
            raise ValueError('LOOP CALL stack word is outside the process allocation')
        spans.append((sp - 2, sp))
    spans.sort()
    if any(first[1] > second[0] for first, second in zip(spans, spans[1:])):
        raise ValueError('LOOP overlaps decoded code or the stack word')


def at_exit(loop, flags, cx):
    # When the first LOOP falls through there was no intervening body.
    return (type(cx) is int and cx == 0 and type(flags) is int and 0 <= flags <= 0xffff
            and not flags & 0x100 and (loop['cx'] != 1 or flags == loop['flags']))


def verified(result, response):
    """Corroborate the private stop, branch, mapped sites and projected CPU."""
    from .qemu_step_transfer import _site
    try:
        before, after, control = result['before'], result['after'], result['control']
        cpu, loop, ins = before['cpu'], before['loop'], before['instruction']
        base, ip = cpu['cs']['base'], cpu['ip']
        body, following = before['body'], before['fallthrough']
        expected = plan(bytes.fromhex(ins['bytes']), ip, loop['flags'], loop['cx'])
        if (result['kind'] != 'loop' or result['model'] != MODEL or before['kind'] != 'loop'
                or not before['source'] or expected != loop or type(loop['body_ip']) is not int
                or cpu['linear'] != base + ip or ins['size'] != 2 or not _site(ins, base, ip)
                or body['ip'] != loop['body_ip'] or body['address'] != base + loop['body_ip']
                or not _site(following, base, ip + 2)):
            return False
        _, callee = body_sites(bytes.fromhex(body['bytes']), loop['body_ip'], ip)
        if (callee is None) != (before['callee'] is None):
            return False
        if callee is not None and not _site(before['callee'], base, callee):
            return False
        validate_layout(before)
        linear = base + ip + 2
        bank = response['registers']
        return (control['owner'] == OWNER and control['address'] == hex(linear)
                and control['token'] == result['owner']['token']
                and control['breakpoint_id'] == PREFIX + control['token']
                and control['disposition'] == 'native-removed'
                and response['register_projection'] == 'real16'
                and response['stop_reason'] == dict(kind='breakpoint', address=dict(space='linear', offset=hex(linear)))
                and at_exit(loop, after['flags'], after['cx'])
                and after == dict(cpu, ip=ip+2, linear=linear, flags=after['flags'], cx=0)
                and all(type(after[k]) is int for k in ('ip', 'sp', 'linear'))
                and int(bank['instruction_pointer'], 16) == ip + 2
                and int(bank['segments']['cs'], 16) == cpu['cs']['selector']
                and int(bank['segments']['ss'], 16) == cpu['ss']['selector']
                and int(bank['general']['esp'], 16) == cpu['sp']
                and int(bank['general']['ecx'], 16) & 0xffff == 0
                and int(bank['flags'], 16) & 0xffff == after['flags'])
    except (KeyError, TypeError, ValueError, AttributeError):
        return False
