"""Predict a single, unprefixed near transfer from an already stopped 16-bit CPU.

The stopped DOS adapter separately verifies the original code and owner. These
helpers perform no I/O and can check an RPC receipt without executing again.
"""
MODEL = 'real16-dos-near-transfer-v1'


def _condition(opcode, flags):
    carry, parity, zero, sign, overflow = (bool(flags & bit) for bit in (1, 4, 0x40, 0x80, 0x800))
    less = sign != overflow
    # Even opcodes O/B/Z/BE/S/P/L/LE, then their odd inverses.
    conditions = (overflow, carry, zero, carry or zero, sign, parity, less, zero or less)
    return conditions[(opcode & 15) >> 1] != bool(opcode & 1)


def predict(code, ip, sp, flags, cx, popped=None):
    """Reject wrap and ambiguous targets, including an unchanged PC."""
    if (any(type(v) is not int or not 0 <= v <= 0xffff for v in (ip, sp, flags, cx))
            or flags & 0x100 or not 2 <= sp <= 0xfffe or ip + len(code) > 0xffff):
        raise ValueError('Near transfer requires clear TF and unwrapped 16-bit offsets')
    end, next_sp = ip + len(code), sp
    if code == b'\xc3':
        if type(popped) is not int or sp > 0xfffc:
            raise ValueError('Near RET requires a nonwrapping return word')
        kind, target, taken, next_sp = 'ret', popped, True, sp + 2
    else:
        if len(code) == 2 and (0x70 <= code[0] <= 0x7f or code[0] in (0xeb, 0xe3)):
            opcode, displacement = code[0], code[1:]
        elif len(code) == 3 and code[0] == 0xe9:
            opcode, displacement = code[0], code[1:]
        elif len(code) == 4 and code[0] == 0x0f and 0x80 <= code[1] <= 0x8f:
            opcode, displacement = code[1], code[2:]
        else:
            raise ValueError('Expected an unprefixed direct Jcc, JCXZ, JMP or near RET')
        target = end + int.from_bytes(displacement, 'little', signed=True)
        if opcode in (0xeb, 0xe9):
            kind, taken = 'jmp', True
        elif opcode == 0xe3:
            kind, taken = 'jcxz', cx == 0
        else:
            kind, taken = 'jcc', _condition(opcode, flags)
        if kind != 'jmp' and target == end:
            raise ValueError('Conditional transfer needs distinct successors')
    if not 0 <= target <= 0xffff or ip <= target < end:
        raise ValueError('Near transfer has a wrapping or ambiguous target')
    return dict(operation=kind, flags=flags, cx=cx, target_ip=target,
                expected_taken=taken, expected_ip=target if taken else end, expected_sp=next_sp)


def expected_cpu(cpu, plan):
    return dict(cpu, ip=plan['expected_ip'], linear=cpu['cs']['base'] + plan['expected_ip'],
                sp=plan['expected_sp'], flags=plan['flags'], cx=plan['cx'])


def _site(record, base, ip):
    from iced_x86 import Decoder
    if (type(record) is not dict or type(record.get('ip')) is not int or record['ip'] != ip
            or type(record.get('address')) is not int or record['address'] != base + ip):
        return False
    data = bytes.fromhex(record['bytes'])
    if not 1 <= len(data) <= min(15, 0x10000 - ip):
        return False
    ins = Decoder(16, data, ip=ip).decode()
    return not ins.is_invalid and ins.len == len(data)


def verified(result, response):
    """Corroborate the plan against the original return slot and the projected stop."""
    if (result.get('kind') != 'transfer' or result.get('model') != MODEL or 'control' not in result
            or result['control'] is not None
            or response.get('register_projection') != 'real16'):
        return False
    try:
        before = result['before']
        cpu, plan = before['cpu'], before['transfer']
        ins = before['instruction']
        code = bytes.fromhex(ins['bytes'])
        if (before['kind'] != 'transfer' or not before['source'] or ins['size'] != len(code)
                or ins['ip'] != cpu['ip'] or ins['address'] != cpu['linear']):
            return False
        popped = None
        if code == b'\xc3':
            slot = before['return_slot']
            word = bytes.fromhex(slot['before_hex'])
            if len(word) != 2 or slot['address'] != cpu['ss']['base'] + cpu['sp']:
                return False
            popped = int.from_bytes(word, 'little')
        expected = predict(code, cpu['ip'], cpu['sp'], plan['flags'], plan['cx'], popped)
        base = cpu['cs']['base']
        if not _site(before['target'], base, expected['target_ip']):
            return False
        if expected['operation'] in ('jcc', 'jcxz'):
            if not _site(before['fallthrough'], base, cpu['ip'] + len(code)):
                return False
        elif before['fallthrough'] is not None:
            return False
        predicted = expected_cpu(cpu, expected)
        if response['stop_reason'].get('address') != dict(space='linear', offset=hex(predicted['linear'])):
            return False
        observed = result['after']
        bank = response['registers']
        return (expected == plan and predicted == observed
                and all(type(plan[k]) is type(v) for k, v in expected.items())
                and all(type(observed[k]) is int for k in ('ip', 'linear', 'sp', 'flags', 'cx'))
                and int(bank['instruction_pointer'], 16) == predicted['ip']
                and int(bank['segments']['cs'], 16) == cpu['cs']['selector']
                and int(bank['segments']['ss'], 16) == cpu['ss']['selector']
                and int(bank['general']['esp'], 16) == predicted['sp']
                and int(bank['general']['ecx'], 16) & 0xffff == predicted['cx']
                and int(bank['flags'], 16) & 0xffff == predicted['flags'])
    except (KeyError, ValueError, TypeError, AttributeError):
        return False
