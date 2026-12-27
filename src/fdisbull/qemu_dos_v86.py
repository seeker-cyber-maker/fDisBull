"""Selected QEMM and JemmEx DOS EXEC boundaries and read-only stopped observations."""
import re

from .debug_errors import DebuggerError
from .dos_memory import translate_386_page
from .jemmex_runtime import PROFILE as JEMMEX
from .qemm_runtime import PROFILE


def _hex(value, bits=32):
    if (type(value) is not str or not re.fullmatch(r'0x[0-9a-fA-F]{1,16}', value)
            or int(value, 16) >= 1 << bits):
        raise DebuggerError('Invalid paged DOS register value')
    return int(value, 16)


def exec_context(profile, registers, segment, offset):
    """Validate one stopped DOS boundary and retain only its translation controls.

    A page directory identifies a translation context at this observation.
    The helper nonce, child allocation and loader bytes are checked separately.
    """
    if not isinstance(registers, dict):
        raise DebuggerError('Missing DOS process register observation')
    if registers.get('cpu_mode') == 'real':
        if isinstance(profile, dict) and profile.get('profile') == JEMMEX:
            raise DebuggerError('The selected JemmEx profile requires a V86 DOS process')
        return None
    if registers.get('cpu_mode') != 'v86':
        raise DebuggerError('DOS process binding requires real mode or a selected V86 DOS guest')
    return _stopped_context(profile, registers, segment, offset)


def _stopped_context(profile, registers, segment, offset):
    mode = registers.get('cpu_mode')
    v86 = mode == 'v86'
    bits = 16 if v86 else 32
    if (mode not in ('v86', 'protected') or not isinstance(profile, dict)
            or not isinstance(profile.get('memory_manager'), dict)
            or (profile.get('profile'), profile['memory_manager'].get('configured')) not in (
                (PROFILE, 'qemm'), (JEMMEX, 'jemmex'))
            or type(profile.get('profile_sha256')) is not str
            or not re.fullmatch('[0-9a-f]{64}', profile['profile_sha256'])):
        raise DebuggerError('Stopped DOS observation requires a selected paged QEMM or JemmEx guest')
    try:
        state = registers['address_state']
        bank = registers['registers']
        control = state['control']
        cr0, cr3, cr4, efer = (_hex(control[k]) for k in ('CR0', 'CR3', 'CR4', 'EFER'))
        flags = _hex(state['flags'])
        if (type(segment) is not int or not 0 <= segment <= 0xffff
                or type(offset) is not int or not 0 <= offset < 1 << bits
                or registers['context'] != 'machine' or registers['architecture'] not in ('i386', 'i386:x86-64')
                or state['cpu_mode'] != mode or state['paging'] is not True
                or state['paging_mode'] != 'legacy-32' or state['a20'] is not True
                or state['segment_semantics'] != ('v86-segment' if v86 else 'selector')
                or any(type(state[k]) is not int or state[k] != bits for k in ('code_bits', 'stack_bits'))
                or type(state['machine_vcpus']) is not int or state['machine_vcpus'] != 1
                or state['register_context_match'] is not True
                or cr0 & 0x80000001 != 0x80000001 or cr4 & 0x20 or efer & 0x400
                or bool(flags & 0x20000) != v86
                or {_hex(bank[k]) for k in ('eflags', 'rflags') if k in bank} != {flags}
                or {_hex(bank[k]) for k in ('eip', 'rip') if k in bank} != {offset}
                or _hex(registers['instruction_pointer'], bits) != offset
                or _hex(registers['linear_pc']) != (segment * 16 if v86 else 0) + offset
                or _hex(bank['cs'], 16) != segment):
            raise DebuggerError('Inconsistent stopped paged DOS CPU context')
        for name in ('cr0', 'cr3', 'cr4', 'efer'):
            if name in bank and _hex(bank[name]) != _hex(control[name.upper()]):
                raise DebuggerError('Inconsistent paged DOS control ' + name)
        for name in ('cs', 'ss', 'ds', 'es', 'fs', 'gs'):
            cache = state['segments'][name]
            selector = _hex(bank[name], 16)
            if _hex(cache['selector'], 16) != selector:
                raise DebuggerError('Inconsistent paged DOS segment selector ' + name)
            if v86:
                if _hex(cache['base']) != selector << 4 or _hex(cache['limit']) != 65535:
                    raise DebuggerError('Inconsistent paged DOS V86 segment ' + name)
            elif name in ('cs', 'ss'):
                # A clock stop can land in the flat 32-bit manager while
                # DOS waits for a key. No selector-based read is inferred.
                attrs = _hex(cache['attributes'])
                access = 0x9a if name == 'cs' else 0x92
                if (not selector or selector & 3 or _hex(cache['base']) != 0
                        or _hex(cache['limit']) != 0xffffffff
                        or attrs & 0xe00000 != 0xc00000 or (attrs >> 8) & 0xfe != access):
                    raise DebuggerError('Expected a stopped flat protected-mode context')
        return dict(cpu_mode=mode, paging_mode='legacy-32', cr0=hex(cr0), cr3=hex(cr3), cr4=hex(cr4),
                    profile_sha256=profile['profile_sha256'])
    except (KeyError, TypeError) as cause:
        raise DebuggerError('Incomplete paged DOS CPU context') from cause


def selected_context(session, native):
    """Check one stopped observation against the launch, without inferring source ownership."""
    process = getattr(session, '_process', None)
    if not isinstance(process, dict) or 'v86_context' not in process:
        return None
    try:
        segment = _hex(native['registers']['cs'], 16)
        offset = _hex(native['instruction_pointer'])
    except (KeyError, TypeError) as cause:
        raise DebuggerError('Incomplete paged DOS stopped observation') from cause
    observed = _stopped_context(getattr(session, 'guest_profile', None), native, segment, offset)
    launch = process['v86_context']
    if (not isinstance(launch, dict) or launch.get('cpu_mode') != 'v86'
            or any(launch.get(k) != value for k, value in observed.items() if k != 'cpu_mode')):
        raise DebuggerError('Selected DOS V86 address context changed')
    return observed


def page_witness(state, address, length, read_ram):
    """Read ordinary RAM via the observed 4 KiB page tables while paused."""
    pages = []
    data = bytearray()
    cursor = address
    while cursor < address + length:
        result = translate_386_page(cursor, state, read_ram)
        if result['status'] != 'mapped' or result['page_size'] != 4096:
            raise DebuggerError('Paged DOS memory.read requires present 4 KiB pages')
        count = min(address + length - cursor, 4096 - (cursor & 4095))
        physical = int(result['physical_address'], 16)
        part = read_ram(physical, count)
        if len(part) != count:
            raise DebuggerError('Incomplete paged DOS physical RAM read')
        pages.append(dict(linear=hex(cursor), physical=hex(physical), length=count,
                          entries=result['entries']))
        data.extend(part)
        cursor += count
    return pages, bytes(data)
