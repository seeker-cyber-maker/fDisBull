'''Schema and exact artifact validation for fDisBull package receipts.'''

import hashlib
import json
import re
import zipfile
from collections.abc import Mapping
from email.parser import BytesParser
from email.policy import default as _EMAIL_POLICY
from pathlib import Path

ROLES = ('core', 'shared', 'player', 'sdist', 'tool')
WHEELS = ('core', 'shared', 'player')
VERSION = '0.35.0'
SHARED_VERSION = '0.1.0.dev7'
SCHEMA = 'fdisbull-package-payloads-2'

_HISTORICAL_SCHEMA = 'fdisbull-package-payloads-1'
_HISTORICAL_ROLES = ('core', 'player', 'sdist', 'tool')
_RECEIPT_FIELDS = {'schema', 'source_commit', 'tracked_worktree_dirty', 'version', 'shared_version', 'artifacts', 'inventory_counts'}
_ITEM_FIELDS = {'name', 'sha256', 'size_bytes'}
_COUNT_FIELDS = {'core', 'player', 'shared', 'source_total'}
_SOURCE = re.compile(r'[0-9a-f]{40}')
_DIGEST = re.compile(r'[0-9a-f]{64}')


def _check_versions(version, shared_version):
    if type(version) is not str or type(shared_version) is not str:
        raise ValueError('version values must be strings')
    if (version, shared_version) != (VERSION, SHARED_VERSION):
        raise ValueError('unsupported package version pair')


def names(version=VERSION, shared_version=SHARED_VERSION):
    _check_versions(version, shared_version)
    return {
        'core': f'fdisbull-{version}-py3-none-any.whl',
        'shared': f'fdisbull_core-{shared_version}-py3-none-any.whl',
        'player': f'fdisbull_player-{version}-py3-none-any.whl',
        'sdist': f'fdisbull-{version}.tar.gz',
        'tool': f'fdisbull-{version}-tool.zip',
    }


def _pairs(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError('duplicate JSON object key: ' + key)
        obj[key] = value
    return obj


def _constant(value):
    raise ValueError('invalid JSON constant: ' + value)


def loads(data):
    if type(data) not in (str, bytes, bytearray):
        raise ValueError('JSON input must be str, bytes or bytearray')
    try:
        return json.loads(data, object_pairs_hook=_pairs, parse_constant=_constant)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError('invalid JSON') from exc


def _is_source(value):
    return type(value) is str and _SOURCE.fullmatch(value) is not None


def _is_digest(value):
    return type(value) is str and _DIGEST.fullmatch(value) is not None


def _is_item(value):
    return (type(value) is dict and set(value) == _ITEM_FIELDS
            and type(value['name']) is str and bool(value['name'])
            and _is_digest(value['sha256'])
            and type(value['size_bytes']) is int and value['size_bytes'] > 0)


def _is_counts(value):
    if type(value) is not dict or set(value) != _COUNT_FIELDS:
        return False
    return all(type(value[key]) is int and value[key] > 0 for key in _COUNT_FIELDS)


def validate(receipt, source, *, allow_dirty=False):
    if not _is_source(source):
        raise ValueError('expected source must be 40 lowercase hex characters')
    if type(allow_dirty) is not bool:
        raise ValueError('allow_dirty must be a bool')
    if type(receipt) is not dict or set(receipt) != _RECEIPT_FIELDS:
        raise ValueError('receipt fields invalid')
    if type(receipt['schema']) is not str or receipt['schema'] != SCHEMA:
        raise ValueError('unsupported package receipt schema')
    if not _is_source(receipt['source_commit']) or receipt['source_commit'] != source:
        raise ValueError('receipt source does not match expected source')
    dirty = receipt['tracked_worktree_dirty']
    if type(dirty) is not bool:
        raise ValueError('tracked_worktree_dirty must be a bool')
    if dirty and not allow_dirty:
        raise ValueError('dirty worktree receipt cannot qualify')
    expected = names(receipt['version'], receipt['shared_version'])
    artifacts = receipt['artifacts']
    if type(artifacts) is not dict or set(artifacts) != set(ROLES):
        raise ValueError('Package inventory lacks an artifact kind or includes an unexpected role')
    for role in ROLES:
        item = artifacts[role]
        if not _is_item(item):
            raise ValueError('artifact record invalid: ' + role)
        if item['name'] != expected[role]:
            raise ValueError('artifact name does not match role: ' + role)
    if len({item['sha256'] for item in artifacts.values()}) != len(ROLES):
        raise ValueError('package identities overlap')
    if not _is_counts(receipt['inventory_counts']):
        raise ValueError('inventory_counts invalid')
    return artifacts


def inspect_historical(receipt):
    if type(receipt) is not dict or receipt.get('schema') != _HISTORICAL_SCHEMA:
        raise ValueError('not a historical package receipt')
    if not _is_source(receipt.get('source_commit')) or type(receipt.get('tracked_worktree_dirty')) is not bool:
        raise ValueError('invalid historical source identity')
    artifacts = receipt.get('artifacts')
    if type(artifacts) is not dict or set(artifacts) != set(_HISTORICAL_ROLES):
        raise ValueError('historical receipt must contain four roles')
    if any(not _is_item(artifacts[role]) for role in _HISTORICAL_ROLES):
        raise ValueError('historical artifact invalid')
    if len({artifacts[role]['name'] for role in _HISTORICAL_ROLES}) != len(_HISTORICAL_ROLES):
        raise ValueError('historical artifact names must be distinct')
    return {'schema': _HISTORICAL_SCHEMA, 'status': 'historical-nonqualifying',
            'source_commit': receipt['source_commit'], 'release_authorized': False}


def check_kit_wheels(wheels, artifacts):
    """Require all first-party wheels exactly once. Retain third-party entries."""
    if not isinstance(wheels, list):
        raise ValueError('Chat wheel identities missing')
    by_name = {}
    for item in wheels:
        if (not isinstance(item, dict) or not isinstance(item.get('name'), str)
                or not item['name'] or item['name'] in by_name
                or '/' in item['name'] or '\\' in item['name']
                or type(item.get('size')) is not int or item['size'] <= 0
                or not _is_digest(item.get('sha256'))):
            raise ValueError('Chat wheel differs from ordinary package or has duplicate identity')
        name = item['name']
        by_name[name] = item
    for role in WHEELS:
        artifact = artifacts[role]
        expected = {'name': artifact['name'], 'sha256': artifact['sha256'], 'size': artifact['size_bytes']}
        if by_name.get(artifact['name']) != expected:
            raise ValueError('Chat wheel differs from ordinary package: ' + role)

    expected_names = {artifacts[k]['name'] for k in WHEELS}
    for name in by_name.keys() - expected_names:
        if re.match(r'(?i)^fdisbull[-_.]', name):
            raise ValueError('Chat wheel differs from ordinary package: unrecognized first-party wheel')


_WHEEL_METADATA_LIMIT = 2 * 1024 * 1024


def _normalized_distribution(metadata):
    return re.sub(r'[-_.]+', '-', str(metadata.get('Name', ''))).lower()


def _require_shared_core_pin(metadata, shared_version):
    alias = re.compile(r'(?i:fdisbull[-_.]+core)(?![A-Za-z0-9_.-])')
    pins = [str(dependency).strip() for dependency in (metadata.get_all('Requires-Dist') or [])
            if alias.match(str(dependency).strip())]
    if len(pins) != 1 or re.fullmatch(
            r'(?i:fdisbull[-_.]+core)\s*==\s*' + re.escape(shared_version), pins[0]) is None:
        raise ValueError('application must require one exact shared core pin')


def _wheel_metadata(stream, expected_info):
    try:
        with zipfile.ZipFile(stream) as archive:
            names = [name for name in archive.namelist()
                     if name.endswith('.dist-info/METADATA') and name.count('/') == 1]
            if names != [expected_info]:
                raise ValueError('wheel metadata missing or ambiguous')
            info = archive.getinfo(names[0])
            if info.file_size > _WHEEL_METADATA_LIMIT:
                raise ValueError('wheel metadata too large')
            with archive.open(info) as member:
                data = member.read(_WHEEL_METADATA_LIMIT + 1)
    except (OSError, EOFError, zipfile.BadZipFile, RuntimeError) as exc:
        raise ValueError('invalid wheel archive') from exc
    if len(data) > _WHEEL_METADATA_LIMIT:
        raise ValueError('wheel metadata too large')
    metadata = BytesParser(policy=_EMAIL_POLICY).parsebytes(data)
    if len(metadata.get_all('Name', [])) != 1 or len(metadata.get_all('Version', [])) != 1:
        raise ValueError('wheel must have exactly one name and version')
    return metadata


def verify_wheels(artifacts, paths):
    """Check receipt bytes and distribution metadata from the same open wheel."""
    if not isinstance(artifacts, Mapping) or not isinstance(paths, Mapping):
        raise ValueError('artifacts and paths must be mappings')
    expected_names = names()
    identities = {'core': ('fdisbull', VERSION),
                  'shared': ('fdisbull-core', SHARED_VERSION),
                  'player': ('fdisbull-player', VERSION)}
    for role in WHEELS:
        item = artifacts.get(role)
        if not _is_item(item):
            raise ValueError('artifact record invalid: ' + role)
        if item['name'] != expected_names[role]:
            raise ValueError('artifact name does not match role: ' + role)
        package, version = identities[role]
        expected_info = f"{package.replace('-', '_')}-{version}.dist-info/METADATA"
        path = paths.get(role)
        if not isinstance(path, Path) or path.name != item['name'] or path.is_symlink() or not path.is_file():
            raise ValueError('wheel path invalid: ' + role)
        try:
            with path.open('rb') as stream:
                digest = hashlib.sha256()
                size = 0
                while True:
                    chunk = stream.read(1024 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    digest.update(chunk)
                if size != item['size_bytes']:
                    raise ValueError('wheel size differs from artifact: ' + role)
                if digest.hexdigest() != item['sha256']:
                    raise ValueError('wheel digest differs from artifact: ' + role)
                stream.seek(0)
                metadata = _wheel_metadata(stream, expected_info)
        except OSError as exc:
            raise ValueError('cannot read wheel: ' + role) from exc
        if _normalized_distribution(metadata) != package or metadata.get('Version') != version:
            raise ValueError('wheel version or distribution differs')
        if role == 'core':
            _require_shared_core_pin(metadata, SHARED_VERSION)
        elif role == 'shared' and metadata.get_all('Requires-Dist'):
            raise ValueError('shared wheel has runtime dependencies')
