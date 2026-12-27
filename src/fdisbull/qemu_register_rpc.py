"""Project a stopped DOS CPU under the control dispatcher's lock."""
import re

from .debug_errors import DebuggerError
from .qemu_dos_v86 import selected_context
from .qemu_execution_rpc import _owner


_GENERAL = ('eax', 'ebx', 'ecx', 'edx', 'esi', 'edi', 'ebp', 'esp')
_SEGMENTS = ('cs', 'ds', 'es', 'fs', 'gs', 'ss')


def _number(value, bits=32):
    if (type(value) is not str or not re.fullmatch(r'0x[0-9a-fA-F]{1,16}', value)
            or int(value, 16) >= 1 << bits):
        raise DebuggerError('Missing or out-of-range QEMU register value')
    return int(value, 16)


def _address_context(state, bank):
    if type(state['a20']) is not bool:
        raise DebuggerError('QEMU register observation lacks A20 state')
    controls = {}
    for name in ('cr0', 'cr3', 'cr4'):
        value = _number(state['control'][name.upper()])
        if name in bank and _number(bank[name]) != value:
            raise DebuggerError('QEMU control register observations disagree for ' + name)
        if name == 'cr0' and state['cpu_mode'] == 'real' and value & 0x80000001:
            raise DebuggerError('CR0 contradicts unpaged real mode')
        controls[name] = f'0x{value:08X}'
    return dict(controls, cpu_mode=state['cpu_mode'], paging_enabled=state['paging'],
                a20_enabled=state['a20'], code_bits=state['code_bits'], stack_bits=state['stack_bits'])


def _project(native, session=None):
    state, bank = native['address_state'], native['registers']
    arch = native['architecture']
    selected = selected_context(session, native)
    mode = selected['cpu_mode'] if selected else 'real'
    paged = selected is not None
    bits = 32 if mode == 'protected' else 16
    if (native['context'] != 'machine' or arch not in ('i386', 'i386:x86-64')
            or native['cpu_mode'] != mode or state['cpu_mode'] != mode
            or state['register_context_match'] is not True or state['paging'] is not paged
            or type(state['machine_vcpus']) is not int or state['machine_vcpus'] != 1
            or any(type(state[key]) is not int or state[key] != bits
                   for key in ('code_bits', 'stack_bits'))):
        raise DebuggerError('Register RPC requires one coherent stopped real-mode x86 CPU')

    def read(name):
        # Some QEMU targets advertise the wide XML bank even in real mode.
        # Accept exact aliases only, without dropping any upper bits.
        wide = 'r' + name[1:]
        if wide in bank and arch != 'i386:x86-64':
            raise DebuggerError('Unexpected wide register on i386')
        values = {_number(bank[key]) for key in (name, wide) if key in bank}
        if len(values) != 1:
            raise DebuggerError('Missing or conflicting QEMU register ' + name)
        return values.pop()

    general = {key: f'0x{read(key):08X}' for key in _GENERAL}
    segments = {}
    for name in _SEGMENTS:
        selector = _number(bank[name], 16)
        if _number(state['segments'][name]['selector'], 16) != selector:
            raise DebuggerError('QEMU segment selector observations disagree')
        segments[name] = f'0x{selector:04X}'
    ip, flags = read('eip'), read('eflags')
    cs = state['segments']['cs']
    if (ip != _number(native['instruction_pointer'], bits)
            or _number(cs['base']) + ip != _number(native['linear_pc'])
            or flags != _number(state['flags'])):
        raise DebuggerError('QEMU instruction pointer or flags observations disagree')
    return dict(general=general, segments=segments, instruction_pointer=f'0x{ip:08X}',
                flags=f'0x{flags:08X}', cpu_mode=native['cpu_mode'],
                code_bits=state['code_bits'], stack_bits=state['stack_bits'],
                address_context=_address_context(state, bank), native_result=native)


def projected_registers(native, *, session=None):
    """Interpret one existing receipt without dispatching any native requests."""
    try:
        return _project(native, session)
    except (KeyError, TypeError) as cause:
        raise DebuggerError('Incomplete QEMU register observation') from cause


def register_rpc(session, params):
    """The dispatcher validates session, active child, ownership and deadline."""
    if type(params) is not dict or params:
        raise ValueError('state.get_registers accepts only the optional session_id')
    revision = session.vm.session_revision
    identity = revision.snapshot()
    native = session.registers()
    if session.vm.session_revision is not revision or identity != revision.snapshot():
        raise DebuggerError('QEMU session changed across register observation')
    return dict(projected_registers(native, session=session), **identity)


def _project_site(session, native):
    """Prove a live original instruction without a second register observation."""
    from copy import deepcopy
    from .qemu_dos_checkpoint import _verify_process_allocation
    from .qemu_dos_process import observe_mcbs
    from .qemu_dos_tasks import require_task
    from .qemu_trace_identity import load_trace_binding, qualify_instruction

    def boundary(reason):
        return dict(qualified=False, project_address=None, reason=reason)

    process = session._process
    mapping = process.get('source_mapping')
    if (native['cpu_mode'] != 'real' or not mapping or mapping.get('live') is not True
            or any(getattr(session, key, None) for key in ('_layer_active', '_layer_exec',
                '_layer_ram_applied', '_dos_task_binding', '_dos_task_monitor', '_dos_task_views',
                '_le_source')) or (getattr(session, '_dos_scheduler', None) or {}).get('enabled')):
        return boundary('Only an active original real-mode DOS image has project addresses in this view')
    cs = int(native['registers']['cs'], 16)
    cache = native['address_state']['segments']['cs']
    ip, pc = int(native['instruction_pointer'], 16), int(native['linear_pc'], 16)
    if (int(cache['base'], 16) != cs * 16 or int(cache['limit'], 16) != 0xffff
            or not 0x500 <= pc < 0xa0000 or pc != cs * 16 + ip):
        return boundary('PC is outside ordinary unwrapped real-mode DOS memory')
    ranges = [row for row in mapping.get('live_ranges', [])
              if row['runtime_address'] <= pc < row['runtime_address'] + row['length']]
    if len(ranges) != 1:
        return boundary('PC is outside an unambiguous live range of the initial image')
    row = ranges[0]
    version_id = session.version['id']
    observed = deepcopy(mapping)
    binding = load_trace_binding(session.project, version_id, session.metadata)
    identity, derived = binding['identity'], binding['mapping']
    expected = identity['process']
    if (binding['capture_epoch'] != session._runtime_epoch
            or any(process.get(k) != expected[k] for k in ('psp_segment', 'parent_psp_segment', 'allocation'))
            or any(mapping.get(k) != derived[k] for k in ('runtime_base', 'static_base', 'module_size'))
            or row['project_address'] - row['runtime_address'] != derived['static_base'] - derived['runtime_base']):
        raise DebuggerError('Live DOS register mapping differs from the original load')
    # An AH=4Ah shrink can legitimately split the original MCB. Apply
    # the same complete chain, module and saved-stack checks as a restore.
    require_task(session)
    blocks = observe_mcbs(session._read, session._ready['first_mcb_segment'])
    child = identity['psp_segment']
    psp = session._read(child * 16, 0x32)
    if (type(psp) is not bytes or len(psp) != 0x32 or psp[:2] != b'\xcd\x20'
            or int.from_bytes(psp[0x16:0x18], 'little') != identity['parent_psp_segment']):
        raise DebuggerError('DOS register view lost the original PSP or parent')
    _verify_process_allocation(expected['allocation'], blocks, child, derived, psp, 'real')
    length = min(15, 0x10000 - ip, 0xa0000 - pc, row['runtime_address'] + row['length'] - pc,
                 derived['runtime_base'] + derived['module_size'] - pc)
    if length < 1 or pc < derived['runtime_base']:
        raise DebuggerError('Live DOS register range leaves the loaded module')
    raw = session._read(pc, length)
    if type(raw) is not bytes or len(raw) != length:
        raise DebuggerError('Incomplete stopped DOS instruction observation')
    if (session._process is not process or session.version['id'] != version_id
            or process.get('source_mapping') is not mapping or mapping != observed
            or any(process.get(k) != expected[k] for k in ('psp_segment', 'parent_psp_segment', 'allocation'))):
        raise DebuggerError('DOS instruction identity changed during register projection')
    return qualify_instruction(binding, pc, raw, segment=cs, offset=ip)


def dos_view(session, result):
    """Enrich an already projected bank under its original stopped control lock."""
    reader, revision = session._dos_control_reader, session.vm.session_revision
    reader.check()
    site = _project_site(session, result['native_result'])
    reader.check()
    if any(result[k] != value for k, value in revision.snapshot().items()):
        raise DebuggerError('DOS session revision changed during register projection')
    address = site.pop('project_address')
    return dict(result, cs=result['segments']['cs'], ip=result['instruction_pointer'],
                project_address=hex(address) if site['qualified'] else None,
                project_mapping=dict(site, capture_epoch=session._runtime_epoch))


def register_write_rpc(session, params):
    """Set one full general register on the original stopped DOS owner."""
    if (type(params) is not dict or set(params) != {'register', 'value'}
            or type(params['register']) is not str
            or params['register'] not in {name.upper() for name in _GENERAL}
            or type(params['value']) is not int or not 0 <= params['value'] < 1 << 32):
        raise ValueError('state.set_register requires one full general register and a 32-bit integer')
    name, value = params['register'].lower(), params['value']
    if 'v86_context' in session._process:
        raise ValueError('state.set_register requires an unpaged real-mode DOS process')
    before = register_rpc(session, {})
    vm, owner = session.vm, _owner(session)
    lifetime = session._runtime_lifetime()
    if (session.vm is not vm or _owner(session) != owner
            or lifetime['process_epoch'] != session._process['capture_epoch']):
        raise DebuggerError('state.set_register lost its original stopped owner')
    bank = before['native_result']['registers']
    native_name = 'r' + name[1:] if 'r' + name[1:] in bank else name
    original = int(bank[native_name], 16)
    try:
        native = session.write_registers({native_name: {'expected': original, 'value': value}})
        if projected_registers(native)['general'][name] != f'0x{value:08X}':
            raise DebuggerError('state.set_register native receipt differs')
        after = register_rpc(session, {})
        if (after['general'][name] != f'0x{value:08X}' or session.vm is not vm
                or _owner(session) != owner or session._runtime_lifetime() != lifetime):
            raise DebuggerError('state.set_register readback or owner changed')
        return dict(completed=True, session_id=after['session_id'],
                    state_revision=after['state_revision'],
                    state_revision_scope=after['state_revision_scope'],
                    register=name.upper(), value=value, before=before['general'][name],
                    after=after['general'][name], capture_epoch=lifetime['process_epoch'],
                    native_result=native)
    except BaseException as error:
        vm._fdisbull_control_quarantine = 'uncertain DOS register write'
        try:
            vm.close()
        except BaseException as cleanup:
            error.machine_cleanup_error = type(cleanup).__name__
        raise
