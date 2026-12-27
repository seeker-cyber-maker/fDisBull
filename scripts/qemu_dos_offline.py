#!/usr/bin/env python3
"""Build, install and exercise a local offline QEMU DOS client.

Only the Python client and its wheels travel in this zipapp. Supply an
independently provisioned FreeDOS runtime, firmware and tools at exercise time.
"""
from __future__ import annotations

import argparse
from email.parser import BytesParser
from hashlib import file_digest, sha256
from importlib import metadata
from io import BytesIO
import json
import os
from pathlib import Path
import platform
import re
import shutil
import struct
import subprocess
import sys
import sysconfig
import tempfile
from zipfile import ZipFile, ZipInfo


FORMAT = 'fdisbull-qemu-offline-client-1'
APPLICATIONS = {'fdisbull': 'core', 'fdisbull-core': 'shared', 'fdisbull-player': 'player'}
DEPENDENCIES = {'capstone', 'iced-x86', 'lief', 'pillow', 'z3-solver', 'zstandard'}
PACKAGES = set(APPLICATIONS) | DEPENDENCIES
# NASM -f bin of src/fdisbull/dos_guest/offline_keys.asm.
MODULE = bytes.fromhex(
    '0e1fb81300cd10fcbac803b001ee42be6500b90600f36eb800a08ec0b401cd16'
    '740631c0cd16ebf49031c0cd16a300013c6174093c627528b80202eb03b80101'
    '31ffb9007df3ab90b401cd1674fa31c0cd163c1b750ab80300cd10b8254ccd21'
    'b8014ccd213f0000003f004b45593128004700')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def normalized(name):
    return re.sub('[-_.]+', '-', name).lower()


def target():
    return dict(os=platform.system(), machine=platform.machine(),
                python=sys.implementation.cache_tag, abi=sysconfig.get_config_var('SOABI'))


def identify(path, name):
    require(path.is_file() and re.fullmatch(r'[a-zA-Z0-9_.+-]+\.whl', path.name)
            and len(path.name.split('-')) in (5, 6)
            and normalized(path.name.split('-')[0]) == name, f'Invalid wheel for {name}')
    with ZipFile(path) as wheel:
        files = [key for key in wheel.namelist() if key.endswith('.dist-info/METADATA')]
        require(len(files) == 1, f'Ambiguous metadata for {name}')
        info = BytesParser().parsebytes(wheel.read(files[0]), headersonly=True)
    require(normalized(info.get('Name', '')) == name and info.get('Version')
            == path.name.split('-')[1], f'Wheel metadata disagrees for {name}')
    return dict(name=path.name, version=info['Version'], size_bytes=path.stat().st_size, sha256=digest(path))


def requirements(wheels):
    return ''.join(f'./wheels/{row["name"]} --hash=sha256:{row["sha256"]}\n'
                   for _, row in sorted(wheels.items()))


def release_wheels(artifacts, receipt):
    """Use the release validator only on the build host, including under python -I."""
    import importlib.util

    path = Path(__file__).resolve().parent / 'ci/package_contract.py'
    spec = importlib.util.spec_from_file_location('package_contract', path)
    contract = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(contract)
    source = contract.loads(receipt)
    require(isinstance(source, dict), 'Expected a package receipt object')
    pins = contract.validate(source, source.get('source_commit'))
    paths = {role: artifacts / pins[role]['name'] for role in contract.WHEELS}
    contract.verify_wheels(pins, paths)
    # The application and Player share a release version. The shared library
    # has its own version, pinned exactly by the application wheel metadata.
    wheels = {name: dict(pins[role], version=source['shared_version' if role == 'shared' else 'version'])
              for name, role in APPLICATIONS.items()}
    return source['source_commit'], wheels


def build(artifacts, payloads, wheelhouses, output):
    receipt = payloads.read_bytes()
    commit, wheels = release_wheels(artifacts, receipt)
    paths = {name: artifacts / row['name'] for name, row in wheels.items()}
    for directory in wheelhouses:
        require(directory.is_dir(), 'Expected a local wheelhouse directory')
        for path in sorted(directory.glob('*.whl')):
            name = normalized(path.name.split('-')[0])
            if name in DEPENDENCIES:
                require(name not in paths, f'Ambiguous wheel for {name}')
                paths[name] = path
    require(set(paths) == PACKAGES, f'Missing wheels {sorted(PACKAGES - paths.keys())}')
    wheels.update((name, identify(paths[name], name)) for name in sorted(DEPENDENCIES))
    code = Path(__file__).read_bytes()
    manifest = dict(format=FORMAT, target=target(), source_commit=commit,
                    payloads_sha256=sha256(receipt).hexdigest(), code_sha256=sha256(code).hexdigest(), wheels=wheels)
    # Stable timestamps, modes, order and stored wheel bytes. Never collect a directory recursively.
    with ZipFile(output, 'x') as z:
        z.writestr(ZipInfo('__main__.py'), code)
        z.writestr(ZipInfo('manifest.json'), json.dumps(manifest, sort_keys=True, indent=2) + '\n')
        z.writestr(ZipInfo('requirements.txt'), requirements(wheels))
        for name, row in sorted(wheels.items()):
            data = paths[name].read_bytes()
            require(len(data) == row['size_bytes'] and sha256(data).hexdigest() == row['sha256'],
                    f'Changed wheel for {name}')
            z.writestr(ZipInfo('wheels/' + row['name']), data)
    return dict(source_commit=commit, target=manifest['target'], sha256=digest(output))


def unpack(bundle, root=None):
    with ZipFile(bundle) as z:
        manifest = json.loads(z.read('manifest.json'))
        require(manifest['format'] == FORMAT and manifest['target'] == target(), 'Incompatible client target')
        require(sha256(z.read('__main__.py')).hexdigest() == manifest['code_sha256'], 'Changed client code')
        wheels = manifest['wheels']
        require(isinstance(wheels, dict) and set(wheels) == PACKAGES, 'Incomplete wheel set')
        expected = ['__main__.py', 'manifest.json', 'requirements.txt']
        for name, row in sorted(wheels.items()):
            require(isinstance(row, dict) and set(row) == {'name', 'version', 'size_bytes', 'sha256'}
                    and type(row['size_bytes']) is int and row['size_bytes'] > 0
                    and isinstance(row['sha256'], str) and re.fullmatch('[0-9a-f]{64}', row['sha256']),
                    f'Invalid wheel record for {name}')
            filename = row['name']
            require(isinstance(filename, str) and re.fullmatch(r'[a-zA-Z0-9_.+-]+\.whl', filename)
                    and len(filename.split('-')) in (5, 6)
                    and normalized(filename.split('-')[0]) == name, 'Invalid wheel name')
            require(row['version'] == filename.split('-')[1], f'Invalid wheel version for {name}')
            expected.append('wheels/' + filename)
        require(sorted(z.namelist()) == sorted(expected), 'Unexpected, missing or duplicate archive member')
        locked = requirements(wheels).encode()
        require(z.read('requirements.txt') == locked, 'Changed offline requirements')
        if root:
            (root / 'wheels').mkdir()
            (root / 'requirements.txt').write_bytes(locked)
        for item in expected[3:]:
            row = wheels[normalized(Path(item).name.split('-')[0])]
            data = z.read(item)
            require(len(data) == row['size_bytes'] and sha256(data).hexdigest() == row['sha256'],
                    f'Changed wheel {item}')
            if root:
                (root / item).write_bytes(data)
    return manifest


def install(bundle, destination):
    destination = destination.absolute()
    require(not destination.exists() and not destination.is_symlink(), 'Use a new venv destination')
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        root = Path(tmp)
        unpack(bundle, root)
        env = {k: v for k, v in os.environ.items() if not k.startswith(('PYTHON', 'PIP_', 'FDISBULL_'))}
        env.update(PIP_CONFIG_FILE=os.devnull, PIP_NO_INDEX='1', TMPDIR=tmp)

        def run(python, *args, capture=False):
            return subprocess.run([python, '-I', '-B', *args], cwd=root, env=env, check=True,
                                  stdout=subprocess.PIPE if capture else sys.stderr, text=True).stdout

        destination.mkdir(mode=0o700)
        run(sys.executable, '-m', 'venv', destination)
        python = destination / 'bin/python3'
        pip = ('-m', 'pip', '--isolated', '--disable-pip-version-check', '--no-cache-dir')
        run(python, *pip, 'install', '--no-index', '--no-deps', '--no-compile', '--require-hashes',
            '-r', 'requirements.txt')
        run(python, *pip, 'check')
        return json.loads(run(python, bundle, 'check', capture=True))


def installed(bundle, manifest):
    require(sys.flags.isolated and sys.prefix != sys.base_prefix, 'Run with the new venv Python and -I')
    site = Path(sysconfig.get_path('purelib')).resolve()
    cfg = Path(sys.prefix, 'pyvenv.cfg').read_text().lower().splitlines()
    require(site.is_relative_to(Path(sys.prefix).resolve()) and 'include-system-site-packages = false' in cfg,
            'Expected a private venv without global packages')
    checked = {}
    with ZipFile(bundle) as archive:
        for name, row in manifest['wheels'].items():
            dist = metadata.distribution(name)
            require(dist.version == row['version'] and Path(dist.locate_file('')).resolve() == site,
                    f'Unexpected installed distribution for {name}')
            if name in APPLICATIONS:
                prefix = name.replace('-', '_') + '/'
                with ZipFile(BytesIO(archive.read('wheels/' + row['name']))) as wheel:
                    members = {entry for entry in wheel.namelist()
                               if entry.startswith(prefix) and not entry.endswith('/')}
                    require(prefix + '__init__.py' in members, f'Incomplete application wheel for {name}')
                    for entry in members:
                        path = (site / entry).resolve()
                        require(path.is_relative_to(site) and path.read_bytes() == wheel.read(entry),
                                f'Installed application differs at {entry}')
                    checked[name] = len(members)
    return checked


def check_player(root):
    from fdisbull_player import LiveSession, LocalRuntime

    scene = {
        'format': 'fdisbull-text-slice-1', 'state': {'count': 0},
        'context': {'id': 'room', 'title': 'Authored room', 'description': 'Offline acceptance fixture.'},
        'objects': [{'id': 'lever', 'label': 'lever', 'aliases': [],
                     'description': 'An authored lever.', 'verbs': ['press']}],
        'actions': [{'verb': 'press', 'target': 'lever', 'item': None,
                     'steps': [{'ticks': 1, 'effects': [{'op': 'add', 'key': 'count', 'value': 1}]}],
                     'message': 'Lever pressed.'}]}
    saved = LiveSession(LocalRuntime(scene, root)).run_turn(['press lever'])
    resumed = LocalRuntime(scene, root)
    turn = LiveSession(resumed).run_turn(['look'])
    require(saved['status'] == 'complete' and saved['checkpoint']['status'] == 'saved'
            and turn['restore']['status'] == 'restored' and turn['checkpoint']['status'] == 'saved'
            and resumed.state['count'] == resumed.tick == 1, 'Player turn did not resume exactly once')


def check(bundle):
    manifest = unpack(bundle)
    checked = installed(bundle, manifest)
    from fdisbull import memory_search
    from fdisbull.proofs import check_equivalence
    from fdisbull_core import memory_search as shared_search

    require(memory_search.start_search is shared_search.start_search, 'Shared core import mismatch')
    spec = {'format': 'fdisbull-proof-1', 'scope': 'authored 8-bit offline arithmetic',
            'variables': {'x': 8}, 'assumptions': [],
            'left': {'op': 'add', 'args': [{'var': 'x'}, {'const': 1, 'width': 8}]}, 'right': {'var': 'x'}}
    negative = check_equivalence(spec)['status']
    positive = check_equivalence(dict(spec, right=spec['left']))['status']
    require(negative == 'counterexample' and positive == 'equivalent_under_assumptions',
            'Expected both solver decisions')
    with tempfile.TemporaryDirectory() as tmp:
        check_player(Path(tmp) / 'saves')
    return dict(format=FORMAT, source_commit=manifest['source_commit'], archive_sha256=digest(bundle),
                target=target(), python=platform.python_version(), verified_members=checked,
                versions={n: row['version'] for n, row in manifest['wheels'].items()},
                solver=[negative, positive], player_turn_resumed=True)


def executable():
    body = MODULE.ljust(1024, b'\0')
    header = bytearray(32)
    header[:2] = b'MZ'
    size = len(header) + len(body)
    struct.pack_into('<13H', header, 2, size % 512, (size + 511) // 512, 0, 2, 0, 0xffff,
                     0, 0x400, 0, 0, 0, 0x1c, 0)
    return bytes(header) + body


def park(debug, address):
    point = debug.breakpoint(address)['breakpoint_id']
    try:
        result = debug.run(timeout_ms=15000)
        require(result['outcome'] == 'breakpoint' and point in result['session']['stop_reason']['breakpoint_ids'],
                'Guest did not reach the authored keyboard boundary')
    finally:
        debug.delete_breakpoint(point)


def draw(debug, base, key, expected, rgb):
    _, drawn = struct.unpack('<HH', MODULE[-4:])
    debug.frame_inputs([dict(key=key, pressed=True)])
    park(debug, base + drawn)
    word = debug.memory(base + 0x100, space='physical', length=2)['hex']
    require(word == expected, f'Unexpected BIOS word for {key}')
    debug.frame_inputs([dict(key=key, pressed=False)])
    debug.video_frame_start()
    screen = debug.screenshot(f'{key}.png', advance_source_frames=3)
    meta = screen['metadata']
    pixels = sha256(bytes(rgb) * 64000).hexdigest()
    require(meta['completed_source_raster'] and meta['pixel_sha256'] == pixels,
            f'Wrong VGA source raster after {key}')
    return dict(key=key, bios_hex=word, pixel_sha256=pixels, png_sha256=screen['sha256'])


def keys(root, options, hashes):
    from fdisbull.project import Project
    from PIL import Image

    database = root / 'private.fdb'
    directory = root / 'guest'
    directory.mkdir()
    program = directory / 'KEY.EXE'
    program.write_bytes(executable())
    ready, _ = struct.unpack('<HH', MODULE[-4:])
    with Project.create(database, program) as project:
        with project.debugger(options['executable'], directory, backend='qemu-dos',
                              qemu_transport='pipe', qemu_clock='virtual', qemu_retrace='precise',
                              boot_timeout_ms=15000, **{k: v for k, v in options.items() if k != 'executable'}) as debug:
            disk = debug.metadata['process_disk']
            require(debug.metadata['backend'] == 'qemu-dos'
                    and debug.vm.inputs['qemu']['sha256'] == hashes['executable']
                    and debug.vm.inputs['checkpoint_tool']['sha256'] == hashes['qemu_checkpoint_tool']
                    and disk['mcopy']['sha256'] == hashes['dos_mcopy']
                    and debug._workspace_runtime_component['files']['system.img']['sha256'] == hashes['freedos_image']
                    and disk['program']['source_sha256'] == sha256(executable()).hexdigest(),
                    'Unexpected FreeDOS runtime or program')
            base = debug.dos_process_info()['source_mapping']['runtime_base']
            if isinstance(base, str):
                base = int(base, 0)
            park(debug, base + ready)
            origin, first = debug.session_id, debug.vm.process
            stopped = debug.call('session.status', dict(session_id=origin))
            require(stopped['state'] == 'stopped' and stopped.get('pending_events') is not None,
                    'Expected a paused QEMU with pending event support')
            require(debug.memory(base + 0x100, space='physical', length=2)['hex'] == '0000',
                    'Expected an empty BIOS result before input')
            state = debug.save_state('keys.qcow2')
            a = draw(debug, base, 'a', '611e', (255, 0, 0))
            debug.load_state(state['artifact'])
            second = debug.vm.process
            require(debug.session_id != origin and first is not second and first.poll() == 0,
                    'Expected a restored DOS session with its previous owner reaped')
            word = debug.memory(base + 0x100, space='physical', length=2)['hex']
            require(word == '0000', 'BIOS input survived restore to the pre-input checkpoint')
            b = draw(debug, base, 'b', '6230', (0, 255, 0))
            debug.frame_inputs([dict(key='escape', pressed=True)])
            done = debug.run(timeout_ms=15000)
            require(done['outcome'] == 'guest_exit' and done['process']['termination']['code'] == 37,
                    'Expected the authored DOS exit 37')
        require(second.poll() == 0, 'Restored machine did not exit cleanly')
    with Project(database) as project:
        rows = {r['sha256']: r for r in project.debug_artifacts()['artifacts']}
        require(state['sha256'] in rows, 'Missing stored checkpoint')
        for run in (a, b):
            row = rows[run['png_sha256']]
            path = root / (run['key'] + '.png')
            project.debug_export(row['id'], path)
            require(digest(path) == run['png_sha256'], 'Stored PNG hash mismatch')
            with Image.open(path) as image:
                require(image.format == 'PNG' and image.size == (320, 200)
                        and sha256(image.convert('RGB').tobytes()).hexdigest() == run['pixel_sha256'],
                        'Reopened VGA pixels differ')
    return dict(mz_sha256=digest(program), original=a, restored=b, restored_buffer_hex=word,
                checkpoint_sha256=state['sha256'], machines_reaped=2, exit_code=37, project_reopened=True)


def exercise(bundle, args):
    options = {k: str(Path(getattr(args, k)).expanduser().absolute()) for k in
               ('executable', 'qemu_checkpoint_tool', 'dos_mcopy', 'freedos_runtime', 'qemu_firmware')}
    root = args.output.absolute()
    root.mkdir(mode=0o700)
    # These settings apply only to this single-purpose zipapp process.
    for key in list(os.environ):
        if key.startswith('FDISBULL_') or 'DOSBOX' in key:
            del os.environ[key]
    os.environ.update(PATH=os.defpath, FDISBULL_TARGET_STORE=str(root / 'objects'),
                      FDISBULL_OUTPUT_ARTIFACT_DIR=str(root / 'artifacts'))
    require(not any(shutil.which(n) for n in ('dosbox-x', 'dosbox')), 'Expected a DOSBox-free exercise PATH')
    result = check(bundle)
    from fdisbull.doctor import doctor

    report = doctor(backend='qemu-dos', qemu_transport='pipe', output=root / 'doctor', **options)
    require(report['status'] == 'passed' and report['process_cleanup']['reaped']
            and not report['process_cleanup']['forced'], 'FreeDOS doctor failed, see the private doctor receipt')
    guest = report['freedos']
    require(guest['original'] == guest['restored'] == {'buffer_hex': '41424344', 'exit_code': 37},
            'FreeDOS continuation disagrees')
    result.update(backend='qemu-dos', inputs=report['input_sha256'], doctor=guest,
                  doctor_cleanup=report['process_cleanup'], keyboard=keys(root, options, report['input_sha256']))
    result['dosbox_transport_loaded'] = 'fdisbull.dosbox_rpc' in sys.modules
    require(not result['dosbox_transport_loaded'], 'The QEMU client loaded the DOSBox transport')
    (root / 'result.json').write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    parser = cli.add_subparsers(dest='command', required=True)
    bundle = Path(sys.argv[0]).absolute()
    if bundle.suffix != '.pyz':
        pack = parser.add_parser('build', help='create a new .pyz from local artifacts')
        for key in ('artifacts', 'payloads', 'output'):
            pack.add_argument('--' + key, required=True, type=Path)
        pack.add_argument('--wheelhouse', required=True, action='append', type=Path)
    else:
        parser.add_parser('install', help='install and check a private venv').add_argument('destination', type=Path)
        parser.add_parser('check', help='check this installation without starting QEMU')
        guest = parser.add_parser('exercise', help='check this installation and start QEMU DOS')
        for key in ('executable', 'qemu-checkpoint-tool', 'qemu-firmware', 'dos-mcopy', 'freedos-runtime', 'output'):
            guest.add_argument('--' + key, required=True, type=Path)
    args = cli.parse_args()
    if args.command == 'build':
        require(args.output.suffix == '.pyz', 'Expected an output ending in .pyz')
        result = build(args.artifacts, args.payloads, args.wheelhouse, args.output)
    elif args.command == 'install':
        result = install(bundle, args.destination)
    elif args.command == 'check':
        result = check(bundle)
    else:
        result = exercise(bundle, args)
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
