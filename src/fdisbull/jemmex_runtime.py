"""An explicit FreeDOS Floppy Edition launch with JemmEx NORAM."""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile

from .qemm_runtime import _FATVolume


PROFILE = 'jemmex-freedos-v1'
CONFIG = (
    b'SWITCHES=/F\r\nDEVICE=\\JEMMEX.EXE NORAM\r\n'
    b'FILES=40\r\nBUFFERS=20\r\nLASTDRIVE=Z\r\n'
    b'SHELL=\\FREEDOS\\BIN\\COMMAND.COM \\FREEDOS\\BIN /E:2048 /P=\\FDAUTO.BAT\r\n'
)
# These identify the components of this profile. An arbitrary MZ file with
# the right name does not identify the manager used in the guest tests.
_COMPONENTS = {
    'JEMMEX.EXE': '4b3046802518739652e0d90b92bbe240ac58870c572e3db9f6bbb94cc7d10ec2',
    'KERNEL.SYS': 'f34a7483c575fcf2709d9a7d0bc3db81c6211c279530f9e1bf78576b9233924d',
    r'FREEDOS\BIN\COMMAND.COM': '077808379e896476f7f69d62e6c8989d8fc23e8ef58d1c8492db1ac106784107',
}


def build_jemmex_image(boot_image, driver, output, *, mcopy):
    """Create a new private FreeDOS floppy from the selected original inputs.

    Return the re-read profile to pass to Project.debugger. Never update an
    existing directory, source floppy, or globally selected DOS runtime.
    """
    from .freedos_runtime import LOCK, _input

    original = _input(boot_image, LOCK['boot'], 1440 * 1024)
    manager = _input(driver, _COMPONENTS['JEMMEX.EXE'], 512 * 1024)
    # mcopy can be a multicall symlink. Keep its invocation name.
    tool = Path(mcopy).expanduser().absolute()
    if not tool.is_file() or not os.access(tool, os.X_OK):
        raise ValueError('Select the mcopy executable')
    out = Path(output).expanduser().absolute()
    out.mkdir(mode=0o700)
    startup = b'@ECHO OFF\r\nPATH A:\\FREEDOS\\BIN\r\nA:\r\nCD \\\r\n'
    with tempfile.TemporaryDirectory(dir=out) as temporary:
        work = Path(temporary)
        image = work / 'boot.img'
        image.write_bytes(original)
        for name, content in (('FDCONFIG.SYS', CONFIG), ('FDAUTO.BAT', startup), ('JEMMEX.EXE', manager)):
            source = work / name
            source.write_bytes(content)
            subprocess.run([str(tool), '-i', str(image), '-o', str(source), '::' + name],
                           check=True, capture_output=True, timeout=15)
        prepared = prepare_jemmex_profile(image)
        if prepared['members']['FDAUTO.BAT']['sha256'] != sha256(startup).hexdigest():
            raise ValueError('Prepared JemmEx startup differs from the selected batch')
        destination = out / 'system.img'
        with destination.open('xb') as stream:
            stream.write(image.read_bytes())
        return admit_jemmex_profile(prepared, destination)


def prepare_jemmex_profile(boot_image):
    """Read one supported FAT12 floppy. No observed state is implied."""
    from .qemu_dos import prepare_dos_profile

    profile = prepare_dos_profile(boot_image)
    image = profile['boot_image']
    if image['size'] != 1440 * 1024:
        raise ValueError('JemmEx FreeDOS requires a 1.44 MiB floppy')
    with Path(image['path']).open('rb') as stream:
        data = stream.read(image['size'] + 1)
    if sha256(data).hexdigest() != image['sha256']:
        raise ValueError('JemmEx boot image changed while inspecting its members')
    volume = _FATVolume(data)
    if volume.bits != 12 or volume.offset or volume.boot_drive != 'A:':
        raise ValueError('JemmEx requires an unpartitioned FAT12 boot floppy')
    members = {}
    for name in ('FDCONFIG.SYS', *_COMPONENTS, 'FDAUTO.BAT'):
        content = volume.read('\\' + name, maximum=512 * 1024 if name in _COMPONENTS else 65536)
        digest = sha256(content).hexdigest()
        if name == 'FDCONFIG.SYS' and content != CONFIG:
            raise ValueError('Expected the FreeDOS JemmEx NORAM FDCONFIG.SYS profile')
        if name in _COMPONENTS and digest != _COMPONENTS[name]:
            raise ValueError('JemmEx profile component differs: ' + name)
        members[name] = dict(size=len(content), sha256=digest)
    identity = dict(schema=1, profile=PROFILE, boot_sha256=image['sha256'],
                    machine=profile['machine'], members=members)
    profile.update(profile=PROFILE, members=members,
                   profile_sha256=sha256(json.dumps(identity, sort_keys=True, separators=(',', ':')).encode()).hexdigest(),
                   memory_manager=dict(configured='jemmex', observed='unknown', options=['NORAM']),
                   guest_os=dict(configured='FreeDOS Floppy Edition', observed='unknown'))
    profile['limitations'] = [
        'The declared configuration does not establish boot, active services or page ownership.',
        'Only the selected floppy components and FDCONFIG.SYS are admitted. Startup commands are caller supplied.',
        'DOS EXEC requires a paged virtual 8086 observation. No live source binding or QPI is available.',
        'Only the owned machine checkpoint preserves this DOS application.',
    ]
    return profile


def admit_jemmex_profile(profile, boot_image):
    """Rebuild the configuration from the original disk and discard asserted live state."""
    if isinstance(profile, str) and profile in ('jemmex-freedos', PROFILE):
        return prepare_jemmex_profile(boot_image)
    if (not isinstance(profile, dict) or type(profile.get('schema')) is not int
            or profile['schema'] != 1 or profile.get('profile') != PROFILE):
        raise ValueError('Expected an explicit JemmEx FreeDOS profile')
    current = prepare_jemmex_profile(boot_image)
    boot = profile.get('boot_image')
    if not isinstance(boot, dict) or any(boot.get(k) != current['boot_image'][k] for k in ('sha256', 'size')):
        raise ValueError('JemmEx boot image changed')
    for key in ('machine', 'members', 'profile_sha256'):
        if profile.get(key) != current[key]:
            raise ValueError('JemmEx profile changed: ' + key)
    return current
