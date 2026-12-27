"""Portable private DOS process snapshots and their host control state."""
from __future__ import annotations

from copy import deepcopy
from functools import wraps
import hashlib
import io
import json
from pathlib import Path
import re
import select
import tempfile
import time
import zipfile

from .debug_errors import DebuggerError
from .qemu_checkpoint import snapshot_job, validate_qcow_header
from .qemu_checkpoint_controls import capture_controls, restore_controls
from .qemu_cpu_undo_guard import full_load

FORMAT = 'fdisbull-qemu-dos-process-qcow2-v2'
WORKSPACE_FORMAT = 'fdisbull-qemu-dos-workspace-qcow2-v1'
PROCESS_FORMATS = frozenset((FORMAT, WORKSPACE_FORMAT))


def _checkpoint_remaining(session, maximum=30000):
    owner = session.vm
    values = [getattr(session, '_rpc_deadline', None), getattr(session, '_deadline', None),
              getattr(owner, 'operation_deadline', None),
              *(getattr(channel, 'operation_deadline', None) for channel in
                (getattr(owner, 'qmp', None), getattr(owner, 'gdb', None)) if channel is not None)]
    bounds = [value for value in values if value is not None]
    if not bounds:
        return maximum
    remaining = int((min(bounds) - time.monotonic()) * 1000)
    if remaining < 1:
        raise TimeoutError('DOS checkpoint inherited deadline expired')
    return min(maximum, remaining)


def _retain_result(error, result):
    if result is not None:
        if getattr(error, 'result', None) is None:
            error.result = result
        elif error.result is not result:
            error.checkpoint_result = result


def _retain_effect(error, result, effect):
    """Retain the canonical result and a bounded reference for direct clients."""
    _retain_result(error, result)
    if not isinstance(result, dict):
        return
    artifact, digest = result.get('artifact'), result.get('sha256')
    if (type(artifact) is str and re.fullmatch('[0-9a-f]{32}', artifact)
            and type(digest) is str and re.fullmatch('[0-9a-f]{64}', digest)):
        error._dos_checkpoint_effect = (effect, artifact, digest)


def _close_failed(session, error, owner=None):
    owner = session.vm if owner is None else owner
    try:
        if session.vm is owner:
            session.close()
        else:
            owner.close()
    except BaseException as cleanup:
        error.machine_cleanup_error = type(cleanup).__name__


def process_save_operation(function):
    """Carry a composed save's deadline without replacing the owned machine.

    Direct calls with no parent retain their existing checkpoint contract.
    A script/history parent must also bound lock admission and every native
    transport, and must never leak its temporary limits into the next call.
    """
    @wraps(function)
    def invoke(session, *args, **kwargs):
        from .qemu_machine import machine_operation, _machine_operation_guard
        incoming = getattr(session, '_rpc_deadline', None)
        if incoming is None or COMMAND not in getattr(session.vm, 'qmp_commands', ()):
            return machine_operation(function)(session, *args, **kwargs)
        owner, lock = session.vm, session.vm.lock
        bounds = [incoming, getattr(session, '_deadline', None), owner.operation_deadline,
                  *(getattr(channel, 'operation_deadline', None)
                    for channel in (owner.qmp, owner.gdb) if channel is not None)]
        deadline = min(value for value in bounds if value is not None)
        wait = min(10., deadline - time.monotonic())
        if wait <= 0 or not lock.acquire(timeout=wait):
            raise TimeoutError('DOS checkpoint deadline expired waiting for the machine')
        previous_session = getattr(session, '_deadline', None)
        previous_owner = owner.operation_deadline
        channels = [(channel, getattr(channel, 'operation_deadline', None))
                    for channel in (owner.qmp, owner.gdb) if channel is not None]
        try:
            if session.vm is not owner or owner.lock is not lock:
                raise ValueError('Machine owner changed before checkpoint save admission')
            deadline = min(value for value in [deadline, previous_session, previous_owner,
                           *[old for _, old in channels]] if value is not None)
            if time.monotonic() >= deadline:
                raise TimeoutError('DOS checkpoint deadline expired before save admission')
            session._set_deadline(deadline)
            _machine_operation_guard(owner, function.__name__, args, kwargs)
            result = function(session, *args, **kwargs)
            if session.vm is not owner:
                error = ValueError('Checkpoint save changed its machine owner')
                _retain_effect(error, result, 'artifact_persisted')
                _close_failed(session, error, owner)
                raise error
            try:
                _checkpoint_remaining(session)
            except TimeoutError as error:
                _retain_effect(error, result, 'artifact_persisted')
                _close_failed(session, error, owner)
                raise
            return result
        except BaseException as error:
            if (not getattr(error, '_dos_checkpoint_effect', None)
                    and any(channel is not None and hasattr(channel, 'socket') and channel.socket is None
                            for channel, _ in channels)):
                _close_failed(session, error, owner)
            raise
        finally:
            if session.vm is owner:
                session._deadline = previous_session
            owner.operation_deadline = previous_owner
            for channel, previous in channels:
                channel.operation_deadline = previous
            if owner.gdb is not None and not any(owner.gdb is channel for channel, _ in channels):
                owner.gdb.operation_deadline = previous_owner
            lock.release()
    return invoke


def check_derivation(bundle, metadata):
    # Ordinary archives have neither entry. A fork's public provenance must
    # be the same JSON value as the one bound into the archive digest.
    if 'derivation' in bundle or 'derivation' in metadata:
        if (not isinstance(bundle.get('derivation'), dict)
                or _json(metadata.get('derivation')) != _json(bundle['derivation'])):
            raise ValueError('DOS process checkpoint derivation differs from its archive')


def checkpoint_format(session):
    return WORKSPACE_FORMAT if getattr(session, '_dos_workspace_enabled', False) else FORMAT
COMMAND = 'x-fdisbull-dos-checkpoint-status'
MAX_STATE = 128 * 1024 * 1024
MAX_SIDECAR = 64 * 1024 * 1024
FRAME_STATE_DELTA_REF_FORMAT = 'fdisbull-qemu-frame-state-1'
_CURRENT_TASK = object()


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def process_mapping_digest(metadata):
    """Bind the two launch fields replaced by a full DOS process restore."""
    return _sha(_json({key: metadata[key] for key in ('checkpoint_restore', 'process_disk')
                       if key in metadata}))


def _source(session):
    with session._checkpoint_source.open('rb') as stream:
        data = stream.read(64 * 1024 * 1024 + 1)
    if len(data) > 64 * 1024 * 1024 or _sha(data) != session.metadata['source_sha256']:
        raise ValueError('Process checkpoint source identity changed')
    return data


def disk_read_hint(machine, metadata=None):
    """Project only the admitted non-default mode. Older listings lack it."""
    if type(machine) is not dict:
        raise ValueError('Invalid checkpoint machine configuration')
    hint = {}
    if 'disk_read_profile' in machine:
        clock = machine.get('clock_profile')
        if (machine['disk_read_profile'] != 'sync-pio'
                or type(clock) is not dict or clock.get('profile') != 'virtual'
                or type(clock.get('shift')) is not int or clock['shift'] != 7
                or clock.get('tcg_thread') != 'single'
                or clock.get('align') is not False or clock.get('sleep') is not False
                or type(clock.get('vcpus')) is not int or clock['vcpus'] != 1
                or type(machine.get('cpus')) is not int or machine['cpus'] != 1
                or machine.get('boot_device') != 'ide'
                or machine.get('disk') != 'private-standalone-qcow2'
                or machine.get('firmware') != 'explicit-directory'):
            raise ValueError('Invalid checkpoint disk read profile or machine configuration')
        hint['disk_read_profile'] = 'sync-pio'
    if metadata is not None and 'disk_read_profile' in metadata:
        if hint != {'disk_read_profile': metadata['disk_read_profile']}:
            raise ValueError('Checkpoint disk read profile differs from machine configuration')
    return hint


def _compatibility(session):
    inputs = session.vm.inputs
    machine = deepcopy(session.vm.machine_configuration)
    # Native admissions are observations of one live owner. The immutable
    # launch profiles and hashed executable/firmware identify compatibility.
    for key in tuple(machine):
        if key.startswith('native_') and key.endswith('_admission'):
            del machine[key]
    profile = session.guest_profile
    result = dict(
        inputs={key: {field: value[field] for field in ('sha256', 'version') if field in value}
                for key, value in inputs.items() if key != 'boot_image'},
        machine=machine,
        guest_profile=dict(profile=profile['profile'], schema=profile['schema'],
            machine=profile['machine'], profile_sha256=profile['profile_sha256'],
            boot_image={key: profile['boot_image'][key] for key in ('size', 'sha256')}),
        disk_size=session.vm.checkpoint_virtual_size)
    workspace = getattr(session, '_workspace_launch_identity', None)
    if workspace is not None:
        # The pinned directory is snapshot data, not a runtime compatibility
        # requirement. Full restore may recover it after host files change.
        result['guest_profile']['boot_image'] = deepcopy(workspace['runtime']['files']['system.img']
            if 'files' in workspace['runtime'] else workspace['runtime'])
        result['guest_profile']['profile_sha256'] = _sha(_json(dict(
            profile=profile['profile'], machine=profile['machine'], workspace=workspace)))
        result['workspace'] = deepcopy(workspace)
    return result


def _preflight(session):
    from .qemu_checkpoint_controls import require_persistent_points
    require_persistent_points(getattr(session, 'breakpoints', {}).values())
    from .qemu_video_control import require_no_video_frame_fence
    require_no_video_frame_fence(session.vm, 'DOS checkpointing')
    from .qemu_step_over import require_no_step_over
    require_no_step_over(session.vm, 'DOS checkpointing')
    from .qemu_input import require_released_machine_input
    from .qemu_instrumented_checkpoint import preflight
    if (session.closed or session.vm.checkpoint_disk is None
            or session._checkpoint_launch['checkpoint_tool'] is None):
        raise ValueError('DOS process checkpoints are not enabled')
    from .qemu_image import verify
    verify(session.vm)
    if session.project.db.in_transaction:
        raise ValueError('Checkpoint requires a project outside a caller-owned transaction')
    if COMMAND not in session.vm.qmp_commands:
        raise ValueError('Mid-program checkpoints require the native DOS checkpoint extension')
    session._stopped()
    if getattr(session.vm, '_active_frame_fence', None) is not None:
        raise ValueError('Resolve the native renderer-frame fence before checkpointing')
    require_released_machine_input(session.vm)
    preflight(session)
    frame_keys = getattr(session, '_frame_keys_checkpoint_preflight', None)
    if frame_keys is not None:
        frame_keys()
    hint = disk_read_hint(session.vm.machine_configuration)
    if hint.get('disk_read_profile') != session._checkpoint_launch.get('disk_read_profile'):
        raise ValueError('Checkpoint disk read profile differs from launch configuration')


def _serial_idle(session, vm=None, channel=None):
    vm = session.vm if vm is None else vm
    channel = session._channel if channel is None else channel
    if session._serial_buffer:
        raise ValueError('Process checkpoint requires a drained helper channel')
    reader = getattr(channel, 'reader', channel)
    result = vm.qmp.call(COMMAND)
    required = dict(iobase=0x2f8, index=1, **{'tx-idle': True, 'rx-empty': True})
    if (not isinstance(result, dict)
            or any(type(result.get(key)) is not type(value) or result[key] != value
                   for key, value in required.items())
            or result.get('tx-fifo-bytes') != 0 or result.get('rx-fifo-bytes') != 0
            or result.get('tsr-retry') != 0):
        raise ValueError('Process checkpoint requires an idle native COM2 UART')
    if select.select([reader], [], [], 0)[0]:
        raise ValueError('Process checkpoint requires a drained helper channel')
    return result


def _read(vm, address, length):
    remote = vm.debugger()
    parts = []
    for offset in range(0, length, 65536):
        parts.append(remote.memory(address + offset, min(65536, length - offset), space='virtual'))
    return b''.join(parts)


def _origin(session):
    from .dos_launch import guest_name
    return dict(
        nonce=session._nonce.hex(), ready=session._ready_bytes.hex(),
        command_tail=session._tail.hex(),
        target=getattr(session, '_workspace_target', None) or session.guest_profile['machine']['boot_drive'] + '\\' +
               guest_name(session.project.meta['filename'], session.metadata['source_sha256'],
                          session.project.meta['format']),
        helper_sha256=_sha(session._helper), vectors_before=session._vectors_before.hex(),
        process_disk=deepcopy(session.metadata['process_disk']))


def _decode_origin(session, origin):
    helper_api = session._helper_module() if hasattr(session, '_helper_module') else None
    from .dos_process_helper import build_loader, parse_report
    if helper_api is not None:
        build_loader, parse_report = helper_api.build_loader, helper_api.parse_report
    try:
        nonce = bytes.fromhex(origin['nonce'])
        ready_bytes = bytes.fromhex(origin['ready'])
        tail = bytes.fromhex(origin['command_tail'])
        vectors = bytes.fromhex(origin['vectors_before'])
        helper = build_loader(origin['target'], tail, nonce)
        ready = parse_report(ready_bytes, nonce)
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError('Invalid checkpoint DOS helper identity') from error
    if (len(vectors) != 1024 or ready['type'] != 'ready'
            or _sha(helper) != origin['helper_sha256'] or tail != session._tail):
        raise ValueError('Checkpoint DOS helper or command tail differs')
    expected_target = _origin(session)['target']
    if origin['target'] != expected_target:
        raise ValueError('Checkpoint DOS target differs from the selected source')
    return nonce, ready_bytes, tail, vectors, helper, ready


def _mcb_snapshot_valid(block):
    if not isinstance(block, dict):
        return False
    integer_fields = ('mcb_segment', 'segment', 'owner_psp', 'paragraphs', 'start', 'end')
    if any(type(block.get(key)) is not int for key in integer_fields):
        return False
    if type(block.get('terminal')) is not bool:
        return False
    mcb = block['mcb_segment']
    paragraphs = block['paragraphs']
    return (1 <= mcb < 0xffff and 0 <= block['owner_psp'] <= 0xffff
            and paragraphs >= 0 and block['segment'] == mcb + 1
            and block['start'] == (mcb + 1) * 16
            and block['end'] == (mcb + paragraphs + 1) * 16
            and block['end'] <= 0x100000)


def _verify_process_allocation(allocation, blocks, process_psp, mapping, psp, cpu_mode):
    """Validate stable primary MCB identity and live source/stack containment."""
    if not _mcb_snapshot_valid(allocation):
        raise ValueError('Recorded DOS process allocation is malformed')
    if (not isinstance(blocks, list) or not blocks
            or any(not _mcb_snapshot_valid(block) for block in blocks)
            or not blocks[-1]['terminal']
            or any(block['terminal'] for block in blocks[:-1])
            or any(left['mcb_segment'] + left['paragraphs'] + 1 != right['mcb_segment']
                   for left, right in zip(blocks, blocks[1:]))):
        raise ValueError('Observed DOS MCB chain is malformed')
    matches = [block for block in blocks if block['mcb_segment'] == allocation['mcb_segment']]
    if len(matches) != 1:
        raise ValueError('DOS process primary MCB is missing or duplicated in the observed chain')
    current = matches[0]
    if (current['segment'] != allocation['segment']
            or current['start'] != allocation['start']
            or current['owner_psp'] != process_psp
            or allocation['owner_psp'] != process_psp):
        raise ValueError('DOS process primary MCB identity or owner changed')

    changed = current != allocation
    if changed:
        # DOS AH=4Ah may split an owned allocation in place. Accept only a
        # real-mode monotonic shrink; observe_mcbs has already verified the
        # resulting M/Z chain, including any successor allocation.
        if (cpu_mode != 'real'
                or current['paragraphs'] >= allocation['paragraphs']
                or current['end'] >= allocation['end']):
            raise ValueError('DOS process allocation changed outside an in-place real-mode shrink')
    else:
        startup_stack = mapping.get('stack_linear')
        if type(startup_stack) is not int or not current['start'] <= startup_stack <= current['end']:
            raise ValueError('Recorded startup stack is outside the process allocation')

    start = mapping.get('runtime_base')
    module_size = mapping.get('module_size')
    if (type(start) is not int or type(module_size) is not int or module_size <= 0
            or not current['start'] <= start < start + module_size <= current['end']):
        raise ValueError('Checkpoint source extent is outside the current process allocation')
    if changed:
        if not isinstance(psp, bytes) or len(psp) < 0x32 or psp[:2] != b'\xcd\x20':
            raise ValueError('DOS process PSP is invalid for saved-stack validation')
        stack_offset = int.from_bytes(psp[0x2e:0x30], 'little')
        stack_segment = int.from_bytes(psp[0x30:0x32], 'little')
        stack_linear = stack_segment * 16 + stack_offset
        if not current['start'] <= stack_linear <= stack_linear + 18 <= current['end']:
            raise ValueError('Saved DOS return stack frame is outside the current process allocation')
    return current


def _verify_process(session, process, origin, vm=None, memory=None, task_binding=_CURRENT_TASK,
                    private_views=_CURRENT_TASK):
    from .qemu_dos_process import observe_mcbs, relocated_source
    vm = session.vm if vm is None else vm
    task_binding = getattr(session, '_dos_task_binding', None) if task_binding is _CURRENT_TASK else task_binding
    private_views = getattr(session,'_dos_task_views',{}) if private_views is _CURRENT_TASK else private_views
    if task_binding is not None:
        from .qemu_dos_tasks import observe_task
        if task_binding.get('process_nonce') != origin.get('nonce'):
            raise ValueError('Task binding differs from the checkpoint DOS helper lifetime')
        task = observe_task(session, task_binding, vm=vm)
        if task['matches_binding'] is not True:
            raise ValueError('Selected native DOS task differs from the bound task lifetime')
    nonce, raw, tail, vectors, helper, ready = _decode_origin(session, origin)
    context = session if vm is session.vm else vm.context
    registers = context.registers()
    state = registers['address_state']
    if (registers['cpu_mode'] not in ('real', 'protected', 'v86')
            or state.get('register_context_match') is not True or state.get('machine_vcpus') != 1):
        raise ValueError('DOS process checkpoints require one observed supported CPU context')
    if registers['cpu_mode'] == 'real' and state.get('paging') is not False:
        raise ValueError('Real-mode DOS process checkpoints require unpaged execution')
    if (process.get('state') != 'active' or process.get('machine_closed')
            or process['psp_segment'] != ready['child_psp']
            or process['parent_psp_segment'] != ready['helper_psp']):
        raise ValueError('Checkpoint does not identify an active owned DOS process')
    space = None
    private_read = None
    if private_views and task_binding is not None:
        from .qemu_dos_task_views import private_reader, _observe
        row = private_views.get(task_binding['task_id'])
        if row is None or row['retired']:
            raise ValueError('Selected process lacks a live private task view')
        if vm is session.vm and getattr(session,'_dos_task_monitor',None):
            _observe(session,row)
        private_read = private_reader(vm,task_binding,row['generation'])
    if registers['cpu_mode'] != 'real':
        from .qemu_dos_address_space import DosAddressSpace
        space = DosAddressSpace(vm, registers, task_binding=task_binding,private_read=private_read)
    read = ((lambda address, length: _read(vm, address, length)) if private_read is None else private_read) if space is None else space.read
    blocks = observe_mcbs(read, ready['first_mcb_segment'])
    allocation = process['allocation']
    helper_block = next((block for block in blocks if block['segment'] == ready['helper_psp']
                         and block['owner_psp'] == ready['helper_psp']), None)
    if helper_block is None:
        raise ValueError('DOS helper no longer owns its allocation')
    psp = read(process['psp_segment'] * 16, 256)
    if (psp[:2] != b'\xcd\x20' or int.from_bytes(psp[0x16:0x18], 'little') != ready['helper_psp']
            or psp[0x80:0x82 + len(tail)] != bytes([len(tail)]) + tail + b'\r'):
        raise ValueError('DOS process PSP, parent or command tail changed')
    original, mapping = relocated_source(_source(session), session.dos, session.project.meta['format'], ready)
    _verify_process_allocation(allocation, blocks, process['psp_segment'],
                               mapping, psp, registers['cpu_mode'])
    recorded = process['source_mapping']
    if (any(recorded.get(key) != value for key, value in mapping.items())
            or recorded.get('source_sha256') != session.metadata['source_sha256']
            or recorded.get('expected_module_sha256') != _sha(original)
            or not recorded.get('live')):
        raise ValueError('Checkpoint source mapping differs from its DOS relocation identity')
    start = mapping['runtime_base']
    if space is not None:
        pc = registers.get('linear_pc')
        if pc is None or not start <= int(pc, 16) < start + len(original):
            raise ValueError('Protected DOS ownership requires the selected CPU inside its source module')
    expected_ranges = [dict(runtime_address=start, project_address=mapping['static_base'], length=len(original))]
    if recorded.get('live_ranges') != expected_ranges:
        raise ValueError('Checkpoint source lifetime ranges differ')
    if read(ready['helper_segment'] * 16 + ready['report_offset'], len(raw)) != raw:
        raise ValueError('Checkpoint helper READY identity changed')
    from .dos_process_helper import loader_code_ranges
    if hasattr(session, '_helper_module'):
        loader_code_ranges = session._helper_module().loader_code_ranges
    for first, last in loader_code_ranges():
        address = ready['helper_segment'] * 16 + 0x100 + first
        if read(address, last - first) != helper[first:last]:
            raise ValueError('Checkpoint helper executable code changed')
    for key in ('ready_wait_ip', 'exit_wait_ip'):
        offset = ready[key]
        if read(ready['helper_segment'] * 16 + offset, 4) != helper[offset-0x100:offset-0x100+4]:
            raise ValueError('Checkpoint helper park code changed')
    observed = dict(module_sha256=_sha(read(start, len(original))),
                    helper_sha256=_sha(read(ready['helper_segment'] * 16 + 0x100, len(helper))),
                    vectors_sha256=_sha(read(0, 1024)))
    if space is not None:
        observed['address_space'] = space.evidence()
    if memory is not None and observed != memory:
        raise ValueError('Restored process RAM differs from the captured state')
    return registers, observed, (nonce, raw, tail, vectors, helper, ready)


def _archive(machine, bundle):
    raw = _json(bundle)
    if len(raw) > MAX_SIDECAR:
        raise ValueError('Process checkpoint sidecar exceeds its byte budget')
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_STORED) as archive:
        archive.writestr('machine.qcow2', machine)
        archive.writestr('process.json', raw)
    return output.getvalue()


def _unarchive(data, *, metadata_only=False):
    if len(data) > MAX_STATE:
        raise ValueError('Process checkpoint exceeds its byte budget')
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        items = archive.infolist()
        if (len(items) != 2 or {item.filename for item in items} != {'machine.qcow2', 'process.json'}
                or any(item.compress_type != zipfile.ZIP_STORED for item in items)):
            raise ValueError('Invalid private DOS checkpoint components')
        if archive.getinfo('process.json').file_size > MAX_SIDECAR:
            raise ValueError('Process checkpoint sidecar exceeds its byte budget')
        machine = None if metadata_only else archive.read('machine.qcow2')
        bundle = json.loads(archive.read('process.json'))
    if not isinstance(bundle, dict) or bundle.get('format') not in PROCESS_FORMATS:
        raise ValueError('Unknown DOS process checkpoint format')
    return machine, bundle


def capture_process_state(session, name='dos-process-checkpoint.qcow2', max_bytes=None, *, derivation=None):
    """Capture a complete native process checkpoint without persisting it.

    The returned bytes are the exact ordinary checkpoint archive consumed by
    :func:`load_process_state_data`. Callers may retain or losslessly encode
    that payload before deciding whether to publish a ``state`` artifact.
    """
    from .external_files import _file_name
    from .qemu_instrumented_checkpoint import capture, verify_saved
    from .qemu_dos_tasks import capture_task_checkpoint
    from .qemu_dos_task_views import capture_task_views
    from .qemu_dos_scheduler import capture_scheduler
    from .qemu_dos_provenance import capture_checkpoint as capture_save_witness
    import uuid
    _file_name(name)
    if max_bytes is not None and (type(max_bytes) is not int or not 1 <= max_bytes <= MAX_STATE):
        raise ValueError('Checkpoint byte budget must be 1..134217728')
    limit = max_bytes or MAX_STATE
    _preflight(session)
    serial = _serial_idle(session)
    origin = _origin(session)
    registers, memory, _ = _verify_process(session, session._process, origin)
    controls = capture_controls(session)
    task_checkpoint = capture_task_checkpoint(session)
    task_views = capture_task_views(session)
    scheduler = capture_scheduler(session)
    save_witness = capture_save_witness(session)
    instrumentation, export_token = capture(session)
    tag = 'fdb-' + uuid.uuid4().hex
    bundle = dict(format=checkpoint_format(session), tag=tag, source_sha256=session.metadata['source_sha256'],
        version_sha256=session.metadata['version_sha256'], version=session.version['id'],
        runtime=_compatibility(session), runtime_origin=deepcopy(session.vm.inputs),
        process=deepcopy(session._process), origin=origin, registers=registers,
        memory=memory, controls=controls, serial=serial, instrumentation=instrumentation,
        native_task=task_checkpoint, task_binding=deepcopy(getattr(session, '_dos_task_binding', None)),
        task_views=task_views,native_scheduler=scheduler, dos_save_witness=save_witness)
    try:
        snapshot_job(session.vm, 'save', tag=tag, vmstate='disk0', devices=['disk0'],
                     timeout_ms=_checkpoint_remaining(session),
                     instrumented=instrumentation is not None, export_token=export_token)
        if _serial_idle(session) != serial:
            raise DebuggerError('Native COM2 state changed while saving the checkpoint')
        verify_saved(session, instrumentation)
        if capture_task_checkpoint(session) != task_checkpoint:
            raise DebuggerError('Native task context changed while saving checkpoint')
        if capture_task_views(session) != task_views:
            raise DebuggerError('Native private task views changed while saving checkpoint')
        if capture_scheduler(session) != scheduler:
            raise DebuggerError('Native scheduler CPU/frame state changed while saving checkpoint')
        if capture_save_witness(session) != save_witness:
            raise DebuggerError('Native DOS save witness changed while saving checkpoint')
        with session.vm.checkpoint_disk.open('rb') as stream:
            machine = stream.read(limit + 1)
        if len(machine) > limit:
            raise ValueError('Checkpoint exceeds its byte budget')
        validate_qcow_header(machine[:104], session.vm.checkpoint_virtual_size)
        if getattr(session, '_dos_workspace_enabled', False):
            from .qemu_workspace import checkpoint_workspace
            bundle['workspace'] = checkpoint_workspace(session, machine)
        if derivation is not None:
            bundle['derivation'] = deepcopy(derivation)
        data = _archive(machine, bundle)
        if len(data) > limit:
            raise ValueError('Checkpoint exceeds its byte budget')
        metadata = dict(format=bundle['format'], source_sha256=bundle['source_sha256'],
            version_sha256=bundle['version_sha256'], origin_run=session.run_id,
            sidecar_sha256=_sha(_json(bundle)), checkpoint_scope='stopped DOS process with private disk and debugger controls',
            host_files_restored=False, **disk_read_hint(bundle['runtime'].get('machine', {})))
        if 'derivation' in bundle:
            metadata['derivation'] = deepcopy(bundle['derivation'])
        if 'workspace' in bundle:
            metadata['workspace'] = deepcopy(bundle['workspace'])
            metadata['workspace_state_present'] = True
        if instrumentation is not None:
            metadata['instrumentation'] = dict(sha256=instrumentation['sha256'],
                clock_profile='virtual', audio_profile=session._checkpoint_launch['audio_profile'],
                retrace_profile=session._checkpoint_launch['retrace_profile'])
            from .qemu_source_timeline import source_raster_record
            info = json.loads(instrumentation['state']).get('video-frame', {}).get('info', {})
            if info.get('state') == 'observing' and info.get('frame'):
                metadata['source_raster'] = source_raster_record(info)
        return dict(name=name, kind='state', data=data, metadata=metadata,
                    sha256=_sha(data), size=len(data))
    except BaseException as error:
        _close_failed(session, error)
        raise


def save_process_state(session, name, max_bytes):
    """Capture and persist a full process checkpoint (public behavior)."""
    checkpoint = capture_process_state(session, name=name, max_bytes=max_bytes)
    result = None
    try:
        _checkpoint_remaining(session)
        result = session._artifact(checkpoint['name'], checkpoint['kind'],
                                   checkpoint['data'], checkpoint['metadata'])
        _checkpoint_remaining(session)
        return result
    except BaseException as error:
        _retain_effect(error, result, 'artifact_persisted')
        _close_failed(session, error)
        raise


def _state_header(session, artifact):
    """Keep the exact SQLite header for the later, conditional disk read."""
    return session.project.db.execute(
        'SELECT a.id,a.run,a.kind,a.metadata,a.sha256,r.version FROM debug_artifacts a '
        'JOIN debug_runs r ON r.id=a.run WHERE a.id=?', (artifact,)).fetchone()


def _state_metadata(row):
    metadata = json.loads(row['metadata'])
    if not isinstance(metadata, dict):
        raise ValueError('Invalid process checkpoint source metadata')
    return metadata


def _state_payload(session, row, hash_error):
    # Selecting data resolves external target objects in the row factory.
    # A changed row must therefore fail the SQL predicate before fetchone().
    if not isinstance(row['sha256'], str) or not re.fullmatch('[0-9a-f]{64}', row['sha256']):
        raise ValueError(hash_error)
    payload = session.project.db.execute(
        'SELECT a.data FROM debug_artifacts a JOIN debug_runs r ON r.id=a.run '
        'WHERE a.id=? AND a.run=? AND a.kind=? AND a.metadata=? AND a.sha256=? AND r.version=?',
        (row['id'], row['run'], row['kind'], row['metadata'], row['sha256'], row['version'])).fetchone()
    if payload is None:
        raise ValueError('Process checkpoint changed before loading the disk payload')
    data = bytes(payload['data'])
    if _sha(data) != row['sha256']:
        raise ValueError(hash_error)
    return data


def load_process_state(session, artifact, timeout_ms, *, admitted_header=None):
    """Load a persisted full checkpoint using its original public artifact."""
    return load_process_state_data(session, None, None, source_id=artifact,
                                  timeout_ms=timeout_ms, admitted_header=admitted_header)


@full_load
def load_process_state_data(session, data, metadata, *, source_id, timeout_ms=60000,
                            expected_sha256=None, admitted_header=None):
    """Restore full checkpoint bytes without persisting a reconstructed copy.

    ``source_id`` identifies either the ordinary full ``state`` artifact or a
    stored ``qemu-frame-state-delta`` artifact in this project version. Delta
    payload bytes are reconstructed and hash-checked by the history layer;
    this function additionally verifies their stored descriptor and then runs
    the same native/process validation and fresh-owner restore path as the
    public artifact loader.
    """
    from .operation_budget import request_deadline
    from .qemu_machine import MachineContext, QemuMachine
    from .qemu_instrumented_checkpoint import validate, restore
    from .qemu_dos_tasks import read_task_context, restore_task_checkpoint, task_key
    from .qemu_dos_task_views import validate_task_views, prime_task_views, verify_task_views, restore_task_views
    from .qemu_dos_scheduler import validate_scheduler,prime_scheduler,verify_scheduler,restore_scheduler

    if not isinstance(source_id, str) or not source_id:
        raise ValueError('Process checkpoint source ID must be a nonempty artifact identifier')
    if (data is None) != (metadata is None):
        raise ValueError('Reconstructed checkpoint data and metadata must be supplied together')

    deadline = request_deadline(session, timeout_ms)

    def remaining():
        value = int((deadline - time.monotonic()) * 1000)
        if value <= 0:
            raise TimeoutError('DOS process restore deadline expired')
        return min(value, 600000)

    owner = session.vm
    wait = min(10, max(0, deadline - time.monotonic()))
    if not owner.lock.acquire(timeout=wait):
        raise TimeoutError('DOS process restore lock timed out')
    previous_session_deadline = session._deadline
    previous_vm_deadline = owner.operation_deadline
    previous_channels = [(name, channel, channel.operation_deadline) for name in ('qmp','gdb')
                         if (channel := getattr(owner,name,None)) is not None]
    previous_serial_deadline = getattr(getattr(session,'_channel',None),'operation_deadline',None)
    bounds = [deadline, previous_session_deadline, previous_vm_deadline,
              *[bound for _, _, bound in previous_channels]]
    deadline = min(bound for bound in bounds if bound is not None)
    session._set_deadline(deadline)
    try:
        remaining()
        if session.vm is not owner:
            raise ValueError('Machine owner changed before process restore')
        from .qemu_machine import _machine_operation_guard
        _machine_operation_guard(owner, 'load_state', (source_id,), {'timeout_ms': timeout_ms})
        _preflight(session)
        _serial_idle(session)
        # The local client pins a digest before entering the owner preflight.
        # Recheck it here to preserve its specific refusal if the row changed.
        row = admitted_header
        if row is None or expected_sha256 is not None:
            row = _state_header(session, source_id)
        if row is None or row['id'] != source_id or row['version'] != session.version['id']:
            raise ValueError('Process checkpoint source must belong to the selected project version')
        stored_sha = row['sha256']
        if expected_sha256 is not None and stored_sha != expected_sha256:
            raise ValueError('DOS process checkpoint differs from the requested SHA-256')
        if admitted_header is not None and row != admitted_header:
            raise ValueError('Process checkpoint changed before loading the disk payload')
        stored_metadata = _state_metadata(row)
        reconstructed = data is not None or metadata is not None
        if not reconstructed:
            if row['kind'] != 'state':
                raise ValueError('Process checkpoint must be a full state artifact')
            metadata = stored_metadata
        else:
            if (not isinstance(data, bytes) or not 1 <= len(data) <= MAX_STATE
                    or not isinstance(metadata, dict)):
                raise ValueError('Reconstructed process checkpoint payload is invalid')
            if row['kind'] == 'state':
                if metadata != stored_metadata or _sha(data) != stored_sha:
                    raise ValueError('Full process checkpoint payload differs from its stored state artifact')
            elif row['kind'] == 'qemu-frame-state-delta':
                wrapper = stored_metadata
                descriptor = wrapper.get('descriptor') if isinstance(wrapper, dict) else None
                if (not isinstance(wrapper, dict)
                        or set(wrapper) != {'format', 'history_id', 'node_id', 'full_metadata', 'descriptor'}
                        or wrapper.get('format') != FRAME_STATE_DELTA_REF_FORMAT
                        or not isinstance(wrapper.get('history_id'), str)
                        or not 1 <= len(wrapper['history_id']) <= 128
                        or not isinstance(wrapper.get('node_id'), str)
                        or not 1 <= len(wrapper['node_id']) <= 128
                        or not isinstance(descriptor, dict)
                        or wrapper.get('full_metadata') != metadata):
                    raise ValueError('Stored frame-state delta wrapper differs from its checkpoint payload')
                if descriptor.get('payload_sha256') != stored_sha:
                    raise ValueError('Native delta payload or descriptor hash mismatch')
                if (descriptor.get('result_size') != len(data)
                        or descriptor.get('result_sha256') != _sha(data)):
                    raise ValueError('Reconstructed checkpoint bytes differ from their stored delta reference')
            else:
                raise ValueError('Process checkpoint source must be a full state or frame-state delta artifact')
        if (metadata.get('format') != checkpoint_format(session)
                or metadata.get('source_sha256') != session.metadata['source_sha256']
                or metadata.get('version_sha256') != session.metadata['version_sha256']):
            raise ValueError('Process checkpoint source, version or data identity differs')
        remaining()
        stored_data = _state_payload(session, row, 'Stored process checkpoint source artifact hash mismatch')
        if not reconstructed:
            data = stored_data
        elif row['kind'] == 'state':
            if data != stored_data:
                raise ValueError('Full process checkpoint payload differs from its stored state artifact')
        else:
            from . import frame_state_codec
            delta = dict(descriptor, payload=stored_data)
            frame_state_codec.validate(delta, result_sha256=descriptor.get('result_sha256'),
                result_size=descriptor.get('result_size'), max_bytes=MAX_STATE, max_depth=127)
        remaining()
        machine, bundle = _unarchive(data)
        remaining()
        from .qemu_image import ProducerMismatch, require_record, verify
        if type(bundle.get('runtime')) is not dict:
            raise ValueError('Invalid process checkpoint runtime identity')
        require_record(bundle['runtime'].get('inputs'))
        expected = dict(format=checkpoint_format(session), source_sha256=session.metadata['source_sha256'],
                        version_sha256=session.metadata['version_sha256'], version=session.version['id'],
                        runtime=_compatibility(session))
        if (metadata.get('sidecar_sha256') != _sha(_json(bundle))
                or any(bundle.get(key) != value for key, value in expected.items())):
            raise ValueError('Process checkpoint sidecar or runtime identity differs')
        check_derivation(bundle, metadata)
        hint = disk_read_hint(bundle['runtime'].get('machine', {}), metadata)
        if bundle['format'] == WORKSPACE_FORMAT:
            from .qemu_workspace import validate_workspace, verify_workspace_checkpoint
            if metadata.get('workspace') != bundle.get('workspace') or metadata.get('workspace_state_present') is not True:
                raise ValueError('File-aware checkpoint workspace sidecar differs')
            validate_workspace(session.project, bundle['workspace'], session.version['id'])
            verify_workspace_checkpoint(session, machine, bundle['workspace'])
        _source(session)
        from .qemu_dos_provenance import (validate_checkpoint as validate_save_witness,
                                          query as query_save_witness, verify_loaded as verify_save_witness,
                                          adopt as adopt_save_witness)
        save_witness = bundle.get('dos_save_witness')
        validate_save_witness(session, save_witness)
        decoded = _decode_origin(session, bundle['origin'])
        task_binding = bundle.get('task_binding')
        if task_binding is not None:
            task_key(task_binding)
            if task_binding.get('process_nonce') != bundle['origin']['nonce']:
                raise ValueError('Checkpoint task binding differs from its process helper lifetime')
        native_task = bundle.get('native_task')
        if task_binding is not None and native_task is None:
            raise ValueError('Task-bound checkpoint lacks a native task observation')
        task_views = bundle.get('task_views')
        validate_task_views(session, task_views, bundle['origin']['nonce'])
        if task_views is not None and (task_binding is None or not any(
                task_key(row['binding']) == task_key(task_binding) for row in task_views['views'])):
            raise ValueError('Private checkpoint lacks its selected task binding')
        scheduler = bundle.get('native_scheduler')
        validate_scheduler(session,scheduler,bundle['origin']['nonce'],task_views,bundle['process'])
        expected_controls = None if scheduler is None else (
            'fdisbull-qemu-controls-task-6' if scheduler['format'] == 'fdisbull-native-dos-scheduler-3'
            else 'fdisbull-qemu-controls-task-5' if scheduler['format'] == 'fdisbull-native-dos-scheduler-2'
            else 'fdisbull-qemu-controls-task-4')
        from .qemu_checkpoint_controls import require_persistent_points
        points = bundle['controls'].get('breakpoints')
        if not isinstance(points, list):
            raise ValueError('Invalid process checkpoint breakpoint records')
        require_persistent_points(points)
        controls_format = bundle['controls'].get('format')
        if ((scheduler is not None and controls_format != expected_controls)
                or scheduler is None and controls_format in (
                    'fdisbull-qemu-controls-task-4','fdisbull-qemu-controls-task-5','fdisbull-qemu-controls-task-6')):
            raise ValueError('Native scheduler checkpoint requires its matching versioned control fence')
        instrumentation = bundle.get('instrumentation')
        state = validate(session.vm, instrumentation)
        if 'source_raster' in metadata:
            from .qemu_source_timeline import source_raster_record
            if (state is None or source_raster_record(state.get('video-frame', {}).get('info'))
                    != metadata['source_raster']):
                raise ValueError('Process checkpoint source raster differs from its sidecar')
        validate_qcow_header(machine[:104], session.vm.checkpoint_virtual_size)
        remaining()
        new = None
        verified_result = None
        try:
            with tempfile.TemporaryDirectory(prefix='fdisbull-process-checkpoint-') as directory:
                image = Path(directory) / 'state.qcow2'
                image.write_bytes(machine)
                new = QemuMachine(**dict(session._checkpoint_launch, timeout_ms=remaining()),
                                  _checkpoint_image=image)
            new.operation_deadline = deadline
            new.qmp.operation_deadline = deadline
            from types import SimpleNamespace
            fresh = SimpleNamespace(vm=new, guest_profile=session.guest_profile,
                _workspace_launch_identity=getattr(session, '_workspace_launch_identity', None))
            if _compatibility(fresh) != bundle['runtime']:
                raise ProducerMismatch('Fresh process checkpoint machine producer identity differs')
            verify(new,deadline)
            channel = new.serial(deadline)
            # Register the native scalar VMState on this fresh owner before
            # the incoming snapshot is parsed. No guest instruction executes.
            if native_task is not None:
                if read_task_context(new) is None:
                    raise ValueError('Fresh QEMU lacks the checkpoint task-context extension')
            prime_task_views(new, task_views)
            prime_scheduler(new,scheduler,task_views)
            # Prime its always-on native VMState registration without guest execution.
            query_save_witness(new)
            snapshot_job(new, 'load', tag=bundle['tag'], vmstate='disk0', devices=['disk0'],
                         timeout_ms=remaining(), instrumented=instrumentation is not None)
            restored_instrumentation = restore(new, instrumentation)
            restored_task = restore_task_checkpoint(new, native_task, task_binding)
            restored_views = verify_task_views(new, task_views)
            restored_scheduler = verify_scheduler(new,scheduler)
            restored_save_witness = verify_save_witness(new,save_witness)
            actual, _, _ = _verify_process(session, bundle['process'], bundle['origin'],
                vm=new, memory=bundle['memory'], task_binding=task_binding,
                private_views={} if task_views is None else {row['binding']['task_id']:row for row in task_views['views']})
            for field in ('registers', 'instruction_pointer', 'cpu_mode', 'address_state'):
                if actual.get(field) != bundle['registers'].get(field):
                    from .qemu_dos_scheduler import _differences
                    changed = _differences(bundle['registers'].get(field),actual.get(field),field)
                    error = DebuggerError('Restored process CPU differs: '+', '.join(changed))
                    error.expected_cpu = bundle['registers']
                    error.actual_cpu = actual
                    raise error
            if _serial_idle(session, vm=new, channel=channel) != bundle['serial']:
                raise DebuggerError('Restored native COM2 state differs from the checkpoint')
            # QEMU retains the fresh owner's prelaunch runstate after a cold
            # load. The verified CPU/RAM/serial state is already stopped; a
            # later save must not require an intervening guest continuation.
            new._checkpoint_restored_stopped = True
            remaining()
            # The session's one lock remains stable for queued callers.
            new.lock = owner.lock
            owner.close_observer = None
            owner.close()
            session.vm = session.rpc = new
            new.context = session
            new.close_observer = session._on_machine_closed
            bind_history = getattr(session, '_history_bind', None)
            if bind_history is not None:
                bind_history()
            session._channel = channel
            session._serial_buffer = bytearray()
            (session._nonce, session._ready_bytes, session._tail, session._vectors_before,
             session._helper, session._ready) = decoded
            session.breakpoints = {}
            session.next_bp = 1
            session._reset_native_layers()
            session._qemu_hooks = {}
            session._qemu_hook_pending = None
            session._qemu_hook_pending_task = None
            session._dos_task_binding = deepcopy(task_binding)
            session.metadata['dos_task_binding'] = deepcopy(task_binding)
            session._process = deepcopy(bundle['process'])
            session._owned_machine_restored = False
            session._advance_epoch()
            session._set_deadline(deadline)
            private_layer_ids = restore_task_views(session, task_views, restored_views)
            restore_scheduler(session,scheduler,restored_scheduler)
            session._return_breakpoint = MachineContext.breakpoint(
                session, session._ready['helper_segment'] * 16 + session._ready['exit_wait_ip'])['breakpoint_id']
            restored_controls = restore_controls(session, bundle['controls'],
                bundle['process']['capture_epoch'], private_layer_ids=private_layer_ids)
            session._checkpoint_entry_clean = False
            session._checkpoint_epoch += 1
            before_mapping = process_mapping_digest(session.metadata)
            session.metadata['process_disk'] = deepcopy(bundle['origin']['process_disk'])
            checkpoint_sha = _sha(data)
            origin_run = metadata.get('origin_run', row['run'])
            session.metadata['checkpoint_restore'] = dict(
                artifact=source_id, sha256=checkpoint_sha, origin_run=origin_run,
                runtime_origin=bundle['runtime_origin'], launch_template_inputs=deepcopy(new.inputs))
            session._persist_process()
            result = dict(artifact=source_id, sha256=checkpoint_sha,
                          checkpoint_epoch=session._checkpoint_epoch, origin_run=origin_run,
                          capture_epoch=session._runtime_epoch, source_binding_restored=True,
                          host_files_restored=False, process=deepcopy(session._process),
                          process_mapping_sha256=dict(before=before_mapping,
                                                      after=process_mapping_digest(session.metadata)),
                          controls=restored_controls, **hint)
            if reconstructed:
                result['reconstructed_checkpoint'] = True
            if restored_instrumentation is not None:
                result['instrumentation'] = restored_instrumentation
            if restored_task is not None:
                result['native_task'] = restored_task
                result['task_identity'] = deepcopy(task_binding)
            if restored_views is not None:
                result['task_views'] = dict(layers=private_layer_ids,
                    tasks=list(session._dos_task_views), native=restored_views)
            if restored_scheduler is not None:
                result['scheduler'] = restored_scheduler
            if bundle['format'] == WORKSPACE_FORMAT:
                from .qemu_workspace import restore_workspace
                restore_workspace(session, bundle['workspace'])
                result['workspace_restored'] = True
                result['workspace'] = deepcopy(bundle['workspace'])
            adopt_save_witness(session,save_witness,restored_save_witness)
            if save_witness is not None:
                result['guest_create_observer_restored'] = True
            verified_result = result
            session._event('load-state', result)
            remaining()
            # Restore each independent parent's bound on the verified new
            # owner. A broader session limit must not erase a tighter native
            # channel limit, nor may this finished load leak its own deadline.
            session._deadline = previous_session_deadline
            new.operation_deadline = previous_vm_deadline
            old_channel_bounds = {name:bound for name,_,bound in previous_channels}
            for name in ('qmp','gdb'):
                current = getattr(new,name,None)
                if current is not None:
                    current.operation_deadline = old_channel_bounds.get(name,previous_vm_deadline)
            if hasattr(channel,'operation_deadline'):
                channel.operation_deadline = previous_serial_deadline
            return result
        except BaseException as error:
            _retain_effect(error, verified_result, 'replacement_verified')
            if new is not None:
                try:new.close()
                except BaseException as cleanup:error.new_machine_cleanup_error=type(cleanup).__name__
            if not isinstance(error,ProducerMismatch):
                try:session.close()
                except BaseException as cleanup:error.machine_cleanup_error=type(cleanup).__name__
            raise
    except BaseException as error:
        channels = (owner.qmp, owner.gdb)
        if any(channel is not None and hasattr(channel, 'socket') and channel.socket is None
               for channel in channels):
            _close_failed(session, error, owner)
        raise
    finally:
        owner.operation_deadline = previous_vm_deadline
        for _, channel, bound in previous_channels:
            channel.operation_deadline = bound
        if session.vm is owner:
            session._deadline = previous_session_deadline
            current = owner.gdb
            if current is not None and not any(current is channel for _, channel, _ in previous_channels):
                current.operation_deadline = previous_vm_deadline
        owner.lock.release()
