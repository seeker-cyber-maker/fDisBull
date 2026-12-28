"""Original programs on a private FreeDOS system disk with an image-backed D:."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil

import pytest

from fdisbull.dos_cd_runtime import build_cd_image
from fdisbull.dos_session import open_session
from fdisbull.project import Project
from support.dos_cd_fixture import check_input, check_result, client, media, record


def tools():
    names = ('FDISBULL_FREEDOS_RUNTIME', 'FDISBULL_SHSUCDHD_PACKAGE', 'FDISBULL_SHSUCDX_PACKAGE',
             'FDISBULL_QEMU_DOS', 'FDISBULL_QEMU_DOS_FIRMWARE', 'FDISBULL_QEMU_IMG', 'FDISBULL_QEMU_DOS_MCOPY')
    values = {name: os.environ.get(name) for name in names}
    values['NASM'] = os.environ.get('NASM') or shutil.which('nasm')
    missing = [name for name, value in values.items() if not value]
    if missing:
        message = 'Missing FreeDOS CD components: ' + ', '.join(missing)
        if os.environ.get('FDISBULL_REQUIRE_QEMU_CD') == '1':
            pytest.fail(message)
        pytest.skip(message)
    return values


def _stop(debug, address):
    point = debug.breakpoint(address)['breakpoint_id']
    try:
        result = debug.run(timeout_ms=15000)
        assert result['outcome'] == 'breakpoint' and point in result['session']['stop_reason']['breakpoint_ids']
    finally:
        debug.delete_breakpoint(point)


@pytest.mark.parametrize('kind,mz', [('iso', False), ('ins', True), ('cue', False), ('edge', False)])
def test_native_cd_reads_from_the_same_open_handle_after_cold_restore(tmp_path, monkeypatch, record_property, kind, mz):
    runtime = tools()
    directory = tmp_path / 'game'
    directory.mkdir()
    target, (cut, done, results) = client(directory, runtime['NASM'], mz)
    if kind == 'edge':
        (directory / 'SIDE.DAT').write_bytes(b'SIDE'.ljust(2048, b'\0'))
    source = media(tmp_path, kind)
    image = tmp_path / 'cd.img'
    database = tmp_path / 'cd.fdb'
    originals = {file: file.read_bytes() for file in tmp_path.rglob('*') if file.is_file()}
    monkeypatch.setenv('FDISBULL_TARGET_STORE', str(tmp_path / 'objects'))
    profile = build_cd_image(source, image, freedos_runtime=runtime['FDISBULL_FREEDOS_RUNTIME'],
                             shsucdhd=runtime['FDISBULL_SHSUCDHD_PACKAGE'], shsucdx=runtime['FDISBULL_SHSUCDX_PACKAGE'],
                             nasm=runtime['NASM'], companions=[directory / 'SIDE.DAT'])
    inputs = check_input(source, kind, profile)
    assert profile['media']['mount_observed'] is False and profile['runtime_validation'] == 'not_run'
    if kind == 'edge':
        assert 3 * 1024**2 < profile['program_capacity_bytes'] < 4 * 1024**2
    else:
        assert profile['program_capacity_bytes'] > 44 * 1024**2
    options = dict(backend='qemu-dos', dos_mcopy=runtime['FDISBULL_QEMU_DOS_MCOPY'],
                   qemu_transport='pipe', qemu_clock='virtual', qemu_firmware=runtime['FDISBULL_QEMU_DOS_FIRMWARE'],
                   qemu_checkpoint_tool=runtime['FDISBULL_QEMU_IMG'], boot_timeout_ms=20000,
                   prepared_cd=json.loads(json.dumps(profile)), dos_arguments=' -p TEST')

    def read(debug, address, size):
        return bytes.fromhex(debug.memory(address, length=size, space='physical')['hex'])

    def finish(debug):
        _stop(debug, base + done)
        observed = read(debug, base + results, 37)
        assert check_result(observed, finished=True) == (0, 1, 1)
        result = debug.run(timeout_ms=15000)
        assert result['outcome'] == 'guest_exit' and result['process']['termination']['code'] == 37
        return observed

    with Project.create(database, target, **({} if mz else {'image': 'com'})) as project:
        with open_session(project, runtime['FDISBULL_QEMU_DOS'], directory, **options) as debug:
            first = debug.vm.process
            base = debug.dos_process_info()['source_mapping']['runtime_base']
            if isinstance(base, str):
                base = int(base, 0)
            _stop(debug, base + cut)
            before = read(debug, base + results, 37)
            check_result(before, finished=False)
            psp = int.from_bytes(before[-2:], 'little')
            assert read(debug, psp * 16 + 0x80, 10) == b'\x08 -p TEST\r'
            state = debug.save_state('cd.qcow2')
            expected = finish(debug)
        assert first.poll() == 0
    with Project(database) as project:
        with open_session(project, runtime['FDISBULL_QEMU_DOS'], directory, **options) as debug:
            second = debug.vm.process
            debug.load_state(state['artifact'])
            third = debug.vm.process
            assert third is not second and second.poll() == 0
            assert read(debug, base + results, 37) == before
            assert finish(debug) == expected
        assert third.poll() == 0
    assert all(file.read_bytes() == data for file, data in originals.items())
    assert sha256(image.read_bytes()).hexdigest() == profile['guest_profile']['boot_image']['sha256']
    assert not (directory / 'NEW.TXT').exists()
    record(record_property, target, expected, (0, 1, 1), inputs)
    record_property('qemu_sha256', sha256(Path(runtime['FDISBULL_QEMU_DOS']).read_bytes()).hexdigest())
    record_property('disk_sha256', profile['guest_profile']['boot_image']['sha256'])
    record_property('checkpoint_sha256', state['sha256'])
    record_property('owners_reaped', 3)
    record_property('exit_code', 37)


def test_other_disc_refuses_checkpoint_before_replacing_live_owner(tmp_path, monkeypatch, record_property):
    from support.dos_cd_fixture import data_disc

    runtime = tools()
    monkeypatch.setenv('FDISBULL_TARGET_STORE', str(tmp_path / 'objects'))
    directory = tmp_path / 'game'
    directory.mkdir()
    target, (cut, done, results) = client(directory, runtime['NASM'], False)
    database = tmp_path / 'same.fdb'
    options = dict(backend='qemu-dos', dos_mcopy=runtime['FDISBULL_QEMU_DOS_MCOPY'],
                   qemu_transport='pipe', qemu_clock='virtual', qemu_firmware=runtime['FDISBULL_QEMU_DOS_FIRMWARE'],
                   qemu_checkpoint_tool=runtime['FDISBULL_QEMU_IMG'], boot_timeout_ms=20000)
    discs = []
    for label in ('FIRST', 'SECOND'):
        iso = tmp_path / (label + '.iso')
        iso.write_bytes(data_disc().replace(b'FDBDISC', label.encode().ljust(7)))
        disc = build_cd_image(iso, tmp_path / (label + '.img'), freedos_runtime=runtime['FDISBULL_FREEDOS_RUNTIME'],
                              shsucdhd=runtime['FDISBULL_SHSUCDHD_PACKAGE'], shsucdx=runtime['FDISBULL_SHSUCDX_PACKAGE'],
                              nasm=runtime['NASM'], companions=[directory / 'SIDE.DAT'])
        assert disc['media']['volume'] == label
        discs.append(disc)
    assert {k for k, v in discs[0]['members'].items() if v != discs[1]['members'][k]} == {'FDCD.ISO'}
    with Project.create(database, target, image='com') as project:
        with open_session(project, runtime['FDISBULL_QEMU_DOS'], directory, prepared_cd=discs[0], **options) as first:
            owner = first.vm.process
            base = first.dos_process_info()['source_mapping']['runtime_base']
            base = int(base, 0) if isinstance(base, str) else base
            _stop(first, base + cut)
            state = first.save_state('first.qcow2')
        assert owner.poll() == 0
    with Project(database) as reopened:
        with open_session(reopened, runtime['FDISBULL_QEMU_DOS'], directory, prepared_cd=discs[1], **options) as second:
            current = second.vm.process
            previous = second.session_id, second.registers()
            with pytest.raises(ValueError, match='runtime identity differs'):
                second.load_state(state['artifact'])
            assert current is second.vm.process and current.poll() is None
            assert previous == (second.session_id, second.registers())
            _stop(second, base + done)
            data = bytes.fromhex(second.memory(base + results, length=37, space='physical')['hex'])
            assert check_result(data, finished=True) == (0, 1, 1)
            result = second.run(timeout_ms=15000)
            assert result['outcome'] == 'guest_exit' and result['process']['termination']['code'] == 37
        assert current.poll() == 0
    record_property('first_disc', discs[0]['media']['sha256'])
    record_property('second_disc', discs[1]['media']['sha256'])
    record_property('owners_reaped', 2)
    record_property('retained_owner_exit', 37)


@pytest.mark.parametrize('missing', ['FDCD.ISO', 'SHSUCDX.COM'])
def test_missing_media_holds_before_appended_loader(tmp_path, monkeypatch, record_property, missing):
    """Exercise the actual batch after a post-build loss, independently of host admission."""
    from fdisbull import dos_cd_runtime as cd
    from fdisbull.qemu_dos import prepare_dos_profile

    runtime = tools()
    monkeypatch.setenv('FDISBULL_TARGET_STORE', str(tmp_path / 'objects'))
    source = media(tmp_path, 'iso')
    original = tmp_path / 'original.img'
    report = build_cd_image(source, original, freedos_runtime=runtime['FDISBULL_FREEDOS_RUNTIME'],
                            shsucdhd=runtime['FDISBULL_SHSUCDHD_PACKAGE'], shsucdx=runtime['FDISBULL_SHSUCDX_PACKAGE'],
                            nasm=runtime['NASM'])
    volume = original.read_bytes()[cd._PARTITION_OFFSET:]
    boot = volume[:3] + bytes(51) + volume[54:512]
    files = {k: v['data'] for k, v in cd.fat.parse_volume(volume).items()}
    del files[missing]
    # Use the stager's appended command. The sentinel prints text and never
    # returns, so reaching either label cannot masquerade as the other.
    files['FDAUTO.BAT'] += b'\r\nC:\\FDBLOAD.COM\r\n'
    files['FDBLOAD.COM'] = bytes.fromhex('ba0901b409cd21ebfe') + b'UNEXPECTED LAUNCH$'
    broken = tmp_path / 'broken.img'
    broken.write_bytes(cd._image(files, boot))
    raw = prepare_dos_profile(broken)
    assert raw['profile_sha256'] != report['guest_profile']['profile_sha256']
    with Project.create(tmp_path / 'failed.fdb', broken, arch='x86', bits=32, base=0x7c00, entry=0x7c00) as project:
        with project.debugger(runtime['FDISBULL_QEMU_DOS'], tmp_path, backend='qemu-dos', guest_profile=raw,
                              qemu_firmware=runtime['FDISBULL_QEMU_DOS_FIRMWARE'],
                              qemu_transport='pipe', qemu_clock='virtual') as debug:
            owner = debug.vm.process
            for duration in (3_000_000_000, 250_000_000):
                reply = debug.clock_advance(duration, timeout_ms=15000)
                assert reply['clock_budget']['deadline_reached']
                screen = bytes.fromhex(debug.memory(0xb8000, length=4000, space='physical')['hex'])[::2]
                assert b'FDBCD drive D unavailable' in screen and b'UNEXPECTED LAUNCH' not in screen
        assert owner.poll() == 0
    assert sha256(original.read_bytes()).hexdigest() == report['guest_profile']['boot_image']['sha256']
    record_property('missing', missing)
    record_property('observed_failure', 'FDBCD drive D unavailable')
    record_property('owners_reaped', 1)


@contextmanager
def _dos_command(database, options):
    """Serve native requests without importing a paired test or any legacy adapter."""
    import select
    import subprocess
    import sys
    import time
    from fdisbull.output_limits import MAX_INLINE_BYTES
    from support.qemu_child_python import child_pythonpath

    env = dict(os.environ, FDISBULL_MAX_OUTPUT_BYTES=str(MAX_INLINE_BYTES))
    if env.get('FDISBULL_REQUIRE_DOS_TOOLS_CLI') == '1':
        command = [str(Path(sys.executable).with_name('fdisbull-dos'))]
        env.pop('PYTHONPATH', None)
    else:
        command = [sys.executable, '-B', '-m', 'fdisbull.dos_tools']
        env['PYTHONPATH'] = child_pythonpath()
    command += ['debug', str(database), *options]
    with subprocess.Popen(command, cwd=database.parent, env=env,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
        def receive(identifier):
            deadline = time.monotonic() + 60
            data = bytearray()
            while not data.endswith(b'\n'):
                remaining = deadline - time.monotonic()
                assert remaining > 0 and select.select([process.stdout], [], [], remaining)[0]
                block = os.read(process.stdout.fileno(), 65536)
                assert block
                data.extend(block)
                assert len(data) <= MAX_INLINE_BYTES
            reply = json.loads(data)
            assert reply['id'] == identifier and reply['ok'], reply.get('error')
            return reply['result']

        def invoke(method, **params):
            payload = dict(id=method, method=method, params=dict(project=str(database), **params))
            process.stdin.write(json.dumps(payload).encode() + b'\n')
            process.stdin.flush()
            return receive(method)

        try:
            yield invoke, receive('launch')
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
                raise
        assert process.returncode == 0


def test_dedicated_dos_cli_uses_the_prepared_cd_with_no_dosbox(tmp_path, monkeypatch, record_property):
    import subprocess
    import sys
    from support.qemu_child_python import child_pythonpath

    legacy_loaded = 'fdisbull.dosbox_rpc' in sys.modules

    runtime = tools()
    for key in tuple(os.environ):
        if 'DOSBOX' in key:
            monkeypatch.delenv(key)
    monkeypatch.setenv('FDISBULL_TARGET_STORE', str(tmp_path / 'objects'))
    game = tmp_path / 'game'
    game.mkdir()
    target, (_, done, results) = client(game, runtime['NASM'], True)
    source = media(tmp_path, 'ins')
    image = tmp_path / 'private.img'
    database = tmp_path / 'cd.fdb'
    build = [sys.executable, '-B', '-m', 'fdisbull.dos_cd_runtime', str(source), str(image),
             '--shsucdhd', runtime['FDISBULL_SHSUCDHD_PACKAGE'], '--shsucdx', runtime['FDISBULL_SHSUCDX_PACKAGE'],
             '--freedos-runtime', runtime['FDISBULL_FREEDOS_RUNTIME'], '--nasm', runtime['NASM'],
             '--companion', str(game / 'SIDE.DAT')]
    env = dict(os.environ, PYTHONPATH=child_pythonpath())
    receipt = json.loads(subprocess.check_output(build, cwd=tmp_path, env=env, timeout=45))
    assert receipt['media']['mount_observed'] is False
    assert sha256(image.read_bytes()).hexdigest() == receipt['guest_profile']['boot_image']['sha256']
    with Project.create(database, target):
        pass
    tail = '  -p  CAFÉ.TXT '
    tool = ['--backend', 'qemu-dos', '--executable', runtime['FDISBULL_QEMU_DOS'], '--game-dir', str(game),
            '--dos-boot-image', str(image), '--dos-mcopy', runtime['FDISBULL_QEMU_DOS_MCOPY'],
            '--dos-arguments', tail, '--qemu-clock', 'virtual', '--qemu-transport', 'pipe',
            '--boot-timeout-ms', '30000', '--qemu-firmware', runtime['FDISBULL_QEMU_DOS_FIRMWARE']]
    with _dos_command(database, tool) as (invoke, launch):
        run = launch['run']
        info = invoke('debug-dos-process', run=run)
        assert info['command_tail']['hex'] == tail.encode('cp437').hex()
        base = info['source_mapping']['runtime_base']
        base = int(base, 0) if isinstance(base, str) else base
        point = invoke('debug-breakpoint', run=run, address=hex(base + done))['breakpoint_id']
        stopped = invoke('debug-run', run=run, timeout_ms=15000)
        assert stopped['outcome'] == 'breakpoint' and point in stopped['session']['stop_reason']['breakpoint_ids']
        invoke('debug-delete-breakpoint', run=run, breakpoint_id=point)
        region = invoke('debug-memory', run=run, address=hex(base + results), length=37, space='physical')
        data = bytes.fromhex(region['hex'])
        assert check_result(data, finished=True) == (0, 1, 1)
        exit_result = invoke('debug-run', run=run, timeout_ms=15000)
        assert exit_result['process']['termination']['code'] == 37
        closed = invoke('debug-stop', run=run)
        assert closed['closed'] and closed['process_reaped']
        history = invoke('debug-runs')['runs']
        assert len(history) == 1 and history[0]['ended'] and history[0]['metadata']['backend'] == 'qemu-dos'
    assert sha256(image.read_bytes()).hexdigest() == receipt['guest_profile']['boot_image']['sha256']
    if not legacy_loaded:
        assert 'fdisbull.dosbox_rpc' not in sys.modules
    record_property('command_tail', tail.encode('cp437').hex())
    record_property('exit_code', 37)
    record_property('owners_reaped', 1)


def test_receipt_cli_binds_disk_and_closes_on_eof(tmp_path, monkeypatch, record_property):
    import subprocess
    import sys
    from support.qemu_child_python import child_pythonpath

    runtime = tools()
    monkeypatch.setenv('FDISBULL_TARGET_STORE', str(tmp_path / 'objects'))
    game = tmp_path / 'game'
    game.mkdir()
    target, _ = client(game, runtime['NASM'], False)
    disc = media(tmp_path, 'iso')
    image = tmp_path / 'checked.img'
    report = build_cd_image(disc, image, freedos_runtime=runtime['FDISBULL_FREEDOS_RUNTIME'],
                            shsucdhd=runtime['FDISBULL_SHSUCDHD_PACKAGE'], shsucdx=runtime['FDISBULL_SHSUCDX_PACKAGE'],
                            nasm=runtime['NASM'], companions=[game / 'SIDE.DAT'])
    path = tmp_path / 'checked.json'
    path.write_text(json.dumps(report))
    db = tmp_path / 'checked.fdb'
    with Project.create(db, target, image='com'):
        pass
    command = [sys.executable, '-B', '-m', 'fdisbull.dos_session', str(db), '--backend', 'qemu-dos',
               '--prepared-cd', str(path), '--executable', runtime['FDISBULL_QEMU_DOS'], '--game-dir', str(game),
               '--dos-mcopy', runtime['FDISBULL_QEMU_DOS_MCOPY'], '--qemu-transport', 'pipe',
               '--qemu-firmware', runtime['FDISBULL_QEMU_DOS_FIRMWARE'], '--boot-timeout-ms', '20000']
    env = dict(os.environ, PYTHONPATH=child_pythonpath())
    good = subprocess.run(command, cwd=tmp_path, env=env, input=b'', stdout=subprocess.PIPE, timeout=60, check=True)
    result = json.loads(good.stdout)
    assert result['id'] == 'launch' and result['ok']
    with Project(db) as project:
        row, = project.debug_runs()['runs']
        assert row['id'] == result['result']['run'] and row['ended'] and row['metadata']['backend'] == 'qemu-dos'
        assert row['metadata']['process_disk']['original_boot_image']['sha256'] == report['guest_profile']['boot_image']['sha256']
    with image.open('r+b') as stream:
        stream.seek(-1, 2)
        stream.write(b'X')
    rejected = subprocess.run(command, cwd=tmp_path, env=env, input=b'', stdout=subprocess.PIPE, timeout=30)
    result = json.loads(rejected.stdout)
    assert rejected.returncode == 1 and result['id'] == 'launch' and result['ok'] is False
    assert 'profile input changed' in result['error']['message']
    with Project(db) as project:
        assert len(project.debug_runs()['runs']) == 1
    record_property('first_launch_closed', True)
    record_property('changed_image_refused', True)
