"""End-to-end acceptance of the local Python zipapp on a matching POSIX host."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from scripts import qemu_dos_offline as client


def test_offline_client_installs_and_replays_keys_on_freedos(tmp_path, record_property):
    names = {
        'artifacts': 'FDISBULL_OFFLINE_ARTIFACTS', 'payloads': 'FDISBULL_OFFLINE_PAYLOADS',
        'wheelhouses': 'FDISBULL_OFFLINE_WHEELHOUSES', 'executable': 'FDISBULL_QEMU_DOS',
        'qemu-firmware': 'FDISBULL_QEMU_DOS_FIRMWARE', 'qemu-checkpoint-tool': 'FDISBULL_QEMU_IMG',
        'freedos-runtime': 'FDISBULL_FREEDOS_RUNTIME', 'dos-mcopy': 'FDISBULL_QEMU_DOS_MCOPY',
    }
    missing = [name for name in names.values() if not os.environ.get(name)]
    if missing:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_OFFLINE') == '1':
            pytest.fail('Missing local client inputs ' + ', '.join(missing))
        pytest.skip('Select offline client artifacts, wheelhouses and QEMU DOS tools')
    inputs = {key: os.environ[name] for key, name in names.items()}
    bundle = tmp_path / 'client.pyz'
    venv = tmp_path / 'env'
    output = tmp_path / 'run'
    payloads = Path(inputs.pop('payloads'))
    wheels = [Path(p) for p in inputs.pop('wheelhouses').split(os.pathsep) if p]
    built = client.build(Path(inputs.pop('artifacts')), payloads, wheels, bundle)
    receipt = json.loads(payloads.read_bytes())
    assert built['source_commit'] == receipt['source_commit']
    installed = client.install(bundle, venv)
    assert installed['source_commit'] == built['source_commit']
    assert installed['archive_sha256'] == built['sha256']
    assert set(installed['verified_members']) == {'fdisbull', 'fdisbull-core', 'fdisbull-player'}
    assert installed['versions']['fdisbull-core'] == receipt['shared_version']
    assert installed['versions']['fdisbull'] == installed['versions']['fdisbull-player'] == receipt['version']
    assert installed['player_turn_resumed'] and installed['solver'] == ['counterexample', 'equivalent_under_assumptions']
    args = [item for key, value in inputs.items() for item in ('--' + key, str(Path(value).absolute()))]
    env = {k: v for k, v in os.environ.items() if not k.startswith(('FDISBULL_', 'PYTHON')) and 'DOSBOX' not in k}
    env['PATH'] = os.defpath
    command = [venv / 'bin/python3', '-I', '-B', bundle, 'exercise', *args, '--output', output]
    returned = subprocess.check_output(command, cwd=tmp_path, env=env, text=True)
    result = json.loads((output / 'result.json').read_bytes())
    assert result == json.loads(returned)
    assert all(result[k] == v for k, v in installed.items())
    assert result['backend'] == 'qemu-dos'
    assert result['dosbox_transport_loaded'] is False
    assert result['doctor']['project_reopened'] and not result['doctor']['original_directory_available']
    assert result['doctor_cleanup'] == dict(spawned=4, reaped=True, forced=False)
    keys = result['keyboard']
    assert keys['machines_reaped'] == 2 and keys['project_reopened'] and keys['exit_code'] == 37
    assert keys['original']['bios_hex'] == '611e' and keys['restored_buffer_hex'] == '0000'
    assert keys['restored']['bios_hex'] == '6230'
    for phase, name, rgb in (('original', 'a', (255, 0, 0)), ('restored', 'b', (0, 255, 0))):
        assert keys[phase]['pixel_sha256'] == client.sha256(bytes(rgb) * 64000).hexdigest()
        assert keys[phase]['png_sha256'] == client.digest(output / f'{name}.png')
        record_property('offline_' + phase + '_pixels', keys[phase]['pixel_sha256'])
    record_property('offline_commit', installed['source_commit'])
    record_property('offline_archive_sha256', installed['archive_sha256'])
    record_property('offline_reaped', keys['machines_reaped'] + result['doctor_cleanup']['spawned'])
    record_property('offline_mz_sha256', keys['mz_sha256'])
