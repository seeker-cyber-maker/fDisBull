"""An installed, disposable FreeDOS file and checkpoint continuation check."""
from __future__ import annotations

from base64 import b64decode
import hashlib
import os
from pathlib import Path
import struct
import tempfile
import time

from .freedos_runtime import runtime_info
from .qemu_doctor import _require


# NASM -f bin of the packaged dos_guest/qemu_doctor.asm. An installed
# doctor needs no assembler. The final words locate both stops and the buffer.
PROGRAM = bytes.fromhex(
    '0e1fba5201b8003dcd21724189c3b90200ba5c01b43fcd21723383f802752e90'
    'ba5e01b90200b43fcd21722183f802751cb43ecd21721690813e5c014142750d'
    '813e5e0143447505b8254ccd21b8014ccd21494e5055542e4441540000000000'
    '464452311f0137015c01')
FIRST, SECOND, BUFFER = struct.unpack('<3H', PROGRAM[-6:])


def _exe(value):
    # mcopy may be a multicall link. Preserve the selected invocation name.
    path = Path(value).expanduser().absolute()
    if not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError(f'Expected an executable file for {path.name}')
    with path.open('rb') as stream:
        return str(path), hashlib.file_digest(stream, 'sha256').hexdigest()


def select(freedos_runtime, dos_mcopy, qemu_checkpoint_tool):
    if any(not isinstance(v, (str, os.PathLike)) or not os.fspath(v)
           for v in (freedos_runtime, dos_mcopy, qemu_checkpoint_tool)):
        raise ValueError('Supply freedos_runtime, dos_mcopy and qemu_checkpoint_tool together')
    component = Path(freedos_runtime).expanduser().resolve(strict=True)
    manifest = runtime_info(component)
    mcopy, copy_hash = _exe(dos_mcopy)
    image, tool_hash = _exe(qemu_checkpoint_tool)
    options = dict(freedos_runtime=str(component), dos_mcopy=mcopy, qemu_checkpoint_tool=image)
    hashes = dict(freedos_image=manifest['files']['system.img']['sha256'],
                  dos_mcopy=copy_hash, qemu_checkpoint_tool=tool_hash)
    return options, hashes, manifest['version']


def _settle_boot(debug):
    """Account for deferred firmware events before the first strict DOS read."""
    from .qemu_pending_events import BOUNDARY, MAX_EVENTS, MODEL, supported

    vm, sid = debug.vm, debug.session_id
    process = vm.process
    lifetime = debug._runtime_lifetime()
    revision = vm.session_revision.snapshot()['state_revision']
    cpu = debug.registers()
    native = supported(vm)
    if not native:
        # Unextended transports cannot collect the pending event batch.
        # A second RTC_CHANGE may be queued for one real second after boot
        # even when the CPU is stopped. Only this private diagnostic waits.
        time.sleep(1.1)
    status = debug.call('session.status', dict(session_id=sid))
    _require(status['session_id'] == sid and status['state'] == 'stopped'
             and status['process']['state'] == 'active' and status['native_state']['running'] is False,
             'FreeDOS boot observation requires the stopped application')
    cut = status.get('pending_events')
    if native:
        _require(type(cut) is dict and cut.get('model') == MODEL and cut.get('boundary') == BOUNDARY
                 and type(cut.get('event-count')) is int and 0 <= cut['event-count'] <= MAX_EVENTS,
                 'FreeDOS boot is missing the native pending event receipt')
    observed = debug.registers()
    _require(debug.vm is vm and vm.process is process and process.poll() is None
             and debug.session_id == sid and debug._runtime_lifetime() == lifetime and observed == cpu,
             'FreeDOS boot owner, CPU or process changed during observation')
    return dict(paused=True, wait_ms=0 if native else 1100, cpu_unchanged=True,
                pending_events=cut['event-count'] if native else None,
                revision_before=revision, revision_after=status['state_revision'])


def _observe(debug, ip, expected):
    regs = debug.call('state.get_registers')
    _require(int(regs['instruction_pointer'], 16) == ip, 'Unexpected DOS program offset')
    address = dict(space='segmented', segment=regs['segments']['ds'], offset=f'0x{BUFFER:08X}')
    reply = debug.call('memory.read', dict(session_id=regs['session_id'], address=address, length=4, view='ram'))
    _require(reply['session_id'] == regs['session_id'] and reply['state_revision'] == regs['state_revision'],
             'FreeDOS registers and file bytes belong to different observations')
    data = b64decode(reply['data_base64'], validate=True)
    _require(data == expected and reply['sha256'] == hashlib.sha256(data).hexdigest(),
             'DOS file bytes differ from the authored input')
    return data.hex()


def _stop(debug, address):
    point = debug.breakpoint(address)['breakpoint_id']
    stopped = debug.run(timeout_ms=15000)
    _require(stopped['outcome'] == 'breakpoint' and point in stopped['session']['stop_reason']['breakpoint_ids'],
             'DOS program did not reach the expected file boundary')
    debug.delete_breakpoint(point)


def _continuation(debug, base):
    _stop(debug, base + SECOND - 0x100)
    data = _observe(debug, SECOND, b'ABCD')
    result = debug.run(timeout_ms=15000)
    _require(result['outcome'] == 'guest_exit' and result['process']['termination']['code'] == 37,
             'Expected the authored DOS exit code 37')
    return dict(buffer_hex=data, exit_code=37)


def exercise(report, step, spawned, options, *, executable, transport, firmware, timeout, private_output=None):
    from .project import Project
    from .target_storage import _disposable_store
    count = len(spawned)
    guest = report['freedos']
    guest['program_sha256'] = hashlib.sha256(PROGRAM).hexdigest()
    inputs = dict(backend='qemu-dos', boot_timeout_ms=timeout, qemu_transport=transport,
                  qemu_firmware=firmware, _on_spawn=spawned.append, **options)
    with tempfile.TemporaryDirectory(prefix='fdisbull-freedos-doctor-') as temp:
        root = Path(temp).resolve()
        database, directory = root / 'private.fdb', root / 'input'
        directory.mkdir()
        binary = directory / 'RESUME.COM'
        binary.write_bytes(PROGRAM)
        (directory / 'INPUT.DAT').write_bytes(b'ABCD')

        def launch(project, generation=None):
            return project.debugger(executable, directory, dos_generation=generation, **inputs)

        def check_runtime(debug):
            hashes = report['input_sha256']
            disk = debug.metadata['process_disk']
            _require(debug.vm.inputs['qemu']['sha256'] == hashes['executable']
                     and debug.vm.inputs['checkpoint_tool']['sha256'] == hashes['qemu_checkpoint_tool']
                     and disk['mcopy']['sha256'] == hashes['dos_mcopy'],
                     'Guest tools differ from the selected executables')
            _require(debug._workspace_runtime_component['files']['system.img']['sha256'] == hashes['freedos_image']
                     and disk['program']['source_sha256'] == guest['program_sha256'],
                     'FreeDOS input changed during launch')
            _require({'state.save', 'state.load'} <= set(debug.call('agent.capabilities')['checkpoints']['methods']),
                     'The selected QEMU lacks full DOS checkpoint support')

        with _disposable_store(database, root / 'objects', private_output=private_output):
            with Project.create(database, binary, image='com') as project:
                with step('launch FreeDOS program', lambda: launch(project)) as debug:
                    step('verify FreeDOS tools and checkpoint support', lambda: check_runtime(debug))
                    guest['boot_observation'] = step('observe stopped FreeDOS after boot events',
                                                     lambda: _settle_boot(debug))
                    base = int(debug.registers()['linear_pc'], 16)
                    _stop(debug, base + FIRST - 0x100)
                    guest['first_read_hex'] = _observe(debug, FIRST, b'AB\0\0')
                    origin = debug.session_id
                    saved = step('save the open DOS file', lambda: debug.call(
                        'state.save', dict(session_id=origin)))
                    generation = saved['native_result']['metadata']['workspace']['generation']['artifact']
                    guest['checkpoint_sha256'] = saved['sha256']
                    guest['original'] = step('read the second half and exit DOS',
                                             lambda: _continuation(debug, base))
            preserved = directory.rename(root / 'preserved')
            with Project(database) as project:
                info = project.debug_state_info(saved['artifact'])
                _require(info['sha256'] == saved['sha256'], 'Failed to reopen verified project checkpoint')
                with step('reopen FreeDOS from the stored generation', lambda: launch(project, generation)) as debug:
                    step('verify the reopened FreeDOS machine', lambda: check_runtime(debug))
                    previous, prior = debug.session_id, debug.vm.process
                    # Only this diagnostic observes the replacement process
                    # from creation, including failures before handoff.
                    debug._checkpoint_launch['on_spawn'] = spawned.append
                    restored = step('restore the open DOS file', lambda: debug.call('state.load',
                        dict(session_id=previous, artifact=saved['artifact'], sha256=saved['sha256'])))
                    _require(restored['session_id'] == debug.session_id
                             and debug.session_id not in (previous, origin) and prior.poll() == 0
                             and restored['native_result']['workspace_restored']
                             and not restored['host_files_restored'], 'Invalid DOS restore ownership')
                    step('verify the replacement FreeDOS machine', lambda: check_runtime(debug))
                    _observe(debug, FIRST, b'AB\0\0')
                    guest['restored'] = step('resume the second read without reopening the file',
                                             lambda: _continuation(debug, base))
                    _require(guest['restored'] == guest['original'], 'DOS continuations differ')
            _require(not directory.exists() and {p.name: p.read_bytes() for p in preserved.iterdir()}
                     == {'RESUME.COM': PROGRAM, 'INPUT.DAT': b'ABCD'}, 'Host input files changed')
        _require(len(spawned) == count + 3 and all(p.poll() == 0 for p in spawned[count:]),
                 'FreeDOS doctor did not reap exactly three successful QEMU processes')
        _, after, _ = select(**options)
        _require(all(report['input_sha256'][name] == value for name, value in after.items()),
                 'FreeDOS runtime or staging tools changed during the check')
        guest.update(project_reopened=True, original_directory_available=False, host_files_restored=False,
                     original_files_unchanged=True, replacement_session=True, guest_machines_reaped=3)
