"""Build one private FreeDOS C: disk with a read-only, image-backed D: data CD.

Keep the two drives distinct from the normal native C: system and D: workspace.
This builder consumes local packages and data only. It never starts an emulator.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import struct
import subprocess
from tempfile import TemporaryDirectory

from . import dos_workspace_fat as fat
from . import freedos_runtime as freedos
from .cue import inspect_cue_path
from .disc_sectors import DataTrackReader
from .dos_process_image import HELPER_NAME, MAX_IMAGE, _pin_file, _unchanged
from .iso9660 import inspect_iso
from .qemm_runtime import _FATVolume
from .qemu_dos import prepare_dos_profile


_MIB = 1024 * 1024
MAX_DATA = 44 * _MIB
MAX_COMPANIONS = 128
_PARTITION_OFFSET = 2048 * 512
FORMAT = 'fdisbull-freedos-data-cd-1'
# These are caller-supplied packages. The two CD drivers and the FreeDOS
# boot sector are kept out of the repository and distribution.
_DRIVERS = {
    'SHSUCDHD.EXE': ('d5212378770c4a2ed3b7f59b0fc53260c9c8f3d749aebac0a1a395df83c07463',
                     'shsucdhd.exe', '8bda0dc83a06536564cb94f55845e276dc107b6a452fa4c04f2fc2d29530748b'),
    'SHSUCDX.COM': ('f6849b0e90753ead8a85f989749a433c27c0478ed4b31166c3d6d79e3e58059b',
                    'BIN/shsucdx.com', '9db5ccd8cb731a731b953a5ca4b04537cbc2d772d392de4a7ea173080e6d6488'),
}
_SYSTEM = {
    'KERNEL.SYS': 'f34a7483c575fcf2709d9a7d0bc3db81c6211c279530f9e1bf78576b9233924d',
    'COMMAND.COM': '077808379e896476f7f69d62e6c8989d8fc23e8ef58d1c8492db1ac106784107',
}
_BOOT_SOURCE = '1c903f5de249298f8954512fc0e16a8b95f1b9d772ef8883924ba2cc686c6688'
_BOOT_DIGEST = '39586cd0f55f7732791a990770163d4af9827623e418203921d6f23819b94cb5'
# The process loader appends its invocation after READY. SHSUCDHD returns
# zero on success. SHSUCDX returns the first drive number (D = 4). A failed
# mount must never launch the target with missing or misassigned media.
_STARTUP = (
    b'@echo off\r\nC:\r\nCD \\\r\n'
    b'C:\\SHSUCDHD.EXE /F:C:\\FDCD.ISO /Q\r\nIF ERRORLEVEL 1 GOTO FAILED\r\n'
    b'C:\\SHSUCDX.COM /D:SHSU-CDH,D /Q\r\nIF ERRORLEVEL 5 GOTO FAILED\r\n'
    b'IF ERRORLEVEL 4 GOTO READY\r\n:FAILED\r\nECHO FDBCD drive D unavailable\r\n'
    b':CDHALT\r\nGOTO CDHALT\r\n:READY\r\n'
)
_RESERVED = set(_SYSTEM) | set(_DRIVERS) | {
    'FDCD.ISO', HELPER_NAME, 'FDCONFIG.SYS', 'CONFIG.SYS', 'DCONFIG.SYS', 'AUTOEXEC.BAT', 'FDAUTO.BAT',
}


def _digest(data):
    return sha256(data).hexdigest()


def _regular(path, limit, label):
    path = Path(path).expanduser().absolute()
    if path.resolve(strict=True) != path:
        raise ValueError(f'{label} must not traverse links')
    return _pin_file(path, limit, label)


def _filesystem(data):
    if not data or len(data) > MAX_DATA or len(data) % 2048:
        raise ValueError('Expected a whole Mode 1 data image of at most 44 MiB')
    report = inspect_iso(lambda n: data[n * 2048:(n + 1) * 2048], len(data) // 2048)
    if (not report['valid'] or not report['complete'] or report['declared_sectors'] != len(data) // 2048
            or data[16 * 2048:16 * 2048 + 7] != b'\x01CD001\x01'
            or not all(entry['available'] for entry in report['entries'])):
        raise ValueError('Expected a complete ISO 9660 primary tree at sector 16 with the exact volume length')
    return dict(volume=report['volume_id'], sectors=report['declared_sectors'],
                entries=len(report['entries']), sha256=_digest(data))


def _disc(path):
    path = Path(path).expanduser().absolute()
    suffix = path.suffix.lower()
    if suffix == '.iso':
        source = _regular(path, MAX_DATA, 'ISO')
        return source.data, dict(_filesystem(source.data), mode='MODE1/2048'), [source]
    if suffix not in ('.cue', '.ins'):
        raise ValueError('Use a cooked .iso or a single-track .cue or .ins')
    cue = _regular(path, _MIB, 'CD descriptor')
    layout = inspect_cue_path(cue.path)
    if (not layout['valid'] or not layout['complete'] or len(layout['tracks']) != 1
            or layout['cue_sha256'] != cue.sha256):
        raise ValueError('Expected one complete, unchanged data track')
    track, = layout['tracks']
    if (track['number'] != 1 or track['mode'] not in ('MODE1/2048', 'MODE1/2352')
            or track['indices'] != {'01': 0} or track['pregap_sectors'] or track['postgap_sectors']
            or track['program_sectors'] * 2048 > MAX_DATA):
        raise ValueError('Only a single Mode 1 INDEX 01 at zero without gaps, up to 44 MiB, is supported')
    source = _regular(path.parent / track['file'], MAX_DATA // 2048 * 2352, 'CD data track')
    if source.path != Path(track['file_path']):
        raise ValueError('CD data track changed after descriptor inspection')
    # Read every frame so a malformed sector outside the directory tree also fails.
    with DataTrackReader(source.path, mode=track['mode'], expected_identity=track['file_identity'],
                         max_reads=MAX_DATA // 2048, max_read_bytes=MAX_IMAGE) as reader:
        data = b''.join(reader.read_sector(i) for i in range(reader.sector_count))
    return data, dict(_filesystem(data), mode=track['mode']), [cue, source]


def _companion_name(name):
    return (re.fullmatch(r'[A-Za-z0-9_!$~-]{1,8}(\.[A-Za-z0-9_!$~-]{1,3})?', name)
            and name.upper() not in _RESERVED)


def _files(paths, remaining):
    if not isinstance(paths, (list, tuple)) or len(paths) > MAX_COMPANIONS:
        raise ValueError('Expected at most 128 explicitly selected C: files')
    files = {}
    for path in paths:
        name = Path(path).name
        if not _companion_name(name) or name.upper() in files:
            raise ValueError('Companion names must be distinct DOS 8.3 files outside the system namespace')
        name = name.upper()
        fat._path_parts(name)
        item = _regular(path, remaining, 'C: companion')
        files[name] = item
        remaining -= len(item.data)
    return files


def _driver(name, package):
    digest, member, expected = _DRIVERS[name]
    archive = freedos._input(package, digest, 512 * 1024)
    data = freedos._member(archive, member, 65536)
    if _digest(data) != expected:
        raise ValueError('Unexpected CD driver ' + name)
    return data


def _system(runtime):
    selected = freedos.resolve_runtime(runtime)
    disk = freedos._input(selected['image'], selected['manifest']['files']['system.img']['sha256'],
                          fat.FLOPPY_BYTES)
    source = _FATVolume(disk)
    entries = {name: source.read('\\' + name, maximum=512 * 1024) for name in _SYSTEM}
    if {name: _digest(data) for name, data in entries.items()} != _SYSTEM:
        raise ValueError('FreeDOS kernel or shell differs from the selected release')
    kernel = freedos._input(Path(selected['root']) / 'source/kernel.zip', freedos.LOCK['kernel'], 4_000_000)
    sources = freedos._member(kernel, 'SOURCE/KERNEL/SOURCES.ZIP', 4_000_000)
    assembly = freedos._member(sources, 'boot/boot.asm', 64 * 1024)
    if _digest(assembly) != _BOOT_SOURCE:
        raise ValueError('Unexpected FreeDOS boot sector source')
    return entries, assembly


def _assemble(assembly, nasm, work):
    executable = Path(nasm).expanduser().resolve(strict=True)
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise ValueError('Select an executable NASM')
    (work / 'boot.asm').write_bytes(assembly)
    subprocess.run([str(executable), '-dISFAT16', 'boot.asm', '-ofat16.bin'],
                   env={'PATH': os.defpath, 'TMPDIR': str(work)}, cwd=work,
                   stdin=subprocess.DEVNULL, timeout=15, check=True, capture_output=True)
    return freedos._input(work / 'fat16.bin', _BOOT_DIGEST, 512)


def _image(files, boot):
    capacity = fat.MAX_WORKSPACE_BYTES
    entries = {name: dict(type='file', data=data, attributes=0x21 if name == 'FDCD.ISO' else 0x20)
               for name, data in files.items()}
    volume = bytearray(fat.build_volume(entries, size_bytes=capacity))
    # Retain the generated FAT16 BPB and point its hidden-sector count at the
    # active C: partition. FreeDOS SYS builds its boot code with this layout.
    first = _PARTITION_OFFSET // 512
    if len(boot) != 512 or boot[:3] != volume[:3] or boot[54:62] != volume[54:62]:
        raise ValueError('Unexpected FAT16 boot sector format')
    volume[62:512] = boot[62:512]
    struct.pack_into('<I', volume, 28, first)
    disk = bytearray(first * 512)
    disk[:440] = fat._mbr_boot_code(first)
    disk[446:462] = fat._partition(0x80, 6, first, capacity // 512)
    disk[510:512] = b'\x55\xaa'
    disk.extend(volume)
    data = bytes(disk)
    check = _FATVolume(data)
    if check.bits != 16 or check.boot_drive != 'C:' or check.offset != first * 512:
        raise ValueError('Expected a single FAT16 boot partition on C:')
    for name, expected in files.items():
        if check.read('\\' + name, maximum=MAX_IMAGE) != expected:
            raise ValueError('Incorrect CD disk member ' + name)
    return data


def _program_space(volume):
    # Reserve 64 KiB for FDBLOAD.COM and one cluster for the batch rewrite.
    fs = fat._Fat16(volume)
    cluster = fs.spc * 512
    return max(0, (fs.fat[2:].count(0) - 1) * cluster - 65536)


def _check_media(media, data):
    # Source track hashes are provenance. Only the cooked bytes are retained
    # and can be compared again without the caller's original media.
    if (not isinstance(media, dict) or media.get('drive') != 'D:' or media.get('mount_observed') is not False
            or media.get('read_only') is not True or media.get('mode') not in ('MODE1/2048', 'MODE1/2352')
            or not _filesystem(data).items() <= media.items()):
        raise ValueError('Prepared disc differs from the CD report')
    sources = media.get('sources')
    raw = media['mode'] == 'MODE1/2352'
    if (not isinstance(sources, list) or len(sources) not in (1, 2) or (raw and len(sources) != 2)
            or any(not isinstance(r, dict) or type(r.get('size')) is not int or r['size'] <= 0
                   or not isinstance(r.get('sha256'), str) or not re.fullmatch('[a-f0-9]{64}', r['sha256'])
                   for r in sources)
            or (len(sources) == 2 and sources[0]['size'] > _MIB)
            or sources[-1]['size'] != media['sectors'] * (2352 if raw else 2048)
            or (not raw and sources[-1]['sha256'] != media['sha256'])):
        raise ValueError('Invalid CD source records')


def admit_cd_image(receipt):
    """Check the on-disk guest configuration, separate from source-file history."""
    from .qemu_dos import admit_dos_profile

    if (not isinstance(receipt, dict) or receipt.get('format') != FORMAT
            or receipt.get('runtime_validation') != 'not_run'
            or receipt.get('boot_sector_sha256') != _BOOT_DIGEST):
        raise ValueError('Expected the result of build_cd_image')
    try:
        profile = receipt['guest_profile']
        path = Path(profile['boot_image']['path'])
        media = receipt['media']
    except (TypeError, KeyError) as error:
        raise ValueError('Incomplete prepared CD guest profile') from error
    if not path.is_absolute() or path.resolve() != path:
        raise ValueError('The prepared CD image path must not traverse links')
    disk = _pin_file(path, MAX_IMAGE, 'Prepared CD boot disk')
    checked = admit_dos_profile(profile, path)
    if (checked['boot_image']['sha256'] != disk.sha256 or checked['machine']['boot_drive'] != 'C:'
            or profile != checked or checked['machine']['cpu'] != '486' or checked['machine']['memory_mib'] != 32
            or len(disk.data) != fat.MAX_WORKSPACE_BYTES + _PARTITION_OFFSET):
        raise ValueError('Expected a single FAT16 CD boot disk')
    volume = disk.data[_PARTITION_OFFSET:]
    boot = volume[:3] + bytes(51) + volume[54:512]
    if _digest(boot) != _BOOT_DIGEST:
        raise ValueError('Changed FAT16 boot code')
    free = _program_space(volume)
    entries = fat.parse_volume(volume)
    files = {k: v['data'] for k, v in entries.items()}
    del volume, entries
    members = {k: _digest(v) for k, v in files.items()}
    mandatory = {**_SYSTEM, **{k: v[2] for k, v in _DRIVERS.items()},
                 'FDCONFIG.SYS': _digest(freedos.CONFIG), 'FDAUTO.BAT': _digest(_STARTUP)}
    if (type(receipt.get('program_capacity_bytes')) is not int
            or not mandatory.items() <= members.items() or 'FDCD.ISO' not in members
            or members != receipt.get('members') or free != receipt.get('program_capacity_bytes')):
        raise ValueError('Changed CD system, driver, startup or file inventory')
    companions = files.keys() - mandatory.keys() - {'FDCD.ISO'}
    if (len(companions) > MAX_COMPANIONS or any(not _companion_name(n) for n in companions)
            or sum(len(files[n]) for n in companions | {'FDCD.ISO'}) > MAX_DATA):
        raise ValueError('Invalid CD companion set')
    _check_media(media, files['FDCD.ISO'])
    # The deterministic reconstruction also verifies the MBR, BPB, file
    # attributes and absence of other startup entries or hidden partitions.
    if _digest(_image(files, boot)) != disk.sha256:
        raise ValueError('Noncanonical DOS CD disk layout')
    return checked


class PublishedImageError(OSError):
    """The result is available, but removing private staging data failed."""

    def __init__(self, receipt):
        self.receipt = receipt
        super().__init__('CD disk published, temporary cleanup failed. Keep the existing disk.')


def build_cd_image(disc, output, *, freedos_runtime, shsucdhd, shsucdx, nasm, companions=()):
    """Publish a new private disk only after every member and original has been checked.

    The resulting C: disk contains copies of the system, ISO, and selected files.
    The normal qemu-dos COM/MZ process launcher supplies the program separately.
    """
    destination = Path(output).expanduser().absolute()
    if destination.suffix.lower() != '.img' or '@@' in str(destination):
        raise ValueError('Select a new .img path without mtools offset syntax')
    if destination.is_symlink() or destination.exists():
        raise FileExistsError('The output must not already exist')
    parent = destination.parent
    if parent.resolve(strict=True) != parent or any(
            (p / '.git').exists() or (p / '.git').is_symlink() for p in (parent, *parent.parents)):
        raise ValueError('Select a private output directory outside Git without links')
    data, media, inputs = _disc(disc)
    selected = _files(companions, MAX_DATA - len(data))
    files, assembly = _system(freedos_runtime)
    files.update({'FDCONFIG.SYS': freedos.CONFIG, 'FDAUTO.BAT': _STARTUP, 'FDCD.ISO': data,
                  'SHSUCDHD.EXE': _driver('SHSUCDHD.EXE', shsucdhd),
                  'SHSUCDX.COM': _driver('SHSUCDX.COM', shsucdx)})
    files.update((name, item.data) for name, item in selected.items())
    published = False
    try:
        with TemporaryDirectory(prefix='fdb-cd-', dir=parent) as tmp:
            work = Path(tmp)
            disk = _image(files, _assemble(assembly, nasm, work))
            image = work / 'disk.img'
            with image.open('xb') as stream:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(disk)
            profile = prepare_dos_profile(image)
            if profile['boot_image']['sha256'] != _digest(disk):
                raise ValueError('Private boot disk changed during preparation')
            profile['boot_image']['path'] = str(destination)
            receipt = dict(format=FORMAT, guest_profile=profile,
                           media=dict(media, drive='D:', read_only=True, mount_observed=False,
                                      sources=[dict(size=len(f.data), sha256=f.sha256) for f in inputs]),
                           members={name: _digest(value) for name, value in files.items()},
                           program_capacity_bytes=_program_space(disk[_PARTITION_OFFSET:]),
                           boot_sector_sha256=_BOOT_DIGEST, runtime_validation='not_run')
            for item in [*inputs, *selected.values()]:
                _unchanged(item, 'Selected DOS CD input')
            # Same filesystem, exclusive publication. Never replace existing input.
            os.link(image, destination)
            published = True
    except OSError as error:
        if published:
            raise PublishedImageError(receipt) from error
        raise
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('disc', type=Path, help='Cooked ISO or single Mode 1 CUE/INS data track')
    parser.add_argument('output', type=Path, help='New private .img file outside Git')
    parser.add_argument('--freedos-runtime', type=Path, required=True)
    parser.add_argument('--shsucdhd', type=Path, required=True, help='SHSUCD image driver package shcd3-3.zip')
    parser.add_argument('--shsucdx', type=Path, required=True, help='FreeDOS 1.4 shsucdx.zip')
    parser.add_argument('--nasm', type=Path, required=True, help='NASM executable for the FreeDOS FAT16 boot sector')
    parser.add_argument('--companion', type=Path, action='append', dest='companions', default=[])
    args = parser.parse_args()
    try:
        result = build_cd_image(**vars(args))
    except PublishedImageError as error:
        print(json.dumps(error.receipt, sort_keys=True), flush=True)
        parser.exit(1, f'{error}\n')
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f'DOS CD preparation failed: {error}\n')
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
