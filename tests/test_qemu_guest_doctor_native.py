"""Installed guest doctor exercises a verified FreeDOS component, without DOSBox."""
import hashlib
import json
import os
from pathlib import Path

import pytest

from fdisbull import cli
from fdisbull.doctor import doctor
from fdisbull.freedos_runtime import runtime_info
from support.dos_process_fixture import digest


def _inputs():
    values = {option: os.environ.get(name) for option, name in (
        ('executable', 'FDISBULL_QEMU_DOS'), ('qemu_firmware', 'FDISBULL_QEMU_DOS_FIRMWARE'),
        ('freedos_runtime', 'FDISBULL_FREEDOS_RUNTIME'), ('dos_mcopy', 'FDISBULL_QEMU_DOS_MCOPY'),
        ('qemu_checkpoint_tool', 'FDISBULL_QEMU_IMG'))}
    missing = [k for k, value in values.items() if not value]
    if missing:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_GUEST_DOCTOR') == '1':
            pytest.fail('Missing DOS doctor inputs: ' + ', '.join(missing))
        pytest.skip('Select the installed QEMU FreeDOS doctor inputs')
    return dict(values, backend='qemu-dos', qemu_transport='pipe')


@pytest.mark.parametrize('route', ['python', 'cli'])
def test_installed_guest_doctor_reopens_and_continues_one_dos_file(
        tmp_path, route, monkeypatch, capsys, record_property):
    options = _inputs()
    # An explicitly selected runtime must win over an unusable default.
    monkeypatch.setenv('FDISBULL_FREEDOS_RUNTIME', str(tmp_path / 'unused-default'))
    caller = tmp_path / 'unrelated'
    monkeypatch.setenv('FDISBULL_TARGET_STORE', str(caller))
    output = tmp_path / 'evidence'
    before = runtime_info(options['freedos_runtime'])
    if route == 'python':
        report = doctor(**options, output=output)
    else:
        args = [part for key, value in options.items() for part in ('--' + key.replace('_', '-'), value)]
        monkeypatch.setenv('FDISBULL_MAX_OUTPUT_BYTES', '1048576')
        code = cli.main(['doctor', *args, '--output', str(output)])
        response = json.loads(capsys.readouterr().out)
        assert code == 0 and response['ok'], response
        report = response['result']
    assert report['status'] == 'passed', report['checks']
    assert report['backend'] == 'qemu-dos' and report['guest_os_validation'] == 'passed'
    assert report['native_state_restored'] is True
    assert all(step['status'] == 'passed' for step in report['checks'])
    assert report['process_cleanup'] == dict(spawned=4, reaped=True, forced=False)
    assert not caller.exists()
    assert json.loads((output / 'receipt.json').read_text()) == report
    assert {p.name for p in output.iterdir()} == {'receipt.json', 'trace.json', 'frame.png'}
    for name in ('trace.json', 'frame.png'):
        assert digest(output / name) == report['artifacts'][name]['sha256']
    guest = report['freedos']
    boot = guest['boot_observation']
    assert boot['paused'] and boot['cpu_unchanged']
    if boot['pending_events'] is not None:
        assert 0 <= boot['pending_events'] <= 64 and boot['wait_ms'] == 0
    else:
        assert boot['wait_ms'] == 1100
    assert boot['revision_after'] >= boot['revision_before']
    assert guest['first_read_hex'] == '41420000'
    assert guest['restored'] == guest['original'] == dict(buffer_hex='41424344', exit_code=37)
    assert guest['project_reopened'] and guest['replacement_session']
    assert guest['original_files_unchanged'] and guest['guest_machines_reaped'] == 3
    assert not guest['original_directory_available'] and not guest['host_files_restored']
    assert guest['program_sha256'] == '0135b3fdabdbf0cc89d9127dc243bfb98a4cba8a8e5105f32bc27dd5321e8509'
    assert len(bytes.fromhex(guest['checkpoint_sha256'])) == hashlib.sha256().digest_size
    for name in ('executable', 'dos_mcopy', 'qemu_checkpoint_tool'):
        assert report['input_sha256'][name] == digest(Path(options[name]))
    assert report['input_sha256']['freedos_image'] == before['files']['system.img']['sha256']
    assert runtime_info(options['freedos_runtime']) == before
    record_property('guest_doctor_program', guest['program_sha256'])
    record_property('guest_doctor_checkpoint', guest['checkpoint_sha256'])
    record_property('guest_doctor_image', report['input_sha256']['freedos_image'])
    record_property('guest_doctor_buffer', guest['restored']['buffer_hex'])
    record_property('guest_doctor_exit', guest['restored']['exit_code'])
    record_property('guest_doctor_machines', report['process_cleanup']['spawned'])
    record_property('guest_doctor_boot_revision_delta', boot['revision_after'] - boot['revision_before'])
    record_property('guest_doctor_boot_wait_ms', boot['wait_ms'])
