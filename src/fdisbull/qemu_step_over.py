"""Bounded real-mode CALL, LOOP, near transfer and DOS interrupt stops.

The supported CALL is an unprefixed E8 rel16 in ordinary conventional RAM.
An owned fallthrough stop with the original CS, SS and SP is evidence of a
returned call, not proof that an arbitrary instruction retired. The actual
native breakpoint/hook/watchpoint/exit result is never renamed to "step".
"""
from copy import deepcopy
import re
import time
import uuid

from .debug_errors import DebuggerError
from .qemu_step_transfer import MODEL as TRANSFER_MODEL
from . import qemu_step_loop


FORMAT = 'fdisbull-machine-step-over-1'
MODEL = 'real16-direct-near-call-v1'
VIDEO_MODEL = 'real16-dos-video-int10-v1'
MOUSE_MODEL = 'real16-dos-int33-position-v1'
KEYBOARD_MODEL = 'real16-dos-int16-status-v1'
KEYBOARD_READ_MODEL = 'real16-dos-int16-read-v1'
CLOCK_MODEL = 'real16-dos-int1a-ticks-v1'
INTERRUPT_MODELS = {
    0x10: (VIDEO_MODEL, 'video-step-over'),
    0x16: (KEYBOARD_MODEL, 'keyboard-step-over'),
    0x1a: (CLOCK_MODEL, 'clock-step-over'),
    0x33: (MOUSE_MODEL, 'mouse-step-over'),
}
_KEYBOARD_VECTOR = bytes.fromhex('2ee800f0')  # F000:E82E in the observed PC BIOS.
_CLOCK_VECTOR = bytes.fromhex('6efe00f0')  # F000:FE6E in the observed PC BIOS.
_CF = 0x01
_ZF = 0x40
_OWNER = 'call-step-over'
_RAM_START, _RAM_END = 0x500, 0xa0000


class _AdmissionRefusal(ValueError):
    """A fully observed unsupported profile; no control has been installed."""


def validate_step_mode(mode, count):
    if type(mode) is not str or mode not in ('into', 'over'):
        raise ValueError('Machine step mode must be into or over')
    if mode == 'over' and (type(count) is not int or count != 1):
        raise ValueError('Machine step mode over requires count=1')


def require_no_step_over(vm, operation):
    if getattr(vm, '_active_step_over', None) is not None:
        raise ValueError('Resolve step-over before ' + operation)


def step_over_vm(session):
    """Keep nested cleanup on the captured owner, even after a bad callback."""
    context = getattr(session, '_step_over_context', None)
    return context['vm'] if context is not None else session.vm


def guard_step_over_owner(session, *, check_deadline=True, allow_exited=False):
    context = getattr(session, '_step_over_context', None)
    if context is not None:
        _owner_current(session, context, check_deadline=check_deadline,
                       allow_exited=allow_exited,
                       allow_process_exit=allow_exited or context.get('guest_exit', False))


def step_over_stopped(session):
    """Observe/connect only the captured stopped owner during nested calls."""
    context = session._step_over_context
    _owner_current(session, context)
    status = context['qmp'].call('query-status')
    _owner_current(session, context)
    if not isinstance(status, dict) or type(status.get('running')) is not bool:
        raise DebuggerError('Machine step-over lacks an actual native running-state receipt')
    if status['running']:
        raise _AdmissionRefusal('Pause the original machine before step-over')
    context['vm'].machine_stopped = True
    if context['remote'] is None:
        remote = context['vm'].debugger()
        # Only this explicitly captured owner may create the first channel.
        context['remote'] = remote
        if remote is None:
            raise DebuggerError('Machine step-over did not establish its native debugger')
        _owner_current(session, context)
    return context['remote']


def admit_step_over(session):
    """Passive conflicts also run before the operation lock or source guard."""
    from .qemu_steps import admit_step_sequence_input
    from .qemu_video_control import require_no_video_frame_fence
    vm = session.vm
    require_no_step_over(vm, 'another step-over')
    require_no_video_frame_fence(vm, 'Machine step-over')
    admit_step_sequence_input(session)
    if getattr(vm, '_active_frame_fence', None) is not None:
        raise ValueError('Resolve the renderer-frame fence before step-over')
    if getattr(vm, '_active_clock_budget', None) is not None:
        raise ValueError('Resolve the clock budget before step-over')
    sync = getattr(vm, '_clock_sync', None)
    if sync is not None and sync.get('state') != 'stopped':
        raise ValueError('Stop host clock synchronization before step-over')
    if any(getattr(session, name, None) for name in ('_layer_active', '_layer_exec',
            '_layer_ram_applied', '_dos_task_binding', '_dos_task_monitor',
            '_dos_task_views', '_dos_scheduler', '_le_source')):
        raise ValueError('Machine step-over requires ordinary RAM without active layers or task/source views')
    project = getattr(session, 'project', None)
    if project is not None and project.db.in_transaction:
        raise ValueError('Machine step-over requires a project outside a caller-owned transaction')


def _remaining(vm):
    bound = getattr(vm, 'operation_deadline', None)
    amount = int((bound - time.monotonic()) * 1000) if bound is not None else 0
    if amount < 1:
        raise TimeoutError('Machine step-over host deadline expired')
    return amount


def _number(value, name):
    try:
        result = int(value, 0) if type(value) is str else value
    except ValueError:
        result = None
    if type(result) is not int or result < 0:
        raise _AdmissionRefusal('Machine step-over lacks observed ' + name)
    return result


def _span(address, length):
    if not _RAM_START <= address < address + length <= _RAM_END:
        raise _AdmissionRefusal('Machine step-over requires unwrapped ordinary conventional RAM')


def _read(session, context, address, length, *, ordinary=True):
    if ordinary:
        _span(address, length)
    elif not 0 <= address < address + length <= 0x100000:
        raise _AdmissionRefusal('DOS ownership read exceeds the unpaged first MiB')
    _owner_current(session, context)
    try:
        data = context['remote'].memory(address, length, space='physical')
    except ValueError as error:
        raise DebuggerError('Step-over memory transport failed') from error
    _owner_current(session, context)
    if type(data) is not bytes or len(data) != length:
        raise DebuggerError('Incomplete stopped step-over memory observation')
    return data


def _registers(session, context):
    from .qemu_machine import _machine_registers
    step_over_stopped(session)
    result = _machine_registers(context['vm'], context['remote'], qmp=context['qmp'])
    _owner_current(session, context)
    return result


def _cpu(registers):
    state = registers.get('address_state', {})
    if (registers.get('cpu_mode') != 'real' or state.get('cpu_mode') != 'real'
            or state.get('code_bits') != 16 or state.get('stack_bits') != 16
            or state.get('paging') is not False
            or state.get('register_context_match') is not True
            or state.get('machine_vcpus') != 1):
        raise _AdmissionRefusal('Machine step-over requires one observed unpaged real-mode 16-bit code/stack context')
    values, segments = registers.get('registers', {}), state.get('segments', {})
    observed = {}
    for name in ('cs', 'ss'):
        descriptor = segments.get(name, {})
        selected = _number(values.get(name), name)
        selector = _number(descriptor.get('selector'), name + ' selector')
        base = _number(descriptor.get('base'), name + ' base')
        limit = _number(descriptor.get('limit'), name + ' limit')
        attributes = _number(descriptor.get('attributes'), name + ' attributes')
        if (selector != selected or selector > 0xffff or base != selector * 16
                or limit != 0xffff or attributes & 0x600000):
            raise _AdmissionRefusal('Machine step-over requires ordinary observed real-mode segment caches')
        observed[name] = dict(selector=selector, base=base, limit=limit, attributes=attributes)
    ip = _number(registers.get('instruction_pointer'), 'IP')
    linear = _number(registers.get('linear_pc'), 'linear PC')
    sp = next((values[name] for name in ('rsp', 'esp', 'sp') if name in values), None)
    sp = _number(sp, 'SP')
    if ip > 0xffff or linear != observed['cs']['base'] + ip or not 2 <= sp <= 0xfffe:
        raise _AdmissionRefusal('Machine step-over has an unsupported code or stack offset')
    _span(linear, 1)
    _span(observed['ss']['base'] + sp - 2, 2)
    return dict(**observed, ip=ip, linear=linear, sp=sp,
                a20=state.get('a20'), control=deepcopy(state.get('control')))


class _SourceOwner:
    """Reuse DOS allocation validation with an explicitly captured RAM reader."""
    def __init__(self, session, context):
        self._session, self._context, self.vm = session, context, context['vm']

    def __getattr__(self, name):
        return getattr(self._session, name)

    def _read(self, address, length):
        return _read(self._session, self._context, address, length, ordinary=False)


def _source(session, context):
    _owner_current(session, context)
    process = getattr(session, '_process', None)
    if process is None:
        return None
    from .qemu_dos_trace import _ownership
    try:
        _ownership(_SourceOwner(session, context), {'capture_epoch': context['owner']['runtime_epoch']})
    except ValueError as error:
        raise _AdmissionRefusal(str(error)) from error
    _owner_current(session, context)
    if getattr(session, '_process', None) is not process:
        raise DebuggerError('DOS process owner changed during step-over source observation')
    if not isinstance(process, dict) or process.get('state') != 'active':
        raise _AdmissionRefusal('Machine step-over requires the active DOS process source epoch')
    return dict(capture_epoch=process['capture_epoch'], psp_segment=process['psp_segment'],
                parent_psp_segment=process['parent_psp_segment'],
                allocation=deepcopy(process['allocation']),
                source_mapping=deepcopy(process['source_mapping']),
                version=deepcopy(getattr(session, 'version', None)))


def _source_sites(source, cpu, sites, *, stack_size=2):
    if source is None:
        return
    allocation = source['allocation']
    stack = cpu['ss']['base'] + cpu['sp'] - stack_size
    if not allocation['start'] <= stack < stack + stack_size <= allocation['end']:
        raise _AdmissionRefusal('Return frame is outside the current DOS allocation')
    ranges = source['source_mapping'].get('live_ranges', [])
    for address, length in sites:
        if not any(row['runtime_address'] <= address
                   and address + length <= row['runtime_address'] + row['length'] for row in ranges):
            raise _AdmissionRefusal('Step-over code is outside the current DOS source mapping')


def _instruction(session, context, cpu, address, ip):
    from iced_x86 import Decoder
    count = min(15, 0x10000 - ip, _RAM_END - address)
    if count < 1:
        raise _AdmissionRefusal('Step-over instruction crosses the supported code boundary')
    raw = _read(session, context, address, count)
    instruction = Decoder(16, raw, ip=ip).decode()
    if instruction.is_invalid:
        raise _AdmissionRefusal('Stopped bytes do not decode to one complete instruction')
    return instruction, raw[:instruction.len]


def interrupt_profile(interrupt):
    """Select a model and control owner using the stopped service, before AX changes."""
    vector, ax = interrupt.get('vector'), interrupt.get('ax')
    if type(vector) is not int or type(ax) is not int or not 0 <= ax <= 0xffff:
        return None
    if vector == 0x16:
        if ax >> 8 == 0:
            return KEYBOARD_READ_MODEL, 'keyboard-read-step-over'
        if ax >> 8 != 1:
            return None
    return INTERRUPT_MODELS.get(vector)


def keyboard_status_profile(vectors):
    return (type(vectors) is bytes and len(vectors) == 1024
            and vectors[0x58:0x5c] == _KEYBOARD_VECTOR)


def clock_read_profile(vectors):
    return (type(vectors) is bytes and len(vectors) == 1024
            and vectors[0x68:0x6c] == _CLOCK_VECTOR)


def _legacy_key(word):
    if type(word) is not int or not 0 <= word <= 0xffff:
        return None
    scan, ascii_code = divmod(word, 256)
    if ascii_code == 0xe0 and scan in (0x48, 0x4b, 0x50, 0x4d):
        # Legacy services return a zero low byte for enhanced arrows.
        # Other enhanced keys can be discarded even during the poll.
        return scan << 8
    if 0x20 <= ascii_code <= 0x7e and 1 <= scan <= 0x58:
        return word
    return None


def _advanced_keyboard(queue):
    """Predict one AH=00h read using only the original occupied BIOS slots."""
    if type(queue) is not dict:
        return None
    head, tail = queue.get('head'), queue.get('tail')
    if any(type(x) is not int or x not in range(0x1e, 0x3e, 2) for x in (head, tail)) or head == tail:
        return None
    rest = queue.get('remaining_words', [])
    if (type(rest) is not list or len(rest) != (tail - head) % 32 // 2 - 1
            or ('remaining_words' in queue) != bool(rest)
            or type(queue.get('legacy_ax')) is not int
            or queue['legacy_ax'] != _legacy_key(queue.get('front_word'))
            or any(_legacy_key(word) is None for word in rest)):
        return None
    front = rest[0] if rest else None
    expected = dict(head=0x1e if head == 0x3c else head + 2, tail=tail,
                    front_word=front, legacy_ax=_legacy_key(front))
    if len(rest) > 1:
        expected['remaining_words'] = rest[1:]
    return expected


def _bios_key_queue(read, *, full=False):
    """Observe the occupied BIOS slots. Status polls need only the front word."""
    if read(0x480, 4) != bytes.fromhex('1e003e00'):
        raise _AdmissionRefusal('INT 16h step-over requires the standard BIOS keyboard buffer')
    cursors = read(0x41a, 4)
    head, tail = int.from_bytes(cursors[:2], 'little'), int.from_bytes(cursors[2:], 'little')
    if any(offset not in range(0x1e, 0x3e, 2) for offset in (head, tail)):
        raise _AdmissionRefusal('INT 16h keyboard cursor outside the BIOS buffer')
    queue = dict(head=head, tail=tail, front_word=None, legacy_ax=None)
    if head == tail:
        return queue
    length = (tail - head) % 32 if full else 2
    first = min(length, 0x3e - head)
    data = read(0x400 + head, first)
    if first < length:
        data += read(0x41e, length - first)
    words = [int.from_bytes(data[i:i+2], 'little') for i in range(0, length, 2)]
    if any(_legacy_key(word) is None for word in words):
        raise _AdmissionRefusal('INT 16h step-over requires a supported printable key or arrow in each observed slot')
    queue.update(front_word=words[0], legacy_ax=_legacy_key(words[0]))
    if len(words) > 1:
        queue['remaining_words'] = words[1:]
    return queue


def _interrupt_identity(session, context, number, *, key_read=False):
    def read(address, size):
        return _read(session, context, address, size, ordinary=False)

    vector = read(number * 4, 4)
    handler = int.from_bytes(vector[2:], 'little') * 16 + int.from_bytes(vector[:2], 'little')
    observed = dict(vector=number, vector_hex=vector.hex(), handler=handler)
    if number == 0x10:
        if not 0xc0000 <= handler < 0xf0000:
            raise _AdmissionRefusal('Video INT vector is outside the supported option ROM range')
    elif number == 0x16:
        if vector != _KEYBOARD_VECTOR or not keyboard_status_profile(getattr(session, '_vectors_before', None)):
            raise _AdmissionRefusal('INT 16h requires the original BIOS keyboard vector at F000:E82E')
        observed['keyboard'] = _bios_key_queue(read, full=key_read)
    elif number == 0x1a:
        if vector != _CLOCK_VECTOR or not clock_read_profile(getattr(session, '_vectors_before', None)):
            raise _AdmissionRefusal('INT 1Ah requires the original BIOS clock vector at F000:FE6E')
        # Sample the tick count and midnight flag together at the stopped CPU.
        clock = read(0x46c, 5)
        if clock[4] > 1:
            raise _AdmissionRefusal('INT 1Ah clock read requires zero or one pending midnight')
        observed['clock'] = dict(ticks=int.from_bytes(clock[:4], 'little'), rollover=clock[4])
    elif number == 0x33:
        from .qemu_int33_mouse import query_step_identity
        from .qemu_video_frame_state import VideoFrameStateRefusal
        try:
            observed.update(query_step_identity(session, context['vm'], vector, read))
        except VideoFrameStateRefusal as error:
            raise _AdmissionRefusal(str(error)) from error
    else:
        raise _AdmissionRefusal('Unsupported interrupt in step mode over')
    return observed


def _mapped_instructions(session, context, source, cpu, sites, profile):
    from .qemu_trace_identity import load_trace_binding, qualify_instruction
    try:
        binding = load_trace_binding(session.project, session.version['id'], session.metadata)
    except ValueError as error:
        raise _AdmissionRefusal(str(error)) from error
    _owner_current(session, context)
    if (binding['capture_epoch'] != source['capture_epoch']
            or binding['identity']['psp_segment'] != source['psp_segment']
            or binding['identity']['parent_psp_segment'] != source['parent_psp_segment']
            or binding['identity']['process']['allocation'] != source['allocation']):
        raise _AdmissionRefusal(profile + ' source differs from the current DOS process')
    for linear, data in sites:
        site = qualify_instruction(binding, linear, data, segment=cpu['cs']['selector'],
                                   offset=linear - cpu['cs']['base'])
        if not site['qualified']:
            raise _AdmissionRefusal(profile + ' needs original mapped code at all sites')


def _transfer_bank(session, registers):
    from .qemu_register_rpc import projected_registers
    try:
        bank = projected_registers(registers, session=session)
    except DebuggerError as error:
        raise _AdmissionRefusal(str(error)) from error
    return int(bank['flags'], 16) & 0xffff, int(bank['general']['ecx'], 16) & 0xffff


def _dos_loop(session, context, registers, entry, code):
    """Stop once at the mapped exit, leaving earlier native stops intact."""
    cpu, source = entry['cpu'], entry['source']
    if source is None or any(getattr(session, name, None) for name in (
            '_automatic_internal_pending', '_automatic_runtime_tracker', '_qemu_hook_pending', '_qemu_hooks')):
        raise _AdmissionRefusal('LOOP requires a mapped DOS source without implicit stops or hooks')
    ip, base = cpu['ip'], cpu['cs']['base']
    flags, cx = _transfer_bank(session, registers)
    try:
        loop = qemu_step_loop.plan(code, ip, flags, cx)
        start = loop['body_ip']
        data = _read(session, context, base + start, ip - start)
        decoded, callee = qemu_step_loop.body_sites(data, start, ip)
    except ValueError as error:
        raise _AdmissionRefusal(str(error)) from error
    sites = [(base + offset, raw) for offset, raw in decoded] + [(base + ip, code)]
    entry.update(kind='loop', loop=loop, body=dict(ip=start, address=base + start, bytes=data.hex()))
    for name, target in (('fallthrough', ip + 2), ('callee', callee)):
        if target is None:
            continue
        address = base + target
        _span(address, 1)
        _, raw = _instruction(session, context, cpu, address, target)
        entry[name] = dict(ip=target, address=address, bytes=raw.hex())
        sites.append((address, raw))
    try:
        qemu_step_loop.validate_layout(entry)
    except ValueError as error:
        raise _AdmissionRefusal(str(error)) from error
    _source_sites(source, cpu, [(address, len(raw)) for address, raw in sites])
    _mapped_instructions(session, context, source, cpu, sites, 'DOS LOOP')
    return entry


def _dos_transfer(session, context, registers, entry, code):
    """Validate all potential instruction sites before a single native step."""
    from .qemu_step_transfer import predict
    cpu, source = entry['cpu'], entry['source']
    if source is None:
        raise _AdmissionRefusal('Near transfer step-over needs an active DOS source binding')
    if any(getattr(session, name, None) for name in ('_automatic_internal_pending',
            '_automatic_runtime_tracker', '_qemu_hook_pending', '_qemu_hooks')):
        raise _AdmissionRefusal('Near transfer requires no implicit steps or hooks')
    flags, cx = _transfer_bank(session, registers)
    popped = None
    if code == b'\xc3':
        # A RET pops from SS:SP. The slot below SP belongs to a future push.
        slot = cpu['ss']['base'] + cpu['sp']
        allocation = source['allocation']
        if cpu['sp'] > 0xfffc or not allocation['start'] <= slot < slot + 2 <= allocation['end']:
            raise _AdmissionRefusal('Near RET would wrap or leave the current DOS allocation')
        word = _read(session, context, slot, 2)
        popped = int.from_bytes(word, 'little')
        entry['return_slot'] = dict(address=slot, before_hex=word.hex())
    try:
        plan = predict(code, cpu['ip'], cpu['sp'], flags, cx, popped)
    except ValueError as error:
        raise _AdmissionRefusal(str(error)) from error
    sites = [(cpu['linear'], code)]
    destinations = [('target', plan['target_ip'])]
    if plan['operation'] in ('jcc', 'jcxz'):
        destinations.append(('fallthrough', cpu['ip'] + len(code)))
    for name, ip in destinations:
        address = cpu['cs']['base'] + ip
        _span(address, 1)
        _, data = _instruction(session, context, cpu, address, ip)
        if any(address < other + len(raw) and other < address + len(data) for other, raw in sites):
            raise _AdmissionRefusal('Near transfer has overlapping instruction sites')
        entry[name] = dict(address=address, ip=ip, bytes=data.hex())
        sites.append((address, data))
    if popped is not None and any(slot < site + len(data) and site < slot + 2 for site, data in sites):
        raise _AdmissionRefusal('Near RET stack word aliases decoded code')
    _source_sites(source, cpu, [(address, len(data)) for address, data in sites])
    _mapped_instructions(session, context, source, cpu, sites, 'DOS near transfer')
    entry.update(kind='transfer', transfer=plan)
    return entry


def _dos_interrupt(session, context, registers, entry, code):
    """Qualify a stopped INT and its return using the live DOS process."""
    from .qemu_register_rpc import projected_registers

    cpu, source = entry['cpu'], entry['source']
    if source is None:
        raise _AdmissionRefusal('DOS INT step-over needs an active DOS source binding')
    try:
        bank = projected_registers(registers, session=session)
    except DebuggerError as error:
        raise _AdmissionRefusal(str(error)) from error
    ax = int(bank['general']['eax'], 16) & 0xffff
    flags = int(bank['flags'], 16) & 0xffff
    number = code[1]
    if flags & 0x100:
        raise _AdmissionRefusal('DOS INT step-over requires a clear trap flag')
    if number == 0x10 and ax != 0x13 and ax >> 8 != 0x0f:
        raise _AdmissionRefusal('INT 10h step-over requires mode 13h or a mode query')
    if number == 0x16 and ax >> 8 not in (0, 1):
        raise _AdmissionRefusal('INT 16h step-over requires status AH=01h or one queued key for AH=00h')
    if number == 0x1a and ax >> 8 != 0:
        raise _AdmissionRefusal('INT 1Ah step-over requires the BIOS clock read AH=00h')
    if number == 0x33 and ax != 3:
        raise _AdmissionRefusal('INT 33h step-over requires the position and button query AX=0003h')
    ip = cpu['ip'] + 2
    if ip > 0xffff or cpu['sp'] < 6:
        raise _AdmissionRefusal('DOS INT return or stack frame would wrap')
    address = cpu['cs']['base'] + ip
    if any(p['address'] == address and p['kind'] == 1 for p in session.breakpoints.values()):
        raise _AdmissionRefusal('DOS INT return point conflicts with an existing execution point')
    _, following = _instruction(session, context, cpu, address, ip)
    slot = cpu['ss']['base'] + cpu['sp'] - 6
    _span(slot, 6)
    sites = [(cpu['linear'], 2), (address, len(following))]
    # Keep the same full 15-byte continuation window as the DOSBox adapter.
    if slot < address + 15 and cpu['linear'] < slot + 6:
        raise _AdmissionRefusal('DOS INT frame overlaps the instruction or return window')
    _source_sites(source, cpu, sites, stack_size=6)
    _mapped_instructions(session, context, source, cpu, [(cpu['linear'], code), (address, following)], 'DOS INT')
    key_read = number == 0x16 and ax >> 8 == 0
    identity = _interrupt_identity(session, context, number, key_read=key_read)
    if key_read and _advanced_keyboard(identity['keyboard']) is None:
        raise _AdmissionRefusal('INT 16h AH=00h requires a nonempty queue of supported keys')
    expected = b''.join(value.to_bytes(2, 'little') for value in (ip, cpu['cs']['selector'], flags))
    entry.update(kind='interrupt', interrupt=dict(identity, ax=ax),
                 fallthrough=dict(address=address, ip=ip, bytes=following.hex()),
                 return_slot=dict(address=slot, before_hex=_read(session, context, slot, 6).hex(),
                                  expected_hex=expected.hex()))
    if number == 0x16 and ax >> 8 == 1:
        # The CPU pushes the original FLAGS. This service returns ZF in
        # that word. Predict it from the queue, independently of the CPU.
        empty = identity['keyboard']['front_word'] is None
        returned = flags | _ZF if empty else flags & ~_ZF
    elif number == 0x1a:
        # The observed BIOS clears CF on this successful read.
        returned = flags & ~_CF
    else:
        return entry  # AH=00h keyboard reads must preserve the entire original FLAGS word.
    entry['return_slot']['expected_return_hex'] = (expected[:4] + returned.to_bytes(2, 'little')).hex()
    return entry


def _entry(session, context):
    from iced_x86 import FlowControl, Mnemonic, OpKind
    registers = _registers(session, context)
    cpu, source = _cpu(registers), _source(session, context)
    instruction, code = _instruction(session, context, cpu, cpu['linear'], cpu['ip'])
    if instruction.has_rep_prefix or instruction.has_repne_prefix or instruction.mnemonic == Mnemonic.HLT:
        raise _AdmissionRefusal('REP and HLT are unsupported by step mode over; use explicit native stepping')
    call = instruction.flow_control == FlowControl.CALL
    result = dict(kind='call' if call else 'native-step', cpu=cpu, source=source,
                  instruction=dict(address=cpu['linear'], ip=cpu['ip'], bytes=code.hex(),
                                   size=len(code)), fallthrough=None, callee=None)
    if len(code) == 2 and code[0] == 0xcd and code[1] in INTERRUPT_MODELS:
        return _dos_interrupt(session, context, registers, result, code)
    if len(code) == 2 and code[0] == 0xe2:
        return _dos_loop(session, context, registers, result, code)
    if instruction.flow_control in (FlowControl.CONDITIONAL_BRANCH, FlowControl.UNCONDITIONAL_BRANCH,
                                    FlowControl.RETURN):
        return _dos_transfer(session, context, registers, result, code)
    if not call:
        if instruction.flow_control != FlowControl.NEXT:
            raise _AdmissionRefusal('Unsupported control-transfer instruction in step mode over')
        _source_sites(source, cpu, [(cpu['linear'], len(code))])
        return result
    if len(code) != 3 or code[0] != 0xe8 or instruction.op0_kind != OpKind.NEAR_BRANCH16:
        raise _AdmissionRefusal('CALL step-over supports only unprefixed direct E8 rel16 calls')
    fallthrough = cpu['ip'] + 3
    target = fallthrough + int.from_bytes(code[1:], 'little', signed=True)
    if not 0 <= target <= 0xffff or fallthrough > 0xffff or cpu['ip'] <= target <= fallthrough:
        raise _AdmissionRefusal('CALL target or fallthrough has an ambiguous or wrapping return identity')
    address, target_address = cpu['cs']['base'] + fallthrough, cpu['cs']['base'] + target
    _, following = _instruction(session, context, cpu, address, fallthrough)
    _, callee = _instruction(session, context, cpu, target_address, target)
    slot = cpu['ss']['base'] + cpu['sp'] - 2
    sites = [(cpu['linear'], len(code)), (address, len(following)), (target_address, len(callee))]
    # The CALL itself writes this word before the first callee instruction fetch.
    # Compare linear spans even when CS and SS use different segment selectors.
    if any(slot < start + length and start < slot + 2 for start, length in sites):
        raise _AdmissionRefusal('CALL return slot overlaps decoded code')
    result.update(fallthrough=dict(address=address, ip=fallthrough, bytes=following.hex()),
                  callee=dict(address=target_address, ip=target, bytes=callee.hex()),
                  return_slot=dict(address=slot, before_hex=_read(session, context, slot, 2).hex(),
                                   expected_hex=fallthrough.to_bytes(2, 'little').hex()))
    _source_sites(source, cpu, sites)
    return result


def _owner_current(session, context, *, allow_process_exit=False,
                   allow_exited=False, check_deadline=True):
    vm, owner = context['vm'], context['owner']
    allow_process_exit = allow_process_exit or context.get('guest_exit', False)
    channels_match = (getattr(vm, 'qmp', None) is context['qmp']
                      and getattr(vm, 'gdb', None) is context['remote'])
    if allow_exited:
        channels_match = ((getattr(vm, 'qmp', None) is None or getattr(vm, 'qmp', None) is context['qmp'])
                          and (getattr(vm, 'gdb', None) is None or getattr(vm, 'gdb', None) is context['remote']))
    if (session.vm is not vm or getattr(vm, 'process', None) is not context['process']
            or not channels_match
            or not allow_exited and context['process'].poll() is not None
            or session.run_id != owner['run']
            or not allow_process_exit and getattr(session, '_runtime_epoch', None) != owner['runtime_epoch']
            or getattr(vm, '_active_step_over', None) != owner
            or getattr(session, '_step_over_context', None) is not context):
        raise DebuggerError('Machine step-over original owner or source epoch changed')
    if check_deadline:
        _remaining(vm)


def _native_stop(result, kind, identifiers):
    if (not isinstance(result, dict) or result.get('outcome') != kind
            or result.get('timed_out') is not False or result.get('hook_hits') or result.get('automatic_breakpoints')
            or result.get('layer_conflict') or result.get('save_boundary_conflict')
            or any(key in result for key in ('native_machine_stop', 'guest_exit', 'guest_tsr'))):
        return False
    state = result.get('session', {})
    stop = state.get('stop_reason', {})
    native = stop.get('native_reply', '')
    return (state.get('state') == 'stopped' and stop.get('kind') == kind
            and stop.get('classification_complete', True) is True
            and stop.get('breakpoint_ids') == identifiers
            and result.get('breakpoints') == identifiers
            and isinstance(result.get('registers'), dict)
            and isinstance(native, str) and re.fullmatch(r'S05|T05(?:;.*|thread:.*)?', native) is not None
            and not re.search(r'(?:^|;)(?:watch|rwatch|awatch):', native))


def _live_result(result):
    if (not isinstance(result, dict) or type(result.get('outcome')) is not str
            or type(result.get('timed_out')) is not bool
            or not isinstance(result.get('session'), dict)):
        raise DebuggerError('Step-over execution did not retain a complete native stop receipt')
    session = result['session']
    stop = session.get('stop_reason', {})
    guest = result['outcome'] in ('guest_exit', 'guest_tsr')
    if guest:
        process = result.get('process', {})
        native_stop = result.get('native_machine_stop', {})
        if (not isinstance(process, dict) or process.get('state') !=
                ('exited' if result['outcome']=='guest_exit' else 'resident')
                or not isinstance(process.get('termination'), dict)
                or not isinstance(stop, dict) or stop.get('kind') != result['outcome']
                or not isinstance(native_stop, dict)):
            raise DebuggerError('Step-over execution lacks authoritative DOS return evidence')
        stop = native_stop
    native = stop.get('native_reply') if isinstance(stop, dict) else None
    if (session.get('state') != 'stopped' or type(native) is not str
            or re.match(r'^[TS][0-9a-fA-F]{2}', native) is None
            or stop.get('classification_complete', True) is not True
            or not isinstance(result.get('registers'), dict)):
        raise DebuggerError('Step-over execution did not establish an actual stopped native owner')
    return guest


def observe_step_over_guest_return(session, result):
    """Adopt only the DOS helper's already-validated terminal process report."""
    context = getattr(session, '_step_over_context', None)
    if context is not None:
        _owner_current(session, context, allow_process_exit=True)
        if not _live_result(result):
            raise DebuggerError('Step-over source retirement lacks an authoritative DOS return')
        context['guest_exit'] = True


def _transfer_identity(session, context, result):
    from .qemu_step_transfer import expected_cpu
    before = context['entry']
    current = _registers(session, context)
    if current != result['registers']:
        return None, 'stopped transfer register receipt changed'
    cpu = _cpu(current)
    cpu['flags'], cpu['cx'] = _transfer_bank(session, current)
    if cpu != expected_cpu(before['cpu'], before['transfer']):
        return cpu, 'Near transfer stopped outside its predicted CPU context'
    if _source(session, context) != before['source']:
        return cpu, 'Near transfer source or allocation changed'
    for site in (before['instruction'], before['target'], before['fallthrough']):
        if site is not None:
            data = bytes.fromhex(site['bytes'])
            if _read(session, context, site['address'], len(data)) != data:
                return cpu, 'Near transfer instruction bytes changed'
    slot = before.get('return_slot')
    if slot and _read(session, context, slot['address'], 2).hex() != slot['before_hex']:
        return cpu, 'Near RET stack word changed'
    return cpu, None


def _return_identity(session, context, result):
    before = context['entry']
    current = _registers(session, context)
    if current != result['registers']:
        return None, 'stopped register receipt changed'
    cpu = _cpu(current)
    expected = dict(before['cpu'], ip=before['fallthrough']['ip'],
                    linear=before['fallthrough']['address'])
    if cpu != expected:
        return cpu, 'Step-over returned with a different code, stack or address context'
    if _source(session, context) != before['source']:
        return cpu, 'Step-over returned with a different source/allocation identity'
    for item in (before['instruction'], before['fallthrough']):
        if _read(session, context, item['address'], len(bytes.fromhex(item['bytes']))).hex() != item['bytes']:
            return cpu, 'Stopped or fallthrough instruction bytes changed'
    if before['kind'] == 'loop':
        for site in (before['body'], before['callee']):
            if site is not None:
                raw = bytes.fromhex(site['bytes'])
                if _read(session, context, site['address'], len(raw)) != raw:
                    return cpu, 'LOOP body or callee changed'
        cpu['flags'], cpu['cx'] = _transfer_bank(session, current)
        if not qemu_step_loop.at_exit(before['loop'], cpu['flags'], cpu['cx']):
            return cpu, 'LOOP fallthrough lacks the expected CX or FLAGS'
        return cpu, None
    slot = before['return_slot']
    if before['kind'] == 'interrupt':
        interrupt = before['interrupt']
        key_read = interrupt['vector'] == 0x16 and interrupt['ax'] >> 8 == 0
        observed = _interrupt_identity(session, context, interrupt['vector'], key_read=key_read)
        expected_identity = dict(interrupt)
        if key_read:
            expected_identity['keyboard'] = _advanced_keyboard(interrupt['keyboard'])
            if observed['keyboard'] != expected_identity['keyboard']:
                return cpu, 'INT 16h did not consume exactly one word and preserve the remaining queue'
        elif interrupt['vector'] == 0x1a:
            # Across a tick change the exact sample inside the BIOS cannot
            # be corroborated. Preserve the stop without certifying a read.
            expected_identity['clock'] = dict(interrupt['clock'], rollover=0)
            if observed['clock'] != expected_identity['clock']:
                return cpu, 'INT 1Ah ticks changed or the midnight flag did not clear'
        if dict(observed, ax=interrupt['ax']) != expected_identity:
            return cpu, 'DOS INT vector, driver, keyboard cursors or front word changed'
        frame = _read(session, context, slot['address'], 6)
        if frame.hex() != slot.get('expected_return_hex', slot['expected_hex']):
            return cpu, 'DOS INT frame differs from the expected IP, CS or FLAGS'
        if interrupt['vector'] in (0x16, 0x1a):
            from .qemu_register_rpc import projected_registers
            try:
                bank = projected_registers(current, session=session)
            except DebuggerError as error:
                return cpu, str(error)
            flags = int(bank['flags'], 16) & 0xffff
            if flags != int.from_bytes(frame[4:], 'little'):
                return cpu, f"INT {interrupt['vector']:02X}h returned FLAGS disagree with the BIOS frame"
            general = bank['general']
            ax = int(general['eax'], 16) & 0xffff
            if interrupt['vector'] == 0x16:
                queue = interrupt['keyboard']
                if queue['legacy_ax'] is not None and ax != queue['legacy_ax']:
                    return cpu, 'INT 16h returned AX differs from the queued legacy key'
                if key_read:
                    cpu['keyboard'] = dict(observed['keyboard'], consumed_word=queue['front_word'], returned_ax=ax)
                else:
                    cpu['keyboard'] = dict(observed['keyboard'], zero_flag=bool(flags & _ZF))
            else:
                ticks = ((int(general['ecx'], 16) & 0xffff) << 16) | (int(general['edx'], 16) & 0xffff)
                if ticks != observed['clock']['ticks'] or (ax & 0xff) != interrupt['clock']['rollover']:
                    return cpu, 'INT 1Ah returned CX:DX or AL differs from the BIOS clock'
                cpu['clock'] = dict(observed['clock'], returned_ticks=ticks, returned_al=ax & 0xff)
    elif _read(session, context, slot['address'], 2).hex() != slot['expected_hex']:
        return cpu, 'CALL return stack slot does not retain the expected fallthrough'
    return cpu, None


def _cleanup(session, context):
    control = context.get('control')
    if control is None:
        return None
    _owner_current(session, context, allow_process_exit=context.get('guest_exit', False))
    identifier, record = control['breakpoint_id'], context['control_record']
    if session.breakpoints.get(identifier) != record:
        raise DebuggerError('Step-over fallthrough control changed before cleanup')
    aliases = {key: deepcopy(row) for key, row in session.breakpoints.items()
               if key != identifier and (row['kind'], row['address'], row['length']) ==
               (record['kind'], record['address'], record['length'])}
    session.delete_breakpoint(identifier)
    _owner_current(session, context, allow_process_exit=context.get('guest_exit', False))
    if identifier in session.breakpoints or any(session.breakpoints.get(key) != row for key, row in aliases.items()):
        raise DebuggerError('Step-over cleanup did not preserve existing breakpoint aliases')
    return dict(control, released=True, disposition='alias-preserved' if aliases else 'native-removed')


def execute_step_over(session, *, timeout_ms=10000):
    """Caller installs one inherited lock/deadline before any native access."""
    admit_step_over(session)
    vm = session.vm
    process = getattr(vm, 'process', None)
    if process is None or not callable(getattr(process, 'poll', None)) or process.poll() is not None:
        raise ValueError('Machine step-over requires its live original native process owner')
    owner = dict(token=uuid.uuid4().hex, run=session.run_id,
                 runtime_epoch=getattr(session, '_runtime_epoch', None),
                 native_pid=getattr(process, 'pid', None))
    context = dict(vm=vm, process=process, owner=owner, entry=None,
                   qmp=getattr(vm, 'qmp', None), remote=getattr(vm, 'gdb', None))
    entry, result, released, returned, reason = None, None, None, None, None
    stage, owner_exited, healthy_refusal = 'admission', False, False

    def envelope(completed=False):
        interrupt = entry is not None and entry['kind'] == 'interrupt'
        model = interrupt_profile(entry['interrupt'])[0] if interrupt else MODEL
        if entry is not None and entry['kind'] == 'transfer':
            model = TRANSFER_MODEL
        if entry is not None and entry['kind'] == 'loop':
            model = qemu_step_loop.MODEL
        return dict(format=FORMAT, model=model, mode='over', count=1,
            outcome=result.get('outcome') if isinstance(result, dict) else 'error',
            timed_out=result.get('timed_out') if isinstance(result, dict) else None,
            step_over_completed=completed, kind=entry['kind'] if entry else None, owner=deepcopy(owner),
            owner_exited=owner_exited, native_result=deepcopy(result),
            before=deepcopy(entry), after=deepcopy(returned),
            control=deepcopy(released or context.get('control')), reason=reason,
            instruction_completed=None,
            completion='verified mapped near transfer, predicted PC and stack at one native stop'
                       if completed and model == TRANSFER_MODEL
                       else 'verified mapped LOOP fallthrough, original stack and zero CX'
                       if completed and model == qemu_step_loop.MODEL
                       else 'verified BIOS keyboard read, one head advance, returned AX and original flags'
                       if completed and model == KEYBOARD_READ_MODEL
                       else 'verified BIOS keyboard poll, cursors, front word and returned flags'
                       if completed and model == KEYBOARD_MODEL
                       else 'verified BIOS clock read, stable ticks, midnight flag and returned flags'
                       if completed and interrupt and entry['interrupt']['vector'] == 0x1a
                       else 'verified DOS INT fallthrough and original frame' if completed and interrupt
                       else 'verified CALL fallthrough and original stack' if completed and entry['kind']=='call'
                       else 'observed native step stop' if completed else 'interrupted or unverified')

    try:
        session._step_over_context = context
        vm._active_step_over = deepcopy(owner)
        try:
            entry = _entry(session, context)
            needs_return = entry['kind'] in ('call', 'interrupt', 'loop')
            if needs_return and len(session.breakpoints) >= 256:
                raise _AdmissionRefusal('Step-over fallthrough control exceeds the machine breakpoint budget')
        except _AdmissionRefusal as error:
            _owner_current(session, context)
            healthy_refusal = True
            raise ValueError(str(error)) from error
        context['entry'] = entry
        stage = 'intent'
        if session.project:
            session._event('machine-step-over-intent', dict(owner=owner, before=entry))
        _owner_current(session, context)
        if _entry(session, context) != entry:
            raise DebuggerError('Stopped step-over instruction or source identity changed before arm')
        stage = 'arm'
        if needs_return:
            if entry['kind'] == 'interrupt':
                vector = entry['interrupt']['vector']
                label = interrupt_profile(entry['interrupt'])[1]
                prefix = f'machine-int{vector:02x}-over-'
            elif entry['kind'] == 'loop':
                label, prefix = qemu_step_loop.OWNER, qemu_step_loop.PREFIX
            else:
                label, prefix = _OWNER, 'machine-call-over-'
            point = session._create_machine_breakpoint(entry['fallthrough']['address'], access='x', length=1,
                owner=label + ':' + owner['token'], identifier=prefix + owner['token'])
            identifier = point['breakpoint_id']
            context['control_record'] = deepcopy(session.breakpoints[identifier])
            context['control'] = dict(breakpoint_id=identifier, address=point['address'],
                                      owner=label, token=owner['token'], released=False)
        _owner_current(session, context)
        stage = 'execute'
        if needs_return and getattr(session, '_qemu_hooks', None):
            result = session._run_with_hooks(timeout_ms=_remaining(vm), stop_on_hook=True)
        else:
            result = session._execute('c' if needs_return else 's', _remaining(vm))
        stage = 'observe'
        guest = isinstance(result, dict) and result.get('outcome') in ('exited', 'guest_exit', 'guest_tsr')
        _owner_current(session, context, allow_process_exit=guest, allow_exited=guest,
                       check_deadline=False)
        from .qemu_video_control import _known_owner_exit
        owner_exited = _known_owner_exit(vm, result)
        if owner_exited:
            reason = 'original native owner exited; no post-exit state observation'
            if context.get('control') is not None:
                released = dict(context['control'], released=True, disposition='owner-reaped')
                identifier = context['control']['breakpoint_id']
                if session.vm is vm and session.breakpoints.get(identifier) == context['control_record']:
                    del session.breakpoints[identifier]
            output = envelope()
        else:
            context['guest_exit'] = _live_result(result)
            _owner_current(session, context, allow_process_exit=context['guest_exit'])
            completed = _native_stop(result, 'step', []) if entry['kind'] == 'native-step' else False
            transfer = entry['kind'] == 'transfer'
            if ((transfer and _native_stop(result, 'step', []))
                    or (needs_return and _native_stop(result, 'breakpoint', [context['control']['breakpoint_id']]))):
                try:
                    verify = _transfer_identity if transfer else _return_identity
                    returned, reason = verify(session, context, result)
                except _AdmissionRefusal as error:
                    reason = str(error)
                completed = reason is None
            if not completed and reason is None:
                reason = ('first native stop did not establish the DOS INT return' if entry['kind'] == 'interrupt'
                          else 'first native stop did not establish the LOOP exit' if entry['kind'] == 'loop'
                          else 'first native stop did not establish the owned CALL return' if needs_return
                          else 'first native stop was not an ordinary step')
            stage = 'release'
            released = _cleanup(session, context)
            output = envelope(completed)
        stage = 'publish'
        _owner_current(session, context, allow_exited=owner_exited,
                       allow_process_exit=owner_exited or context.get('guest_exit', False))
        if session.project:
            session._event('machine-step-over', output)
        _owner_current(session, context, allow_exited=owner_exited,
                       allow_process_exit=owner_exited or context.get('guest_exit', False))
        return output
    except BaseException as error:
        if healthy_refusal:
            raise
        if result is None and isinstance(getattr(error, 'result', None), dict):
            result = deepcopy(error.result)
        reason = str(error)
        error.result = envelope()
        error.result['failure_stage'] = stage
        try:
            vm.close()
        except BaseException as cleanup:
            error.machine_cleanup_error = type(cleanup).__name__
        raise
    finally:
        if getattr(vm, '_active_step_over', None) == owner:
            vm._active_step_over = None
        if getattr(session, '_step_over_context', None) is context:
            session._step_over_context = None
