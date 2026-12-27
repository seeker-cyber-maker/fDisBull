"""Resolve explicit DOS source addresses against the currently stopped image."""
from contextlib import contextmanager
from copy import deepcopy

from .debug_errors import DebuggerError


def original_view(session):
    mapping = session._process.get('source_mapping') or {}
    return (mapping.get('live') is True and not any(getattr(session, key, None) for key in (
                '_layer_active', '_layer_exec', '_layer_ram_applied', '_dos_task_binding',
                '_dos_task_monitor', '_dos_task_views', '_le_source'))
            and not (getattr(session, '_dos_scheduler', None) or {}).get('enabled'))


def ordinary(session, native):
    if native['cpu_mode'] != 'real' or not original_view(session):
        return False
    cs = int(native['registers']['cs'], 16)
    cache = native['address_state']['segments']['cs']
    ip, pc = int(native['instruction_pointer'], 16), int(native['linear_pc'], 16)
    return (int(cache['base'], 16) == cs * 16 and int(cache['limit'], 16) == 0xffff
            and 0x500 <= pc < 0xa0000 and pc == cs * 16 + ip)


def containing_range(mapping, pc, size):
    ranges = [row for row in mapping.get('live_ranges', [])
              if row['runtime_address'] < pc + size and pc < row['runtime_address'] + row['length']]
    if (len(ranges) != 1 or pc < ranges[0]['runtime_address']
            or pc + size > ranges[0]['runtime_address'] + ranges[0]['length']):
        return None
    return ranges[0]


@contextmanager
def _owned_process(session, row=None):
    """Use the original loaded bytes only within a verified live DOS allocation."""
    from .qemu_dos_checkpoint import _verify_process_allocation
    from .qemu_dos_process import observe_mcbs
    from .qemu_dos_tasks import require_task
    from .qemu_trace_identity import load_trace_binding

    process = session._process
    mapping = process['source_mapping']
    version_id = session.version['id']
    observed = deepcopy(mapping)
    binding = load_trace_binding(session.project, version_id, session.metadata)
    identity, derived = binding['identity'], binding['mapping']
    expected = identity['process']
    if (binding['capture_epoch'] != session._runtime_epoch
            or any(process.get(k) != expected[k] for k in ('psp_segment', 'parent_psp_segment', 'allocation'))
            or any(mapping.get(k) != derived[k] for k in ('runtime_base', 'static_base', 'module_size'))
            or (row is not None and row['project_address'] - row['runtime_address']
                != derived['static_base'] - derived['runtime_base'])):
        raise DebuggerError('Live DOS source mapping differs from the original load')
    # An AH=4Ah shrink can legitimately split the original MCB. Apply
    # the same complete chain, module and saved-stack checks as a restore.
    require_task(session)
    blocks = observe_mcbs(session._read, session._ready['first_mcb_segment'])
    child = identity['psp_segment']
    psp = session._read(child * 16, 0x32)
    if (type(psp) is not bytes or len(psp) != 0x32 or psp[:2] != b'\xcd\x20'
            or int.from_bytes(psp[0x16:0x18], 'little') != identity['parent_psp_segment']):
        raise DebuggerError('DOS source view lost the original PSP or parent')
    _verify_process_allocation(expected['allocation'], blocks, child, derived, psp, 'real')
    def check():
        if (session._process is not process or session.version['id'] != version_id
                or not original_view(session) or session._runtime_epoch != binding['capture_epoch']
                or process.get('source_mapping') is not mapping or mapping != observed
                or any(process.get(k) != expected[k] for k in ('psp_segment', 'parent_psp_segment', 'allocation'))):
            raise DebuggerError('DOS image identity changed during source projection')

    # The MCB and PSP reads are themselves observable transport calls.
    check()
    yield binding, blocks
    check()


@contextmanager
def owned_image(session, row):
    with _owned_process(session, row) as (binding, _):
        yield binding


def child_allocations(session):
    """List direct PSP links, including resident blocks, independently of CS or DS."""
    from .qemu_register_rpc import register_rpc

    if not original_view(session):
        raise ValueError('Child allocation observation requires the original unlayered DOS image')
    revision = session.vm.session_revision
    before = revision.snapshot()
    registers = register_rpc(session, {})
    if (registers['cpu_mode'] != 'real' or registers['address_context']['paging_enabled'] is not False
            or not original_view(session)):
        raise ValueError('Child allocation observation requires an unpaged real-mode DOS image')
    children = []
    with _owned_process(session) as (binding, blocks):
        parent = binding['identity']['psp_segment']
        for block in blocks:
            child = block['segment']
            # A PSP occupies 16 paragraphs. Skip secondary blocks, free
            # storage, the parent itself and any block outside low RAM.
            if (child == parent or child != block['owner_psp'] or block['paragraphs'] < 16
                    or block['start'] < 0x500 or block['end'] > 0xa0000):
                continue
            data = session._read(block['start'], 0x18)
            if type(data) is not bytes or len(data) != 0x18:
                raise DebuggerError('Incomplete DOS child PSP observation')
            if data[:2] == b'\xcd\x20' and int.from_bytes(data[0x16:0x18], 'little') == parent:
                children.append(dict(psp_segment=child, parent_psp_segment=parent,
                                     mcb_segment=block['mcb_segment'], paragraphs=block['paragraphs']))
    if session.vm.session_revision is not revision or revision.snapshot() != before:
        raise DebuggerError('DOS control changed during child allocation observation')
    return dict(deepcopy(session._process), child_allocations=children,
                child_scope='Stopped direct PSP links, including possible residents. Execution status unknown.')


def project_site(session, native):
    """Prove one live instruction without another register observation."""
    from .qemu_trace_identity import qualify_instruction

    def boundary(reason):
        return dict(qualified=False, project_address=None, reason=reason)

    if not ordinary(session, native):
        return boundary('Only an active original real-mode DOS image has project addresses in this view')
    cs = int(native['registers']['cs'], 16)
    ip, pc = int(native['instruction_pointer'], 16), int(native['linear_pc'], 16)
    mapping = session._process['source_mapping']
    row = containing_range(mapping, pc, 1)
    if row is None:
        return boundary('PC is outside an unambiguous live range of the initial image')
    with owned_image(session, row) as binding:
        derived = binding['mapping']
        length = min(15, 0x10000 - ip, 0xa0000 - pc, row['runtime_address'] + row['length'] - pc,
                     derived['runtime_base'] + derived['module_size'] - pc)
        if length < 1 or pc < derived['runtime_base']:
            raise DebuggerError('Live DOS register range leaves the loaded module')
        raw = session._read(pc, length)
        if type(raw) is not bytes or len(raw) != length:
            raise DebuggerError('Incomplete stopped DOS instruction observation')
        site = qualify_instruction(binding, pc, raw, segment=cs, offset=ip)
        if site['qualified'] and containing_range(mapping, pc, site['instruction_size']) is not row:
            return boundary('Stopped DOS instruction crosses an ambiguous live range')
        return site


def read_memory(session, params):
    """Translate one stopped read, retaining the same bytes on either public route."""
    from .qemu_memory_rpc import memory_rpc
    linear, selector = session.project._dos_parse_address(params['address'], params['cs'])
    size = params['length']
    if type(size) is not int or not 1 <= size <= 65536:
        raise ValueError('DOS project memory requires a length from 1 to 65536')
    if selector is not None and linear - selector * 16 + size > 0x10000:
        raise ValueError('Static DOS read would wrap its 16-bit offset')
    if not original_view(session) or session._process.get('v86_context'):
        raise ValueError('Static memory requires the live unlayered real-mode DOS image')
    mapping = session._process['source_mapping']
    before = deepcopy(mapping)
    offset = linear - mapping['static_base']
    address = mapping['runtime_base'] + offset
    row = containing_range(mapping, address, size)
    if (row is None or not 0 <= offset < offset + size <= mapping['module_size']
            or not 0x500 <= address < address + size <= 0xa0000):
        raise ValueError('Static DOS read must fit one current range of the original image')

    @contextmanager
    def verify(stopped):
        # The CPU may be in the BIOS while the selected DOS image is still
        # live. Resolve the requested data interval independently of its PC.
        if (stopped['observation_cpu_mode'] != 'real'
                or stopped['observation_address_context']['paging_enabled'] is not False
                or not original_view(session) or session._process.get('source_mapping') is not mapping
                or mapping != before or containing_range(mapping, address, size) is not row):
            raise DebuggerError('Static DOS read lost the original image before verification')
        with owned_image(session, row):
            yield

    request = dict(address=dict(space='linear', offset=f'0x{address:08X}'), length=size)
    result = memory_rpc(session, request, source_scope=verify)
    return dict(result, project_address=hex(linear), address_view='static', hex=result['native_result']['hex'])


def prepare_point(session, params):
    """Plan one address. Defer native proof until after admission callbacks."""
    from .dos_views import _context
    from .qemu_register_rpc import register_rpc
    from .qemu_trace_identity import qualify_instruction

    address, cs, access = params['address'], params['cs'], params['access']
    length, once = params['length'], params['once']
    if (type(access) is not str or access not in ('x', 'r', 'w', 'rw') or type(once) is not bool
            or once and access != 'x' or type(length) is not int or not 1 <= length <= 256
            or access == 'x' and length != 1):
        raise ValueError('Use an execution point or a persistent data range from 1 to 256 bytes')
    linear, selector = session.project._dos_parse_address(address, cs)
    mapping = session._process['source_mapping']
    delta = mapping['runtime_base'] - mapping['static_base']
    pc = linear + delta
    size = length
    fields = dict(run=session.run_id, version=session.version['id'], project_address=hex(linear),
                  bytes_verified=False, view='static')
    if access == 'x':
        rows = session.project.disassembly(address=address, cs=cs, version=session.version['id'], lines=1)['instructions']
        if not rows or int(rows[0]['address'], 16) != linear:
            raise ValueError('Analyze this address before setting a disassembly breakpoint')
        instruction = rows[0]
        size = instruction['size']
        if selector is None:
            selector = instruction['cs']
        segment = selector + delta // 16
        offset = linear - selector * 16
        if (delta % 16 or not 0 <= segment <= 0xffff or not 1 <= size <= 15
                or not 0 <= offset <= 0x10000-size or pc != segment*16 + offset):
            raise ValueError('Project breakpoint translation would wrap the segment')
        runtime = dict(space='segmented', segment=f'0x{segment:04X}', offset=f'0x{offset:08X}')
    else:
        runtime = dict(space='linear', offset=f'0x{pc:08X}')
    row = containing_range(mapping, pc, size)
    if (row is None or not 0x500 <= pc < pc+size <= 0xa0000
            or not mapping['runtime_base'] <= pc < pc+size <= mapping['runtime_base'] + mapping['module_size']):
        raise ValueError('Entire breakpoint must be within one live range of the original DOS image')

    def verify():
        # Run with the original machine lock, immediately before insertion.
        native = register_rpc(session, {})['native_result']
        if not ordinary(session, native):
            raise ValueError('Static breakpoints require an ordinary unlayered real-mode DOS child')
        with owned_image(session, row) as binding:
            if access == 'x':
                raw = session._read(pc, size)
                site = qualify_instruction(binding, pc, raw, segment=segment, offset=offset)
                if (not site['qualified'] or site['project_address'] != linear or site['instruction_size'] != size
                        or site['context'] != f'real:{selector:04x}' or instruction['cs'] != selector
                        or instruction['context'] != _context(selector)):
                    raise DebuggerError('Runtime code differs from the selected original DOS instruction')
                fields.update(project_cs=f'0x{selector:04X}', instruction_context=instruction['context'],
                              runtime_bytes=raw.hex(), bytes_verified=True)

    return pc, runtime, fields, verify
