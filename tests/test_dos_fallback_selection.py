"""Host checks for explicit backend selection and cold game receipt comparisons."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from test_dos_fallback_rehearsal_native import _open
from test_qemu_independent_games_native import _check_cold_binding


@pytest.mark.parametrize('backend', [None, '', 'qemu', 'dosbox-qemu'])
def test_fallback_never_guesses_a_backend(backend):
    project = SimpleNamespace(debugger=Mock())
    with pytest.raises(ValueError, match='explicit dosbox or qemu-dos'):
        _open(project, {}, 'game', None, backend)
    project.debugger.assert_not_called()


def test_fallback_selection_does_not_depend_on_the_default_backend():
    project = SimpleNamespace(debugger=Mock())
    _open(project, {'dosbox': 'legacy'}, 'game', None, 'dosbox')
    project.debugger.assert_called_once_with('legacy', 'game', backend='dosbox')


def test_qemu_selection_needs_no_fallback_executable():
    project = SimpleNamespace(debugger=Mock())
    runtime = dict(qemu='native', mcopy='mcopy', firmware='firmware', qemu_img='image-tool')
    _open(project, runtime, 'game', 'boot.img', 'qemu-dos')
    project.debugger.assert_called_once_with(
        'native', 'game', backend='qemu-dos', dos_boot_image='boot.img', dos_mcopy='mcopy',
        dos_startup_batch='FDAUTO.BAT', qemu_transport='pipe', qemu_firmware='firmware',
        qemu_clock='virtual', qemu_checkpoint_tool='image-tool', boot_timeout_ms=30000)


@pytest.mark.parametrize('snake', [False, True])
def test_independent_cold_game_requires_matching_origin_and_guest_scope(snake):
    saved = dict(artifact='saved', sha256='a' * 64, metadata=dict(origin_run='first'))
    loaded = dict(artifact='saved', sha256='a' * 64, origin_run='first',
                  source_binding_restored=True, host_files_restored=False)
    if snake:
        saved['metadata']['workspace'] = {'generation': 'original'}
        loaded.update(workspace_restored=True, workspace={'generation': 'original'})
    _check_cold_binding(loaded, saved, 'first', snake=snake)

    for field, wrong in dict(artifact='other', sha256='b' * 64, origin_run='second',
                             source_binding_restored=False, host_files_restored=True,
                             workspace_restored=not snake, workspace={'generation': 'other'}).items():
        with pytest.raises(AssertionError):
            _check_cold_binding(dict(loaded, **{field: wrong}), saved, 'first', snake=snake)
    with pytest.raises(AssertionError):
        _check_cold_binding(loaded, saved, 'different-origin', snake=snake)
