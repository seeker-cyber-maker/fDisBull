"""FreeDOS JemmEx application binding, memory services and cold continuation."""
import pytest

from fdisbull.jemmex_runtime import build_jemmex_image, prepare_jemmex_profile
from support.dos_process_fixture import digest
from test_qemu_dos_memory_services_native import required_path
from test_qemu_dos_process_native import launch_options, process_runtime
from test_qemu_qemm_ledger_native import cold_ledger
from test_qemu_qemm_native import check_v86_child, check_v86_controls, check_v86_hma, check_v86_service, v86_game


@pytest.fixture
def jemmex_exec(tmp_path, process_runtime, record_property):
    runtime = process_runtime
    driver = required_path('FDISBULL_JEMMEX_EXE')
    checkpoint = required_path('FDISBULL_QEMU_IMG')
    original, manager = digest(runtime['boot_image']), digest(driver)
    profile = build_jemmex_image(runtime['boot_image'], driver, tmp_path / 'driver', mcopy=runtime['mcopy'])
    image = profile['boot_image']
    assert profile['members']['JEMMEX.EXE']['sha256'] == manager
    # The cross-profile tests also record the QEMM fixture in the same case.
    record_property('jemmex_qemu_sha256', digest(runtime['executable']))
    record_property('jemmex_qemu_img_sha256', digest(checkpoint))
    record_property('jemmex_boot_sha256', original)
    record_property('jemmex_private_boot_sha256', image['sha256'])
    record_property('jemmex_driver_sha256', manager)
    record_property('jemmex_configuration_sha256', profile['members']['FDCONFIG.SYS']['sha256'])
    record_property('jemmex_profile_sha256', profile['profile_sha256'])
    yield str(runtime['executable']), launch_options(
        runtime, {'image': image['path']}, guest_profile=profile, qemu_checkpoint_tool=str(checkpoint))
    assert digest(runtime['boot_image']) == original and digest(driver) == manager
    assert prepare_jemmex_profile(image['path']) == profile


@pytest.mark.parametrize('case', ['com', 'mz', 'tsr', 'async'])
def test_freedos_jemmex_dos_exec(tmp_path, jemmex_exec, record_property, case):
    if case in ('com', 'tsr'):
        jemmex_exec[1]['guest_profile'] = 'jemmex-freedos'
    if case == 'mz':
        jemmex_exec[1]['dos_startup_batch'] = r'A:\fdauto.bat'
    check_v86_child(tmp_path, jemmex_exec, record_property, case, manager='JemmEx')


def test_freedos_jemmex_cold_ledger(tmp_path, jemmex_exec, record_property):
    cold_ledger(tmp_path, jemmex_exec, record_property)


def test_jemmex_ledger_speaker_through_restore(tmp_path, jemmex_exec, record_property):
    cold_ledger(tmp_path, jemmex_exec, record_property, tones=True)


@pytest.mark.parametrize('tones', [False, True], ids=['keyboard', 'keyboard-with-speaker'])
def test_jemmex_ledger_consumes_the_saved_make_once(tmp_path, jemmex_exec, record_property, tones):
    cold_ledger(tmp_path, jemmex_exec, record_property, queued=True, tones=tones)


def test_freedos_jemmex_control_receipts(tmp_path, jemmex_exec, record_property):
    check_v86_controls(tmp_path, jemmex_exec, record_property)


@pytest.mark.parametrize('service', ['ems', 'ems-page0', 'xms', 'devices'])
def test_freedos_jemmex_service_after_restore(tmp_path, jemmex_exec, record_property, service):
    check_v86_service(tmp_path, jemmex_exec, record_property, service)


def test_freedos_jemmex_hma(tmp_path, jemmex_exec, record_property):
    check_v86_hma(tmp_path, jemmex_exec, record_property)


def test_freedos_jemmex_game_after_restore(tmp_path, jemmex_exec, record_property):
    assert len(v86_game(tmp_path, jemmex_exec, record_property)) == 7
