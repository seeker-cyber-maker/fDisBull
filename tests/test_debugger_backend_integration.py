"""Host-only regression checks for shared debugger and Player entry points."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from fdisbull import qemu_text_host, text_host
from fdisbull.project import Project


def test_rust_slot_inspection_retains_artifact_identity(tmp_path):
    source = tmp_path / 'PROGRAM.COM'
    source.write_bytes(bytes.fromhex('b8004ccd21'))
    header = b'{"program":"PROGRAM.COM"}'
    slot = b'RDOSSTAT\x01\x00' + len(header).to_bytes(4, 'little') + header + bytes(4) + b'payload'
    metadata = dict(format='rust-dos-native', backend='rust-dos', runtime_profile='rust-dos-debug-v1')
    with Project.create(tmp_path / 'test.fdb', source, image='com') as project:
        version = project.version()['id']
        with project.transaction(True):
            project.db.execute('INSERT INTO debug_runs VALUES (?,?,?,?,?,?)',
                               ('run', version, 'authored', None, 'stopped', '{}'))
        record = project._debug_artifact('run', 'slot', 'state', slot, metadata)
        info = project.debug_state_info(record['artifact'])
        assert info['artifact'] == record['artifact']
        assert info['version'] == version and info['sha256'] == record['sha256']
        assert info['header']['program'] == 'PROGRAM.COM'


def _config(**options):
    return dict(format='fdisbull-text-host-1', project='test.fdb', backend='program',
                game_dir='original', projection='revision', **options)


def test_rust_player_prepares_at_a_deterministic_stop():
    config = _config(backend_name='rust-dos', deterministic=True, real_mode=True, prepare_guest_ms=10)
    _, timeout = text_host._config(config)
    session = SimpleNamespace(backend_name='rust-dos', deterministic=True, spatial_policy=Mock(),
                              text_projection=Mock(return_value=SimpleNamespace()),
                              _rule_guest_slice=Mock(return_value=dict(outcome='guest_time', hook_hits=[],
                                                                       guest_elapsed_ms=10.25, status={'paused': True})))
    project = SimpleNamespace(debugger=Mock(return_value=nullcontext(session)))
    with text_host._client(project, config, timeout) as (actual, handle, preparation):
        assert actual is session and handle.checkpoint_timeout_ms == 30000
        assert preparation['guest_elapsed_ms'] == 10.25
    project.debugger.assert_called_once_with('program', 'original', version=None, backend='rust-dos',
                                             deterministic=True, real_mode=True, fair_play=False, spatial_mode=None)
    session._rule_guest_slice.assert_called_once_with(10, 30000)


def test_qemu_player_owns_its_launch_options(monkeypatch):
    config = _config(qemu_dos=dict(dos_boot_image='boot.img', dos_mcopy='mcopy',
                                   qemu_firmware='firmware', qemu_checkpoint_tool='qemu-img'),
                     bindings=[dict(name='board', space='physical', source_offset=0, length=3,
                                    expected_hex='eb0100', provenance='authored layout')])
    for option in [dict(backend_name='dosbox'), dict(backend_name='rust-dos'),
                   dict(deterministic=False), dict(real_mode=True)]:
        with pytest.raises(ValueError, match='qemu_dos'):
            text_host._config(config | option)
    _, timeout = text_host._config(config)
    project, client = object(), (object(), object(), None)
    open_player = Mock(return_value=nullcontext(client))
    monkeypatch.setattr(qemu_text_host, 'open_player', open_player)
    with text_host._client(project, config, timeout) as actual:
        assert actual is client
    open_player.assert_called_once_with(project, config, timeout)
