"""Native opt-in disk-mode isolation on the same binary and authored DOS program."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from fdisbull.project import Project
from fdisbull.qemu_dos_checkpoint import _compatibility
from support.dos_process_fixture import com_exit, digest


def test_checkpoint_requires_origin_disk_read_profile(tmp_path, record_property):
    if os.environ.get('FDISBULL_REQUIRE_QEMU_SYNC_PIO_CHECKPOINT') != '1':
        pytest.skip('Requires the candidate IDE PIO producer and a private DOS boot image')
    env = os.environ
    qemu = Path(env['FDISBULL_QEMU_DOS']).resolve(strict=True)
    boot = Path(env['FDISBULL_QEMU_DOS_BOOT_IMAGE']).resolve(strict=True)
    before = digest(boot)
    record_property('producer_sha256', digest(qemu))
    root = tmp_path / 'application'
    root.mkdir()
    path = root / 'RETURN.COM'
    code = com_exit(42)
    path.write_bytes(code)
    database = tmp_path / 'disk-mode.fdb'
    with Project.create(database, path, image='com') as project:
        def launch(mode):
            return project.debugger(str(qemu), root, backend='qemu-dos', dos_directory=str(root),
                dos_boot_image=str(boot), dos_mcopy=env['FDISBULL_QEMU_DOS_MCOPY'],
                dos_startup_batch='FDAUTO.BAT', qemu_clock='virtual', qemu_transport='pipe',
                qemu_checkpoint_tool=env['FDISBULL_QEMU_IMG'], qemu_disk_read_profile=mode,
                qemu_firmware=env['FDISBULL_QEMU_DOS_FIRMWARE'], boot_timeout_ms=60000)

        # Only this immutable machine option may differ. Both archives use
        # the same project, directory contents, firmware and running producer.
        def assert_hint(item, mode):
            assert ('disk_read_profile' in item) == (mode is not None)
            assert item.get('disk_read_profile') == mode

        modes = (None, 'sync-pio')
        identity, saved = {}, {}
        for mode in modes:
            with launch(mode) as debug:
                owner = debug.vm.process
                identity[mode] = _compatibility(debug)
                assert_hint(debug.call('agent.capabilities')['checkpoints'], mode)
                receipt = debug.call('state.save', dict(session_id=debug.session_id))
                assert_hint(receipt, mode)
                saved[mode] = (receipt, debug.save_machine_state())
            assert owner.poll() is not None
            listings = {item['id']: item for item in project.debug_artifacts()['artifacts']}
            for item in saved[mode]:
                assert_hint(listings[item['artifact']]['metadata'], mode)
                assert_hint(project.debug_state_info(item['artifact']), mode)
        assert 'disk_read_profile' not in identity[None]['machine']
        assert identity['sync-pio']['machine'].pop('disk_read_profile') == 'sync-pio'
        assert identity['sync-pio'] == identity[None]

        for mode, other in (modes, modes[::-1]):
            with launch(mode) as debug:
                owner = debug.vm.process
                pc = debug.registers()['linear_pc']
                epoch = debug.dos_process_info()['capture_epoch']
                sid = debug.session_id
                def rpc_load(item):
                    return debug.call('state.load', dict(session_id=sid, artifact=item['artifact'],
                                                         sha256=item['sha256'], timeout_ms=60000))
                for load, artifact in ((rpc_load, saved[other][0]),
                                       (debug.load_state, saved[other][0]['artifact']),
                                       (debug.load_machine_state, saved[other][1]['artifact'])):
                    with pytest.raises(ValueError, match='runtime identity differs'):
                        load(artifact)
                    assert debug.vm.process is owner and owner.poll() is None
                    assert debug.registers()['linear_pc'] == pc and debug.session_id == sid
                    assert debug.dos_process_info()['capture_epoch'] == epoch
                # A valid archive must still replace the original VM, retain
                # its selected policy and complete the same DOS return.
                reply = rpc_load(saved[mode][0])
                assert_hint(reply, mode)
                assert_hint(debug.call('agent.capabilities')['checkpoints'], mode)
                assert reply['previous_session_id'] == sid and reply['session_id'] == debug.session_id != sid
                with pytest.raises(ValueError, match='session_id'):
                    rpc_load(saved[mode][0])
                restored = reply['native_result']
                assert_hint(restored, mode)
                assert owner.poll() is not None and restored['capture_epoch'] != epoch
                assert debug.vm.machine_configuration.get('disk_read_profile') == mode
                replacement = debug.vm.process
                outcome = debug.run(timeout_ms=5000)
                assert outcome['outcome'] == 'guest_exit'
                assert outcome['process']['termination']['code'] == 42
            assert replacement.poll() is not None
    assert path.read_bytes() == code and digest(boot) == before
    record_property('cross_mode_refusals', 6)
    record_property('matching_process_restores', 2)
