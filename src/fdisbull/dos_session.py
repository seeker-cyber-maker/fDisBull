"""New COM/MZ sessions use native QEMU by default. No backend retry."""
from __future__ import annotations

from pathlib import Path


def _cd_launch(receipt, options):
    from .dos_cd_runtime import admit_cd_image

    conflicts = {'dos_boot_image', 'guest_profile', 'freedos_runtime', 'dos_file_mode',
                 'dos_directory', 'dos_generation', 'dos_startup_batch'} & options.keys()
    if conflicts:
        raise ValueError('Options conflict with the prepared CD disk: ' + ', '.join(sorted(conflicts)))
    profile = admit_cd_image(receipt)
    return dict(dos_boot_image=profile['boot_image']['path'], guest_profile=profile)


def _check_program(project, game_dir, receipt):
    directory = Path(game_dir).expanduser().resolve(strict=True)
    target = (directory / project.meta['filename']).resolve(strict=True)
    if target.parent != directory or not target.is_file():
        raise ValueError('Expected an original program in the selected directory')
    if target.stat().st_size > receipt['program_capacity_bytes']:
        raise ValueError('Program exceeds remaining CD boot disk capacity')


def open_session(project, executable=None, game_dir=None, *, backend=None, arguments=None,
                 cd_image=None, prepared_cd=None, dos_arguments=None, version=None,
                 window=False, spatial_mode=None, fair_play=False, **native):
    """Open the selected DOS debugger with its own options and argument grammar.

    Use backend='dosbox' with arguments and cd_image for the original mount profile.
    Use a raw dos_arguments string with native QEMU. A prepared_cd receipt
    supplies the complete boot image, so a workspace cannot also occupy D:.
    """
    common = dict(version=version, window=window, spatial_mode=spatial_mode, fair_play=fair_play)
    if backend == 'dosbox':
        if executable is None or game_dir is None:
            raise ValueError('DOSBox-X requires executable and game_dir')
        if native or prepared_cd is not None or dos_arguments is not None:
            raise ValueError('Native DOS options require backend=qemu-dos')
        from .dos_launch_profile import open_dos_session
        return open_dos_session(project, executable, game_dir, arguments=arguments, cd_image=cd_image, **common)
    if backend not in (None, 'qemu-dos'):
        raise ValueError('Select dosbox or qemu-dos explicitly')
    if arguments is not None or cd_image is not None:
        raise ValueError("Use dos_arguments and a prepared_cd receipt on qemu-dos. "
                         "Token arguments and cd_image require backend='dosbox'.")
    if backend is None and project.meta['format'] not in ('COM', 'MZ'):
        raise ValueError('The DOS session default requires an original COM/MZ project')
    if prepared_cd is not None:
        native.update(_cd_launch(prepared_cd, native))
        _check_program(project, Path.cwd() if game_dir is None else game_dir, prepared_cd)
    return project.debugger(executable, game_dir, backend=backend, dos_arguments=dos_arguments,
                            **common, **native)


def _read_receipt(path):
    import json
    from .dos_process_image import _pin_file

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Duplicate key in prepared CD receipt')
            result[key] = value
        return result

    data = _pin_file(path, 128 * 1024, 'Prepared CD receipt').data
    return json.loads(data, object_pairs_hook=unique)


def main(argv=None):
    """Start a native QEMU CD session using the existing JSON debugger protocol."""
    from argparse import ArgumentParser, SUPPRESS
    from .cli import add_qemu_dos_debug_options, emit, serve
    from .project import Project

    parser = ArgumentParser(description=main.__doc__, argument_default=SUPPRESS, allow_abbrev=False,
                            epilog='The receipt fixes the guest profile, disk and startup batch. '
                                   'Do not supply workspace, generation or boot overrides.')
    parser.add_argument('project')
    parser.add_argument('--backend', choices=['qemu-dos'], required=True)
    parser.add_argument('--prepared-cd', required=True, help='JSON receipt from fdisbull.dos_cd_runtime')
    parser.add_argument('--executable', required=True)
    parser.add_argument('--game-dir', required=True)
    parser.add_argument('--version', type=int)
    parser.add_argument('--window', action='store_true')
    parser.add_argument('--fair-play', action='store_true')
    parser.add_argument('--boot-timeout-ms', type=int)
    add_qemu_dos_debug_options(parser)
    options = vars(parser.parse_args(argv))
    project = options.pop('project')
    try:
        receipt = _read_receipt(options.pop('prepared_cd'))
        options.update(_cd_launch(receipt, options))
        with Project(project) as db:
            _check_program(db, options['game_dir'], receipt)
    except (KeyError, OSError, TypeError, ValueError, RecursionError) as error:
        emit(dict(id='launch', ok=False, error=dict(type=type(error).__name__, message=str(error))))
        return 1
    # The ordinary launch path checks the disk hash again during staging.
    return serve(project, debug_launch=options)


if __name__ == '__main__':
    raise SystemExit(main())
