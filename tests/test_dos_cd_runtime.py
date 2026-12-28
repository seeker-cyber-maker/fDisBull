"""Host-side disc admission and boot layout. No drivers, media, or emulator are required."""
from hashlib import sha256
import os
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from fdisbull import dos_cd_runtime as cd
from fdisbull.dos_session import open_session
from fdisbull.qemu_dos import prepare_dos_profile
from support.dos_cd_fixture import data_disc, media, raw_track


@pytest.mark.parametrize('kind', ['iso', 'ins', 'cue'])
def test_single_data_track_exact_bytes_and_origin(tmp_path, kind):
    source = media(tmp_path, kind)
    data, report, originals = cd._disc(source)
    assert data == data_disc() and report['volume'] == 'FDBDISC'
    assert report['sectors'] == 64 and report['entries'] == 1
    assert report['mode'] == ('MODE1/2352' if kind == 'cue' else 'MODE1/2048')
    assert originals[0].path == source and originals[-1].data == (raw_track(data) if kind == 'cue' else data)
    assert len(originals) == (1 if kind == 'iso' else 2)


@pytest.mark.parametrize('layout', ['truncated', 'extra', 'declared', 'bad-tree', 'bad-raw', 'music',
                                     'pregap', 'redirected-data', 'redirected-cue', 'oversize'])
def test_reject_unsupported_disc_before_creating_output(tmp_path, layout):
    path = media(tmp_path, 'iso' if layout in ('truncated', 'extra', 'declared', 'bad-tree', 'oversize') else 'cue')
    if layout == 'truncated':
        path.write_bytes(data_disc()[:-1])
    elif layout == 'extra':
        path.write_bytes(data_disc() + bytes(2048))
    elif layout == 'declared':
        with path.open('r+b') as stream:
            stream.seek(16 * 2048 + 80)
            stream.write(b'\x41')
    elif layout == 'bad-tree':
        with path.open('r+b') as stream:
            stream.seek(20 * 2048)
            stream.write(b'\x01')
    elif layout == 'bad-raw':
        with (tmp_path / 'DATA.BIN').open('r+b') as stream:
            stream.seek(60 * 2352 + 15)
            stream.write(b'\x02')
    elif layout == 'music':
        path.write_text(path.read_text() + ' TRACK 02 AUDIO\n INDEX 01 00:00:40\n')
    elif layout == 'pregap':
        path.write_text(path.read_text().replace('INDEX 01', 'PREGAP 00:02:00\n INDEX 01'))
    elif layout == 'oversize':
        with path.open('r+b') as stream:
            stream.truncate(cd.MAX_DATA + 2048)
    else:
        f = path if layout == 'redirected-cue' else tmp_path / 'DATA.BIN'
        f.symlink_to(f.rename(tmp_path / 'other'))
    with pytest.raises(ValueError):
        cd.build_cd_image(path, tmp_path / 'boot.img', freedos_runtime='absent',
                          shsucdhd='absent', shsucdx='absent', nasm='absent')
    assert not (tmp_path / 'boot.img').exists()


@pytest.mark.parametrize('name', ['KERNEL.SYS', 'fdcd.iso', 'fdbload.com', 'nul', 'autoexec.bat',
                                  'CONFIG.SYS', 'SHSUCDX.COM', 'TooLongForDOS', '1.BAT;2'])
def test_reject_reserved_and_ambiguous_companions(name):
    with pytest.raises(ValueError):
        cd._files([name], 4096)


def test_companion_budget_and_case_collision(tmp_path):
    file = tmp_path / 'DATA.BIN'
    file.write_bytes(b'hello')
    with pytest.raises(ValueError, match='distinct'):
        cd._files([file, tmp_path / 'data.bin'], 512)
    with pytest.raises(ValueError, match='at most 4'):
        cd._files([file], 4)


@pytest.fixture
def builder(tmp_path, monkeypatch):
    # Synthetic components keep real FAT16, ISO, private publication and
    # admission checks. Actual boot bytes are covered by the native selection.
    monkeypatch.setattr(cd.fat, 'MAX_WORKSPACE_BYTES', 8 * 1024**2)
    boot = bytearray(512)
    boot[:3] = b'\xeb\x3c\x90'
    boot[54:62] = b'FAT16   '
    boot[-2:] = b'\x55\xaa'
    monkeypatch.setattr(cd, '_BOOT_DIGEST', sha256(boot).hexdigest())
    monkeypatch.setattr(cd, '_assemble', lambda *args: bytes(boot))
    components = {name: name.encode() for name in cd._SYSTEM}
    monkeypatch.setattr(cd, '_SYSTEM', {k: sha256(v).hexdigest() for k, v in components.items()})
    monkeypatch.setattr(cd, '_system', lambda _: (dict(components), None))
    monkeypatch.setattr(cd, '_DRIVERS', {k: (None, None, sha256(k.encode()).hexdigest()) for k in cd._DRIVERS})
    monkeypatch.setattr(cd, '_driver', lambda name, _: name.encode())
    source = media(tmp_path, 'iso')
    target = tmp_path / 'boot.img'
    side = tmp_path / 'SIDE.DAT'
    side.write_bytes(b'SIDE')

    def build():
        return cd.build_cd_image(source, target, freedos_runtime=None, shsucdhd=None, shsucdx=None,
                                 nasm=None, companions=[side])

    return SimpleNamespace(build=build, target=target, source=source, side=side)


def test_new_disk_owns_its_input_copies_and_never_replaces_output(builder):
    report = builder.build()
    assert builder.target.stat().st_mode & 0o777 == 0o600
    assert report['media']['mount_observed'] is False
    assert report['program_capacity_bytes'] > 6 * 1024**2
    assert cd.admit_cd_image(report) == report['guest_profile']
    with pytest.raises(FileExistsError):
        builder.build()
    builder.source.unlink()
    builder.side.unlink()
    assert cd.admit_cd_image(report) == report['guest_profile']


@pytest.mark.parametrize('problem', ['other-disk', 'generic', 'metadata', 'observed', 'psp-space', 'missing-origin', 'machine',
                                     'boot', 'startup', 'driver', 'hidden', 'iso', 'companion'])
def test_reject_another_disk_or_rehashed_changes_before_launch(builder, problem):
    report = builder.build()
    image = builder.target
    if problem == 'other-disk':
        with image.open('r+b') as stream:
            stream.write(b'X')
    elif problem == 'generic':
        report = dict(format=cd.FORMAT, guest_profile=prepare_dos_profile(image))
    elif problem == 'metadata':
        report['media']['sha256'] = '0' * 64
    elif problem == 'observed':
        report['media']['mount_observed'] = True
    elif problem == 'missing-origin':
        report['media']['sources'].clear()
    elif problem == 'machine':
        report['guest_profile'] = prepare_dos_profile(image, cpu='max', memory_mib=64)
    elif problem == 'psp-space':
        report['program_capacity_bytes'] += 512
    else:
        data = bytearray(image.read_bytes())
        if problem == 'hidden':
            data[462] = 0x80
        elif problem == 'boot':
            data[cd._PARTITION_OFFSET + 76] ^= 1
        else:
            file, content = {
                'startup': ('FDAUTO.BAT', cd._STARTUP),
                'driver': ('SHSUCDHD.EXE', b'SHSUCDHD.EXE'),
                'iso': ('FDCD.ISO', data_disc()),
                'companion': ('SIDE.DAT', b'SIDE'),
            }[problem]
            start = data.index(content, cd._PARTITION_OFFSET + 65536)
            data[start] ^= 1
            if problem != 'companion':
                report['members'][file] = sha256(data[start:start + len(content)]).hexdigest()
        image.write_bytes(data)
        report['guest_profile'] = prepare_dos_profile(image)
    project = Mock()
    with pytest.raises(ValueError):
        open_session(project, 'qemu', image.parent, backend='qemu-dos', prepared_cd=report)
    project.debugger.assert_not_called()


def test_changed_companion_prevents_publication(builder, monkeypatch):
    image = cd._image

    def change(*args):
        builder.side.write_bytes(b'late')
        return image(*args)

    monkeypatch.setattr(cd, '_image', change)
    with pytest.raises(ValueError, match='changed'):
        builder.build()
    assert not builder.target.exists()


def test_publication_collision_preserves_the_other_file(builder, monkeypatch):
    link = os.link

    def compete(source, destination):
        destination.write_bytes(b'keep')
        link(source, destination)

    monkeypatch.setattr(os, 'link', compete)
    with pytest.raises(FileExistsError):
        builder.build()
    assert builder.target.read_bytes() == b'keep'


def test_cleanup_failure_retains_published_identity(builder, monkeypatch):
    class LateError(cd.TemporaryDirectory):
        def __exit__(self, *args):
            super().__exit__(*args)
            raise OSError('late cleanup')

    monkeypatch.setattr(cd, 'TemporaryDirectory', LateError)
    with pytest.raises(cd.PublishedImageError) as failure:
        builder.build()
    receipt = failure.value.receipt
    assert cd.admit_cd_image(receipt) == receipt['guest_profile']


@pytest.mark.parametrize('option', ['dos_boot_image', 'freedos_runtime', 'dos_directory', 'dos_generation',
                                    'guest_profile', 'dos_file_mode', 'dos_startup_batch'])
def test_d_cannot_be_both_a_workspace_and_the_cd_drive(option):
    project = Mock()
    with pytest.raises(ValueError, match='conflict'):
        open_session(project, 'qemu', 'dir', backend='qemu-dos', prepared_cd={}, **{option: 'other'})
    project.debugger.assert_not_called()


def test_prepared_cd_and_raw_tail_reach_exactly_one_native_call(builder):
    report = builder.build()
    (builder.target.parent / 'CLIENT.COM').write_bytes(b'\xcd\x20')
    project = Mock(meta={'filename': 'CLIENT.COM'})
    project.debugger.side_effect = ValueError('refused by native')
    with pytest.raises(ValueError, match='refused by native'):
        open_session(project, 'qemu', builder.target.parent, backend='qemu-dos', prepared_cd=report,
                     dos_arguments='  /x  CAFÉ ')
    project.debugger.assert_called_once()
    assert project.debugger.call_args.kwargs['guest_profile'] == report['guest_profile']
    assert project.debugger.call_args.kwargs['dos_boot_image'] == str(builder.target)
    assert project.debugger.call_args.kwargs['dos_arguments'] == '  /x  CAFÉ '


def test_only_explicit_legacy_uses_tokenized_launch(monkeypatch):
    import fdisbull.dos_launch_profile as profile

    launcher = Mock()
    monkeypatch.setattr(profile, 'open_dos_session', launcher)
    project = Mock()
    open_session(project, 'dosbox', 'game', cd_image='fixture.iso', arguments=['-p'], backend='dosbox')
    assert launcher.call_args.kwargs['cd_image'] == 'fixture.iso'
    assert launcher.call_args.kwargs['arguments'] == ['-p']
    for options in ({'backend': 'qemu-dos', 'arguments': []}, {'backend': 'qemu-dos', 'cd_image': 'file.iso'},
                    {'backend': 'bad'}, {'backend': 'dosbox', 'prepared_cd': {}},
                    {'backend': 'dosbox', 'dos_arguments': ''}, {'cd_image': 'file.iso'}, {'arguments': []}):
        with pytest.raises(ValueError):
            open_session(project, 'unused', 'game', **options)
    assert launcher.call_count == 1
    project.debugger.assert_not_called()


def test_prepared_cli_rejects_ambiguous_or_oversize_receipts(tmp_path):
    from fdisbull.dos_session import _read_receipt

    receipt = tmp_path / 'duplicate.json'
    receipt.write_text('{"media": {}, "media": {}}')
    with pytest.raises(ValueError, match='Duplicate'):
        _read_receipt(receipt)
    receipt.write_bytes(bytes(128 * 1024 + 1))
    with pytest.raises(ValueError, match='131072'):
        _read_receipt(receipt)


def test_prepared_cli_does_not_open_a_project_with_mixed_options(tmp_path, monkeypatch):
    from fdisbull import cli, dos_session

    server = Mock()
    monkeypatch.setattr(cli, 'serve', server)
    output = Mock()
    monkeypatch.setattr(cli, 'emit', output)
    receipt = tmp_path / 'candidate.json'
    receipt.write_text('{}')
    db = tmp_path / 'unused.fdb'
    assert dos_session.main([str(db), '--backend', 'qemu-dos', '--game-dir', str(tmp_path),
                             '--prepared-cd', str(receipt), '--executable', 'unused',
                             '--dos-boot-image', 'other.img']) == 1
    assert 'conflict' in output.call_args.args[0]['error']['message']
    assert not db.exists()
    server.assert_not_called()


def test_executable_must_fit_in_the_space_left_after_staging(builder):
    report = builder.build()
    game = builder.target.parent
    with (game / 'LARGE.EXE').open('xb') as stream:
        stream.truncate(report['program_capacity_bytes'] + 1)
    project = Mock(meta={'filename': 'LARGE.EXE'})
    with pytest.raises(ValueError, match='capacity'):
        open_session(project, 'qemu', game, backend='qemu-dos', prepared_cd=report)
    project.debugger.assert_not_called()
