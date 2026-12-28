"""Opt-in EDR-DOS tests using a private QEMM disk with the packaged QPI helper."""
import base64
import os
from pathlib import Path
import shutil
import struct

import pytest

from fdisbull.project import Project
from fdisbull.qemm_runtime import _FATVolume, prepare_qemm_profile
from fdisbull.qpi import probe_bytes
from support import ems_window
from support.vendor_receiver import receive_vendor, serve
from support.dos_process_fixture import (com_exit, digest, mz_exit, relocated_module, resident_com,
                                         write_image_files)
from support.dos_memory_services import ems_client, xms_client, hma_client
from support.qemm_io import handles, io_client
from test_qemu_dos_process_native import assert_completion, live_word
from test_qemu_dos_memory_services_native import stop


@pytest.fixture
def qemm_disk(tmp_path, record_property):
    names = ('FDISBULL_QEMM_IMAGE', 'FDISBULL_QEMM_IMAGE_SHA256', 'FDISBULL_QEMU_DOS',
             'FDISBULL_QEMU_IMG', 'FDISBULL_QEMU_DOS_FIRMWARE')
    missing = [key for key in names if not os.environ.get(key)]
    if missing:
        if os.environ.get('FDISBULL_REQUIRE_QEMM_NATIVE') == '1':
            pytest.fail('Missing private QEMM inputs ' + ', '.join(missing))
        pytest.skip('Select the private EDR-DOS QEMM campaign')
    source = Path(os.environ[names[0]]).resolve(strict=True)
    pin = os.environ[names[1]]
    assert digest(source) == pin
    disk = tmp_path / 'edr.img'
    shutil.copyfile(source, disk)
    assert digest(disk) == pin
    profile = prepare_qemm_profile(disk, config_name='DCONFIG.SYS')
    volume = _FATVolume(disk.read_bytes())
    assert volume.read(r'\FDQPI.COM', maximum=65536) == probe_bytes()[0]
    exe, tool, firmware = (Path(os.environ[name]).resolve(strict=True) for name in names[2:])
    record_property('image_sha256', pin)
    record_property('driver_sha256', profile['qemm_driver']['sha256'])
    record_property('configuration_sha256', profile['config_sys']['sha256'])
    record_property('qemu_sha256', digest(exe))
    record_property('qemu_img_sha256', digest(tool))
    yield disk, str(exe), dict(backend='qemu-dos', qemu_transport='pipe', guest_profile=profile,
                               qemu_firmware=str(firmware), qemu_checkpoint_tool=str(tool))
    assert digest(source) == pin


def virtual(debug, address, size):
    return bytes.fromhex(debug.memory(address, length=size, space='virtual')['hex'])


def qpi_ready(debug):
    program, asset = probe_bytes()
    for _ in range(24):
        stop = debug.run(timeout_ms=500)
        assert stop['outcome'] == 'timeout', stop
        regs = debug.registers()
        ip = int(regs['instruction_pointer'], 16)
        if (regs['cpu_mode'] == 'v86' and asset['ready_com_offset'] <= ip < asset['ready_com_offset'] + 7
                and live_word(regs, 'edi', 'rdi') == asset['report_com_offset']
                and live_word(regs, 'ecx', 'rcx') == asset['report_length']):
            base = int(regs['address_state']['segments']['cs']['base'], 16)
            if virtual(debug, base + 0x100, asset['mode_file_offset']) == program[:asset['mode_file_offset']]:
                assert regs['address_state']['paging'] is True
                assert regs['address_state']['machine_vcpus'] == 1
                assert int(regs['address_state']['segments']['es']['base'], 16) == base
                return base
    pytest.fail(f"QPI helper did not reach its V86 report loop, last mode {regs['cpu_mode']} IP {ip:#x}")


def test_qemm_report_and_manager_survive_fresh_owner(tmp_path, qemm_disk, record_property):
    disk, executable, options = qemm_disk
    database = tmp_path / 'qpi.fdb'
    _, asset = probe_bytes()
    with Project.create(database, disk, arch='x86', bits=32, base=0, entry=0) as project, \
            project.debugger(executable, tmp_path, **options) as debug:
        base = qpi_ready(debug)
        report = base + asset['report_com_offset']
        result = debug.qemm_observe(report)
        assert result['observation']['complete'] and result['observation']['active'] is True
        assert result['report']['mappings']['captured_pages'] == 272
        assert result['observation']['version'] == '9.00'
        record_property('qpi_version', result['observation']['version'])
        record_property('qpi_sha256', result['report']['sha256'])
        record_property('qpi_captured_pages', result['report']['mappings']['captured_pages'])
        saved = debug.save_state()
        original = debug.vm.process
        first_run = debug.run_id
        resumed = debug.load_state(saved['artifact'])
        assert resumed['checkpoint_epoch'] == 1 and resumed['sha256'] == saved['sha256']
        assert original.poll() is not None
        assert debug.guest_profile['memory_manager']['observed'] == 'unknown'
        assert 'qemm_observation' not in project.debug_runs()['runs'][0]['metadata']
        hot = debug.qemm_observe(report)
        assert hot['observation']['identity']['checkpoint_epoch'] == 1
        assert hot['report'] == result['report']
        hot_owner = debug.vm.process
    assert original.poll() is not None
    assert hot_owner.poll() is not None

    with Project(database) as project, project.debugger(executable, tmp_path, **options) as debug:
        fresh = debug.vm.process
        assert debug.run_id != first_run
        restored = debug.load_state(saved['artifact'])
        assert restored['sha256'] == saved['sha256']
        assert fresh.poll() is not None and restored['checkpoint_epoch'] == 1
        assert debug.guest_profile['memory_manager']['observed'] == 'unknown'
        assert qpi_ready(debug) == base
        observed = debug.qemm_observe(report)
        assert observed['report'] == result['report']
        assert observed['observation']['identity']['run'] == debug.run_id
        assert observed['observation']['identity']['run'] != first_run
        receiver = debug.vm.process
    assert receiver.poll() is not None
    assert digest(disk) == os.environ['FDISBULL_QEMM_IMAGE_SHA256']
    record_property('checkpoint_sha256', saved['sha256'])


@pytest.fixture
def qemm_exec(tmp_path, qemm_disk, record_property):
    disk, executable, options = qemm_disk
    offset = options['guest_profile']['volume']['offset']
    driver = options['guest_profile']['qemm_driver']['sha256']
    tool = os.environ.get('FDISBULL_QEMU_DOS_MCOPY') or shutil.which('mcopy')
    assert tool, 'Private QEMM process cases require mcopy'
    write_image_files(f'{disk}@@{offset}', tmp_path / 'startup', tool,
                      {'DAUTO.BAT': b'@ECHO OFF\r\n'})
    options.update(dos_mcopy=tool, dos_startup_batch='DAUTO.BAT', dos_boot_image=str(disk),
                   guest_profile='qemm-edr', boot_timeout_ms=15000)
    prepared = digest(disk)
    record_property('private_boot_sha256', prepared)
    assert prepare_qemm_profile(disk, config_name='DCONFIG.SYS')['qemm_driver']['sha256'] == driver
    yield executable, options
    assert digest(disk) == prepared


@pytest.mark.parametrize('case', ['com', 'mz', 'tsr', 'async'])
def test_edr_qemm_selects_dos_child_and_observes_return(tmp_path, qemm_exec, record_property, case):
    check_v86_child(tmp_path, qemm_exec, record_property, case, manager='QEMM')


def check_v86_child(tmp_path, runtime, record_property, case, *, manager):
    executable, options = runtime
    if case == 'mz':
        code, fixture = mz_exit()
    elif case == 'tsr':
        code, fixture = resident_com()
    else:
        code = com_exit(37)
    source = tmp_path / ('RETURN.EXE' if case == 'mz' else 'RETURN.COM')
    source.write_bytes(code)
    record_property('child_sha256', digest(source))
    with Project.create(tmp_path / 'return.fdb', source, image='mz' if case == 'mz' else 'com') as project, \
            project.debugger(executable, tmp_path, **options) as debug:
        info = debug.dos_process_info()
        assert debug.registers()['cpu_mode'] == info['v86_context']['cpu_mode'] == 'v86'
        assert info['v86_context']['paging_mode'] == 'legacy-32'
        mapping = info['source_mapping']
        assert not mapping['live'] and not mapping['live_ranges']
        assert not debug.capabilities['save_states'] and not debug.capabilities['source_trace']
        if case == 'com':
            with pytest.raises(ValueError, match='use save_machine_state'):
                debug.save_state()
            assert debug.dos_process_info() == info
        expected = relocated_module(fixture, mapping['load_segment']) if case == 'mz' else code
        assert virtual(debug, mapping['runtime_base'], len(expected)) == expected
        assert debug.capabilities['dos_process_launch'] == manager + ' V86 DOS EXEC load-only'
        assert debug.capabilities['qemm_observation'] is (manager == 'QEMM')
        assert info['v86_context']['profile_sha256'] == debug.guest_profile['profile_sha256']
        configurations = debug.metadata['process_disk']['preserved_configuration']
        if manager == 'QEMM':
            assert configurations['DCONFIG.SYS']['sha256'] == debug.guest_profile['config_sys']['sha256']
        else:
            assert manager == 'JemmEx'
            assert configurations['FDCONFIG.SYS']['sha256'] == debug.guest_profile['members']['FDCONFIG.SYS']['sha256']
        owner = debug.vm.process
        if case == 'async':
            operation = debug.call('execution.continue')
            result = debug.call('execution.wait', dict(operation_id=operation['operation_id'], timeout_ms=5000))
            assert result['state'] == 'exited' and result['stop_reason']['guest_exit']['code'] == 37
            code_returned = result['stop_reason']['guest_exit']['code']
        else:
            result = debug.run(timeout_ms=10000)
            done = assert_completion(debug, result, resident=case == 'tsr', exit_code=42 if case == 'mz' else 37)
            assert done['termination']['psp_segment'] == info['psp_segment']
            code_returned = done['termination']['code']
            if case == 'tsr':
                assert not done['source_mapping']['live'] and not done['source_mapping']['live_ranges']
                assert done['source_mapping']['status'] == 'v86-resident-allocation-only'
                address = info['psp_segment'] * 16 + fixture['handler_ip']
                assert any(v['vector'] == 0x60 and v['handler_linear'] == address and v['in_retained_allocation']
                           for v in done['termination']['changed_vectors'])
                assert virtual(debug, address, len(fixture['handler'])) == fixture['handler']
                record_property('resident_mapping', done['source_mapping']['status'])
    record_property('exec_manager', manager)
    record_property('exec_mode', info['v86_context']['cpu_mode'])
    record_property('exec_paging', info['v86_context']['paging_mode'])
    record_property('exec_live_ranges', len(mapping['live_ranges']))
    record_property('exec_code_bytes', len(expected))
    record_property('exec_exit', code_returned)
    assert owner.poll() is not None and source.read_bytes() == code


def test_qemm_read_only_dos_controls_and_single_step(tmp_path, qemm_exec, record_property):
    check_v86_controls(tmp_path, qemm_exec, record_property)


def check_v86_controls(tmp_path, runtime, record_property):
    executable, options = runtime
    source = tmp_path / 'READ.COM'
    code = b'\x90' + com_exit(37)
    source.write_bytes(code)
    record_property('child_sha256', digest(source))
    with Project.create(tmp_path / 'probe.fdb', source, image='com') as project, \
            project.debugger(executable, tmp_path, **options) as debug:
        info = debug.dos_process_info()
        base = info['psp_segment'] * 16
        assert set(debug.capabilities['dos_control_rpc']) == {'session.status', 'state.get_registers', 'memory.read'}
        entry = debug.call('state.get_registers')
        assert entry['cpu_mode'] == 'v86' and entry['address_context']['paging_enabled']
        assert int(entry['segments']['cs'], 16) == info['psp_segment']
        view = debug.registers(view='dos')
        assert view['general'] == entry['general'] and view['segments'] == entry['segments']
        assert view['cs'] == entry['segments']['cs'] and view['ip'] == entry['instruction_pointer']
        assert not view['project_mapping']['qualified'] and view['project_address'] is None
        assert view['native_result']['cpu_mode'] == 'v86'
        with pytest.raises(ValueError, match='real-mode DOS image'):
            debug.memory(project.regions(1)[0].start, length=1, view='static')
        address = dict(space='segmented', segment=entry['segments']['cs'], offset='0x00000100')
        loaded = debug.call('memory.read', dict(address=address, length=len(code)))
        assert base64.b64decode(loaded['data_base64'], validate=True) == code
        assert loaded['capture_epoch'] == info['capture_epoch']
        assert loaded['page_readback']['passes'] == 2
        start = ((base + 0x100 + 4095) & ~4095) - 2
        crossed = debug.call('memory.read', dict(address=dict(space='linear', offset=f'0x{start:08x}'), length=7))
        assert [p['length'] for p in crossed['page_readback']['pages']] == [2, 5]
        assert base64.b64decode(crossed['data_base64'], validate=True) == virtual(debug, start, 7)
        raw = debug.call('memory.read', dict(address=dict(space='physical', offset='0x00000400'), length=4))
        assert 'page_readback' not in raw
        assert raw['native_result'] == debug.memory(0x400, length=4, space='physical')
        with pytest.raises(ValueError, match='unpaged real-mode'):
            debug.call('state.set_register', dict(register='EAX', value=0))
        with pytest.raises(ValueError, match='unpaged real-mode'):
            debug.call('memory.write', dict(address=address, data_base64=loaded['data_base64'],
                                             expected_sha256=loaded['sha256']))
        assert entry == debug.call('state.get_registers')
        stepped = debug.call('execution.step', dict(mode='into'))
        assert stepped['outcome'] == 'step'
        now = debug.call('state.get_registers')
        assert int(now['instruction_pointer'], 16) == 0x101
        for key in ('general', 'segments', 'instruction_pointer', 'address_context'):
            assert stepped['registers'][key] == now[key]
        assert not debug.dos_process_info()['source_mapping']['live']
        owner = debug.vm.process
        assert_completion(debug, debug.run(timeout_ms=10000), exit_code=37)
    record_property('read_passes', loaded['page_readback']['passes'])
    record_property('read_split', [p['length'] for p in crossed['page_readback']['pages']])
    record_property('read_epoch_matches', loaded['capture_epoch'] == info['capture_epoch'])
    record_property('after_nop_ip', int(now['instruction_pointer'], 16))
    assert owner.poll() is not None and source.read_bytes() == code


def test_qemm_process_restore_expires_prior_observation(tmp_path, qemm_exec, record_property):
    executable, options = qemm_exec
    code, asset = probe_bytes()
    source = tmp_path / 'QREPORT.COM'
    source.write_bytes(code)
    with Project.create(tmp_path / 'probe.fdb', source, image='com') as project, \
            project.debugger(executable, tmp_path, **options) as debug:
        base = qpi_ready(debug)
        address = base + asset['report_com_offset']
        before = debug.qemm_observe(address)
        assert before['observation']['active'] is True
        saved = debug.save_machine_state()
        owner = debug.vm.process
        debug.load_machine_state(saved['artifact'])
        assert owner.poll() is not None
        assert debug.guest_profile['memory_manager']['observed'] == 'unknown'
        assert 'qemm_observation' not in project.debug_runs()['runs'][0]['metadata']
        fresh = debug.qemm_observe(address)
        assert fresh['report'] == before['report']
        assert fresh['observation']['identity']['checkpoint_epoch'] > before['observation']['identity']['checkpoint_epoch']
        assert fresh['observation']['artifact'] != before['observation']['artifact']
        record_property('qpi_renewed_epoch', fresh['observation']['identity']['checkpoint_epoch'])
        record_property('qpi_before_epoch', before['observation']['identity']['checkpoint_epoch'])
        record_property('qpi_reobserved_sha256', fresh['report']['sha256'])
        record_property('checkpoint_sha256', saved['sha256'])
        receiver = debug.vm.process
    assert receiver.poll() is not None and source.read_bytes() == code


def _xms_locked(debug, addresses):
    stage, version, handle, physical = struct.unpack('<BHHI', virtual(debug, addresses['stage'], 9))
    assert stage == 1 and version >= 0x0200 and handle and physical >= 0x100000
    assert virtual(debug, addresses['source'], 1024) == bytes(1024)
    assert virtual(debug, addresses['destination'], 1024) == b'\xcc' * 1024
    payload = bytes((i * 73 + (i >> 3) + 19) & 255 for i in range(1024))
    assert debug.memory(physical + 896, length=1024, space='physical')['hex'] == payload.hex()
    return version, handle, physical


def _allocation(debug, service, addr):
    state = debug.registers()['address_state']
    assert state['cpu_mode'] == 'v86' and state['paging'] is True
    if service == 'devices':
        return handles(debug, addr, consumed=False)
    assert service == 'xms'
    return _xms_locked(debug, addr)


def _finish(debug, service, identity, addr):
    if service == 'devices':
        stop(debug, addr['consumed'])
        assert handles(debug, addr, consumed=True) == identity
    else:
        assert service == 'xms'
        stop(debug, addr['released'])
        assert virtual(debug, addr['stage'], 1) == b'\x02'
        assert virtual(debug, addr['destination'], 1024) == bytes((i * 73 + i // 8 + 19) % 256 for i in range(1024))
    return assert_completion(debug, debug.run(timeout_ms=10000), exit_code=42)['termination']['code']


def _receiver(control):
    directory = Path(control['directory'])
    options = control['options']
    assert digest(options['dos_boot_image']) == control['boot_sha256']
    with Project(directory / 'service.fdb') as project, \
            project.debugger(control['executable'], directory, **options) as debug:
        fresh = debug.vm.process
        fresh_epoch = debug.dos_process_info()['capture_epoch']
        assert debug.run_id != control['run']
        restored = debug.load_machine_state(control['artifact'])
        assert restored['machine_state_restored'] and not restored['source_binding_restored']
        assert fresh.poll() is not None and fresh is not debug.vm.process
        process = debug.dos_process_info()
        assert not process['source_mapping']['live']
        assert process['capture_epoch'] not in (control['epoch'], fresh_epoch)
        if control['service'] == 'game':
            from support import qemm_round
            qemm_round.input_boundary(debug)
            assert qemm_round.observe(debug, directory, '5') == control['midpoint']
            future = dict(rows=qemm_round.finish(debug, directory), exit_code=0)
        elif control['service'] == 'ems':
            # Observe the saved stage before sending any guest command.
            rows = ems_window.sequence(debug, stop, control['ems_stage'], 4, resume=True)
            code = assert_completion(debug, debug.run(timeout_ms=10000), exit_code=42)['termination']['code']
            future = dict(ems=rows, exit_code=code)
        else:
            identity = _allocation(debug, control['service'], control['addresses'])
            assert list(identity) == control['identity']
            future = dict(exit_code=_finish(debug, control['service'], identity, control['addresses']))
        receiver = debug.vm.process
    assert receiver.poll() is not None
    return dict(pid=os.getpid(), epoch=process['capture_epoch'], **future)


def v86_game(tmp_path, runtime, record_property):
    from support import qemm_round
    from test_qemu_dos_game_parity_native import _ATTT, _ATTT_SHA256
    executable, options = runtime
    options = dict(options, qemu_clock='virtual')
    source = tmp_path / 'ATTT.COM'
    source.write_bytes(_ATTT.read_bytes())
    assert digest(source) == _ATTT_SHA256
    record_property('child_sha256', _ATTT_SHA256)
    database = tmp_path / 'service.fdb'
    with Project.create(database, source, image='com') as project, \
            project.debugger(executable, tmp_path, **options) as debug:
        rows = qemm_round.start(debug, tmp_path)
        saved = debug.save_machine_state()
        control = dict(directory=str(tmp_path), executable=executable, options=options,
                       run=debug.run_id, epoch=debug.dos_process_info()['capture_epoch'],
                       boot_sha256=digest(options['dos_boot_image']), artifact=saved['artifact'],
                       service='game', midpoint=rows[-1])
        owner = debug.vm.process
        expected = qemm_round.finish(debug, tmp_path)
    assert owner.poll() is not None
    cold = receive_vendor(__file__, control, record_property)
    assert cold['rows'] == expected and cold['exit_code'] == 0
    assert cold['epoch'] != control['epoch']
    assert digest(source) == digest(_ATTT) == _ATTT_SHA256
    record_property('cold_exit', cold['exit_code'])
    record_property('checkpoint_sha256', saved['sha256'])
    record_property('winning_screen_sha256', expected[0]['text_sha256'])
    return rows + expected


def test_qemm_original_game_restores_and_finishes_round(tmp_path, qemm_exec, record_property):
    assert len(v86_game(tmp_path, qemm_exec, record_property)) == 7


@pytest.mark.parametrize('service', ['ems', 'ems-page0', 'xms', 'devices'])
def test_qemm_allocation_and_future_execution_after_restore(tmp_path, qemm_exec, record_property, service):
    check_v86_service(tmp_path, qemm_exec, record_property, service)


def check_v86_service(tmp_path, runtime, record_property, service):
    executable, options = runtime
    nasm = os.environ.get('NASM') or shutil.which('nasm')
    assert nasm
    ems_stage = {'ems': 1, 'ems-page0': 2}.get(service)
    if ems_stage:
        code, labels = ems_client(tmp_path, nasm), {}
    else:
        code, labels = (io_client if service == 'devices' else xms_client)(tmp_path, nasm)
    source = tmp_path / 'SERVICE.COM'
    source.write_bytes(code)
    record_property('child_sha256', digest(source))
    database = tmp_path / 'service.fdb'

    with Project.create(database, source, image='com') as project, \
            project.debugger(executable, tmp_path, **options) as debug:
        psp = debug.dos_process_info()['psp_segment']
        addr = {k: psp * 16 + v for k, v in labels.items()}
        if ems_stage:
            original = ems_window.sequence(debug, stop, 1, ems_stage)
            request = dict(service='ems', ems_stage=ems_stage)
        else:
            stop(debug, addr['saved' if service == 'devices' else 'locked'])
            identity = _allocation(debug, service, addr)
            request = dict(service=service, addresses=addr, identity=identity)
            if service == 'devices':
                record_property('saved_file_cursor', identity[-1])
        saved = debug.save_machine_state()
        control = dict(directory=str(tmp_path), executable=executable, options=options,
                       run=debug.run_id, epoch=debug.dos_process_info()['capture_epoch'],
                       boot_sha256=digest(options['dos_boot_image']), artifact=saved['artifact'],
                       **request)
        owner = debug.vm.process
        if ems_stage:
            original.extend(ems_window.sequence(debug, stop, ems_stage + 1, 4))
            assert_completion(debug, debug.run(timeout_ms=10000), exit_code=42)
        else:
            _finish(debug, service, identity, addr)
    assert owner.poll() is not None
    future = receive_vendor(__file__, control, record_property)
    assert future['exit_code'] == 42
    assert future['epoch'] != control['epoch'] and source.read_bytes() == code
    if ems_stage:
        ems_window.verify_continuation(original, future['ems'], ems_stage)
        record_property('ems_checkpoint_stage', ems_stage)
        record_property('ems_checkpoint_page', ems_stage % 2)
        record_property('ems_page0_sha256', original[1]['sha256'])
        record_property('ems_page1_sha256', original[0]['sha256'])
        record_property('ems_changed_pages', len(set(original[1]['pages']) - set(original[0]['pages'])))
        record_property('ems_fresh_layers', len({x for row in future['ems'] for x in row['layers']}))
        record_property('ems_restored_stages', [r['stage'] for r in future['ems']])
    record_property('cold_exit', future['exit_code'])
    record_property('checkpoint_sha256', saved['sha256'])


def test_qemm_xms_a20_high_memory_and_release(tmp_path, qemm_exec, record_property):
    check_v86_hma(tmp_path, qemm_exec, record_property)


def check_v86_hma(tmp_path, runtime, record_property):
    executable, options = runtime
    code, labels = hma_client(tmp_path, os.environ.get('NASM') or shutil.which('nasm'))
    source = tmp_path / 'HIGH.COM'
    source.write_bytes(code)
    record_property('child_sha256', digest(source))
    with Project.create(tmp_path / 'high.fdb', source, image='com') as project, \
            project.debugger(executable, tmp_path, **options) as debug:
        base = debug.dos_process_info()['psp_segment'] * 16
        report = base + labels['report']
        stop(debug, base + labels['written'])
        prior, enabled, address, low, original, marker = struct.unpack('<6H', virtual(debug, report, 12))
        assert prior in (0, 1) and enabled == 1 and len({low, original, marker}) == 3
        assert 0x500 <= address < 0xf000
        assert virtual(debug, address, 2) == struct.pack('<H', low)
        assert virtual(debug, address + 0x100000, 2) == struct.pack('<H', marker)
        stop(debug, base + labels['released'])
        after, result, error = struct.unpack('<HHB', virtual(debug, report + 12, 5))
        record_property('xms_a20', f'{prior}-{enabled}-{after}')
        record_property('xms_release', f'{result:#x},{error:#x}')
        assert after == prior
        assert result == 1 or (prior == 1 and result == 0 and error == 0x94)
        if after:
            assert virtual(debug, address + 0x100000, 2) == struct.pack('<H', original)
        owner = debug.vm.process
        assert_completion(debug, debug.run(timeout_ms=10000), exit_code=42)
    assert owner.poll() is not None and source.read_bytes() == code


if __name__ == '__main__':
    serve(_receiver)
