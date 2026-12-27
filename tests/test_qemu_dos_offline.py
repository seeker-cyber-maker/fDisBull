"""Offline client packaging uses only the selected local wheels."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from zipfile import ZipFile

import pytest

from scripts import qemu_dos_offline as client
from scripts.ci import package_contract as contract
from tests.fixtures_package_wheels import artifact_bytes


def wheel(directory, name, version='1.2.3'):
    prefix = name.replace('-', '_')
    path = directory / f'{prefix}-{version}-py3-none-any.whl'
    with ZipFile(path, 'w') as out:
        out.writestr(prefix + '/__init__.py', '')
        out.writestr(f'{prefix}-{version}.dist-info/METADATA',
                     f'Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n')
    return dict(name=path.name, size_bytes=path.stat().st_size, sha256=client.digest(path))


def release_artifact(artifacts, role, fault=None):
    name = contract.names()[role]
    data = artifact_bytes(role, fault)
    if role in contract.WHEELS:
        (artifacts / name).write_bytes(data)
    return dict(name=name, size_bytes=len(data), sha256=sha256(data).hexdigest())


@pytest.fixture
def local(tmp_path):
    artifacts = tmp_path / 'artifacts'
    inputs = tmp_path / 'dependencies'
    artifacts.mkdir()
    inputs.mkdir()
    packages = {role: release_artifact(artifacts, role) for role in contract.ROLES}
    for name in client.DEPENDENCIES | {'pytest'}:
        wheel(inputs, name)
    (inputs / 'system.img').write_bytes(b'outside the client')
    (artifacts / 'dosbox-x').write_bytes(b'external')
    manifest = dict(schema=contract.SCHEMA, source_commit='1' * 40, tracked_worktree_dirty=False,
                    version=contract.VERSION, shared_version=contract.SHARED_VERSION, artifacts=packages,
                    inventory_counts=dict(core=1, player=1, shared=1, source_total=3))
    receipt = tmp_path / 'payloads.json'
    receipt.write_text(json.dumps(manifest))
    return artifacts, receipt, [inputs], tmp_path / 'client.pyz'


def test_archive_is_deterministic_has_only_client_wheels_and_runs_outside_source(local, tmp_path):
    report = client.build(*local)
    other = tmp_path / 'repeat.pyz'
    artifacts, receipt, (directory,), _ = local
    command = [sys.executable, '-I', '-B', client.__file__, 'build', '--artifacts', artifacts,
               '--payloads', receipt, '--wheelhouse', directory, '--output', other]
    assert json.loads(subprocess.check_output(command, cwd=tmp_path)) == report
    assert client.digest(other) == report['sha256']
    assert report['source_commit'] == '1' * 40
    with pytest.raises(FileExistsError):
        client.build(*local)
    out = tmp_path / 'check'
    out.mkdir()
    manifest = client.unpack(other, out)
    assert set(manifest['wheels']) == {'fdisbull', 'fdisbull-core', 'fdisbull-player', 'capstone',
                                       'iced-x86', 'pillow', 'lief', 'z3-solver', 'zstandard'}
    release = json.loads(receipt.read_bytes())
    for name, role in client.APPLICATIONS.items():
        version = release['shared_version'] if role == 'shared' else release['version']
        row = manifest['wheels'][name]
        assert row == dict(release['artifacts'][role], version=version)
        assert (out / 'wheels' / row['name']).read_bytes() == (artifacts / row['name']).read_bytes()
    assert manifest['payloads_sha256'] == client.digest(local[1])
    assert manifest['code_sha256'] == client.digest(Path(client.__file__))
    with ZipFile(other) as z:
        assert len(z.namelist()) == 12
    assert len(list((out / 'wheels').iterdir())) == 9
    assert (out / 'requirements.txt').read_text().count(' --hash=sha256:') == 9
    help_text = subprocess.check_output([sys.executable, '-I', '-B', other, '--help'], cwd=tmp_path, text=True)
    assert 'exercise' in help_text and 'install' in help_text
    with pytest.raises(ValueError, match='new venv'):
        client.install(other, out)


@pytest.mark.parametrize('problem,match', [
    ('dirty', 'dirty worktree'), ('commit', 'expected source'), ('core', 'digest differs.*core'),
    ('extra', 'Ambiguous wheel'), ('missing', 'Missing wheels'), ('version', 'name does not match.*player'),
    ('basename', 'name does not match.*core'), ('metadata', 'metadata disagrees'),
    ('legacy', 'unsupported package receipt schema'), ('duplicate', 'duplicate JSON object key'),
    ('shared-absent', 'lacks an artifact'), ('shared-file', 'path invalid.*shared'),
    ('shared-version', 'unsupported package version pair'), ('shared-hash', 'digest differs.*shared'),
    ('shared-size', 'size differs.*shared'), ('wrong-pin', 'exact shared core pin'),
    ('shared-dependency', 'shared wheel has runtime dependencies'), ('missing-tool', 'lacks an artifact')])
def test_builder_rejects_ambiguous_or_mismatched_local_inputs(local, problem, match):
    artifacts, receipt, (directory,), output = local
    doc = json.loads(receipt.read_text())
    core = doc['artifacts']['core']
    if problem == 'dirty':
        doc['tracked_worktree_dirty'] = True
    elif problem == 'commit':
        doc['source_commit'] = 'local'
    elif problem == 'core':
        core['sha256'] = '0' * 64
    elif problem == 'extra':
        wheel(directory, 'pillow', '2.0.0')
    elif problem == 'missing':
        next(directory.glob('capstone-*.whl')).rename(directory / 'inactive')
    elif problem == 'version':
        doc['artifacts']['player'] = wheel(artifacts, 'fdisbull-player', '2.0.0')
    elif problem == 'basename':
        core['name'] = '../' + core['name']
    elif problem == 'metadata':
        path = next(directory.glob('iced_x86-*.whl'))
        path.rename(directory / path.name.replace('1.2.3', '2.0.0'))
    elif problem == 'legacy':
        doc['schema'] = 'fdisbull-package-payloads-1'
    elif problem == 'shared-absent':
        del doc['artifacts']['shared']
    elif problem == 'shared-file':
        shared = artifacts / doc['artifacts']['shared']['name']
        shared.rename(directory / shared.name)  # A wheelhouse cannot replace a release artifact.
    elif problem == 'shared-version':
        doc['shared_version'] = '0.1.0.dev6'
    elif problem == 'shared-hash':
        doc['artifacts']['shared']['sha256'] = '0' * 64
    elif problem == 'shared-size':
        doc['artifacts']['shared']['size_bytes'] += 1
    elif problem == 'wrong-pin':
        doc['artifacts']['core'] = release_artifact(artifacts, 'core', 'stale')
    elif problem == 'shared-dependency':
        doc['artifacts']['shared'] = release_artifact(artifacts, 'shared', 'dependency')
    elif problem == 'missing-tool':
        del doc['artifacts']['tool']
    text = json.dumps(doc)
    if problem == 'duplicate':
        text = '{"shared_version": "0.1.0.dev6",' + text[1:]
    receipt.write_text(text)
    with pytest.raises(ValueError, match=match):
        client.build(*local)
    assert not output.exists()


@pytest.mark.parametrize('problem,match', [
    ('target', 'Incompatible'), ('payload', 'Changed wheel'), ('requirements', 'Changed offline'),
    ('extra', 'Unexpected'), ('code', 'Changed client'), ('name', 'Invalid wheel name'),
    ('shared-missing', 'Incomplete wheel set'), ('shared-version', 'Invalid wheel version'),
    ('shared-payload', 'Changed wheel'), ('shared-record', 'Invalid wheel record')])
def test_inconsistent_bundle_fails_before_venv_creation(local, tmp_path, problem, match):
    client.build(*local)
    with ZipFile(local[-1]) as z:
        parts = {k: z.read(k) for k in z.namelist()}
    manifest = json.loads(parts['manifest.json'])
    row = manifest['wheels']['fdisbull']
    if problem == 'target':
        manifest['target']['machine'] = 'wrong-cpu'
    elif problem == 'payload':
        parts['wheels/' + row['name']] += b'changed'
    elif problem == 'requirements':
        parts['requirements.txt'] = b''
    elif problem == 'extra':
        parts['system.img'] = b'not part of the client'
    elif problem == 'code':
        parts['__main__.py'] += b'\n'
    elif problem == 'name':
        row['name'] = '../' + row['name']
    elif problem == 'shared-missing':
        del manifest['wheels']['fdisbull-core']
    elif problem == 'shared-version':
        manifest['wheels']['fdisbull-core']['version'] = '0.1.0.dev6'
    elif problem == 'shared-payload':
        parts['wheels/' + manifest['wheels']['fdisbull-core']['name']] += b'changed'
    elif problem == 'shared-record':
        manifest['wheels']['fdisbull-core']['size_bytes'] = True
    parts['manifest.json'] = json.dumps(manifest).encode()
    copy = tmp_path / 'changed.pyz'
    with ZipFile(copy, 'x') as z:
        for name, data in parts.items():
            z.writestr(name, data)
    with pytest.raises(ValueError, match=match):
        client.install(copy, tmp_path / 'venv')
    assert not (tmp_path / 'venv').exists()


def test_exercise_executable_stops_at_the_two_authored_boundaries(tmp_path):
    import fdisbull
    from support.dos_process_fixture import assemble

    nasm = os.environ.get('NASM') or shutil.which('nasm')
    if not nasm:
        if os.environ.get('FDISBULL_REQUIRE_DOS_MODE_FIXTURES') == '1':
            pytest.fail('NASM is required to compare the packaged keyboard fixture')
        pytest.skip('Select NASM to verify the authored KEY.EXE')
    code = (Path(fdisbull.__file__).parent / 'dos_guest/offline_keys.asm').read_text()
    assert assemble(tmp_path, 'keys', code, nasm) == client.MODULE
    image = client.executable()
    assert image[:2] == b'MZ' and len(image) == 1056
    assert struct.unpack_from('<4H', image, 2) == (32, 3, 0, 2)
    assert image[32:] == client.MODULE.ljust(1024, b'\0')
    assert struct.unpack('<4sHH', client.MODULE[-8:]) == (b'KEY1', 40, 71)
    assert sha256(image).hexdigest() == '1d21484f90fe46941e655e0ba5eb8749c707bb9a8695a43a6a2590f6be8adbe2'
