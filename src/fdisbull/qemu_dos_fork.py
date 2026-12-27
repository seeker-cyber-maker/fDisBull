"""Create a child save in a private, stopped real-mode COM/MZ process."""
from copy import deepcopy
import time

from . import debug_state, qemu_dos_checkpoint as checkpoint
from .external_files import _file_name
from .qemu_dos_control_rpc import _StoppedReader
from .qemu_execution_rpc import _locked, _owner


_GPRS = frozenset(('eax', 'ebx', 'ecx', 'edx', 'esi', 'edi', 'ebp'))


def _plan(project, memory, registers):
    """Resolve project coordinates, including segment aliases, before boot."""
    if type(memory) is not list or len(memory) > 64 or type(registers) is not dict:
        raise ValueError('State edits require at most 64 memory edits and a register mapping')
    if not memory and not registers:
        raise ValueError('A state fork requires at least one explicit edit')
    if registers.keys() - _GPRS:
        raise ValueError('QEMU DOS state forks accept only 32-bit general registers other than ESP')
    debug_state.validate_edits(memory, registers)
    edits = []
    for item in memory:
        address, _ = project._dos_parse_address(item['address'], item.get('cs'))
        size = len(item['expected_hex']) // 2
        if any(address < x['end'] and x['start'] < address + size for x in edits):
            raise ValueError('State memory edit ranges overlap')
        edits.append(dict(start=address, end=address + size, before=item['expected_hex'].lower(),
                          after=item['data_hex'].lower()))
    return edits, {name: (debug_state.integer(change['expected']), debug_state.integer(change['value']))
                   for name, change in registers.items()}


def _map(plan, registers, process):
    """Use only the fully verified module extent of this restored process."""
    state = registers['address_state']
    if (process.get('state') != 'active' or process.get('v86_context')
            or registers.get('cpu_mode') != 'real' or state.get('cpu_mode') != 'real'
            or state.get('code_bits') != 16 or state.get('paging') is not False
            or state.get('register_context_match') is not True or state.get('machine_vcpus') != 1):
        raise ValueError('QEMU DOS state forks require one observed unpaged real-mode process')
    mapping = process['source_mapping']
    base, size, static = (mapping[k] for k in ('runtime_base', 'module_size', 'static_base'))
    extent = dict(runtime_address=base, project_address=static, length=size)
    if (mapping.get('live') is not True or mapping.get('live_ranges') != [extent]
            or not 0 <= base < base + size <= 0xa0000 or registers.get('linear_pc') is None
            or not base <= int(registers['linear_pc'], 16) < base + size):
        raise ValueError('State fork requires a live conventional DOS module with its CPU inside it')
    memory, changes = plan
    rows = []
    for item in memory:
        if not static <= item['start'] < item['end'] <= static + size:
            raise ValueError('State edit is outside the verified DOS module')
        rows.append(dict(item, physical=base + item['start'] - static))
    native, evidence = {}, []
    values = registers['registers']
    for name, (expected, value) in changes.items():
        wide = 'r' + name[1:]
        key = wide if wide in values else name
        if values.get(key) is None:
            raise ValueError('State register unavailable: ' + name)
        full = int(values[key], 16)
        if (full & 0xffffffff) != expected:
            raise ValueError('State register edit expected value mismatch: ' + name)
        native[key] = dict(expected=full, value=(full & ~0xffffffff) | value)
        evidence.append(dict(register=name, before=hex(expected), after=hex(value), verified=True))
    return rows, native, evidence


def _read(session, row):
    return session.memory(row['physical'], length=row['end'] - row['start'], space='physical')['hex']


def _apply(session, plan, before, check):
    rows, native, changed = _map(plan, before, session._process)
    for row in rows:
        check()
        if _read(session, row) != row['before']:
            raise ValueError('State memory edit expected bytes mismatch at ' + hex(row['start']))
    # All expectations have passed. The ordinary stopped-machine APIs repeat
    # their guards at dispatch and verify the native readbacks.
    for row in rows:
        check()
        session.write_memory(row['physical'], row['after'], expected_hex=row['before'], space='physical')
    if native:
        check()
        session.write_registers(native)
    check()
    after = session.registers()
    expected = deepcopy(before)
    for name, item in native.items():
        if int(after['registers'][name], 16) != item['value']:
            raise ValueError('State register edit readback mismatch')
        expected['registers'][name] = after['registers'][name]
    if after != expected:
        raise ValueError('An unrelated register or CPU context changed during the state fork')
    evidence = []
    for row in rows:
        check()
        if _read(session, row) != row['after']:
            raise ValueError('State memory edit readback mismatch')
        evidence.append(dict(project_address=hex(row['start']), physical_address=hex(row['physical']),
                             before_hex=row['before'], after_hex=row['after'], verified=True))
    return dict(memory=evidence, registers=changed), after


@checkpoint.process_save_operation
def _capture(session, parent, plan, name, stopped):
    checkpoint._preflight(session)
    if getattr(session, '_dos_save_witness', None):
        raise ValueError('State forks cannot edit a process with an active DOS save witness')
    if any(getattr(session, field, None) for field in (
            '_dos_task_monitor', '_dos_task_binding', '_dos_task_views', '_layer_active', '_qemu_hooks')):
        raise ValueError('State forks require a plain DOS process without tasks, layers or hooks')
    controls = checkpoint.capture_controls(session)
    if controls['breakpoints'] or controls['pending_hook'] is not None:
        raise ValueError('State forks require a DOS process without user breakpoints or pending hooks')
    before, _, _ = checkpoint._verify_process(session, session._process, checkpoint._origin(session))
    virtual = session.vm.machine_configuration['clock_profile']['profile'] == 'virtual'
    ns = session.clock_observe()['virtual_ns'] if virtual else None
    edits, after = _apply(session, plan, before, stopped.stopped)
    stopped.stopped()
    proof = dict(parent_artifact=parent['artifact'], parent_sha256=parent['sha256'], edits=edits,
                 guest_execution_during_edits=False, linear_pc=before['linear_pc'], virtual_ns=ns)
    child = checkpoint.capture_process_state(session, name=name, derivation=proof)
    stopped.stopped()
    if (session.registers() != after or (virtual and session.clock_observe()['virtual_ns'] != ns)
            or checkpoint.capture_controls(session) != controls):
        raise ValueError('State fork did not preserve the stopped CPU, clock or controls')
    return child


def fork(project, parent, executable, game_dir, *, name, memory, registers, boot_timeout_ms, options):
    """Use a fresh owner and publish only after successful capture and shutdown."""
    if project.db.in_transaction:
        raise ValueError('State fork requires a project outside a caller-owned transaction')
    _file_name(name)
    fmt = parent.get('metadata', {}).get('format')
    if fmt not in checkpoint.PROCESS_FORMATS:
        raise ValueError('QEMU DOS state forks require a full native COM/MZ process checkpoint')
    if options.get('dos_file_mode', 'checkpointed') != 'checkpointed':
        raise ValueError('State forks support checkpointed DOS files only')
    if bool(options.get('dos_boot_image')) == bool(options.get('freedos_runtime')):
        raise ValueError('Supply exactly one original DOS boot image or FreeDOS runtime')
    workspace = any(k in options for k in ('dos_file_mode', 'dos_directory', 'freedos_runtime'))
    if (fmt == checkpoint.WORKSPACE_FORMAT) != workspace:
        raise ValueError('State fork requires the original DOS file mode')
    if parent.get('disk_read_profile') != options.get('qemu_disk_read_profile'):
        raise ValueError('State fork requires the original disk read profile')
    if any(not options.get(key) for key in ('dos_mcopy', 'qemu_firmware', 'qemu_checkpoint_tool')):
        raise ValueError('State fork requires mcopy, firmware and qemu-img')
    if type(boot_timeout_ms) is not int or not 1 <= boot_timeout_ms <= 600000:
        raise ValueError('State fork timeout must be 1..600000 ms')
    plan = _plan(project, memory, registers)
    end = time.monotonic() + boot_timeout_ms / 1000

    def remaining():
        ms = int((end - time.monotonic()) * 1000)
        if ms < 1:
            raise TimeoutError('DOS state fork deadline expired')
        return ms

    with project.debugger(executable, game_dir, backend='qemu-dos', version=parent['version'],
                          boot_timeout_ms=remaining(), **options) as session:
        restored = session.call('state.load', dict(session_id=session.session_id, artifact=parent['artifact'],
                                sha256=parent['sha256'], timeout_ms=remaining()))
        if (restored.get('source_binding_restored') is not True or restored.get('completed') is not True
                or restored['artifact'] != parent['artifact'] or restored['sha256'] != parent['sha256']):
            raise ValueError('DOS state fork failed to establish its original source and parent')
        vm, owner = session.vm, _owner(session)
        with _locked(session, vm, owner, end):
            stopped = _StoppedReader(session, vm, owner, end)
            stopped.stopped()
            child = _capture(session, parent, plan, name, stopped)
            stopped.check()
        run = session.run_id
    if vm.process.poll() is None:
        raise ValueError('State fork still owns a live process')
    return _publish(project, parent, run, name, child, remaining)


def _publish(project, parent, run, name, child, remaining):
    """Recheck the source and destination within the same write transaction."""
    remaining()
    with project.transaction(True):
        if project.debug_state_info(parent['artifact']) != parent:
            raise ValueError('Parent checkpoint changed before publishing the fork')
        remaining()
        result = project._debug_artifact(run, name, 'state', child['data'], child['metadata'])
        stored = project.debug_state_info(result['artifact'])
        if (result['sha256'] != child['sha256'] or stored['sha256'] != child['sha256']
                or stored['metadata'] != child['metadata'] or stored['version'] != parent['version']):
            raise ValueError('State fork publication mismatch')
        remaining()
    return result
